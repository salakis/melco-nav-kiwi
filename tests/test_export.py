# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import struct
import tempfile
import unittest

import _fixtures

from melco_nav_kiwi import cli
from melco_nav_kiwi.common.geometry import ParcelGrid
from melco_nav_kiwi.common.parcel import Link, LinkNode, Parcel, Pid, encode_parcel
from melco_nav_kiwi.common.parcel_index import ParcelSelector, read_parcel_entry
from melco_nav_kiwi.demo import t_junction_parcel
from melco_nav_kiwi.export import export_roads


def aligned(frame):
    return frame + bytes((-len(frame)) % 32)


class ExportTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.image = self.work / "image.iso"
        self.companion = self.work / "other.iso"
        self.demo = t_junction_parcel()
        self.frame = aligned(encode_parcel(self.demo))
        self.grid = ParcelGrid(0, 0, 0.25, 0.25)

    def dvd(self, frame=None, stride=114, offset=32, split=False):
        frame = self.frame if frame is None else frame
        index = _fixtures.parcel_index(len(frame), target="0.1", split=split,
                                       level_stride=stride, offset=offset)
        return self.write_dvd(index, bytes(32) + frame)

    def write_dvd(self, index, data):
        return _fixtures.dvd_image(self.image, overrides={"PAR_MNG.ME": index, "0.1": data},
                                   extents={"0.1": [96, len(data) - 96]})

    def hdd(self):
        index = _fixtures.parcel_index(len(self.frame))
        index_parts = [("PAR_MNG.000", index[:207]), ("PAR_MNG.001", index[207:])]
        parcel_parts = [("2.000", self.frame[:192]), ("2.001", self.frame[192:])]
        targets = [("PAR_MNG.ME", "PAR_MNG.ME", index_parts), ("0.2", "0.2", parcel_parts)]
        _fixtures.install_image(self.image, targets=targets, carried=["PAR_MNG.000", "2.000"])
        _fixtures.install_image(self.companion, targets=targets,
                                carried=["PAR_MNG.001", "2.001"], current=2)

    def capture(self, *args):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            status = cli.main(["export-roads", str(self.image), "--parcel", "0", "0", "0", *args])
        return status, out.getvalue(), err.getvalue()

    def test_dvd_export_crosses_allocation_boundary_and_keeps_junction(self):
        self.dvd()
        before = self.image.read_bytes()
        status, output, errors = self.capture()
        self.assertEqual((status, errors), (0, ""))
        result = json.loads(output)
        self.assertEqual(result["type"], "FeatureCollection")
        self.assertEqual(result["kiwi"]["target"], "0.1")
        self.assertEqual(result["kiwi"]["offset"], 32)
        self.assertEqual(result["kiwi"]["coverage"]["exported_links"], 3)
        junction = self.grid.geojson_position(2048, 2048)
        node_ids = set()
        for feature, link in zip(result["features"], self.demo.display_classes[0]):
            coordinates = feature["geometry"]["coordinates"]
            self.assertEqual(coordinates, [self.grid.geojson_position(*p) for p in link.polyline()])
            self.assertEqual(feature["properties"]["road_type"], link.road_type)
            end = "from_node" if coordinates[0] == junction else "to_node"
            node_ids.add(feature["properties"][end])
        self.assertEqual(len(node_ids), 1)
        self.assertEqual(self.capture()[1], output)
        self.assertEqual(self.image.read_bytes(), before)

    def test_runtime_variant_uses_actual_road_type_and_exports_straight_link(self):
        link = Link((LinkNode(100, 200, "start"), LinkNode(240, 350, "end")), 6)
        frame = bytearray(encode_parcel(Parcel(display_classes=((link,),), intersection_total=0)))
        road = struct.unpack_from(">H", frame)[0] * 2
        chain = road + struct.unpack_from(">H", frame, road + 8)[0] * 2 + 2
        frame[40:42] = (struct.unpack_from(">H", frame, 40)[0] - 1).to_bytes(2, "big")
        frame[chain:chain + 2] = (struct.unpack_from(">H", frame, chain)[0] - 1).to_bytes(2, "big")
        frame[chain + 3] -= 1
        del frame[chain + 12:chain + 14]
        self.dvd(aligned(frame), stride=142)
        result = export_roads(self.image, ParcelSelector(0, 0, 0))
        self.assertEqual(result["kiwi"]["level_stride"], 142)
        [feature] = result["features"]
        self.assertEqual(feature["properties"]["road_type"], 6)
        self.assertEqual(feature["geometry"]["coordinates"],
                         [self.grid.geojson_position(*p) for p in link.polyline()])

    def test_install_set_reads_split_slot_in_both_disc_orders(self):
        self.hdd()
        before = [p.read_bytes() for p in (self.image, self.companion)]
        status, output, error = self.capture("--subslot", "0", "--disc", str(self.companion))
        self.assertEqual((status, error), (0, ""))
        self.image, self.companion = self.companion, self.image
        self.assertEqual(self.capture("--subslot", "0", "--disc", str(self.companion))[1], output)
        result = json.loads(output)
        self.assertEqual(result["kiwi"]["profile"], "mmm_plus_hdd")
        self.assertEqual(result["kiwi"]["index_offset"], 196)
        self.assertEqual(len(result["features"]), 3)
        self.assertEqual(before, [p.read_bytes() for p in (self.companion, self.image)])

    def test_reports_missing_companion_and_split_selector(self):
        self.hdd()
        cases = [((), "companion"), (("--disc", str(self.companion)), "explicit subslot")]
        for args, message in cases:
            with self.subTest(message=message):
                status, output, errors = self.capture(*args)
                self.assertEqual((status, output), (1, ""))
                self.assertIn(message, errors)

    def test_reports_unsupported_stride_and_null_slot(self):
        data = bytes(32) + self.frame
        unsupported = _fixtures.parcel_index(len(self.frame), split=False, level_stride=116)
        null = _fixtures.parcel_index(len(self.frame), split=False)
        struct.pack_into(">I", null, 166, 0xFFFFFFFF)
        for index, message in ((unsupported, "unsupported parcel index level stride"),
                               (null, "parcel slot is empty")):
            with self.subTest(message=message):
                self.write_dvd(index, data)
                status, output, errors = self.capture()
                self.assertEqual((status, output), (1, ""))
                self.assertIn(message, errors)

    def test_rejects_slot_that_exceeds_logical_file(self):
        self.dvd(offset=2048)
        status, out, error = self.capture()
        self.assertEqual((status, out), (1, ""))
        self.assertIn("slot exceeds the logical map file", error)

    def test_skips_a_link_outside_the_ordinary_grid(self):
        frame = bytearray(self.frame)
        road = struct.unpack_from(">H", frame)[0] * 2
        chain = road + struct.unpack_from(">H", frame, road + 8)[0] * 2 + 2
        struct.pack_into(">H", frame, chain + 16 + 2, 4096)
        self.dvd(frame)
        report = export_roads(self.image, ParcelSelector(0, 0, 0))
        stats = report["kiwi"]["coverage"]
        self.assertEqual(stats["exported_links"], 2)
        self.assertEqual(stats["skipped_links"], {"outside_ordinary_parcel_grid": 1})

    def test_reports_unsupported_geographic_range_separately(self):
        parcel = replace(self.demo, corner_lon=Pid.from_degrees(180))
        self.dvd(aligned(encode_parcel(parcel)))
        stats = export_roads(self.image, ParcelSelector(0, 0, 0))["kiwi"]["coverage"]
        self.assertEqual(stats["skipped_links"], {"outside_supported_geographic_range": 3})

    def test_coincident_nodes_without_references_stay_distinct(self):
        first = Link((LinkNode(100, 200, "start"), LinkNode(240, 350, "end")))
        second = Link((LinkNode(240, 350, "start"), LinkNode(300, 310, "end")))
        self.dvd(aligned(encode_parcel(Parcel(display_classes=((first, second),),
                                             intersection_total=0))))
        one, two = export_roads(self.image, ParcelSelector(0, 0, 0))["features"]
        self.assertEqual(one["geometry"]["coordinates"][-1], two["geometry"]["coordinates"][0])
        self.assertNotEqual(one["properties"]["to_node"], two["properties"]["from_node"])

    def test_incoming_reference_does_not_change_closed_ring_membership(self):
        links = tuple(Link((LinkNode(240, 350, "start", (0, reference, 0)),
                            LinkNode(300 + i, 310, "end")))
                      for i, reference in enumerate((1, 2, 1)))
        self.dvd(aligned(encode_parcel(Parcel(display_classes=(links,)))))
        result = export_roads(self.image, ParcelSelector(0, 0, 0))
        incoming, first, second = (f["properties"]["from_node"] for f in result["features"])
        self.assertEqual(first, second)
        self.assertNotEqual(incoming, first)
        self.assertEqual(result["kiwi"]["coverage"]["unresolved_same_node_references"], 1)

    def test_index_reader_reads_only_selected_management_block(self):
        index = _fixtures.parcel_index(len(self.frame), split=False) + bytes(2000)
        reads = []

        def read(offset, length):
            reads.append((offset, length))
            return index[offset:offset + length]

        entry = read_parcel_entry(read, len(index), ParcelSelector(0, 0, 0))
        self.assertEqual(entry.index_offset, 164)
        self.assertEqual(reads, [(0, 68), (0, 160), (160, 160)])
