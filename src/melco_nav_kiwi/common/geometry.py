# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Locate a sampled KIWI road shape and replace its interpolation points."""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Callable, Iterator

from .errors import RecordFormatError, UnsupportedRecord

METRES_PER_DEGREE_LATITUDE = 111_320.0
PARCEL_SPAN = 4096
SHAPE_HEADER = struct.Struct(">HHH")


@dataclass(frozen=True)
class ParcelGrid:
    """Southwest corner and metres per coordinate unit of one parcel."""

    south: float
    west: float
    metres_x: float
    metres_y: float

    def position(self, longitude: float, latitude: float) -> tuple[int, int]:
        longitude_scale = METRES_PER_DEGREE_LATITUDE * math.cos(math.radians(latitude))
        return (
            round((longitude - self.west) * longitude_scale / self.metres_x),
            round((latitude - self.south) * METRES_PER_DEGREE_LATITUDE / self.metres_y),
        )

    def geojson_position(self, x: int, y: int) -> list[float]:
        latitude = self.south + y * self.metres_y / METRES_PER_DEGREE_LATITUDE
        scale = METRES_PER_DEGREE_LATITUDE * math.cos(math.radians(latitude))
        longitude = self.west + x * self.metres_x / scale
        if not (-180 <= longitude <= 180):
            raise UnsupportedRecord("the selected shape crosses the WGS84 longitude boundary")
        return [longitude, latitude]


@dataclass(frozen=True)
class LocatedShape:
    grid: ParcelGrid
    record: int
    next_record: int

    def grid_points(self, data: bytes) -> list[tuple[int, int]]:
        points = self.shape_points(data)
        if any(not (0 <= x < PARCEL_SPAN and 0 <= y < PARCEL_SPAN) for x, y in points):
            raise UnsupportedRecord("the existing shape leaves its parcel")
        return points

    def shape_points(self, data: bytes, axis: Callable[[int], int] = int
                     ) -> list[tuple[int, int]]:
        _, x, y = SHAPE_HEADER.unpack_from(data, self.record)
        x, y = axis(x), axis(y)
        points = [(x, y)]
        offset = self.record + SHAPE_HEADER.size
        for dx, dy in struct.iter_unpack("bb", data[offset:self.next_record]):
            x, y = x + dx, y + dy
            points.append((x, y))
        _, x, y = SHAPE_HEADER.unpack_from(data, self.next_record)
        points.append((axis(x), axis(y)))
        return points

    def geojson(self, data: bytes) -> dict:
        return {"type": "LineString", "coordinates": [
            self.grid.geojson_position(x, y) for x, y in self.grid_points(data)
        ]}


@dataclass(frozen=True)
class RoadClass:
    start: int
    end: int
    count: int


def _word(data: bytes, offset: int) -> int:
    return struct.unpack_from(">H", data, offset)[0]


def _corner(data: bytes, offset: int) -> float:
    a, b = struct.unpack_from(">HH", data, offset)
    seconds = ((a & 0x7FFF) << 5) | (b >> 11)
    angle = (seconds + ((b >> 8) & 7) / 8) / 3600
    return -angle if a & 0x8000 else angle


def _metres(data: bytes, offset: int) -> float:
    value = _word(data, offset)
    return (value & 0x7FFF) / (1 if value & 0x8000 else 100)


def road_classes(data: bytes, parcel: int = 0, *, allow_integrated: bool = False
                 ) -> tuple[ParcelGrid, list[RoadClass | None], int]:
    """Read the ordinary road distribution table and bound each display class."""
    if parcel < 0 or parcel % 2 or parcel + 36 > len(data):
        raise RecordFormatError("parcel header is outside the supplied data")
    header = 2 * _word(data, parcel)
    road_record = parcel + 36 + 4 * _word(data, parcel + 34)
    road = parcel + header
    if not (road_record + 6 <= road <= len(data) - 8):
        raise RecordFormatError("parcel header or road record is truncated")
    road_offset, words = struct.unpack_from(">IH", data, road_record)
    end = road + 2 * words
    if road_offset * 2 != header or not road + 8 <= end <= len(data):
        raise RecordFormatError("road frame exceeds the supplied data or has an invalid offset")
    if _word(data, parcel + 12) >> 14 not in ((1, 2, 3) if allow_integrated else (1, 3)):
        raise UnsupportedRecord("expected a whole parcel or one of its split frames")
    grid = ParcelGrid(_corner(data, parcel + 2), _corner(data, parcel + 6),
                      _metres(data, parcel + 20), _metres(data, parcel + 22))
    if not (-90 < grid.south < 90 and -180 <= grid.west <= 180
            and grid.metres_x and grid.metres_y
            and grid.south + PARCEL_SPAN * grid.metres_y / METRES_PER_DEGREE_LATITUDE < 90):
        raise RecordFormatError("invalid parcel position or scale")

    classes, extras = data[road + 4:road + 6]
    table_end = road + 2 * _word(data, road)
    if table_end != road + 8 + 4 * (classes + extras) or table_end > end:
        raise RecordFormatError("invalid road frame class table")
    rows = [struct.unpack_from(">HH", data, road + 8 + 4 * i) for i in range(classes)]
    extra_offsets = [
        _word(data, road + 8 + 4 * (classes + i)) for i in range(extras)
    ]
    offsets = [off for off, _ in rows if off != 0xFFFF]
    extras_present = [off for off in extra_offsets if off != 0xFFFF]
    boundaries = sorted(road + 2 * off for off in offsets + extras_present)
    if len(set(boundaries)) != len(boundaries) or any(
        not table_end <= at < end for at in boundaries
    ):
        raise RecordFormatError("invalid or overlapping road frame block addresses")
    block_ends = dict(zip(boundaries, boundaries[1:] + [end]))
    layout = []
    for offset, flags in rows:
        count = flags & 0xFFF
        if offset == 0xFFFF:
            if count:
                raise RecordFormatError("an absent display class declares chains")
            layout.append(None)
        else:
            at = road + offset * 2
            layout.append(RoadClass(at, block_ends[at], count))
    return grid, layout, len(extras_present)


def road_chains(data: bytes, block: RoadClass) -> Iterator[tuple[int, int]]:
    """Yield each chain's bounded span in display class order."""
    chain = block.start + 2  # Display-scale word.
    for _ in range(block.count):
        if chain + 16 > block.end:
            raise RecordFormatError("truncated chain header")
        size = 2 * (_word(data, chain) & 0xFFF)
        if size < 16 or chain + size > block.end:
            raise RecordFormatError("chain crosses its display class boundary")
        yield chain, chain + size
        chain += size


def chain_shapes(data: bytes, chain: int, end: int, *, header_bytes: int = 16
                 ) -> tuple[list[int], int]:
    """Return the shape record offsets and the end of the shape block."""
    _, second, nodes_word, shape_word = struct.unpack_from(">HHHH", data, chain)
    nodes = nodes_word & 0x7FF
    shape_start = chain + 2 * (second & 0xFF)
    shape_end = shape_start + 2 * (shape_word & 0xFFF)
    if not chain + header_bytes <= shape_start <= shape_end <= end:
        raise RecordFormatError("the shape block crosses its chain boundary")
    positions = []
    offset = shape_start
    for _ in range(nodes):
        if offset + SHAPE_HEADER.size > shape_end:
            raise RecordFormatError("truncated shape record")
        positions.append(offset)
        offset += SHAPE_HEADER.size + 2 * (_word(data, offset) & 0x3FF)
    if offset != shape_end:
        raise RecordFormatError("the shape records do not fill the shape block")
    return positions, shape_end


def locate_shape(data: bytes, parcel: int, display_class: int,
                 chain_index: int, link_index: int) -> LocatedShape:
    """Walk a parcel's class, chain and shape lengths to find one link."""
    if min(parcel, display_class, chain_index, link_index) < 0:
        raise RecordFormatError("parcel and link selector values must be nonnegative")
    grid, classes, _ = road_classes(data, parcel)
    if display_class >= len(classes):
        raise RecordFormatError("the road frame has no such display class")
    block = classes[display_class]
    if block is None or chain_index >= block.count:
        raise RecordFormatError("the selected display class has no such chain")
    for index, (chain, end) in enumerate(road_chains(data, block)):
        if index == chain_index:
            break
    if _word(data, chain) & 0x8000:
        raise UnsupportedRecord("the selected link chain is erased")
    positions, _ = chain_shapes(data, chain, end)
    if link_index + 1 >= len(positions):
        raise RecordFormatError("the selected chain has no such link")
    record, next_record = positions[link_index:link_index + 2]
    if record + SHAPE_HEADER.size == next_record or any(
        coord >= PARCEL_SPAN
        for pos in (record, next_record) for coord in SHAPE_HEADER.unpack_from(data, pos)[1:]
    ):
        raise UnsupportedRecord("expected existing interpolation within one parcel")
    return LocatedShape(grid, record, next_record)


def _points(line: dict, grid: ParcelGrid) -> list[tuple[int, int]]:
    if not isinstance(line, dict):
        raise RecordFormatError("expected a GeoJSON LineString")
    if line.get("type") == "Feature":
        line = line.get("geometry")
    if not isinstance(line, dict) or line.get("type") != "LineString":
        raise RecordFormatError("expected a GeoJSON LineString")
    coordinates = line.get("coordinates")
    if not isinstance(coordinates, list):
        raise RecordFormatError("the LineString needs a coordinate array")
    points = []
    for pair in coordinates:
        if (
            not isinstance(pair, list) or len(pair) != 2
            or any(type(value) not in (int, float) for value in pair)
        ):
            raise RecordFormatError("each position needs a longitude and latitude")
        lon, lat = pair
        if not (-180 <= lon <= 180 and -90 < lat < 90):
            raise RecordFormatError("the LineString has a position outside WGS84")
        point = grid.position(lon, lat)
        if not all(0 <= value < PARCEL_SPAN for value in point):
            raise UnsupportedRecord("the LineString leaves the selected parcel")
        points.append(point)
    return points


def replace_interpolation(
    data: bytes, record: int, next_record: int, grid: ParcelGrid, line: dict,
) -> bytes:
    """Patch one link's signed-byte deltas without moving its two nodes.

    The caller supplies the current and following shape record offsets.
    Both records must use ordinary coordinates within one parcel. The
    GeoJSON positions must quantize to the existing endpoints and fit
    the original interpolation count and signed-byte deltas.
    """
    if (
        record % 2 or next_record % 2
        or not 0 <= record < next_record <= len(data) - SHAPE_HEADER.size
    ):
        raise RecordFormatError("shape record falls outside the supplied data")
    if not (-90 < grid.south < 90 and -180 <= grid.west <= 180) or not all(
        math.isfinite(value) and value >= 0.01 for value in (grid.metres_x, grid.metres_y)
    ):
        raise RecordFormatError("invalid parcel grid")
    attr, start_x, start_y = SHAPE_HEADER.unpack_from(data, record)
    _, end_x, end_y = SHAPE_HEADER.unpack_from(data, next_record)
    count = attr & 0x3FF
    start = record + SHAPE_HEADER.size
    if start + count * 2 != next_record:
        raise RecordFormatError("shape size disagrees with the interpolation count")
    if not count or max(start_x, start_y, end_x, end_y) >= PARCEL_SPAN:
        raise UnsupportedRecord("expected existing interpolation within one parcel")
    points = _points(line, grid)
    if len(points) != count + 2:
        raise UnsupportedRecord("the LineString must keep the interpolation count")
    if points[0] != (start_x, start_y) or points[-1] != (end_x, end_y):
        raise UnsupportedRecord("the LineString must keep both endpoints")
    result = bytearray()
    for (x, y), (nx, ny) in zip(points, points[1:-1]):
        dx, dy = nx - x, ny - y
        if not (-128 <= dx <= 127 and -128 <= dy <= 127):
            raise UnsupportedRecord("an interpolation step exceeds a signed byte")
        result.extend(struct.pack("bb", dx, dy))
    return data[:start] + result + data[next_record:]
