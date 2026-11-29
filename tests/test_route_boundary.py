# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the boundary repair that closes links into a replaced region."""

from __future__ import annotations

import struct
import unittest

from melco_nav_kiwi.common.errors import UnsupportedRecord
from melco_nav_kiwi.common.route_author import pack_frame
from melco_nav_kiwi.common.route_boundary import (
    Detach, _regulations, _rewrite, _shift, neighbours, touches,
)
from melco_nav_kiwi.common.route_region import _frames, decode_route_frame

OWN = (1, 928)
REPLACED = (1, 919)
TARGET = (1, 919)
ALLOCATION = 512
NODE_FLAGS_OFFSET = 0x3FFFF
BOUNDARY = 0x2000000
BLOCK = 18
"""The bytes node 0's two boundary rows and its regulation entry occupy."""


class Frame:
    """One peer frame: a boundary node with a cross-region arm, plus a local node.

    Node 0 carries two rows - one to the local node 1 and one into the
    replaced region - plus a regulation entry that selects the cross row.
    Node 1 carries a single local row.
    """

    def __init__(self, regulations: int = 1) -> None:
        self.regulations = regulations

    def nodes(self) -> bytes:
        flags = BOUNDARY | (1 << 21)
        rows = struct.pack(">IH", flags, self.regulations << 8)
        rows += struct.pack(">IH", (0 << 21) | (BLOCK // 2), 0)
        header = struct.pack(">4H", 9, 2, 3, 1)
        rank = struct.pack(">5H", 2, 0, 3, 0xFC30, 7)
        return header + rank + rows

    def links(self) -> bytes:
        rows = struct.pack(">3H", 1 | 0x4000, 0, 0x1E00) + struct.pack(">H", OWN[1])
        rows += struct.pack(">3H", 5 | 0x4000, 1, 0x1E00)
        rows += struct.pack(">H", REPLACED[1])
        rows += bytes((0x10, 0x01)) * self.regulations
        rows += struct.pack(">3H", 0 | 0x4000, 0, 0x1E00)
        return rows

    @staticmethod
    def costs() -> bytes:
        record = struct.pack(">I6H", 100000001, 0, 0x0800, 0x2A14, 100, 0, 100)
        return struct.pack(">3H", 3, 2, 0) + record + record

    def frame(self) -> bytes:
        header = bytearray(94)
        struct.pack_into(">HH", header, 0, 47, OWN[1])
        for entry in range(14):
            struct.pack_into(">IH", header, 8 + entry * 6, 0xFFFFFFFF, 0)
        body = bytearray()
        for entry, value in enumerate((self.nodes(), self.links(), self.costs())):
            struct.pack_into(">IH", header, 8 + entry * 6,
                             (len(header) + len(body)) // 2, len(value) // 2)
            body += value
        frame = bytes(header) + bytes(body)
        if len(frame) > ALLOCATION:
            raise AssertionError("test frame exceeds its allocation")
        return frame.ljust(ALLOCATION, b"\0")


class RegulationTest(unittest.TestCase):
    def test_a_selector_above_the_removed_slot_moves_down(self) -> None:
        self.assertEqual(_shift(3, (1,)), 2)
        self.assertEqual(_shift(1, (3,)), 1)

    def test_the_unmapped_selector_is_left_alone(self) -> None:
        self.assertEqual(_shift(15, (1,)), 15)

    def test_an_entry_that_selects_the_removed_slot_is_dropped(self) -> None:
        kept, dropped = _regulations(bytes((0x10, 0x01, 0x20, 0x02)), (1,))
        self.assertEqual(dropped, 1)
        self.assertEqual(kept, bytes((0x10, 0x02)))

    def test_a_partial_entry_is_refused(self) -> None:
        with self.assertRaises(Exception):
            _regulations(b"\x10", ())


class RewriteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.frame = Frame()
        self.data = self.frame.frame()

    def test_the_frame_decodes_before_the_repair(self) -> None:
        decoded = decode_route_frame(self.data, OWN)
        self.assertEqual(len(decoded.nodes), 2)
        self.assertEqual(len(decoded.links), 3)
        self.assertEqual([link.region for link in decoded.links if link.region != OWN[1]],
                         [REPLACED[1]])

    def test_the_cross_row_and_its_regulation_go(self) -> None:
        rebuilt, report = _rewrite(self.data, OWN, {0: {1}})
        self.assertEqual(report.rows, 1)
        self.assertEqual(report.nodes, 1)
        self.assertEqual(report.regulations, 1)
        self.assertEqual(report.links, [(0, 1)])
        decoded = decode_route_frame(rebuilt, OWN)
        self.assertEqual(len(decoded.nodes), 2)
        self.assertEqual([link.region for link in decoded.links], [OWN[1], OWN[1]])
        self.assertEqual(decoded.nodes[0].links, 1)
        self.assertEqual(decoded.nodes[0].regulations, 0)
        self.assertEqual(decoded.nodes[1].links, 1)

    def test_the_allocation_size_is_kept(self) -> None:
        rebuilt, _ = _rewrite(self.data, OWN, {0: {1}})
        self.assertEqual(len(rebuilt), len(self.data))

    def test_the_untouched_node_keeps_its_row(self) -> None:
        rebuilt, _ = _rewrite(self.data, OWN, {0: {1}})
        before = decode_route_frame(self.data, OWN)
        after = decode_route_frame(rebuilt, OWN)
        untouched = [link for link in before.links if link.node == 1]
        kept = [link for link in after.links if link.node == 1]
        self.assertEqual([(l.target, l.cost, l.reverse) for l in kept],
                         [(l.target, l.cost, l.reverse) for l in untouched])
        self.assertEqual(after.coordinates, before.coordinates)

    def test_the_kept_row_is_byte_identical(self) -> None:
        rebuilt, _ = _rewrite(self.data, OWN, {0: {1}})
        before = decode_route_frame(self.data, OWN)
        after = decode_route_frame(rebuilt, OWN)
        first = [link for link in before.links if link.slot == 0 and link.node == 0][0]
        kept = [link for link in after.links if link.slot == 0 and link.node == 0][0]
        self.assertEqual(self.data[first.position:first.position + 8],
                         rebuilt[kept.position:kept.position + 8])

    def test_a_repack_with_nothing_removed_is_a_no_op(self) -> None:
        with self.assertRaises(Exception):
            _rewrite(self.data, OWN, {})

    def test_the_repair_is_idempotent(self) -> None:
        once, _ = _rewrite(self.data, OWN, {0: {1}})
        decoded = decode_route_frame(once, OWN)
        self.assertFalse([link for link in decoded.links if link.region == REPLACED[1]])

    def with_upper(self, *, explicit: bool) -> bytes:
        frames = _frames(self.data, OWN)
        nodes = bytearray(frames["nodes"])
        flags = struct.unpack_from(">I", nodes, 18)[0]
        struct.pack_into(">I", nodes, 18, flags | (1 << 27))
        struct.pack_into(">I", nodes, 24, BLOCK // 2 + 1)
        frames["nodes"] = bytes(nodes)
        frames["links"] = frames["links"][:BLOCK] + b"\x00\x00" + frames["links"][BLOCK:]
        frames["upper_nodes"] = struct.pack(">5H", 1, 0, 0x1800 | (0x400 if explicit else 0),
                                            3, 0 if explicit else 0xFFFF)
        if explicit:
            frames["upper_links"] = struct.pack(">H", 0xFF10)
        costs = bytearray(frames["costs"])
        for offset in (12, 28):
            struct.pack_into(">H", costs, offset, 0x2800)
        frames["costs"] = bytes(costs)
        return pack_frame(self.data, frames)

    def test_explicit_mapping_drops_deleted_slot_and_shifts_survivor(self) -> None:
        source = self.with_upper(explicit=True)
        rebuilt, report = _rewrite(source, OWN, {0: {0}})
        upper = decode_route_frame(rebuilt, OWN).nodes[0].upper[0]
        self.assertEqual(upper.links, (15, 0))
        self.assertEqual(report.explicit_mappings, 1)
        self.assertEqual(_frames(rebuilt, OWN)["upper_links"], b"\xff\x10\xff\x0f")

    def test_implicit_mapping_is_materialized_using_the_cost_upper_range(self) -> None:
        source = self.with_upper(explicit=False)
        rebuilt, report = _rewrite(source, OWN, {0: {1}})
        after = decode_route_frame(rebuilt, OWN)
        self.assertTrue(after.nodes[0].upper[0].explicit)
        self.assertEqual(after.nodes[0].upper[0].links, (0, 15))
        self.assertEqual(report.implicit_mappings, 1)
        self.assertEqual(_frames(rebuilt, OWN)["costs"], _frames(source, OWN)["costs"])

    def test_implicit_mapping_skips_a_cost_without_an_upper_level(self) -> None:
        source = self.with_upper(explicit=False)
        frames = _frames(source, OWN)
        costs = bytearray(frames["costs"])
        struct.pack_into(">H", costs, 12, 0x0800)
        frames["costs"] = bytes(costs)
        rebuilt, _ = _rewrite(pack_frame(source, frames), OWN, {0: {1}})
        self.assertEqual(decode_route_frame(rebuilt, OWN).nodes[0].upper[0].links, (15, 15))

    def test_a_multi_rank_peer_is_refused(self) -> None:
        frames = _frames(self.data, OWN)
        ranks = struct.pack(">14H", 14, 2, 3, 2, 1, 1, 2, 0xFC30, 7, 1, 0, 1, 0xFC30, 7)
        frames["nodes"] = ranks + frames["nodes"][18:]
        source = pack_frame(self.data, frames)
        self.assertEqual(len(decode_route_frame(source, OWN).nodes), 2)
        with self.assertRaisesRegex(UnsupportedRecord, "single-rank"):
            _rewrite(source, OWN, {0: {1}})


class NeighbourTest(unittest.TestCase):
    @staticmethod
    def table(bounds):
        class Entry:
            def __init__(self, box):
                self.bounds = box

        class Table:
            def __init__(self):
                self.regions = {key: Entry(box) for key, box in bounds.items()}

            def region(self, key):
                return self.regions[key]

        return Table()

    def test_touching_bounds_overlap_inclusively(self) -> None:
        self.assertTrue(touches((0, 0, 10, 10), (10, 10, 20, 20)))
        self.assertFalse(touches((0, 0, 10, 10), (11, 11, 20, 20)))

    def test_only_same_level_touching_regions_are_neighbours(self) -> None:
        table = self.table({
            (1, 0): (0, 0, 10, 10),
            (1, 1): (10, 0, 20, 10),
            (1, 2): (40, 40, 50, 50),
            (2, 3): (0, 0, 10, 10),
        })
        self.assertEqual(neighbours(table, (1, 0)), [(1, 1)])


if __name__ == "__main__":
    unittest.main()
