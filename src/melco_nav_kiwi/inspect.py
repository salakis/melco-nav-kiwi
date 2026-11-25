# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Identify the media profile of a disc image.

Inspection reads the UDF root directory, the loader catalog and the
catalog headers only.  Map data, parcel contents and install volumes are
never read.  The profile comes from the root file layout together with
the module families in ``LOADING.KWI``; everything else is metadata.
"""

from __future__ import annotations

import os
from typing import Dict, List, Mapping, Sequence, Tuple

from .common import (
    DiscImage,
    LoaderCatalog,
    UnsupportedMedia,
    read_catalog_header,
    read_loader_catalog,
)
from .common.udf import SECTOR_SIZE
from .profiles import PROFILES, Profile, detect, model_name, targets

LOADER_FILE = "LOADING.KWI"
CATALOG_FILES: Tuple[str, ...] = ("ALLDATA.KWI", "ALLDATA.ME3")


def identify(media: DiscImage) -> Tuple[Profile, LoaderCatalog]:
    """Return the one profile the media satisfies and its loader catalog.

    The profile comes from the root layout together with the module
    families in ``LOADING.KWI``.  Media that match no profile, or more than
    one, raise :class:`UnsupportedMedia` with the layout they presented.
    """
    if not media.has_file(LOADER_FILE):
        raise UnsupportedMedia(
            "the media has no %s loader catalog" % LOADER_FILE,
            layout_details(media, ()),
        )
    catalog = read_loader_catalog(media.file_reader(LOADER_FILE))
    families = catalog.families
    matches = detect(media.files, media.directories, families)
    if not matches:
        raise UnsupportedMedia(
            "no supported profile matches the loader families and root layout",
            layout_details(media, families),
        )
    if len(matches) > 1:
        raise UnsupportedMedia(
            "the media matches several profiles: %s"
            % ", ".join(profile.key for profile in matches),
            layout_details(media, families),
        )
    return matches[0], catalog


def inspect_image(path: str) -> Dict[str, object]:
    """Return a JSON-ready report for one disc image."""
    with DiscImage(path) as media:
        profile, catalog = identify(media)
        report: Dict[str, object] = {
            "image": os.fspath(path),
            "status": "ok",
            "profile": profile.key,
            "profile_title": profile.title,
            "loader": _loader_section(catalog),
            "filesystem": _filesystem_section(media),
            "layout": {
                "files": list(media.names()),
                "directories": list(media.directory_names()),
            },
            "catalogs": _catalog_section(media),
        }
        report.update(profile.describe(media))
        return report


def _loader_section(catalog: LoaderCatalog) -> Dict[str, object]:
    return {
        "targets": list(targets(catalog.families)),
        "systems": [
            {
                "manufacturer": system.manufacturer,
                "modules": [
                    {
                        "model": model_name(module.family),
                        "family": module.family,
                        "name": module.name,
                        "version": module.version,
                    }
                    for module in system.modules
                ],
            }
            for system in catalog.systems
        ],
        "catalog_length": catalog.length,
    }


def _filesystem_section(media: DiscImage) -> Dict[str, object]:
    return {
        "bridge": "udf-iso9660",
        "udf_revision": media.udf_revision,
        "sector_size": SECTOR_SIZE,
        "partition": media.partition,
        "labels": media.labels,
    }


def _catalog_section(media: DiscImage) -> List[Dict[str, object]]:
    catalogs = []
    for name in CATALOG_FILES:
        if not media.has_file(name):
            continue
        header = read_catalog_header(media.file_reader(name))
        catalogs.append(
            {
                "name": name,
                "format": header.format,
                "data_version": header.data_version,
                "title": header.title,
                "logical_block_size": header.logical_block_size,
                "sector_size": header.sector_size,
                "managed_files": [
                    {"name": managed.name, "blocks": managed.blocks}
                    for managed in header.managed_files
                ],
            }
        )
    return catalogs


def layout_details(media: DiscImage,
                   families: Sequence[str]) -> Dict[str, object]:
    return {
        "loader_families": list(families),
        "root_files": sorted(media.names()),
        "root_directories": sorted(media.directory_names()),
        "unmet_requirements": {
            profile.key: list(profile.missing(media.files, media.directories))
            for profile in PROFILES
        },
    }


def _count(count: int, singular: str, plural: str | None = None) -> str:
    if count == 1:
        return "1 %s" % singular
    return "%d %s" % (count, plural or singular + "s")


def format_report(report: Mapping[str, object]) -> List[str]:
    """Render a report as lines of human-readable text."""
    lines = [
        "%s: %s (%s)" % (report["image"], report["profile"],
                         report["profile_title"])
    ]
    loader = report["loader"]
    lines.append("  loader targets: %s" % ", ".join(loader["targets"]))
    for system in loader["systems"]:
        for module in system["modules"]:
            lines.append(
                "  module %s (%s) version %s"
                % (module["name"], module["model"], module["version"] or "unknown")
            )
    filesystem = report["filesystem"]
    partition = filesystem["partition"]
    lines.append(
        "  filesystem: UDF %s, %d-byte sectors, partition at block %d (%d blocks)"
        % (filesystem["udf_revision"], filesystem["sector_size"],
           partition["start_block"], partition["blocks"])
    )
    labels = filesystem["labels"]
    lines.append(
        "  volume labels: iso9660=%s joliet=%s udf=%s"
        % (labels["iso9660"] or "-", labels["joliet"] or "-", labels["udf"] or "-")
    )
    layout = report["layout"]
    lines.append(
        "  root: %s, %s"
        % (_count(len(layout["files"]), "file"),
           _count(len(layout["directories"]), "directory", "directories"))
    )
    for catalog in report["catalogs"]:
        lines.append(
            "  catalog %s: format %s, data version %s, title %s"
            % (catalog["name"], catalog["format"] or "unknown",
               catalog["data_version"] or "unknown", catalog["title"] or "unknown")
        )
        managed = ", ".join(
            "%s (%d)" % (item["name"], item["blocks"])
            for item in catalog["managed_files"]
        )
        if managed:
            lines.append("    managed files: %s" % managed)
    disc = report.get("install_disc")
    if disc:
        current = disc.get("current")
        count = disc.get("count")
        if current is not None and count is not None:
            lines.append("  install disc: %d of %d" % (current, count))
        elif current is not None:
            lines.append("  install disc: %d" % current)
        version = disc["fields"].get("Version")
        if version:
            lines.append("  disc label version: %s" % version)
    return lines
