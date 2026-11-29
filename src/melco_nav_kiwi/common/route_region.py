# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Bounded reader for the ordinary MMM+ route-region tables and graph."""

from __future__ import annotations

from dataclasses import dataclass
from struct import Struct, unpack_from
from typing import Callable

from .errors import RecordFormatError, UnsupportedRecord

TARGET = "REGION.KWI"
FRAME_NAMES = (
    "nodes", "links", "costs", "upper_nodes", "upper_links", "traffic",
    "statistics", "coordinates", "road_reference", "extension_0",
    "extension_1", "extension_2", "extension_3", "extension_4",
)
RegionKey = tuple[int, int]
WORD = Struct(">H")
LEVEL = Struct(">9H")


def word(data: bytes, at: int) -> int:
    return WORD.unpack_from(data, at)[0]


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise RecordFormatError(message)


def _dsa(address: int) -> int:
    _need(address & 0xC0 == 0, "route DSA has nonzero reserved bits")
    return (address >> 8) * 2048 + (address & 63) * 32


def _angle(data: bytes, at: int) -> int:
    value = int.from_bytes(data[at:at + 3], "big")
    return -(value & 0x7FFFFF) if value & 0x800000 else value


@dataclass(frozen=True)
class Region:
    parent: int
    first_child: int
    children: int
    start: int
    length: int
    bounds: tuple[int, int, int, int]


class RegionTable:
    """Get bounded frames from one ordinary logical route target."""

    def __init__(self, read: Callable[[int, int], bytes], size: int):
        self.read = read
        _need(size >= 50, "truncated route management header")
        header = read(0, 50)
        length, kind, padding, total, dsa, blocks = unpack_from(">HBBIIH", header)
        count, variant, stride = unpack_from(">BBH", header, 46)
        if (kind, padding, variant, stride) != (0, 0, 0, 9) or not 2 <= count <= 9:
            raise UnsupportedRecord("unsupported ordinary MMM+ route management layout")
        _need(length * 2 == 50 + count * LEVEL.size, "invalid route management header size")
        start = _dsa(dsa)
        length = blocks * 32
        _need(not any(header[14:26]), "route region table resides in another file")
        _need(start >= 50 + count * LEVEL.size and start + length <= size,
              "route management table lies outside its target")
        _need(total * 24 <= length < total * 24 + 32,
              "route management table size disagrees with its row count")
        levels = read(50, count * LEVEL.size)
        self.levels: dict[int, int] = {}
        for i, row in enumerate(LEVEL.iter_unpack(levels)):
            flags, n, region, node, link, cost, reg, inter, extension = row
            level = flags >> 10
            level -= 64 if level >= 32 else 0
            expected = (0, 1, 12, 0, 0, 0, 0, 0, 0) if i == 0 else (
                0x95, n, 12, 3, 3, 7, 1, 2, 0,
            )
            if (flags & 0x3FF, *row[1:]) != expected:
                raise UnsupportedRecord("unsupported route level or record sizes")
            _need(level == -32 if i == 0 else 0 < level < (max(self.levels) if i > 1 else 32),
                  "route levels are out of order")
            self.levels[level] = n
        _need(sum(self.levels.values()) == total, "route level counts disagree with the table")
        raw = read(start, length)
        self.regions: dict[RegionKey, Region] = {}
        cursor, end = 0, start + length
        for level, n in self.levels.items():
            for ordinal in range(n):
                north, south, west, east = (_angle(raw, cursor + j) for j in (0, 3, 6, 9))
                parent, child, children, address, blocks = unpack_from(">3HIH", raw, cursor + 12)
                cursor += 24
                if level == -32:
                    _need(address == 0xFFFFFFFF and blocks == 0, "dummy route region has a frame")
                    continue
                address = _dsa(address)
                _need(blocks and end <= address and address + blocks * 32 <= size,
                      f"invalid allocation for route region {level}/{ordinal}")
                end = address + blocks * 32
                self.regions[level, ordinal] = Region(parent, child, children, address, blocks * 32,
                                                      (west, south, east, north))

    def region(self, key: RegionKey) -> Region:
        try:
            return self.regions[key]
        except KeyError:
            raise RecordFormatError(f"unknown route region {key[0]}/{key[1]}") from None

    def parent(self, key: RegionKey) -> RegionKey | None:
        levels = tuple(self.levels)
        level = levels[levels.index(key[0]) - 1]
        if level == -32:
            return None
        upper = level, self.region(key).parent
        row = self.region(upper)
        _need(row.first_child <= key[1] < row.first_child + row.children,
              f"route region {key} is outside parent {upper}'s child range")
        return upper


@dataclass(frozen=True)
class Cost:
    id: int
    difference: int
    forward: bool
    reverse: bool
    node: int
    metres: int
    upper_levels: int = 0

    @property
    def last_id(self) -> int:
        return self.id + self.difference


@dataclass(frozen=True)
class Link:
    """One directed row of a route node.

    ``position`` is the row's byte offset inside the region frame, so a
    caller can patch the row in place without re-deriving the layout;
    ``dvd_route`` builds these without it.
    """

    node: int
    slot: int
    target: int
    region: int
    cost: int
    reverse: bool
    position: int = 0


@dataclass(frozen=True)
class UpperNode:
    node: int
    links: tuple[int, ...]
    position: int
    adjacent: int
    explicit: bool


@dataclass(frozen=True)
class Node:
    """One route node and where its link block lives.

    ``links`` is the stored degree, ``offset`` the block's byte offset in
    the links frame and ``regulations`` the number of two-byte regulation
    rows that follow the rows.  Both offsets are zero for a frame a caller
    assembled itself.
    """

    links: int
    boundary: bool
    upper: tuple[UpperNode, ...]
    opaque_tail: int
    offset: int = 0
    regulations: int = 0


@dataclass(frozen=True)
class RouteFrame:
    key: RegionKey
    frames: dict[str, int]
    nodes: tuple[Node, ...]
    links: tuple[Link, ...]
    costs: tuple[Cost, ...]
    coordinates: tuple[tuple[int, int], ...]


def _coordinates(data: bytes, count: int) -> tuple[tuple[int, int], ...]:
    if not data:
        return ()
    _need(len(data) >= 18 and word(data, 0) == 9, "invalid route coordinate header")
    lat_width, lon_width = _angle(data, 2), _angle(data, 5)
    _need(lat_width > 0 and lon_width > 0, "invalid route coordinate grid widths")
    grids, grid_size, coords, coord_size = (2 * n for n in unpack_from(">4H", data, 10))
    _need(grid_size == 6 * data[8] * data[9] and coord_size == 4 * count and
          18 <= grids <= grids + grid_size <= coords <= coords + coord_size <= len(data),
          "route coordinate grid or samples exceed their frame")
    origins = [(_angle(data, at + 3), _angle(data, at)) for at in range(grids, grids + grid_size, 6)]
    result = []
    for (value,) in Struct(">I").iter_unpack(data[coords:coords + coord_size]):
        i = value >> 24
        _need(i < len(origins), "route coordinate uses a missing grid row")
        west, south = origins[i]
        result.append((4096 * west + lon_width * ((value >> 12) & 4095),
                       4096 * south + lat_width * (value & 4095)))
    return tuple(result)


def _frames(data: bytes, key: RegionKey, starts: dict[str, int] | None = None) -> dict[str, bytes]:
    """Return one region frame's subframes, optionally with their offsets.

    ``starts`` is filled with each present subframe's byte offset inside
    the region frame, which is what a caller needs to patch a row in place.
    """
    _need(len(data) >= 94, "truncated route distribution header")
    header, ordinal = unpack_from(">HH", data)
    if header != 47:
        raise UnsupportedRecord("expected a 47-word MMM+ route frame header")
    _need(ordinal == key[1], f"route frame ordinal {ordinal} disagrees with region {key}")
    frames = {}
    ranges = []
    for i, name in enumerate(FRAME_NAMES):
        offset, length = unpack_from(">IH", data, 8 + i * 6)
        if not length:
            _need(offset == 0xFFFFFFFF, f"invalid absent route frame {name}")
            continue
        start, end = offset * 2, (offset + length) * 2
        _need(94 <= start < end <= len(data), f"route frame {name} exceeds its allocation")
        frames[name] = data[start:end]
        if starts is not None:
            starts[name] = start
        ranges.append((start, end, name))
    ranges.sort()
    _need(all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:])), "overlapping route subframes")
    return frames


def _costs(data: bytes, nodes: int) -> tuple[Cost, ...]:
    _need(len(data) >= 6, "truncated route cost header")
    header, timed, untimed = unpack_from(">3H", data)
    if header != 3:
        raise UnsupportedRecord("unsupported route cost header size")
    _need(6 + timed * 16 + untimed * 14 == len(data), "route cost records do not fit their frame")
    result = []
    at = 6
    for i in range(timed + untimed):
        number, diff, upper, attr, metres, node = unpack_from(">I5H", data, at)
        _need(node < nodes, f"cost {i} has invalid endpoint node {node}")
        _need((number & 0x3FFFFFFF) + diff <= 0x3FFFFFFF, f"cost {i} link span exceeds its ID space")
        result.append(Cost(number, diff, bool(attr & 0x8000), bool(attr & 0x4000),
                           node, metres, upper >> 13))
        at += 16 if i < timed else 14
    return tuple(result)


def _upper(frames: dict[str, bytes], first: int, count: int, node: int) -> tuple[UpperNode, ...]:
    data = frames.get("upper_nodes", b"")
    _need(4 + (first + count) * 6 <= len(data), f"node {node} has an invalid upper-node range")
    result = []
    for i in range(count):
        position = 4 + (first + i) * 6
        flags, upper, at = unpack_from(">3H", data, position)
        _need(bool(flags & 0x800) == (i == count - 1), f"node {node} upper-node group has an invalid end flag")
        adjacent = (flags >> 12) + 1
        slots = []
        explicit = bool(flags & 0x400)
        if explicit and adjacent < 16:
            mapping = frames.get("upper_links", b"")
            _need(2 * (at + (adjacent + 3) // 4) <= len(mapping),
                  f"node {node} has an invalid upper-link slice")
            for j in range(adjacent):
                slot = (word(mapping, 2 * (at + j // 4)) >> (4 * (j % 4))) & 15
                slots.append(slot)
        result.append(UpperNode(upper, tuple(slots), position, adjacent, explicit))
    return tuple(result)


def decode_route_frame(data: bytes, key: RegionKey) -> RouteFrame:
    starts: dict[str, int] = {}
    frames = _frames(data, key, starts)
    sizes = {k: len(v) for k, v in frames.items()}
    if not {"nodes", "links", "costs"} & frames.keys():
        return RouteFrame(key, sizes, (), (), (), ())
    _need({"nodes", "links", "costs"} <= frames.keys(), "incomplete route graph")
    nodes, links = frames["nodes"], frames["links"]
    _need(len(nodes) >= 8, "truncated route node header")
    header, count, directed, ranks = unpack_from(">4H", nodes)
    base = header * 2
    _need(base == 8 + 10 * ranks and base + 6 * count == len(nodes),
          "route node records do not fit their frame")
    _need(count <= 8192, "route node count exceeds its ID space")
    _need(sum(word(nodes, 8 + 10 * i) for i in range(ranks)) == count,
          "route rank counts disagree with the node count")
    costs = _costs(frames["costs"], count)
    if "upper_nodes" in frames:
        upper_nodes = frames["upper_nodes"]
        _need(len(upper_nodes) >= 4 and (len(upper_nodes) - 4) % 6 == 0,
              "truncated upper-node table")
    node_rows = list(Struct(">IH").iter_unpack(nodes[base:]))
    offsets = [2 * (a & 0x3FFFF) for a, _ in node_rows] + [len(links)]
    _need(offsets[0] == 0 and all(a <= b for a, b in zip(offsets, offsets[1:])),
          "invalid route node link offsets")
    result, edges = [], []
    for i, (flags, counts) in enumerate(node_rows):
        at, end = offsets[i:i + 2]
        degree = ((flags >> 21) + 1) & 15
        boundary = bool(flags & 0x2000000)
        width = 8 if boundary else 6
        regs = counts >> 8
        upper = (flags >> 27) & 7
        _need(at + width * degree + 2 * regs + 2 * bool(upper) <= end,
              f"link block for node {i} is truncated")
        for slot in range(degree):
            neighbor, cost, direction = unpack_from(">3H", links, at)
            region = word(links, at + 6) if boundary else key[1]
            at += width
            if neighbor & 0x8000:
                continue
            cost &= 0x7FFF
            neighbor &= 0x1FFF
            _need(cost < len(costs), f"node {i} link {slot} references missing cost {cost}")
            if region == key[1]:
                _need(neighbor < count, f"node {i} link {slot} references missing local node {neighbor}")
                _need(costs[cost].node in (i, neighbor), f"node {i} link {slot} cost has an unrelated endpoint")
            edges.append(Link(i, slot, neighbor, region, cost, bool(direction & 0x2000),
                               starts["links"] + at - width))
        for _ in range(regs):
            selectors = links[at]
            _need(all(n == 15 or n < degree for n in (selectors >> 4, selectors & 15)),
                  f"node {i} regulation uses a missing link ordinal")
            at += 2
        parents = _upper(frames, word(links, at), upper, i) if upper else ()
        result.append(Node(degree, boundary, parents, end - at - 2 * bool(upper),
                           offsets[i], regs))
    _need(sum(n.links for n in result) == directed, "route link counts disagree with the node header")
    return RouteFrame(key, sizes, tuple(result), tuple(edges), costs,
                      _coordinates(frames.get("coordinates", b""), count))


def shortest_route(frame: RouteFrame, start: int, goal: int) -> dict | None:
    """Return the cheapest permitted route between two node ordinals.

    An edge costs the length its cost record carries, in metres, and a row
    is usable only when its record allows that direction: the row that
    follows the display shape needs the forward bit, the row flagged as
    its reverse the reverse bit.  Ties break on the node ordinal, so a
    rebuilt frame always answers the same way.
    """
    from heapq import heappop, heappush

    if not (0 <= start < len(frame.nodes) and 0 <= goal < len(frame.nodes)):
        raise RecordFormatError("a route endpoint is outside the node frame")
    graph: dict[int, list[tuple[int, int]]] = {}
    for row in frame.links:
        if row.region != frame.key[1]:
            continue
        cost = frame.costs[row.cost]
        if cost.reverse if row.reverse else cost.forward:
            graph.setdefault(row.node, []).append((row.target, row.cost))
    best = {start: 0}
    came: dict[int, tuple[int, int]] = {}
    queue = [(0, start)]
    while queue:
        distance, node = heappop(queue)
        if node == goal:
            break
        if distance > best.get(node, distance):
            continue
        for target, ordinal in graph.get(node, ()):
            step = distance + frame.costs[ordinal].metres
            if step < best.get(target, step + 1):
                best[target] = step
                came[target] = (node, ordinal)
                heappush(queue, (step, target))
    if goal not in best:
        return None
    ordinals, nodes, node = [], [goal], goal
    while node != start:
        node, ordinal = came[node]
        ordinals.append(ordinal)
        nodes.append(node)
    ordinals.reverse()
    nodes.reverse()
    return {
        "metres": best[goal],
        "cost_ordinals": ordinals,
        "ids": [frame.costs[ordinal].id for ordinal in ordinals],
        "nodes": nodes,
    }
