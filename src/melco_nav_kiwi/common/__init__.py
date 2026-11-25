# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Shared KIWI structures and disc access."""

from __future__ import annotations

from .alldata import CatalogHeader, ManagedFile, read_catalog_header
from .errors import (
    MediaError,
    MediaFormatError,
    RecordFormatError,
    SourceOverwriteError,
    UnsupportedMedia,
    UnsupportedRecord,
)
from .loading import LoaderCatalog, Module, System, loader_family, read_loader_catalog
from .manifest import (
    InstallManifest,
    TargetRecord,
    VolumeRecord,
    parse_manifest,
    word_sum,
)
from .media import DiscImage
from .parcel import (
    Junction,
    Link,
    LinkNode,
    Parcel,
    Pid,
    decode_parcel,
    encode_parcel,
    junction_rings,
    junctions,
    reference_mismatches,
    road_numbers,
)

__all__ = [
    "CatalogHeader",
    "DiscImage",
    "InstallManifest",
    "Junction",
    "Link",
    "LinkNode",
    "LoaderCatalog",
    "ManagedFile",
    "MediaError",
    "MediaFormatError",
    "Module",
    "Parcel",
    "Pid",
    "RecordFormatError",
    "SourceOverwriteError",
    "System",
    "TargetRecord",
    "UnsupportedMedia",
    "UnsupportedRecord",
    "VolumeRecord",
    "decode_parcel",
    "encode_parcel",
    "junction_rings",
    "junctions",
    "loader_family",
    "parse_manifest",
    "read_catalog_header",
    "read_loader_catalog",
    "reference_mismatches",
    "road_numbers",
    "word_sum",
]
