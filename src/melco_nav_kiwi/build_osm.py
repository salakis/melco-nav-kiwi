# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Build a routed MMM+ installation pair from one OpenStreetMap file.

The command takes the two discs of a caller-supplied MMM+ installation set
and one ``.osm`` file, and writes two complete pairs: a *normal* pair that
carries the whole input network and a *detour* pair that carries the same
network with one connection removed.  A level-1 route region and the two
display parcels it covers are replaced; every other byte of the map is
inherited from the template.

Both variants are reopened before they are published.  The display
geometry, the seam junction and the cheapest route are read back from the
finished images rather than from the builder's own variables, and the
route is compared with a second computation over the input graph, so a
reader disagreement is caught before a unit boots the media.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict
from heapq import heappop, heappush
import json
import os
from pathlib import Path
import struct
import tempfile

from .common import MediaFormatError
from .common.display_roads import (
    SourceRoad, _footprint_box, author_routed_parcels, disconnect_neighbors, export_bounds,
    select_parcels, verify_network,
)
from .common.errors import RecordFormatError, UnsupportedRecord
from .common.osm import OsmNetwork, drop_way as remove_way, load_osm
from .common.parcel_index import INDEX_TARGET, ParcelIndex
from .common.route_author import RoutedLink, author_region
from .common.route_boundary import detach as detach_boundary
from .common.route_connector import metres_between
from .common.route_region import (
    TARGET, RegionKey, RegionTable, decode_route_frame, shortest_route,
)
from .display_map import _rebuild, _volumes
from .export import export_roads
from .install import InstallDisc, _read_target, open_install_pair
from .route_validate import validate_route_region

COMMAND = "build-osm-install"
NORMAL = "normal"
DETOUR = "detour"
VARIANTS = (NORMAL, DETOUR)
LINK_BASE = 100000001
INDEX_SIZE_OFFSETS = (6, 20)
PARCEL_STRIDE = 114
ANGLE_UNITS = 28800
REPORT = "build.json"


def _key(name: str):
    """Return the documented node order: numeric ids ascending."""
    return int(name) if name.isdigit() else name


def _network(network: OsmNetwork):
    """Return the display network, its directions and the way of each link."""
    roads, directions, ways = [], {}, []
    for road in network.roads:
        roads.append(SourceRoad(road.points, road.ends, road.road_type, road.bridge))
        directions[road.ends] = road.direction
        ways.append(road.way_id)
    return roads, directions, ways


def _length(road: SourceRoad) -> int:
    """Return one link's length in whole metres, as its cost record carries it."""
    return max(1, round(sum(metres_between(a, b)
                            for a, b in zip(road.points, road.points[1:]))))


def _cheapest(roads, directions, start: str, end: str):
    """Return the cheapest permitted way sequence over the input network.

    This is the computation the disc readback is measured against: it walks
    the input positions and lengths, not the encoded frame.
    """
    graph = defaultdict(list)
    for ordinal, road in enumerate(roads):
        first, second = road.ends
        length = _length(road)
        if directions[road.ends] in ("both", "forward"):
            graph[first].append((second, ordinal, length))
        if directions[road.ends] in ("both", "reverse"):
            graph[second].append((first, ordinal, length))
    best = {start: 0}
    came = {}
    queue = [(0, start)]
    while queue:
        distance, node = heappop(queue)
        if node == end:
            break
        if distance > best.get(node, distance):
            continue
        for target, ordinal, length in graph.get(node, ()):
            step = distance + length
            if step < best.get(target, step + 1):
                best[target] = step
                came[target] = (node, ordinal)
                heappush(queue, (step, target))
    if end not in best:
        return None
    ways, nodes, node = [], [end], end
    while node != start:
        node, ordinal = came[node]
        ways.append(ordinal)
        nodes.append(node)
    ways.reverse()
    nodes.reverse()
    return {"metres": best[end], "ways": ways, "nodes": nodes}


def _endpoints(roads):
    """Return the two nodes of degree one, in ascending id order."""
    degree = defaultdict(int)
    for road in roads:
        degree[road.ends[0]] += 1
        degree[road.ends[1]] += 1
    leaves = sorted((name for name, count in degree.items() if count == 1), key=_key)
    if len(leaves) != 2:
        raise UnsupportedRecord(
            "the input needs exactly two dead ends to route between, and it has %d"
            % len(leaves))
    return leaves[0], leaves[1]


def _detour_way(network: OsmNetwork, roads, directions, start: str, end: str,
                drop):
    """Return the way the detour variant removes.

    An explicit way is refused unless it exists, lies on the normal cheapest
    route and can be removed without disconnecting the two dead ends; a way
    the route never used would make the detour pair repeat the normal one.
    Without an explicit way, the highest-numbered way on the cheapest route
    whose removal still leaves a route is removed, so the same input always
    produces the same detour.
    """
    shortest = _cheapest(roads, directions, start, end)
    if shortest is None:
        raise UnsupportedRecord("the input does not connect its two dead ends")
    if drop is not None:
        if not any(road.way_id == drop for road in network.roads):
            raise RecordFormatError("the input has no way %d" % drop)
        if drop not in {network.roads[index].way_id for index in shortest["ways"]}:
            raise UnsupportedRecord(
                "way %d is not on the cheapest route between the two dead ends, so the "
                "detour pair would repeat the normal build" % drop)
        rest = [road for road in network.roads if road.way_id != drop]
        left = [SourceRoad(r.points, r.ends, r.road_type, r.bridge) for r in rest]
        straight = {r.ends: r.direction for r in rest}
        if _cheapest(left, straight, start, end) is None:
            raise UnsupportedRecord(
                "removing way %d leaves no route between the two dead ends" % drop)
        return drop
    for way in sorted({network.roads[index].way_id for index in shortest["ways"]},
                      reverse=True):
        rest = [road for road in network.roads if road.way_id != way]
        left = [SourceRoad(r.points, r.ends, r.road_type, r.bridge) for r in rest]
        straight = {r.ends: r.direction for r in rest}
        if _cheapest(left, straight, start, end) is not None:
            return way
    raise UnsupportedRecord(
        "every way on the cheapest route is the only connection between the two dead ends")


def _locate(table: RegionTable, box, override) -> RegionKey:
    """Return the level-1 region that holds one authored extent."""
    if override is not None:
        if override not in table.regions:
            raise RecordFormatError("the pair has no route region %d/%d" % override)
        return override
    west, south, east, north = (int(round(value * ANGLE_UNITS)) for value in box)
    hits = [key for key, row in table.regions.items()
            if key[0] == 1 and row.bounds[0] <= west and row.bounds[2] >= east
            and row.bounds[1] <= south and row.bounds[3] >= north]
    if len(hits) != 1:
        raise UnsupportedRecord(
            "the authored extent spans %d level-1 route regions; keep it inside one or "
            "name the region with --region" % len(hits))
    return hits[0]


def _span_patches(selected, contents, row, original, frame, index_target, region_target):
    """Return the logical spans one variant rewrites."""
    changes = defaultdict(list)
    changes[region_target].append((row.start, original, frame))
    for (selector, entry, slot, _), authored in zip(selected, contents):
        if len(authored) > len(slot):
            raise UnsupportedRecord("the authored display parcel exceeds its template slot")
        record = bytearray(entry.record)
        for offset in INDEX_SIZE_OFFSETS:
            struct.pack_into(">H", record, offset, len(authored) // 32)
        changes[index_target].append((entry.index_offset, entry.record, bytes(record)))
        changes[entry.target].append((entry.offset, slot, authored.ljust(len(slot), b"\0")))
    return changes


def _gate(first: str, second: str, key, peers, patches, name: str) -> dict:
    """Validate the composed route target before anything is written.

    The overlay is the image the build is about to write: the replacement
    region frame and every boundary repair.  The existing validator reads it
    through its ordinary path, so a boundary fault stops the build here
    rather than after two images exist.
    """
    overlay = [(offset, replacement) for offset, _, replacement in patches]
    check = validate_route_region(first, second, key, patches=overlay, related=peers)
    _require_valid(check, f"the {name} build would not validate before writing")
    return check


def _require_valid(check, message):
    for region in (check, *check.get("related", ())):
        if region["issues"]:
            level, ordinal = region["region"]
            details = "; ".join(map(str, region["issues"][:6]))
            raise MediaFormatError(f"{message} in region {level}/{ordinal}: {details}")


def _readback(paths, key, row, authored, selected, contents, expected, seam, roads,
              directions, ways, link_ids, start, end, bbox, script, peers):
    """Reopen one finished pair and measure what it carries."""
    with ExitStack() as stack:
        pair, actual_script, manifest = open_install_pair(stack, *map(str, paths), COMMAND)
        if actual_script != script:
            raise MediaFormatError("the rebuilt pair carries a different install manifest")
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]
        target = manifest.target(TARGET)
        stored, _ = _read_target(discs, target, row.start, row.length)
        if stored != authored.frame:
            raise MediaFormatError("the rebuilt pair does not carry the authored route region")
        graph = decode_route_frame(stored, key)
        route = shortest_route(graph, authored.ordinal(start), authored.ordinal(end))
        if route is None:
            raise MediaFormatError(
                "the rebuilt pair carries no route between the two dead ends")
        ordinal_of = {link_ids[road.ends]: ways[index] for index, road in enumerate(roads)}
        route["ways"] = [ordinal_of[number] for number in route["ids"]]
        independent = _cheapest(roads, directions, start, end)
        wanted = [ways[index] for index in independent["ways"]] if independent else None
        if route["ways"] != wanted:
            raise MediaFormatError(
                "the disc route %s disagrees with the input graph %s"
                % (route["ways"], wanted))
        for (selector, entry, slot, _), authored in zip(selected, contents):
            value, _ = _read_target(discs, manifest.target(entry.target), entry.offset,
                                    len(authored))
            if value != authored:
                raise MediaFormatError("a rebuilt display parcel differs from its authoring")
        result = export_roads(str(paths[0]), discs=[str(paths[1])],
                              bbox=export_bounds(bbox, expected))
        verify_network(expected, seam, result)
        check = validate_route_region(str(paths[0]), str(paths[1]), key,
                                      selector=selected[0][0], related=peers)
        _require_valid(check, "the rebuilt pair did not validate")
    return {
        "route": route,
        "expected_way_order": wanted,
        "features": len(result["features"]),
        "seam_junctions": result["kiwi"]["coverage"]["seam_junctions"],
        "issues": check["issues"],
    }


def _distinct(variants, removed):
    """Return the two builds' route comparison, refusing an identical pair.

    Each variant is already required to agree with its own input graph, so
    this is the only place that compares them with each other: the removed
    way has to be on the normal route, has to be gone from the detour route,
    and the two way sequences have to differ.
    """
    normal = variants[NORMAL]["route"]
    detour = variants[DETOUR]["route"]
    if removed not in normal["ways"]:
        raise MediaFormatError(
            "the normal build does not use way %d, so the detour removes nothing"
            % removed)
    if removed in detour["ways"]:
        raise MediaFormatError(
            "the detour build still uses way %d, which it is meant to remove" % removed)
    if normal["ways"] == detour["ways"]:
        raise MediaFormatError(
            "both builds carry the same route %s, so the detour removed nothing"
            % (normal["ways"],))
    return {
        "way": removed,
        "normal_ways": normal["ways"],
        "detour_ways": detour["ways"],
        "normal_metres": normal["metres"],
        "detour_metres": detour["metres"],
        "shared_ids": sorted(set(normal["ids"]) & set(detour["ids"])),
    }


def build_osm_install(first: str, second: str, osm: str, out: str, *,
                      region=None, drop_way=None, preserve_layout: bool = False) -> dict:
    """Write the normal and detour install pairs of one OSM input."""
    output = Path(out).absolute()
    if os.path.lexists(output):
        raise FileExistsError(f"the destination already exists: {output}")
    network = load_osm(osm)
    fatal = [item for item in network.diagnostics if item.fatal]
    if fatal:
        raise UnsupportedRecord(
            "the input has %d unsupported statement%s that could change connectivity: %s"
            % (len(fatal), "" if len(fatal) == 1 else "s",
               "; ".join("%s (%s)" % (item.detail, ", ".join(item.ids)) for item in fatal[:6])))
    roads, directions, ways = _network(network)
    start, end = _endpoints(roads)
    removed = _detour_way(network, roads, directions, start, end, drop_way)
    alternative = remove_way(network, removed)
    blocked = [item for item in alternative.diagnostics if item.fatal]
    if blocked:
        raise UnsupportedRecord(
            "the detour input still carries an unsupported statement: %s"
            % blocked[0].detail)
    variants = ((NORMAL, roads, directions, ways),
                (DETOUR, *_network(alternative)))
    link_ids = {road.ends: LINK_BASE + index for index, road in enumerate(roads)}
    bbox = (min(p[0] for road in roads for p in road.points),
            min(p[1] for road in roads for p in road.points),
            max(p[0] for road in roads for p in road.points),
            max(p[1] for road in roads for p in road.points))
    report = {
        "command": COMMAND,
        "nodes": len({name for road in roads for name in road.ends}),
        "links": len(roads),
        "junctions": list(network.junctions),
        "diagnostics": [asdict(item) for item in network.diagnostics],
        "detour_way": removed,
        "variants": {},
    }
    with ExitStack() as stack, tempfile.TemporaryDirectory(
            dir=output.parent, prefix=".kiwi-osm-") as work:
        pair, script, manifest = open_install_pair(stack, first, second, COMMAND)
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]

        def read(name: str, at: int, count: int) -> bytes:
            return _read_target(discs, manifest.target(name), at, count)[0]

        index = ParcelIndex(lambda at, n: read(INDEX_TARGET, at, n),
                            manifest.target(INDEX_TARGET).size)
        if index.stride != PARCEL_STRIDE:
            raise UnsupportedRecord("expected the MMM+ parcel index layout")
        grid, selected = select_parcels(read, index, bbox)
        if len(selected) != 2:
            raise UnsupportedRecord(
                "the input covers %d display parcels, and the routed writer authors exactly "
                "two that share a seam" % len(selected))
        footprints = [item[3] for item in selected]
        slots = [item[2] for item in selected]
        table = RegionTable(lambda at, n: read(TARGET, at, n),
                            manifest.target(TARGET).size)
        key = _locate(table, _footprint_box(footprints, grid), region)
        row = table.region(key)
        template = read(TARGET, row.start, row.length)
        report["region"] = list(key)
        report["parcels"] = [asdict(item[0]) for item in selected]
        staged = []
        for name, variant_roads, variant_directions, variant_ways in variants:
            links = [RoutedLink(str(road.ends[0]), road.ends, road.points, road.road_type,
                                variant_directions[road.ends], link_ids[road.ends])
                     for road in variant_roads]
            authored = author_region(template, key, links)
            contents, seam, expected = author_routed_parcels(
                variant_roads, grid, footprints, slots, link_ids, region_ordinal=key[1])
            patches = _span_patches(selected, contents, row, template, authored.frame,
                                    INDEX_TARGET, TARGET)
            detached = disconnect_neighbors(read, index, grid, selected, patches,
                                            full_chain_header=True)
            repairs, boundary = detach_boundary(
                lambda at, count: read(TARGET, at, count), table, key)
            for offset, before, after in repairs:
                patches[TARGET].append((offset, before, after))
            peers = tuple(tuple(peer["region"]) for peer in boundary["peers"])
            gate = _gate(first, second, key, peers, patches[TARGET], name)
            edits = _volumes(discs, manifest, patches)
            directory = Path(work, name)
            directory.mkdir()
            paths = [directory / f"disc{index + 1}.iso" for index in range(2)]
            changed = _rebuild(discs, manifest, script, edits, paths, preserve_layout)
            measured = _readback(paths, key, row, authored, selected, contents,
                                 expected, seam, variant_roads, variant_directions,
                                 variant_ways, link_ids, start, end, bbox, changed, peers)
            report["variants"][name] = {
                "links": list(authored.links),
                "nodes": list(authored.nodes),
                "detached_boundary_arms": detached,
                "detached_boundary_links": boundary,
                "boundary_gate": {"issues": gate["issues"],
                                  "boundary_links_checked": gate["boundary_links_checked"],
                                  "upper_nodes_checked": gate["upper_nodes_checked"],
                                  "nodes": gate["nodes"], "costs": gate["costs"],
                                  "peer_regions": gate["peer_regions"],
                                  "rewritten_peers": [
                                      {field: check[field] for field in
                                       ("region", "boundary_links_checked", "upper_nodes_checked",
                                        "upper_links_checked", "issues")}
                                      for check in gate.get("related", ())]},
                "expected_route": measured["expected_way_order"],
                "route": measured["route"],
                "features": measured["features"],
                "seam_junctions": measured["seam_junctions"],
                "bytes": [path.stat().st_size for path in paths],
            }
            staged.append((name, paths))
        report["distinct"] = _distinct(report["variants"], removed)
        output.mkdir()
        published = []
        try:
            for name, paths in staged:
                directory = output / name
                directory.mkdir()
                for path in paths:
                    destination = directory / path.name
                    os.link(path, destination)
                    published.append(destination)
            (output / REPORT).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        except OSError:
            for path in published:
                path.unlink()
            raise
    return report
