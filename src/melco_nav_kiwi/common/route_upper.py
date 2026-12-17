# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Give a generated level-1 route region a level-2 parent network.

With level 1 alone, CU-P2006 Navi's planner cannot route across a region
the size of a small country: the level-1 expansion stops (trace L1041 = FF) and the
calculation ends with ``Stat(3)``.  Stock media route long distances on
level 2 and above.  This module authors the first version of that hierarchy
(docs/spec/mmm-plus-hdd/greenfield-runtime.md, "Routing"):

* level 2 (the parent of the level-1 region) becomes a **mirror** of the
  level-1 graph: same nodes, links, costs and node positions, with the frame
  ordinal of the parent region;
* every level-1 node gets one implicit upper-node row naming its twin:
  node flag bits 29-27 = 1, a two-byte upper-row index after each node's
  directed rows and regulations, ``upper_nodes`` = ``[count][0]`` plus one
  six-byte row ``[(degree - 1) << 12 | 0x800][ancestor][FFFF]`` per node;
* every level-1 cost record carries ``upper_levels`` = 1 (bits 15-13 of
  its third word);
* both regions are given cell-aligned square bounds and matching coordinate
  grids (:mod:`.route_grid`); the empty sibling level-1 regions under the
  same parent are moved into a free cell of the parent;
* all region frames are laid out again in table order and every row's
  address and block count rewritten.

Stock media use their own, sparser level-2 networks whose upper rows map
link slots explicitly; the mirror is a working first version, not a copy of
that design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import struct
from typing import Dict, List, Tuple

from .errors import RecordFormatError, UnsupportedRecord
from .route_author import pack_frame
from .route_grid import Bounds, aligned_window, angle_bytes, grid_problems, regrid, standard_cell, trim
from .route_region import RegionKey, RegionTable, _dsa, _frames, decode_route_frame

HEADER_BYTES = 94
ALIGNMENT = 2048
"""REGION.KWI is padded to whole 2 KiB sectors, as the generated file always was."""


@dataclass
class UpperReport:
    level1: RegionKey = (1, 0)
    level2: RegionKey = (2, 0)
    level1_bounds: Bounds = (0, 0, 0, 0)
    level2_bounds: Bounds = (0, 0, 0, 0)
    level1_cells: int = 0
    level2_cells: int = 0
    nodes: int = 0
    links: int = 0
    moved_siblings: List[RegionKey] = field(default_factory=list)
    size: int = 0


def dsa_of(offset: int) -> int:
    """Inverse of the DSA address form ``(sector << 8) | 32-byte block``."""
    if offset % 32:
        raise RecordFormatError("route frame offset %d is not 32-byte aligned" % offset)
    return ((offset // 2048) << 8) | ((offset % 2048) // 32)


def with_upper_rows(frame: bytes, key: RegionKey) -> bytes:
    """Return the level-1 frame with one implicit upper-node row per node."""
    frames = _frames(frame, key)
    before = decode_route_frame(frame, key)
    nodes, links, costs = frames["nodes"], frames["links"], bytearray(frames["costs"])
    header, count, _directed, _ranks = struct.unpack_from(">4H", nodes)
    base = header * 2
    rows = list(struct.Struct(">IH").iter_unpack(nodes[base:base + 6 * count]))
    offsets = [2 * (flags & 0x3FFFF) for flags, _ in rows] + [len(links)]
    new_links, new_nodes = bytearray(), bytearray(nodes[:base])
    upper = bytearray(struct.pack(">HH", count, 0))
    for i, (flags, counts) in enumerate(rows):
        if (flags >> 27) & 7:
            raise UnsupportedRecord("level-1 node %d already has upper-node rows" % i)
        degree = ((flags >> 21) + 1) & 15
        width = 8 if flags & 0x2000000 else 6
        regulations = counts >> 8
        at, end = offsets[i:i + 2]
        core = links[at:at + width * degree + 2 * regulations]
        tail = links[at + width * degree + 2 * regulations:end]
        start = len(new_links)
        if start // 2 >= 0x40000:
            raise UnsupportedRecord("the level-1 link subframe outgrows the 18-bit node offset")
        new_links += core + struct.pack(">H", i) + tail
        new_nodes += struct.pack(">IH", (flags & ~(0x3FFFF | (7 << 27))) | (1 << 27) | (start // 2), counts)
        upper += struct.pack(">3H", ((max(degree, 1) - 1) << 12) | 0x800, i, 0xFFFF)
    _, timed, untimed = struct.unpack_from(">3H", costs)
    at = 6
    for k in range(timed + untimed):
        word = struct.unpack_from(">H", costs, at + 6)[0]
        struct.pack_into(">H", costs, at + 6, (word & 0x1FFF) | (1 << 13))
        at += 16 if k < timed else 14
    subframes = dict(frames)
    subframes.update(nodes=bytes(new_nodes), links=bytes(new_links), costs=bytes(costs),
                     upper_nodes=bytes(upper))
    size = HEADER_BYTES + sum(len(v) for v in subframes.values())
    out = pack_frame(frame.ljust(size + 64, b"\0"), subframes)
    out = out[:size] + bytes(-size % 32)
    after = decode_route_frame(out, key)
    if (len(after.nodes), len(after.links)) != (len(before.nodes), len(before.links)):
        raise RecordFormatError("adding upper rows changed the level-1 graph")
    if not all(n.upper and n.upper[0].node == i for i, n in enumerate(after.nodes)):
        raise RecordFormatError("an upper-node row does not name its level-2 twin")
    if not all(c.upper_levels == 1 for c in after.costs):
        raise RecordFormatError("a level-1 cost record lacks upper_levels = 1")
    return out


def mirror(frame: bytes, key: RegionKey, parent: RegionKey) -> bytes:
    """Return the level-1 frame re-labelled as the parent region's frame."""
    out = bytearray(frame)
    struct.pack_into(">H", out, 2, parent[1])
    decode_route_frame(bytes(out), parent)
    return bytes(out)


def add_upper_level(data: bytes, level1: RegionKey = (1, 0)) -> Tuple[bytes, UpperReport]:
    """Return REGION.KWI with a mirrored level-2 network over ``level1``."""
    table = RegionTable(lambda at, n: bytes(data[at:at + n]), len(data))
    parent = table.parent(level1)
    if parent is None or parent[0] != 2:
        raise UnsupportedRecord("route region %r has no level-2 parent" % (level1,))
    keys = list(table.regions)
    frames: Dict[RegionKey, bytes] = {k: bytes(data[r.start:r.start + r.length]) for k, r in table.regions.items()}
    nodes = decode_route_frame(frames[level1], level1)
    report = UpperReport(level1=level1, level2=parent, nodes=len(nodes.nodes), links=len(nodes.links))
    b1, k1 = aligned_window(table.region(level1).bounds, 1)
    b2, k2 = aligned_window(b1, 2)
    report.level1_bounds, report.level1_cells = b1, k1
    report.level2_bounds, report.level2_cells = b2, k2
    frames[parent] = trim(regrid(mirror(frames[level1], level1, parent), parent, b2, room=1024))
    frames[level1] = trim(regrid(with_upper_rows(frames[level1], level1), level1, b1, room=1024))
    bounds = {level1: b1, parent: b2}
    lon1, lat1 = standard_cell(1)
    free = [(b2[0] + c * lon1, b2[1] + r * lat1) for r in range((b2[3] - b2[1]) // lat1)
            for c in range((b2[2] - b2[0]) // lon1)
            if not (b1[0] <= b2[0] + c * lon1 < b1[2] and b1[1] <= b2[1] + r * lat1 < b1[3])]
    row = table.region(parent)
    for ordinal in range(row.first_child, row.first_child + row.children):
        sibling = (1, ordinal)
        if sibling == level1 or sibling not in table.regions:
            continue
        if decode_route_frame(frames[sibling], sibling).nodes:
            raise UnsupportedRecord("sibling level-1 region %r carries a network" % (sibling,))
        if not free:
            raise UnsupportedRecord("no free level-1 cell left inside %r" % (b2,))
        w, s = min(free, key=lambda cell: (cell[1], -cell[0]))   # south row, east-most cell
        free.remove((w, s))
        bounds[sibling] = (w, s, w + lon1, s + lat1)
        report.moved_siblings.append(sibling)
    for key in (level1, parent):
        problems = grid_problems(frames[key], key, bounds[key])
        if problems:
            raise RecordFormatError("route region %r: %s" % (key, "; ".join(problems)))
    dsa, _blocks = struct.unpack_from(">IH", data, 8)
    rows_at = _dsa(dsa) + 24 * sum(1 for level in table.levels if level == -32)
    first = min(r.start for r in table.regions.values())
    out = bytearray(data[:first])
    for index, key in enumerate(keys):
        blob = frames[key] + bytes(-len(frames[key]) % 32)
        at = rows_at + 24 * index
        struct.pack_into(">IH", out, at + 18, dsa_of(len(out)), len(blob) // 32)
        if key in bounds:
            west, south, east, north = bounds[key]
            for j, value in enumerate((north, south, west, east)):
                out[at + 3 * j:at + 3 * j + 3] = angle_bytes(value)
        out += blob
    out += bytes(-len(out) % ALIGNMENT)
    check = RegionTable(lambda at, n: bytes(out[at:at + n]), len(out))
    for key in keys:
        region = check.region(key)
        decode_route_frame(bytes(out[region.start:region.start + region.length]), key)
    report.size = len(out)
    return bytes(out), report
