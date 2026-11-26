# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
import tempfile
import unittest

import _fixtures
from test_display_map import network

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import DiscImage, UnsupportedMedia
from melco_nav_kiwi.common.iso9660 import shared_root_records
from melco_nav_kiwi.common.parcel import Link, LinkNode, Parcel, Pid, _encode_link, encode_parcel
from melco_nav_kiwi.dvd_display import build_display_dvd
from melco_nav_kiwi.export import export_roads

SECTOR = 2048
SLOT = 1024
TEMPLATE_SIZE = 3072


def _slot(lon, id_base):
    link = Link((LinkNode(100, 100, "start"), LinkNode(101, 101, "end")), 6)
    template = encode_parcel(Parcel(corner_lon=Pid.from_degrees(lon),
                                     display_classes=((), (link,))))
    header_size = struct.unpack_from(">H", template)[0] * 2
    header = bytearray(template[:header_size])
    road = bytearray(struct.pack(">HHBBH", 12, 0, 4, 0, 0) + b"\xff\xff\0\0" * 4)
    for cls, kind in enumerate((6, 4, 3), 1):
        struct.pack_into(">HH", road, 8 + 4 * cls, len(road) // 2, 2)
        road += b"\xe0\x02"
        for i in (0, 1):
            road += _encode_link(Link(link.nodes, kind), len(road), full_chain_header=False,
                                 link_id=id_base + 16 * cls + i)
    struct.pack_into(">H", header, 40, len(road) // 2)
    for at in (42, 48):
        empty = b"\x00\x03\xff\xff\x00\x00"
        struct.pack_into(">IH", header, at, (len(header) + len(road)) // 2, len(empty) // 2)
        road += empty
    return (header + road).ljust(SLOT, b"\0")


class DvdDisplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = self.work / "source.iso"
        self.output = self.work / "rebuilt.iso"
        self.geojson = self.work / "map.geojson"
        fixture = network()
        for road, kind in zip(fixture["features"], (3, 6, 3, 3, 4)):
            road["properties"]["road_type"] = kind
        self.geojson.write_text(json.dumps(fixture), encoding="utf-8")
        self.old_map = _slot(0, 1000) + _slot(1 / 24, 2000) + bytes(range(256)) * 4

    def write_source(self, *, contiguous=True):
        index = _fixtures.area_index([0, SLOT], SLOT, "0.1", level_stride=142)
        _fixtures.dvd_image(self.source, overrides={"0.1": self.old_map, "PAR_MNG.ME": index},
                            extents={"0.1": [SECTOR, SLOT]}, contiguous_extents=contiguous,
                            alternate_catalog=True)

    def test_relocates_and_grows_a_multi_extent_file_in_all_three_trees(self):
        self.write_source()
        original = self.source.read_bytes()
        with redirect_stdout(StringIO()) as output:
            status = cli.main(["build-display-dvd", str(self.source), "--geojson", str(self.geojson),
                               "--out", str(self.output)])
        self.assertEqual(status, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["links"], 5)
        self.assertEqual(report["seam_junctions"], 1)
        self.assertEqual(report["parcels"][0]["new_offset"], TEMPLATE_SIZE)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.output.stat().st_size, len(original))

        with DiscImage(self.output) as disc, DiscImage(self.source) as old:
            v = disc.volume
            size, extents = v.file_entry(disc.files["0.1"].block)
            self.assertEqual(len(extents), 2)
            self.assertGreater(size, TEMPLATE_SIZE)
            self.assertEqual(report["grown_files"]["0.1"]["new_size"], size)
            self.assertEqual(disc.read_file("0.1", 0, TEMPLATE_SIZE), self.old_map)
            self.assertEqual(disc.read_file("0.1", SECTOR - 12, 24),
                             self.old_map[SECTOR - 12:SECTOR + 12])
            self.assertEqual(disc.labels, old.labels)
            for name in ("ALLDATA.KWI", "ALLDATA.ME3", "LOADING.KWI"):
                self.assertEqual(disc.read_file(name), old.read_file(name))
            image = self.output.read_bytes()
            span = ((v.partition_start + extents[0][1]) * SECTOR, size)
            copies = shared_root_records(lambda at, n: image[at:at+n], {"0.1": span})
            self.assertEqual(len(copies["0.1"]), 2)

        result = export_roads(self.output, bbox=report["bbox"])
        features = result["features"]
        first = features[3]
        second = features[4]
        self.assertEqual(first["geometry"]["coordinates"][-1], second["geometry"]["coordinates"][0])
        self.assertEqual(first["properties"]["to_node"], second["properties"]["from_node"])
        self.assertEqual([f["properties"]["display_class"] for f in features], [1, 2, 3, 3, 3])

    def test_refuses_live_bytes_beyond_the_file_end(self):
        self.write_source()
        with DiscImage(self.source) as disc:
            v = disc.volume
            _, extents = v.file_entry(disc.files["0.1"].block)
            count, block = extents[-1]
            pad = (v.partition_start + block) * SECTOR + count
        with self.source.open("r+b") as handle:
            handle.seek(pad)
            handle.write(b"X")
        before = self.source.read_bytes()
        with self.assertRaisesRegex(UnsupportedMedia, "padding"):
            build_display_dvd(self.source, self.geojson, self.output)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse(self.output.exists())

    def test_refuses_a_bridge_with_disagreeing_storage(self):
        self.write_source(contiguous=False)
        with self.assertRaisesRegex(UnsupportedMedia, "contiguous ISO file extent"):
            build_display_dvd(self.source, self.geojson, self.output)
        self.assertFalse(self.output.exists())
