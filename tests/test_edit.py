# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zlib

import _fixtures
import _media

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import DiscImage, MediaFormatError
from melco_nav_kiwi.common.errors import RecordFormatError
from melco_nav_kiwi.common.manifest import inflate_volume, parse_manifest
from melco_nav_kiwi.common.parcel import encode_parcel
from melco_nav_kiwi.demo import t_junction_parcel
from melco_nav_kiwi.edit import ShapeSelector, _pack_volume, edit_road, show_shape


class EditRoadTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.parcel = encode_parcel(t_junction_parcel())
        self.first, self.second = self.work / "one.iso", self.work / "two.iso"
        self.out = self.work / "result"
        self.line = self.work / "shape.json"
        targets = [("0.2", "0.2", [("2.000", self.parcel), ("2.001", self.parcel)])]
        _fixtures.install_image(self.first, targets=targets, carried=["2.000"], current=1)
        _fixtures.install_image(
            self.second, targets=targets, carried=["2.001"], current=2,
            damaged={"2.001": zlib.compress(self.parcel, level=0)},
        )
        self.selector = ShapeSelector("0.2", len(self.parcel), 0, 0, 0)
        self.shape = show_shape(self.first, self.second, self.selector)
        self.shape["coordinates"][2][0] += 2 / 111_320
        self.line.write_text(json.dumps(self.shape))

    def test_cli_rewrites_one_volume_on_the_second_disc(self):
        originals = [path.read_bytes() for path in (self.first, self.second)]
        args = [
            "edit-road", str(self.second), str(self.first), "--target", "0.2",
            "--parcel-offset", str(len(self.parcel)), "--class", "0", "--chain", "0",
            "--link", "0", "--geojson", str(self.line), "--out", str(self.out),
        ]
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(cli.main(args), 0)
        self.assertIn("2.001 on disc 2", stdout.getvalue())
        with DiscImage(self.out / "disc1.iso") as first, DiscImage(self.out / "disc2.iso") as second:
            script = first.read_file("P2006.SCE")
            self.assertEqual(script, second.read_file("P2006.SCE"))
            target = parse_manifest(script).target("0.2")
            self.assertEqual(inflate_volume(first.read_member("MAP", "2.000"), target.volumes[0]),
                             self.parcel)
            raw = second.read_member("MAP", "2.001")
            self.assertEqual(len(raw), len(zlib.compress(self.parcel, level=0)))
            edited = inflate_volume(raw, target.volumes[1])
            self.assertEqual(len(edited), len(self.parcel))
            self.assertEqual(sum(a != b for a, b in zip(edited, self.parcel)), 2)
        shown = show_shape(self.out / "disc1.iso", self.out / "disc2.iso", self.selector)
        self.assertAlmostEqual(shown["coordinates"][2][0], self.shape["coordinates"][2][0])
        self.assertEqual(originals, [path.read_bytes() for path in (self.first, self.second)])

    def test_reject_mismatched_disc_ordinals_without_outputs(self):
        with self.assertRaisesRegex(MediaFormatError, "disc 1 and one disc 2"):
            edit_road(self.first, self.first, self.selector, self.line, self.out)
        self.assertFalse(self.out.exists())

    def test_reject_invalid_selector_without_outputs(self):
        selector = ShapeSelector("0.2", len(self.parcel), 0, 0, 1)
        with self.assertRaisesRegex(RecordFormatError, "no such link"):
            edit_road(self.first, self.second, selector, self.line, self.out)
        self.assertFalse(self.out.exists())

    def test_reject_existing_output_directory(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            edit_road(self.first, self.second, self.selector, self.line, self.out)
        self.assertEqual([], list(self.out.iterdir()))

    def test_reject_inconsistent_bridge_extent(self):
        offset = _media.ISO_CHILD_SECTOR * _media.SECTOR
        with self.second.open("r+b") as handle:
            handle.seek(offset)
            directory = handle.read(_media.SECTOR)
            record = directory.index(b"2.001") - 33
            old = int.from_bytes(directory[record + 2:record + 6], "little")
            handle.seek(offset + record + 2)
            handle.write(_media.both32(old + 1))
        with self.assertRaisesRegex(MediaFormatError, "different storage"):
            edit_road(self.first, self.second, self.selector, self.line, self.out)
        self.assertFalse(self.out.exists())


class VolumePackingTest(unittest.TestCase):
    def test_padded_streams_end_at_the_original_extent(self):
        data = bytes(range(256)) * 32
        stream = zlib.compressobj(wbits=-15)
        prefix = stream.compress(data) + stream.flush(zlib.Z_SYNC_FLUSH)
        for spare in range(2, 17):
            with self.subTest(spare=spare):
                size = len(prefix) + 6 + spare
                packed = _pack_volume(data, size)
                decoder = zlib.decompressobj()
                self.assertEqual(len(packed), size)
                self.assertEqual(decoder.decompress(packed), data)
                self.assertTrue(decoder.eof)
                self.assertEqual(decoder.unused_data, b"")
