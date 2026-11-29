# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for cross-parcel boundary-node linking."""

from __future__ import annotations

import struct
import unittest

from melco_nav_kiwi.common import Link, LinkNode, Parcel, RecordFormatError, decode_parcel, encode_parcel
from melco_nav_kiwi.common.parcel_boundaries import (
    BOUNDARY_BIT, DIRECTIONS, chain_nodes, edge_nodes, edge_of, link_boundaries,
)
from melco_nav_kiwi.demo import t_junction_parcel


def parcel(*links, display_class=1):
    classes = [()] * display_class + [tuple(links)]
    return bytearray(encode_parcel(Parcel(display_classes=tuple(classes))))


def road(*points):
    nodes = [LinkNode(x, y, kind="middle") for x, y in points]
    nodes[0] = LinkNode(*points[0], kind="start")
    nodes[-1] = LinkNode(*points[-1], kind="end")
    return Link(tuple(nodes))


def word(data, node):
    return struct.unpack_from(">I", data, node.word_offset)[0]


def fields(value):
    return {"type": value >> 30, "boundary": (value >> 29) & 1, "direction": (value >> 25) & 7,
            "class": (value >> 21) & 0xF, "chain": (value >> 9) & 0xFFF, "node": value & 0x1FF}


class ChainWalkerTest(unittest.TestCase):
    def test_walker_matches_the_codec(self):
        data = encode_parcel(t_junction_parcel())
        decoded = decode_parcel(data)
        expected = [(c, k, i, n.x, n.y) for c, links in enumerate(decoded.display_classes)
                    for k, link in enumerate(links) for i, n in enumerate(link.nodes)]
        walked = [(n.display_class, n.chain, n.node, n.x, n.y) for n in chain_nodes(data)]
        self.assertEqual(walked, expected)

    def test_edges_and_corners(self):
        self.assertEqual(edge_of(0, 2000), "west")
        self.assertEqual(edge_of(4095, 2000), "east")
        self.assertEqual(edge_of(2000, 1), "south")
        self.assertEqual(edge_of(2000, 4094), "north")
        self.assertEqual(edge_of(4095, 4095), "corner")
        self.assertIsNone(edge_of(100, 100))

    def test_only_chain_ends_count(self):
        data = parcel(road((0, 500), (0, 2000), (900, 2000)))          # middle node on the edge
        self.assertEqual([(e.edge, e.node.node) for e in edge_nodes(bytes(data))], [("west", 0)])

    def test_inconsistent_chain_is_rejected(self):
        data = parcel(road((10, 10), (20, 20)))
        start = struct.unpack_from(">H", data, 86 + 8 + 4)[0] * 2 + 86 + 2   # class 1 record
        struct.pack_into(">H", data, start + 4, 3)                       # node count 3, records for 2
        with self.assertRaises(RecordFormatError):
            chain_nodes(bytes(data))


class LinkTest(unittest.TestCase):
    def test_east_west_pair(self):
        west = parcel(road((1000, 2000), (4095, 2000)))
        east = parcel(road((900, 100), (900, 900)), road((0, 2000), (3000, 2000)))
        cells = {(0, 0): west, (0, 1): east}
        report = link_boundaries(cells)
        self.assertEqual((report.edge_nodes, report.linked, report.unmatched), (2, 2, 0))
        w_end = chain_nodes(bytes(west))[1]
        e_start = chain_nodes(bytes(east))[2]
        self.assertEqual(fields(word(west, w_end)),
                         {"type": 2, "boundary": 1, "direction": DIRECTIONS["east"],
                          "class": 1, "chain": 1, "node": 0})
        self.assertEqual(fields(word(east, e_start)),
                         {"type": 1, "boundary": 1, "direction": DIRECTIONS["west"],
                          "class": 1, "chain": 0, "node": 1})

    def test_north_south_pair_within_tolerance(self):
        south = parcel(road((1500, 3000), (1500, 4095)))
        north = parcel(road((1502, 0), (1502, 800)))
        cells = {(4, 7): south, (5, 7): north}
        self.assertEqual(link_boundaries(cells).linked, 2)
        self.assertEqual(fields(word(south, chain_nodes(bytes(south))[1]))["direction"], DIRECTIONS["north"])
        self.assertEqual(fields(word(north, chain_nodes(bytes(north))[0]))["direction"], DIRECTIONS["south"])

    def test_unmatched_and_missing_neighbours_keep_their_words(self):
        west = parcel(road((1000, 2000), (4095, 2000)), road((0, 100), (300, 100)))
        east = parcel(road((0, 2100), (3000, 2100)))
        before_w, before_e = bytes(west), bytes(east)
        report = link_boundaries({(0, 0): west, (0, 1): east})
        self.assertEqual((report.linked, report.unmatched, report.no_neighbour), (0, 2, 1))
        self.assertEqual((bytes(west), bytes(east)), (before_w, before_e))

    def test_corner_nodes_are_counted_not_linked(self):
        a = parcel(road((2000, 2000), (4095, 4095)))
        report = link_boundaries({(0, 0): a})
        self.assertEqual((report.corners, report.linked), (1, 0))

    def test_idempotent_and_size_preserving(self):
        west = parcel(road((1000, 2000), (4095, 2000)))
        east = parcel(road((0, 2000), (3000, 2000)))
        cells = {(0, 0): west, (0, 1): east}
        link_boundaries(cells)
        once = {k: bytes(v) for k, v in cells.items()}
        link_boundaries(cells)
        self.assertEqual({k: bytes(v) for k, v in cells.items()}, once)
        self.assertEqual(len(once[(0, 0)]), len(encode_parcel(Parcel(display_classes=((), (road((1000, 2000), (4095, 2000)),))))))

    def test_offsets_inside_a_shared_buffer(self):
        west = parcel(road((1000, 2000), (4095, 2000)))
        east = parcel(road((0, 2000), (3000, 2000)))
        shared = bytearray(64) + west
        cells = {(0, 0): shared, (0, 1): east}
        report = link_boundaries(cells, offsets={(0, 0): 64})
        self.assertEqual(report.linked, 2)
        node = chain_nodes(bytes(shared), 64)[1]
        self.assertTrue(word(shared, node) & BOUNDARY_BIT)


if __name__ == "__main__":
    unittest.main()
