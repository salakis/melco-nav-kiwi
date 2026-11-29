# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the OSM to MMM+ installation-pair command.

These cover the decisions the command makes before it writes any media:
which dead ends it routes between, which way the detour variant removes,
which route region it replaces, and what it refuses.  The media-level path
is exercised by ``test_osm.py`` for the input and ``test_route_author.py``
for the frame; a synthetic routed installation pair is not part of the
generated fixtures yet.
"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from melco_nav_kiwi import cli
from melco_nav_kiwi.build_osm import (
    INDEX_SIZE_OFFSETS, _cheapest, _detour_way, _endpoints, _gate, _locate, _span_patches,
)
from melco_nav_kiwi.common import MediaFormatError, RecordFormatError, UnsupportedRecord
from melco_nav_kiwi.common.display_roads import SourceRoad
from melco_nav_kiwi.common.osm import read_osm
from melco_nav_kiwi.common.route_region import RegionTable

import test_route_validate

NODES = """
  <node id="1" lat="0.0090" lon="0.0080"/>
  <node id="2" lat="0.0120" lon="0.0080"/>
  <node id="3" lat="0.0140" lon="0.0080"/>
  <node id="4" lat="0.0130" lon="0.0130"/>
  <node id="5" lat="0.0160" lon="0.0080"/>
  <node id="6" lat="0.0190" lon="0.0080"/>
"""

WAYS = """
  <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/></way>
  <way id="11"><nd ref="2"/><nd ref="3"/><tag k="highway" v="primary"/></way>
  <way id="12"><nd ref="3"/><nd ref="5"/><tag k="highway" v="primary"/></way>
  <way id="13"><nd ref="2"/><nd ref="4"/><tag k="highway" v="primary"/></way>
  <way id="14"><nd ref="4"/><nd ref="5"/><tag k="highway" v="primary"/></way>
  <way id="15"><nd ref="5"/><nd ref="6"/><tag k="highway" v="primary"/></way>
"""


def document(ways=WAYS, nodes=NODES, extra=""):
    return ('<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">'
            + nodes + ways + extra + "</osm>")


def network(text=None):
    return read_osm(text or document())


def roads_of(item):
    return [SourceRoad(road.points, road.ends, road.road_type, road.bridge)
            for road in item.roads]


def directions_of(item):
    return {road.ends: road.direction for road in item.roads}


class DetourChoiceTest(unittest.TestCase):
    def test_the_two_dead_ends_are_the_route_endpoints(self) -> None:
        self.assertEqual(_endpoints(roads_of(network())), ("1", "6"))

    def test_a_third_dead_end_is_refused(self) -> None:
        text = document(ways=WAYS + """
  <way id="30"><nd ref="2"/><nd ref="9"/><tag k="highway" v="primary"/></way>
""", nodes=NODES + '  <node id="9" lat="0.0110" lon="0.0110"/>\n')
        with self.assertRaisesRegex(UnsupportedRecord, "exactly two dead ends"):
            _endpoints(roads_of(network(text)))

    def test_the_highest_way_on_the_cheapest_route_is_removed(self) -> None:
        item = network()
        roads = roads_of(item)
        removed = _detour_way(item, roads, directions_of(item), "1", "6", None)
        self.assertEqual(removed, 12)

    def test_removing_the_only_connection_is_refused(self) -> None:
        text = document(nodes="""
  <node id="1" lat="0.0090" lon="0.0080"/>
  <node id="2" lat="0.0190" lon="0.0085"/>
""", ways="""
  <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/></way>
""")
        item = network(text)
        with self.assertRaisesRegex(UnsupportedRecord, "only connection"):
            _detour_way(item, roads_of(item), directions_of(item), "1", "2", None)

    def test_an_explicit_way_is_used_and_off_route_ones_refused(self) -> None:
        item = network()
        roads = roads_of(item)
        self.assertEqual(_detour_way(item, roads, directions_of(item), "1", "6", 11), 11)
        with self.assertRaisesRegex(UnsupportedRecord, "not on the cheapest route"):
            _detour_way(item, roads, directions_of(item), "1", "6", 14)
        with self.assertRaisesRegex(UnsupportedRecord, "no route"):
            _detour_way(item, roads, directions_of(item), "1", "6", 10)
        with self.assertRaisesRegex(RecordFormatError, "no way 99"):
            _detour_way(item, roads, directions_of(item), "1", "6", 99)

    def test_a_one_way_arm_still_yields_a_detour(self) -> None:
        text = document(ways=WAYS.replace(
            '<way id="11">', '<way id="11"><tag k="oneway" v="yes"/>').replace(
            '<nd ref="2"/><nd ref="3"/><tag k="highway" v="primary"/></way>',
            '<nd ref="2"/><nd ref="3"/><tag k="highway" v="primary"/></way>'))
        item = network(text)
        roads = roads_of(item)
        self.assertEqual(directions_of(item)[("2", "3")], "forward")
        self.assertEqual(_detour_way(item, roads, directions_of(item), "1", "6", None), 12)


class SpanPatchTest(unittest.TestCase):
    def entry(self, record=b"\x00" * 28):
        class Entry:
            index_offset = 4096
            target = "0.2"
            offset = 8192
        Entry.record = record
        return Entry()

    def test_both_size_words_and_the_parcel_span_are_rewritten(self) -> None:
        slot = bytes(256)
        selected = [(object(), self.entry(), slot, None)]
        row = type("Row", (), {"start": 1024})()
        changes = _span_patches(selected, [bytes(64)], row, b"old" * 10, b"new" * 10,
                                "PAR_MNG.ME", "REGION.KWI")
        self.assertEqual(changes["REGION.KWI"], [(1024, b"old" * 10, b"new" * 10)])
        index_offset, old_record, record = changes["PAR_MNG.ME"][0]
        self.assertEqual(index_offset, 4096)
        self.assertEqual(old_record, bytes(28))
        self.assertEqual([struct.unpack_from(">H", record, at)[0] for at in INDEX_SIZE_OFFSETS],
                         [2, 2])
        offset, old_slot, data = changes["0.2"][0]
        self.assertEqual((offset, len(old_slot), len(data)), (8192, 256, 256))
        self.assertEqual(data[:64], bytes(64))
        self.assertEqual(data[64:], bytes(192))

    def test_a_parcel_that_outgrows_its_slot_is_refused(self) -> None:
        selected = [(object(), self.entry(), bytes(32), None)]
        row = type("Row", (), {"start": 0})()
        with self.assertRaisesRegex(UnsupportedRecord, "exceeds its template slot"):
            _span_patches(selected, [bytes(64)], row, b"", b"", "PAR_MNG.ME", "REGION.KWI")


class RouteWalkTest(unittest.TestCase):
    def test_the_input_walk_prefers_the_short_arm(self) -> None:
        item = network()
        roads = roads_of(item)
        walk = _cheapest(roads, directions_of(item), "1", "6")
        self.assertEqual([roads[index].ends for index in walk["ways"]],
                         [("1", "2"), ("2", "3"), ("3", "5"), ("5", "6")])
        self.assertEqual(walk["nodes"], ["1", "2", "3", "5", "6"])


class RegionChoiceTest(unittest.TestCase):
    def setUp(self) -> None:
        data = test_route_validate.target()
        self.table = RegionTable(lambda at, count: data[at:at + count], len(data))

    def test_the_region_holding_the_extent_is_selected(self) -> None:
        self.assertEqual(_locate(self.table, (0.0080, 0.0100, 0.0120, 0.0180), None), (1, 0))

    def test_an_extent_across_two_regions_is_refused(self) -> None:
        with self.assertRaisesRegex(UnsupportedRecord, "level-1 route regions"):
            _locate(self.table, (0.0080, 0.0100, 0.0180, 0.0180), None)

    def test_an_extent_outside_every_region_is_refused(self) -> None:
        with self.assertRaisesRegex(UnsupportedRecord, "level-1 route regions"):
            _locate(self.table, (0.50, 0.50, 0.51, 0.51), None)

    def test_an_override_must_exist(self) -> None:
        self.assertEqual(_locate(self.table, (0.0, 0.0, 0.0, 0.0), (1, 1)), (1, 1))
        with self.assertRaisesRegex(RecordFormatError, "no route region 1/9"):
            _locate(self.table, (0.0, 0.0, 0.0, 0.0), (1, 9))


class BuildGateTest(unittest.TestCase):
    def test_a_rewritten_peer_with_a_stale_upper_link_blocks_mastering(self) -> None:
        key, peer = (1, 0), (1, 1)
        report = {"region": key, "issues": [], "related": [
            {"region": peer, "issues": [{"kind": "upper_link"}]},
        ]}
        with patch("melco_nav_kiwi.build_osm.validate_route_region", return_value=report) as check:
            with self.assertRaisesRegex(MediaFormatError, "before writing in region 1/1.*upper_link"):
                _gate("first", "second", key, (peer,), [(32, b"old", b"new")], "normal")
        check.assert_called_once_with("first", "second", key, patches=[(32, b"new")], related=(peer,))


class CommandTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.first, self.second = (self.work / ("disc%d.iso" % i) for i in (1, 2))
        self.osm = self.work / "map.osm"
        self.output = self.work / "built"

    def run_cli(self, *extra):
        stdout, stderr = StringIO(), StringIO()
        arguments = ["build-osm-install", str(self.first), str(self.second),
                     "--osm", str(self.osm), "--out", str(self.output), *extra]
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = cli.main(arguments)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_a_connection_that_could_change_the_graph_stops_the_build(self) -> None:
        self.osm.write_text(document(ways=WAYS.replace(
            '<tag k="highway" v="primary"/></way>\n  <way id="11">',
            '<tag k="highway" v="primary"/><tag k="access" v="private"/></way>\n'
            '  <way id="11">')), encoding="utf-8")
        status, out, err = self.run_cli()
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("could change connectivity", err)
        self.assertFalse(self.output.exists())

    def test_a_skipped_way_does_not_stop_the_build_before_the_media(self) -> None:
        self.osm.write_text(document(ways=WAYS + """
  <way id="20"><nd ref="1"/><nd ref="4"/><tag k="highway" v="footway"/></way>
"""), encoding="utf-8")
        status, out, err = self.run_cli()
        self.assertEqual(status, 1)
        self.assertNotIn("connectivity", err)
        self.assertIn("disc1.iso", err)

    def test_the_command_refuses_an_existing_destination(self) -> None:
        self.osm.write_text(document(), encoding="utf-8")
        self.output.mkdir()
        status, out, err = self.run_cli()
        self.assertEqual(status, 1)
        self.assertIn("already exists", err)

    def test_a_missing_input_names_the_file(self) -> None:
        status, out, err = self.run_cli()
        self.assertEqual(status, 1)
        self.assertIn("map.osm", err)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
