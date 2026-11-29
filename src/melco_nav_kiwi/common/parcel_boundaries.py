# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Link display-chain boundary nodes to their partners in neighbouring parcels.

A chain end that lies on a parcel edge is a *boundary node*.  Its 32-bit
node-connection word (docs/spec/mmm-plus-hdd/parcels.md, "Boundary nodes")
reads::

    31-30 node type | 29 boundary | 28 median open | 27-25 adjacent direction
    24-21 same-node display class | 20-9 same-node chain | 8-0 same-node node

On factory media the same-node fields of a boundary node name the matching
node of the **adjacent** parcel, and bits 27-25 name that parcel's direction:
0 north (y = 4095), 2 east (x = 4095), 4 south (y = 0), 6 west (x = 0).
CU-P2006 Navi follows that reference whenever a route crosses a parcel edge
while it builds guidance; a chain of ``FFF`` stops guidance creation at the
first edge (no guidance points, no voice prompt, no guidance-bar text).

A generator that builds parcels one at a time cannot know the partner, so
:func:`link_boundaries` runs over a whole level once every parcel exists.  It
only rewrites the 4-byte node words, so record sizes, offsets and every other
byte stay as they are, and running it twice gives the same bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import struct
from typing import Dict, List, Mapping, MutableMapping, Optional, Tuple

from .errors import RecordFormatError

FRAME_MAX = 4095
DIRECTIONS = {"north": 0, "east": 2, "south": 4, "west": 6}
NEIGHBOUR_STEP = {"north": (1, 0), "south": (-1, 0), "east": (0, 1), "west": (0, -1)}
OPPOSITE = {"north": "south", "south": "north", "east": "west", "west": "east"}
EDGE_TOLERANCE = 2
"""Edge and along-edge tolerance in parcel LSB (rounding of the projection)."""

NODE_START, NODE_END = 1, 2
BOUNDARY_BIT = 1 << 29
KEEP_BITS = 0xD0000000
"""Node type and median-open bits, which linking never changes."""

Cell = Tuple[int, int]
"""(row, column) of a parcel in its level's grid; rows grow north, columns east."""


@dataclass(frozen=True)
class ChainNode:
    """One node of a display chain, as needed for linking."""

    display_class: int
    chain: int
    node: int
    x: int
    y: int
    kind: int
    word_offset: int
    word: int


@dataclass(frozen=True)
class EdgeNode:
    """A chain start or end node on one parcel edge."""

    edge: str
    along: int
    node: ChainNode


@dataclass
class LinkReport:
    parcels: int = 0
    edge_nodes: int = 0
    linked: int = 0
    no_neighbour: int = 0
    unmatched: int = 0
    corners: int = 0
    unmatched_nodes: List[Tuple[Cell, EdgeNode]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in vars(self).items() if k != "unmatched_nodes"}


def _u16(data: bytes, at: int) -> int:
    if at + 2 > len(data):
        raise RecordFormatError("parcel truncated at offset %d" % at)
    return struct.unpack_from(">H", data, at)[0]


def _u32(data: bytes, at: int) -> int:
    if at + 4 > len(data):
        raise RecordFormatError("parcel truncated at offset %d" % at)
    return struct.unpack_from(">I", data, at)[0]


def chain_nodes(parcel: bytes, offset: int = 0) -> List[ChainNode]:
    """Return every node of every display chain of one parcel frame.

    Walks the distribution header, the road frame's display-class records,
    each chain header (sizes, optional ID / route-number / guidance / street
    address words), the shape records (node coordinates) and the node
    connection records that follow them.  Chain numbering is per display
    class in frame order, which is what the same-node fields address.
    """
    header = _u16(parcel, offset) * 2
    road = offset + header
    classes = parcel[road + 4] if road + 5 <= len(parcel) else 0
    nodes: List[ChainNode] = []
    for display_class in range(classes):
        record = road + 8 + 4 * display_class
        block, polylines = _u16(parcel, record), _u16(parcel, record + 2) & 0xFFF
        if block == 0xFFFF:
            continue
        at = road + 2 * block + 2                         # skip the display-scale word
        for chain in range(polylines):
            nodes.extend(_chain(parcel, at, display_class, chain))
            size = ((_u32(parcel, at) >> 16) & 0xFFF) * 2
            if size == 0:
                raise RecordFormatError("zero-size link chain in display class %d" % display_class)
            at += size
    return nodes


def _chain(data: bytes, at: int, display_class: int, chain: int) -> List[ChainNode]:
    head = _u32(data, at)
    size = ((head >> 16) & 0xFFF) * 2
    header = (head & 0xFF) * 2
    has_time = (head >> 30) & 1
    count = _u16(data, at + 4) & 0x7FF
    shape_sw = _u16(data, at + 6) & 0xFFF
    sizes = [_u16(data, at + k) & 0xFFF for k in (8, 10, 12)]   # node-add, elevation, regulation
    attribute = _u16(data, at + 14)
    street = 0
    if (head >> 15) & 1:
        p = at + 16 + 6 * ((attribute >> 11) & 1) + 4 * ((attribute >> 9) & 1) + 2 * ((attribute >> 1) & 1)
        street = (_u16(data, p) & 0xFFF) * 2
    rest = size - header - 2 * shape_sw - 2 * sum(sizes) - 8 * has_time - street
    if count == 0 or rest <= 0 or rest % count:
        raise RecordFormatError("link chain at %d has an inconsistent node block" % at)
    record = rest // count
    if record < 8:
        raise RecordFormatError("link chain at %d has %d-byte node records" % (at, record))
    shape = at + header
    end = shape + 2 * shape_sw
    points = []
    p = shape
    for _ in range(count):
        if p + 6 > end:
            raise RecordFormatError("shape records of the chain at %d run short" % at)
        points.append((_u16(data, p + 2) & 0x1FFF, _u16(data, p + 4) & 0x1FFF))
        p += 6 + 2 * (_u16(data, p) & 0x3FF)
    out = []
    for i, (x, y) in enumerate(points):
        word_at = end + i * record
        word = _u32(data, word_at)
        out.append(ChainNode(display_class, chain, i, x, y, word >> 30, word_at, word))
    return out


def edge_of(x: int, y: int, tolerance: int = EDGE_TOLERANCE) -> Optional[str]:
    """The single parcel edge a frame coordinate lies on, ``None`` inside or at a corner."""
    hits = [edge for edge, on in (("west", x <= tolerance), ("east", x >= FRAME_MAX - tolerance),
                                  ("south", y <= tolerance), ("north", y >= FRAME_MAX - tolerance)) if on]
    return hits[0] if len(hits) == 1 else ("corner" if hits else None)


def edge_nodes(parcel: bytes, offset: int = 0) -> List[EdgeNode]:
    """Chain start and end nodes that lie on exactly one edge (corners are reported as such)."""
    out = []
    for n in chain_nodes(parcel, offset):
        if n.kind not in (NODE_START, NODE_END):
            continue
        edge = edge_of(n.x, n.y)
        if edge is None:
            continue
        along = n.y if edge in ("east", "west") else n.x
        out.append(EdgeNode(edge, along, n))
    return out


def boundary_word(word: int, direction: str, target: ChainNode) -> int:
    """The node word of a boundary node that references ``target`` across ``direction``."""
    return ((word & KEEP_BITS) | BOUNDARY_BIT | (DIRECTIONS[direction] << 25)
            | ((target.display_class & 0xF) << 21) | ((target.chain & 0xFFF) << 9)
            | (target.node & 0x1FF))


def link_boundaries(cells: MutableMapping[Cell, bytearray],
                    offsets: Optional[Mapping[Cell, int]] = None,
                    tolerance: int = EDGE_TOLERANCE) -> LinkReport:
    """Point every boundary node of one level at its partner in the neighbour parcel.

    ``cells`` maps each parcel's (row, column) to its bytes, patched in place;
    ``offsets`` gives a parcel's start inside a shared buffer (default 0).
    Partners are the start or end nodes on the opposite edge of the adjacent
    parcel at the same along-edge position (within ``tolerance``).  Nodes
    without a neighbour parcel or partner keep their word.
    """
    offsets = offsets or {}
    found: Dict[Cell, Dict[str, List[EdgeNode]]] = {}
    report = LinkReport(parcels=len(cells))
    for cell, data in cells.items():
        per_edge: Dict[str, List[EdgeNode]] = {}
        for e in edge_nodes(data, offsets.get(cell, 0)):
            per_edge.setdefault(e.edge, []).append(e)
        found[cell] = per_edge
    for cell, per_edge in found.items():
        report.corners += len(per_edge.get("corner", []))
        for edge, members in per_edge.items():
            if edge == "corner":
                continue
            dr, dc = NEIGHBOUR_STEP[edge]
            other = found.get((cell[0] + dr, cell[1] + dc))
            for e in members:
                report.edge_nodes += 1
                if other is None:
                    report.no_neighbour += 1
                    continue
                partners = [p for p in other.get(OPPOSITE[edge], []) if abs(p.along - e.along) <= tolerance]
                if not partners:
                    report.unmatched += 1
                    report.unmatched_nodes.append((cell, e))
                    continue
                target = min(partners, key=lambda p: (abs(p.along - e.along), p.node.display_class,
                                                      p.node.chain, p.node.node)).node
                struct.pack_into(">I", cells[cell], e.node.word_offset,
                                 boundary_word(e.node.word, edge, target))
                report.linked += 1
    return report
