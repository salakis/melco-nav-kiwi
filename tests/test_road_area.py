# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

import _fixtures

from melco_nav_kiwi import cli
from melco_nav_kiwi.common.errors import RecordFormatError
from melco_nav_kiwi.common.road_area import intersects
from melco_nav_kiwi.export import export_roads


CELL_WIDTH = 1 / 24
CROSSING_LAT = 1 / 96
BBOX = (CELL_WIDTH - .001, CROSSING_LAT - .001, CELL_WIDTH + .001, CROSSING_LAT + .001)


class RoadAreaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.image = Path(temp.name, "source.iso")
        self.companion = Path(temp.name, "companion.iso")
        self.west = _fixtures.road_frame(0, (1024, 2048), (4096, 2048), direction=2)
        self.east = _fixtures.road_frame(CELL_WIDTH, (0, 2048), (3000, 2048),
                                direction=6, boundary_at=0)

    def dvd(self, slots, frames):
        target = "0.1"
        overrides = {"PAR_MNG.ME": _fixtures.area_index(slots, len(frames[0]), target), target: b"".join(frames)}
        _fixtures.dvd_image(self.image, overrides=overrides)

    def assert_crossing(self, result):
        first, second = (feature["properties"] for feature in result["features"])
        self.assertEqual(first["to_node"], second["from_node"])
        self.assertNotEqual(first["to_source_node"], second["from_source_node"])
        self.assertNotEqual(first["source_parcel"], second["source_parcel"])
        first_shape, second_shape = (f["geometry"]["coordinates"] for f in result["features"])
        self.assertEqual(first_shape[-1], second_shape[0])
        self.assertEqual(result["kiwi"]["coverage"]["seam_junctions"], 1)
        self.assertEqual(result["kiwi"]["coverage"]["unresolved_boundary_nodes"], 0)

    def test_dvd_bbox_keeps_whole_source_links_and_joins_the_seam(self):
        self.dvd([0, len(self.west)], [self.west, self.east])
        original = self.image.read_bytes()
        with redirect_stdout(StringIO()) as out:
            status = cli.main(["export-roads", str(self.image), "--bbox", *map(str, BBOX)])
        self.assertEqual(status, 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result, export_roads(self.image, bbox=BBOX))
        self.assert_crossing(result)
        first, second = (feature["geometry"]["coordinates"] for feature in result["features"])
        self.assertLess(first[0][0], BBOX[0])
        self.assertGreater(second[-1][0], BBOX[2])
        self.assertEqual(self.image.read_bytes(), original)

    def test_mmm_plus_reads_crossing_from_two_installed_volumes(self):
        target = "0.2"
        index = _fixtures.area_index([0, len(self.west)], len(self.west), target)
        targets = [("PAR_MNG.ME", "PAR_MNG.ME", [("PAR_MNG.000", index)]),
                   (target, target, [("2.000", self.west), ("2.001", self.east)])]
        _fixtures.install_image(self.image, targets=targets, carried=["PAR_MNG.000", "2.000"])
        _fixtures.install_image(self.companion, targets=targets, carried=["2.001"], current=2)
        result = export_roads(self.image, discs=[self.companion], bbox=BBOX)
        self.assert_crossing(result)
        self.assertEqual(result, export_roads(self.companion, discs=[self.image], bbox=BBOX))

    def test_coincident_endpoints_without_a_closed_reference_ring_remain_separate(self):
        east = _fixtures.road_frame(CELL_WIDTH, (0, 2048), (3000, 2048))
        self.dvd([0, len(self.west)], [self.west, east])
        result = export_roads(self.image, bbox=BBOX)
        first, second = (f["properties"] for f in result["features"])
        self.assertNotEqual(first["to_node"], second["from_node"])
        self.assertEqual(result["kiwi"]["coverage"]["seam_junctions"], 0)
        self.assertEqual(result["kiwi"]["coverage"]["unresolved_boundary_nodes"], 1)

    def test_split_siblings_use_parent_coordinates_and_empty_subslots_are_skipped(self):
        west = _fixtures.road_frame(0, (100, 1000), (2048, 1000), layout=0x4100, direction=2)
        east = _fixtures.road_frame(0, (2048, 1000), (3000, 1000), layout=0x4101,
                           direction=6, boundary_at=0)
        self.dvd([(0, len(west), None, None)], [west, east])
        result = export_roads(self.image, bbox=(.020, .004, .022, .006))
        self.assert_crossing(result)
        self.assertEqual([p["parcel"]["subslot"] for p in result["kiwi"]["parcels"]], [0, 1])
        one_child = export_roads(self.image, bbox=(.024, .004, .026, .006))
        self.assertEqual([p["parcel"]["subslot"] for p in one_child["kiwi"]["parcels"]], [1])

    def test_integrated_aliases_emit_each_link_once(self):
        frame = _fixtures.road_frame(0, (1024, 2048), (0x2000 | 3072, 2048), layout=0x8001)
        self.dvd([0, 0], [frame])
        result = export_roads(self.image, bbox=BBOX)
        [feature] = result["features"]
        self.assertEqual(feature["geometry"]["coordinates"][-1][0], 7 / 96)
        self.assertEqual(result["kiwi"]["coverage"]["duplicate_index_entries"], 1)
        from_east = export_roads(self.image, bbox=(.044, .009, .046, .012))
        self.assertEqual([f["id"] for f in from_east["features"]], [feature["id"]])

    def test_empty_area_and_invalid_range(self):
        self.dvd([0, None], [self.west])
        empty = export_roads(self.image, bbox=(10, 10, 11, 11))
        self.assertEqual(empty["features"], [])
        self.assertEqual(empty["kiwi"]["parcels"], [])
        self.assertFalse(export_roads(self.image, bbox=(.05, .001, .07, .01))["features"])
        for invalid in ((1, 0, 0, 1), (0, 0, float("inf"), 1), (-181, 0, 0, 1)):
            with self.subTest(invalid=invalid), self.assertRaises(RecordFormatError):
                export_roads(self.image, bbox=invalid)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            cli.main(["export-roads", str(self.image), "--bbox", "0", "0", "1", "1",
                      "--subslot", "0"])
        self.assertEqual(error.exception.code, 2)

    def test_segment_filter_keeps_crossing_without_contained_vertices(self):
        box = (0, 0, 1, 1)
        self.assertTrue(intersects([[-1, .5], [2, .5]], box))
        self.assertTrue(intersects([[-1, 0], [0, 0]], box))
        self.assertFalse(intersects([[-1, .5], [.5, 2]], box))
        self.assertFalse(intersects([[-1, 2], [2, 2]], box))

    def test_wide_bbox_fails_before_reading_management_blocks(self):
        self.dvd([None] * 65, [self.west])
        with self.assertRaisesRegex(RecordFormatError, "64 level-zero cells"):
            export_roads(self.image, bbox=(0, 0, 65 / 24, 1 / 48))
