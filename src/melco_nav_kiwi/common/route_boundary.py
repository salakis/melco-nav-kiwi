# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Detach the cross-region links that point into a replaced route region.

A level-1 region is replaced, not extended, so the nodes it used to carry
are gone.  Its peers still hold boundary rows that name those nodes: a row
of that kind would send a route into a node ordinal the replaced frame does
not have.  ``docs/spec/mmm-plus-hdd/routing.md`` calls this the boundary
repair step; it is what keeps ``validate-route-region`` clean before any
image is written.

The repair removes the rows.  Every remaining row of the affected node keeps
its own bytes, the node's stored degree drops by the number of rows removed,
the two directed-link counts in the nodes subframe drop with it, and a
regulation row that named a removed slot is dropped while the slots above it
move down by one. Upper-link mappings are adjusted for the same removal.
The frame is then repacked inside its original allocation, so the patch
never moves the region that follows.

The repair never invents coordinates: a peer's road ends at the peer instead
of continuing into a region that no longer describes that ground.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import struct
from typing import Callable, Iterable

from .errors import RecordFormatError, UnsupportedRecord
from .route_author import pack_frame
from .route_region import RegionKey, RegionTable, UpperNode, decode_route_frame, _frames

NODE_FLAGS_OFFSET = 0x3FFFF
DEGREE_SHIFT = 21
DEGREE_MASK = 15
BOUNDARY_FLAG = 0x2000000
REGULATIONS_SHIFT = 8
UNUSED_SELECTOR = 15
UPPER_EXPLICIT = 0x0400


@dataclass
class Detach:
    """One peer region rewritten to stop linking into a replaced region."""

    region: RegionKey
    rows: int = 0
    nodes: int = 0
    regulations: int = 0
    explicit_mappings: int = 0
    implicit_mappings: int = 0
    links: list[tuple[int, int]] = field(default_factory=list)
    """The ``(node, slot)`` rows the peer lost, in frame order."""


def touches(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """Return whether two route region bounds overlap."""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def neighbours(table: RegionTable, key: RegionKey) -> list[RegionKey]:
    """Return every same-level region whose bounds touch ``key``'s.

    This is the set ``validate-route-region`` reports boundary faults
    against, so it is also the set a replacement has to repair.
    """
    row = table.region(key)
    return sorted(other for other, entry in table.regions.items()
                  if other[0] == key[0] and other != key and touches(row.bounds, entry.bounds))


def _shift(value: int, gone: Iterable[int]) -> int:
    """Return one regulation nibble with its slot ordinals moved down."""
    if value == UNUSED_SELECTOR:
        return value
    return value - sum(1 for slot in gone if slot < value)


def _regulations(data: bytes, gone: Iterable[int]) -> tuple[bytes, int]:
    """Return the regulation entries of one node, less those naming removed rows.

    An entry is two bytes: the first holds two four-bit slot selectors, the
    second is not read by the decoder.  An entry that selects a removed row
    is dropped whole, and the selectors above it move down one slot each.
    """
    if len(data) % 2:
        raise UnsupportedRecord("a route node carries a partial regulation entry")
    gone = tuple(gone)
    kept, dropped = bytearray(), 0
    for at in range(0, len(data), 2):
        selectors = data[at]
        high, low = selectors >> 4, selectors & 0x0F
        if high in gone or low in gone:
            dropped += 1
            continue
        kept += bytes(((_shift(high, gone) << 4) | _shift(low, gone), data[at + 1]))
    return bytes(kept), dropped


def _upper_slots(upper: UpperNode, old_levels: dict[int, int], tier: int) -> tuple[int, ...]:
    if upper.adjacent > UNUSED_SELECTOR:
        raise UnsupportedRecord("cannot detach a node with an unspecified upper link count")
    if upper.explicit:
        return upper.links
    same_slot = {slot for slot, levels in old_levels.items() if levels >= tier}
    if any(slot >= upper.adjacent for slot in same_slot):
        raise UnsupportedRecord("implicit upper link lies outside its ancestor slot count")
    return tuple(slot if slot in same_slot else UNUSED_SELECTOR for slot in range(upper.adjacent))


def _rewrite_upper(uppers, gone, old_levels, upper_nodes, upper_links, owners, report):
    """Remap lower ordinals, preserving the old slices for other mappings."""
    for tier, upper in enumerate(uppers, 1):
        slots = _upper_slots(upper, old_levels, tier)
        if any(slot != UNUSED_SELECTOR and slot not in old_levels for slot in slots):
            raise RecordFormatError("upper-link mapping names a missing lower link")
        shifted = tuple(UNUSED_SELECTOR if slot in gone else _shift(slot, gone) for slot in slots)
        if slots == shifted:
            continue
        if owners[upper.position] != 1:
            raise UnsupportedRecord("cannot rewrite a shared upper-node record")
        padded = shifted + (UNUSED_SELECTOR,) * (-len(shifted) % 4)
        at = len(upper_links) // 2
        if at + len(padded) // 4 > 0xFFFF:
            raise UnsupportedRecord("upper-link mapping exceeds its frame size field")
        for start in range(0, len(padded), 4):
            value = sum(slot << (4 * i) for i, slot in enumerate(padded[start:start + 4]))
            upper_links += struct.pack(">H", value)
        flags = struct.unpack_from(">H", upper_nodes, upper.position)[0]
        struct.pack_into(">H", upper_nodes, upper.position, flags | UPPER_EXPLICIT)
        struct.pack_into(">H", upper_nodes, upper.position + 4, at)
        if upper.explicit:
            report.explicit_mappings += 1
        else:
            report.implicit_mappings += 1


def _rewrite(data: bytes, key: RegionKey, drop: dict[int, set[int]]) -> tuple[bytes, Detach]:
    """Return one peer frame with the named rows removed, same total size."""
    frames = _frames(data, key)
    if not {"nodes", "links"} <= frames.keys():
        raise UnsupportedRecord("a neighbouring region carries no route graph to repair")
    nodes_frame = frames["nodes"]
    links_frame = frames["links"]
    header, _, directed, ranks = struct.unpack_from(">4H", nodes_frame)
    if ranks != 1:
        raise UnsupportedRecord("boundary repair requires a single-rank peer region")
    graph = decode_route_frame(data, key)
    upper_nodes = bytearray(frames.get("upper_nodes", b""))
    upper_links = bytearray(frames.get("upper_links", b""))
    owners = Counter(upper.position for node in graph.nodes for upper in node.upper)
    costs = defaultdict(dict)
    for link in graph.links:
        if link.node in drop:
            costs[link.node][link.slot] = graph.costs[link.cost].upper_levels
    base = header * 2
    rows = list(struct.Struct(">IH").iter_unpack(nodes_frame[base:]))
    offsets = [2 * (a & NODE_FLAGS_OFFSET) for a, _ in rows] + [len(links_frame)]
    rebuilt_links = bytearray()
    records = bytearray()
    report = Detach(key)
    for i, (flags, counts) in enumerate(rows):
        at, end = offsets[i:i + 2]
        degree = ((flags >> DEGREE_SHIFT) + 1) & DEGREE_MASK
        boundary = bool(flags & BOUNDARY_FLAG)
        width = 8 if boundary else 6
        regulations = counts >> REGULATIONS_SHIFT
        block = links_frame[at:end]
        above = width * degree
        row_bytes = block[:above]
        regulation_bytes = block[above:above + 2 * regulations]
        tail = block[above + 2 * regulations:]
        node_rows = sorted(drop.get(i, ()))
        if node_rows:
            if node_rows[-1] >= degree:
                raise UnsupportedRecord(
                    f"neighbouring node {i} has no row {node_rows[-1]} to remove")
            _rewrite_upper(graph.nodes[i].upper, node_rows, costs[i],
                           upper_nodes, upper_links, owners, report)
            row_bytes = b"".join(row_bytes[slot * width:(slot + 1) * width]
                                 for slot in range(degree) if slot not in node_rows)
            regulation_bytes, dropped = _regulations(regulation_bytes, node_rows)
            report.regulations += dropped
            report.links.extend((i, slot) for slot in node_rows)
            report.rows += len(node_rows)
            report.nodes += 1
            degree -= len(node_rows)
            regulations -= dropped
            flags = (flags & ~(DEGREE_MASK << DEGREE_SHIFT)) | ((degree - 1) << DEGREE_SHIFT)
            counts = (counts & 0xFF) | (regulations << REGULATIONS_SHIFT)
            directed -= len(node_rows)
        offset = len(rebuilt_links)
        if offset % 2 or offset // 2 > NODE_FLAGS_OFFSET:
            raise UnsupportedRecord(
                "the repaired region needs an offset its node row cannot hold:"
                f" node {i} of {key[0]}/{key[1]} at {offset} with {len(tail)} trailing bytes")
        rebuilt_links += row_bytes + regulation_bytes + tail
        records += struct.pack(">IH", (flags & ~NODE_FLAGS_OFFSET) | (offset // 2), counts)
    if not report.rows:
        raise RecordFormatError("a neighbour was rewritten with no rows to remove")
    body = bytearray(nodes_frame[:base])
    struct.pack_into(">H", body, 4, directed)
    struct.pack_into(">H", body, 8 + 4, directed)
    frames["nodes"] = bytes(body) + bytes(records)
    frames["links"] = bytes(rebuilt_links)
    if upper_nodes:
        frames["upper_nodes"] = bytes(upper_nodes)
    if upper_links:
        frames["upper_links"] = bytes(upper_links)
    return pack_frame(data, frames), report


def detach(read: Callable[[int, int], bytes], table: RegionTable,
           key: RegionKey) -> tuple[list[tuple[int, bytes, bytes]], dict]:
    """Return in-place patches that close every link into ``key``.

    ``read`` is the logical reader of the target the regions live in, so
    the returned offsets are target offsets.  Each patch keeps its region's
    original length: the frame's slack absorbs the removed rows.
    """
    patches, reports = [], []
    for other in neighbours(table, key):
        row = table.region(other)
        data = read(row.start, row.length)
        try:
            frame = decode_route_frame(data, other)
        except RecordFormatError as error:
            raise UnsupportedRecord(
                "neighbouring region %d/%d cannot be read while its links are repaired: %s"
                % (other[0], other[1], error)) from None
        incoming = [link for link in frame.links if link.region == key[1]]
        if not incoming:
            continue
        drop = defaultdict(set)
        for link in incoming:
            drop[link.node].add(link.slot)
        rebuilt, report = _rewrite(data, other, drop)
        patches.append((row.start, data, rebuilt))
        reports.append(report)
    if len({entry[0] for entry in patches}) != len(patches):
        raise UnsupportedRecord("two neighbours share one region allocation")
    summary = {
        "peers": [{"region": list(report.region), "rows": report.rows,
                   "nodes": report.nodes, "regulations": report.regulations,
                   "explicit_mappings": report.explicit_mappings,
                   "implicit_mappings": report.implicit_mappings}
                  for report in reports],
        "references": sum(report.rows for report in reports),
        "nodes": sum(report.nodes for report in reports),
        "regulations": sum(report.regulations for report in reports),
    }
    return patches, summary
