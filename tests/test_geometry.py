# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
import math
import struct
import unittest

from melco_nav_kiwi.common.errors import RecordFormatError, UnsupportedRecord
from melco_nav_kiwi.common.geometry import ParcelGrid, replace_interpolation


class GeometryEditTest(unittest.TestCase):
    grid = ParcelGrid(0, 0, 1, 1)
    start, end = (128, 128), (200, 128)
    shape = struct.pack(">HHHbbbbHHH", 0x2002, *start, 24, 0, 24, 0, 0, *end)
    data = b"head" + shape + b"tail"

    def line(self, points):
        coords = []
        for x, y in points:
            lat = y / 111_320
            coords.append([x / (111_320 * math.cos(math.radians(lat))), lat])
        return {"type": "LineString", "coordinates": coords}

    def edit(self, points):
        return replace_interpolation(self.data, 4, 14, self.grid, self.line(points))

    def test_edit_changes_only_the_interpolation_bytes(self):
        result = self.edit([self.start, (150, 180), (180, 180), self.end])
        self.assertEqual(result, self.data[:10] + b"\x16\x34\x1e\x00" + self.data[14:])

    def test_move_endpoint_and_change_count_are_rejected(self):
        with self.assertRaisesRegex(UnsupportedRecord, "both endpoints"):
            self.edit([self.start, (150, 180), (180, 180), (201, 128)])
        with self.assertRaisesRegex(UnsupportedRecord, "interpolation count"):
            self.edit([self.start, (150, 180), self.end])

    def test_step_outside_signed_byte_is_rejected(self):
        with self.assertRaisesRegex(UnsupportedRecord, "signed byte"):
            self.edit([self.start, (128, 256), (180, 180), self.end])
        result = self.edit([self.start, (128, 0), (180, 10), self.end])
        self.assertEqual(result[10:12], b"\x00\x80")

    def test_malformed_shape_span_is_rejected(self):
        line = self.line([self.start, (150, 180), (180, 180), self.end])
        with self.assertRaisesRegex(RecordFormatError, "interpolation count"):
            replace_interpolation(self.data, 4, 12, self.grid, line)
