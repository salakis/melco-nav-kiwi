# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Walk a decoded route frame as a directed graph.

A frame stores one directed row per direction and one cost record per
link, so travel from one node to another is possible when the row exists
*and* the cost record allows that direction: the row that follows the
display shape needs the forward bit, the row flagged as its reverse needs
the reverse bit.  Both bits are set on almost every sampled record, and a
record with one cleared keeps both rows, so the bit is the gate rather
than the row's presence.
"""

from __future__ import annotations

from heapq import heappop, heappush
from typing import Dict, List, Optional, Tuple

from .dvd_route import RouteFrame
from .errors import RecordFormatError


def allowed(row, cost) -> bool:
    """Say whether one directed row may be travelled."""
    return cost.forward if not row.reverse else cost.reverse


def edges(frame: RouteFrame) -> List[Tuple[int, int, int, bool]]:
    """Return every row as ``(owner, target, cost ordinal, allowed)``."""
    return [(row.node, row.target, row.cost, allowed(row, frame.cost(row.cost)))
            for row in frame.links if row.region == frame.key[1]]


def shortest_route(frame: RouteFrame, start: int, goal: int) -> Optional[dict]:
    """Return the cheapest route between two node ordinals, or ``None``.

    The cost of an edge is the length its record carries, in metres, which
    is what an arm of the authored network sums to.  Ties break on the
    node ordinal so a rebuilt frame always answers the same way.
    """
    if not (0 <= start < len(frame.nodes) and 0 <= goal < len(frame.nodes)):
        raise RecordFormatError("a route endpoint is outside the node frame")
    graph: Dict[int, List[Tuple[int, int]]] = {}
    for owner, target, ordinal, usable in edges(frame):
        if usable:
            graph.setdefault(owner, []).append((target, ordinal))
    best = {start: 0}
    came: Dict[int, Tuple[int, int]] = {}
    queue = [(0, start)]
    while queue:
        distance, node = heappop(queue)
        if node == goal:
            break
        if distance > best.get(node, distance):
            continue
        for target, ordinal in graph.get(node, ()):
            step = distance + frame.costs[ordinal].metres
            if step < best.get(target, step + 1):
                best[target] = step
                came[target] = (node, ordinal)
                heappush(queue, (step, target))
    if goal not in best:
        return None
    ordinals, nodes, node = [], [goal], goal
    while node != start:
        node, ordinal = came[node]
        ordinals.append(ordinal)
        nodes.append(node)
    ordinals.reverse()
    nodes.reverse()
    return {
        "metres": best[goal],
        "cost_ordinals": ordinals,
        "ids": [frame.costs[ordinal].number for ordinal in ordinals],
        "nodes": nodes,
    }
