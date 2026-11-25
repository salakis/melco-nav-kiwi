# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Locate a sampled KIWI road shape and replace its interpolation points."""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct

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

    def geojson(self, data: bytes) -> dict:
        _, x, y = SHAPE_HEADER.unpack_from(data, self.record)
        points = [self.grid.geojson_position(x, y)]
        offset = self.record + SHAPE_HEADER.size
        for dx, dy in struct.iter_unpack("bb", data[offset:self.next_record]):
            x, y = x + dx, y + dy
            if not (0 <= x < PARCEL_SPAN and 0 <= y < PARCEL_SPAN):
                raise UnsupportedRecord("the existing shape leaves its parcel")
            points.append(self.grid.geojson_position(x, y))
        _, x, y = SHAPE_HEADER.unpack_from(data, self.next_record)
        points.append(self.grid.geojson_position(x, y))
        return {"type": "LineString", "coordinates": points}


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


def locate_shape(data: bytes, parcel: int, display_class: int,
                 chain_index: int, link_index: int) -> LocatedShape:
    """Walk a parcel's class, chain and shape lengths to find one link."""
    if min(parcel, display_class, chain_index, link_index) < 0:
        raise RecordFormatError("parcel and link selector values must be nonnegative")
    if parcel % 2 or parcel + 36 > len(data):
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
    if _word(data, parcel + 12) >> 14 not in (1, 3):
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
    if display_class >= classes:
        raise RecordFormatError("the road frame has no such display class")
    rows = [struct.unpack_from(">HH", data, road + 8 + 4 * i) for i in range(classes)]
    start, count = rows[display_class]
    if start == 0xFFFF or chain_index >= count & 0xFFF:
        raise RecordFormatError("the selected display class has no such chain")
    # The next class or additional frame is the boundary of this class.
    boundaries = [off for off, _ in rows if start < off < 0xFFFF]
    boundaries.extend(
        _word(data, road + 8 + 4 * (classes + i)) for i in range(extras)
    )
    class_end = min([end, *(road + 2 * offset for offset in boundaries if offset > start)])
    chain = road + 2 * start + 2
    if chain - 2 < table_end:
        raise RecordFormatError("display class begins inside its header")
    for index in range(chain_index + 1):
        if chain + 16 > class_end:
            raise RecordFormatError("truncated chain header")
        first, second, nodes_word, shape_word = struct.unpack_from(">HHHH", data, chain)
        size = 2 * (first & 0xFFF)
        if size < 16 or chain + size > class_end:
            raise RecordFormatError("chain crosses its display class boundary")
        if index == chain_index:
            break
        chain += size
    if first & 0x8000:
        raise UnsupportedRecord("the selected link chain is erased")
    nodes = nodes_word & 0x7FF
    if link_index + 1 >= nodes:
        raise RecordFormatError("the selected chain has no such link")
    shape_start = chain + 2 * (second & 0xFF)
    shape_end = shape_start + 2 * (shape_word & 0xFFF)
    if not chain + 16 <= shape_start <= shape_end <= chain + size:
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
