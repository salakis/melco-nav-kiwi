# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the KIWI ``ALLDATA`` management catalog.

The sampled catalogs are 4,096 bytes.  Inspection reads the header
fields that identify a medium and the management table that names the
logical files carried beside the catalog.  Catalog integers are
big-endian.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Callable, Tuple

from .errors import MediaFormatError

CATALOG_SIZE = 4096

FORMAT_OFFSET = 160
FORMAT_LENGTH = 64
DATA_VERSION_OFFSET = 224
DATA_VERSION_LENGTH = 64
TITLE_OFFSET = 288
TITLE_LENGTH = 128
LOGICAL_BLOCK_SIZE_OFFSET = 472
SECTOR_SIZE_OFFSET = 474

MGMT_TABLE_OFFSET = 2048
MGMT_RECORD_SIZE = 18
MGMT_RECORD_COUNT = 48
MGMT_NAME_OFFSET = 6
MGMT_NAME_LENGTH = 12

FORMAT_PREFIX = "FORMAT VERSION"
DATA_VERSION_PREFIX = "DATA VERSION"


def _text(raw: bytes, prefix: str = "") -> str:
    text = raw.split(b"\x00", 1)[0].decode("latin-1").strip()
    if prefix and text.upper().startswith(prefix):
        text = text[len(prefix):].strip()
    return text


@dataclass(frozen=True)
class ManagedFile:
    """One management-table record that names a logical file."""

    name: str
    blocks: int


@dataclass(frozen=True)
class CatalogHeader:
    """The identifying fields of one catalog."""

    format: str
    data_version: str
    title: str
    logical_block_size: int
    sector_size: int
    managed_files: Tuple[ManagedFile, ...]


def read_catalog_header(read_at: Callable[[int, int], bytes]) -> CatalogHeader:
    """Read one catalog through a bounded ``read_at(offset, size)`` helper."""
    data = read_at(0, CATALOG_SIZE)
    if len(data) != CATALOG_SIZE:
        raise MediaFormatError(
            "ALLDATA catalog is truncated: %d of %d bytes"
            % (len(data), CATALOG_SIZE)
        )
    managed = []
    for index in range(MGMT_RECORD_COUNT):
        offset = MGMT_TABLE_OFFSET + index * MGMT_RECORD_SIZE
        record = data[offset:offset + MGMT_RECORD_SIZE]
        name = _text(record[MGMT_NAME_OFFSET:MGMT_NAME_OFFSET + MGMT_NAME_LENGTH])
        if name:
            managed.append(
                ManagedFile(
                    name=name,
                    blocks=struct.unpack_from(">H", record, 4)[0],
                )
            )
    return CatalogHeader(
        format=_text(data[FORMAT_OFFSET:FORMAT_OFFSET + FORMAT_LENGTH], FORMAT_PREFIX),
        data_version=_text(
            data[DATA_VERSION_OFFSET:DATA_VERSION_OFFSET + DATA_VERSION_LENGTH],
            DATA_VERSION_PREFIX,
        ),
        title=_text(data[TITLE_OFFSET:TITLE_OFFSET + TITLE_LENGTH]),
        logical_block_size=struct.unpack_from(">H", data, LOGICAL_BLOCK_SIZE_OFFSET)[0],
        sector_size=struct.unpack_from(">H", data, SECTOR_SIZE_OFFSET)[0],
        managed_files=tuple(managed),
    )
