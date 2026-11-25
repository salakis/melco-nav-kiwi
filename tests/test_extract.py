# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the one-command logical file extractor.

Every image is generated here: the map files are byte patterns and the
ranges are chosen so a read has to cross an allocation extent boundary.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import _fixtures

from melco_nav_kiwi import cli, extract
from melco_nav_kiwi.common import (
    MediaError,
    MediaFormatError,
    SourceOverwriteError,
    UnsupportedMedia,
)
from melco_nav_kiwi.extract import extract_range

EXTENTS = {"0.1": (1024, 3072, 6144)}
FILE_NAME = "0.1"


def digest(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def run(*arguments: str):
    """Run the CLI and capture its streams and exit status."""
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(arguments))
    return status, out.getvalue(), err.getvalue()


class ExtractRangeTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.image = _fixtures.dvd_image(
            self.path("dvd.iso"), extents=EXTENTS
        )

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def written(self, name: str = "range.bin") -> bytes:
        with open(self.path(name), "rb") as handle:
            return handle.read()

    def test_a_range_across_extent_boundaries_matches_the_source(self) -> None:
        report = extract_range(self.image, FILE_NAME, 900, 5000,
                               self.path("range.bin"))
        self.assertEqual(self.written(), _fixtures.PARCEL_BYTES[900:5900])
        self.assertEqual(report["file"], FILE_NAME)
        self.assertEqual(report["offset"], 900)
        self.assertEqual(report["length"], 5000)
        self.assertEqual(report["profile"], "mmm_dvd")

    def test_the_offset_is_relative_to_the_logical_file(self) -> None:
        # The second extent alone starts at logical offset 1024.
        extract_range(self.image, FILE_NAME, 1024, 3072, self.path("second.bin"))
        self.assertEqual(self.written("second.bin"),
                         _fixtures.PARCEL_BYTES[1024:4096])
        extract_range(self.image, FILE_NAME, 0,
                      len(_fixtures.PARCEL_BYTES), self.path("whole.bin"))
        self.assertEqual(self.written("whole.bin"), _fixtures.PARCEL_BYTES)

    def test_a_missing_file_is_reported(self) -> None:
        with self.assertRaises(MediaFormatError) as caught:
            extract_range(self.image, "ABSENT.KWI", 0, 4, self.path("range.bin"))
        self.assertIn("ABSENT.KWI", str(caught.exception))
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_a_runtime_dvd_rejects_companion_discs(self) -> None:
        hdd = _fixtures.hdd_image(self.path("hdd.iso"))
        with self.assertRaises(UnsupportedMedia) as caught:
            extract_range(self.image, FILE_NAME, 0, 4, self.path("range.bin"),
                          [hdd])
        error = caught.exception
        self.assertIn("mmm_dvd", str(error))
        self.assertIn("mmm_plus_hdd", str(error))
        self.assertEqual(error.details["loader_families"], ["CUP28"])
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_a_range_past_the_file_end_is_rejected(self) -> None:
        size = len(_fixtures.PARCEL_BYTES)
        for offset, length in ((size - 2, 4), (size + 1, 0), (0, size + 1)):
            with self.subTest(offset=offset, length=length):
                with self.assertRaises(MediaFormatError) as caught:
                    extract_range(self.image, FILE_NAME, offset, length,
                                  self.path("range.bin"))
                self.assertIn("past its end", str(caught.exception))
                self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_an_empty_range_at_the_end_is_allowed(self) -> None:
        report = extract_range(self.image, FILE_NAME,
                               len(_fixtures.PARCEL_BYTES), 0,
                               self.path("empty.bin"))
        self.assertEqual(report["length"], 0)
        self.assertEqual(self.written("empty.bin"), b"")

    def test_a_negative_range_is_rejected(self) -> None:
        for offset, length in ((-1, 4), (0, -1)):
            with self.subTest(offset=offset, length=length):
                with self.assertRaises(MediaFormatError):
                    extract_range(self.image, FILE_NAME, offset, length,
                                  self.path("range.bin"))
                self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_a_failed_read_leaves_the_destination_alone(self) -> None:
        # The third extent ends one block before the image, so cutting two
        # blocks removes map data while the file entry still declares 10240.
        size = os.path.getsize(self.image)
        os.truncate(self.image, size - 2 * 2048)
        with self.assertRaises(MediaError):
            extract_range(self.image, FILE_NAME, 0,
                          len(_fixtures.PARCEL_BYTES), self.path("range.bin"))
        self.assertFalse(os.path.exists(self.path("range.bin")))
        destination = self.path("existing.bin")
        with open(destination, "wb") as handle:
            handle.write(b"kept")
        with self.assertRaises(MediaError):
            extract_range(self.image, FILE_NAME, 0,
                          len(_fixtures.PARCEL_BYTES), destination)
        self.assertEqual(self.written("existing.bin"), b"kept")
        self.assertEqual(sorted(os.listdir(self.directory)),
                         ["dvd.iso", "existing.bin"])

    def test_a_range_inside_the_intact_extents_still_reads(self) -> None:
        size = os.path.getsize(self.image)
        os.truncate(self.image, size - 2 * 2048)
        extract_range(self.image, FILE_NAME, 0, 8000, self.path("head.bin"))
        self.assertEqual(self.written("head.bin"), _fixtures.PARCEL_BYTES[:8000])


class SourceProtectionTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.image = _fixtures.dvd_image(
            self.path("dvd.iso"), extents=EXTENTS
        )
        self.before = digest(self.image)

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def assert_untouched(self) -> None:
        self.assertEqual(digest(self.image), self.before)

    def test_the_source_image_is_not_accepted_as_the_destination(self) -> None:
        with self.assertRaises(SourceOverwriteError) as caught:
            extract_range(self.image, FILE_NAME, 0, 64, self.image)
        self.assertEqual(caught.exception.image, self.image)
        self.assertIn("read-only input", str(caught.exception))
        self.assert_untouched()

    def test_another_spelling_of_the_source_is_rejected(self) -> None:
        spelled = os.path.join(self.directory, ".", "nested", "..", "dvd.iso")
        with self.assertRaises(SourceOverwriteError):
            extract_range(self.image, FILE_NAME, 0, 64, spelled)
        self.assert_untouched()

    def test_a_symbolic_link_to_the_source_is_rejected(self) -> None:
        alias = self.path("alias.iso")
        os.symlink(self.image, alias)
        with self.assertRaises(SourceOverwriteError) as caught:
            extract_range(self.image, FILE_NAME, 0, 64, alias)
        self.assertEqual(caught.exception.image, self.image)
        self.assertIn("read-only input", str(caught.exception))
        self.assert_untouched()
        self.assertTrue(os.path.islink(alias))

    def test_a_hard_link_to_the_source_is_rejected(self) -> None:
        alias = self.path("hard.iso")
        os.link(self.image, alias)
        with self.assertRaises(SourceOverwriteError) as caught:
            extract_range(self.image, FILE_NAME, 0, 64, alias)
        # A hard link has its own name, so the inode comparison rejects it.
        self.assertIn("link to the source image", str(caught.exception))
        self.assert_untouched()
        with open(alias, "rb") as handle:
            self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), self.before)

    def test_the_command_reports_the_protected_source(self) -> None:
        status, out, err = run("extract", self.image, FILE_NAME,
                               "--offset", "0", "--length", "64",
                               "--out", self.image)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("read-only input", err)
        self.assertIn(self.image, err)
        self.assertEqual(sorted(os.listdir(self.directory)), ["dvd.iso"])
        self.assert_untouched()

    def test_a_link_named_on_the_command_line_is_reported(self) -> None:
        alias = self.path("alias.iso")
        os.symlink(self.image, alias)
        status, out, err = run("extract", self.image, FILE_NAME,
                               "--offset", "0", "--length", "64",
                               "--out", alias)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("read-only input", err)
        self.assert_untouched()


class UnknownProfileTest(unittest.TestCase):
    def test_a_profile_without_a_reader_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image = _fixtures.dvd_image(
                os.path.join(directory, "dvd.iso"), extents=EXTENTS
            )
            real = extract.identify

            def identify(media):
                _profile, catalog = real(media)
                return SimpleNamespace(key="future_profile",
                                       title="Future media"), catalog

            with mock.patch.object(extract, "identify", identify):
                with self.assertRaises(UnsupportedMedia) as caught:
                    extract_range(image, FILE_NAME, 0, 64,
                                  os.path.join(directory, "range.bin"))
            self.assertIn("future_profile", str(caught.exception))
            self.assertFalse(os.path.exists(os.path.join(directory, "range.bin")))


class ExtractCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.image = _fixtures.dvd_image(
            self.path("dvd.iso"), extents=EXTENTS
        )

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def test_the_command_writes_the_range_and_reports_it(self) -> None:
        out_path = self.path("range.bin")
        status, out, err = run("extract", self.image, FILE_NAME,
                               "--offset", "1024", "--length", "64",
                               "--out", out_path)
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        self.assertIn("64 bytes from 0.1 at offset 1024", out)
        self.assertIn(self.image, out)
        with open(out_path, "rb") as handle:
            self.assertEqual(handle.read(), _fixtures.PARCEL_BYTES[1024:1088])

    def test_a_missing_file_exits_nonzero_without_writing(self) -> None:
        out_path = self.path("range.bin")
        status, out, err = run("extract", self.image, "ABSENT.KWI",
                               "--offset", "0", "--length", "4",
                               "--out", out_path)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("no ABSENT.KWI file", err)
        self.assertFalse(os.path.exists(out_path))

    def test_a_runtime_dvd_rejects_companions_with_the_families(self) -> None:
        hdd = _fixtures.hdd_image(self.path("hdd.iso"))
        out_path = self.path("range.bin")
        status, out, err = run("extract", self.image, FILE_NAME,
                               "--offset", "0", "--length", "4",
                               "--disc", hdd, "--out", out_path)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("mmm_plus_hdd", err)
        self.assertIn("loader families: CUP28", err)
        self.assertFalse(os.path.exists(out_path))

    def test_a_range_past_the_end_exits_nonzero(self) -> None:
        status, out, err = run("extract", self.image, FILE_NAME,
                               "--offset", "10238", "--length", "4",
                               "--out", self.path("range.bin"))
        self.assertEqual(status, 1)
        self.assertIn("past its end", err)
        self.assertFalse(os.path.exists(self.path("range.bin")))

    def test_a_failed_read_keeps_an_existing_destination(self) -> None:
        destination = self.path("existing.bin")
        with open(destination, "wb") as handle:
            handle.write(b"kept")
        os.truncate(self.image, os.path.getsize(self.image) - 2 * 2048)
        status, out, err = run("extract", self.image, FILE_NAME,
                               "--offset", "0", "--length",
                               str(len(_fixtures.PARCEL_BYTES)),
                               "--out", destination)
        self.assertEqual(status, 1)
        self.assertNotEqual(err, "")
        with open(destination, "rb") as handle:
            self.assertEqual(handle.read(), b"kept")


if __name__ == "__main__":
    unittest.main()
