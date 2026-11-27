# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Bounded reader and writer for the NA VNS route frames and their table.

The NA VNS runtime target differs from the ordinary MMM+ route target in
four measured places, all of them in the bytes rather than in a variant
name: the management header carries a profile byte and a 16-bit table
block count whose carry is not stored, the level rows reach 24 or 28
bytes, the level-1 frame header is 46 words instead of 47, and the
directed-link rows are 6 bytes or 8 instead of a fixed width.  This
module reads that layout, decodes one distribution frame, and writes it
back.

The codec covers what the sampled bytes show:

* the 46-word frame header and its slot table, with the subframes tiling
  the frame from the header end without a gap;
* the node subframe: header, rank rows and one 6-byte record per node;
* the directed-link subframe: 6-byte rows, or 8-byte rows on a node that
  sets its route-region boundary bit, followed by bytes this reader keeps
  but does not decode (regulation selectors, upper-node indices and the
  boundary table some nodes carry);
* the cost subframe: a timed group of 16-byte records and an untimed
  group of 14-byte records, in that order;
* the coordinate subframe: a rectangular grid table and one 4-byte
  sample per node.

Subframes outside that list (``upper_nodes``, ``upper_links``,
``traffic``, ``extension_2`` and the statistics and road-reference
slots) are decoded as opaque bytes.  ``encode_route_frame`` copies them
back verbatim, so a frame read from a medium re-encodes to the same
bytes; a writer that replaces the graph has to say what it does with
them instead, and this module refuses to invent one.
"""

from __future__ import annotations

from dataclasses import dataclass
from struct import Struct, pack, unpack_from
from typing import Callable, Dict, Iterable, Mapping, Sequence, Tuple

from .errors import RecordFormatError, UnsupportedRecord
from .route_region import FRAME_NAMES, RegionKey

BLOCK = 32
DISTRIBUTION_WORDS = 46
MISSING = 0xFFFFFFFF
LEVEL_ROW_MIN = 24
LEVEL_ROW_WIDE = 28
TIMED_RECORD = 16
UNTIMED_RECORD = 14
NODE_FLAGS = 0xFE1C0000
GRID_RECORD = 6
SAMPLE_RECORD = 4
WORD = Struct(">H")
NODE_RECORD = Struct(">IH")


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise RecordFormatError(message)


def _word(data: bytes, at: int) -> int:
    return WORD.unpack_from(data, at)[0]


def _angle(data: bytes, at: int) -> int:
    value = int.from_bytes(data[at:at + 3], "big")
    return -(value & 0x7FFFFF) if value & 0x800000 else value


def _pack_angle(value: int) -> bytes:
    _need(-0x7FFFFF <= value <= 0x7FFFFF, "an angular field exceeds its 24-bit range")
    return ((0x800000 | -value) if value < 0 else value).to_bytes(3, "big")


def _dsa(address: int) -> int:
    """Return the logical offset a KIWI address word names."""
    _need(address & 0xC0 == 0, "route address has nonzero reserved bits")
    return (address >> 8) * 2048 + (address & 63) * 32


def length_word(metres: int) -> int:
    """Encode a length with the smallest exponent that fits its magnitude."""
    _need(0 <= metres, "a route link has a negative length")
    exponent = 0
    while metres > 0xFFF:
        _need(exponent < 7, "a route link length exceeds its 12-bit magnitude range")
        metres, exponent = (metres + 3) // 4, exponent + 1
    return exponent << 12 | metres


def time_word(deciseconds: int) -> int:
    """Encode a travel time with the smallest exponent that fits it."""
    _need(0 <= deciseconds, "a route link has a negative travel time")
    exponent = 0
    while deciseconds > 0xFFF:
        _need(exponent < 7, "a route link time exceeds its 12-bit magnitude range")
        deciseconds, exponent = (deciseconds + 3) // 4, exponent + 1
    return exponent << 12 | deciseconds


@dataclass(frozen=True)
class Cost:
    """One cost record: an absolute link id, its endpoints and its metrics.

    ``upper`` is the +6 word, whose high three bits bound the levels where
    an upper link exists; its remaining bits are carried raw.  ``length``
    and ``time`` are the whole +10 and +14 words, exponent included, so a
    record read from a medium re-encodes unchanged.  ``time`` is ``None``
    for a record in the untimed group.
    """

    id: int
    difference: int
    upper: int
    attributes: int
    length: int
    node: int
    time: int | None

    @property
    def number(self) -> int:
        return self.id & 0x3FFFFFFF

    @property
    def last_id(self) -> int:
        return self.id + self.difference

    @property
    def forward(self) -> bool:
        return bool(self.attributes & 0x8000)

    @property
    def reverse(self) -> bool:
        return bool(self.attributes & 0x4000)

    @property
    def link_kind(self) -> int:
        return (self.attributes >> 4) & 7

    @property
    def road_type(self) -> int:
        return self.attributes & 0xF

    @property
    def metres(self) -> int:
        return (self.length & 0xFFF) << (2 * ((self.length >> 12) & 7))

    @property
    def deciseconds(self) -> int | None:
        if self.time is None:
            return None
        return (self.time & 0xFFF) << (2 * ((self.time >> 12) & 7))


@dataclass(frozen=True)
class Link:
    """One directed row: an outgoing edge of ``node`` in ``slot`` order."""

    node: int
    slot: int
    target: int
    target_flags: int
    cost: int
    upper: bool
    direction: int
    region: int

    @property
    def reverse(self) -> bool:
        return bool(self.direction & 0x2000)

    @property
    def continuation(self) -> int:
        return (self.direction >> 9) & 0xF

    @property
    def bearing(self) -> int:
        return self.direction & 0x1FF


@dataclass(frozen=True)
class Node:
    """One node record and the block of rows that belongs to it.

    ``flags`` keeps every bit except the low 18, which hold the link-block
    offset, and bits 24-21, which hold the row count: both are a function
    of ``rows`` and ``tail``, so the writer recomputes them.  ``tail`` holds the bytes after the last row up
    to the next node's block: the regulation selectors, the upper-node
    index and, on some nodes, a boundary table this reader does not
    decode.  It is carried verbatim.
    """

    flags: int
    counts: int
    rows: Tuple[Link, ...]
    tail: bytes

    @property
    def degree(self) -> int:
        return len(self.rows)

    @property
    def boundary(self) -> bool:
        return bool(self.flags & 0x02000000)

    @property
    def upper_rows(self) -> int:
        return (self.flags >> 27) & 7

    @property
    def row_width(self) -> int:
        return 8 if self.boundary else 6

    @property
    def regulations(self) -> int:
        return self.counts >> 8


@dataclass(frozen=True)
class Grid:
    """The rectangular grid a coordinate frame samples."""

    latitude: int
    longitude: int
    rows: int
    columns: int
    origins: Tuple[Tuple[int, int], ...]

    @property
    def cells(self) -> int:
        return self.rows * self.columns

    def sample(self, latitude: int, longitude: int) -> Tuple[int, int, int]:
        """Return the encoded ``(cell, x, y)`` of one coordinate."""
        for index, (south, west) in enumerate(self.origins):
            x = round((longitude - west) * 4096 / self.longitude)
            y = round((latitude - south) * 4096 / self.latitude)
            if 0 <= x < 4096 and 0 <= y < 4096:
                return index, x, y
        raise RecordFormatError("a route coordinate falls outside its grid")

    def position(self, cell: int, x: int, y: int) -> Tuple[int, int]:
        """Return the angular position a sample names."""
        _need(cell < len(self.origins), "a route coordinate names a missing grid cell")
        south, west = self.origins[cell]
        return (south + (self.latitude * y + 2048) // 4096,
                west + (self.longitude * x + 2048) // 4096)


@dataclass(frozen=True)
class RouteFrame:
    """One decoded route distribution frame."""

    key: RegionKey
    ordinal: int
    practical: int
    nodes: Tuple[Node, ...]
    costs: Tuple[Cost, ...]
    grid: Grid
    coordinates: Tuple[Tuple[int, int, int], ...]
    ranks: Tuple[Tuple[int, int, int, int, int], ...]
    retained: Tuple[Tuple[str, bytes], ...]
    gaps: Tuple[Tuple[str, int], ...]
    allocate: int

    @property
    def links(self) -> Tuple[Link, ...]:
        return tuple(row for node in self.nodes for row in node.rows)

    def cost(self, ordinal: int) -> Cost:
        try:
            return self.costs[ordinal]
        except IndexError:
            raise RecordFormatError(f"route cost {ordinal} is outside the frame") from None


def _subframes(data: bytes) -> Tuple[Dict[str, bytes], int, Tuple[Tuple[str, int], ...]]:
    """Split a frame into its subframes and the zero fill that precedes them.

    The sampled frames do not tile edge to edge: a subframe may start a few
    zero bytes after its predecessor, which is how one of them reaches a
    32-byte boundary.  The fill is decoded as a length and must be zero, so
    a frame read from a medium re-encodes to the same bytes.
    """
    _need(len(data) >= 2 * DISTRIBUTION_WORDS, "truncated route distribution frame")
    header, ordinal = unpack_from(">HH", data)
    if header != DISTRIBUTION_WORDS:
        raise UnsupportedRecord(f"unsupported {header}-word route frame header")
    _need(ordinal != 0xFFFF, "route frame ordinal is the wide-form sentinel")
    frames: Dict[str, bytes] = {}
    gaps: list[Tuple[str, int]] = []
    at = 2 * DISTRIBUTION_WORDS
    for i, name in enumerate(FRAME_NAMES):
        offset, words = unpack_from(">IH", data, 8 + i * 6)
        if not words:
            _need(offset == MISSING, f"invalid absent route subframe {name}")
            continue
        start, end = offset * 2, (offset + words) * 2
        _need(at <= start and end <= len(data), f"route subframe {name} does not follow the last")
        if start > at:
            _need(not any(data[at:start]), f"route subframe {name} follows nonzero fill")
            gaps.append((name, start - at))
        frames[name] = data[start:end]
        at = end
    _need(not any(data[at:]), "route frame carries bytes after its last subframe")
    return frames, ordinal, tuple(gaps)


def _grid(data: bytes, count: int) -> Tuple[Grid, Tuple[Tuple[int, int, int], ...]]:
    _need(len(data) >= 18 and _word(data, 0) == 9, "invalid route coordinate header")
    latitude, longitude = _angle(data, 2), _angle(data, 5)
    _need(latitude > 0 and longitude > 0, "invalid route coordinate grid widths")
    rows, columns = data[8], data[9]
    at, size, samples, sample_size = (2 * n for n in unpack_from(">4H", data, 10))
    _need(rows and columns and size == GRID_RECORD * rows * columns and
          sample_size == SAMPLE_RECORD * count,
          "route coordinate grid or samples do not fit their count")
    _need(at == 18 and samples == at + size and samples + sample_size <= len(data),
          "route coordinate tables do not tile their subframe")
    _need(not any(data[samples + sample_size:]),
          "route coordinate subframe carries unused bytes")
    origins = tuple((_angle(data, p), _angle(data, p + 3)) for p in range(at, at + size, GRID_RECORD))
    _need(len(origins) == rows * columns, "route coordinate grid table is incomplete")
    values = []
    for (value,) in Struct(">I").iter_unpack(data[samples:samples + sample_size]):
        cell, x, y = value >> 24, (value >> 12) & 0xFFF, value & 0xFFF
        _need(cell < len(origins), "route coordinate names a missing grid cell")
        values.append((cell, x, y))
    return Grid(latitude, longitude, rows, columns, origins), tuple(values)


def _costs(data: bytes, nodes: int) -> Tuple[Cost, ...]:
    _need(len(data) >= 6, "truncated route cost header")
    header, timed, untimed = unpack_from(">3H", data)
    _need(header == 3, "unsupported route cost header size")
    _need(6 + timed * TIMED_RECORD + untimed * UNTIMED_RECORD == len(data),
          "route cost records do not fit their subframe")
    result, at = [], 6
    for i in range(timed + untimed):
        number, difference, upper, attributes, length, node = unpack_from(">I5H", data, at)
        time = _word(data, at + 14) if i < timed else None
        _need(node < nodes, f"route cost {i} names endpoint node {node} of {nodes}")
        _need(number & 0x3FFFFFFF != 0, f"route cost {i} has no link number")
        _need((number & 0x3FFFFFFF) + difference <= 0x3FFFFFFF,
              f"route cost {i} spans past the 30-bit link number space")
        result.append(Cost(number, difference, upper, attributes, length, node, time))
        at += TIMED_RECORD if i < timed else UNTIMED_RECORD
    return tuple(result)


def _nodes_and_links(data: bytes, links: bytes, key: RegionKey,
                     directed: int) -> Tuple[Node, ...]:
    _need(len(data) >= 8, "truncated route node header")
    header, count, rows, ranks = unpack_from(">4H", data)
    base = 2 * header
    _need(base == 8 + 10 * ranks, "route rank rows do not fit the node header")
    _need(base + 6 * count == len(data), "route node records do not fit their subframe")
    _need(rows == directed, "route node header disagrees with its directed link count")
    _need(count and count <= 8192, "route node count is outside its 13-bit ordinal space")
    _need(sum(_word(data, 8 + 10 * i) for i in range(ranks)) == count,
          "route rank node counts disagree with the node count")
    records = [NODE_RECORD.unpack_from(data, base + 6 * i) for i in range(count)]
    offsets = [(flags & 0x3FFFF) * 2 for flags, _ in records] + [len(links)]
    _need(offsets[0] == 0 and all(a <= b for a, b in zip(offsets, offsets[1:])),
          "route node link blocks are not ascending")
    result = []
    for i, (flags, counts) in enumerate(records):
        node = Node(flags & NODE_FLAGS, counts, (), b"")
        at, end = offsets[i:i + 2]
        width = node.row_width
        _need(at + width * ((flags >> 21) + 1 & 15) <= end, f"node {i} link block is truncated")
        rows = []
        for slot in range((flags >> 21) + 1 & 15):
            target, cost, direction = unpack_from(">3H", links, at)
            region = _word(links, at + 6) if node.boundary else key[1]
            at += width
            rows.append(Link(i, slot, target & 0x1FFF, target >> 13, cost & 0x7FFF,
                             bool(cost & 0x8000), direction, region))
        tail = links[at:end]
        minimum = 2 * node.regulations + 2 * bool(node.upper_rows)
        _need(len(tail) >= minimum, f"node {i} link block lacks its regulation or upper rows")
        result.append(Node(node.flags, counts, tuple(rows), tail))
    _need(sum(len(node.rows) for node in result) == directed,
          "route rows disagree with the node header count")
    return tuple(result)


def decode_route_frame(data: bytes, key: RegionKey) -> RouteFrame:
    """Decode one NA VNS route distribution frame."""
    frames, ordinal, gaps = _subframes(data)
    _need(ordinal == key[1], f"route frame ordinal {ordinal} disagrees with region {key}")
    _need({"nodes", "links", "costs", "coordinates"} <= frames.keys(),
          "route frame lacks a node, link, cost or coordinate subframe")
    nodes = _nodes_and_links(frames["nodes"], frames["links"], key,
                             unpack_from(">4H", frames["nodes"])[2])
    _need(len(nodes) == unpack_from(">4H", frames["nodes"])[1],
          "route node count disagrees with its header")
    costs = _costs(frames["costs"], len(nodes))
    grid, coordinates = _grid(frames["coordinates"], len(nodes))
    for row in (row for node in nodes for row in node.rows):
        _need(row.cost < len(costs), f"node {row.node} row {row.slot} names missing cost {row.cost}")
        if row.region == key[1]:
            _need(row.target < len(nodes),
                  f"node {row.node} row {row.slot} names missing node {row.target}")
            _need(costs[row.cost].node in (row.node, row.target),
                  f"node {row.node} row {row.slot} cost names an unrelated endpoint")
    rank_words = tuple(Struct(">5H").unpack_from(frames["nodes"], 8 + 10 * i)
                       for i in range(unpack_from(">4H", frames["nodes"])[3]))
    retained = tuple((name, frames[name]) for name in FRAME_NAMES
                     if name in frames and name not in ("nodes", "links", "costs", "coordinates"))
    return RouteFrame(key, ordinal, unpack_from(">I", data, 4)[0], nodes, costs, grid,
                      coordinates, rank_words, retained, gaps, len(data))


def _node_bytes(nodes: Sequence[Node], ranks: Sequence[Tuple[int, int, int, int, int]],
                key: RegionKey) -> Tuple[bytes, bytes]:
    """Return the node records and the link rows of one graph.

    The first three words of a rank row count nodes, boundary nodes and
    directed rows; the writer recomputes them so a frame cannot describe a
    graph other than the one it carries.  The last two cover a road-type
    mask and a rank code whose meaning is open, and are carried from the
    frame they came from.
    """
    where = f"region {key}"
    _need(len(ranks) == 1, "a route node frame needs exactly one rank row")
    directed = sum(len(node.rows) for node in nodes)
    boundary = sum(1 for node in nodes if node.boundary)
    header = pack(">4H", 9, len(nodes), directed, len(ranks))
    for count, edges, rows, coverage, flags in ranks:
        _need((count, edges, rows) == (len(nodes), boundary, directed),
              f"the rank row of {where} does not describe the graph it carries")
        header += pack(">5H", count, edges, rows, coverage, flags)
    records, links = bytearray(), bytearray()
    for i, node in enumerate(nodes):
        at = len(links)
        _need(at % 2 == 0 and at // 2 <= 0x3FFFF, f"node {i} of {where} leaves its block range")
        degree = len(node.rows)
        _need(1 <= degree <= 16, f"node {i} of {where} has {degree} rows outside 1..16")
        _need(len(node.rows) == degree and all(row.node == i and row.slot == slot
                                              for slot, row in enumerate(node.rows)),
              f"node {i} of {where} has rows that do not belong to it")
        flags = node.flags & NODE_FLAGS | (degree - 1 & 0xF) << 21
        records += NODE_RECORD.pack(flags | at // 2, node.counts)
        for row in node.rows:
            _need(0 <= row.target <= 0x1FFF, f"node {i} of {where} names a target outside its field")
            _need(row.region != key[1] or row.target < len(nodes),
                  f"node {i} of {where} names a missing node")
            links += pack(">HHH", row.target_flags << 13 | row.target,
                          (0x8000 if row.upper else 0) | row.cost, row.direction)
            if node.boundary:
                links += pack(">H", row.region)
        _need(len(node.tail) >= 2 * node.regulations + 2 * bool(node.upper_rows),
              f"node {i} of {where} lacks its regulation or upper rows")
        links += node.tail
    return bytes(header + records), bytes(links)


def _cost_bytes(costs: Sequence[Cost]) -> bytes:
    timed = [cost for cost in costs if cost.time is not None]
    _need(list(costs)[:len(timed)] == timed,
          "a route cost frame needs its timed records before its untimed ones")
    _need(len(costs) - len(timed) <= 0xFFFF and len(timed) <= 0xFFFF,
          "an untimed or timed route cost group exceeds its count field")
    data = pack(">3H", 3, len(timed), len(costs) - len(timed))
    for cost in costs:
        _need(0 <= cost.id <= 0xFFFFFFFF and 0 <= cost.difference <= 0xFFFF and
              0 <= cost.upper <= 0xFFFF and 0 <= cost.attributes <= 0xFFFF and
              0 <= cost.length <= 0xFFFF and 0 <= cost.node <= 0xFFFF,
              "a route cost record has a field outside its width")
        data += pack(">I5H", cost.id, cost.difference, cost.upper, cost.attributes,
                     cost.length, cost.node)
        if cost.time is not None:
            _need(0 <= cost.time <= 0xFFFF, "a route cost time word is out of range")
            data += pack(">H", cost.time)
    return data


def _coordinate_bytes(grid: Grid, coordinates: Sequence[Tuple[int, int, int]]) -> bytes:
    _need(len(coordinates) and len(coordinates) <= 8192,
          "a route coordinate frame needs one sample per node")
    size = GRID_RECORD * grid.cells
    _need(len(grid.origins) == grid.cells, "a route grid lacks one origin per cell")
    data = bytearray(pack(">H", 9) + _pack_angle(grid.latitude) + _pack_angle(grid.longitude)
                     + bytes((grid.rows, grid.columns)))
    data += pack(">4H", 9, size // 2, 9 + size // 2, SAMPLE_RECORD * len(coordinates) // 2)
    for south, west in grid.origins:
        data += _pack_angle(south) + _pack_angle(west)
    for cell, x, y in coordinates:
        _need(0 <= cell <= 0xFF and 0 <= x <= 0xFFF and 0 <= y <= 0xFFF,
              "a route coordinate sample is outside its field")
        data += pack(">I", cell << 24 | x << 12 | y)
    return bytes(data)


def encode_route_frame(frame: RouteFrame) -> bytes:
    """Write a frame back, byte for byte when it was read from a medium.

    The subframes this codec decodes are rebuilt from the model; every
    other retained subframe is copied verbatim.  Bytes after the last
    subframe are zero up to the frame's allocation, which is what the
    sampled frames carry.
    """
    nodes, links = _node_bytes(frame.nodes, frame.ranks, frame.key)
    subframes: Dict[str, bytes] = {
        "nodes": nodes, "links": links, "costs": _cost_bytes(frame.costs),
        "coordinates": _coordinate_bytes(frame.grid, frame.coordinates),
    }
    for name, data in frame.retained:
        _need(name in FRAME_NAMES and name not in subframes,
              f"retained route subframe {name} is not one this writer leaves alone")
        _need(len(data) % 2 == 0, f"retained route subframe {name} is not word aligned")
        subframes[name] = data
    _need(frame.allocate % BLOCK == 0, "a route frame allocation is not a block multiple")
    gaps = dict(frame.gaps)
    _need(all(name in FRAME_NAMES and 0 < length < BLOCK for name, length in frame.gaps),
          "a route frame carries an unsupported subframe gap")
    body, table = bytearray(), bytearray()
    at = 2 * DISTRIBUTION_WORDS
    for name in FRAME_NAMES:
        data = subframes.get(name)
        if data is None:
            _need(name not in gaps, f"absent route subframe {name} carries fill")
            table += pack(">IH", MISSING, 0)
            continue
        at += gaps.get(name, 0)
        _need(len(data) % 2 == 0 and len(data) // 2 <= 0xFFFF,
              f"route subframe {name} does not fit a word length")
        table += pack(">IH", at // 2, len(data) // 2)
        body += bytes(gaps.get(name, 0)) + data
        at += len(data)
    _need(at <= frame.allocate, "the route frame does not fit its allocation")
    return (pack(">HH", DISTRIBUTION_WORDS, frame.ordinal) + pack(">I", frame.practical)
            + bytes(table) + bytes(body)) + bytes(frame.allocate - at)


# -- the extended region table ----------------------------------------


@dataclass(frozen=True)
class Region:
    """One region row: its bounds, its place in the tree and its frame."""

    parent: int
    first_child: int
    children: int
    address: int
    length: int
    bounds: Tuple[int, int, int, int]


class RouteTable:
    """Read the NA VNS management header, region table and frame spans."""

    def __init__(self, read: Callable[[int, int], bytes], size: int):
        self.read, self.size = read, size
        _need(size >= 50, "truncated route management header")
        header = read(0, 50)
        length, kind, padding, total, address, table_blocks = unpack_from(">HBBIIH", header)
        count, profile, stride = unpack_from(">BBH", header, 46)
        if (kind, padding, profile, stride) != (0, 0, 1, 9) or not 2 <= count <= 9:
            raise UnsupportedRecord("unsupported route management layout")
        _need(length * 2 in (50 + count * stride * 2, 50 + count * stride * 2 + 4),
              "invalid route management header size")
        header = read(0, length * 2)
        _need(len(header) == length * 2, "truncated route management header")
        _need(not any(header[14:26]), "route region table resides in another file")
        self.levels: Dict[int, int] = {}
        for i, row in enumerate(Struct(">9H").iter_unpack(header[50:50 + count * stride * 2])):
            flags, regions, record, node, link, cost, reg, inter, extension = row
            level = flags >> 10
            level -= 64 if level >= 32 else 0
            _need(i == 0 and level == -32 or 0 < level < 32,
                  "route levels are out of order")
            _need(record == 12 and ((0, 0, 0, 0, 0) if i == 0 else (3, 3, 7, 1, 2))
                  == (node, link, cost, reg, inter),
                  "unsupported route level record sizes")
            _need(extension == 0 or i == count - 1, "unsupported route level extension")
            self.levels[level] = regions
        levels = list(self.levels)
        _need(levels[0] == -32 and all(a > b for a, b in zip(levels[1:], levels[2:]))
              and all(level > 0 for level in levels[1:]),
              "route levels are not coarse to fine")
        self.counts = dict(self.levels)
        if self.levels[levels[-1]] == 0xFFFF:
            _need(length * 2 == 50 + count * stride * 2 + 4,
                  "the wide route level count is missing its 32-bit word")
            self.counts[levels[-1]] = unpack_from(">I", header, 50 + count * stride * 2)[0]
            _need(self.counts[levels[-1]] > 0xFFFF,
                  "a route level carries its wide count without needing it")
        else:
            _need(length * 2 == 50 + count * stride * 2,
                  "the narrow route level count carries an extra word")
        _need(sum(self.counts.values()) == total, "route level counts do not reconcile")
        start = _dsa(address)
        _need(start >= length * 2 and start % BLOCK == 0,
              "invalid route region table address")
        raw = read(start, total * LEVEL_ROW_WIDE + BLOCK)
        _need(len(raw) >= total * LEVEL_ROW_MIN, "truncated route region table")
        self.rows: Dict[RegionKey, Region] = {}
        cursor = 0
        for level in levels:
            for ordinal in range(self.counts[level]):
                _need(cursor + LEVEL_ROW_MIN <= len(raw), "truncated route region row")
                north, south, west, east = (_angle(raw, cursor + j) for j in (0, 3, 6, 9))
                parent, child, children, dsa, blocks = unpack_from(">3HIH", raw, cursor + 12)
                cursor += LEVEL_ROW_MIN
                if child == 0xFFFF and children:
                    _need(cursor + 4 <= len(raw), "truncated wide route region row")
                    finer, first = unpack_from(">HH", raw, cursor)
                    cursor += 4
                    _need(finer == levels[levels.index(level) + 1],
                          "a wide route row names another finer level")
                    child = first
                if level == -32:
                    _need(dsa == MISSING and not blocks and child == 0,
                          "the dummy route region has a frame")
                    continue
                frame = _dsa(dsa)
                _need(blocks and frame % BLOCK == 0, f"invalid frame address for {level}/{ordinal}")
                _need(frame >= start + cursor, f"route region {level}/{ordinal} overlaps its table")
                self.rows[level, ordinal] = Region(parent, child, children, frame,
                                                   blocks * BLOCK, (west, south, east, north))
        length = -cursor % BLOCK + cursor
        _need(length // BLOCK & 0xFFFF == table_blocks and length // BLOCK >> 16 <= 1,
              "the route table length disagrees with its 16-bit block count")
        _need(start + length <= size, "the route region table lies outside its target")
        self.table = (start, length)
        self.total = total

    def region(self, key: RegionKey) -> Region:
        try:
            return self.rows[key]
        except KeyError:
            raise RecordFormatError(f"unknown route region {key[0]}/{key[1]}") from None

    def frame(self, key: RegionKey) -> bytes:
        """Return the allocated span of one region's distribution frame."""
        region = self.region(key)
        data = self.read(region.address, region.length)
        _need(len(data) == region.length, f"route frame {key} is truncated")
        return data

    def containing(self, bounds: Tuple[float, float, float, float],
                   level: int) -> list[RegionKey]:
        """Return the regions at one level whose axis-aligned box holds a box.

        ``bounds`` is ``west, south, east, north`` in the table's angular
        units, and a region holds it when its own bounds enclose it.
        """
        west, south, east, north = bounds
        return [key for key, row in self.rows.items()
                if key[0] == level and row.bounds[0] <= west and row.bounds[2] >= east
                and row.bounds[1] <= south and row.bounds[3] >= north]
