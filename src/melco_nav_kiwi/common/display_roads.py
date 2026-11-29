# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Compile a small GeoJSON road network for two indexed footprints."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import ceil
from pathlib import Path
import json
import struct

from .errors import MediaFormatError, RecordFormatError, UnsupportedRecord
from .geometry import PARCEL_SPAN, road_chains, road_classes
from .parcel import FRAME_ABSENT, MAX_INTERPOLATION, UNLINKED_NODE_BITS, Link, LinkNode, _encode_link
from .parcel_index import ANGLE_UNITS, ParcelIndex, IndexGrid
from .road_area import DIRECTIONS, Footprint, ParcelNodes, area_edges, check_bbox, footprint
from .road_export import Bounds, Point, node_id, road_features, within

DISPLAY_SCALES = 0xF000
RUNTIME_CLASSES = {6: 1, 7: 1, 8: 1, 9: 1, 4: 2, 5: 2, 3: 3, 2: 4}


@dataclass(frozen=True)
class SourceRoad:
    points: tuple[tuple[float, float], ...]
    ends: tuple[str, str]
    road_type: int
    bridge: bool


@dataclass(frozen=True)
class AuthoredRoad:
    link: Link
    ends: tuple[str, str]
    bridge: bool
    node_words: dict[int, int]
    display_class: int


def read_network(value: object) -> tuple[list[SourceRoad], Bounds]:
    if not isinstance(value, dict) or value.get("type") != "FeatureCollection":
        raise RecordFormatError("expected a road GeoJSON FeatureCollection")
    features = value.get("features")
    if not isinstance(features, list) or not features:
        raise RecordFormatError("expected at least one road feature")
    roads = []
    for number, feature in enumerate(features, 1):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise RecordFormatError(f"road {number} is not a GeoJSON Feature")
        geom, props = feature.get("geometry"), feature.get("properties")
        if not isinstance(geom, dict) or geom.get("type") != "LineString" or not isinstance(props, dict):
            raise RecordFormatError(f"road {number} needs a LineString and properties")
        points = geom.get("coordinates")
        if not isinstance(points, list) or len(points) < 2 or not all(
            isinstance(p, list) and len(p) == 2
            and all(type(v) in (int, float) and -180 <= v <= 180 for v in p)
            and -90 <= p[1] <= 90 for p in points
        ):
            raise RecordFormatError(f"road {number} needs at least two geographic positions")
        first, last = props.get("from_node"), props.get("to_node")
        if not isinstance(first, str) or not first or not isinstance(last, str) or not last:
            raise RecordFormatError(f"road {number} needs from_node and to_node strings")
        road_type, bridge = props.get("road_type", 3), props.get("bridge", False)
        if type(road_type) is not int or not 0 <= road_type <= 15 or type(bridge) is not bool:
            raise RecordFormatError(f"road {number} has an invalid road type or bridge flag")
        roads.append(SourceRoad(tuple(map(tuple, points)), (first, last), road_type, bridge))
    xs, ys = zip(*(p for road in roads for p in road.points))
    bbox = min(xs), min(ys), max(xs), max(ys)
    check_bbox(bbox)
    return roads, bbox


def _quantize(point: tuple[float, float], grid: IndexGrid) -> Point:
    return (round((point[0] * ANGLE_UNITS - grid.west) * PARCEL_SPAN / grid.dx),
            round((point[1] * ANGLE_UNITS - grid.south) * PARCEL_SPAN / grid.dy))


def _interpolate(points: list[Point]) -> tuple[Point, ...]:
    result = [points[0]]
    for (x, y), (ex, ey) in zip(points, points[1:]):
        dx, dy = ex - x, ey - y
        steps = max(1, ceil(max(abs(dx), abs(dy)) / 127))
        for i in range(1, steps + 1):
            point = x + round(dx * i / steps), y + round(dy * i / steps)
            if point != result[-1]:
                result.append(point)
        if len(result) > MAX_INTERPOLATION + 2:
            raise UnsupportedRecord("a road exceeds one KIWI shape record")
    if len(result) < 2:
        raise RecordFormatError("a road collapses to one grid point")
    return tuple(result)


def _edge(a: Footprint, b: Footprint) -> tuple[int, int]:
    aw, as_ = a.global_point(a.bounds[:2])
    ae, an = a.global_point(a.bounds[2:])
    bw, bs = b.global_point(b.bounds[:2])
    be, bn = b.global_point(b.bounds[2:])
    if max(as_, bs) < min(an, bn):
        if ae == bw:
            return 1, 0
        if aw == be:
            return -1, 0
    if max(aw, bw) < min(ae, be):
        if an == bs:
            return 0, 1
        if as_ == bn:
            return 0, -1
    raise UnsupportedRecord("the two authoring footprints must share an edge")


def _road_records(roads: list[SourceRoad], grid: IndexGrid, regions: list[Footprint],
                  full_chain_header: bool) -> tuple[list[list[AuthoredRoad]], list[int], int]:
    direction = _edge(*regions)
    compiled = [[], []]
    endpoint_groups = defaultdict(list)
    chain_counts = [defaultdict(int), defaultdict(int)]
    used_positions = {}
    for i, road in enumerate(roads, 1):
        absolute = [_quantize(point, grid) for point in road.points]
        matches = []
        for k, region in enumerate(regions):
            xy = [(x - region.anchor[0], y - region.anchor[1]) for x, y in absolute]
            if all(within(point, region.bounds) for point in xy):
                matches.append((k, xy))
        if len(matches) != 1:
            raise RecordFormatError(f"road {i} must belong to one footprint; split roads at the seam")
        k, points = matches[0]
        points = _interpolate(points)
        display_class = 1 if full_chain_header else RUNTIME_CLASSES.get(road.road_type)
        if display_class is None:
            raise UnsupportedRecord(f"road type {road.road_type} lacks a verified runtime class")
        chain = chain_counts[k][display_class]
        if chain >= 0xFFF:
            raise UnsupportedRecord("a parcel display class exceeds its chain limit")
        chain_counts[k][display_class] += 1
        words = {}
        link = Link((LinkNode(*points[0], "start", interpolation=points[1:-1]),
                     LinkNode(*points[-1], "end")), road.road_type)
        compiled[k].append(AuthoredRoad(link, road.ends, road.bridge, words, display_class))
        for j, name in enumerate(road.ends):
            actual = absolute[0 if j == 0 else -1]
            if used_positions.setdefault(name, actual) != actual:
                raise RecordFormatError(f"node {name!r} has inconsistent coordinates")
            endpoint_groups[name].append((k, display_class, chain, j, points[0 if j == 0 else -1], words))

    intersections = [0, 0]
    joins = 0
    if not all(compiled):
        raise RecordFormatError("the network needs roads in both footprints")
    for arms in endpoint_groups.values():
        if len(arms) < 2:
            continue
        if len({k for k, *_ in arms}) > 1:
            joins += 1
        for k in range(2):
            if len({(cls, chain) for owner, cls, chain, *_ in arms if owner == k}) >= 3:
                intersections[k] += 1
        for (k, _, _, node, point, words), (other, cls, chain, ref, dest, _) in zip(arms, arms[1:] + arms[:1]):
            word = ((node + 1) << 30) | (cls << 21) | (chain << 9) | ref
            if k != other:
                dx, dy = direction if k == 0 else (-direction[0], -direction[1])
                if not regions[k].on_side(point, dx, dy) or not regions[other].on_side(dest, -dx, -dy):
                    raise RecordFormatError("a shared node does not lie on the parcel seam")
                word |= 0x20000000 | DIRECTIONS.index((dx, dy)) << 25
            words[node] = word
    if not joins:
        raise RecordFormatError("the network needs a shared node across the parcel seam")
    for chains in compiled:
        chains.sort(key=lambda road: road.display_class)
    return compiled, intersections, joins


def _empty_display_layer(slot: bytes, row: int) -> bytes:
    words_at, words = struct.unpack_from(">IH", slot, row)
    start = words_at * 2
    if words_at == FRAME_ABSENT[0] or not words or start + words * 2 > len(slot):
        raise UnsupportedRecord("runtime template lacks a bounded display-layer header")
    count, = struct.unpack_from(">H", slot, start)
    if count > words or not 1 <= count <= 65 or count % 2 != 1:
        raise UnsupportedRecord("runtime display-layer header has an unsupported size")
    return struct.pack(">H", count) + b"\xff\xff\0\0" * (count // 2)


def _runtime_link_ids(slot: bytes, block, count: int, used: set[int]) -> list[int]:
    ids = []
    if block is not None:
        for start, end in road_chains(slot, block):
            if end - start >= 20 and not slot[start] & 0x80 and slot[start + 3] >= 10:
                attr, link_id, diff = struct.unpack_from(">HIH", slot, start + 12)
                number = link_id & 0x3FFFFFFF
                if attr & 0x0800 and not diff and 0 < number < 0x3FFFFFFF and number not in used:
                    used.add(number)
                    ids.append(link_id)
                    if len(ids) == count:
                        return ids
    raise UnsupportedRecord("runtime template lacks enough single-link IDs in the authored class")


def _parcel(slot: bytes, chains: list[AuthoredRoad], intersections: int,
            full_chain_header: bool, used: set[int]) -> bytes:
    """Reuse the source geography and class count, with authored roads only."""
    if len(slot) < 86:
        raise RecordFormatError("truncated source parcel header")
    head, = struct.unpack_from(">H", slot)
    head *= 2
    regions, = struct.unpack_from(">H", slot, 34)
    records = 36 + regions * 4
    if records + 18 > head or head + 8 > len(slot):
        raise RecordFormatError("invalid source road frame address")
    old_classes = slot[head + 4]
    if not max(chain.display_class for chain in chains) < old_classes <= 16:
        raise UnsupportedRecord("source parcel lacks the authored display class")
    # Keep the source table shape and clear its old frame pointers.
    table = bytearray(slot[records:head])
    for offset in range(0, len(table) - 5, 6):
        struct.pack_into(">IH", table, offset, *FRAME_ABSENT)
    leftover = len(table) % 6
    if leftover and full_chain_header:
        table[-leftover:] = bytes(leftover)
    frame_table = 36 if full_chain_header else records
    header = bytearray(slot[:frame_table]) + table
    struct.pack_into(">H", header, 0, len(header) // 2)
    if full_chain_header:
        struct.pack_into(">H", header, 12, struct.unpack_from(">H", header, 12)[0] | 0x2000)
        struct.pack_into(">H", header, 34, 0)
    struct.pack_into(">IH", header, 28, 0xFFFFFFFF, 0)

    extras = 0 if full_chain_header else slot[head + 5]
    header_length = 8 + (old_classes + extras) * 4
    road = bytearray(struct.pack(">HHBBH", header_length // 2, intersections, old_classes, extras, 0))
    road += b"\xff\xff\0\0" * (old_classes + extras)
    native_classes = [] if full_chain_header else road_classes(slot)[1]
    for display_class in range(old_classes):
        authored = [chain for chain in chains if chain.display_class == display_class]
        if not authored:
            continue
        scale = DISPLAY_SCALES
        ids = [None] * len(authored)
        if not full_chain_header:
            block = native_classes[display_class]
            ids = _runtime_link_ids(slot, block, len(authored), used)
            scale, = struct.unpack_from(">H", slot, block.start)
            if scale & 0xF != 2:
                raise UnsupportedRecord("runtime template needs the short-chain display-class flags")
        struct.pack_into(">HH", road, 8 + display_class * 4, len(road) // 2, len(authored))
        road += struct.pack(">H", scale)
        for chain, link_id in zip(authored, ids):
            road += _encode_link(chain.link, len(road), node_words=chain.node_words,
                                 shape_flags=0x0400 if chain.bridge else 0,
                                 full_chain_header=full_chain_header, link_id=link_id)
    if not full_chain_header and extras:
        if extras != 1:
            raise UnsupportedRecord("runtime template needs one traffic-code frame slot")
        struct.pack_into(">HH", road, 8 + old_classes * 4, len(road) // 2, 2)
        road += b"\x01\x00\x00\x04"
    if len(road) // 2 > 0xFFFF:
        raise UnsupportedRecord("the generated road frame is too large")
    struct.pack_into(">IH", header, frame_table, len(header) // 2, len(road) // 2)
    if not full_chain_header:
        for row in (frame_table + 6, frame_table + 12):
            empty = _empty_display_layer(slot, row)
            struct.pack_into(">IH", header, row, (len(header) + len(road)) // 2, len(empty) // 2)
            road += empty
    result = header + road
    return bytes(result) + bytes(-len(result) % 32)


def author_parcels(roads: list[SourceRoad], grid: IndexGrid, footprints: list[Footprint],
                   slots: list[bytes], *, full_chain_header: bool = True
                   ) -> tuple[list[bytes], int, list[dict]]:
    if len(footprints) != 2 or len(slots) != 2:
        raise RecordFormatError("the display-map writer needs exactly two footprints")
    compiled, intersections, shared = _road_records(roads, grid, footprints, full_chain_header)
    expected = [
        {
            "coordinates": [region.project(p, grid) for p in road.link.polyline()],
            "road_type": road.link.road_type, "shape_flags": int(road.bridge), "ends": road.ends,
        }
        for region, chains in zip(footprints, compiled) for road in chains
    ]
    used: set[int] = set()
    frames = [_parcel(slot, chains, total, full_chain_header, used)
              for slot, chains, total in zip(slots, compiled, intersections)]
    return frames, shared, expected


def load_network(filename: str) -> tuple[list[SourceRoad], Bounds]:
    try:
        value = json.loads(Path(filename).read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as error:
        raise RecordFormatError(f"cannot read the GeoJSON: {error}") from error
    return read_network(value)


def export_bounds(bbox: Bounds, expected: list[dict]) -> Bounds:
    xs, ys = zip(*(p for road in expected for p in road["coordinates"]))
    return min(bbox[0], min(xs)), min(bbox[1], min(ys)), max(bbox[2], max(xs)), max(bbox[3], max(ys))


def select_parcels(read, index: ParcelIndex, bbox: Bounds):
    grid, cells = index.area(bbox)
    selected = []
    for x, y, cell in cells:
        for selector, entry in index.cell_entries(cell):
            slot = read(entry.target, entry.offset, entry.slot_size)
            shape = footprint(slot, selector, (x, y), grid, index)
            if shape.intersects(bbox, grid):
                if slot[12] >> 6 == 2:
                    raise UnsupportedRecord("integrated parcels are outside the display writer subset")
                selected.append((selector, entry, slot, shape))
    return grid, selected


def _footprint_box(regions, grid):
    sw = [r.global_point(r.bounds[:2]) for r in regions]
    ne = [r.global_point(r.bounds[2:]) for r in regions]
    west, south = grid.position(min(x for x, _ in sw), min(y for _, y in sw), PARCEL_SPAN)
    east, north = grid.position(max(x for x, _ in ne), max(y for _, y in ne), PARCEL_SPAN)
    return west, south, east, north


def disconnect_neighbors(read, index, grid, selected, patches, *, full_chain_header: bool):
    """Detach retained same-node arms whose old ring reached either replaced slot."""
    edits = {(entry.target, entry.offset) for _, entry, _, _ in selected}
    slots = {(entry.target, entry.offset): slot for _, entry, slot, _ in selected}
    box = _footprint_box([region for _, _, _, region in selected], grid)
    _, cells = index.area(box)
    network = []
    owners = {}
    seen = set()
    for x, y, cell in cells:
        for selector, entry in index.cell_entries(cell):
            key = (entry.target, entry.offset)
            if key in seen:
                continue
            seen.add(key)
            slot = slots.get(key)
            if slot is None:
                slot = read(entry.target, entry.offset, entry.basic_size)
            region = footprint(slot, selector, (x, y), grid, index)
            if not region.intersects(box, grid):
                continue
            identifier = f"{entry.target}:{entry.offset}"
            _, coverage, nodes = road_features(
                slot[:entry.basic_size], identifier, full_chain_header=full_chain_header,
                bounds=region.bounds,
                project=lambda px, py: region.project((px, py), grid),
            )
            if coverage["unsupported_chain_headers"] or coverage["unsupported_nodes"]:
                raise UnsupportedRecord("unable to audit every node in an adjacent road frame")
            network.append(ParcelNodes(identifier, region, nodes))
            owners.update((node_id(identifier, address), (key, slot, node.word_offset))
                          for address, node in nodes.items())
    edges, _, _ = area_edges(network)
    incoming = defaultdict(list)
    for source, destination in edges.items():
        incoming[destination].append(source)
    visited = {identifier for identifier, (key, _, _) in owners.items() if key in edits}
    pending = list(visited)
    detached = 0
    while pending:
        for source in incoming[pending.pop()]:
            if source in visited:
                continue
            visited.add(source)
            pending.append(source)
            (name, offset), slot, word_at = owners[source]
            word, flags = struct.unpack_from(">IH", slot, word_at)
            replacement = struct.pack(">IH", (word & 0xD0000000) | UNLINKED_NODE_BITS, flags & ~0x0060)
            patches[name].append((offset + word_at, slot[word_at:word_at + 6], replacement))
            detached += 1
    return detached


def verify_network(expected, seam, result):
    features = result["features"]
    if len(features) != len(expected) or result["kiwi"]["coverage"]["seam_junctions"] != seam:
        raise MediaFormatError("the rebuilt media did not reproduce the authored road network")
    forward, reverse = {}, {}
    for actual, road in zip(features, expected):
        attrs = actual["properties"]
        if (actual["geometry"]["coordinates"] != road["coordinates"]
                or any(attrs[k] != road[k] for k in ("road_type", "shape_flags"))):
            raise MediaFormatError("a rebuilt road geometry or display attribute differs")
        for name, key in zip(road["ends"], ("from_node", "to_node")):
            node = attrs[key]
            if forward.setdefault(name, node) != node or reverse.setdefault(node, name) != name:
                raise MediaFormatError("the rebuilt media did not reproduce the authored junctions")


ROUTED_SCALE = 0xF000
"""Display-class word of the wide parcel dialect a routed chain sits under."""

ROUTED_ATTRIBUTE = 0x4CD0
"""Chain attribute word of an authored chain a unit routes over."""

ROUTED_NODE_WORDS = ((4, 0x0021), (8, 0x0800))
"""Node-record extension words of an authored routed chain, as offsets."""

ROUTED_SHAPE_OFFSET = 22


def _routed_chain(chain: AuthoredRoad, start: int, link_id: int) -> bytes:
    """Return one authored chain a unit can route over."""
    raw = bytearray(_encode_link(
        chain.link, start, node_words=chain.node_words,
        shape_flags=0x0400 if chain.bridge else 0, link_id=link_id))
    if raw[0] & 0x80:
        raise UnsupportedRecord("an authored routed chain left the wide chain subset")
    struct.pack_into(">H", raw, 14, ROUTED_ATTRIBUTE)
    nodes = ROUTED_SHAPE_OFFSET + 2 * struct.unpack_from(">H", raw, 6)[0]
    for index in range(len(chain.link.nodes)):
        for offset, word in ROUTED_NODE_WORDS:
            struct.pack_into(">H", raw, nodes + 10 * index + offset, word)
    return bytes(raw)


def _routed_parcel(slot: bytes, chains: list[AuthoredRoad], intersections: int,
                   link_ids: dict[tuple[str, str], int], region_ordinal: int) -> bytes:
    """Return one parcel slot whose chains carry a routed network."""
    if len(slot) < 44:
        raise RecordFormatError("truncated source parcel header")
    head, = struct.unpack_from(">H", slot)
    head *= 2
    if not 44 <= head <= len(slot):
        raise RecordFormatError("invalid source parcel header size")
    classes = slot[head + 4]
    if not 1 <= classes <= 16:
        raise UnsupportedRecord("source parcel declares %d display classes" % classes)
    regions, = struct.unpack_from(">H", slot, 34)
    if regions != 1:
        raise UnsupportedRecord("the routed writer needs one route-region row per parcel")
    ordinal, = struct.unpack_from(">H", slot, 38)
    if ordinal != region_ordinal:
        raise RecordFormatError(
            "the display parcel names route region %d, not %d" % (ordinal, region_ordinal))
    table = 36 + regions * 4
    if table + 8 > head:
        raise RecordFormatError("invalid source parcel frame record address")
    header = bytearray(slot[:head])
    struct.pack_into(">IH", header, 28, *FRAME_ABSENT)
    size = head - table
    header[table:] = struct.pack(">IH", *FRAME_ABSENT) * (size // 6) + bytes(size % 6)
    groups: dict[int, list[AuthoredRoad]] = defaultdict(list)
    for chain in chains:
        groups[chain.display_class].append(chain)
    beds = road_classes(slot)[1]
    road = bytearray(struct.pack(">HHBBH", (8 + 4 * classes) // 2, intersections,
                                 classes, 0, 0x0400))
    road += b"\xff\xff\x00\x00" * classes
    for display_class in range(classes):
        authored = groups.get(display_class)
        if not authored:
            continue
        if display_class >= len(beds):
            raise UnsupportedRecord("source parcel lacks the authored display class")
        scale, = struct.unpack_from(">H", slot, beds[display_class].start)
        if scale != ROUTED_SCALE:
            raise UnsupportedRecord(
                "the template display class carries scale word %04X, not the verified %04X"
                % (scale, ROUTED_SCALE))
        struct.pack_into(">HH", road, 8 + 4 * display_class, len(road) // 2, len(authored))
        road += struct.pack(">H", scale)
        for chain in authored:
            try:
                number = link_ids[chain.ends]
            except KeyError:
                raise RecordFormatError(
                    "no authored link id for the chain %r" % (chain.ends,)) from None
            road += _routed_chain(chain, len(road), number)
    if len(road) // 2 > 0xFFFF:
        raise UnsupportedRecord("the generated routed road frame is too large")
    struct.pack_into(">IH", header, table, head // 2, len(road) // 2)
    result = bytes(header + road)
    return result + bytes(-len(result) % 32)


def author_routed_parcels(roads: list[SourceRoad], grid: IndexGrid,
                          footprints: list[Footprint], slots: list[bytes],
                          link_ids: dict[tuple[str, str], int], *,
                          region_ordinal: int) -> tuple[list[bytes], int, list[dict]]:
    """Author both display slots of a routed network on their two footprints.

    The parcels keep the source geography, the display-class count and the
    route-region row they name; every chain in them is authored, carries
    its cost record's link id and the words a unit follows when it routes.
    """
    if len(footprints) != 2 or len(slots) != 2:
        raise RecordFormatError("the routed display writer needs exactly two footprints")
    compiled, intersections, shared = _road_records(roads, grid, footprints, False)
    expected = [
        {
            "coordinates": [region.project(p, grid) for p in road.link.polyline()],
            "road_type": road.link.road_type, "shape_flags": int(road.bridge), "ends": road.ends,
        }
        for region, chains in zip(footprints, compiled) for road in chains
    ]
    frames = [_routed_parcel(slot, chains, total, link_ids, region_ordinal)
              for slot, chains, total in zip(slots, compiled, intersections)]
    return frames, shared, expected
