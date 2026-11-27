# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the route half of a finished runtime DVD, without its builder.

A build report says what a writer meant to place; this module says what the
image carries, so a fixture can be checked against the medium itself rather
than against the run that produced it.  It opens the image through the
ordinary media layer, refuses anything that does not identify as an MMM
runtime DVD, walks the level-1 route table and decodes the frame it names.

A region is named outright or derived: with no key the level-1 row whose
bounds enclose every level-1 row is the one candidate, and an image where
no row or more than one row answers is refused rather than guessed at.  A
walk is the shortest chain of directed rows between two node ordinals, and
a missing route is a value here, because a fixture is allowed to name one.

What this does not model: the regulations and upper-node indices a node's
tail carries, the ranks a frame groups its rows by, the per-cost companion
table, which stays opaque bytes, and the weights a guest's solver applies
when two arms of a walk are the same length.  A walk is the shortest sum of
the lengths the cost records carry, with every access bit read as a gate:
it is a reading of the graph, not a prediction of the drive.
"""

from __future__ import annotations

from typing import Tuple

from .common import DiscImage, MediaFormatError, UnsupportedMedia
from .common.dvd_route import RouteFrame, RouteTable, decode_route_frame
from .common.errors import UnsupportedRecord
from .common.route_path import shortest_route
from .common.route_region import TARGET as ROUTE_TARGET, RegionKey
from .inspect import identify
from .profiles import mmm_dvd


def _owner(table: RouteTable) -> RegionKey:
    """Return the one level-1 region whose bounds hold every level-1 row."""
    boxes = [row.bounds for where, row in table.rows.items() if where[0] == 1]
    if not boxes:
        raise UnsupportedRecord("the route table carries no level-1 region")
    west, south = min(box[0] for box in boxes), min(box[1] for box in boxes)
    east, north = max(box[2] for box in boxes), max(box[3] for box in boxes)
    owners = table.containing((west, south, east, north), 1)
    if len(owners) != 1:
        raise UnsupportedRecord(
            "the level-1 route table has %d owning regions, not one" % len(owners))
    return owners[0]


def read_route_frame(image: str, key: RegionKey | None = None) -> Tuple[RegionKey, RouteFrame]:
    """Return one decoded level-1 route frame and the key it answers to.

    ``image`` is a finished runtime DVD and ``key`` names its region as
    ``(level, ordinal)``; without a key the frame is the one region that
    owns the whole level-1 table.  The bytes decoded are the span the
    region row allocates, so nothing here re-encodes them.

    The frame is checked against the row that named it: the level has to be
    one, and every coordinate it carries has to lie inside that row's
    bounds.  A frame that does not belong to its row is refused rather than
    reported, because every answer below it would describe another tile.
    """
    with DiscImage(image) as media:
        profile, _ = identify(media)
        if profile.key != mmm_dvd.MMM_DVD.key:
            raise UnsupportedMedia(
                "route readback reads an MMM runtime DVD, and the image identifies as %s"
                % profile.key)
        table = RouteTable(media.file_reader(ROUTE_TARGET), media.file_size(ROUTE_TARGET))
        chosen = _owner(table) if key is None else key
        if chosen[0] != 1:
            raise UnsupportedRecord(
                "route readback reads a level-1 region, and %d/%d is not one"
                % (chosen[0], chosen[1]))
        frame = decode_route_frame(table.frame(chosen), chosen)
        region = table.region(chosen)
        west, south, east, north = region.bounds
        for cell, x, y in frame.coordinates:
            latitude, longitude = frame.grid.position(cell, x, y)
            if not (west <= longitude <= east and south <= latitude <= north):
                raise MediaFormatError(
                    "the frame carries a coordinate outside the bounds of the row that "
                    "names it")
        return chosen, frame


def walk(frame: RouteFrame, start: int, goal: int) -> dict:
    """Return the shortest walk between two node ordinals of one frame.

    ``metres`` is ``None`` and both lists are empty when no chain of allowed
    rows joins the pair, which is a reading of the graph rather than a
    refusal.  A row that names another region is not part of the walk, so a
    pair joined only through a neighbouring tile reads as no route here.
    ``ids`` holds the link number of each cost record the walk travels and
    ``nodes`` the ordinals it passes through, endpoints included.
    """
    route = shortest_route(frame, start, goal)
    return {
        "from": start,
        "to": goal,
        "metres": None if route is None else route["metres"],
        "ids": [] if route is None else route["ids"],
        "nodes": [] if route is None else route["nodes"],
    }
