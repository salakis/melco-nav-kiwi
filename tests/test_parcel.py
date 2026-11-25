# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the simple parcel and road record codec."""

from __future__ import annotations

import struct
import unittest
from dataclasses import replace

from melco_nav_kiwi.common import (
    Link,
    LinkNode,
    MediaError,
    Parcel,
    Pid,
    RecordFormatError,
    UnsupportedRecord,
    decode_parcel,
    encode_parcel,
    junction_rings,
    junctions,
    reference_mismatches,
)
from melco_nav_kiwi.demo import add_road, t_junction_parcel

ROAD_FRAME = 86
ROAD_RECORD = 36
PARCEL_HEADER_SW = 43
CLASS_BLOCK = ROAD_FRAME + 16
FIRST_CHAIN = CLASS_BLOCK + 2
CHAIN_HEADER = 16
CHAIN_SHAPE = 22 * 2
CHAIN_NODES = FIRST_CHAIN + CHAIN_HEADER + CHAIN_SHAPE
UNLINKED_BITS = 0x1FFFFFF


def demo_bytes() -> bytes:
    return encode_parcel(t_junction_parcel())


def edited_bytes() -> bytes:
    return encode_parcel(add_road(decode_parcel(demo_bytes())))


def patch(data: bytes, offset: int, value: int, size: int = 2,
          byteorder: str = "big") -> bytes:
    buffer = bytearray(data)
    buffer[offset:offset + size] = value.to_bytes(size, byteorder)
    return bytes(buffer)


def set_bits(data: bytes, offset: int, mask: int, size: int = 2) -> bytes:
    value = int.from_bytes(data[offset:offset + size], "big") | mask
    return patch(data, offset, value, size)


def road_record(size_sw: int, road: bytes) -> bytes:
    """Return a parcel frame whose road record declares ``size_sw`` units."""
    data = bytearray(demo_bytes()[:ROAD_FRAME])
    struct.pack_into(">IH", data, ROAD_RECORD, PARCEL_HEADER_SW, size_sw)
    return bytes(data) + road


def node_records(data: bytes):
    """Yield ``(class, link, node, offset, word)`` for every node record.

    The frame is walked the way its own size fields describe it, so the
    helper follows the encoder's layout instead of hard-coding offsets.
    """
    base = ROAD_FRAME
    classes = data[base + 4]
    for class_index in range(classes):
        offset_sw = struct.unpack_from(">H", data, base + 8 + 4 * class_index)[0]
        polylines = struct.unpack_from(">H", data, base + 10 + 4 * class_index)[0]
        if offset_sw == 0xFFFF:
            continue
        cursor = base + offset_sw * 2 + 2
        for link_index in range(polylines & 0x0FFF):
            header = struct.unpack_from(">I", data, cursor)[0]
            size = ((header >> 16) & 0xFFF) * 2
            nodes, shape_sw, node_add_sw = struct.unpack_from(
                ">HHH", data, cursor + 4
            )
            record = (size - CHAIN_HEADER - shape_sw * 2 - node_add_sw * 2) // nodes
            start = cursor + CHAIN_HEADER + shape_sw * 2
            for node_index in range(nodes):
                offset = start + node_index * record
                yield (class_index, link_index, node_index, offset,
                       struct.unpack_from(">I", data, offset)[0])
            cursor += size


def node_words(data: bytes) -> dict:
    """Return every node word keyed by ``(class, link, node)``."""
    return {(class_index, link_index, node_index): word
            for class_index, link_index, node_index, _, word
            in node_records(data)}


def walk_ring(parcel: Parcel, start):
    """Follow the decoded same-node references from one arm until they stop."""
    order = []
    current = start
    while True:
        order.append(current)
        class_index, link_index, node_index = current
        node = parcel.display_classes[class_index][link_index].nodes[node_index]
        if node.reference is None:
            return tuple(order), False
        current = node.reference
        if current == start:
            return tuple(order), True
        if current in order:
            return tuple(order), False


class PidTest(unittest.TestCase):
    def test_degrees_survive_an_eighth_second_round_trip(self) -> None:
        for degrees in (0.0, 0.5, -0.5, 1.25, -12.75, 45.0):
            with self.subTest(degrees=degrees):
                pid = Pid.from_degrees(degrees)
                self.assertAlmostEqual(pid.degrees, degrees, places=7)
                self.assertEqual(Pid.from_bytes(pid.to_bytes(), 0), pid)

    def test_the_sign_bit_marks_a_southern_corner(self) -> None:
        self.assertLess(Pid.from_degrees(-1.0).degrees, 0.0)
        self.assertGreater(Pid.from_degrees(1.0).degrees, 0.0)


class RealLengthTest(unittest.TestCase):
    def test_hundredths_of_a_metre(self) -> None:
        self.assertEqual(Parcel(real_length_x=25).metres_per_lsb_x, 0.25)

    def test_whole_metres_when_the_high_bit_is_set(self) -> None:
        self.assertEqual(Parcel(real_length_x=0x8005).metres_per_lsb_x, 5.0)


class RoundTripTest(unittest.TestCase):
    def test_the_demo_parcel_re_encodes_to_its_bytes(self) -> None:
        data = demo_bytes()
        decoded = decode_parcel(data)
        self.assertEqual(encode_parcel(decoded), data)
        self.assertEqual(
            [link.polyline() for _, link in decoded.links()],
            [link.polyline() for _, link in t_junction_parcel().links()],
        )

    def test_the_edited_parcel_re_encodes_to_its_bytes(self) -> None:
        original = decode_parcel(demo_bytes())
        data = encode_parcel(add_road(original))
        decoded = decode_parcel(data)
        self.assertEqual(encode_parcel(decoded), data)
        self.assertEqual(len(decoded.links()), 4)

    def test_header_fields_survive_the_round_trip(self) -> None:
        parcel = Parcel(
            corner_lat=Pid.from_degrees(0.5),
            corner_lon=Pid.from_degrees(-0.25),
            block_lat=3,
            block_lon=4,
            split_merge_id=0xC000,
            practical_code=7,
            base_map_flag=0x003A,
            real_length_x=25,
            real_length_y=50,
            route_calc_level=2,
            intersection_total=5,
            display_classes=t_junction_parcel().display_classes,
        )
        decoded = decode_parcel(encode_parcel(parcel))
        self.assertEqual(decoded, parcel)
        self.assertEqual(decoded.metres_per_lsb_y, 0.5)

    def test_a_single_node_link_round_trips(self) -> None:
        parcel = Parcel(display_classes=((
            Link(nodes=(LinkNode(10, 20, "start"),)),
        ),))
        decoded = decode_parcel(encode_parcel(parcel))
        self.assertEqual(decoded, parcel)


class JunctionTest(unittest.TestCase):
    def test_the_original_frame_has_one_three_arm_junction(self) -> None:
        parcel = decode_parcel(demo_bytes())
        found = junctions(parcel)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].arms, ((0, 0, 1), (0, 1, 0), (0, 2, 1)))
        self.assertEqual(found[0].metres(parcel), (512.0, 512.0))

    def test_references_land_on_their_coordinates(self) -> None:
        self.assertEqual(reference_mismatches(decode_parcel(demo_bytes())), ())

    def test_the_added_road_extends_the_junction(self) -> None:
        edited = add_road(decode_parcel(demo_bytes()))
        found = junctions(edited)
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0].arms), 4)


class JunctionRingTest(unittest.TestCase):
    def test_the_original_ring_covers_three_arms_from_every_start(self) -> None:
        parcel = decode_parcel(demo_bytes())
        arms = junctions(parcel)[0].arms
        self.assertEqual(len(arms), 3)
        for arm in arms:
            order, closed = walk_ring(parcel, arm)
            self.assertTrue(closed, arm)
            self.assertEqual(len(order), 3)
            self.assertEqual(set(order), set(arms))
        rings = junction_rings(parcel)
        self.assertEqual([len(ring) for ring in rings], [3])
        self.assertEqual(set(rings[0]), set(arms))

    def test_the_edited_ring_covers_four_arms_from_every_start(self) -> None:
        parcel = decode_parcel(edited_bytes())
        arms = junctions(parcel)[0].arms
        self.assertEqual(len(arms), 4)
        for arm in arms:
            order, closed = walk_ring(parcel, arm)
            self.assertTrue(closed, arm)
            self.assertEqual(len(order), 4)
            self.assertEqual(set(order), set(arms))
        rings = junction_rings(parcel)
        self.assertEqual([len(ring) for ring in rings], [4])
        self.assertEqual(set(rings[0]), set(arms))

    def test_the_edit_inserts_one_arm_into_the_ring(self) -> None:
        original = decode_parcel(demo_bytes())
        edited = decode_parcel(edited_bytes())
        before = junction_rings(original)[0]
        after = junction_rings(edited)[0]
        self.assertEqual(after[:3], before)
        added = (0, len(edited.display_classes[0]) - 1, 0)
        self.assertEqual(after[3], added)
        self.assertEqual(edited.display_classes[0][added[1]].nodes[0].reference,
                         before[0])
        self.assertEqual(edited.display_classes[0][before[-1][1]]
                         .nodes[before[-1][2]].reference, added)

    def test_matching_coordinates_alone_do_not_make_a_ring(self) -> None:
        parcel = t_junction_parcel()
        stem, east, west = parcel.display_classes[0]
        second = west.nodes[1]
        broken = replace(parcel, display_classes=((
            stem, east,
            replace(west, nodes=(west.nodes[0], replace(second, reference=None))),
        ), ()))
        decoded = decode_parcel(encode_parcel(broken))
        self.assertEqual(reference_mismatches(decoded), ())
        self.assertEqual(len(junctions(decoded)[0].arms), 3)
        with self.assertRaises(RecordFormatError):
            junction_rings(decoded)

    def test_arms_pointing_at_one_arm_do_not_make_a_ring(self) -> None:
        parcel = t_junction_parcel()
        stem, east, west = parcel.display_classes[0]
        broken = replace(parcel, display_classes=((
            stem,
            replace(east, nodes=(replace(east.nodes[0],
                                         reference=(0, 0, 1)), east.nodes[1])),
            west,
        ), ()))
        decoded = decode_parcel(encode_parcel(broken))
        self.assertEqual(reference_mismatches(decoded), ())
        with self.assertRaises(RecordFormatError):
            junction_rings(decoded)


class AbsentFrameRecordTest(unittest.TestCase):
    def test_both_absent_frames_use_a_null_displacement(self) -> None:
        for data in (demo_bytes(), edited_bytes()):
            self.assertEqual(data[42:48], b"\xff\xff\xff\xff\x00\x00")
            self.assertEqual(data[48:54], b"\xff\xff\xff\xff\x00\x00")
            self.assertEqual(encode_parcel(decode_parcel(data)), data)

    def test_a_zero_absent_record_is_outside_the_subset(self) -> None:
        data = bytearray(demo_bytes())
        data[42:48] = b"\x00" * 6
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(bytes(data))

    def test_an_absent_record_with_a_size_is_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 46, 4))

    def test_an_absent_record_with_a_displacement_is_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 42, 44, 4))


class CanonicalWordTest(unittest.TestCase):
    def test_a_second_display_scale_flag_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), CLASS_BLOCK, 0x4000))

    def test_route_calculation_bits_below_the_level_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), ROAD_FRAME + 6, 0x0001))

    def test_display_class_bits_above_the_polyline_count_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), ROAD_FRAME + 10, 0x1000))

    def test_link_chain_bits_between_size_and_header_size_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), FIRST_CHAIN, 0x0100, 4))

    def test_link_chain_node_count_bits_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), FIRST_CHAIN + 4, 0x0800))

    def test_shape_block_size_bits_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), FIRST_CHAIN + 6, 0x1000))

    def test_node_additional_block_size_bits_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), FIRST_CHAIN + 8, 0x1000))

    def test_an_elevation_block_size_bits_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), FIRST_CHAIN + 10, 0x1000))

    def test_a_regulation_block_size_bits_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(set_bits(demo_bytes(), FIRST_CHAIN + 12, 0x1000))

    def test_a_zero_metres_word_is_rejected(self) -> None:
        for value in (0, 0x8000):
            with self.subTest(value=value):
                with self.assertRaises(RecordFormatError):
                    decode_parcel(patch(demo_bytes(), 20, value))


class UnlinkedNodeTest(unittest.TestCase):
    """A node without a same-node reference writes all ones in bits 24-0."""

    def test_both_demo_frames_write_their_node_words(self) -> None:
        expected = {
            "original": (0x41FFFFFF, 0x80000200, 0x40000401,
                         0x81FFFFFF, 0x41FFFFFF, 0x80000001),
            "edited": (0x41FFFFFF, 0x80000200, 0x40000401, 0x81FFFFFF,
                       0x41FFFFFF, 0x80000600, 0x40000001, 0x81FFFFFF),
        }
        for name, data in (("original", demo_bytes()), ("edited", edited_bytes())):
            with self.subTest(frame=name):
                words = tuple(word for _, _, _, _, word in node_records(data))
                self.assertEqual(words, expected[name])
                for word in words:
                    if word & UNLINKED_BITS == UNLINKED_BITS:
                        self.assertEqual(word & 0x3E000000, 0)

    def test_an_unlinked_node_keeps_its_node_type(self) -> None:
        parcel = Parcel(display_classes=((Link(nodes=(
            LinkNode(100, 100, "middle"),
            LinkNode(200, 200, "start"),
            LinkNode(300, 300, "end"),
        )),),))
        data = encode_parcel(parcel)
        words = [word for _, _, _, _, word in node_records(data)]
        self.assertEqual(words, [0x01FFFFFF, 0x41FFFFFF, 0x81FFFFFF])
        decoded = decode_parcel(data)
        self.assertEqual(
            [node.kind for node in decoded.display_classes[0][0].nodes],
            ["middle", "start", "end"],
        )
        self.assertEqual(encode_parcel(decoded), data)

    def test_an_unlinked_record_keeps_its_shape_offset(self) -> None:
        data = demo_bytes()
        record = next(offset for class_index, link_index, node_index, offset, _
                      in node_records(data)
                      if (class_index, link_index, node_index) == (0, 0, 0))
        self.assertEqual(data[record:record + 4], b"\x41\xff\xff\xff")
        self.assertEqual(data[record + 4:record + 6], b"\x00\x00")
        self.assertEqual(data[record + 8:record + 10], b"\x00\x00")
        node_add = struct.unpack_from(">H", data, record + 6)[0]
        self.assertEqual(ROAD_FRAME + node_add * 2, CHAIN_NODES + 2 * 10)
        shape = struct.unpack_from(">H", data, ROAD_FRAME + node_add * 2)[0]
        self.assertEqual(ROAD_FRAME + shape * 2, FIRST_CHAIN + CHAIN_HEADER)

    def test_a_node_without_a_reference_needs_all_ones(self) -> None:
        for word in (0x40FFFFFF, 0x41FFFF00, 0x41FFFEFF, 0x401FFFFF):
            with self.subTest(word="%08X" % word):
                with self.assertRaises(UnsupportedRecord):
                    decode_parcel(patch(demo_bytes(), CHAIN_NODES, word, 4))

    def test_a_reference_cannot_use_the_unlinked_chain(self) -> None:
        parcel = Parcel(display_classes=((Link(nodes=(
            LinkNode(10, 10, "start", reference=(0, 0xFFF, 0)),
            LinkNode(20, 20, "end"),
        )),),))
        with self.assertRaises(RecordFormatError):
            encode_parcel(parcel)

    def test_the_ring_arms_are_the_nodes_with_a_reference(self) -> None:
        for data, arms in ((demo_bytes(), 3), (edited_bytes(), 4)):
            with self.subTest(arms=arms):
                parcel = decode_parcel(data)
                words = node_words(data)
                ring = junction_rings(parcel)[0]
                self.assertEqual(len(ring), arms)
                referenced = {key for key, word in words.items()
                              if word & UNLINKED_BITS != UNLINKED_BITS}
                self.assertEqual(referenced, set(ring))
                self.assertEqual(len(words) - len(referenced), arms)
                self.assertEqual(encode_parcel(decode_parcel(data)), data)


class ByteExactGuaranteeTest(unittest.TestCase):
    def test_a_full_signed_byte_step_round_trips(self) -> None:
        parcel = Parcel(display_classes=((
            Link(nodes=(LinkNode(200, 200, "start", interpolation=((72, 200),)),
                        LinkNode(72, 200, "end"))),
        ),))
        decoded = decode_parcel(encode_parcel(parcel))
        self.assertEqual(decoded, parcel)

    def test_every_accepted_mutation_re_encodes_to_its_bytes(self) -> None:
        for data in (demo_bytes(), edited_bytes()):
            for offset in range(0, len(data) - 1, 2):
                for bit in range(16):
                    mutated = bytearray(data)
                    value = struct.unpack_from(">H", mutated, offset)[0] ^ (1 << bit)
                    struct.pack_into(">H", mutated, offset, value)
                    mutated = bytes(mutated)
                    try:
                        decoded = decode_parcel(mutated)
                    except MediaError:
                        continue
                    self.assertEqual(encode_parcel(decoded), mutated,
                                     "byte %d bit %d" % (offset, bit))


class RejectionTest(unittest.TestCase):
    def test_a_short_frame_is_rejected(self) -> None:
        with self.assertRaises(RecordFormatError):
            decode_parcel(demo_bytes()[:10])

    def test_another_header_size_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 0, 44))

    def test_a_region_list_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 34, 1))

    def test_a_route_guidance_frame_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 32, 3))

    def test_non_zero_header_bytes_are_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 60, 1))

    def test_a_background_frame_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 42, 43, 4))

    def test_a_road_frame_elsewhere_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), 36, 44, 4))

    def test_extra_bytes_after_the_road_frame_are_rejected(self) -> None:
        with self.assertRaises(RecordFormatError):
            decode_parcel(demo_bytes() + b"\x00\x00")

    def test_a_truncated_road_frame_is_rejected(self) -> None:
        with self.assertRaises(RecordFormatError):
            decode_parcel(demo_bytes()[:-2])

    def test_additional_frames_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), ROAD_FRAME + 5, 1, 1))

    def test_an_elevation_block_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), FIRST_CHAIN + 10, 1))

    def test_a_regulation_block_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), FIRST_CHAIN + 12, 1))

    def test_link_attributes_outside_the_subset_are_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), FIRST_CHAIN + 14, 0x3001))

    def test_a_street_address_flag_is_rejected(self) -> None:
        data = patch(demo_bytes(), FIRST_CHAIN, 0x00008008, 4)
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(data)

    def test_node_additional_flags_are_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), CHAIN_NODES + 4, 0x4000))

    def test_a_sub_link_type_is_outside_the_subset(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), CHAIN_NODES + 8, 1))

    def test_a_node_additional_record_must_point_at_its_shape(self) -> None:
        with self.assertRaises(RecordFormatError):
            decode_parcel(patch(demo_bytes(), CHAIN_NODES + 20, 0))

    def test_a_missing_node_add_offset_is_rejected(self) -> None:
        with self.assertRaises(RecordFormatError):
            decode_parcel(patch(demo_bytes(), CHAIN_NODES + 6, 0))

    def test_a_mismatched_reference_is_rejected(self) -> None:
        data = bytearray(demo_bytes())
        offset = CHAIN_NODES + 10
        field = struct.unpack_from(">I", data, offset)[0]
        field = (field & ~(0xFFF << 9)) | (2 << 9)
        struct.pack_into(">I", data, offset, field)
        with self.assertRaises(RecordFormatError):
            decode_parcel(bytes(data))

    def test_a_merged_parcel_coordinate_is_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), CLASS_BLOCK + 2 + 16 + 2, 0x2000))

    def test_a_shape_flag_is_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), FIRST_CHAIN + 16, 0x8000))

    def test_a_display_class_erase_flag_is_rejected(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            decode_parcel(patch(demo_bytes(), CLASS_BLOCK, 0x8001))

    def test_a_wide_shape_step_is_rejected_on_encode(self) -> None:
        parcel = Parcel(display_classes=((
            Link(nodes=(LinkNode(0, 0, "start", interpolation=((300, 0),)),
                        LinkNode(4095, 0, "end"))),
        ),))
        with self.assertRaises(RecordFormatError):
            encode_parcel(parcel)

    def test_a_reference_outside_the_parcel_is_rejected_on_encode(self) -> None:
        parcel = Parcel(display_classes=((
            Link(nodes=(LinkNode(0, 0, "start", reference=(0, 5, 0)),
                        LinkNode(10, 0, "end"))),
        ),))
        with self.assertRaises(RecordFormatError):
            encode_parcel(parcel)

    def test_an_empty_class_list_is_rejected_on_encode(self) -> None:
        with self.assertRaises(UnsupportedRecord):
            encode_parcel(Parcel(display_classes=()))


class FrameBoundsTest(unittest.TestCase):
    def test_a_zero_size_road_frame_is_rejected(self) -> None:
        with self.assertRaises(RecordFormatError):
            decode_parcel(road_record(0, b""))

    def test_a_short_road_frame_is_a_record_error(self) -> None:
        for size_sw in (1, 2, 3):
            with self.subTest(size_sw=size_sw):
                with self.assertRaises(RecordFormatError):
                    decode_parcel(road_record(size_sw, b"\x00" * (size_sw * 2)))

    def test_a_truncated_class_table_is_a_record_error(self) -> None:
        road = struct.pack(">HHBBH", 6, 0, 1, 0, 0)
        with self.assertRaises(RecordFormatError):
            decode_parcel(road_record(len(road) // 2, road))

    def test_a_class_block_without_its_display_scale_is_a_record_error(self) -> None:
        road = struct.pack(">HHBBH", 6, 0, 1, 0, 0) + struct.pack(">HH", 6, 1)
        with self.assertRaises(RecordFormatError):
            decode_parcel(road_record(len(road) // 2, road))

    def test_a_truncated_link_chain_is_a_record_error(self) -> None:
        road = (struct.pack(">HHBBH", 6, 0, 1, 0, 0)
                + struct.pack(">HH", 6, 1)
                + struct.pack(">H", 0x8000)
                + b"\x00" * 6)
        with self.assertRaises(RecordFormatError):
            decode_parcel(road_record(len(road) // 2, road))


if __name__ == "__main__":
    unittest.main()
