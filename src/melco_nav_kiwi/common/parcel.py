# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read and write the simple main-map parcel and road records.

The module covers one parcel frame: the 86-byte distribution header, the
frame management records and one road frame with its display classes and
link chains.  Structures outside that subset are rejected rather than
copied through, so an accepted frame always re-encodes to the same bytes.

Every field the decoder reads is either kept in the model or rejected.
Bits a record reserves but this subset does not use are checked to be
zero, so a word that carries an unknown flag raises ``UnsupportedRecord``
instead of being silently overwritten by the encoder.

The layout is described in ``docs/spec/mmm-plus-hdd/parcels.md``.  KIWI
record integers are big-endian.  A ``SW`` value counts two-byte units.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .errors import RecordFormatError, UnsupportedRecord

PARCEL_HEADER_SIZE = 86
PARCEL_HEADER_SW = PARCEL_HEADER_SIZE // 2
FRAME_RECORD_OFFSET = 36
FRAME_RECORD_SIZE = 6
FRAME_RECORD_COUNT = 3
FRAME_RECORD_END = FRAME_RECORD_OFFSET + FRAME_RECORD_SIZE * FRAME_RECORD_COUNT
FRAME_ABSENT = (0xFFFFFFFF, 0)
PARCEL_SPAN = 4096
NULL_ADDRESS = 0xFFFFFFFF
EMPTY_DISPLAY_CLASS = 0xFFFF
ROAD_HEADER_SIZE = 8
CHAIN_HEADER_SIZE = 16
CHAIN_HEADER_SW = CHAIN_HEADER_SIZE // 2
NODE_RECORD_SIZE = 10
NODE_ADD_RECORD_SIZE = 2
SAME_NODE_NONE = 0xFFF
UNLINKED_CLASS = 0xF
UNLINKED_INDEX = 0x1FF
UNLINKED_NODE_BITS = (UNLINKED_CLASS << 21) | (SAME_NODE_NONE << 9) | UNLINKED_INDEX
MAX_NODES = 0x7FF
MAX_INTERPOLATION = 0x3FF
MIN_DELTA = -0x80
MAX_DELTA = 0x7F
DISPLAY_CLASS_LIMIT = 5
NODE_KINDS: Tuple[str, ...] = ("middle", "start", "end")
NODE_KIND_CODES = {name: code for code, name in enumerate(NODE_KINDS)}
DISPLAY_SCALE_WORD = 0x8000


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from(">H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def _s8(value: int) -> int:
    return value - 256 if value > MAX_DELTA else value


def _require_zero_bits(label: str, word: int, mask: int) -> None:
    """Reject a word that carries bits this record subset leaves unused."""
    if word & mask:
        raise UnsupportedRecord(
            "%s %04X carries bits outside the simple record subset" % (label, word)
        )


def _record_text(record: Tuple[int, int]) -> str:
    return "displacement %08X and size %d" % record


def _metres(raw: int) -> float:
    value = raw & 0x7FFF
    return float(value) if raw & 0x8000 else value / 100.0


@dataclass(frozen=True)
class Pid:
    """A four-byte KIWI coordinate: sign, arc-seconds and eighths."""

    words: Tuple[int, int]

    @classmethod
    def from_bytes(cls, data: bytes, offset: int) -> "Pid":
        return cls(struct.unpack_from(">HH", data, offset))

    @classmethod
    def from_degrees(cls, degrees: float) -> "Pid":
        """Encode a signed degree value, rounded to one eighth of a second."""
        sign = 1 if degrees < 0 else 0
        total = abs(degrees) * 3600.0
        seconds = int(total)
        eighth = int(round((total - seconds) * 8))
        if eighth == 8:
            seconds += 1
            eighth = 0
        return cls(((sign << 15) | ((seconds >> 5) & 0x7FFF),
                    ((seconds & 0x1F) << 11) | ((eighth & 0x7) << 8)))

    def to_bytes(self) -> bytes:
        return struct.pack(">HH", *self.words)

    @property
    def degrees(self) -> float:
        high, low = self.words
        seconds = ((high & 0x7FFF) << 5) | ((low >> 11) & 0x1F)
        value = (seconds + ((low >> 8) & 0x7) / 8.0) / 3600.0
        return -value if high & 0x8000 else value


@dataclass(frozen=True)
class LinkNode:
    """One node of a link chain and the points that follow it."""

    x: int
    y: int
    kind: str = "middle"
    reference: Optional[Tuple[int, int, int]] = None
    interpolation: Tuple[Tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Link:
    """One link chain: its nodes and the road type it declares."""

    nodes: Tuple[LinkNode, ...]
    road_type: int = 3

    def polyline(self) -> Tuple[Tuple[int, int], ...]:
        """Return the node and interpolation points in drawing order."""
        points: List[Tuple[int, int]] = []
        for node in self.nodes:
            points.append((node.x, node.y))
            points.extend(node.interpolation)
        return tuple(points)


@dataclass(frozen=True)
class Parcel:
    """A decoded simple parcel frame."""

    corner_lat: Pid = Pid((0, 0))
    corner_lon: Pid = Pid((0, 0))
    block_lat: int = 0
    block_lon: int = 0
    split_merge_id: int = 0xC000
    practical_code: int = 0
    base_map_flag: int = 0x003A
    real_length_x: int = 25
    real_length_y: int = 25
    route_calc_level: int = 0
    intersection_total: int = 1
    display_classes: Tuple[Tuple[Link, ...], ...] = ()

    @property
    def metres_per_lsb_x(self) -> float:
        return _metres(self.real_length_x)

    @property
    def metres_per_lsb_y(self) -> float:
        return _metres(self.real_length_y)

    @property
    def frame_metres_x(self) -> float:
        return PARCEL_SPAN * self.metres_per_lsb_x

    @property
    def frame_metres_y(self) -> float:
        return PARCEL_SPAN * self.metres_per_lsb_y

    def links(self) -> Tuple[Tuple[int, Link], ...]:
        """Return every link paired with its display class, in frame order."""
        return tuple(
            (class_index, link)
            for class_index, links in enumerate(self.display_classes)
            for link in links
        )


@dataclass(frozen=True)
class Junction:
    """A coordinate that several link nodes share."""

    x: int
    y: int
    arms: Tuple[Tuple[int, int, int], ...]

    def metres(self, parcel: Parcel) -> Tuple[float, float]:
        """Return the junction position in the parcel's local metres."""
        return (self.x * parcel.metres_per_lsb_x,
                self.y * parcel.metres_per_lsb_y)


def junctions(parcel: Parcel) -> Tuple[Junction, ...]:
    """Return the coordinates shared by more than one link node."""
    groups: Dict[Tuple[int, int], List[Tuple[int, int, int]]] = {}
    for class_index, links in enumerate(parcel.display_classes):
        for link_index, link in enumerate(links):
            for node_index, node in enumerate(link.nodes):
                groups.setdefault((node.x, node.y), []).append(
                    (class_index, link_index, node_index)
                )
    return tuple(
        Junction(x, y, tuple(arms))
        for (x, y), arms in sorted(groups.items())
        if len(arms) > 1
    )


def road_numbers(parcel: Parcel) -> Dict[Tuple[int, int], int]:
    """Number every link the way a view labels it, in frame order.

    ``R1`` is the first link of the first display class, ``R2`` the next
    link in that class or the first link of the next non-empty class.
    """
    numbers: Dict[Tuple[int, int], int] = {}
    for class_index, links in enumerate(parcel.display_classes):
        for link_index in range(len(links)):
            numbers[(class_index, link_index)] = len(numbers) + 1
    return numbers


def junction_rings(parcel: Parcel) -> Tuple[Tuple[Tuple[int, int, int], ...], ...]:
    """Return the closed same-node ring of arms around each shared coordinate.

    An arm is a ``(display class, link, node)`` triple.  Every arm of a
    shared coordinate must reference the next arm and the last arm must
    reference the first, so following the decoded references from any arm
    visits every arm of that coordinate exactly once and returns to the
    start.  A shared coordinate whose references close a shorter cycle,
    leave an arm without a reference or leave the junction is rejected:
    identical coordinates alone do not make a ring.
    """
    rings: List[Tuple[Tuple[int, int, int], ...]] = []
    for junction in junctions(parcel):
        arms = junction.arms
        start = arms[0]
        order: List[Tuple[int, int, int]] = []
        seen = set()
        current = start
        while True:
            if current in seen:
                raise RecordFormatError(
                    "the same-node references at (%d, %d) close before every "
                    "arm is visited" % (junction.x, junction.y)
                )
            seen.add(current)
            order.append(current)
            node = _referenced_node(parcel, current)
            if node is None or node.reference is None:
                raise RecordFormatError(
                    "the arm %s at (%d, %d) has no same-node reference"
                    % (_arm_text(current), junction.x, junction.y)
                )
            if node.reference not in arms:
                raise RecordFormatError(
                    "a same-node reference at (%d, %d) leaves the junction"
                    % (junction.x, junction.y)
                )
            current = node.reference
            if current == start:
                break
        if len(order) != len(arms):
            raise RecordFormatError(
                "the same-node references at (%d, %d) reach %d of %d arms"
                % (junction.x, junction.y, len(order), len(arms))
            )
        rings.append(tuple(order))
    return tuple(rings)


def _arm_text(arm: Tuple[int, int, int]) -> str:
    return "class %d link %d node %d" % arm


def reference_mismatches(parcel: Parcel) -> Tuple[Tuple[int, int, int], ...]:
    """Return the same-node references that miss their node's coordinate."""
    misses: List[Tuple[int, int, int]] = []
    for class_index, links in enumerate(parcel.display_classes):
        for link_index, link in enumerate(links):
            for node_index, node in enumerate(link.nodes):
                if node.reference is None:
                    continue
                target = _referenced_node(parcel, node.reference)
                if target is None or (target.x, target.y) != (node.x, node.y):
                    misses.append((class_index, link_index, node_index))
    return tuple(misses)


def _referenced_node(parcel: Parcel,
                     reference: Tuple[int, int, int]) -> Optional[LinkNode]:
    class_index, link_index, node_index = reference
    if class_index >= len(parcel.display_classes):
        return None
    links = parcel.display_classes[class_index]
    if link_index >= len(links):
        return None
    nodes = links[link_index].nodes
    if node_index >= len(nodes):
        return None
    return nodes[node_index]


# -- decoding ----------------------------------------------------------


def decode_parcel(data: bytes) -> Parcel:
    """Decode one canonical parcel frame, or raise a media error."""
    if len(data) < PARCEL_HEADER_SIZE:
        raise RecordFormatError(
            "parcel frame is %d bytes, shorter than its %d-byte header"
            % (len(data), PARCEL_HEADER_SIZE)
        )
    header_sw = _u16(data, 0)
    if header_sw != PARCEL_HEADER_SW:
        raise UnsupportedRecord(
            "parcel header size %d SW is outside the simple record subset (%d SW)"
            % (header_sw, PARCEL_HEADER_SW)
        )
    if _u16(data, 34):
        raise UnsupportedRecord(
            "the route-planning region list is outside the simple record subset"
        )
    if _u32(data, 28) != NULL_ADDRESS or _u16(data, 32):
        raise UnsupportedRecord(
            "the route-guidance frame is outside the simple record subset"
        )
    if any(data[24:28]) or any(data[FRAME_RECORD_END:PARCEL_HEADER_SIZE]):
        raise UnsupportedRecord(
            "unused parcel header bytes are not zero"
        )
    road_offset_sw, road_size_sw = _frame_record(data, FRAME_RECORD_OFFSET)
    if not road_offset_sw or not road_size_sw:
        raise RecordFormatError("the parcel has no road frame")
    for index in (1, 2):
        record = _frame_record(data, FRAME_RECORD_OFFSET + FRAME_RECORD_SIZE * index)
        if record != FRAME_ABSENT:
            raise UnsupportedRecord(
                "frame record %d is %s, not the absent record %s"
                % (index, _record_text(record), _record_text(FRAME_ABSENT))
            )
    if road_offset_sw != PARCEL_HEADER_SW:
        raise UnsupportedRecord(
            "the road frame record starts at %d SW, not directly after the "
            "header at %d SW" % (road_offset_sw, PARCEL_HEADER_SW)
        )
    end = PARCEL_HEADER_SIZE + road_size_sw * 2
    if end != len(data):
        raise RecordFormatError(
            "the road frame ends at byte %d, but the parcel frame is %d bytes"
            % (end, len(data))
        )
    # The road frame bounds come first: its header size is checked before
    # the road-frame words below are read.
    display_classes = _decode_road_frame(data, road_size_sw)
    parcel = Parcel(
        corner_lat=Pid.from_bytes(data, 2),
        corner_lon=Pid.from_bytes(data, 6),
        block_lat=data[10],
        block_lon=data[11],
        split_merge_id=_u16(data, 12),
        practical_code=_u32(data, 14),
        base_map_flag=_u16(data, 18),
        real_length_x=_u16(data, 20),
        real_length_y=_u16(data, 22),
        route_calc_level=(_u16(data, PARCEL_HEADER_SIZE + 6) >> 10) & 0x3F,
        intersection_total=_u16(data, PARCEL_HEADER_SIZE + 2),
        display_classes=display_classes,
    )
    if reference_mismatches(parcel):
        raise RecordFormatError(
            "a same-node reference does not land on the identical coordinate"
        )
    if not parcel.metres_per_lsb_x or not parcel.metres_per_lsb_y:
        raise RecordFormatError("the parcel declares a zero metres-per-LSB length")
    return parcel


def _frame_record(data: bytes, offset: int) -> Tuple[int, int]:
    return _u32(data, offset), _u16(data, offset + 4)


def _decode_road_frame(data: bytes,
                      road_size_sw: int) -> Tuple[Tuple[Link, ...], ...]:
    base = PARCEL_HEADER_SIZE
    road_end = base + road_size_sw * 2
    if road_size_sw * 2 < ROAD_HEADER_SIZE:
        raise RecordFormatError(
            "the road frame declares %d bytes, shorter than its %d-byte header"
            % (road_size_sw * 2, ROAD_HEADER_SIZE)
        )
    header_sw = _u16(data, base)
    classes = data[base + 4]
    additional = data[base + 5]
    _require_zero_bits("the route-calculation word", _u16(data, base + 6), 0x03FF)
    if additional:
        raise UnsupportedRecord(
            "additional road frames are outside the simple record subset"
        )
    if not 1 <= classes <= DISPLAY_CLASS_LIMIT:
        raise UnsupportedRecord(
            "%d display classes are outside the simple record subset" % classes
        )
    table = base + ROAD_HEADER_SIZE
    if table + 4 * classes > road_end:
        raise RecordFormatError(
            "the display-class table ends at byte %d, but the road frame ends "
            "at %d" % (table + 4 * classes, road_end)
        )
    if header_sw * 2 != ROAD_HEADER_SIZE + 4 * (classes + additional):
        raise RecordFormatError(
            "road frame header size %d SW does not match %d display classes"
            % (header_sw, classes)
        )
    cursor = table + 4 * classes
    decoded: List[Tuple[Link, ...]] = []
    for index in range(classes):
        offset_sw = _u16(data, table + 4 * index)
        polylines = _u16(data, table + 4 * index + 2)
        _require_zero_bits("display class %d polyline record" % index,
                           polylines, 0xF000)
        polylines &= 0x0FFF
        if offset_sw == EMPTY_DISPLAY_CLASS:
            if polylines:
                raise RecordFormatError(
                    "empty display class %d declares %d polylines"
                    % (index, polylines)
                )
            decoded.append(())
            continue
        if base + offset_sw * 2 != cursor:
            raise RecordFormatError(
                "display class %d starts at byte %d, expected %d"
                % (index, base + offset_sw * 2, cursor)
            )
        if cursor + 2 > road_end:
            raise RecordFormatError(
                "display class %d is truncated by the road frame end" % index
            )
        flags = _u16(data, cursor)
        if flags != DISPLAY_SCALE_WORD:
            raise UnsupportedRecord(
                "display class %d display-scale word %04X is outside the "
                "simple record subset (%04X)"
                % (index, flags, DISPLAY_SCALE_WORD)
            )
        cursor += 2
        links: List[Link] = []
        for _ in range(polylines):
            link, cursor = _decode_link(data, cursor, road_end, base)
            links.append(link)
        decoded.append(tuple(links))
    if cursor != road_end:
        raise RecordFormatError(
            "display classes end at byte %d, but the road frame ends at %d"
            % (cursor, road_end)
        )
    return tuple(decoded)


def _decode_link(data: bytes, start: int, road_end: int,
                 road_base: int) -> Tuple[Link, int]:
    if start + CHAIN_HEADER_SIZE > road_end:
        raise RecordFormatError(
            "link chain at byte %d is truncated by the road frame end" % start
        )
    header = _u32(data, start)
    if header & 0xF000FF00 or (header & 0xFF) != CHAIN_HEADER_SW:
        raise UnsupportedRecord(
            "link chain header %08X is outside the simple record subset" % header
        )
    size_sw = (header >> 16) & 0x0FFF
    if size_sw * 2 < CHAIN_HEADER_SIZE:
        raise RecordFormatError(
            "link chain at byte %d declares %d bytes" % (start, size_sw * 2)
        )
    end = start + size_sw * 2
    if end > road_end:
        raise RecordFormatError(
            "link chain at byte %d runs past the road frame" % start
        )
    node_word = _u16(data, start + 4)
    _require_zero_bits("the link chain node count", node_word, 0xF800)
    nodes = node_word & MAX_NODES
    if not 1 <= nodes <= MAX_NODES:
        raise RecordFormatError(
            "link chain at byte %d declares %d nodes" % (start, nodes)
        )
    shape_word = _u16(data, start + 6)
    _require_zero_bits("the shape block size", shape_word, 0xF000)
    node_add_word = _u16(data, start + 8)
    _require_zero_bits("the node-additional block size", node_add_word, 0xF000)
    shape_sw = shape_word
    node_add_sw = node_add_word
    if _u16(data, start + 10) or _u16(data, start + 12):
        raise UnsupportedRecord(
            "elevation and regulation blocks are outside the simple record subset"
        )
    if node_add_sw * NODE_ADD_RECORD_SIZE != nodes * NODE_ADD_RECORD_SIZE:
        raise UnsupportedRecord(
            "node-additional fields beyond the shape offset are outside the "
            "simple record subset"
        )
    attributes = _u16(data, start + 14)
    if attributes & 0x0FFF:
        raise UnsupportedRecord(
            "link attributes %04X are outside the simple record subset"
            % attributes
        )
    positions, shape_offsets, cursor = _decode_shape(
        data, start + CHAIN_HEADER_SIZE, nodes, shape_sw, end
    )
    records, node_add_start = _decode_nodes(data, cursor, nodes, end)
    if node_add_start + nodes * NODE_ADD_RECORD_SIZE != end:
        raise RecordFormatError(
            "link chain at byte %d does not size-account for its blocks" % start
        )
    for index in range(nodes):
        expected = node_add_start + index * NODE_ADD_RECORD_SIZE
        if records[index][2] * 2 != expected - road_base:
            raise RecordFormatError(
                "node %d points at %d, not its node-additional record"
                % (index, records[index][2])
            )
        shape_offset = _u16(data, expected)
        if shape_offset * 2 != shape_offsets[index] - road_base:
            raise RecordFormatError(
                "node %d node-additional record points at shape offset %d, "
                "not its own shape record" % (index, shape_offset)
            )
    nodes_out = tuple(
        LinkNode(x=position[0], y=position[1], kind=record[0],
                 reference=record[1], interpolation=position[2])
        for position, record in zip(positions, records)
    )
    return Link(nodes=nodes_out, road_type=(attributes >> 12) & 0xF), end


def _decode_shape(data: bytes, start: int, nodes: int, shape_sw: int,
                  chain_end: int):
    limit = start + shape_sw * 2
    if limit > chain_end:
        raise RecordFormatError("shape block runs past its link chain")
    positions: List[Tuple[int, int, Tuple[Tuple[int, int], ...]]] = []
    offsets: List[int] = []
    cursor = start
    for _ in range(nodes):
        if cursor + 6 > limit:
            raise RecordFormatError("shape block ends before its last node")
        offsets.append(cursor)
        field = _u16(data, cursor)
        count = field & MAX_INTERPOLATION
        if field & 0xFC00:
            raise UnsupportedRecord(
                "shape flags %04X are outside the simple record subset" % field
            )
        node_x = _u16(data, cursor + 2)
        node_y = _u16(data, cursor + 4)
        if node_x >= PARCEL_SPAN or node_y >= PARCEL_SPAN:
            raise UnsupportedRecord(
                "merged-parcel coordinates are outside the simple record subset"
            )
        cursor += 6
        x, y = node_x, node_y
        points: List[Tuple[int, int]] = []
        for _ in range(count):
            if cursor + 2 > limit:
                raise RecordFormatError("interpolation point is truncated")
            x += _s8(data[cursor])
            y += _s8(data[cursor + 1])
            if not (0 <= x < PARCEL_SPAN and 0 <= y < PARCEL_SPAN):
                raise RecordFormatError(
                    "an interpolation point leaves the parcel frame"
                )
            points.append((x, y))
            cursor += 2
        positions.append((node_x, node_y, tuple(points)))
    if cursor != limit:
        raise RecordFormatError(
            "shape block ends at byte %d, but declares %d bytes"
            % (cursor, shape_sw * 2)
        )
    return positions, offsets, cursor


def _decode_nodes(data: bytes, start: int, nodes: int, chain_end: int):
    if start + nodes * NODE_RECORD_SIZE > chain_end:
        raise RecordFormatError("node records run past their link chain")
    records = []
    for index in range(nodes):
        offset = start + index * NODE_RECORD_SIZE
        field = _u32(data, offset)
        kind = (field >> 30) & 0x3
        if kind == 3:
            raise RecordFormatError("node %d uses the reserved node type" % index)
        if field & 0x3E000000:
            raise UnsupportedRecord(
                "boundary, median or adjacent-direction node flags are outside "
                "the simple record subset"
            )
        if _u16(data, offset + 4):
            raise UnsupportedRecord(
                "node-additional change flags are outside the simple record subset"
            )
        if _u16(data, offset + 8):
            raise UnsupportedRecord(
                "sub-link types are outside the simple record subset"
            )
        reference = None
        chain = (field >> 9) & 0xFFF
        same_node_class = (field >> 21) & 0xF
        same_node_index = field & 0x1FF
        if chain == SAME_NODE_NONE:
            link_bits = field & UNLINKED_NODE_BITS
            if link_bits != UNLINKED_NODE_BITS:
                raise UnsupportedRecord(
                    "node %d writes %06X for an unlinked node, not the all-ones "
                    "sentinel %06X" % (index, link_bits, UNLINKED_NODE_BITS)
                )
        else:
            reference = (same_node_class, chain, same_node_index)
        records.append((NODE_KINDS[kind], reference, _u16(data, offset + 6)))
    return records, start + nodes * NODE_RECORD_SIZE


# -- encoding ----------------------------------------------------------


def encode_parcel(parcel: Parcel) -> bytes:
    """Encode a parcel frame in the canonical layout this module reads."""
    _validate(parcel)
    classes = parcel.display_classes
    count = len(classes)
    table: List[Tuple[int, int]] = []
    blocks = bytearray()
    cursor = 8 + 4 * count
    for links in classes:
        if not links:
            table.append((EMPTY_DISPLAY_CLASS, 0))
            continue
        table.append((cursor // 2, len(links)))
        block = bytearray(struct.pack(">H", DISPLAY_SCALE_WORD))
        for link in links:
            block += _encode_link(link, cursor + len(block))
        blocks += block
        cursor += len(block)
    road = bytearray(struct.pack(
        ">HHBBH", (8 + 4 * count) // 2, parcel.intersection_total, count, 0,
        (parcel.route_calc_level & 0x3F) << 10,
    ))
    for offset_sw, polylines in table:
        road += struct.pack(">HH", offset_sw, polylines)
    road += blocks
    if len(road) % 2:
        raise RecordFormatError("the road frame does not end on a two-byte unit")

    header = bytearray(PARCEL_HEADER_SIZE)
    struct.pack_into(">H", header, 0, PARCEL_HEADER_SW)
    header[2:6] = parcel.corner_lat.to_bytes()
    header[6:10] = parcel.corner_lon.to_bytes()
    header[10] = parcel.block_lat
    header[11] = parcel.block_lon
    struct.pack_into(">H", header, 12, parcel.split_merge_id)
    struct.pack_into(">I", header, 14, parcel.practical_code)
    struct.pack_into(">H", header, 18, parcel.base_map_flag)
    struct.pack_into(">H", header, 20, parcel.real_length_x)
    struct.pack_into(">H", header, 22, parcel.real_length_y)
    struct.pack_into(">I", header, 28, NULL_ADDRESS)
    struct.pack_into(">I", header, FRAME_RECORD_OFFSET, PARCEL_HEADER_SW)
    struct.pack_into(">H", header, FRAME_RECORD_OFFSET + 4, len(road) // 2)
    for index in (1, 2):
        struct.pack_into(">IH", header,
                         FRAME_RECORD_OFFSET + FRAME_RECORD_SIZE * index,
                         *FRAME_ABSENT)
    return bytes(header) + bytes(road)


def _encode_link(link: Link, start: int, *,
                 node_words: dict[int, int] | None = None, shape_flags: int = 0,
                 full_chain_header: bool = True, link_id: int | None = None) -> bytes:
    header_bytes = CHAIN_HEADER_SIZE if full_chain_header else CHAIN_HEADER_SIZE - 2
    if link_id is not None:
        header_bytes += 6
    shape = bytearray()
    shape_offsets = []
    for node in link.nodes:
        shape_offsets.append(start + header_bytes + len(shape))
        shape += _encode_shape(node)
    if shape_flags:
        struct.pack_into(">H", shape, 0, _u16(shape, 0) | shape_flags)
    node_add_start = (start + header_bytes + len(shape)
                      + len(link.nodes) * NODE_RECORD_SIZE)
    if node_add_start // 2 + len(link.nodes) - 1 > 0xFFFF:
        raise RecordFormatError("the link's node offsets exceed the road frame address space")
    records = bytearray()
    for index, node in enumerate(link.nodes):
        field = (NODE_KIND_CODES[node.kind] & 0x3) << 30
        if node.reference is not None:
            class_index, link_index, node_index = node.reference
            field |= (class_index & 0xF) << 21
            field |= (link_index & 0xFFF) << 9
            field |= node_index & 0x1FF
        else:
            field |= UNLINKED_NODE_BITS
        if node_words and index in node_words:
            field = node_words[index]
        if not full_chain_header and not (field & 0x20000000):
            field |= 7 << 25
        records += struct.pack(
            ">IHH", field, 0,
            (node_add_start + index * NODE_ADD_RECORD_SIZE) // 2,
        )
        records += b"\x00\x00"
    additional = b"".join(struct.pack(">H", offset // 2)
                          for offset in shape_offsets)
    size = header_bytes + len(shape) + len(records) + len(additional)
    if size // 2 > 0x0FFF:
        raise RecordFormatError("a link chain does not fit its size field")
    header = struct.pack(
        ">IHHHH",
        (((size // 2) & 0xFFF) << 16) | header_bytes // 2,
        len(link.nodes) & MAX_NODES,
        len(shape) // 2,
        len(additional) // 2,
        0,
    )
    if full_chain_header:
        header += b"\0\0"
    attr = (link.road_type & 0xF) << 12
    if link_id is not None:
        attr |= 0x0840
    header += struct.pack(">H", attr)
    if link_id is not None:
        header += struct.pack(">IH", link_id, 0)
    return header + bytes(shape) + bytes(records) + additional


def _encode_shape(node: LinkNode) -> bytes:
    data = bytearray(struct.pack(
        ">HHH", len(node.interpolation) & MAX_INTERPOLATION, node.x, node.y,
    ))
    x, y = node.x, node.y
    for point in node.interpolation:
        data += struct.pack(">bb", point[0] - x, point[1] - y)
        x, y = point
    return bytes(data)


def _validate(parcel: Parcel) -> None:
    _check("split and merge id", parcel.split_merge_id, 0xFFFF)
    _check("practical code", parcel.practical_code, 0xFFFFFFFF)
    _check("base-map flag", parcel.base_map_flag, 0xFFFF)
    _check("real length X", parcel.real_length_x, 0xFFFF)
    _check("real length Y", parcel.real_length_y, 0xFFFF)
    _check("route-calculation level", parcel.route_calc_level, 0x3F)
    _check("intersection total", parcel.intersection_total, 0xFFFF)
    _check("latitude division", parcel.block_lat, 0xFF)
    _check("longitude division", parcel.block_lon, 0xFF)
    if not parcel.metres_per_lsb_x or not parcel.metres_per_lsb_y:
        raise RecordFormatError("the parcel declares a zero metres-per-LSB length")
    if not 1 <= len(parcel.display_classes) <= DISPLAY_CLASS_LIMIT:
        raise UnsupportedRecord(
            "%d display classes are outside the simple record subset"
            % len(parcel.display_classes)
        )
    for class_index, links in enumerate(parcel.display_classes):
        for link_index, link in enumerate(links):
            where = "display class %d link %d" % (class_index, link_index)
            _check(where + " road type", link.road_type, 0xF)
            if not 1 <= len(link.nodes) <= MAX_NODES:
                raise RecordFormatError(
                    "%s declares %d nodes" % (where, len(link.nodes))
                )
            for node_index, node in enumerate(link.nodes):
                _check_node(where, node_index, node)
                if node.reference is None:
                    continue
                if _referenced_node(parcel, node.reference) is None:
                    raise RecordFormatError(
                        "%s node %d references a node outside the parcel"
                        % (where, node_index)
                    )
    if reference_mismatches(parcel):
        raise RecordFormatError(
            "a same-node reference does not land on the identical coordinate"
        )


def _check_node(where: str, index: int, node: LinkNode) -> None:
    if node.kind not in NODE_KIND_CODES:
        raise RecordFormatError(
            "%s node %d has unknown kind %r" % (where, index, node.kind)
        )
    for label, value in (("X", node.x), ("Y", node.y)):
        if not 0 <= value < PARCEL_SPAN:
            raise RecordFormatError(
                "%s node %d %s %d lies outside the parcel frame"
                % (where, index, label, value)
            )
    if len(node.interpolation) > MAX_INTERPOLATION:
        raise RecordFormatError(
            "%s node %d has too many interpolation points" % (where, index)
        )
    if node.reference is not None and not 0 <= node.reference[1] < SAME_NODE_NONE:
        raise RecordFormatError(
            "%s node %d references chain %d, which is the unlinked sentinel"
            % (where, index, node.reference[1])
        )
    x, y = node.x, node.y
    for point in node.interpolation:
        for label, value in (("X", point[0]), ("Y", point[1])):
            if not 0 <= value < PARCEL_SPAN:
                raise RecordFormatError(
                    "%s node %d point %s %d lies outside the parcel frame"
                    % (where, index, label, value)
                )
        if not (MIN_DELTA <= point[0] - x <= MAX_DELTA
                and MIN_DELTA <= point[1] - y <= MAX_DELTA):
            raise RecordFormatError(
                "%s node %d has a shape step outside %d..%d LSB"
                % (where, index, MIN_DELTA, MAX_DELTA)
            )
        x, y = point


def _check(label: str, value: int, limit: int) -> None:
    if not 0 <= value <= limit:
        raise RecordFormatError(
            "%s %d does not fit its field (0..%d)" % (label, value, limit)
        )
