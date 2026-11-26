# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
import zlib

import _fixtures
import _media

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import RecordFormatError
from melco_nav_kiwi.display_map import build_display_map
from melco_nav_kiwi.export import export_roads
from melco_nav_kiwi.extract import extract_range
from melco_nav_kiwi.remaster import HDIUTIL

SLOT_SIZE = 1024
CELL_WIDTH = 1 / 24
SEAM = (CELL_WIDTH, .012)


def network():
    junction = (.030, .010)
    roads = [
        ("west", "junction", [(.020, .006), (.025, .007), junction], False),
        ("junction", "dead", [junction, (.034, .006)], False),
        ("junction", "seam", [junction, SEAM], False),
        ("seam", "east", [SEAM, (.061, .015)], False),
        ("overpass-a", "overpass-b", [(.026, .005), (.026, .015)], True),
    ]
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": points},
             "properties": {"from_node": a, "to_node": b, "bridge": bridge}}
            for a, b, points, bridge in roads
        ],
    }


class DisplayMapTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.first, self.second = (self.work / f"source{i}.iso" for i in (1, 2))
        self.geojson = self.work / "network.geojson"
        self.output = self.work / "authored"
        self.write_network(network())
        templates = [
            _fixtures.road_frame(0, (700, 500), (2700, 1300), display_class=1),
            _fixtures.road_frame(CELL_WIDTH, (1024, 2048), (4096, 2048), display_class=1, direction=2),
            _fixtures.road_frame(2 * CELL_WIDTH, (0, 2048), (3000, 2048),
                        display_class=1, direction=6, boundary_at=0),
        ]
        self.slots = [p.ljust(SLOT_SIZE, b"\0") for p in templates]
        self.index = bytes(_fixtures.area_index([0, SLOT_SIZE, 2 * SLOT_SIZE], SLOT_SIZE, "0.2"))

    def write_network(self, value):
        self.geojson.write_text(json.dumps(value), encoding="utf-8")

    def write_media(self, *, padded=True):
        content = b"".join(self.slots)
        targets = [
            ("0.2", "0.2", [("2.000", content[:512]), ("2.001", content[512:])]),
            ("PAR_MNG.ME", "PAR_MNG.ME", [("PAR_MNG.000", self.index[:173]),
                                         ("PAR_MNG.001", self.index[173:])]),
        ]
        script, volumes = None, None
        if padded:
            records = []
            for line in _media.install_manifest(targets).splitlines(keepends=True):
                fields = line.split(b"\t")
                if fields[0] == b"CPY":
                    fields[5] = fields[5].zfill(12)  # Ten decimal digits and CRLF.
                records.append(b"\t".join(fields))
            script = b"".join(records)
            volumes = {name: zlib.compress(data, level=0) for _, _, rows in targets for name, data in rows}
        _fixtures.install_image(self.first, targets=targets, carried=["2.000", "PAR_MNG.000"],
                                manifest=script, damaged=volumes, volume_id="KIWI_SOURCE_1")
        _fixtures.install_image(self.second, targets=targets, carried=["2.001", "PAR_MNG.001"],
                                manifest=script, damaged=volumes, current=2, volume_id="KIWI_SOURCE_2")

    def output_discs(self):
        return tuple(self.output / f"disc{i}.iso" for i in (1, 2))

    def assert_network(self, result):
        self.assertEqual(result["kiwi"]["coverage"]["seam_junctions"], 1)
        features = result["features"]
        self.assertEqual(len(features), 5)
        props = [f["properties"] for f in features]
        self.assertEqual(props[0]["to_node"], props[1]["from_node"])
        self.assertEqual(props[0]["to_node"], props[2]["from_node"])
        self.assertEqual(props[2]["to_node"], props[4]["from_node"])
        self.assertNotEqual(props[2]["to_source_node"], props[4]["from_source_node"])
        self.assertEqual(features[2]["geometry"]["coordinates"][-1],
                         features[4]["geometry"]["coordinates"][0])
        self.assertEqual(props[3]["shape_flags"], 1)
        self.assertEqual(len({end for p in props for end in (p["from_node"], p["to_node"])}), 7)

    def test_preserving_layout_builds_verified_network_and_detaches_old_neighbor(self):
        self.write_media()
        original = [p.read_bytes() for p in (self.first, self.second)]
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(cli.main([
                "build-display-map", str(self.second), str(self.first), "--geojson",
                str(self.geojson), "--out", str(self.output), "--preserve-layout",
            ]), 0)
        report = json.loads(out.getvalue())
        one, two = self.output_discs()
        result = export_roads(one, discs=[two], bbox=tuple(report["bbox"]))
        self.assert_network(result)
        self.assertEqual(report["detached_boundary_arms"], 1)
        self.assertEqual(original, [p.read_bytes() for p in (self.first, self.second)])

        # The original road outside the authored area stays in place. Its old
        # boundary link to the replaced road is now a separate endpoint.
        boundary = 2 * CELL_WIDTH
        outside = (boundary + .001, .008, boundary + .002, .012)
        before = export_roads(self.first, discs=[self.second], bbox=outside)
        after = export_roads(one, discs=[two], bbox=outside)
        self.assertEqual(before["features"][0]["geometry"], after["features"][0]["geometry"])
        self.assertEqual(before["kiwi"]["coverage"]["unresolved_boundary_nodes"], 1)
        self.assertEqual(after["kiwi"]["coverage"]["unresolved_boundary_nodes"], 0)

        road_file = self.work / "authored.kiwi"
        extract_range(one, "0.2", 0, SLOT_SIZE, road_file, [two])
        slot = road_file.read_bytes()
        head, = struct.unpack_from(">H", slot, 0)
        self.assertEqual(struct.unpack_from(">H", slot, head * 2 + 2)[0], 1)
        self.assertEqual(struct.unpack_from(">IH", slot, 42), (0xFFFFFFFF, 0))
        self.assertFalse(any(slot[report["parcels"][0]["new_size"]:]))

    @unittest.skipUnless(shutil.which(HDIUTIL), "macOS hdiutil is unavailable")
    def test_remastered_pair_reopens(self):
        self.write_media(padded=False)
        report = build_display_map(self.first, self.second, self.geojson, self.output)
        one, two = self.output_discs()
        self.assert_network(export_roads(two, discs=[one], bbox=report["bbox"]))

    def test_inconsistent_endpoint_identity_leaves_no_output(self):
        self.write_media()
        broken = network()
        broken["features"][1]["geometry"]["coordinates"][0] = (.031, .010)
        self.write_network(broken)
        with self.assertRaisesRegex(RecordFormatError, "inconsistent coordinates"):
            build_display_map(self.first, self.second, self.geojson, self.output, preserve_layout=True)
        self.assertFalse(self.output.exists())

    def test_requires_a_seam_node(self):
        self.write_media()
        broken = network()
        broken["features"][3]["properties"]["from_node"] = "other side"
        self.write_network(broken)
        with self.assertRaisesRegex(RecordFormatError, "shared node"):
            build_display_map(self.first, self.second, self.geojson, self.output, preserve_layout=True)
        self.assertFalse(self.output.exists())
