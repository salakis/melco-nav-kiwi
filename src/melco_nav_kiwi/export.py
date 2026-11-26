# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read indexed level-zero roads and export them to GeoJSON."""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
from typing import Callable, Sequence

from .common import DiscImage, RecordFormatError, UnsupportedMedia, UnsupportedRecord
from .common.parcel_index import INDEX_TARGET, ParcelEntry, ParcelIndex, ParcelSelector
from .common.road_area import ParcelNodes, area_junctions, check_bbox, footprint, intersects
from .common.road_export import Bounds, road_features
from .extract import EXTRACT_PROFILE, _read_dvd_range
from .inspect import identify
from .install import INSTALL_PROFILE, InstallDisc, _read_target, open_install_pair

FileSize = Callable[[str], int]
ReadFile = Callable[[str, int, int], bytes]


def _read_slot(profile: str, selector: ParcelSelector, entry: ParcelEntry,
               size: FileSize, read: ReadFile) -> tuple[bytes, str, dict]:
    if entry.offset + entry.slot_size > size(entry.target):
        raise RecordFormatError("the indexed parcel slot exceeds the logical map file")
    slot = read(entry.target, entry.offset, entry.slot_size)
    digest = sha256(slot).hexdigest()
    parcel_id = f"{profile}:{entry.target}:{entry.offset}:{digest}"
    return slot[:entry.basic_size], parcel_id, {
        "parcel": asdict(selector), "target": entry.target, "offset": entry.offset,
        "index_offset": entry.index_offset, "slot_size": entry.slot_size,
        "basic_size": entry.basic_size, "level_stride": entry.level_stride, "parcel_sha256": digest,
    }


def _full_chain_header(profile: str, stride: int) -> bool:
    return not (profile == EXTRACT_PROFILE and stride == 142)


def _area(profile: str, index: ParcelIndex, bbox: Bounds, size: FileSize, read: ReadFile) -> dict:
    grid, cells = index.area(bbox)
    seen = {}
    parcels = []
    networks = []
    features = []
    counts = Counter()
    skipped = Counter()
    for x, y, cell in cells:
        counts["indexed_cells"] += 1
        for selector, entry in index.cell_entries(cell):
            key = (entry.target, entry.offset)
            sizes = (entry.slot_size, entry.basic_size)
            if key in seen:
                if seen[key] != sizes:
                    raise RecordFormatError("aliases of a parcel slot declare different sizes")
                counts["duplicate_index_entries"] += 1
                continue
            seen[key] = sizes
            data, identifier, source = _read_slot(profile, selector, entry, size, read)
            try:
                region = footprint(data, selector, (x, y), grid, index)
            except UnsupportedRecord as error:
                counts["unsupported_parcels"] += 1
                parcels.append({"id": identifier, **source, "unsupported": str(error)})
                continue
            if not region.intersects(bbox, grid):
                continue
            parcels.append({"id": identifier, **source})
            decoded, coverage, nodes = road_features(
                data, identifier, full_chain_header=_full_chain_header(profile, entry.level_stride),
                bounds=region.bounds, project=lambda dx, dy: region.project((dx, dy), grid),
            )
            networks.append(ParcelNodes(identifier, region, nodes))
            skipped.update(coverage.pop("skipped_links"))
            for metric in ("exported_links", "unresolved_same_node_references"):
                del coverage[metric]
            counts.update(coverage)
            for feature in decoded:
                if intersects(feature["geometry"]["coordinates"], bbox):
                    feature["properties"]["source_parcel"] = identifier
                    features.append(feature)
                else:
                    counts["links_outside_bbox"] += 1
    junctions, topology = area_junctions(networks)
    for feature in features:
        props = feature["properties"]
        for end in ("from", "to"):
            source = props[f"{end}_node"]
            props[f"{end}_source_node"] = source
            props[f"{end}_node"] = junctions.get(source, source)
    return {
        "type": "FeatureCollection", "features": features,
        "kiwi": {
            "profile": profile, "requested_bbox": list(bbox), "parcels": parcels,
            "coverage": {
                **{metric: counts[metric] for metric in (
                    "indexed_cells", "duplicate_index_entries", "unsupported_parcels",
                    "links_outside_bbox", "erased_chains", "ignored_supplementary_road_frames",
                    "unsupported_chain_headers", "unsupported_nodes", "boundary_nodes",
                )},
                **topology, "exported_links": len(features), "skipped_links": dict(skipped),
            },
        },
    }


def export_roads(image: str, selector: ParcelSelector | None = None, discs: Sequence[str] = (),
                 *, bbox: Bounds | None = None) -> dict:
    """Read from one runtime DVD or a complete two-disc MMM+ install set."""
    if (selector is None) == (bbox is None):
        raise RecordFormatError("choose one parcel selector or bounding box")
    if bbox is not None:
        check_bbox(bbox)

    with ExitStack() as stack:
        primary = stack.enter_context(DiscImage(image))
        profile, _ = identify(primary)
        if profile.key == EXTRACT_PROFILE:
            if discs:
                raise UnsupportedMedia("export-roads uses one image for an MMM runtime DVD")
            size = primary.file_size

            def read(name: str, off: int, n: int) -> bytes:
                return _read_dvd_range(primary, name, off, n)
        else:
            if profile.key != INSTALL_PROFILE or len(discs) != 1:
                raise UnsupportedMedia("export-roads requires a companion MMM+ disc via --disc")
            pair, _, manifest = open_install_pair(stack, image, discs[0], "export-roads")
            sources = [InstallDisc(disc.path, disc, manifest) for disc in pair]

            def size(name: str) -> int:
                return manifest.target(name).size

            def read(name: str, off: int, n: int) -> bytes:
                return _read_target(sources, manifest.target(name), off, n)[0]

        index = ParcelIndex(lambda offset, length: read(INDEX_TARGET, offset, length),
                            size(INDEX_TARGET))
        if bbox is not None:
            return _area(profile.key, index, bbox, size, read)

        entry = index.entry(selector)
        data, identifier, source = _read_slot(profile.key, selector, entry, size, read)
        features, coverage, _ = road_features(
            data, identifier, full_chain_header=_full_chain_header(profile.key, entry.level_stride),
        )
        return {"type": "FeatureCollection", "features": features,
                "kiwi": {"profile": profile.key, **source, "coverage": coverage}}
