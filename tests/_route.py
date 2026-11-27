# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Hand-assembled route frames and route targets for the tests.

These builders pack bytes field by field from the documented layout
instead of going through the package's own writer, so a decode test is
measured against an independent construction and not against the encoder
it is meant to check.  Every number below is invented: the graphs, the
link numbers, the bounds and the addresses do not come from any medium.
"""

from __future__ import annotations

from struct import pack
from typing import Dict, Sequence, Tuple

from melco_nav_kiwi.common.route_region import FRAME_NAMES

BLOCK = 32
HEADER_WORDS = 46
SLOTS = FRAME_NAMES
LEVEL_ROW = 18


def angle(value: int) -> bytes:
    """Three-byte sign-magnitude angle."""
    return ((0x800000 | -value) if value < 0 else value).to_bytes(3, "big")


def dsa(offset: int) -> int:
    """The address word that names one logical offset."""
    sector, within = divmod(offset, 2048)
    return sector << 8 | within // BLOCK


def node_word(degree: int, offset_words: int, *, boundary: bool = False,
              upper: int = 0, compound: bool = False) -> bytes:
    """A node record's first word."""
    flags = (offset_words & 0x3FFFF) | (degree - 1 & 0xF) << 21
    flags |= 0x02000000 if boundary else 0
    flags |= (upper & 7) << 27
    flags |= 0x04000000 if compound else 0
    return pack(">IH", flags, 0)


def link_row(target: int, cost: int, *, reverse: bool = False, bearing: int = 0,
             region: int | None = None) -> bytes:
    """One directed row, 8 bytes when it names an adjacent region."""
    direction = (0x2000 if reverse else 0) | bearing & 0x1FF
    row = pack(">3H", target, cost, direction)
    return row + pack(">H", region) if region is not None else row


def graph(*, nodes: int = 5, boundary_nodes: int = 0, untimed: int = 2,
          grid_rows: int = 2, grid_columns: int = 2, gap: int = 20,
          retained: Sequence[str] = ("extension_2",), fill: int = 8,
          coordinates: bool = True, ordinal: int = 12) -> bytes:
    """Return one stock-shaped frame whose records balance.

    The graph is a chain with a reciprocal pair per edge, so it has
    ``2 * (nodes - 1)`` directed rows and as many cost records, one per
    row, each naming the row's own owner as its endpoint.  The trailing
    ``untimed`` records form the untimed group.  ``boundary_nodes`` leading
    nodes carry 8-byte rows, ``gap`` is the zero fill before the extension
    subframe and ``fill`` the zero tail inside the allocation.
    """
    links = bytearray()
    records = bytearray()
    edges = []
    for i in range(nodes):
        targets = [j for j in (i - 1, i + 1) if 0 <= j < nodes]
        boundary = i < boundary_nodes
        at = len(links)
        for target in targets:
            edges.append((i, target))
            links += link_row(target, len(edges) - 1, reverse=target < i,
                              bearing=(i * 37) & 0x1FF,
                              region=(100 + i) if boundary else None)
        if boundary:
            links += pack(">H", 0x1234)
        records += node_word(len(targets), at // 2, boundary=boundary)
    directed = len(edges)
    node_frame = pack(">4H", 9, nodes, directed, 1)
    node_frame += pack(">5H", nodes, min(boundary_nodes, nodes), directed, 0xFC30, 7)
    node_frame += bytes(records)

    timed = directed - min(untimed, directed)
    cost_frame = pack(">3H", 3, timed, directed - timed)
    for i, (owner, _) in enumerate(edges):
        cost_frame += pack(">I5H", 1000 + i, 0, 0x2000, 0xE812, 250 + i, owner)
        if i < timed:
            cost_frame += pack(">H", 150 + i)

    latitude, longitude = 2880, 4320
    origins = [(700000 + r * latitude, -3500000 + c * longitude)
               for r in range(grid_rows) for c in range(grid_columns)]
    coordinate = bytearray()
    if coordinates:
        coordinate = bytearray(pack(">H", 9) + angle(latitude) + angle(longitude)
                               + bytes((grid_rows, grid_columns)))
        size = 6 * len(origins)
        coordinate += pack(">4H", 9, size // 2, 9 + size // 2, 2 * nodes)
        for south, west in origins:
            coordinate += angle(south) + angle(west)
        for i in range(nodes):
            coordinate += pack(">I", i % len(origins) << 24 | 11 * i << 12 | 13 * i)
    parts: Dict[str, bytes] = {
        "nodes": node_frame, "links": bytes(links), "costs": cost_frame,
        "coordinates": bytes(coordinate),
    }
    if "extension_2" in retained:
        parts["extension_2"] = bytes(range(0x40, 0x40 + 24))
    if "extension_1" in retained:
        parts["extension_1"] = bytes(range(8))
    if "upper_nodes" in retained:
        # a header and two six-byte rows, in the layout the specification gives
        parts["upper_nodes"] = pack(">HH", 2, 0) + bytes(range(0x20, 0x2C))
    if "upper_links" in retained:
        parts["upper_links"] = bytes(range(0x30, 0x38))
    if "traffic" in retained:
        parts["traffic"] = pack(">HH", 0x0118, 4) + bytes(8)
    body, table = bytearray(), bytearray()
    at = 2 * HEADER_WORDS
    for name in SLOTS:
        data = parts.get(name)
        if not data:
            table += pack(">IH", 0xFFFFFFFF, 0)
            continue
        if name == "extension_2" and at > 2 * HEADER_WORDS:
            at += gap
            body += bytes(gap)
        table += pack(">IH", at // 2, len(data) // 2)
        body += data
        at += len(data)
    frame = pack(">HH", HEADER_WORDS, ordinal) + pack(">I", 0) + bytes(table) + bytes(body)
    return frame + bytes(-(len(frame) + fill) % BLOCK + fill)


def route_file(count: int, frame: bytes, *,
               bounds: Tuple[int, int, int, int] = (-3500000, 690000, -3400000, 700000)
               ) -> bytes:
    """Return a synthetic route target with ``count`` level-1 rows.

    One frame at the end of the table answers every row, which keeps the
    builder small while still exercising the table walk, the wide count
    form and the 16-bit table block count.  ``bounds`` is the box every
    row declares, ``west, south, east, north`` in angular units, so a
    fixture can put its region over the area its network occupies.
    """
    rows = bytearray(b"\xff" * 12 + pack(">3HIH", 0xFFFF, 0, 0, 0xFFFFFFFF, 0))
    for ordinal in range(count):
        west, south, east, north = bounds
        rows += angle(north) + angle(south) + angle(west) + angle(east)
        rows += pack(">3HIH", 0, 0, 0, 0, 1)
    table_length = -len(rows) % BLOCK + len(rows)
    rows += bytes(table_length - len(rows))
    table_at = 160
    frames_at = table_at + table_length
    for ordinal in range(count):
        start = 24 * (ordinal + 1)
        rows[start + 12:start + 24] = pack(">3HIH", 0, 0, 0, dsa(frames_at), len(frame) // BLOCK)
    wide = count > 0xFFFF
    levels = 2
    header_length = 50 + levels * LEVEL_ROW + (4 if wide else 0)
    header = pack(">HBBIIH", header_length // 2, 0, 0, count + 1, dsa(table_at),
                  table_length // BLOCK & 0xFFFF)
    header += bytes(12) + pack(">I", 0xFFFFFFFF) + pack(">H", 0) + bytes(12) + pack(">H", 0)
    header += pack(">BBH", levels, 1, 9)
    header += pack(">9H", 0x8000, 1, 12, 0, 0, 0, 0, 0, 0)
    header += pack(">9H", 0x0495, 0xFFFF if wide else count, 12, 3, 3, 7, 1, 2, 0x8000)
    if wide:
        header += pack(">I", count)
    return header.ljust(table_at, b"\0") + bytes(rows) + frame
