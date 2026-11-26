# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Indexed road footprints, rectangle selection and cross-parcel junctions."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
import struct

from .errors import RecordFormatError, UnsupportedRecord
from .geometry import PARCEL_SPAN, _corner
from .parcel_index import ANGLE_UNITS, IndexGrid, ParcelIndex, ParcelSelector
from .road_export import Address, Bounds, Point, RoadNode, closed_junctions, node_id, within

DIRECTIONS = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))


def check_bbox(bbox: Bounds) -> None:
    west, south, east, north = bbox
    if (not all(isfinite(value) for value in bbox)
            or not (-180 <= west < east <= 180 and -90 <= south < north <= 90)):
        raise RecordFormatError("expected finite bounds with west < east and south < north "
                                "within longitude and latitude limits")


@dataclass(frozen=True)
class Footprint:
    # The anchor and bounds use normalized units in the global index grid.
    anchor: Point
    bounds: tuple[int, int, int, int]

    def global_point(self, point: Point) -> Point:
        return self.anchor[0] + point[0], self.anchor[1] + point[1]

    def project(self, point: Point, grid: IndexGrid) -> list[float]:
        position = grid.position(*self.global_point(point), PARCEL_SPAN)
        if not within(position, (-180, -90, 180, 90)):
            raise UnsupportedRecord("the selected shape leaves the geographic range")
        return position

    def intersects(self, bbox: Bounds, grid: IndexGrid) -> bool:
        wx, sy = self.global_point(self.bounds[:2])
        ex, ny = self.global_point(self.bounds[2:])
        west, south = grid.position(wx, sy, PARCEL_SPAN)
        east, north = grid.position(ex, ny, PARCEL_SPAN)
        return bbox[0] <= east and west <= bbox[2] and bbox[1] <= north and south <= bbox[3]

    def on_side(self, point: Point, dx: int, dy: int) -> bool:
        x, y = point
        west, south, east, north = self.bounds
        return (not dx or x == (east if dx > 0 else west)) and (
            not dy or y == (north if dy > 0 else south)
        )


def footprint(data: bytes, selector: ParcelSelector, cell: Point,
              grid: IndexGrid, index: ParcelIndex) -> Footprint:
    if len(data) < 14:
        raise RecordFormatError("truncated parcel grid header")
    x, x_rest = divmod(round(_corner(data, 6) * ANGLE_UNITS) - grid.west, grid.dx)
    y, y_rest = divmod(round(_corner(data, 2) * ANGLE_UNITS) - grid.south, grid.dy)
    if x_rest or y_rest:
        raise UnsupportedRecord("the parcel corner is off the indexed angular grid")
    flags = struct.unpack_from(">H", data, 12)[0]
    kind = flags >> 14
    low_x, low_y = flags & 15, flags >> 4 & 15
    if kind == 2 and selector.subslot is None and low_x < 8 and low_y < 8:
        if not (x <= cell[0] <= x + low_x and y <= cell[1] <= y + low_y):
            raise RecordFormatError("an integrated parcel does not cover its indexed cell")
        bounds = (0, 0, (low_x + 1) * PARCEL_SPAN, (low_y + 1) * PARCEL_SPAN)
    elif (x, y) != cell:
        raise RecordFormatError("the parcel corner disagrees with its indexed cell")
    elif kind == 3 and selector.subslot is None:
        bounds = (0, 0, PARCEL_SPAN, PARCEL_SPAN)
    elif kind == 1 and index.divisions(flags >> 8 & 3) == (2, 2) and low_x < 2 and low_y < 2:
        if selector.subslot != low_y * 2 + low_x:
            raise RecordFormatError("the split parcel disagrees with its indexed subslot")
        half = PARCEL_SPAN // 2
        bounds = (low_x * half, low_y * half, (low_x + 1) * half, (low_y + 1) * half)
    else:
        raise UnsupportedRecord("unsupported indexed parcel footprint")
    return Footprint((x * PARCEL_SPAN, y * PARCEL_SPAN), bounds)


def _segment_intersects(first: list[float], last: list[float], bbox: Bounds) -> bool:
    low, high = 0., 1.
    for start, end, lower, upper in zip(first, last, bbox[:2], bbox[2:]):
        if start == end:
            if not lower <= start <= upper:
                return False
            continue
        delta = end - start
        begin, finish = sorted(((lower - start) / delta, (upper - start) / delta))
        low, high = max(low, begin), min(high, finish)
        if low > high:
            return False
    return True


def intersects(points: list[list[float]], bbox: Bounds) -> bool:
    return any(_segment_intersects(first, last, bbox) for first, last in zip(points, points[1:]))


@dataclass(frozen=True)
class ParcelNodes:
    identifier: str
    footprint: Footprint
    nodes: dict[Address, RoadNode]


def area_edges(parcels: list[ParcelNodes]) -> tuple[dict[str, str], set[str], set[str]]:
    edges = {}
    candidates = defaultdict(list)
    boundary = []
    local_ids = set()
    for parcel in parcels:
        for address, node in parcel.nodes.items():
            source = node_id(parcel.identifier, address)
            position = parcel.footprint.global_point(node.point)
            candidates[position, address].append((parcel, node, source))
            if node.direction is not None:
                boundary.append((parcel, node, source, position, node.direction))
            elif node.reference is not None:
                local_ids.add(source)
                target = parcel.nodes.get(node.reference)
                if target is not None and target.point == node.point:
                    edges[source] = node_id(parcel.identifier, node.reference)

    for parcel, node, source, position, direction in boundary:
        dx, dy = DIRECTIONS[direction]
        if node.reference is None or not parcel.footprint.on_side(node.point, dx, dy):
            continue
        targets = [identifier for other, destination, identifier in candidates.get(
            (position, node.reference), ()
        ) if other is not parcel and other.footprint.on_side(destination.point, -dx, -dy)]
        if len(targets) == 1:
            edges[source] = targets[0]

    boundary_ids = {source for _, _, source, _, _ in boundary}
    return edges, boundary_ids, local_ids


def area_junctions(parcels: list[ParcelNodes]) -> tuple[dict[str, str], dict[str, int]]:
    edges, boundary_ids, local_ids = area_edges(parcels)
    junctions = closed_junctions(edges)
    return junctions, {
        "seam_junctions": len({junctions[key] for key in boundary_ids if key in junctions}),
        "unresolved_boundary_nodes": len(boundary_ids - junctions.keys()),
        "unresolved_same_node_references": len(local_ids - junctions.keys()),
    }
