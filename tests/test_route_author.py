# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the MMM+ route-region writer.

The template frame is packed byte by byte here rather than by the package
encoder, so a decode of the authored frame is measured against an
independent construction.  Every number, coordinate and link id is
invented; the layout follows ``docs/spec/mmm-plus-hdd/routing.md``.
"""

from __future__ import annotations

import struct
import unittest

from melco_nav_kiwi.common import RecordFormatError, UnsupportedRecord
from melco_nav_kiwi.common.route_author import RoutedLink, author_region
from melco_nav_kiwi.common.route_region import decode_route_frame, shortest_route

KEY = (1, 0)


def pack(fmt, *values):
    return struct.pack(">" + fmt, *values)


def angle(value):
    return (abs(value) | (0x800000 if value < 0 else 0)).to_bytes(3, "big")


def template(ordinal=KEY[1], allocation=384, nodes=2):
    """A 47-word frame with a two-node graph and one coordinate grid row."""
    links = pack("3H", 1, 0, 0x1E00) + pack("3H", 0, 0, 0x3E00)
    records = pack("IH", 0, 0) + pack("IH", 3, 0)
    costs = pack("3H", 3, 1, 0) + pack("I6H", 11, 0, 0, 0xC000, 40, 0, 0)
    coordinates = (pack("H", 9) + angle(400) + angle(400) + pack("BB4H", 1, 1, 9, 3, 12, 4)
                   + angle(400) + angle(200) + pack("II", 2048 << 12, 2049 << 12))
    data = [pack("4H", 9, nodes, 2, 1) + pack("5H", nodes, 0, 2, 0xFC30, 7) + records,
            links, costs, b"", b"", b"", b"", coordinates] + [b""] * 6
    table, payload = pack("HH", 47, ordinal) + pack("I", 0), b""
    for subframe in data:
        table += pack("IH", (94 + len(payload)) // 2 if subframe else 0xFFFFFFFF,
                      len(subframe) // 2)
        payload += subframe
    assert len(table) == 92
    return (table + b"\0\0" + payload).ljust(allocation, b"\0")


def link(number, ends, points, direction="both", road_type=4):
    return RoutedLink(str(ends[0]), ends, tuple(points), road_type, direction, number)


ORIGIN = (0.0075, 0.0145)
FORK = (0.0075, 0.0200)
MERGE = (0.0075, 0.0260)
DETOUR = (0.0190, 0.0200)


def chain():
    return [
        link(100000001, ("1", "2"), (ORIGIN, FORK)),
        link(100000002, ("2", "3"), (FORK, MERGE)),
        link(100000003, ("2", "4"), (FORK, DETOUR)),
        link(100000004, ("4", "3"), (DETOUR, MERGE)),
    ]


class AuthorRegionTest(unittest.TestCase):
    def test_authored_frame_decodes_to_the_input_network(self) -> None:
        authored = author_region(template(), KEY, chain())
        frame = decode_route_frame(authored.frame, KEY)
        self.assertEqual(authored.nodes, ("1", "2", "3", "4"))
        self.assertEqual(len(frame.nodes), 4)
        self.assertEqual([cost.id for cost in frame.costs], [100000001, 100000002,
                                                            100000003, 100000004])
        self.assertEqual([row.node for row in frame.links], [0, 1, 1, 1, 2, 2, 3, 3])
        self.assertEqual(len(frame.coordinates), 4)

    def test_nodes_are_ordered_by_numeric_id(self) -> None:
        authored = author_region(template(), KEY, [
            link(100000001, ("9", "10"), (ORIGIN, MERGE)),
            link(100000002, ("10", "11"), (MERGE, DETOUR)),
        ])
        self.assertEqual(authored.nodes, ("9", "10", "11"))

    def test_the_frame_keeps_the_template_allocation(self) -> None:
        source = template(allocation=352)
        authored = author_region(source, KEY, chain())
        self.assertEqual(len(authored.frame), len(source))
        self.assertEqual(authored.frame[len(source) - 32:], bytes(32))

    def test_costs_carry_both_access_bits_by_default(self) -> None:
        authored = author_region(template(), KEY, chain())
        frame = decode_route_frame(authored.frame, KEY)
        self.assertTrue(all(cost.forward and cost.reverse for cost in frame.costs))

    def test_a_reverse_only_link_is_not_travelled_with_its_shape(self) -> None:
        roads = chain()
        closed = [link(road.number, road.ends, road.points,
                       "reverse" if road.ends == ("2", "3") else road.direction)
                  for road in roads]
        authored = author_region(template(), KEY, closed)
        frame = decode_route_frame(authored.frame, KEY)
        direct = [cost for cost in frame.costs if cost.id == 100000002][0]
        self.assertFalse(direct.forward)
        self.assertTrue(direct.reverse)
        route = shortest_route(frame, authored.ordinal("1"), authored.ordinal("3"))
        self.assertEqual(route["ids"], [100000001, 100000003, 100000004])

    def test_a_closed_direction_leaves_no_route(self) -> None:
        roads = [link(road.number, road.ends, road.points,
                      "forward" if road.ends == ("2", "3") else road.direction)
                 for road in chain()[:2]]
        roads = [link(100000001, ("1", "2"), (ORIGIN, FORK)),
                 link(100000002, ("2", "3"), (FORK, MERGE),
                      "reverse")]
        frame = decode_route_frame(author_region(template(), KEY, roads).frame, KEY)
        self.assertIsNone(shortest_route(frame, 0, 2))

    def test_the_cheaper_arm_wins(self) -> None:
        frame = decode_route_frame(author_region(template(), KEY, chain()).frame, KEY)
        route = shortest_route(frame, 0, 2)
        self.assertEqual(route["ids"], [100000001, 100000002])
        self.assertEqual(route["metres"], sum(cost.metres for cost in frame.costs
                                              if cost.id in (100000001, 100000002)))

    def test_a_road_type_without_a_verified_encoding_is_refused(self) -> None:
        roads = [link(100000001, ("1", "2"), (ORIGIN, FORK),
                      road_type=3)]
        with self.assertRaisesRegex(UnsupportedRecord, "verified routed"):
            author_region(template(), KEY, roads)

    def test_a_network_larger_than_the_allocation_is_refused(self) -> None:
        with self.assertRaisesRegex(UnsupportedRecord, "allocation"):
            author_region(template(allocation=224), KEY, chain())

    def test_a_node_outside_the_coordinate_grid_is_refused(self) -> None:
        roads = [link(100000001, ("1", "2"), (ORIGIN, (0.0500, 0.0145)))]
        with self.assertRaisesRegex(UnsupportedRecord, "coordinate grid"):
            author_region(template(), KEY, roads)

    def test_a_node_with_two_positions_is_refused(self) -> None:
        roads = [link(100000001, ("1", "2"), (ORIGIN, FORK)),
                 link(100000002, ("2", "1"), ((0.0075, 0.0250), MERGE))]
        with self.assertRaisesRegex(RecordFormatError, "inconsistent positions"):
            author_region(template(), KEY, roads)

    def test_a_missing_or_repeated_link_id_is_refused(self) -> None:
        with self.assertRaisesRegex(RecordFormatError, "positive link id"):
            author_region(template(), KEY, [link(0, ("1", "2"),
                                                 (ORIGIN, FORK))])
        with self.assertRaisesRegex(RecordFormatError, "share one link id"):
            author_region(template(), KEY, chain()[:2] +
                          [link(100000002, ("3", "4"),
                                (MERGE, DETOUR))])

    def test_an_empty_network_is_refused(self) -> None:
        with self.assertRaisesRegex(RecordFormatError, "at least one link"):
            author_region(template(), KEY, [])

    def test_the_report_lists_every_authored_link(self) -> None:
        authored = author_region(template(), KEY, chain())
        self.assertEqual([item["id"] for item in authored.links],
                         [100000001, 100000002, 100000003, 100000004])
        self.assertEqual([item["from"] for item in authored.links], ["1", "2", "2", "4"])
        self.assertEqual(authored.ordinal("4"), 3)
        with self.assertRaisesRegex(RecordFormatError, "unknown route node"):
            authored.ordinal("9")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
