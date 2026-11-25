# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for reading a range out of MMM+ install volumes.

Every disc here is generated: the installed layout, the volume contents
and the manifest are byte patterns written by the test support modules.
The ranges are chosen so a read has to cross a volume boundary and, in
one case, the boundary between two discs of the set.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import tempfile
import unittest
import zlib

import _fixtures
import _media

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import MediaError, MediaFormatError, SourceOverwriteError
from melco_nav_kiwi.common.manifest import (
    VolumeRecord,
    inflate_volume,
    parse_manifest,
    word_sum,
)
from melco_nav_kiwi.extract import extract_range

HEAD = bytes(range(256)) * 8        # 2,048 bytes
MIDDLE = bytes(range(256)) * 12     # 3,072 bytes
TAIL = bytes(range(256)) * 4        # 1,024 bytes
WHOLE = HEAD + MIDDLE + TAIL
MIDDLE_AT = len(HEAD)
TAIL_AT = len(HEAD) + len(MIDDLE)

TARGETS = [
    (_fixtures.INSTALL_TARGET, _fixtures.INSTALL_TARGET, [
        ("REGION.000", HEAD),
        ("REGION.001", MIDDLE),
        ("REGION.002", TAIL),
    ]),
]


def run(*arguments: str):
    """Run the CLI and capture its streams and exit status."""
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(arguments))
    return status, out.getvalue(), err.getvalue()


def digest(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


class ManifestTest(unittest.TestCase):
    def script(self, **options) -> bytes:
        return _media.install_manifest(TARGETS, **options)

    def test_the_generated_script_parses_into_its_records(self) -> None:
        manifest = parse_manifest(self.script())
        self.assertEqual(manifest.label, "synthetic-hdd")
        self.assertEqual(len(manifest.targets), 1)
        target = manifest.target("REGION.KWI")
        self.assertEqual(target.size, len(WHOLE))
        self.assertEqual([volume.name for volume in target.volumes],
                         ["REGION.000", "REGION.001", "REGION.002"])
        self.assertEqual([volume.size for volume in target.volumes],
                         [len(HEAD), len(MIDDLE), len(TAIL)])
        self.assertEqual(manifest.volume_count(), 3)
        self.assertEqual(target.start_of(2), TAIL_AT)

    def test_the_target_lookup_ignores_the_case_of_the_name(self) -> None:
        manifest = parse_manifest(self.script())
        self.assertEqual(manifest.target("region.kwi").name, "REGION.KWI")
        with self.assertRaises(MediaFormatError) as caught:
            manifest.target("ABSENT.KWI")
        self.assertIn("REGION.KWI", str(caught.exception))

    def test_the_count_field_is_kept_but_rows_are_counted(self) -> None:
        # A wrong final TGT field must not change how many volumes are read.
        manifest = parse_manifest(self.script(counts={"REGION.KWI": 9}))
        target = manifest.target("REGION.KWI")
        self.assertEqual(target.declared_volumes, 9)
        self.assertEqual(len(target.volumes), 3)
        self.assertEqual(manifest.volume_count(), 3)

    def test_the_manifest_digest_matches_for_equal_records(self) -> None:
        first = parse_manifest(self.script())
        second = parse_manifest(self.script())
        self.assertEqual(first.fingerprint(), second.fingerprint())
        changed = parse_manifest(self.script(label="another-set"))
        self.assertNotEqual(first.fingerprint(), changed.fingerprint())

    def test_short_and_unknown_records_are_rejected(self) -> None:
        cases = {
            "short CPY": b"TGT\tA.KWI\tA.KWI\t4\t1\r\nCPY\tA.000\tN\t4\t4\r\nEND\r\n",
            "short TGT": b"TGT\tA.KWI\tA.KWI\t4\r\nEND\r\n",
            "unknown record": b"TGT\tA.KWI\tA.KWI\t4\t1\r\nCPY\tA.000\tN\t4\t4\t0\r\n"
                              b"MOV\tA.000\r\nEND\r\n",
            "row before target": b"CPY\tA.000\tN\t4\t4\t0\r\nEND\r\n",
            "record after END": b"TGT\tA.KWI\tA.KWI\t4\t1\r\nCPY\tA.000\tN\t4\t4\t0\r\n"
                                b"END\r\nCPY\tA.001\tN\t4\t4\t0\r\n",
            "no target": b"CHG\t1\r\nEND\r\n",
            "text number": b"TGT\tA.KWI\tA.KWI\tfour\t1\r\nEND\r\n",
        }
        for name, script in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(MediaFormatError):
                    parse_manifest(script)

    def test_sizes_that_disagree_are_rejected(self) -> None:
        script = (b"TGT\tA.KWI\tA.KWI\t8\t1\r\n"
                  b"CPY\tA.000\tN\t4\t5\t0\r\nEND\r\n")
        with self.assertRaises(MediaFormatError) as caught:
            parse_manifest(script)
        self.assertIn("declares 4 and 5 bytes", str(caught.exception))

    def test_a_target_whose_volumes_do_not_add_up_is_rejected(self) -> None:
        script = (b"TGT\tA.KWI\tA.KWI\t9\t1\r\n"
                  b"CPY\tA.000\tN\t4\t4\t0\r\nEND\r\n")
        with self.assertRaises(MediaFormatError) as caught:
            parse_manifest(script)
        self.assertIn("expand to 4", str(caught.exception))

    def test_a_stored_volume_flag_is_rejected(self) -> None:
        script = (b"TGT\tA.KWI\tA.KWI\t4\t1\r\n"
                  b"CPY\tA.000\tC\t4\t4\t0\r\nEND\r\n")
        with self.assertRaises(MediaError) as caught:
            parse_manifest(script)
        self.assertIn("copy flag 'C'", str(caught.exception))

    def test_the_checksum_is_the_little_endian_word_sum(self) -> None:
        self.assertEqual(word_sum(b""), 0)
        self.assertEqual(word_sum(b"\x01\x02\x03\x04"), 0x04030201)
        # A one-byte tail is a zero-padded final word.
        self.assertEqual(word_sum(b"\x00\x00\x00\x00\x05"), 5)
        self.assertEqual(
            word_sum(b"\xff\xff\xff\xff" + b"\x02\x00\x00\x00"), 1
        )

    def test_an_inflated_volume_is_checked_before_use(self) -> None:
        record = VolumeRecord("A.000", "N", len(MIDDLE), word_sum(MIDDLE))
        self.assertEqual(inflate_volume(zlib.compress(MIDDLE), record),
                         MIDDLE)
        for name, raw, volume, expected in (
            ("wrong size", zlib.compress(MIDDLE),
             VolumeRecord("A.000", "N", len(MIDDLE) - 4, word_sum(MIDDLE)),
             "expands to 3072 bytes"),
            ("wrong checksum", zlib.compress(MIDDLE),
             VolumeRecord("A.000", "N", len(MIDDLE), word_sum(MIDDLE) + 1),
             "fails its install checksum"),
            ("trailing bytes", zlib.compress(MIDDLE) + b"\x00",
             VolumeRecord("A.000", "N", len(MIDDLE), word_sum(MIDDLE)),
             "after its compressed stream"),
            ("not compressed", b"plain text",
             VolumeRecord("A.000", "N", 10, 0),
             "not a readable compressed volume"),
        ):
            with self.subTest(case=name):
                with self.assertRaises(MediaFormatError) as caught:
                    inflate_volume(raw, volume, "disc.iso")
                self.assertIn(expected, str(caught.exception))

    def test_a_missing_zlib_trailer_is_rejected(self) -> None:
        record = VolumeRecord("A.000", "N", len(MIDDLE), word_sum(MIDDLE))
        compressed = zlib.compress(MIDDLE)
        for more in range(1, 5):
            with self.subTest(missing_bytes=more):
                with self.assertRaisesRegex(MediaFormatError, "incomplete compressed stream"):
                    inflate_volume(compressed[:-more], record)


class InstallRangeTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.first = _fixtures.install_image(
            self.path("disc1.iso"), targets=TARGETS, carried=["REGION.000"],
            current=1,
        )
        self.second = _fixtures.install_image(
            self.path("disc2.iso"), targets=TARGETS,
            carried=["REGION.001", "REGION.002"], current=2,
        )

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def written(self, name: str = "range.bin") -> bytes:
        with open(self.path(name), "rb") as handle:
            return handle.read()

    def kept(self, name: str) -> None:
        with open(self.path(name), "wb") as handle:
            handle.write(b"kept")

    def test_a_range_across_a_volume_boundary_matches_the_source(self) -> None:
        report = extract_range(self.first, "REGION.KWI", MIDDLE_AT - 16, 64,
                               self.path("range.bin"), [self.second])
        self.assertEqual(self.written(), WHOLE[MIDDLE_AT - 16:MIDDLE_AT + 48])
        self.assertEqual(report["profile"], "mmm_plus_hdd")
        self.assertEqual(report["volumes"], 2)
        self.assertEqual(report["images"], 2)
        self.assertEqual(report["manifest_volumes"], 3)
        self.assertEqual(report["length"], 64)

    def test_a_range_across_a_disc_boundary_matches_the_source(self) -> None:
        # Volume REGION.000 ends the first disc and REGION.001 starts the
        # second, so this range spans the boundary at 2,048.
        extract_range(self.first, "REGION.KWI", MIDDLE_AT - 32, 96,
                      self.path("range.bin"), [self.second])
        self.assertEqual(self.written(), WHOLE[MIDDLE_AT - 32:MIDDLE_AT + 64])

    def test_only_the_volumes_the_range_touches_are_read(self) -> None:
        # The tail lives on the second disc alone, so the first disc never
        # needs to hold it and the second disc never needs the head.
        report = extract_range(self.second, "REGION.KWI", TAIL_AT, 32,
                               self.path("range.bin"), [self.first])
        self.assertEqual(self.written(), WHOLE[TAIL_AT:TAIL_AT + 32])
        self.assertEqual(report["volumes"], 1)

    def test_a_volume_missing_from_every_disc_is_reported(self) -> None:
        head = _fixtures.install_image(
            self.path("head.iso"), targets=TARGETS, carried=["REGION.000"],
            current=2,
        )
        self.kept("existing.bin")
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.first, "REGION.KWI", TAIL_AT, 32,
                          self.path("existing.bin"), [head])
        message = str(caught.exception)
        self.assertIn("REGION.002", message)
        self.assertIn("--disc IMAGE", message)
        self.assertEqual(self.written("existing.bin"), b"kept")
        self.assertEqual(sorted(os.listdir(self.directory)),
                         ["disc1.iso", "disc2.iso", "existing.bin", "head.iso"])

    def test_a_companion_with_another_manifest_is_rejected(self) -> None:
        other = _fixtures.install_image(
            self.path("other.iso"), targets=TARGETS,
            carried=["REGION.001", "REGION.002"], current=2,
            manifest=_media.install_manifest(
                TARGETS, label="another-set", counts={"REGION.KWI": 3}
            ),
        )
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.first, "REGION.KWI", 0, 32,
                          self.path("range.bin"), [other])
        self.assertIn("different install manifest", str(caught.exception))
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_a_volume_with_the_wrong_checksum_is_rejected(self) -> None:
        # The stream expands to the declared size, so only the checksum
        # can tell that a byte of the volume is wrong.
        flipped = bytearray(MIDDLE)
        flipped[100] ^= 0xFF
        broken = _fixtures.install_image(
            self.path("broken.iso"), targets=TARGETS, carried=["REGION.001"],
            current=2, damaged={"REGION.001": zlib.compress(bytes(flipped))},
        )
        self.kept("existing.bin")
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.first, "REGION.KWI", MIDDLE_AT, 16,
                          self.path("existing.bin"), [broken])
        self.assertIn("install checksum", str(caught.exception))
        self.assertEqual(self.written("existing.bin"), b"kept")

    def test_a_volume_that_expands_to_the_wrong_size_is_rejected(self) -> None:
        broken = _fixtures.install_image(
            self.path("short.iso"), targets=TARGETS, carried=["REGION.001"],
            current=2, damaged={"REGION.001": zlib.compress(MIDDLE[:64])},
        )
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.first, "REGION.KWI", MIDDLE_AT, 16,
                          self.path("range.bin"), [broken])
        self.assertIn("expands to 64 bytes, not the declared 3072",
                      str(caught.exception))
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_a_range_past_the_installed_file_end_is_rejected(self) -> None:
        for offset, length in ((len(WHOLE) - 2, 4), (len(WHOLE) + 1, 0)):
            with self.subTest(offset=offset, length=length):
                with self.assertRaises(MediaFormatError) as caught:
                    extract_range(self.first, "REGION.KWI", offset, length,
                                  self.path("range.bin"), [self.second])
                self.assertIn("past its end", str(caught.exception))
                self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_an_unknown_installed_file_is_reported(self) -> None:
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.first, "ABSENT.KWI", 0, 4,
                          self.path("range.bin"), [self.second])
        self.assertIn("names no ABSENT.KWI", str(caught.exception))
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_the_runtime_dvd_path_still_needs_no_companion(self) -> None:
        dvd = _fixtures.dvd_image(self.path("dvd.iso"), extents={"0.1": (1024, 3072, 6144)})
        extract_range(dvd, "0.1", 900, 64, self.path("range.bin"))
        self.assertEqual(self.written(), _fixtures.PARCEL_BYTES[900:964])

    def test_a_dvd_primary_with_companions_is_rejected(self) -> None:
        dvd = _fixtures.dvd_image(self.path("dvd.iso"), extents={"0.1": (1024, 3072, 6144)})
        with self.assertRaises(MediaError) as caught:
            extract_range(dvd, "0.1", 0, 32, self.path("range.bin"),
                          [self.second])
        self.assertIn("mmm_plus_hdd", str(caught.exception))
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_one_install_disc_is_enough_when_it_holds_the_range(self) -> None:
        report = extract_range(self.first, "REGION.KWI", 0, 32,
                               self.path("range.bin"))
        self.assertEqual(self.written(), WHOLE[:32])
        self.assertEqual(report["images"], 1)
        self.assertEqual(report["volumes"], 1)

    def test_a_range_needing_another_disc_asks_for_it(self) -> None:
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.first, "REGION.KWI", TAIL_AT, 32,
                          self.path("range.bin"))
        self.assertIn("--disc IMAGE", str(caught.exception))
        self.assertFalse(os.path.exists(self.path("range.bin")))


class InstallSourceProtectionTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.first = _fixtures.install_image(
            self.path("disc1.iso"), targets=TARGETS, carried=["REGION.000"],
            current=1,
        )
        self.second = _fixtures.install_image(
            self.path("disc2.iso"), targets=TARGETS,
            carried=["REGION.001", "REGION.002"], current=2,
        )
        self.before = {path: digest(path) for path in (self.first, self.second)}

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def assert_untouched(self) -> None:
        for path, value in self.before.items():
            self.assertEqual(digest(path), value, path)

    def test_the_primary_image_is_not_accepted_as_the_destination(self) -> None:
        with self.assertRaises(SourceOverwriteError) as caught:
            extract_range(self.first, "REGION.KWI", 0, 32, self.first,
                          [self.second])
        self.assertEqual(caught.exception.image, self.first)
        self.assert_untouched()

    def test_a_companion_image_is_not_accepted_as_the_destination(self) -> None:
        with self.assertRaises(SourceOverwriteError) as caught:
            extract_range(self.first, "REGION.KWI", MIDDLE_AT, 32,
                          self.second, [self.second])
        self.assertEqual(caught.exception.image, self.second)
        self.assert_untouched()

    def test_a_link_to_a_companion_image_is_not_accepted(self) -> None:
        alias = self.path("alias.iso")
        os.symlink(self.second, alias)
        status, out, err = run("extract", self.first, "REGION.KWI",
                               "--offset", str(MIDDLE_AT), "--length", "32",
                               "--disc", self.second, "--out", alias)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("read-only input", err)
        self.assert_untouched()
        self.assertTrue(os.path.islink(alias))


class InstallCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.first = _fixtures.install_image(
            self.path("disc1.iso"), targets=TARGETS, carried=["REGION.000"],
            current=1,
        )
        self.second = _fixtures.install_image(
            self.path("disc2.iso"), targets=TARGETS,
            carried=["REGION.001", "REGION.002"], current=2,
        )

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def test_the_command_assembles_the_range_and_reports_it(self) -> None:
        out_path = self.path("range.bin")
        status, out, err = run("extract", self.first, "REGION.KWI",
                               "--offset", str(TAIL_AT - 16),
                               "--length", "64",
                               "--disc", self.second, "--out", out_path)
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        self.assertIn("64 bytes from REGION.KWI at offset %d" % (TAIL_AT - 16), out)
        self.assertIn("(mmm_plus_hdd, 2 volumes from 2 images)", out)
        with open(out_path, "rb") as handle:
            self.assertEqual(handle.read(), WHOLE[TAIL_AT - 16:TAIL_AT + 48])

    def test_repeating_the_option_covers_a_disc_boundary(self) -> None:
        middle = _fixtures.install_image(
            self.path("middle.iso"), targets=TARGETS, carried=["REGION.001"],
            current=2,
        )
        out_path = self.path("range.bin")
        status, out, err = run("extract", self.first, "REGION.KWI",
                               "--offset", str(MIDDLE_AT - 32), "--length", "96",
                               "--disc", middle, "--disc", self.second,
                               "--out", out_path)
        self.assertEqual(status, 0, err)
        self.assertIn("2 volumes from 3 images", out)
        with open(out_path, "rb") as handle:
            self.assertEqual(handle.read(), WHOLE[MIDDLE_AT - 32:MIDDLE_AT + 64])

    def test_a_missing_volume_exits_nonzero_and_keeps_the_destination(self) -> None:
        destination = self.path("existing.bin")
        with open(destination, "wb") as handle:
            handle.write(b"kept")
        status, out, err = run("extract", self.first, "REGION.KWI",
                               "--offset", str(TAIL_AT), "--length", "32",
                               "--out", destination)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("--disc IMAGE", err)
        with open(destination, "rb") as handle:
            self.assertEqual(handle.read(), b"kept")

    def test_a_bad_checksum_exits_nonzero_without_writing(self) -> None:
        broken = _fixtures.install_image(
            self.path("broken.iso"), targets=TARGETS, carried=["REGION.001"],
            current=2, damaged={"REGION.001": zlib.compress(MIDDLE[:64])},
        )
        out_path = self.path("range.bin")
        status, out, err = run("extract", self.first, "REGION.KWI",
                               "--offset", str(MIDDLE_AT), "--length", "16",
                               "--disc", broken, "--out", out_path)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("not the declared 3072", err)
        self.assertFalse(os.path.exists(out_path))

    def test_the_manifest_of_a_companion_is_required_to_match(self) -> None:
        other = _fixtures.install_image(
            self.path("other.iso"), targets=TARGETS, carried=["REGION.001"],
            current=2, manifest=_media.install_manifest(TARGETS, label="x"),
        )
        status, out, err = run("extract", self.first, "REGION.KWI",
                               "--offset", str(MIDDLE_AT), "--length", "16",
                               "--disc", other, "--out", self.path("range.bin"))
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("different install manifest", err)
        self.assertFalse(os.path.exists(self.path("range.bin")))


if __name__ == "__main__":
    unittest.main()
