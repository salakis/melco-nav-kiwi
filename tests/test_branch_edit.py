# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import _fixtures
import _media

from melco_nav_kiwi import cli
from melco_nav_kiwi.branch_edit import add_branch, show_branch
from melco_nav_kiwi.common import DiscImage, MediaFormatError, RecordFormatError, UnsupportedRecord
from melco_nav_kiwi.common.geometry import ParcelGrid
from melco_nav_kiwi.common.manifest import parse_manifest
from melco_nav_kiwi.common.parcel import decode_parcel, encode_parcel, junction_rings
from melco_nav_kiwi.demo import t_junction_parcel
from melco_nav_kiwi.extract import extract_range
from melco_nav_kiwi.mmm_plus_index import ParcelSelector, locate_parcel
from melco_nav_kiwi.remaster import HDIUTIL


def make_index(slot_size, *, split=True):
    data = bytearray(320)
    struct.pack_into(">H", data, 0, 80)
    struct.pack_into(">HH", data, 26, 1, 1)
    struct.pack_into(">H", data, 30 + 36, 72)
    struct.pack_into(">HII", data, 144, 0, 77, 3)
    struct.pack_into(">IH", data, 154, 5, 5)
    struct.pack_into(">HH", data, 160, 0x0064, 14)
    at = 164
    if split:
        struct.pack_into(">I", data, at + 2, 16)
        struct.pack_into(">HH", data, 192, 0x0164, 14)
        at = 196
    data[at + 8:at + 12] = b"0.2\0"
    struct.pack_into(">H", data, at + 6, slot_size // 32)
    struct.pack_into(">H", data, at + 20, slot_size // 32)
    return data


class BranchCommandTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.source = [self.work / name for name in ("first.iso", "second.iso")]
        self.output = self.work / "edited"
        self.frame = encode_parcel(t_junction_parcel())
        self.slot = self.frame.ljust((len(self.frame) + 31) // 32 * 32, b"\0")
        self.index = make_index(len(self.slot))
        self.selector = ParcelSelector(0, 0, 0, 0)
        self.anchor = (0, 0, 1)
        self.tail = b"t" * (1024 - len(self.slot) - 32)
        self.points = [(2048 + i * 60, 2048 + i * 40) for i in range(8)]
        grid = ParcelGrid(0, 0, 0.25, 0.25)
        self.geojson = self.work / "branch.json"
        self.geojson.write_text(json.dumps({
            "type": "LineString", "coordinates": [grid.geojson_position(*p) for p in self.points],
        }), encoding="utf-8")
        self.write_discs()

    def write_discs(self, *, incomplete=False, mismatch=False, padded=False):
        # Cut both the old slot and index entry across their logical volume seams.
        targets = [
            ("0.2", "0.2", [("2.000", self.slot[:256]), ("2.001", self.slot[256:] + self.tail)]),
            ("PAR_MNG.ME", "PAR_MNG.ME", [("PAR_MNG.000", bytes(self.index[:207])),
                                         ("PAR_MNG.001", bytes(self.index[207:]))]),
            ("REGION.KWI", "REGION.KWI", [("REGION.000", b"x" * 2048)]),
        ]
        for at, (source, carried) in enumerate(zip(self.source, (
            ["2.000", "PAR_MNG.000", "REGION.000"],
            ["2.001", "PAR_MNG.001"] if not incomplete else ["2.001"],
        )), 1):
            label = "FIXTURE_%d" % (at if mismatch else 0)
            manifest = None
            padded_volumes = None
            if padded:
                lines = _media.install_manifest(targets, label=label).splitlines()
                for i, line in enumerate(lines):
                    fields = line.split(b"\t")
                    for j in {b"TGT": (3,), b"CPY": (3, 4, 5)}.get(fields[0], ()):
                        fields[j] = fields[j].zfill(10)
                    lines[i] = b"\t".join(fields)
                manifest = b"\r\n".join(lines) + b"\r\n"
                padded_volumes = {k: zlib.compress(v, level=0) for _, _, vols in targets for k, v in vols}
            _fixtures.install_image(source, targets=targets, carried=carried, current=at,
                                    volume_id="KIWI_TEST_%d" % at, label=label, manifest=manifest,
                                    damaged=padded_volumes)

    def add(self, anchor=None):
        return add_branch(*self.source, self.selector, anchor or self.anchor, self.geojson, self.output)

    def test_show_uses_a_split_entry_and_reports_anchor(self):
        args = ["add-branch", *map(str, reversed(self.source)), "--parcel", "0", "0", "0",
                "--subslot", "0", "--junction", "0", "0", "1", "--show"]
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(cli.main(args), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["target"], "0.2")
        self.assertEqual(data["offset"], 0)
        self.assertEqual(data["index_offset"], 196)
        self.assertEqual(data["slot_size"], len(self.slot))
        self.assertEqual(data["start"], ParcelGrid(0, 0, 0.25, 0.25).geojson_position(*self.points[0]))

    def test_direct_slot_does_not_accept_a_subslot(self):
        index = make_index(len(self.slot), split=False)
        self.assertEqual(locate_parcel(index, ParcelSelector(0, 0, 0)).index_offset, 164)
        with self.assertRaisesRegex(RecordFormatError, "unsplit"):
            locate_parcel(index, self.selector)

    def test_split_slot_needs_explicit_subslot(self):
        with self.assertRaisesRegex(RecordFormatError, "explicit subslot"):
            show_branch(*self.source, ParcelSelector(0, 0, 0), self.anchor)

    def test_rejects_wrong_anchor_without_outputs(self):
        with self.assertRaisesRegex(UnsupportedRecord, "unlinked"):
            self.add((0, 0, 0))
        self.assertFalse(self.output.exists())

    def test_unsupported_index_record_is_diagnosed(self):
        self.index[163] = 7
        self.write_discs()
        with self.assertRaisesRegex(UnsupportedRecord, "28-byte rows"):
            self.add()
        self.assertFalse(self.output.exists())

    def test_rejects_stale_basic_size(self):
        self.index[217] -= 1
        self.write_discs()
        with self.assertRaisesRegex(RecordFormatError, "match the parcel's basic size"):
            self.add()
        self.assertFalse(self.output.exists())

    def test_cli_error_for_incomplete_pair(self):
        self.write_discs(incomplete=True)
        args = ["add-branch", *map(str, self.source), "--parcel", "0", "0", "0",
                "--subslot", "0", "--junction", "0", "0", "1", "--geojson", str(self.geojson),
                "--out", str(self.output)]
        with redirect_stderr(StringIO()) as err, redirect_stdout(StringIO()) as out:
            self.assertEqual(cli.main(args), 1)
        self.assertIn("every manifest volume", err.getvalue())
        self.assertFalse(out.getvalue())
        self.assertFalse(self.output.exists())

    def test_rejects_split_table_that_aliases_main_slots(self):
        self.index[169] = 2
        self.write_discs()
        with self.assertRaisesRegex(RecordFormatError, "split parcel table lies outside"):
            self.add()
        self.assertFalse(self.output.exists())

    def test_rejects_mismatched_companion(self):
        self.write_discs(mismatch=True)
        with self.assertRaisesRegex(MediaFormatError, "identical install manifests"):
            self.add()
        self.assertFalse(self.output.exists())

    def test_layout_preserving_mode_clones_a_pair_with_padded_extents(self):
        self.write_discs(padded=True)
        args = ["add-branch", *map(str, self.source), "--parcel", "0", "0", "0",
                "--subslot", "0", "--junction", "0", "0", "1", "--geojson", str(self.geojson),
                "--preserve-layout", "--out", str(self.output)]
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(cli.main(args), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["new_slot_size"], len(self.slot) + 64)
        for i, source in enumerate(self.source, 1):
            result = self.output / ("disc%d.iso" % i)
            self.assertEqual(source.stat().st_size, result.stat().st_size)
            with DiscImage(source) as before, DiscImage(result) as after:
                self.assertEqual(before.labels, after.labels)
                self.assertEqual(before.file_size("P2006.SCE"), after.file_size("P2006.SCE"))

    def test_layout_preserving_mode_rejects_manifest_growth(self):
        with self.assertRaisesRegex(UnsupportedRecord, "manifest does not fit"):
            add_branch(*self.source, self.selector, self.anchor, self.geojson, self.output,
                       preserve_layout=True)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(shutil.which(HDIUTIL), "macOS hdiutil is unavailable")
    def test_success_with_growth_and_reversed_input(self):
        old = [path.read_bytes() for path in self.source]
        result = self.add()
        second_run = self.work / "second-run"
        replay = add_branch(*reversed(self.source), self.selector, self.anchor, self.geojson, second_run)
        self.assertEqual(result, replay)
        self.assertEqual(old, [path.read_bytes() for path in self.source])
        self.assertEqual(result["new_offset"], len(self.slot) + len(self.tail))
        self.assertEqual(result["new_slot_size"], len(self.slot) + 64)
        first, second = [self.output / name for name in ("disc1.iso", "disc2.iso")]
        with DiscImage(first) as one, DiscImage(second) as two:
            script = one.read_file("P2006.SCE")
            self.assertEqual(script, two.read_file("P2006.SCE"))
            target = parse_manifest(script).target("0.2")
            self.assertEqual(target.size, result["new_offset"] + result["new_slot_size"])
            for disc in (one, two):
                with DiscImage(second_run / Path(disc.path).name) as repeat:
                    self.assertEqual(script, repeat.read_file("P2006.SCE"))
                    for name in disc.members("MAP"):
                        self.assertEqual(disc.read_member("MAP", name), repeat.read_member("MAP", name))
        result_bytes = self.work / "result.bin"
        extract_range(first, "0.2", 0, target.size, result_bytes, [second])
        data = result_bytes.read_bytes()
        self.assertEqual(data[:result["new_offset"]], self.slot + self.tail)
        parcel = decode_parcel(data[result["new_offset"]:result["new_offset"] + len(self.frame) + 64])
        self.assertEqual(parcel.display_classes[0][-1].polyline(), tuple(self.points))
        self.assertEqual(tuple(map(len, junction_rings(parcel))), (4,))

    @unittest.skipUnless(shutil.which(HDIUTIL), "macOS hdiutil is unavailable")
    def test_failed_second_master_does_not_publish_first(self):
        with patch("melco_nav_kiwi.branch_edit.remaster_image", side_effect=(None, OSError("second failed"))):
            with self.assertRaisesRegex(OSError, "second failed"):
                self.add()
        self.assertFalse(self.output.exists())
