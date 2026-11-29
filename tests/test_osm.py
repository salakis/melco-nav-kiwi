# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
import tempfile
import unittest
from pathlib import Path

from melco_nav_kiwi.common.display_roads import read_network
from melco_nav_kiwi.common.errors import RecordFormatError
from melco_nav_kiwi.common.osm import (
    ROUTED_ROAD_TYPE,
    SUPPORTED_HIGHWAYS,
    describe,
    drop_way,
    load_osm,
    read_osm,
    to_geojson,
)

# Both paths break at the same two junction nodes. The detour way carries
# its own unshared stub ends, so each path contributes three segments.
TWO_PATHS = dict(
    nodes=[
        (10, (0.1, 0.1)), (11, (0.2, 0.2)), (12, (0.4, 0.2)), (13, (0.6, 0.2)),
        (14, (0.7, 0.3)), (20, (0.2, 0.4)), (21, (0.45, 0.6)), (22, (0.6, 0.4)),
    ],
    ways=[
        (101, [10, 11, 12, 13, 14], {"highway": "primary"}),
        (102, [20, 11, 21, 13, 22], {"highway": "primary"}),
    ],
)


def document(nodes, ways, relations=()):
    """Build an OSM document from invented nodes, ways and relations."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6">']
    for node, (longitude, latitude) in nodes:
        lines.append(f'  <node id="{node}" lat="{latitude}" lon="{longitude}"/>')
    for way, references, tags in ways:
        lines.append(f'  <way id="{way}">')
        lines += [f'    <nd ref="{reference}"/>' for reference in references]
        lines += [f'    <tag k="{key}" v="{value}"/>' for key, value in tags.items()]
        lines.append("  </way>")
    for relation, tags in relations:
        lines.append(f'  <relation id="{relation}">')
        lines += [f'    <tag k="{key}" v="{value}"/>' for key, value in tags.items()]
        lines.append("  </relation>")
    lines.append("</osm>")
    return "\n".join(lines)


class TwoPathTest(unittest.TestCase):
    def setUp(self):
        self.network = read_osm(document(**TWO_PATHS))

    def test_both_paths_split_at_the_two_junctions(self):
        self.assertEqual([(road.way_id, road.segment) for road in self.network.roads],
                         [(101, 0), (101, 1), (101, 2), (102, 0), (102, 1), (102, 2)])
        self.assertEqual(self.network.junctions, ("11", "13"))
        self.assertEqual(self.network.diagnostics, ())
        self.assertEqual(self.network.bounds, (0.1, 0.1, 0.7, 0.6))
        self.assertEqual({road.road_type for road in self.network.roads}, {4})
        self.assertEqual({road.direction for road in self.network.roads}, {"both"})
        self.assertEqual(self.network.roads[0].ends, ("10", "11"))
        self.assertEqual(self.network.roads[1].ends, ("11", "13"))
        self.assertEqual(self.network.roads[1].points,
                         ((0.2, 0.2), (0.4, 0.2), (0.6, 0.2)))

    def test_geojson_round_trips_through_the_display_reader(self):
        roads, bbox = read_network(to_geojson(self.network))
        self.assertEqual([road.ends for road in roads],
                         [road.ends for road in self.network.roads])
        self.assertEqual([road.points for road in roads],
                         [road.points for road in self.network.roads])
        self.assertEqual(bbox, self.network.bounds)
        self.assertEqual([road.bridge for road in roads], [False] * 6)

    def test_geojson_carries_only_the_four_display_properties(self):
        feature = to_geojson(self.network)["features"][0]
        self.assertEqual(feature["geometry"]["type"], "LineString")
        self.assertEqual(sorted(feature["properties"]),
                         ["bridge", "from_node", "road_type", "to_node"])
        self.assertEqual(feature["properties"]["road_type"], 4)

    def test_describe_summarises_the_network(self):
        text = describe(self.network)
        self.assertIn("6 segments from 2 ways", text)
        self.assertIn("2 junctions", text)
        self.assertIn("bounds 0.1, 0.1, 0.7, 0.6", text)


class SplitTest(unittest.TestCase):
    def test_a_shared_interior_node_splits_one_way(self):
        network = read_osm(document(
            nodes=[(1, (0.1, 0.1)), (2, (0.2, 0.2)), (3, (0.3, 0.1)), (4, (0.2, 0.4))],
            ways=[(200, [1, 2, 3], {"highway": "trunk"}), (201, [2, 4], {"highway": "trunk"})],
        ))
        first, second = (road for road in network.roads if road.way_id == 200)
        self.assertEqual((first.segment, second.segment), (0, 1))
        self.assertEqual((first.ends, second.ends), (("1", "2"), ("2", "3")))
        self.assertEqual(first.points, ((0.1, 0.1), (0.2, 0.2)))
        self.assertEqual(network.junctions, ("2",))

    def test_a_way_that_repeats_a_node_becomes_its_own_ring(self):
        network = read_osm(document(
            nodes=[(70, (0.1, 0.1)), (71, (0.3, 0.1)), (72, (0.2, 0.3))],
            ways=[(700, [70, 71, 72, 70], {"highway": "primary"})],
        ))
        self.assertEqual(len(network.roads), 1)
        self.assertEqual(network.roads[0].ends, ("70", "70"))
        self.assertEqual(len(network.roads[0].points), 4)
        self.assertEqual(network.junctions, ("70",))

    def test_junctions_keep_numeric_order(self):
        network = read_osm(document(
            nodes=[(9, (0.1, 0.1)), (10, (0.3, 0.2)), (13, (0.2, 0.3)), (14, (0.2, 0.4))],
            ways=[(900, [9, 13, 10], {"highway": "primary"}),
                  (901, [9, 14, 10], {"highway": "primary"})],
        ))
        self.assertEqual([road.ends for road in network.roads], [("9", "10")] * 2)
        self.assertEqual(network.junctions, ("9", "10"))


class TagTest(unittest.TestCase):
    def test_unsupported_highway_is_reported_and_skipped(self):
        network = read_osm(document(
            nodes=[(1, (0.1, 0.1)), (2, (0.2, 0.2)), (3, (0.3, 0.1)), (4, (0.2, 0.4))],
            ways=[(300, [1, 2], {"highway": "residential"}),
                  (302, [1, 2], {}),
                  (301, [3, 4], {"highway": "primary"})],
        ))
        report = [item for item in network.diagnostics if item.kind == "unsupported_highway"]
        self.assertEqual([item.ids for item in report], [("300",), ("302",)])
        self.assertEqual([item.fatal for item in report], [False, False])
        self.assertIn("residential", report[0].detail)
        self.assertIn("no highway", report[1].detail)
        self.assertEqual([road.way_id for road in network.roads], [301])

    def test_the_build_path_sees_fatal_access_and_restriction(self):
        network = read_osm(document(
            nodes=[(40, (0.1, 0.1)), (41, (0.5, 0.1)), (42, (0.3, 0.5)), (43, (0.5, 0.5))],
            ways=[(400, [40, 41], {"highway": "primary", "access": "private"}),
                  (401, [40, 42], {"highway": "primary"}),
                  (402, [41, 43], {"highway": "primary", "motor_vehicle": "no"})],
            relations=[(900, {"type": "restriction", "restriction": "no_left_turn"})],
        ))
        seen = {(item.kind, item.ids, item.fatal) for item in network.diagnostics}
        self.assertEqual(seen, {
            ("unsupported_access", ("400",), True),
            ("unsupported_access", ("402",), True),
            ("unsupported_restriction", ("900",), True),
        })
        fatal = [item for item in network.diagnostics if item.fatal]
        self.assertEqual(len(fatal), 3)
        self.assertEqual([road.way_id for road in network.roads], [401])

    def test_direction_bridge_and_ignored_tags(self):
        network = read_osm(document(
            nodes=[(1, (0.1, 0.1)), (2, (0.2, 0.1)), (3, (0.1, 0.2)), (4, (0.2, 0.2)),
                   (5, (0.3, 0.1)), (6, (0.4, 0.2)), (7, (0.5, 0.1)), (8, (0.6, 0.2))],
            ways=[(500, [1, 2], {"highway": "primary", "oneway": "yes", "name": "A"}),
                  (501, [3, 4], {"highway": "primary", "oneway": "-1", "name": "B"}),
                  (502, [5, 6], {"highway": "primary", "oneway": "no", "bridge": "yes"}),
                  (503, [7, 8], {"highway": "primary", "lanes": "2"})],
        ))
        self.assertEqual({road.way_id: road.direction for road in network.roads},
                         {500: "forward", 501: "reverse", 502: "both", 503: "both"})
        self.assertEqual([road.bridge for road in network.roads], [False, False, True, False])
        self.assertEqual([item.kind for item in network.diagnostics], ["ignored_tag"] * 2)
        self.assertFalse(any(item.fatal for item in network.diagnostics))
        texts = " / ".join(item.detail for item in network.diagnostics)
        self.assertIn("tag 'lanes' on 1 way", texts)
        self.assertIn("tag 'name' on 2 ways", texts)
        self.assertEqual([item.ids for item in network.diagnostics],
                         [("503",), ("500", "501")])

    def test_time_dependent_oneway_and_a_bare_roundabout_are_fatal(self):
        network = read_osm(document(
            nodes=[(1, (0.1, 0.1)), (2, (0.2, 0.2)), (3, (0.3, 0.1)), (4, (0.4, 0.2)),
                   (5, (0.3, 0.4)), (6, (0.5, 0.5)), (7, (0.1, 0.6)), (8, (0.3, 0.7))],
            ways=[(800, [1, 2], {"highway": "primary", "oneway": "reversible"}),
                  (801, [3, 4], {"highway": "primary", "junction": "roundabout"}),
                  (802, [5, 6], {"highway": "primary"}),
                  (803, [7, 8], {"highway": "primary", "junction": "roundabout",
                                 "oneway": "yes"})],
        ))
        self.assertEqual([(item.kind, item.ids) for item in network.diagnostics],
                         [("unsupported_oneway", ("800",)),
                          ("unsupported_implicit_oneway", ("801",))])
        self.assertEqual([(road.way_id, road.direction) for road in network.roads],
                         [(802, "both"), (803, "forward")])

    def test_a_collapsed_way_is_a_fatal_diagnostic(self):
        network = read_osm(document(
            nodes=[(1, (0.1, 0.1)), (2, (0.1, 0.1)), (3, (0.3, 0.2)), (4, (0.4, 0.4))],
            ways=[(700, [1, 2], {"highway": "primary"}), (701, [3, 4], {"highway": "primary"})],
        ))
        self.assertEqual([(item.kind, item.ids, item.fatal) for item in network.diagnostics],
                         [("degenerate_geometry", ("700",), True)])
        self.assertEqual([road.way_id for road in network.roads], [701])


class GradeSeparationTest(unittest.TestCase):
    def test_a_crossing_without_a_shared_node_is_not_joined(self):
        network = read_osm(document(
            nodes=[(30, (0.1, 0.3)), (31, (0.4, 0.3)), (32, (0.25, 0.1)), (33, (0.25, 0.5))],
            ways=[(600, [30, 31], {"highway": "primary"}),
                  (601, [32, 33], {"highway": "primary"})],
        ))
        self.assertEqual(network.junctions, ())
        self.assertEqual(network.diagnostics, ())
        self.assertEqual(len(network.roads), 2)

    def test_a_shared_node_on_different_layers_is_refused(self):
        network = read_osm(document(
            nodes=[(60, (0.1, 0.1)), (61, (0.3, 0.1)), (62, (0.4, 0.2))],
            ways=[(610, [60, 61], {"highway": "primary", "layer": "1"}),
                  (611, [61, 62], {"highway": "primary"})],
        ))
        self.assertEqual([(item.kind, item.ids, item.fatal) for item in network.diagnostics],
                         [("unsupported_grade_separation", ("61", "610"), True)])
        self.assertEqual([road.way_id for road in network.roads], [611])


class DropWayTest(unittest.TestCase):
    def setUp(self):
        self.network = read_osm(document(**TWO_PATHS))

    def test_drop_way_removes_one_way_and_keeps_the_endpoints(self):
        dropped = drop_way(self.network, 102)
        self.assertEqual(len(self.network.roads), 6)
        self.assertEqual(len(dropped.roads), 3)
        self.assertEqual({road.way_id for road in dropped.roads}, {101})
        self.assertEqual({end for road in dropped.roads for end in road.ends},
                         {"10", "11", "13", "14"})
        self.assertEqual(dropped.junctions, ("11", "13"))
        self.assertEqual(dropped.bounds, (0.1, 0.1, 0.7, 0.3))
        self.assertEqual(dropped.diagnostics, ())
        self.assertEqual([road.segment for road in dropped.roads], [0, 1, 2])

    def test_an_absent_way_is_reported_and_nothing_changes(self):
        dropped = drop_way(self.network, 999)
        self.assertEqual(dropped.roads, self.network.roads)
        self.assertEqual(dropped.junctions, self.network.junctions)
        self.assertEqual(dropped.bounds, self.network.bounds)
        self.assertEqual([(item.kind, item.ids, item.fatal) for item in dropped.diagnostics],
                         [("unknown_way", ("999",), True)])


class FormatTest(unittest.TestCase):
    def test_a_malformed_document_is_named(self):
        with self.assertRaisesRegex(RecordFormatError, "OSM XML"):
            read_osm('<osm><node id="1" lat="0.1" lon="0.1">')

    def test_a_missing_node_reference_names_the_way_and_node(self):
        with self.assertRaisesRegex(RecordFormatError, r"way 300 .*node 7"):
            read_osm(document(nodes=[(1, (0.1, 0.1)), (2, (0.2, 0.2))],
                              ways=[(300, [1, 7], {"highway": "primary"})]))

    def test_a_node_reference_without_ref_names_the_way(self):
        broken = document(nodes=[(1, (0.1, 0.1))], ways=[(300, [], {})])
        with self.assertRaisesRegex(RecordFormatError, "way 300 .*ref attribute"):
            read_osm(broken.replace("</way>", "<nd/></way>"))

    def test_duplicate_ids_and_odd_arguments_are_named(self):
        with self.assertRaisesRegex(RecordFormatError, "node 5 appears twice"):
            read_osm('<osm><node id="5" lat="0.1" lon="0.1"/>'
                     '<node id="5" lat="0.2" lon="0.2"/></osm>')
        with self.assertRaisesRegex(RecordFormatError, "node 'x1' has a non-integer id"):
            read_osm('<osm><node id="x1" lat="0.1" lon="0.1"/></osm>')
        with self.assertRaisesRegex(RecordFormatError, "unexpected 'bounds' element"):
            read_osm('<osm><bounds minlat="0" minlon="0" maxlat="1" maxlon="1"/></osm>')

    def test_a_document_without_a_supported_road_is_refused(self):
        with self.assertRaisesRegex(RecordFormatError, "no supported road"):
            read_osm("<osm/>")
        with self.assertRaisesRegex(RecordFormatError, "no supported road"):
            read_osm(document(nodes=[(1, (0.1, 0.1)), (2, (0.2, 0.2))],
                              ways=[(300, [1, 2], {"highway": "residential"})]))


class LoadTest(unittest.TestCase):
    def test_load_osm_reads_the_same_document(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "fixture.osm"
            path.write_text(document(**TWO_PATHS), encoding="utf-8")
            self.assertEqual(load_osm(str(path)), read_osm(document(**TWO_PATHS)))
            with self.assertRaisesRegex(RecordFormatError, "OSM XML"):
                load_osm(str(Path(name) / "absent.osm"))


class VocabularyTest(unittest.TestCase):
    def test_only_road_type_four_is_claimed(self):
        self.assertEqual(ROUTED_ROAD_TYPE, 4)
        self.assertEqual(sorted(SUPPORTED_HIGHWAYS),
                         ["motorway", "motorway_link", "primary", "primary_link",
                          "trunk", "trunk_link"])
        self.assertEqual(set(SUPPORTED_HIGHWAYS.values()), {ROUTED_ROAD_TYPE})
