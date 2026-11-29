# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for standard-cell route grids and the mirrored level-2 network."""

from __future__ import annotations

import struct
import unittest

import _routed

from melco_nav_kiwi.common.errors import UnsupportedRecord
from melco_nav_kiwi.common.route_author import pack_frame
from melco_nav_kiwi.common.route_grid import (
    STANDARD_CELL, aligned_window, angle_bytes, grid_problems, regrid,
)
from melco_nav_kiwi.common.route_region import RegionTable, decode_route_frame
from melco_nav_kiwi.common.route_upper import add_upper_level

ANDORRA = (39592, 1221120, 52128, 1229184)
"""The generated Andorra level-1 extent (west, south, east, north), 1/8 arc-second."""

POSITIONS = ((43000, 1224000), (44000, 1224500), (51000, 1228000))
"""Three level-1 nodes, (east, north)."""


def l1_frame(ordinal: int) -> bytes:
    """A three-node chain on the copied template grid: one 12384 x 8064 cell off the bounds."""
    grid = (8064, 12384, ((1221120, 39744),))
    nodes = ((False, (_routed.link_row(1, 0),)),
             (False, (_routed.link_row(0, 1), _routed.link_row(2, 2))),
             (False, (_routed.link_row(1, 3),)))
    costs = (_routed.cost_row(900001, 0, 39), _routed.cost_row(900001, 1, 39),
             _routed.cost_row(900002, 1, 52), _routed.cost_row(900002, 2, 52))
    return _routed.region_frame(ordinal, 1024, grid=grid, nodes=nodes, costs=costs, positions=POSITIONS)


def empty_frame(ordinal: int) -> bytes:
    allocation = bytearray(96)
    struct.pack_into(">HH", allocation, 0, 47, ordinal)
    return pack_frame(bytes(allocation), {})


def region_file() -> bytes:
    """Five levels as the generated payload has them: dummy, 6, 4, 2 (parent) and two level-1 regions."""
    europe = (0, 1209600, 492480, 1699200)
    regions = [((6, 0), europe, (0, 0, 1), empty_frame(0)),
               ((4, 0), europe, (0, 0, 1), empty_frame(0)),
               ((2, 0), europe, (0, 0, 2), empty_frame(0)),
               ((1, 0), ANDORRA, (0, 0, 0), l1_frame(0)),
               ((1, 1), (182392, 1536000, 489592, 1689600), (0, 0, 0), empty_frame(1))]
    levels = (6, 4, 2, 1)
    table_at = 512
    rows = bytearray(_routed.angle(0) * 4 + struct.pack(">3HIH", 0xFFFF, 0, 0, 0xFFFFFFFF, 0))
    table_length = -(-(1 + len(regions)) * 24 // 32) * 32
    cursor = table_at + table_length
    frames = bytearray()
    for _key, (west, south, east, north), (parent, child, children), frame in regions:
        rows += _routed.angle(north) + _routed.angle(south) + _routed.angle(west) + _routed.angle(east)
        rows += struct.pack(">3HIH", parent, child, children, _routed.address(cursor), len(frame) // 32)
        frames += frame
        cursor += len(frame)
    header = struct.pack(">HBBIIH", (50 + 18 * (1 + len(levels))) // 2, 0, 0, 1 + len(regions),
                         _routed.address(table_at), table_length // 32)
    header += bytes(12) + struct.pack(">I", 0xFFFFFFFF) + bytes(16)
    header += struct.pack(">BBH", 1 + len(levels), 0, 9)
    header += struct.pack(">9H", 0x8000, 1, 12, 0, 0, 0, 0, 0, 0)
    for level in levels:
        header += struct.pack(">9H", (level << 10) | 0x95, 2 if level == 1 else 1, 12, 3, 3, 7, 1, 2, 0)
    return bytes(header).ljust(table_at, b"\0") + bytes(rows).ljust(table_length, b"\0") + bytes(frames)


def frame_of(data: bytes, key):
    table = RegionTable(lambda at, n: data[at:at + n], len(data))
    region = table.region(key)
    return table, region, data[region.start:region.start + region.length]


class AlignedWindowTest(unittest.TestCase):
    def test_andorra_needs_five_aligned_cells(self):
        self.assertEqual(aligned_window(ANDORRA, 1), ((38400, 1219200, 62400, 1231200), 5))

    def test_level_two_parent_is_two_cells(self):
        self.assertEqual(aligned_window((38400, 1219200, 62400, 1231200), 2),
                         ((38400, 1219200, 76800, 1238400), 2))

    def test_windows_are_multiples_of_the_cell(self):
        (west, south, east, north), k = aligned_window((-5000, -3000, -100, -10), 1)
        cell_lon, cell_lat = STANDARD_CELL[1]
        self.assertEqual((west % cell_lon, south % cell_lat), (0, 0))
        self.assertEqual((east - west, north - south), (k * cell_lon, k * cell_lat))
        self.assertTrue(west <= -5000 and east >= -100 and south <= -3000 and north >= -10)

    def test_refusals(self):
        with self.assertRaises(UnsupportedRecord):
            aligned_window((0, 0, 100000, 10), 1)                    # more than 7 x 7 cells
        with self.assertRaises(UnsupportedRecord):
            aligned_window(ANDORRA, 4)                               # level 4 mapping untraced

    def test_sign_magnitude_angles(self):
        self.assertEqual(angle_bytes(-1), b"\x80\x00\x01")
        self.assertEqual(angle_bytes(1219200), (1219200).to_bytes(3, "big"))


class GridTest(unittest.TestCase):
    def test_template_grid_is_reported(self):
        problems = grid_problems(l1_frame(0), (1, 0), ANDORRA)
        self.assertTrue(any("multiples" in p for p in problems))
        self.assertTrue(any("standard" in p for p in problems))

    def test_regrid_conforms_and_keeps_positions(self):
        bounds, _ = aligned_window(ANDORRA, 1)
        before = decode_route_frame(l1_frame(0), (1, 0)).coordinates
        out = regrid(l1_frame(0), (1, 0), bounds, room=512)
        self.assertEqual(grid_problems(out, (1, 0), bounds), [])
        after = decode_route_frame(out, (1, 0)).coordinates
        cell_lon, cell_lat = STANDARD_CELL[1]
        for (ax, ay), (bx, by) in zip(after, before):
            self.assertLessEqual(abs(ax - bx), cell_lon)               # one 1/4096-cell step
            self.assertLessEqual(abs(ay - by), cell_lat)

    def test_regrid_refuses_non_square_bounds(self):
        with self.assertRaises(UnsupportedRecord):
            regrid(l1_frame(0), (1, 0), (38400, 1219200, 62400, 1228800))


class UpperLevelTest(unittest.TestCase):
    def setUp(self):
        self.data, self.report = add_upper_level(region_file())

    def test_report_and_padding(self):
        self.assertEqual(self.report.level1_bounds, (38400, 1219200, 62400, 1231200))
        self.assertEqual(self.report.level2_bounds, (38400, 1219200, 76800, 1238400))
        self.assertEqual((self.report.level1_cells, self.report.level2_cells), (5, 2))
        self.assertEqual(self.report.moved_siblings, [(1, 1)])
        self.assertEqual(len(self.data) % 2048, 0)

    def test_both_levels_conform(self):
        for key, bounds in (((1, 0), self.report.level1_bounds), ((2, 0), self.report.level2_bounds)):
            table, region, frame = frame_of(self.data, key)
            self.assertEqual(region.bounds, bounds)
            self.assertEqual(grid_problems(frame, key, bounds), [], key)

    def test_level_one_names_its_twins(self):
        _, _, frame = frame_of(self.data, (1, 0))
        decoded = decode_route_frame(frame, (1, 0))
        self.assertEqual([n.upper[0].node for n in decoded.nodes], [0, 1, 2])
        self.assertTrue(all(not n.upper[0].explicit for n in decoded.nodes))
        self.assertTrue(all(c.upper_levels == 1 for c in decoded.costs))

    def test_level_two_mirrors_the_graph(self):
        _, _, l1 = frame_of(self.data, (1, 0))
        _, _, l2 = frame_of(self.data, (2, 0))
        a, b = decode_route_frame(l1, (1, 0)), decode_route_frame(l2, (2, 0))
        self.assertEqual(len(a.nodes), len(b.nodes))
        self.assertEqual([(c.id, c.difference) for c in a.costs], [(c.id, c.difference) for c in b.costs])
        cell_lon, cell_lat = STANDARD_CELL[2]
        for (ax, ay), (bx, by) in zip(a.coordinates, b.coordinates):
            self.assertLessEqual(abs(ax - bx), cell_lon + STANDARD_CELL[1][0])   # one step per grid
            self.assertLessEqual(abs(ay - by), cell_lat + STANDARD_CELL[1][1])

    def test_sibling_sits_in_a_free_cell(self):
        table, region, _ = frame_of(self.data, (1, 1))
        west, south, east, north = region.bounds
        l1 = self.report.level1_bounds
        l2 = self.report.level2_bounds
        self.assertEqual((east - west, north - south), STANDARD_CELL[1])
        self.assertTrue(l2[0] <= west and east <= l2[2] and l2[1] <= south and north <= l2[3])
        self.assertTrue(west >= l1[2] or north <= l1[1] or south >= l1[3] or east <= l1[0])

    def test_second_run_is_refused(self):
        with self.assertRaises(UnsupportedRecord):
            add_upper_level(self.data)



class CommandTest(unittest.TestCase):
    def test_add_route_upper_level_command(self):
        import io
        import json
        import tempfile
        from contextlib import redirect_stdout
        from pathlib import Path
        from melco_nav_kiwi.cli import main
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "REGION.KWI", Path(tmp) / "out.KWI"
            source.write_bytes(region_file())
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                self.assertEqual(main(["add-route-upper-level", str(source), str(output)]), 0)
            self.assertEqual(json.loads(buffer.getvalue())["level1_cells"], 5)
            self.assertEqual(output.read_bytes(), add_upper_level(region_file())[0])


if __name__ == "__main__":
    unittest.main()
