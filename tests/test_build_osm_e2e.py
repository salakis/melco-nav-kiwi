# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""One end-to-end run of ``build-osm-install`` over a routed MMM+ pair.

The fixture (``_routed``) is one synthetic two-disc installation set: a route
target with a level-1 region to replace and one neighbouring level-1 region
that holds a boundary row into it, a parcel index naming exactly two display
slots that share a seam, and the parcel file those slots live in.  The input
is a small ``.osm`` ladder: two arms between the same two dead ends, the
short one crossing the seam, plus one arm the cheapest route never uses.

The command is run twice.  The first run writes the normal pair and an
automatic detour pair; the second names the off-route way and must be
refused before it creates anything.  Both written pairs are then reopened
from disk only - the route frame, the repaired neighbour and the display
parcels are decoded from the volumes the discs carry, never from the
``build.json`` the command also writes - and the cheapest route, the seam
junction and the validator are measured on what is actually there.
"""

from __future__ import annotations

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

import _routed

from melco_nav_kiwi import cli
from melco_nav_kiwi.build_osm import DETOUR, LINK_BASE, NORMAL
from melco_nav_kiwi.common.display_roads import (
    SourceRoad, author_routed_parcels, export_bounds, select_parcels, verify_network,
)
from melco_nav_kiwi.common.osm import drop_way, load_osm
from melco_nav_kiwi.common.parcel_index import INDEX_TARGET, ParcelIndex
from melco_nav_kiwi.common.route_region import (
    TARGET, RegionTable, decode_route_frame, shortest_route,
)
from melco_nav_kiwi.export import export_roads
from melco_nav_kiwi.install import open_install_pair, read_install_range
from melco_nav_kiwi.route_validate import validate_route_region

COMMAND = "build-osm-install"
INSTALLED = (TARGET, INDEX_TARGET, _routed.PARCEL_TARGET)


def roads_of(network):
    """Return the display roads the command authors from one input network."""
    return [SourceRoad(road.points, road.ends, road.road_type, road.bridge)
            for road in network.roads]


def reopen(stack, first, second):
    """Reopen one written pair and return each installed file it is meant to hold."""
    pair, _script, manifest = open_install_pair(stack, str(first), str(second), COMMAND)
    files = {}
    for name in INSTALLED:
        data, _ = read_install_range(str(first), pair[0], [str(second)], name, 0,
                                     manifest.target(name).size)
        files[name] = data
    return files


def route_frame(files, key):
    """Return the region table and the decoded frame the target holds for one key."""
    table = RegionTable(lambda at, count: files[TARGET][at:at + count], len(files[TARGET]))
    row = table.region(key)
    return table, decode_route_frame(files[TARGET][row.start:row.start + row.length], key)


class BuildOsmInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.pair = _routed.install_pair(self.work)
        self.osm = self.work / "map.osm"
        self.osm.write_text(_routed.osm_document(), encoding="utf-8")
        self.output = self.work / "built"

    def run_cli(self, *extra, out=None):
        stdout, stderr = StringIO(), StringIO()
        arguments = [COMMAND, str(self.pair.first), str(self.pair.second),
                     "--osm", str(self.osm), "--out", str(out or self.output), *extra]
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = cli.main(arguments)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_a_routed_pair_is_authored_repaired_and_reopened(self) -> None:
        status, out, err = self.run_cli()
        self.assertEqual((status, err), (0, ""))
        report = json.loads(out)
        self.assertEqual(report["region"], list(_routed.REGION))
        self.assertEqual(report["detour_way"], _routed.DROPPED)
        variants = report["variants"]
        self.assertEqual(sorted(variants), [DETOUR, NORMAL])
        for name in (NORMAL, DETOUR):
            boundary = variants[name]["detached_boundary_links"]
            self.assertGreaterEqual(boundary["references"], 1)
            self.assertEqual([peer["region"] for peer in boundary["peers"]],
                             [list(_routed.PEER)])
            checks = variants[name]["boundary_gate"]["rewritten_peers"]
            self.assertEqual([(row["region"], row["issues"]) for row in checks],
                             [(list(_routed.PEER), [])])
            self.assertEqual(variants[name]["seam_junctions"], _routed.SEAM_JUNCTIONS)

        # The off-route way is on the long arm, so naming it cannot leave a
        # detour: the command refuses before it creates anything.
        refused = self.work / "refused"
        status, out, err = self.run_cli("--drop-way", str(_routed.OFF_ROUTE), out=refused)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("not on the cheapest route", err)
        self.assertFalse(refused.exists())

        network = load_osm(str(self.osm))
        link_of = {road.way_id: LINK_BASE + index for index, road in enumerate(network.roads)}
        wanted = {name: [link_of[way] for way in ways] for name, ways in
                  ((NORMAL, _routed.SHORTEST), (DETOUR, _routed.DETOUR))}
        roads = {NORMAL: roads_of(network),
                 DETOUR: roads_of(drop_way(network, _routed.DROPPED))}
        ordinals = {name: rank for rank, name in enumerate(sorted(
            {end for road in network.roads for end in road.ends}, key=int))}
        bbox = (min(point[0] for road in network.roads for point in road.points),
                min(point[1] for road in network.roads for point in road.points),
                max(point[0] for road in network.roads for point in road.points),
                max(point[1] for road in network.roads for point in road.points))

        with ExitStack() as stack:
            stock_files = reopen(stack, self.pair.first, self.pair.second)
        _table, stock_peer = route_frame(stock_files, _routed.PEER)

        routes, metres = {}, {}
        for name in (NORMAL, DETOUR):
            directory = self.output / name
            paths = [directory / "disc1.iso", directory / "disc2.iso"]
            self.assertEqual([path.is_file() for path in paths], [True, True])
            with ExitStack() as stack:
                files = reopen(stack, *paths)
                _table, frame = route_frame(files, _routed.REGION)
                walk = shortest_route(frame, ordinals[str(_routed.DEAD_ENDS[0])],
                                      ordinals[str(_routed.DEAD_ENDS[1])])
                self.assertIsNotNone(walk)
                self.assertEqual(walk["ids"], wanted[name])
                self.assertEqual(len(frame.nodes), len(ordinals))
                routes[name], metres[name] = walk["ids"], walk["metres"]

                # The boundary repair ran on the pair, not only in the report.
                _table, peer = route_frame(files, _routed.PEER)
                self.assertEqual(len(peer.links), len(stock_peer.links) - 1)
                self.assertEqual(peer.nodes[0].links, stock_peer.nodes[0].links - 1)
                self.assertFalse([link for link in peer.links
                                  if link.region == _routed.REGION[1]])

                # The seam, read with the writer's own display helpers.
                index = ParcelIndex(lambda at, count: files[INDEX_TARGET][at:at + count],
                                    len(files[INDEX_TARGET]))
                grid, selected = select_parcels(
                    lambda target, at, count: files[target][at:at + count], index, bbox)
                _frames, seam, expected = author_routed_parcels(
                    roads[name], grid, [item[3] for item in selected],
                    [item[2] for item in selected],
                    {road.ends: link_of[road.way_id] for road in network.roads},
                    region_ordinal=_routed.REGION[1])
                self.assertEqual(seam, _routed.SEAM_JUNCTIONS)
                result = export_roads(str(paths[0]), discs=[str(paths[1])],
                                      bbox=export_bounds(bbox, expected))
                verify_network(expected, seam, result)
                self.assertEqual(result["kiwi"]["coverage"]["seam_junctions"], seam)
                self.assertEqual(len(result["features"]), len(roads[name]))

                check = validate_route_region(str(paths[0]), str(paths[1]),
                                              _routed.REGION, selector=selected[0][0])
                self.assertEqual(check["issues"], [])
                self.assertEqual(check["nodes"], len(frame.nodes))
                self.assertEqual([list(peer) for peer in check["peer_regions"]],
                                 [list(_routed.PEER)])
                self.assertEqual(check["display"]["chains_elsewhere"], 0)
                # Only the slot of the connector selector is joined, so the
                # count is the arms the first parcel carries for this variant.
                self.assertEqual(check["display"]["identity_chains"], len([
                    road for road in roads[name]
                    if all(point[0] * _routed.ANGLE_UNITS <= _routed.CELL
                           for point in road.points)]))

        self.assertNotEqual(routes[NORMAL], routes[DETOUR])
        self.assertGreater(metres[DETOUR], metres[NORMAL])
        self.assertIn(link_of[_routed.DROPPED], routes[NORMAL])
        self.assertNotIn(link_of[_routed.DROPPED], routes[DETOUR])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
