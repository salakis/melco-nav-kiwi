# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read-only validation of one MMM+ route region and its immediate contacts."""

from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

from .common.errors import RecordFormatError, UnsupportedRecord
from .common.manifest import inflate_volume, volume_layout
from .common.route_boundary import touches
from .common.route_connector import (
    DIRECTIONS, display_chains, metres_between, node_positions, region_payloads,
)
from .common.route_region import TARGET, RegionKey, RegionTable, RouteFrame, decode_route_frame
from .install import (
    InstallDisc, _disc_with, open_install_pair, read_parcel_slot,
)

COMMAND = "validate-route-region"


def _boundary_index(graph: RouteFrame) -> dict:
    index = defaultdict(set)
    if graph.coordinates:
        for link in graph.links:
            if link.region == graph.key[1] and graph.nodes[link.target].boundary:
                cost = graph.costs[link.cost]
                key = (link.node, graph.coordinates[link.target], cost.id, cost.difference, link.reverse)
                index[key].add((cost.forward, cost.reverse))
    return index


_touches = touches
"""The bounds predicate the boundary repair also uses, so both agree."""


DISPLAY_ACCESS = {0: (True, True), 1: (True, False), 2: (False, True)}


def _near(point: tuple[float, float], nodes) -> float:
    return min(metres_between(point, node) for node in nodes)


def _display_join(slot: bytes, graph: RouteFrame, positions: list,
                  tolerance: float) -> tuple[dict, list]:
    """Join one parcel's display chains to the selected region's cost records.

    The stock media agree on two rules, so they are checked here: a chain's
    direction code equals the access of every cost its link-ID span covers,
    and a chain whose span is one cost's identical span starts and ends on
    that cost's two route nodes.  Chains that cover several costs are drawn
    to their outer nodes and are only measured.  Chains whose spans belong
    to other regions are counted, not reported as faults.
    """
    grid, chains = display_chains(slot)
    issues = []
    matched = 0
    agree = 0
    elsewhere = 0
    identity = 0
    per_chain = []
    for chain in chains:
        if chain.link_id is None:
            continue
        span = (chain.link_id, chain.link_id + chain.difference)
        covered = [(index, cost) for index, cost in enumerate(graph.costs)
                   if cost.id <= span[1] and span[0] <= cost.last_id]
        start = grid.geojson_position(*chain.points[0])
        end = grid.geojson_position(*chain.points[-1])
        record = {"chain": list(chain.address), "span": list(span),
                  "direction": DIRECTIONS[chain.direction], "costs": len(covered)}
        per_chain.append(record)
        if not covered:
            elsewhere += 1
            continue
        for index, cost in covered:
            matched += 1
            context = {"chain": list(chain.address), "link_id": cost.id,
                       "difference": cost.difference}
            access = DISPLAY_ACCESS.get(chain.direction)
            if access is None:
                issues.append({"kind": "display_direction", "direction": chain.direction,
                               **context})
            elif access != (cost.forward, cost.reverse):
                issues.append({"kind": "display_access",
                               "direction": DIRECTIONS[chain.direction], **context})
            else:
                agree += 1
        edges = [(index, cost, next((item for item in graph.links if item.cost == index),
                                    None)) for index, cost in covered]
        if len(covered) == 1:
            index, cost, edge = edges[0]
            if edge is not None and positions and span == (cost.id, cost.last_id):
                identity += 1
                record["identity"] = True
                if edge.target >= len(positions):
                    issues.append({"kind": "display_geometry", "chain": list(chain.address),
                                   "link_id": cost.id, "difference": cost.difference})
                    continue
                source, target = positions[edge.node], positions[edge.target]
                error = min(max(metres_between(start, source), metres_between(end, target)),
                            max(metres_between(start, target), metres_between(end, source)))
                record["endpoint_m"] = round(error, 2)
                if error > tolerance:
                    issues.append({"kind": "display_geometry", "error_m": round(error, 2),
                                   "tolerance_m": tolerance, "chain": list(chain.address),
                                   "link_id": cost.id, "difference": cost.difference})
        elif positions:
            outer = []
            for index, cost, edge in (edges[0], edges[-1]):
                if edge is None or edge.target >= len(positions):
                    continue
                outer.extend((positions[edge.node], positions[edge.target]))
            if outer:
                record["endpoint_m"] = round(min(_near(start, outer), _near(end, outer)), 2)
    report = {"chains": len(chains), "chains_with_link_id": sum(
        1 for chain in chains if chain.link_id is not None), "identity_chains": identity,
        "chains_elsewhere": elsewhere, "costs_matched": matched, "access_agree": agree,
        "tolerance_m": tolerance, "links": per_chain}
    return report, issues


def _cost_index(graph: RouteFrame) -> dict:
    return {(link.node, link.slot): graph.costs[link.cost] for link in graph.links}


def _validate(table: RegionTable, key: RegionKey, candidate: bytes | None,
              display: dict | None = None) -> dict:
    row = table.region(key)

    @lru_cache(maxsize=None)
    def load(region: RegionKey) -> RouteFrame:
        entry = table.region(region)
        content = table.read(entry.start, entry.length)
        return decode_route_frame(content, region)

    stock = load(key)
    selected = stock if candidate is None else decode_route_frame(candidate, key)
    issues = []
    limits = set()
    peers = {other for other, entry in table.regions.items()
             if other[0] == key[0] and other != key and _touches(row.bounds, entry.bounds)}
    peers.update((key[0], e.region) for g in (stock, selected) for e in g.links
                 if e.region != key[1])
    graphs = {key: selected}
    for other in sorted(peers):
        try:
            graphs[other] = load(other)
        except RecordFormatError as error:
            issues.append({"kind": "peer_region", "region": other, "detail": str(error)})
    indexes = {other: _boundary_index(g) for other, g in graphs.items()}
    boundary_checks = 0
    for source, graph in graphs.items():
        for edge in graph.links:
            target = source[0], edge.region
            if source == target or key not in (source, target):
                continue
            boundary_checks += 1
            context = {"region": source, "node": edge.node, "link": edge.slot,
                       "peer": target, "peer_node": edge.target}
            dest = graphs.get(target)
            if dest is None or edge.target >= len(dest.nodes):
                issues.append({"kind": "boundary_destination", **context})
                continue
            if not graph.coordinates or not dest.coordinates:
                issues.append({"kind": "boundary_coordinates", **context})
                continue
            cost = graph.costs[edge.cost]
            join = (edge.target, graph.coordinates[edge.node], cost.id, cost.difference, not edge.reverse)
            choices = indexes[target].get(join)
            if not choices:
                issues.append({"kind": "boundary_link_span", "link_id": cost.id,
                               "difference": cost.difference, **context})
            elif (cost.forward, cost.reverse) not in choices:
                issues.append({"kind": "boundary_access", "link_id": cost.id, **context})

    ancestors = []
    here = key
    while (upper := table.parent(here)) is not None:
        ancestors.append(upper)
        here = upper
    upper_checks = 0
    upper_link_checks = 0
    source_costs = _cost_index(selected)
    parent_costs = {parent: _cost_index(load(parent)) for parent in ancestors}
    for i, node in enumerate(selected.nodes):
        for tier, upper in enumerate(node.upper):
            upper_checks += 1
            parent = ancestors[tier] if tier < len(ancestors) else None
            parent_nodes = load(parent).nodes if parent else ()
            context = {"region": key, "node": i, "parent": parent, "parent_node": upper.node}
            if upper.node >= len(parent_nodes):
                issues.append({"kind": "upper_node", **context})
                continue
            for parent_slot, slot in enumerate(upper.links):
                if slot == 15:
                    continue
                upper_link_checks += 1
                lower_cost = source_costs.get((i, slot))
                upper_cost = parent_costs[parent].get((upper.node, parent_slot))
                link_context = {"link": slot, "parent_link": parent_slot, **context}
                if lower_cost is None or upper_cost is None:
                    issues.append({"kind": "upper_link", **link_context})
                elif not upper_cost.id <= lower_cost.id <= lower_cost.last_id <= upper_cost.last_id:
                    issues.append({"kind": "upper_link_span", **link_context})

    display_report = None
    if display is not None:
        selected_bytes = table.read(row.start, row.length) if candidate is None else candidate
        positions = node_positions(selected, region_payloads(selected_bytes)["coordinates"])
        display_report, display_issues = _display_join(
            display["slot"], selected, positions, display["tolerance"])
        issues.extend(display_issues)
        limits.discard("display records and links from regions outside the reported peers")
        limits.add("display chains without a link ID and chains of other parcels")

    if any(n.opaque_tail for n in selected.nodes):
        limits.add("variant node suffixes are bounded and opaque")
    if any(name.startswith("extension_") for name in selected.frames):
        limits.add("vendor extension payload semantics")
    limits.update(("retained links from lower levels and implicit upper-link mappings",))
    removed = sorted({(c.id, c.last_id) for c in stock.costs}
                     - {(c.id, c.last_id) for c in selected.costs})
    return {
        "region": key, "candidate": candidate is not None,
        "nodes": len(selected.nodes), "directed_links": len(selected.links),
        "costs": len(selected.costs), "frames": selected.frames,
        "peer_regions": sorted(peers), "ancestor_regions": ancestors,
        "boundary_links_checked": boundary_checks, "upper_nodes_checked": upper_checks,
        "upper_links_checked": upper_link_checks,
        "stock_cost_spans_absent": len(removed), "sample_absent_stock_cost_spans": removed[:16],
        "issues": issues, "limits": sorted(limits),
        **({"display": display_report} if display_report is not None else {}),
    }


def validate_route_region(first: str, second: str, region: RegionKey,
                          candidate_path: str | None = None, *,
                          selector=None, display_tolerance: float = 30.0,
                          patches=None, related: tuple[RegionKey, ...] = ()) -> dict:
    """Read an MMM+ pair and optionally check one replacement frame in memory.

    With a parcel selector the check also joins the parcel's display chains
    to the region's cost records: their link-ID spans, their direction and
    access, and the two endpoints of each owned link.

    ``patches`` is a sequence of ``(offset, bytes)`` overlays applied to the
    route target as it is read, so a caller can validate the image it is
    about to write instead of the one still on the disc: the replacement
    region and every boundary repair reach the same reader this way.
    ``related`` selects additional regions to validate against the same target.
    """
    overlay = sorted(((at, bytes(value)) for at, value in patches or ()), key=lambda e: e[0])
    with ExitStack() as stack:
        pair, _, manifest = open_install_pair(stack, first, second, COMMAND)
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]
        target = manifest.target(TARGET)

        @lru_cache(maxsize=8)
        def volume_data(index: int) -> bytes:
            volume = target.volumes[index]
            owner = _disc_with(discs, volume.name, target, index)
            return inflate_volume(owner.volume_bytes(volume.name), volume)

        def read(offset: int, length: int) -> bytes:
            data = bytearray(b"".join(volume_data(i)[start:start + count]
                                      for i, _, start, count in volume_layout(
                                          target, offset, length)))
            for at, value in overlay:
                if at >= offset + length:
                    break
                low, high = max(at, offset), min(at + len(value), offset + length)
                if low < high:
                    data[low - offset:high - offset] = value[low - at:high - at]
            return bytes(data)

        table = RegionTable(read, target.size)
        candidate = None
        if candidate_path is not None:
            limit = table.region(region).length
            with Path(candidate_path).open("rb") as handle:
                candidate = handle.read(limit + 1)
            if len(candidate) > limit:
                raise RecordFormatError("candidate exceeds its route-region allocation")
        display = None
        if selector is not None:
            entry, slot = read_parcel_slot(discs, manifest, selector)
            display = {"slot": slot, "tolerance": display_tolerance,
                       "target": entry.target, "offset": entry.offset}
        report = _validate(table, region, candidate, display)
        if related:
            report["related"] = [_validate(table, key, None) for key in related]
        return report
