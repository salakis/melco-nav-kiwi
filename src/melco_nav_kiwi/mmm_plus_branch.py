# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Append one display-only branch to an existing MMM+ junction."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .common.errors import RecordFormatError, UnsupportedRecord
from .common.geometry import (
    METRES_PER_DEGREE_LATITUDE, PARCEL_SPAN, ParcelGrid, SHAPE_HEADER,
    _corner, _metres, _points, _word,
)
from .common.parcel import Link, LinkNode, UNLINKED_NODE_BITS, _encode_link

BLOCK = 32
BRANCH_POSITIONS = 8
NodeAddress = tuple[int, int, int]


@dataclass(frozen=True)
class _Node:
    offset: int
    word: int
    point: tuple[int, int]

    def next(self) -> NodeAddress:
        if (self.word >> 9) & 0xFFF == 0xFFF:
            raise UnsupportedRecord("the selected junction has an unlinked arm")
        return (self.word >> 21 & 0xF, self.word >> 9 & 0xFFF, self.word & 0x1FF)


@dataclass(frozen=True)
class BranchEdit:
    parcel: bytes
    branch: NodeAddress
    old_basic_size: int
    old_slot_size: int
    old_ring: tuple[NodeAddress, ...]

    @property
    def growth(self) -> int:
        return len(self.parcel) - self.old_slot_size


def _round_blocks(length: int) -> int:
    return (length + BLOCK - 1) // BLOCK


def _frame_layout(data: bytes) -> tuple[int, int, int, dict[int, int], int]:
    if len(data) < 54 or len(data) % BLOCK:
        raise RecordFormatError("expected one complete block-aligned parcel slot")
    header = _word(data, 0) * 2
    records = 36 + _word(data, 34) * 4
    if not 0 <= records <= header - 18 or header > len(data):
        raise RecordFormatError("invalid parcel frame table")
    if _word(data, 12) >> 14 not in (1, 3):
        raise UnsupportedRecord("expected a whole parcel or one of its split frames")
    frames = {}
    next_offset = header
    basic_end = header
    for index, at in enumerate(range(records, header - 5, 6)):
        offset, size = struct.unpack_from(">IH", data, at)
        if index >= 3 and not any(data[at:header]):
            break  # The short frame table in the generated parcel has a zero tail.
        if (offset, size) == (0xFFFFFFFF, 0):
            continue
        start, length = offset * 2, size * 2
        if not next_offset <= start < start + length <= len(data):
            raise RecordFormatError("invalid or overlapping parcel frame")
        if index == 0 and start != header:
            raise RecordFormatError("the road frame must follow the parcel header")
        frames[at] = start
        next_offset = start + length
        if index < 3:
            basic_end = next_offset
    if records not in frames:
        raise RecordFormatError("the parcel has no road frame")
    road_end = header + _word(data, records + 4) * 2
    return records, header, road_end, frames, _round_blocks(basic_end) * BLOCK


def _class_chains(data: bytes, road: int, end: int) -> tuple[list[list[int]], int]:
    if road + 8 > end:
        raise RecordFormatError("truncated road header")
    display_classes, extra = data[road + 4:road + 6]
    limit = road + _word(data, road) * 2
    if not 1 <= display_classes <= 16 or limit != road + 8 + 4 * (display_classes + extra):
        raise RecordFormatError("invalid road distribution header")
    if limit > end:
        raise RecordFormatError("truncated road class table")
    for at in range(road + 8 + 4 * display_classes, limit, 4):
        if struct.unpack_from(">HH", data, at) != (0xFFFF, 0):
            raise UnsupportedRecord("a road supplementary frame needs separate handling")

    cursor = limit
    classes = []
    tail_class = None
    for index in range(display_classes):
        disp, count = struct.unpack_from(">HH", data, road + 8 + 4 * index)
        chains = []
        classes.append(chains)
        count &= 0xFFF
        if disp == 0xFFFF and count == 0:
            continue
        if not count or road + disp * 2 != cursor or cursor + 2 > end:
            raise RecordFormatError("display classes do not tile the road frame")
        cursor += 2  # Display-scale flags.
        for _ in range(count):
            if cursor + 16 > end:
                raise RecordFormatError("truncated link chain header")
            size = (_word(data, cursor) & 0xFFF) * 2
            if size < 16 or cursor + size > end:
                raise RecordFormatError("invalid link chain span")
            chains.append(cursor)
            cursor += size
        tail_class = index
    if cursor != end or tail_class is None:
        raise UnsupportedRecord("expected a road frame ending in its final display class")
    return classes, tail_class


def _read_node(data: bytes, classes: list[list[int]], address: NodeAddress) -> _Node:
    cls, chain, number = address
    if min(address) < 0 or cls >= len(classes) or chain >= len(classes[cls]):
        raise RecordFormatError("the junction reference names a missing chain")
    start = classes[cls][chain]
    first, flags, count, shape, added, elev, regulation = struct.unpack_from(">7H", data, start)
    count &= 0x7FF
    if first & 0x8000 or number >= count:
        raise RecordFormatError("the junction reference names an erased chain or missing node")
    end = start + 2 * (first & 0xFFF)
    shape_start = start + 2 * (flags & 0xFF)
    connections = shape_start + 2 * (shape & 0xFFF)
    if not start + 16 <= shape_start <= connections <= end:
        raise RecordFormatError("the shape block exceeds its chain")
    street_size = 2 * (_word(data, shape_start - 2) & 0xFFF) if flags & 0x8000 else 0
    tail = 2 * ((added & 0xFFF) + (elev & 0xFFF) + (regulation & 0xFFF))
    tail += (8 if first & 0x4000 else 0) + street_size
    if connections + 10 * count + tail != end:
        raise UnsupportedRecord("expected ten-byte node connections in the junction chain")
    at = shape_start
    for _ in range(number + 1):
        if at + SHAPE_HEADER.size > connections:
            raise RecordFormatError("truncated shape record in the junction chain")
        attr, x, y = SHAPE_HEADER.unpack_from(data, at)
        at += SHAPE_HEADER.size + 2 * (attr & 0x3FF)
        if at > connections:
            raise RecordFormatError("truncated shape delta in the junction chain")
    node_at = connections + 10 * number
    word = struct.unpack_from(">I", data, node_at)[0]
    if word & 0x20000000 or word >> 30 == 3 or max(x, y) >= PARCEL_SPAN:
        raise UnsupportedRecord("expected an interior, unmerged junction node")
    return _Node(node_at, word, (x, y))


def _junction(data: bytes, classes: list[list[int]], anchor: NodeAddress
              ) -> dict[NodeAddress, _Node]:
    ring = {anchor: _read_node(data, classes, anchor)}
    origin = ring[anchor].point
    address = ring[anchor].next()
    while address not in ring:
        node = _read_node(data, classes, address)
        if node.point != origin:
            raise RecordFormatError("the junction reference reaches another coordinate")
        ring[address] = node
        address = node.next()
    if address != anchor or len(ring) < 2:
        raise RecordFormatError("the anchor must belong to a closed junction ring")
    if sum(2 if node.word >> 30 == 0 else 1 for node in ring.values()) < 3:
        raise UnsupportedRecord("the anchor must already be a three-arm junction")
    return ring


def _grid(data: bytes) -> ParcelGrid:
    grid = ParcelGrid(_corner(data, 2), _corner(data, 6), _metres(data, 20), _metres(data, 22))
    if not (-90 < grid.south < 90 and -180 <= grid.west <= 180
            and grid.metres_x and grid.metres_y
            and grid.south + PARCEL_SPAN * grid.metres_y / METRES_PER_DEGREE_LATITUDE < 90):
        raise RecordFormatError("invalid parcel position or scale")
    return grid


def inspect_branch_parcel(data: bytes, basic_size: int,
                          anchor: NodeAddress) -> dict[str, object]:
    """Check the slot's basic size and report an eligible branch anchor."""
    _, road, end, _, actual = _frame_layout(data)
    if actual != basic_size:
        raise RecordFormatError("the management entry does not match the parcel's basic size")
    classes, _ = _class_chains(data, road, end)
    ring = _junction(data, classes, anchor)
    return {"junction": anchor, "start": _grid(data).geojson_position(*ring[anchor].point)}


def append_branch(data: bytes, anchor: NodeAddress, line: dict,
                  road_type: int = 6) -> BranchEdit:
    """Grow a parcel by one block-aligned, display-only dead-end chain."""
    records, road, road_end, frames, basic_size = _frame_layout(data)
    classes, tail_class = _class_chains(data, road, road_end)
    ring = _junction(data, classes, anchor)
    node = ring[anchor]
    grid = _grid(data)
    points = _points(line, grid)
    if len(points) != BRANCH_POSITIONS:
        raise UnsupportedRecord("the branch needs eight positions to grow by two blocks")
    if points[0] != node.point or points[-1] == node.point or len(set(points)) != len(points):
        raise RecordFormatError("the branch must start at the junction and end at a distinct point")
    if any(not -128 <= b - a <= 127 for p, q in zip(points, points[1:])
           for a, b in zip(p, q)):
        raise UnsupportedRecord("a branch step exceeds a signed byte")
    if road_type not in range(1, 16):
        raise UnsupportedRecord("expected a road type from 1 to 15")
    new_index = len(classes[tail_class])
    old_road_size = road_end - road
    if new_index >= 0xFFF or old_road_size // 2 + BLOCK > 0xFFFF:
        raise UnsupportedRecord("the branch exceeds a road frame size or count field")
    branch = _encode_link(Link((
        LinkNode(*points[0], "start", node.next(), tuple(points[1:-1])),
        LinkNode(*points[-1], "end"),
    ), road_type), old_road_size)
    if len(branch) != 2 * BLOCK:
        raise RecordFormatError("the encoded branch is not two blocks")
    edited = bytearray(data[:road_end] + branch + data[road_end:])
    struct.pack_into(">H", edited, records + 4, (old_road_size + len(branch)) // 2)
    for at, start in frames.items():
        if at != records:
            struct.pack_into(">I", edited, at, (start + len(branch)) // 2)
    count_at = road + 10 + 4 * tail_class
    struct.pack_into(">H", edited, count_at, (_word(data, count_at) & 0xF000) | (new_index + 1))
    destination = (tail_class << 21) | (new_index << 9)
    struct.pack_into(">I", edited, node.offset, (node.word & ~UNLINKED_NODE_BITS) | destination)
    return BranchEdit(bytes(edited), (tail_class, new_index, 0), basic_size, len(data), tuple(ring))


def relocate_parcel_record(record: bytes, target: str, old_offset: int,
                           new_offset: int, edit: BranchEdit) -> bytes:
    """Update a named level-zero management entry after appending the parcel."""
    if len(record) != 28 or target not in ("0.1", "0.2") or record[8:12] != target.encode() + b"\0":
        raise UnsupportedRecord("expected a named level-zero management entry")
    address, size = struct.unpack_from(">IH", record, 2)
    current = (address >> 8) * 2048 + (address & 0x3F) * BLOCK
    if (address == 0xFFFFFFFF or current != old_offset or size * BLOCK != edit.old_slot_size
            or _word(record, 20) * BLOCK != edit.old_basic_size):
        raise RecordFormatError("the management entry does not match the original parcel")
    if new_offset < old_offset + edit.old_slot_size or new_offset % BLOCK or new_offset // 2048 >= 1 << 24:
        raise RecordFormatError("the relocated parcel needs a later, block-aligned address")
    full = _round_blocks(len(edit.parcel))
    basic = _round_blocks(edit.old_basic_size + edit.growth)
    if full > 0xFFFF or basic > full:
        raise UnsupportedRecord("the enlarged parcel does not fit its management size fields")
    address = ((new_offset // 2048) << 8) | (address & 0xC0) | ((new_offset % 2048) // BLOCK)
    result = bytearray(record)
    struct.pack_into(">IH", result, 2, address, full)
    struct.pack_into(">H", result, 20, basic)
    return bytes(result)
