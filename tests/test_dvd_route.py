# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""The NA VNS route frame codec, the route table and their refusals.

The generated frames come from ``_route``, which packs them field by
field; the optional cases read a privately supplied runtime DVD through
``MELCO_NAV_KIWI_IMAGES`` and round-trip whole level-1 frames the codec
did not write.  No stock byte, address or link number is named here: the
frames are discovered from the image's own table.
"""

from __future__ import annotations

import os
from struct import unpack_from
import unittest

import _route

from melco_nav_kiwi.common.dvd_route import (
    BLOCK, Cost, Grid, Link, Node, RouteFrame, RouteTable, decode_route_frame,
    encode_route_frame, length_word, time_word,
)
from melco_nav_kiwi.common.errors import RecordFormatError, UnsupportedRecord

KEY = (1, 12)
HEADER = 2 * 46
IMAGES = [path for path in os.environ.get("MELCO_NAV_KIWI_IMAGES", "").split(os.pathsep) if path]


def slots(data: bytes) -> dict:
    """Return the subframe spans of a generated frame by name."""
    result = {}
    for i, name in enumerate(_route.SLOTS):
        offset, words = unpack_from(">IH", data, 8 + 6 * i)
        if words:
            result[name] = (offset * 2, (offset + words) * 2)
    return result


def stock_frames():
    """Yield ``(key, bytes)`` for a spread of level-1 frames of a runtime DVD.

    Sample evenly from each supplied DVD with the supported route table.
    """
    from melco_nav_kiwi.common import DiscImage

    for path in IMAGES:
        with DiscImage(path) as disc:
            if "REGION.KWI" not in disc.files:
                continue
            read = disc.file_reader("REGION.KWI")
            header = read(0, 50)
            if len(header) < 50 or header[47:50] != b"\x01\x00\x09":
                continue
            table = RouteTable(read, disc.file_size("REGION.KWI"))
            keys = sorted(key for key in table.rows if key[0] == 1)
            if not keys:
                continue
            for key in keys[::max(1, len(keys) // 24)]:
                yield key, table.frame(key)


class FrameUnitTest(unittest.TestCase):
    """A generated stock-shaped frame round-trips and keeps every field."""

    def test_a_stock_shaped_frame_round_trips_byte_identically(self):
        for graph in (dict(), dict(nodes=3, boundary_nodes=1, untimed=0),
                      dict(nodes=6, boundary_nodes=2, untimed=3, grid_rows=1,
                           grid_columns=1, gap=0, fill=0,
                           retained=("extension_1", "extension_2"))):
            with self.subTest(graph=graph):
                data = _route.graph(**graph)
                self.assertEqual(encode_route_frame(decode_route_frame(data, KEY)), data)

    def test_the_decoded_graph_matches_the_bytes_it_came_from(self):
        data = _route.graph(nodes=5, boundary_nodes=2, untimed=2)
        frame = decode_route_frame(data, KEY)
        self.assertEqual(frame.ordinal, 12)
        self.assertEqual([len(node.rows) for node in frame.nodes], [1, 2, 2, 2, 1])
        self.assertEqual([node.boundary for node in frame.nodes],
                         [True, True, False, False, False])
        self.assertEqual([row.region for row in frame.links if row.region != KEY[1]],
                         [100, 101, 101])
        self.assertEqual([row.cost for row in frame.links], list(range(8)))
        self.assertEqual([cost.node for cost in frame.costs], [0, 1, 1, 2, 2, 3, 3, 4])
        self.assertTrue(all(cost.time is not None for cost in frame.costs[:6]))
        self.assertTrue(all(cost.time is None for cost in frame.costs[6:]))
        self.assertEqual([name for name, _ in frame.retained], ["extension_2"])
        self.assertEqual(frame.gaps, (("extension_2", 20),))
        self.assertEqual(frame.allocate, len(data))
        self.assertEqual(frame.coordinates,
                         ((0, 0, 0), (1, 11, 13), (2, 22, 26), (3, 33, 39), (0, 44, 52)))

    def test_a_cost_record_exposes_its_metrics(self):
        cost = Cost(1007, 0, 0x2000, 0xE812, length_word(169), 2, time_word(101))
        self.assertEqual((cost.number, cost.metres, cost.deciseconds), (1007, 169, 101))
        self.assertTrue(cost.forward and cost.reverse)
        self.assertEqual((cost.road_type, cost.link_kind), (2, 1))
        self.assertEqual(cost.last_id, 1007)
        self.assertEqual(Cost(1007, 3, 0, 0, 0, 0, None).last_id, 1010)
        self.assertIsNone(Cost(1007, 0, 0, 0, 0, 0, None).deciseconds)

    def test_a_hand_packed_cost_keeps_its_own_word_offsets(self):
        """The words at +6, +8, +10 and +14 are the ones the layout names.

        ``_route`` packs the records field by field, so these numbers are the
        builder's and not the encoder's: id 1000, difference 0, the upper
        word 0x2000 at +6, the access pair 0xE812 at +8, a 250 m length at
        +10, endpoint node 0 and a 150-decisecond time in the last two bytes
        of the sixteen.
        """
        data = _route.graph(nodes=3, boundary_nodes=0, untimed=1)
        start = slots(data)["costs"][0]
        self.assertEqual(unpack_from(">3H", data, start), (3, 3, 1))
        self.assertEqual(unpack_from(">I5H", data, start + 6),
                         (1000, 0, 0x2000, 0xE812, 250, 0))
        self.assertEqual(unpack_from(">H", data, start + 6 + 14), (150,))
        cost = decode_route_frame(data, KEY).costs[0]
        self.assertEqual((cost.id, cost.difference, cost.upper, cost.attributes,
                          cost.length, cost.node, cost.time),
                         (1000, 0, 0x2000, 0xE812, 250, 0, 150))
        self.assertEqual((cost.forward, cost.reverse, cost.link_kind, cost.road_type),
                         (True, True, 1, 2))
        self.assertEqual((cost.metres, cost.deciseconds), (250, 150))

    def test_a_length_or_time_word_keeps_its_magnitude(self):
        for value in (0, 1, 4095, 4096, 4097, 16383, 50000):
            with self.subTest(value=value):
                cost = Cost(1, 0, 0, 0, length_word(value), 0, time_word(value))
                self.assertLessEqual(abs(cost.metres - value), 3)
                self.assertLessEqual(abs(cost.deciseconds - value), 3)
        self.assertEqual(length_word(4095), 4095)
        self.assertEqual(length_word(16384) >> 12, 2)
        with self.assertRaises(RecordFormatError):
            length_word(-1)

    def test_a_grid_sample_keeps_its_position_within_one_step(self):
        grid = Grid(2880, 4320, 2, 2, ((700000, -3500000), (700000, -3495680),
                                       (702880, -3500000), (702880, -3495680)))
        for latitude in (700000, 701234, 702880):
            for longitude in (-3500000, -3498765, -3495680):
                with self.subTest(position=(latitude, longitude)):
                    cell, x, y = grid.sample(latitude, longitude)
                    self.assertEqual(cell, (latitude >= 702880) * 2 + (longitude >= -3495680))
                    back = grid.position(cell, x, y)
                    self.assertLessEqual(abs(back[0] - latitude), 3)
                    self.assertLessEqual(abs(back[1] - longitude), 3)
        with self.assertRaises(RecordFormatError):
            grid.sample(600000, -3500000)
        with self.assertRaises(RecordFormatError):
            grid.position(4, 0, 0)

    def test_an_authored_frame_decodes_to_the_model_it_was_built_from(self):
        edges = [(0, 1), (1, 0), (1, 2), (2, 1)]
        nodes = tuple(
            Node(0, 0, tuple(Link(owner, slot, target, 0, at, False, 180, KEY[1])
                             for slot, (target, at) in enumerate(
                                 (edge[1], index) for index, edge in enumerate(edges)
                                 if edge[0] == owner)), b"")
            for owner in range(3))
        grid = Grid(2880, 4320, 1, 1, ((700000, -3500000),))
        frame = RouteFrame(
            KEY, 12, 0, nodes,
            tuple(Cost(1000 + at, 0, 0, 0xC000, length_word(500 - at), owner,
                       time_word(300 - at)) for at, (owner, _) in enumerate(edges)),
            grid, ((0, 100, 200), (0, 300, 400), (0, 500, 600)),
            ((3, 0, 4, 0xFC30, 7),), (), (), BLOCK * 12)
        data = encode_route_frame(frame)
        self.assertEqual(len(data), BLOCK * 12)
        self.assertEqual(decode_route_frame(data, KEY), frame)

    def test_the_writer_refuses_a_frame_it_cannot_describe(self):
        data = _route.graph(nodes=3, boundary_nodes=0, untimed=0)
        frame = decode_route_frame(data, KEY)
        for field in ("ranks", "allocate", "retained", "gaps"):
            with self.subTest(field=field):
                broken = RouteFrame(**{**frame.__dict__, field: {
                    "ranks": ((1, 0, 0, 0, 0),),
                    "allocate": 24,
                    "retained": (("nodes", b"\0\0"),),
                    "gaps": (("nodes", BLOCK),),
                }[field]})
                with self.assertRaises(RecordFormatError):
                    encode_route_frame(broken)


class FrameRefusalTest(unittest.TestCase):
    """Bytes the codec would have to rewrite are refused, not smoothed over."""

    def test_the_reader_refuses_a_header_or_slot_table_it_does_not_cover(self):
        data = bytearray(_route.graph())
        for value in (47, 48, 49, 50):
            with self.subTest(words=value):
                broken = bytearray(data)
                broken[0:2] = value.to_bytes(2, "big")
                with self.assertRaises(UnsupportedRecord):
                    decode_route_frame(bytes(broken), KEY)
        for at, value, width in ((2, 1, 2), (8, 0, 4), (10, 1, 2)):
            with self.subTest(offset=at):
                broken = bytearray(data)
                broken[at:at + width] = value.to_bytes(width, "big")
                with self.assertRaises(RecordFormatError):
                    decode_route_frame(bytes(broken), KEY)

    def test_the_reader_refuses_fill_it_would_have_to_rewrite(self):
        data = _route.graph(gap=20)
        start = slots(data)["extension_2"][0]
        for at in (start - 1, len(data) - 1):
            with self.subTest(offset=at):
                broken = bytearray(data)
                broken[at] = 1
                with self.assertRaises(RecordFormatError):
                    decode_route_frame(bytes(broken), KEY)

    def test_corrupting_a_generated_frame_is_rejected(self):
        data = _route.graph(nodes=5, boundary_nodes=2, untimed=2)
        spans = slots(data)
        nodes, costs, coordinates = (spans[name][0] for name in
                                     ("nodes", "costs", "coordinates"))
        first_row = nodes + 18 + 6 * 2
        trouble = {
            "node count past the records": (nodes + 2, 2, 1),
            "directed count past the rows": (nodes + 4, 2, 1),
            "rank count without rank rows": (nodes + 6, 2, 2),
            "first block offset not zero": (nodes + 18, 2, 0x3FFF),
            "block offsets out of order": (nodes + 24, 2, 0x3FFF),
            "cost group past the subframe": (costs + 2, 2, 1),
            "a coordinate on a missing grid cell": (coordinates + 42, 1, 9),
        }
        for message, (at, width, value) in trouble.items():
            with self.subTest(message):
                broken = bytearray(data)
                broken[at:at + width] = value.to_bytes(width, "big")
                with self.assertRaises(RecordFormatError):
                    decode_route_frame(bytes(broken), KEY)
        broken = bytearray(data)
        broken[first_row + 2] = 0x7F
        with self.assertRaises(RecordFormatError):
            decode_route_frame(bytes(broken), KEY)


class TableUnitTest(unittest.TestCase):
    """The extended table walk and the two count forms it accepts."""

    def test_a_target_with_a_narrow_level_count_walks_its_rows(self):
        frame = _route.graph(nodes=3, boundary_nodes=0, untimed=0)
        data = _route.route_file(7, frame)
        table = RouteTable(lambda at, size: data[at:at + size], len(data))
        self.assertEqual(table.counts, {-32: 1, 1: 7})
        self.assertEqual(table.total, 8)
        self.assertEqual(len(table.rows), 7)
        self.assertEqual(table.frame((1, 6)), frame)
        self.assertEqual(table.containing((-3500000, 690000, -3400000, 700000), 1),
                         [(1, ordinal) for ordinal in range(7)])
        self.assertEqual(table.containing((0, 0, 1, 1), 1), [])
        with self.assertRaises(RecordFormatError):
            table.region((1, 7))

    def test_a_target_with_a_wide_level_count_keeps_its_block_carry(self):
        frame = _route.graph(nodes=3, boundary_nodes=0, untimed=0)
        count = 87522
        data = _route.route_file(count, frame)
        table = RouteTable(lambda at, size: data[at:at + size], len(data))
        self.assertEqual(table.counts[1], count)
        self.assertGreater(table.table[1] // BLOCK, 0xFFFF)
        self.assertEqual(table.table[1] // BLOCK & 0xFFFF, unpack_from(">H", data, 12)[0])
        self.assertEqual(table.frame((1, 0)), frame)
        self.assertEqual(table.frame((1, count - 1)), frame)

    def test_the_table_reader_refuses_a_layout_it_does_not_cover(self):
        frame = _route.graph(nodes=3, boundary_nodes=0, untimed=0)
        data = bytearray(_route.route_file(4, frame))
        for offset, value in ((3, 1), (47, 0), (47, 2), (48, 7), (13, 0)):
            with self.subTest(offset=offset):
                broken = bytearray(data)
                broken[offset] = value
                with self.assertRaises((RecordFormatError, UnsupportedRecord)):
                    RouteTable(lambda at, size: broken[at:at + size], len(broken))
        with self.assertRaises(RecordFormatError):
            RouteTable(lambda at, size: data[at:at + size], 96)
        sentinel = bytearray(_route.route_file(4, frame))
        sentinel[70:72] = (0xFFFF).to_bytes(2, "big")
        with self.assertRaises(RecordFormatError):
            RouteTable(lambda at, size: sentinel[at:at + size], len(sentinel))
        wrong = bytearray(_route.route_file(4, frame))
        wrong[4:8] = (6).to_bytes(4, "big")
        with self.assertRaises(RecordFormatError):
            RouteTable(lambda at, size: wrong[at:at + size], len(wrong))


@unittest.skipUnless(IMAGES, "set MELCO_NAV_KIWI_IMAGES to a runtime DVD image")
class StockFrameTest(unittest.TestCase):
    """Whole frames the codec did not write re-encode to the same bytes."""

    def test_a_spread_of_stock_level_one_frames_round_trips(self):
        seen = 0
        for key, data in stock_frames():
            try:
                frame = decode_route_frame(data, key)
            except UnsupportedRecord:
                continue
            with self.subTest(region=key):
                self.assertEqual(encode_route_frame(frame), data)
            seen += 1
        self.assertGreaterEqual(seen, 8, "the image yielded too few readable level-1 frames")

    def test_a_corrupted_stock_frame_is_rejected(self):
        checked = 0
        for key, data in stock_frames():
            try:
                decode_route_frame(data, key)
            except UnsupportedRecord:
                continue
            spans = slots(data)
            nodes, costs = spans["nodes"][0], spans["costs"][0]
            trouble = {
                "node count": (nodes + 2, 1),
                "directed count": (nodes + 4, 1),
                "first block offset": (nodes + 18, 0x3F),
                "cost group": (costs + 2, 1),
                "frame ordinal": (2, 1),
            }
            for message, (at, value) in trouble.items():
                with self.subTest(region=key, field=message):
                    broken = bytearray(data)
                    broken[at] ^= value
                    with self.assertRaises((RecordFormatError, UnsupportedRecord)):
                        decode_route_frame(bytes(broken), key)
            checked += 1
            if checked == 3:
                return
        self.fail("no stock level-1 frame could be decoded")


if __name__ == "__main__":
    unittest.main()
