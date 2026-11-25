# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
import struct
import unittest

from melco_nav_kiwi.common.errors import RecordFormatError, UnsupportedRecord
from melco_nav_kiwi.common.geometry import ParcelGrid
from melco_nav_kiwi.common.parcel import decode_parcel, encode_parcel, junction_rings
from melco_nav_kiwi.demo import t_junction_parcel
from melco_nav_kiwi.mmm_plus_branch import append_branch, relocate_parcel_record


class BranchTest(unittest.TestCase):
    def setUp(self):
        parcel = t_junction_parcel()
        self.frame = encode_parcel(parcel)
        self.slot = self.frame.ljust((len(self.frame) + 31) // 32 * 32, b"\0")
        x, y = parcel.display_classes[0][0].nodes[-1].x, parcel.display_classes[0][0].nodes[-1].y
        self.points = [(x + 50 * i, y + 40 * i) for i in range(8)]
        grid = ParcelGrid(0, 0, 0.25, 0.25)
        self.line = {
            "type": "LineString",
            "coordinates": [grid.geojson_position(*point) for point in self.points],
        }

    def test_append_one_chain_and_splice_the_same_node_ring(self):
        added = append_branch(self.slot, (0, 0, 1), self.line)
        result = decode_parcel(added.parcel[:len(self.frame) + 64])
        self.assertEqual(added.growth, 64)
        self.assertEqual(added.branch, (0, 3, 0))
        self.assertEqual(len(result.display_classes[0]), 4)
        self.assertEqual(result.display_classes[0][-1].polyline(), tuple(self.points))
        self.assertIsNone(result.display_classes[0][-1].nodes[-1].reference)
        self.assertEqual(tuple(map(len, junction_rings(result))), (4,))
        self.assertEqual(result.display_classes[0][0].nodes[-1].reference, added.branch)
        self.assertEqual(added.parcel[len(self.frame)+64:], self.slot[len(self.frame):])

    def test_moves_later_frame_without_rewriting_its_payload(self):
        with_background = bytearray(self.slot)
        struct.pack_into(">IH", with_background, 42, len(self.frame) // 2, 3)
        marker = b"opaque"
        with_background[len(self.frame):len(self.frame) + len(marker)] = marker
        added = append_branch(bytes(with_background), (0, 0, 1), self.line)
        self.assertEqual(struct.unpack_from(">IH", added.parcel, 42),
                         (len(self.frame) // 2 + 32, 3))
        self.assertEqual(added.parcel[len(self.frame) + 64:][:len(marker)], marker)

    def test_relocation_updates_only_named_address_and_sizes(self):
        added = append_branch(self.slot, (0, 0, 1), self.line)
        old = bytearray(bytes(range(28)))
        old[8:12] = b"0.2\0"
        struct.pack_into(">IH", old, 2, 0x1C0, len(self.slot) // 32)
        struct.pack_into(">H", old, 20, added.old_basic_size // 32)
        record = relocate_parcel_record(bytes(old), "0.2", 2048, 4096 + 64, added)
        self.assertEqual(struct.unpack_from(">IH", record, 2), (0x2C2, len(added.parcel) // 32))
        self.assertEqual(struct.unpack_from(">H", record, 20)[0], added.old_basic_size // 32 + 2)
        self.assertEqual(record[:2] + record[8:20] + record[22:], old[:2] + old[8:20] + old[22:])
        with self.assertRaisesRegex(RecordFormatError, "does not match"):
            relocate_parcel_record(bytes(old), "0.2", 2080, 4096, added)

    def test_requires_connected_anchor_and_matching_start(self):
        with self.assertRaisesRegex(UnsupportedRecord, "unlinked"):
            append_branch(self.slot, (0, 0, 0), self.line)
        with self.assertRaisesRegex(RecordFormatError, "start at the junction"):
            reversed_line = dict(self.line, coordinates=self.line["coordinates"][::-1])
            append_branch(self.slot, (0, 0, 1), reversed_line)
