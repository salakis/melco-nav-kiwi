# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Command line interface for the KIWI map tools.

``melco-nav-kiwi inspect`` identifies one or more disc images.  Every
input is processed even when an earlier one fails; the exit status is
nonzero when any input did.  ``melco-nav-kiwi extract`` writes one byte
range of a logical map file, either from a root-level file on a runtime
DVD or from the compressed install volumes of an MMM+ disc set, and
``melco-nav-kiwi demo`` generates a synthetic parcel, edits it and writes
both parcel binaries and both views to a directory the caller names.
``melco-nav-kiwi remaster`` rebuilds and verifies an MMM+ install disc.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Dict, List, Optional, Sequence

from . import __version__
from .branch_edit import COMMAND as ADD_BRANCH, add_branch, show_branch
from .build_osm import COMMAND as BUILD_OSM_INSTALL, build_osm_install
from .connector_edit import COMMAND as ADD_CONNECTOR, add_route_connector
from .common import MediaError
from .common.parcel_index import ParcelSelector
from .demo import format_demo, run_demo
from .display_map import COMMAND as BUILD_DISPLAY_MAP, build_display_map
from .dvd_display import COMMAND as BUILD_DISPLAY_DVD, build_display_dvd
from .edit import MAP_TARGETS, ShapeSelector, edit_road, show_shape
from .export import export_roads
from .extract import extract_range, format_extract
from .inspect import format_report, inspect_image
from .remaster import remaster_image
from .route_readback import read_route_frame, walk as read_walk
from .route_validate import COMMAND as VALIDATE_ROUTE_REGION, validate_route_region

READ_ROUTE_FRAME = "read-route-frame"
ADD_ROUTE_UPPER_LEVEL = "add-route-upper-level"

EXIT_OK = 0
EXIT_IMAGE_FAILED = 1
EXIT_EXTRACT_FAILED = 1
EXIT_DEMO_FAILED = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="melco-nav-kiwi",
        description="KIWI format documentation and tools for inspecting and editing Melco map media.",
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + __version__
    )
    commands = parser.add_subparsers(dest="command", required=True)

    inspect = commands.add_parser(
        "inspect",
        help="identify the media profile of disc images",
        description=(
            "Read the UDF directory and catalog metadata of each image and "
            "report its media profile."
        ),
    )
    inspect.add_argument(
        "--json", action="store_true",
        help="write one JSON array for all images instead of text",
    )
    inspect.add_argument(
        "images", metavar="IMAGE", nargs="+",
        help="disc image, for example an ISO file",
    )

    extract = commands.add_parser(
        "extract",
        help="write one byte range of a logical map file",
        description=(
            "Read a byte range of one logical map file and write it to PATH. "
            "Without --disc the range comes from a root-level file on an MMM "
            "runtime DVD. With --disc the range is assembled from the "
            "compressed install volumes of an MMM+ disc set."
        ),
    )
    extract.add_argument(
        "image", metavar="IMAGE", help="disc image, for example an ISO file",
    )
    extract.add_argument(
        "file", metavar="FILE",
        help="logical map file, for example REGION.KWI or 0.1",
    )
    extract.add_argument(
        "--offset", metavar="N", type=int, required=True,
        help="byte offset inside the logical file",
    )
    extract.add_argument(
        "--length", metavar="N", type=int, required=True,
        help="number of bytes to write",
    )
    extract.add_argument(
        "--out", metavar="PATH", required=True,
        help="destination file for the extracted bytes",
    )
    extract.add_argument(
        "--disc", metavar="IMAGE", action="append", default=[],
        help=(
            "companion MMM+ installation image holding part of the install "
            "volumes; repeat it once per disc of the set"
        ),
    )

    export = commands.add_parser(
        "export-roads", help="write indexed roads to GeoJSON on stdout",
    )
    export.add_argument("image", metavar="IMAGE")
    export.add_argument("--disc", metavar="IMAGE", action="append", default=[],
                        help="the other image of a two-disc MMM+ installation set")
    selection = export.add_mutually_exclusive_group(required=True)
    selection.add_argument("--parcel", nargs=3, type=int, metavar=("SET", "BLOCK", "SLOT"),
                           help="zero-based indices from PAR_MNG.ME")
    selection.add_argument("--bbox", nargs=4, type=float, metavar=("WEST", "SOUTH", "EAST", "NORTH"),
                           help="geographic bounds in decimal degrees")
    export.add_argument("--subslot", type=int, help="zero-based slot in a four-way split parcel")

    remaster = commands.add_parser(
        "remaster", help="rebuild and verify one MMM+ installation ISO",
    )
    remaster.add_argument("image", metavar="IMAGE", help="source installation disc")
    remaster.add_argument(
        "--out", metavar="ISO", required=True, help="new output image path",
    )

    edit = commands.add_parser(
        "edit-road", help="export or reshape one link on a two-disc MMM+ set",
    )
    edit.add_argument("first", metavar="IMAGE")
    edit.add_argument("second", metavar="IMAGE")
    edit.add_argument("--target", choices=MAP_TARGETS, required=True)
    edit.add_argument("--parcel-offset", type=int, required=True,
                      help="parcel byte offset in the installed target")
    edit.add_argument("--class", type=int, dest="display_class", required=True,
                      help="zero-based display class")
    edit.add_argument("--chain", type=int, required=True, help="zero-based chain in the class")
    edit.add_argument("--link", type=int, required=True, help="zero-based link in the chain")
    action = edit.add_mutually_exclusive_group(required=True)
    action.add_argument("--show", action="store_true", help="print the selected link as GeoJSON")
    action.add_argument("--geojson", metavar="FILE", help="replacement LineString")
    edit.add_argument("--out", metavar="DIR", help="new directory for the two edited ISOs")

    branch = commands.add_parser(
        ADD_BRANCH, help="add one display road to an indexed MMM+ parcel",
    )
    branch.add_argument("first", metavar="IMAGE")
    branch.add_argument("second", metavar="IMAGE")
    branch.add_argument("--parcel", nargs=3, type=int, required=True,
                        metavar=("SET", "BLOCK", "SLOT"),
                        help="zero-based indices from PAR_MNG.ME")
    branch.add_argument("--subslot", type=int, help="zero-based slot in a split parcel")
    branch.add_argument("--junction", nargs=3, type=int, required=True,
                        metavar=("CLASS", "CHAIN", "NODE"), help="zero-based junction anchor")
    action = branch.add_mutually_exclusive_group(required=True)
    action.add_argument("--show", action="store_true", help="report the parcel and anchor as JSON")
    action.add_argument("--geojson", metavar="FILE", help="eight-position LineString to append")
    branch.add_argument("--out", metavar="DIR", help="new directory for the two authored ISOs")
    branch.add_argument("--preserve-layout", action="store_true",
                        help="copy optical extents in place when the updated files fit")

    connector = commands.add_parser(
        ADD_CONNECTOR,
        help="add one routed connector between two stock MMM+ road nodes",
    )
    connector.add_argument("first", metavar="IMAGE")
    connector.add_argument("second", metavar="IMAGE")
    connector.add_argument("--region", nargs=2, type=int, required=True,
                           metavar=("LEVEL", "ORDINAL"), help="route region to extend")
    connector.add_argument("--parcel", nargs=3, type=int, required=True,
                           metavar=("SET", "BLOCK", "SLOT"),
                           help="zero-based indices from PAR_MNG.ME")
    connector.add_argument("--subslot", type=int, help="zero-based slot in a split parcel")
    connector.add_argument("--geojson", metavar="FILE", required=True,
                           help="one connector LineString with from_node and to_node")
    connector.add_argument("--out", metavar="DIR", required=True,
                           help="new directory for the two edited ISOs")
    connector.add_argument("--display-class", type=int,
                           help="zero-based display class; defaults to the source anchor's class")
    connector.add_argument("--tolerance", type=float, default=25.0,
                           metavar="METRES", help="maximum snap error for the two nodes")
    connector.add_argument("--template-cost", type=int, metavar="ORDINAL",
                           help="cost record whose encodings the connector copies")
    connector.add_argument("--preserve-layout", action="store_true",
                           help="copy optical extents in place when the updated files fit")

    build = commands.add_parser(
        BUILD_DISPLAY_MAP, help="author two adjacent MMM+ display parcels from GeoJSON",
    )
    build.add_argument("first", metavar="IMAGE")
    build.add_argument("second", metavar="IMAGE")
    build.add_argument("--geojson", metavar="FILE", required=True,
                       help="road FeatureCollection with explicit endpoint IDs")
    build.add_argument("--out", metavar="DIR", required=True,
                       help="new directory for the two authored ISOs")
    build.add_argument("--preserve-layout", action="store_true",
                       help="copy optical extents in place when the updated files fit")

    dvd = commands.add_parser(
        BUILD_DISPLAY_DVD, help="author two adjacent display parcels on an MMM runtime DVD",
    )
    dvd.add_argument("image", metavar="IMAGE")
    dvd.add_argument("--geojson", metavar="FILE", required=True,
                     help="road FeatureCollection with explicit endpoint IDs")
    dvd.add_argument("--out", metavar="ISO",
                     help="new runtime DVD image path; required unless --dry-run is given")
    dvd.add_argument("--allocate-sectors", action="store_true",
                     help=("grow a map file past its last allocated sector when the authored "
                           "payload no longer fits the final sector padding"))
    dvd.add_argument("--dry-run", action="store_true",
                     help="compute and print the build report without writing an image")

    readback = commands.add_parser(
        READ_ROUTE_FRAME,
        help="read the route half of a finished runtime DVD without its builder")
    readback.add_argument("image", metavar="IMAGE")
    readback.add_argument("--region", type=int, nargs=2, metavar=("LEVEL", "ORDINAL"),
                          help=("the route region to read; without it the level-1 row that "
                                "encloses every other one must be unique"))
    readback.add_argument("--walk", nargs=2, type=int, metavar=("FROM", "TO"),
                          help="also report the cheapest directed walk between two node ordinals")

    route = commands.add_parser(VALIDATE_ROUTE_REGION,
                                help="check an MMM+ route region and its boundary references")
    route.add_argument("first", metavar="IMAGE")
    route.add_argument("second", metavar="IMAGE")
    route.add_argument("--region", type=int, nargs=2, required=True, metavar=("LEVEL", "ORDINAL"))
    route.add_argument("--candidate", metavar="FILE", help="check a raw replacement frame in memory")
    route.add_argument("--parcel", nargs=3, type=int, metavar=("SET", "BLOCK", "SLOT"),
                       help="also join this parcel's display chains to the region")
    route.add_argument("--subslot", type=int, help="zero-based slot in a split parcel")
    route.add_argument("--display-tolerance", type=float, default=30.0, metavar="METRES",
                       help="maximum distance between a chain end and its route node")

    upper = commands.add_parser(
        ADD_ROUTE_UPPER_LEVEL,
        help="give a generated level-1 route region a mirrored level-2 network",
        description=(
            "Read a REGION.KWI whose level-1 region carries a generated network, write "
            "its level-2 parent as a mirror of that network with upper-node rows on "
            "level 1, and lay both regions out as cell-aligned square blocks of standard "
            "cells with matching coordinate grids."
        ),
    )
    upper.add_argument("source", metavar="REGION.KWI")
    upper.add_argument("output", metavar="OUT")
    upper.add_argument("--region", type=int, nargs=2, default=(1, 0), metavar=("LEVEL", "ORDINAL"),
                       help="level-1 region that carries the network (default 1 0)")

    osm_install = commands.add_parser(
        BUILD_OSM_INSTALL,
        help="build a routed MMM+ install pair, and its detour, from OSM XML",
        description=(
            "Replace one level-1 route region and the two display parcels it covers "
            "with a network compiled from OSM XML, write the normal pair and a detour "
            "pair with one connection removed, reopen both pairs and check their "
            "geometry, seam and route."
        ),
    )
    osm_install.add_argument("first", metavar="IMAGE")
    osm_install.add_argument("second", metavar="IMAGE")
    osm_install.add_argument("--osm", metavar="FILE", required=True,
                             help="OpenStreetMap XML input")
    osm_install.add_argument("--out", metavar="DIR", required=True,
                             help="new directory for both installation pairs")
    osm_install.add_argument("--region", type=int, nargs=2, metavar=("LEVEL", "ORDINAL"),
                             help=("route region to replace instead of the one the authored "
                                   "extent selects"))
    osm_install.add_argument("--drop-way", type=int, metavar="ID",
                             help="way the detour variant removes")
    osm_install.add_argument("--preserve-layout", action="store_true",
                             help=("copy optical extents in place when the updated volumes "
                                   "fit"))

    demo = commands.add_parser(
        "demo",
        help="generate a synthetic parcel, edit it and render both views",
        description=(
            "Generate a fictional T-junction parcel, check its byte-exact "
            "round trip, add one connected road, decode the edited bytes and "
            "write both parcels and both views to DIR."
        ),
    )
    demo.add_argument(
        "--out", metavar="DIR", required=True,
        help="directory for the two parcel binaries and the two views",
    )
    return parser


def _failure(path: str, error: Exception) -> Dict[str, object]:
    entry: Dict[str, object] = {
        "image": path,
        "status": "error",
        "error": str(error),
    }
    details = getattr(error, "details", None)
    if details:
        entry["details"] = details
    return entry


def _diagnose(path: str, error: Exception) -> None:
    print("%s: %s" % (path, error), file=sys.stderr)
    details = getattr(error, "details", None) or {}
    families = details.get("loader_families")
    if families:
        print("  loader families: %s" % ", ".join(families), file=sys.stderr)
    for key, missing in (details.get("unmet_requirements") or {}).items():
        if missing:
            print("  %s still needs %s" % (key, ", ".join(missing)),
                  file=sys.stderr)


def inspect_command(paths: Sequence[str], as_json: bool) -> int:
    reports: List[Dict[str, object]] = []
    failed = False
    for path in paths:
        try:
            reports.append(inspect_image(path))
        except (OSError, MediaError) as error:
            failed = True
            reports.append(_failure(path, error))
            _diagnose(path, error)
    if as_json:
        print(json.dumps(reports, indent=2))
    else:
        for report in reports:
            if report["status"] == "ok":
                print("\n".join(format_report(report)))
                print()
    return EXIT_IMAGE_FAILED if failed else EXIT_OK


def extract_command(image: str, name: str, offset: int, length: int,
                    out: str, discs: Sequence[str] = ()) -> int:
    try:
        report = extract_range(image, name, offset, length, out, discs)
    except (OSError, MediaError) as error:
        _diagnose(image, error)
        return EXIT_EXTRACT_FAILED
    print(format_extract(report))
    return EXIT_OK


def demo_command(out: str) -> int:
    try:
        report = run_demo(out)
    except (OSError, MediaError, RuntimeError) as error:
        print("%s: %s" % (out, error), file=sys.stderr)
        return EXIT_DEMO_FAILED
    print("\n".join(format_demo(report)))
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "inspect":
        return inspect_command(args.images, args.json)
    if args.command == "extract":
        return extract_command(args.image, args.file, args.offset, args.length,
                               args.out, args.disc)
    if args.command == "export-roads":
        if args.subslot is not None and args.parcel is None:
            parser.error("export-roads --subslot requires --parcel")
        try:
            selector = ParcelSelector(*args.parcel, args.subslot) if args.parcel else None
            bbox = tuple(args.bbox) if args.bbox else None
            result = export_roads(args.image, selector, args.disc, bbox=bbox)
        except (OSError, MediaError) as error:
            _diagnose(args.image, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(result, indent=2))
        return EXIT_OK
    if args.command == "demo":
        return demo_command(args.out)
    if args.command == "remaster":
        try:
            count = remaster_image(args.image, args.out)
        except (OSError, MediaError) as error:
            _diagnose(args.image, error)
            return EXIT_IMAGE_FAILED
        print("Rebuilt %s and verified %d files" % (args.out, count))
        return EXIT_OK
    if args.command == "edit-road":
        if args.show == bool(args.out):
            parser.error("edit-road uses --out only with --geojson, and requires it there")
        selector = ShapeSelector(
            args.target, args.parcel_offset, args.display_class, args.chain, args.link
        )
        try:
            if args.show:
                print(json.dumps(show_shape(args.first, args.second, selector), indent=2))
            else:
                volume, disc, count = edit_road(
                    args.first, args.second, selector, args.geojson, args.out
                )
                print("Verified both edited discs in %s (%d changed map bytes, %s on disc %d)"
                      % (args.out, count, volume, disc))
        except (OSError, MediaError) as error:
            _diagnose(args.first, error)
            return EXIT_IMAGE_FAILED
        return EXIT_OK
    if args.command == ADD_BRANCH:
        if args.show == bool(args.out):
            parser.error("add-branch uses --out only with --geojson, and requires it there")
        if args.show and args.preserve_layout:
            parser.error("--preserve-layout applies only to add-branch --geojson")
        parcel = ParcelSelector(*args.parcel, args.subslot)
        anchor = tuple(args.junction)
        try:
            if args.show:
                report = show_branch(args.first, args.second, parcel, anchor)
            else:
                report = add_branch(args.first, args.second, parcel, anchor, args.geojson, args.out,
                                    preserve_layout=args.preserve_layout)
        except (OSError, MediaError) as error:
            _diagnose(args.first, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_OK
    if args.command == ADD_CONNECTOR:
        selector = ParcelSelector(*args.parcel, args.subslot)
        try:
            report = add_route_connector(
                args.first, args.second, args.geojson, args.out, selector=selector,
                region=tuple(args.region), display_class=args.display_class,
                tolerance=args.tolerance, template_ordinal=args.template_cost,
                preserve_layout=args.preserve_layout,
            )
        except (OSError, MediaError) as error:
            _diagnose(args.first, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_OK
    if args.command == BUILD_DISPLAY_MAP:
        try:
            report = build_display_map(args.first, args.second, args.geojson, args.out,
                                       preserve_layout=args.preserve_layout)
        except (OSError, MediaError) as error:
            _diagnose(args.first, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_OK
    if args.command == BUILD_OSM_INSTALL:
        try:
            report = build_osm_install(
                args.first, args.second, args.osm, args.out,
                region=None if args.region is None else tuple(args.region),
                drop_way=args.drop_way, preserve_layout=args.preserve_layout,
            )
        except (OSError, MediaError) as error:
            _diagnose(args.first, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_OK
    if args.command == BUILD_DISPLAY_DVD:
        if not args.dry_run and not args.out:
            parser.error("build-display-dvd needs --out unless --dry-run is given")
        try:
            report = build_display_dvd(
                args.image, args.geojson, args.out,
                allocate_sectors=args.allocate_sectors, dry_run=args.dry_run,
            )
        except (OSError, MediaError) as error:
            _diagnose(args.image, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_OK
    if args.command == READ_ROUTE_FRAME:
        try:
            key, frame = read_route_frame(
                args.image, None if args.region is None else tuple(args.region))
            report = {
                "region": list(key), "nodes": len(frame.nodes),
                "directed_rows": len(frame.links), "cost_records": len(frame.costs),
            }
            if args.walk is not None:
                report["walk"] = read_walk(frame, args.walk[0], args.walk[1])
        except (OSError, MediaError) as error:
            _diagnose(args.image, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_OK
    if args.command == ADD_ROUTE_UPPER_LEVEL:
        from dataclasses import asdict
        from pathlib import Path
        from .common.route_upper import add_upper_level
        try:
            data, report = add_upper_level(Path(args.source).read_bytes(), tuple(args.region))
        except (OSError, MediaError) as error:
            _diagnose(args.source, error)
            return EXIT_IMAGE_FAILED
        Path(args.output).write_bytes(data)
        print(json.dumps(asdict(report), indent=2))
        return EXIT_OK
    if args.command == VALIDATE_ROUTE_REGION:
        try:
            selector = ParcelSelector(*args.parcel, args.subslot) if args.parcel else None
            report = validate_route_region(
                args.first, args.second, tuple(args.region), args.candidate,
                selector=selector, display_tolerance=args.display_tolerance)
        except (OSError, MediaError) as error:
            _diagnose(args.first, error)
            return EXIT_IMAGE_FAILED
        print(json.dumps(report, indent=2))
        return EXIT_IMAGE_FAILED if report["issues"] else EXIT_OK
    parser.error("unknown command %r" % args.command)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
