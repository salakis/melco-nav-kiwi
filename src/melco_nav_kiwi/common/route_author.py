# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Author one complete MMM+ route region from a road network.

A level-1 region is replaced rather than extended.  The frame is rebuilt
from the authored nodes, one directed row per direction and one cost
record per link; every other subframe of the template frame is dropped,
because the tables it carries still describe the stock graph.  The region
keeps the template's allocation, so the region table, the region bounds,
the install manifest and both file sizes stay as they were.

The layout is the ordinary 47-word MMM+ distribution frame: a 94-byte
header with fourteen six-byte subframe entries, then the subframes in
table order.  ``docs/spec/mmm-plus-hdd/routing.md`` documents every field
this module writes and marks the ones whose role is still unknown.

The writer is verified against a region a CU-P2006 unit accepted: fed the
same network in the same node order it reproduces that frame byte for
byte, which is what ``tests/test_route_author.py`` measures.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Dict, Sequence, Tuple

from .errors import RecordFormatError, UnsupportedRecord
from .route_connector import FRAME_NAMES, metres_between, region_payloads
from .route_region import RegionKey, decode_route_frame

BLOCK = 32
HEADER_BYTES = 94
RANK_HEADER_BYTES = 18
RANK_WORDS = 5
NODE_RECORD_BYTES = 6
LINK_ROW_BYTES = 6
COST_HEADER_BYTES = 6
COST_RECORD_BYTES = 16
GRID_PREFIX_BYTES = 18
FRAME_COUNT = len(FRAME_NAMES)
NODES, LINKS, COSTS, COORDINATES = 0, 1, 2, 7
GRAPH_FRAMES = (NODES, LINKS, COSTS, COORDINATES)
MAX_NODE = 0x1FFF
MAX_DEGREE = 15
MAX_METRES = 0xFFFF
ROUTED_ROAD_TYPE = 4
"""The one display and route class whose encoding a unit has accepted."""

ACCESS_BASE = 0x2A14
"""Cost attribute bits shared by every authored record, from the verified frame.

The forward and reverse bits are cleared from it to close a direction, so
a reverse-only link carries ``0x6A14`` - the word the verified one-way
control ended up with.
"""

ACCESS_FORWARD = 0x8000
ACCESS_REVERSE = 0x4000
TARGET_FLAG = 0x4000
"""Target-word flag carried by every authored row; its role is unknown."""

DIRECTION_BASE = 0x1E00
"""Direction-word bits shared by every authored row; their role is unknown."""

DIRECTIONS = ("both", "forward", "reverse")


@dataclass(frozen=True)
class RoutedLink:
    """One authored road link.

    ``ends`` names the two nodes in the order the display shape runs,
    ``direction`` says which way round the route graph may be travelled
    (``forward`` follows that order, ``reverse`` against it) and ``number``
    is the cost record's link id, which the display chain repeats.
    """

    name: str
    ends: Tuple[str, str]
    points: Tuple[Tuple[float, float], ...]
    road_type: int
    direction: str = "both"
    number: int = 0


@dataclass(frozen=True)
class AuthoredRegion:
    """One replacement region frame and the network it carries."""

    frame: bytes
    nodes: Tuple[str, ...]
    positions: Tuple[Tuple[float, float], ...]
    links: Tuple[Dict[str, object], ...]

    def ordinal(self, name: str) -> int:
        """Return the node ordinal of one node name."""
        try:
            return self.nodes.index(name)
        except ValueError:
            raise RecordFormatError("unknown route node %r" % (name,)) from None


def _order(names: Sequence[str]) -> list[str]:
    """Return node names in the documented order: numeric ids ascending."""
    unique: list[str] = []
    for name in names:
        if name not in unique:
            unique.append(name)
    if all(name.isdigit() for name in unique):
        return sorted(unique, key=int)
    return sorted(unique)


def _bearing(points: Tuple[Tuple[float, float], ...], reverse: bool) -> int:
    """Return the whole-degree bearing of one end of a link, as stored."""
    from math import atan2, cos, degrees, radians

    (x, y), (a, b) = (points[-1], points[-2]) if reverse else (points[0], points[1])
    dx = (a - x) * cos(radians((y + b) / 2))
    return round(degrees(atan2(dx, b - y))) % 360


def _metres(points: Sequence[Tuple[float, float]]) -> int:
    """Return the link length the cost record carries, in whole metres."""
    total = sum(metres_between(a, b) for a, b in zip(points, points[1:]))
    return max(1, min(MAX_METRES, round(total)))


def _access(direction: str) -> int:
    """Return the cost attribute word for one permitted direction pair."""
    if direction not in DIRECTIONS:
        raise RecordFormatError("unknown link direction %r" % (direction,))
    bits = {"both": ACCESS_FORWARD | ACCESS_REVERSE,
            "forward": ACCESS_FORWARD,
            "reverse": ACCESS_REVERSE}[direction]
    return ACCESS_BASE | bits


def _check(links: Sequence[RoutedLink]) -> None:
    """Reject a network this writer cannot encode."""
    if not links:
        raise RecordFormatError("the route region needs at least one link")
    for link in links:
        if link.road_type != ROUTED_ROAD_TYPE:
            raise UnsupportedRecord(
                "road type %d has no verified routed encoding; only type %d does"
                % (link.road_type, ROUTED_ROAD_TYPE))
        if len(link.points) < 2:
            raise RecordFormatError("link %r needs two positions" % (link.name,))
        if link.ends[0] == link.ends[1]:
            raise RecordFormatError("link %r joins a node to itself" % (link.name,))
        if link.direction not in DIRECTIONS:
            raise RecordFormatError("link %r has an unknown direction" % (link.name,))
    numbers = [link.number for link in links]
    if any(number <= 0 for number in numbers):
        raise RecordFormatError("every link needs a positive link id")
    if len(set(numbers)) != len(numbers):
        raise RecordFormatError("two links share one link id")


def _grids(coordinates: bytes) -> list[Tuple[int, int]]:
    """Return the template's coordinate grid origins as ``(west, south)`` units.

    One unit is 1/28800 degree, the angular unit the frame stores.
    """
    if len(coordinates) < GRID_PREFIX_BYTES or coordinates[0] != 0 or coordinates[1] != 9:
        raise UnsupportedRecord("the template route frame lacks a coordinate header")
    grids, grid_size, table, size = (2 * n for n in struct.unpack_from(">4H", coordinates, 10))
    if table != grids + grid_size or grids < GRID_PREFIX_BYTES or grid_size % 6:
        raise RecordFormatError("the template coordinate frame is inconsistent")
    origins = []
    for at in range(grids, grids + grid_size, 6):
        south = int.from_bytes(coordinates[at:at + 3], "big")
        west = int.from_bytes(coordinates[at + 3:at + 6], "big")
        if south & 0x800000:
            south = -(south & 0x7FFFFF)
        if west & 0x800000:
            west = -(west & 0x7FFFFF)
        origins.append((west, south))
    if not origins:
        raise UnsupportedRecord("the template coordinate frame has no grid row")
    if not 0 < size < len(coordinates):
        raise RecordFormatError("the template coordinate frame has no sample space")
    return origins


def _coordinate(value: float, origin: int, width: int) -> int:
    """Return one 12-bit fraction of a grid row."""
    return round((value - origin / 28800.0) * 4096 / (width / 28800.0))


def _positions(coordinates: bytes, positions: Sequence[Tuple[float, float]]) -> bytes:
    """Return a coordinates subframe for the authored node positions."""
    width_lat = int.from_bytes(coordinates[2:5], "big")
    width_lon = int.from_bytes(coordinates[5:8], "big")
    origins = _grids(coordinates)
    prefix = 18 + 2 * struct.unpack_from(">H", coordinates, 12)[0]
    samples = bytearray()
    for longitude, latitude in positions:
        for row, (west, south) in enumerate(origins):
            x = _coordinate(longitude, west, width_lon)
            y = _coordinate(latitude, south, width_lat)
            if 0 <= x < 4096 and 0 <= y < 4096:
                samples += struct.pack(">I", (row << 24) | (x << 12) | y)
                break
        else:
            raise UnsupportedRecord(
                "a node position lies outside every template coordinate grid row")
    header = bytearray(coordinates[:prefix])
    struct.pack_into(">H", header, 16, 2 * len(positions))
    return bytes(header) + bytes(samples)


def _frames(links: Sequence[RoutedLink], nodes: Sequence[str]) -> tuple[bytes, bytes, bytes]:
    """Return the nodes, links and costs subframes of one network."""
    index = {name: ordinal for ordinal, name in enumerate(nodes)}
    rows: Dict[str, list[Tuple[int, int, bool]]] = {name: [] for name in nodes}
    costs = bytearray()
    for ordinal, link in enumerate(links):
        first, second = link.ends
        rows[first].append((index[second], ordinal, False))
        rows[second].append((index[first], ordinal, True))
        costs += struct.pack(">I6H", link.number, 0, 0x0800,
                             _access(link.direction), _metres(link.points),
                             index[first], _metres(link.points))
    node_frame = bytearray()
    link_frame = bytearray()
    for name in nodes:
        group = rows[name]
        if len(group) > MAX_DEGREE:
            raise UnsupportedRecord("route node %r exceeds fifteen links" % (name,))
        node_frame += struct.pack(">IH", ((len(group) - 1) << 21) | (len(link_frame) // 2), 0)
        for neighbour, ordinal, reverse in group:
            direction = (0x2000 if reverse else 0) | DIRECTION_BASE | _bearing(
                links[ordinal].points, reverse)
            link_frame += struct.pack(">3H", neighbour | TARGET_FLAG, ordinal, direction)
    rank = struct.pack(">5H", len(nodes), 0, 2 * len(links), 0xFC30, 7)
    nodes_frame = struct.pack(">4H", RANK_HEADER_BYTES // 2, len(nodes),
                              2 * len(links), 1) + rank + bytes(node_frame)
    costs_frame = struct.pack(">3H", COST_HEADER_BYTES // 2, len(links), 0) + bytes(costs)
    return nodes_frame, bytes(link_frame), costs_frame


def pack_frame(original: bytes, frames: dict[str, bytes]) -> bytes:
    """Return one region frame rebuilt around its replacement subframes.

    ``frames`` names the subframes to keep and is read in table order; every
    subframe it does not name is cleared.  The result keeps ``len(original)``,
    so a repaired frame never moves the region that follows it, and the slack
    past the last subframe is zero-filled the way the stock frames are.
    """
    if len(original) < HEADER_BYTES:
        raise RecordFormatError("the frame to pack is shorter than its header")
    header = bytearray(original[:HEADER_BYTES])
    if struct.unpack_from(">H", header, 0)[0] != 47:
        raise UnsupportedRecord("expected a 47-word route frame header")
    for entry in range(FRAME_COUNT):
        struct.pack_into(">IH", header, 8 + entry * 6, 0xFFFFFFFF, 0)
    body = bytearray()
    for entry, name in enumerate(FRAME_NAMES):
        value = frames.get(name)
        if not value:
            continue
        if len(value) % 2:
            raise RecordFormatError("a route subframe is not a whole word count")
        struct.pack_into(">IH", header, 8 + entry * 6,
                         (len(header) + len(body)) // 2, len(value) // 2)
        body += value
    frame = bytes(header) + bytes(body)
    if len(frame) > len(original):
        raise UnsupportedRecord(
            "the rebuilt region needs %d bytes of a %d byte allocation"
            % (len(frame), len(original)))
    return frame.ljust(len(original), b"\0")


def author_region(template: bytes, key: RegionKey,
                  links: Sequence[RoutedLink]) -> AuthoredRegion:
    """Return one replacement region frame the size of its template.

    ``template`` is the region the stock media carries, ``key`` its
    ``(level, ordinal)`` pair.  The frame keeps that allocation; it is
    zero-filled past the last subframe, as the stock frames are.
    """
    _check(links)
    decode_route_frame(template, key)
    payloads = region_payloads(template)
    positions = _positions_of(links)
    names = _order([name for link in links for name in link.ends])
    if len(names) > MAX_NODE:
        raise UnsupportedRecord("the authored region exceeds its node id space")
    coordinates = _positions(payloads["coordinates"], [positions[name] for name in names])
    nodes_frame, links_frame, costs_frame = _frames(links, names)
    frames = {FRAME_NAMES[entry]: value for entry, value in (
        (NODES, nodes_frame), (LINKS, links_frame), (COSTS, costs_frame),
        (COORDINATES, coordinates))}
    frame = pack_frame(template, frames)
    return AuthoredRegion(
        frame=frame,
        nodes=tuple(names),
        positions=tuple(positions[name] for name in names),
        links=tuple({"id": link.number, "from": link.ends[0], "to": link.ends[1],
                     "metres": _metres(link.points), "direction": link.direction}
                    for link in links),
    )


def _positions_of(links: Sequence[RoutedLink]) -> Dict[str, Tuple[float, float]]:
    """Return every node position the authored links name."""
    positions: Dict[str, Tuple[float, float]] = {}
    for link in links:
        for name, point in zip(link.ends, (link.points[0], link.points[-1])):
            if positions.setdefault(name, point) != point:
                raise RecordFormatError("node %r has inconsistent positions" % (name,))
    return positions
