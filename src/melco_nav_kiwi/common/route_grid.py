# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Route-region coordinate grids in the form CU-P2006 Navi reads.

A route frame's ``coordinates`` subframe stores each node as one 32-bit
sample ``[grid row index:8][x:12][y:12]`` inside a grid of cells declared by
its header: latitude and longitude cell widths (1/8 arc-second), a
``rows, columns`` byte pair and one ``(south, west)`` origin per cell
(docs/spec/common/routing.md, coordinate subframe; the full rules are in
docs/spec/common/routing.md, "How CU-P2006 Navi reads the grid").

The firmware does not use the stored widths or origins when it maps a point
into a region (0x72578, called by the nearby-link search 0x72D8C and by the
route-line conversion):

* the region **row bounds** of REGION.KWI's table are the frame,
* one local scale serves both axes, ``N = 8192 * lon_extent / 9600`` at level
  1 (read back from the guest: 0x29C8 + 1 = 12536 * 8192 / 9600), i.e. 4096
  local units per *standard cell*,
* a sample's local position is its cell index * 4096 plus its 12-bit
  fraction, and local units go back to degrees from a cell-aligned origin.

So a generated region must be ``k x k`` standard cells whose bounds sit on
multiples of the cell size, and its grid must declare exactly those cells.
Stock level-1 regions are 2 x 2 such cells (origins 43200 = 9 x 4800 and
1224000 = 510 x 2400 in the sampled Andorra region).  The level-2 cell
(19200 x 9600) is the stock level-2 grid width.  Stock levels 4 and 6 use
non-square 2 x 1 / 1 x 2 grids whose mapping was not traced, so this module
refuses them.
"""

from __future__ import annotations

import struct
from typing import List, Optional, Tuple

from .errors import RecordFormatError, UnsupportedRecord
from .route_author import pack_frame
from .route_region import RegionKey, _frames, decode_route_frame

Bounds = Tuple[int, int, int, int]
"""``(west, south, east, north)`` in 1/8 arc-second, as REGION.KWI rows store them."""

STANDARD_CELL = {1: (4800, 2400), 2: (19200, 9600)}
"""Standard cell ``(longitude, latitude)`` width per route level, 1/8 arc-second."""

LOCAL_UNITS = 4096
MAX_CELLS = 7
"""``N = cells * 4096`` is held in a signed 16-bit local coordinate."""

HEADER_BYTES = 18


def angle_bytes(value: int) -> bytes:
    """A 24-bit sign-magnitude angle, the form region rows and grid origins use."""
    if abs(value) > 0x7FFFFF:
        raise RecordFormatError("angle %d does not fit 23 bits" % value)
    return (abs(value) | (0x800000 if value < 0 else 0)).to_bytes(3, "big")


def _angle(data: bytes, at: int) -> int:
    value = int.from_bytes(data[at:at + 3], "big")
    return -(value & 0x7FFFFF) if value & 0x800000 else value


def standard_cell(level: int) -> Tuple[int, int]:
    try:
        return STANDARD_CELL[level]
    except KeyError:
        raise UnsupportedRecord("no traced standard route cell for level %d" % level) from None


def aligned_window(extent: Bounds, level: int, minimum: int = 2) -> Tuple[Bounds, int]:
    """Return the smallest cell-aligned ``k x k`` window holding ``extent`` and ``k``."""
    cell_lon, cell_lat = standard_cell(level)
    west, south, east, north = extent
    if east <= west or north <= south:
        raise RecordFormatError("empty route region extent %r" % (extent,))
    w0, s0 = west // cell_lon * cell_lon, south // cell_lat * cell_lat
    for k in range(minimum, MAX_CELLS + 1):
        if w0 + k * cell_lon >= east and s0 + k * cell_lat >= north:
            return (w0, s0, w0 + k * cell_lon, s0 + k * cell_lat), k
    raise UnsupportedRecord("extent %r needs more than %d x %d level-%d cells"
                            % (extent, MAX_CELLS, MAX_CELLS, level))


def grid_problems(frame: bytes, key: RegionKey, bounds: Bounds) -> List[str]:
    """Return every way the frame's coordinate grid departs from the Navi form."""
    problems = []
    level = key[0]
    try:
        cell_lon, cell_lat = standard_cell(level)
    except UnsupportedRecord as error:
        return [str(error)]
    west, south, east, north = bounds
    if west % cell_lon or south % cell_lat:
        problems.append("bounds %r are not on multiples of the %d x %d cell" % (bounds, cell_lon, cell_lat))
    if (east - west) % cell_lon or (north - south) % cell_lat:
        problems.append("bounds %r are not whole standard cells" % (bounds,))
    k_lon, k_lat = (east - west) // cell_lon, (north - south) // cell_lat
    if k_lon != k_lat:
        problems.append("bounds span %d x %d cells; Navi needs a square block" % (k_lon, k_lat))
    if not 1 <= k_lon <= MAX_CELLS:
        problems.append("bounds span %d cells per axis, outside 1..%d" % (k_lon, MAX_CELLS))
    data = _frames(frame, key).get("coordinates", b"")
    if not data:
        return problems
    lat_w, lon_w = (int.from_bytes(data[2:5], "big") & 0x7FFFFF,
                    int.from_bytes(data[5:8], "big") & 0x7FFFFF)
    rows, columns = data[8], data[9]
    if (lon_w, lat_w) != (cell_lon, cell_lat):
        problems.append("grid cells are %d x %d, not the standard %d x %d" % (lon_w, lat_w, cell_lon, cell_lat))
    if (columns, rows) != (k_lon, k_lat):
        problems.append("grid declares %d x %d cells, bounds hold %d x %d" % (columns, rows, k_lon, k_lat))
    grids = 2 * struct.unpack_from(">H", data, 10)[0]
    for r in range(rows):
        for c in range(columns):
            at = grids + 6 * (r * columns + c)
            origin = (_angle(data, at + 3), _angle(data, at))
            if origin != (west + c * lon_w, south + r * lat_w):
                problems.append("grid cell %d,%d origin %r is not %r"
                                % (r, c, origin, (west + c * lon_w, south + r * lat_w)))
                return problems
    return problems


def regrid(frame: bytes, key: RegionKey, bounds: Bounds, room: int = 0) -> bytes:
    """Return the frame with its coordinate grid laid over ``bounds`` in standard cells.

    Node positions are decoded from the current grid and re-encoded into the
    cell that holds them; the result is checked to stay within one grid step
    of the original positions.  ``room`` extra bytes may be used when the new
    grid header is larger than the old one.
    """
    cell_lon, cell_lat = standard_cell(key[0])
    west, south, east, north = bounds
    cells_x, cells_y = (east - west) // cell_lon, (north - south) // cell_lat
    if (east - west) % cell_lon or (north - south) % cell_lat or cells_x != cells_y:
        raise UnsupportedRecord("bounds %r are not a square block of standard cells" % (bounds,))
    frames = _frames(frame, key)
    old = frames.get("coordinates")
    if not old or len(old) < HEADER_BYTES:
        raise RecordFormatError("route frame %r has no coordinate subframe" % (key,))
    decoded = decode_route_frame(frame, key)
    header = bytearray(old[:HEADER_BYTES])
    header[2:5] = cell_lat.to_bytes(3, "big")
    header[5:8] = cell_lon.to_bytes(3, "big")
    header[8], header[9] = cells_y, cells_x
    origins = bytearray()
    for r in range(cells_y):
        for c in range(cells_x):
            origins += angle_bytes(south + r * cell_lat) + angle_bytes(west + c * cell_lon)
    samples = bytearray()
    for ux, uy in decoded.coordinates:                 # 1/(8 * 4096) arc-second
        c = (ux - LOCAL_UNITS * west) // (LOCAL_UNITS * cell_lon)
        r = (uy - LOCAL_UNITS * south) // (LOCAL_UNITS * cell_lat)
        if not (0 <= c <= cells_x and 0 <= r <= cells_y):
            raise RecordFormatError("a node of %r lies outside the bounds %r" % (key, bounds))
        c, r = min(c, cells_x - 1), min(r, cells_y - 1)
        x = round((ux - LOCAL_UNITS * (west + c * cell_lon)) / cell_lon)
        y = round((uy - LOCAL_UNITS * (south + r * cell_lat)) / cell_lat)
        samples += struct.pack(">I", ((r * cells_x + c) << 24) | (min(x, 4095) << 12) | min(y, 4095))
    struct.pack_into(">4H", header, 10, 9, len(origins) // 2, 9 + len(origins) // 2, len(samples) // 2)
    subframes = dict(frames)
    subframes["coordinates"] = bytes(header + origins + samples)
    out = pack_frame(frame.ljust(len(frame) + room, b"\0"), subframes)
    check = decode_route_frame(out, key)
    if len(check.coordinates) != len(decoded.coordinates):
        raise RecordFormatError("re-gridding changed the node count of %r" % (key,))
    worst = max((max(abs(a[0] - b[0]) / cell_lon, abs(a[1] - b[1]) / cell_lat)
                 for a, b in zip(check.coordinates, decoded.coordinates)), default=0.0)
    if worst > 1.01:
        raise RecordFormatError("re-gridding moved a node of %r by %.2f grid steps" % (key, worst))
    return out


def trim(frame: bytes, block: int = 32) -> bytes:
    """Drop whole zero blocks past the last subframe byte."""
    end = len(frame.rstrip(b"\0"))
    return frame[:end + (-end % block)]
