# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Generated media for the OSM to routed MMM+ installation-pair test.

The fixture is one complete two-disc MMM+ installation set carrying the
three installed files the routed writer touches: an ordinary route target
(``REGION.KWI``) with one level-1 region to replace and one neighbouring
level-1 region that holds a boundary row into it, a level-zero parcel index
(``PAR_MNG.ME``) naming exactly two display slots that share a seam, and the
parcel file (``0.2``) those two slots live in.

Every byte is generated: the angular grid, the node positions, the link ids
and the region bounds are invented.  Nodes, rows, costs and coordinates are
packed field by field from the documented layout rather than by the
package's authoring writers, so the build under test is measured against an
independent construction and not against the encoder it re-authors; only the
47-word distribution header of a template is written by ``pack_frame``, which
keeps each template inside the allocation its region row declares.

The angular unit is 1/28800 degree, as the package documents.  Both parcels
are 1440 units wide, which makes one display LSB 1.36 m and keeps the
display grid and the index grid within five metres of each other over a
whole parcel - comfortably inside the 30 m the route validator tolerates.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import _fixtures

from melco_nav_kiwi.common.parcel import Pid
from melco_nav_kiwi.common.route_author import pack_frame

ANGLE_UNITS = 28_800
PARCEL_SPAN = 4096
BLOCK = 32

ROUTE_TARGET = "REGION.KWI"
INDEX_TARGET = "PAR_MNG.ME"
PARCEL_TARGET = "0.2"
ROAD_TYPE = 4
CHAIN_CLASS = 2
DISPLAY_SCALE = 0xF000

CELL = 1440
"""Width and height of one level-zero parcel cell, in angular units."""

REGION = (1, 0)
PEER = (1, 1)
REGION_BLOCK = 512
"""Allocation of the replaced level-1 region; the six-link frame needs 370."""
PEER_BLOCK = 320
"""Allocation of the neighbouring region; its stock frame needs 262."""
SLOT_BYTES = 1024
"""Allocation of one display parcel slot, which the writer must fit in."""

# -- the road network --------------------------------------------------

NODES = (
    (1, 10, 700),
    (2, 400, 700),
    (3, CELL, 700),
    (4, 900, 1200),
    (5, 1800, 800),
    (6, 2500, 1100),
)
"""``(osm id, east, north)`` in angular units; node 3 sits on the seam."""

WAYS = (
    (10, 1, 2),
    (11, 2, 3),
    (12, 2, 4),
    (13, 4, 3),
    (14, 3, 5),
    (15, 5, 6),
)
"""``(osm id, from node, to node)``; way 11 is the short arm, 12+13 the long."""

SHORTEST = (10, 11, 14, 15)
"""The ways of the cheapest route between the two dead ends."""

DETOUR = (10, 12, 13, 14, 15)
"""The ways the detour pair carries once way 11 is gone."""

OFF_ROUTE = 13
"""A way on the long arm, which the cheapest route never uses."""

DROPPED = 11
"""The way the automatic detour removes: the highest one a route survives."""

DEAD_ENDS = (1, 6)
"""The two nodes of degree one the route is walked between."""

SEAM_JUNCTIONS = 1
"""Junctions the authored network closes across the parcel seam."""


def osm_document() -> str:
    """Return the input network as one OSM XML document."""
    nodes = "".join(
        '  <node id="%d" lat="%.8f" lon="%.8f"/>\n'
        % (name, north / ANGLE_UNITS, east / ANGLE_UNITS)
        for name, east, north in NODES
    )
    ways = "".join(
        '  <way id="%d"><nd ref="%d"/><nd ref="%d"/>'
        '<tag k="highway" v="primary"/></way>\n' % (way, first, second)
        for way, first, second in WAYS
    )
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6">\n'
            + nodes + ways + "</osm>\n")


# -- field helpers -----------------------------------------------------


def angle(value: int) -> bytes:
    """Three-byte sign-magnitude angle."""
    return ((0x800000 | -value) if value < 0 else value).to_bytes(3, "big")


def address(offset: int) -> int:
    """The DSA word that names one logical offset."""
    sector, within = divmod(offset, 2048)
    return sector << 8 | within // BLOCK


def node_word(degree: int, offset_words: int, *, boundary: bool = False) -> bytes:
    """One node record: stored degree, link-block offset and flags."""
    flags = (offset_words & 0x3FFFF) | ((degree - 1) & 0xF) << 21
    return struct.pack(">IH", flags | (0x02000000 if boundary else 0), 0)


def link_row(target: int, cost: int, *, reverse: bool = False,
             region: int | None = None) -> bytes:
    """One directed row, eight bytes when it names an adjacent region."""
    direction = (0x2000 if reverse else 0) | 0x1E00
    row = struct.pack(">3H", target | 0x4000, cost, direction)
    return row + struct.pack(">H", region) if region is not None else row


def cost_row(number: int, node: int, metres: int) -> bytes:
    """One timed cost record open both ways, naming its owner node.

    A routed display chain carries no direction of its own, so every link a
    parcel draws has to be open both ways for the validator to agree with it.
    """
    return struct.pack(">I6H", number, 0, 0x0800, 0x6A14, metres, node, metres)


def _samples(positions: Sequence[tuple[int, int]], grid) -> bytes:
    """Return one four-byte sample per position, in the first grid row it fits."""
    width_lat, width_lon, origins = grid
    samples = bytearray()
    for east, north in positions:
        for row, (south, west) in enumerate(origins):
            x = round((east - west) * PARCEL_SPAN / width_lon)
            y = round((north - south) * PARCEL_SPAN / width_lat)
            if 0 <= x < PARCEL_SPAN and 0 <= y < PARCEL_SPAN:
                samples += struct.pack(">I", (row << 24) | (x << 12) | y)
                break
        else:
            raise ValueError("position %r lies outside every grid row" % ((east, north),))
    return bytes(samples)


def _coordinates(grid, positions: Sequence[tuple[int, int]]) -> bytes:
    """Return one coordinates subframe: header, grid rows and node samples."""
    width_lat, width_lon, origins = grid
    rows = 1
    columns = len(origins)
    size = 6 * rows * columns
    data = struct.pack(">H", 9) + angle(width_lat) + angle(width_lon)
    data += bytes((rows, columns))
    data += struct.pack(">4H", 9, size // 2, (18 + size) // 2,
                        (4 * len(positions)) // 2)
    for south, west in origins:
        data += angle(south) + angle(west)
    return data + _samples(positions, grid)


def region_frame(ordinal: int, allocation: int, *, grid,
                 nodes: Sequence[tuple[bool, Sequence[bytes]]],
                 costs: Sequence[bytes],
                 positions: Sequence[tuple[int, int]]) -> bytes:
    """One stock-shaped region frame inside an allocation of its own.

    ``nodes`` holds one ``(boundary, [row, ...])`` pair per node in node
    order and ``costs`` the encoded cost records, one per directed row.
    """
    links = bytearray()
    records = bytearray()
    for boundary, rows in nodes:
        records += node_word(len(rows), len(links) // 2, boundary=boundary)
        links += b"".join(rows)
    directed = sum(len(rows) for _, rows in nodes)
    node_frame = struct.pack(">4H", 9, len(nodes), directed, 1)
    node_frame += struct.pack(">5H", len(nodes), 0, directed, 0xFC30, 7)
    node_frame += bytes(records)
    cost_frame = struct.pack(">3H", 3, len(costs), 0) + b"".join(costs)
    allocation = bytearray(allocation)
    struct.pack_into(">HH", allocation, 0, 47, ordinal)
    return pack_frame(bytes(allocation), {
        "nodes": node_frame, "links": bytes(links), "costs": cost_frame,
        "coordinates": _coordinates(grid, positions),
    })


def replaced_frame() -> bytes:
    """The level-1 region the build replaces: a three-node stock chain."""
    grid = (2880, 2880, ((0, 0),))
    positions = ((NODES[0][1], NODES[0][2]), (NODES[1][1], NODES[1][2]),
                 (NODES[2][1], NODES[2][2]))
    nodes = (
        (False, (link_row(1, 0),)),
        (False, (link_row(0, 1), link_row(2, 2))),
        (False, (link_row(1, 3),)),
    )
    costs = (
        cost_row(900001, 0, 39), cost_row(900001, 1, 39),
        cost_row(900002, 1, 52), cost_row(900002, 2, 52),
    )
    return region_frame(REGION[1], REGION_BLOCK, grid=grid, nodes=nodes,
                        costs=costs, positions=positions)


def peer_frame() -> bytes:
    """The neighbouring region: node 0 keeps one row into the region above.

    Node 0 carries two rows, one local and one eight-byte boundary row whose
    region word names the replaced region, so the boundary repair has a row
    to remove.  Its target ordinal exists in the stock frame of that region.
    """
    grid = (2880, 2880, ((0, 0),))
    positions = ((CELL, 100), (CELL + 20, 100), (CELL + 60, 160))
    nodes = (
        (True, (link_row(1, 0, region=PEER[1]), link_row(1, 1, region=REGION[1]))),
        (False, (link_row(0, 2),)),
        (False, (link_row(1, 3),)),
    )
    costs = (
        cost_row(910001, 0, 5), cost_row(910002, 0, 7),
        cost_row(910003, 1, 5), cost_row(910004, 2, 9),
    )
    return region_frame(PEER[1], PEER_BLOCK, grid=grid, nodes=nodes,
                        costs=costs, positions=positions)


def route_target() -> bytes:
    """Return one ordinary route target holding both level-1 regions.

    Two levels are enough: the dummy level above, then the level-1 regions
    the build reads, in ordinal order and in increasing address order.
    """
    regions = [(REGION, (0, 0, 2 * CELL, CELL), replaced_frame()),
               (PEER, (2 * CELL, 0, 4 * CELL, CELL), peer_frame())]
    table_at = 128
    total = 1 + len(regions)
    table_length = -(-total * 24 // BLOCK) * BLOCK
    cursor = table_at + table_length
    header = struct.pack(">HBBIIH", (50 + 2 * 18) // 2, 0, 0, total,
                         address(table_at), table_length // BLOCK)
    header += bytes(12) + struct.pack(">I", 0xFFFFFFFF) + bytes(16)
    header += struct.pack(">BBH", 2, 0, 9)
    header += struct.pack(">9H", 0x8000, 1, 12, 0, 0, 0, 0, 0, 0)
    header += struct.pack(">9H", 0x0495, len(regions), 12, 3, 3, 7, 1, 2, 0)
    rows = bytearray(angle(0) * 4 + struct.pack(">3HIH", 0, 0, 0, 0xFFFFFFFF, 0))
    frames = bytearray()
    for key, bounds, frame in regions:
        west, south, east, north = bounds
        rows += angle(north) + angle(south) + angle(west) + angle(east)
        rows += struct.pack(">3HIH", 0, 0, 0, address(cursor), len(frame) // BLOCK)
        frames += frame
        cursor += len(frame)
    return (bytes(header).ljust(table_at, b"\0") + bytes(rows).ljust(table_length, b"\0")
            + bytes(frames))


# -- display parcels ---------------------------------------------------


def _template_chain(chain_at: int) -> bytes:
    """One two-node link chain with no interpolation, as a parcel carries it."""
    shape = struct.pack(">HHH", 0, 100, 100) + struct.pack(">HHH", 0, 1000, 1000)
    additional_at = chain_at + 16 + len(shape) + 2 * 10
    size = 16 + len(shape) + 2 * 10 + 2 * 2
    header = struct.pack(">IHHHHHH", ((size // 2) << 16) | 8, 2, len(shape) // 2,
                         2, 0, 0, ROAD_TYPE << 12)
    records = struct.pack(">IHH", 0x41FFFFFF, 0, additional_at // 2) + bytes(2)
    records += struct.pack(">IHH", 0x81FFFFFF, 0, (additional_at + 2) // 2) + bytes(2)
    additional = struct.pack(">HH", (chain_at + 16) // 2, (chain_at + 22) // 2)
    return header + shape + records + additional


def parcel_slot(column: int, *, region_ordinal: int, allocation: int = SLOT_BYTES) -> bytes:
    """One routed display slot: header, route-region row and road frame.

    The header keeps one route-region row naming ``region_ordinal`` and the
    road frame record; the road frame declares ``CHAIN_CLASS + 1`` display
    classes and puts one wide-scale chain in the class the routed writer
    authors, which is what a routed template looks like.
    """
    classes = CHAIN_CLASS + 1
    header = bytearray(64)
    struct.pack_into(">H", header, 0, len(header) // 2)
    header[2:6] = Pid.from_degrees(0.0).to_bytes()
    header[6:10] = Pid.from_degrees(column * CELL / ANGLE_UNITS).to_bytes()
    struct.pack_into(">H", header, 12, 0xC000)
    struct.pack_into(">HH", header, 20, 136, 136)
    struct.pack_into(">H", header, 34, 1)
    struct.pack_into(">HH", header, 36, 0, region_ordinal)
    road = bytearray(struct.pack(">HHBBH", (8 + 4 * classes) // 2, 0, classes, 0, 0))
    for _ in range(CHAIN_CLASS):
        road += struct.pack(">HH", 0xFFFF, 0)
    block_at = 8 + 4 * classes
    road += struct.pack(">HH", block_at // 2, 1)
    road += struct.pack(">H", DISPLAY_SCALE)
    road += _template_chain(block_at + 2)
    struct.pack_into(">IH", header, 40, len(header) // 2, len(road) // 2)
    slot = bytes(header) + bytes(road)
    if len(slot) > allocation:
        raise AssertionError("the parcel template outgrew its slot")
    return slot.ljust(allocation, b"\0")


def parcel_index(slots: Sequence[tuple[int, int]]) -> bytes:
    """One level-zero parcel index naming ``(offset, size)`` slots, in order."""
    stride = 114
    sets_at = 30 + stride
    tables_at = sets_at + 10
    header_size = -(-tables_at // BLOCK) * BLOCK
    info_at = header_size
    span = -(-(4 + 28 * len(slots)) // BLOCK) * BLOCK
    data = bytearray(info_at + span)
    struct.pack_into(">H", data, 0, header_size // 2)
    data[8:11] = angle(CELL)
    data[11:14] = angle(0)
    data[14:17] = angle(0)
    data[17:20] = angle(2 * CELL)
    struct.pack_into(">HH", data, 26, 1, 1)
    struct.pack_into(">H", data, 30, 0)
    struct.pack_into(">H", data, 30 + 36, sets_at // 2)
    data[30 + 28:30 + 30] = bytes((0, len(slots) - 1))
    struct.pack_into(">HII", data, sets_at, 0, tables_at // 2, 3)
    struct.pack_into(">IH", data, tables_at, address(info_at), span // BLOCK)
    struct.pack_into(">HH", data, info_at, 0x0064, 28 // 2)
    for index, (offset, size) in enumerate(slots):
        at = info_at + 4 + 28 * index
        struct.pack_into(">IH", data, at + 2, address(offset), size // BLOCK)
        data[at + 8:at + 12] = PARCEL_TARGET.encode("ascii") + b"\0"
        struct.pack_into(">H", data, at + 20, size // BLOCK)
    return bytes(data)


# -- the installation set ----------------------------------------------


@dataclass(frozen=True)
class Pair:
    """One generated installation set and the two parcels it carries."""

    first: Path
    second: Path
    route: bytes
    index: bytes
    parcels: bytes


def _volumes(name: str, data: bytes) -> list[tuple[str, bytes]]:
    """Split one installed file into two volumes, one for each disc."""
    cut = -(-len(data) // 2 // BLOCK) * BLOCK
    return [("%s.000" % name, data[:cut]), ("%s.001" % name, data[cut:])]


def install_pair(directory: Path) -> Pair:
    """Write the two discs of the routed installation set into ``directory``."""
    route = route_target()
    parcels = (parcel_slot(0, region_ordinal=REGION[1])
               + parcel_slot(1, region_ordinal=REGION[1]))
    index = parcel_index([(0, SLOT_BYTES), (SLOT_BYTES, SLOT_BYTES)])
    targets = [
        (ROUTE_TARGET, ROUTE_TARGET, _volumes("REGION", route)),
        (INDEX_TARGET, INDEX_TARGET, _volumes("INDEX", index)),
        (PARCEL_TARGET, PARCEL_TARGET, _volumes("PARCEL", parcels)),
    ]
    paths = []
    for ordinal in (1, 2):
        path = Path(directory, "disc%d.iso" % ordinal)
        carried = [volume for _name, _source, volumes in targets
                   for volume, _data in volumes
                   if volume.endswith(".%03d" % (ordinal - 1))]
        _fixtures.install_image(path, targets=targets, carried=carried,
                                current=ordinal, volume_id="KIWI_ROUTED_%d" % ordinal)
        paths.append(path)
    return Pair(paths[0], paths[1], route, index, parcels)
