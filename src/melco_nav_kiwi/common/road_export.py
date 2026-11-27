# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read ordinary road links and confirmed local node identities."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import struct
from typing import Callable, TypeVar

from .errors import UnsupportedRecord
from .geometry import LocatedShape, SHAPE_HEADER, chain_shapes, road_chains, road_classes
from .parcel import UNLINKED_NODE_BITS

Address = tuple[int, int, int]
Point = tuple[int, int]
Bounds = tuple[float, float, float, float]
NodeKey = TypeVar("NodeKey")


@dataclass(frozen=True)
class RoadNode:
    point: Point
    reference: Address | None
    direction: int | None = None
    word_offset: int = 0


def _chain_fields(data: bytes, start: int, end: int, shape_end: int,
                  nodes: int, full_chain_header: bool) -> tuple[int | None, bool]:
    """Read a known attribute word and find the fixed node-record width."""
    first, flags, _, _, add, size_at_10 = struct.unpack_from(">6H", data, start)
    attr_at = start + (14 if full_chain_header else 12)
    attr = struct.unpack_from(">H", data, attr_at)[0]
    shape_start = start + 2 * (flags & 0xFF)
    header_end = attr_at + 2 + 6 * bool(attr & 0x0800) + 4 * bool(attr & 0x0200)
    header_end += 2 * bool(attr & 0x0002) + 2 * bool(flags & 0x8000)
    if first & 0x3000 or header_end != shape_start:
        return None, False

    size_at_12 = struct.unpack_from(">H", data, start + 12)[0] if full_chain_header else 0
    street = struct.unpack_from(">H", data, shape_start - 2)[0] if flags & 0x8000 else 0
    tail = 2 * sum(value & 0xFFF for value in (add, size_at_10, size_at_12, street))
    tail += 8 * bool(first & 0x4000)
    return attr >> 12, end - shape_end - tail == nodes * 10


def _read_nodes(data: bytes, offsets: list[int], start: int, prefix: tuple[int, int],
                counts: Counter[str], axis: Callable[[int], int],
                area: Bounds | None) -> dict[Address, RoadNode]:
    nodes = {}
    for i, at in enumerate(offsets):
        word_offset = start + 10 * i
        word = struct.unpack_from(">I", data, word_offset)[0]
        if word >> 30 == 3:
            counts["unsupported_nodes"] += 1
            continue
        direction = (word >> 25) & 7 if word & 0x20000000 else None
        if direction is not None:
            counts["boundary_nodes"] += 1
            if area is None:
                continue
        ref = word & UNLINKED_NODE_BITS
        if (ref >> 9) & 0xFFF == 0xFFF and ref != UNLINKED_NODE_BITS:
            counts["unsupported_nodes"] += 1
            continue
        _, x, y = SHAPE_HEADER.unpack_from(data, at)
        try:
            point = (axis(x), axis(y))
        except UnsupportedRecord:
            counts["unsupported_nodes"] += 1
            continue
        if area is not None and not within(point, area):
            counts["unsupported_nodes"] += 1
            continue
        reference = (ref >> 21, ref >> 9 & 0xFFF, ref & 0x1FF)
        nodes[(*prefix, i)] = RoadNode(
            point, None if ref == UNLINKED_NODE_BITS else reference, direction, word_offset,
        )
    return nodes


def within(point: tuple[float, float] | list[float], bounds: Bounds) -> bool:
    x, y = point
    west, south, east, north = bounds
    return west <= x <= east and south <= y <= north


def closed_junctions(edges: dict[NodeKey, NodeKey]) -> dict[NodeKey, NodeKey]:
    """Canonicalize complete rings in a validated same-node graph."""
    junctions = {}
    checked = set()
    for start in edges:
        if start in checked:
            continue
        visit = {}
        current = start
        while current in edges and current not in visit and current not in checked:
            visit[current] = len(visit)
            current = edges[current]
        if current in visit:
            ring = list(visit)[visit[current]:]
            if len(ring) >= 2:
                canonical = min(ring)
                junctions.update((member, canonical) for member in ring)
        checked.update(visit)
    return junctions


def node_id(parcel_id: str, address: Address) -> str:
    return "%s:n%d:%d:%d" % (parcel_id, *address)


def _integrated_axis(word: int) -> int:
    value = word & 0x1FFF
    if value > 4096:
        raise UnsupportedRecord("invalid coordinate in an integrated parcel")
    return 4096 * (word >> 13) + value


def road_features(data: bytes, parcel_id: str, *, full_chain_header: bool,
                  bounds: Bounds | None = None,
                  project: Callable[[int, int], list[float]] | None = None,
                  ) -> tuple[list[dict], dict[str, object], dict[Address, RoadNode]]:
    """Export the ordinary links and account for skipped records and references."""
    grid, classes, extras = road_classes(data, allow_integrated=bounds is not None)
    axis = _integrated_axis if data[12] >> 6 == 2 else int
    project = project or grid.geojson_position
    outside_grid = "outside_ordinary_parcel_grid" if bounds is None else "outside_indexed_parcel_footprint"
    counts = Counter({"ignored_supplementary_road_frames": extras})
    skipped = Counter()
    nodes = {}
    features = []
    endpoints = []
    for cls, block in enumerate(classes):
        if block is None:
            continue
        for chain, (start, end) in enumerate(road_chains(data, block)):
            if data[start] & 0x80:
                counts["erased_chains"] += 1
                continue
            offsets, shape_end = chain_shapes(
                data, start, end, header_bytes=16 if full_chain_header else 14,
            )
            road_type, has_connections = _chain_fields(
                data, start, end, shape_end, len(offsets), full_chain_header,
            )
            if road_type is None:
                counts["unsupported_chain_headers"] += 1
            if has_connections:
                nodes.update(_read_nodes(data, offsets, shape_end, (cls, chain), counts, axis, bounds))
            else:
                counts["unsupported_nodes"] += len(offsets)
            attr_at = start + (14 if full_chain_header else 12)
            attr, = struct.unpack_from(">H", data, attr_at)
            number = difference = None
            if attr & 0x0800 and offsets and attr_at + 8 <= offsets[0]:
                number, difference = struct.unpack_from(">IH", data, attr_at + 2)
            for link, (record, following) in enumerate(zip(offsets, offsets[1:])):
                try:
                    shape = LocatedShape(grid, record, following)
                    if bounds is None:
                        points = shape.grid_points(data)
                    else:
                        points = shape.shape_points(data, axis)
                        if any(not within(p, bounds) for p in points):
                            raise UnsupportedRecord("the existing shape leaves its indexed footprint")
                except UnsupportedRecord:
                    skipped[outside_grid] += 1
                    continue
                try:
                    coordinates = [project(x, y) for x, y in points]
                except UnsupportedRecord:
                    skipped["outside_supported_geographic_range"] += 1
                    continue
                features.append({
                    "type": "Feature",
                    "id": "%s:c%d:%d:%d" % (parcel_id, cls, chain, link),
                    "geometry": {"type": "LineString", "coordinates": coordinates},
                    "properties": {
                        "display_class": cls, "chain": chain, "link": link,
                        "road_type": road_type,
                        "shape_flags": struct.unpack_from(">H", data, record)[0] >> 10,
                        "link_id": number,
                        "link_difference": difference,
                        "route_target": bool(attr & 0x0080),
                        "route_correspondence": bool(attr & 0x0010),
                    },
                })
                endpoints.append(((cls, chain, link), (cls, chain, link + 1)))
    edges = {key: node.reference for key, node in nodes.items()
             if node.direction is None and node.reference in nodes
             and node.point == nodes[node.reference].point}
    junctions = closed_junctions(edges)
    for feature, (first, last) in zip(features, endpoints):
        for key, node in (("from_node", first), ("to_node", last)):
            feature["properties"][key] = node_id(parcel_id, junctions.get(node, node) if bounds is None else node)
    counts["unresolved_same_node_references"] = sum(
        node.direction is None and node.reference is not None and address not in junctions
        for address, node in nodes.items()
    )
    return features, {
        "exported_links": len(features), "skipped_links": dict(skipped),
        **{name: counts[name] for name in (
            "erased_chains", "ignored_supplementary_road_frames", "unsupported_chain_headers",
            "unsupported_nodes", "boundary_nodes", "unresolved_same_node_references",
        )},
    }, nodes
