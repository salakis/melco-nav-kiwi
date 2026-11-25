# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Resolve a named level-zero slot in the MMM+ parcel management index."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .common.errors import RecordFormatError, UnsupportedRecord

INDEX_TARGET = "PAR_MNG.ME"
LEVEL_TABLE = 30
LEVEL_BYTES = 114
SET_BYTES = 10
BLOCK_BYTES = 6
RECORD_BYTES = 28
NULL_ADDRESS = 0xFFFFFFFF


@dataclass(frozen=True)
class ParcelSelector:
    block_set: int
    block: int
    slot: int
    subslot: int | None = None


@dataclass(frozen=True)
class ParcelEntry:
    index_offset: int
    record: bytes
    target: str
    offset: int
    slot_size: int
    basic_size: int


def _dimensions(data: bytes, at: int) -> int:
    return (data[at] + 1) * (data[at + 1] + 1)


def _address(dsa: int) -> int:
    return (dsa >> 8) * 2048 + (dsa & 0x3F) * 32


def locate_parcel(data: bytes, selector: ParcelSelector) -> ParcelEntry:
    """Follow the level, block-set and block entries to a 28-byte record."""
    if len(data) < LEVEL_TABLE:
        raise RecordFormatError("truncated parcel index header")
    header_size = int.from_bytes(data[:2], "big") * 2
    levels, sets = struct.unpack_from(">HH", data, 26)
    sets_at = LEVEL_TABLE + levels * LEVEL_BYTES
    tables_at = sets_at + sets * SET_BYTES
    if not tables_at <= header_size <= len(data):
        raise RecordFormatError("parcel index tables exceed the declared header")

    layout = []
    for at in range(LEVEL_TABLE, sets_at, LEVEL_BYTES):
        level = int.from_bytes(data[at:at + 2], "big") >> 10
        first = int.from_bytes(data[at + 36:at + 38], "big") * 2 - sets_at
        count = _dimensions(data, at + 24)
        if first < 0 or first % SET_BYTES or first // SET_BYTES + count > sets:
            raise RecordFormatError("a level's block sets exceed the parcel index table")
        layout.append((first // SET_BYTES, count, level, at))
    previous = 0
    for first, count, _, _ in sorted(layout):
        if first < previous:
            raise RecordFormatError("overlapping level block sets in the parcel index")
        previous = first + count
    level_zero = [row for row in layout if row[2] == 0]
    if len(level_zero) != 1:
        raise UnsupportedRecord("expected one level-zero parcel index record")
    first, count, _, level_at = level_zero[0]
    if not first <= selector.block_set < first + count:
        raise RecordFormatError("the selected block set is outside level zero")
    blocks = _dimensions(data, level_at + 26)
    slots = _dimensions(data, level_at + 28)
    if not (0 <= selector.block < blocks and 0 <= selector.slot < slots):
        raise RecordFormatError("the selected block or parcel slot is outside level zero")

    _, table, words = struct.unpack_from(">HII", data, sets_at + selector.block_set * SET_BYTES)
    if (table, words) == (NULL_ADDRESS, 0):
        raise RecordFormatError("the selected block set is empty")
    if words * 2 != blocks * BLOCK_BYTES or not tables_at <= table * 2 <= header_size - words * 2:
        raise RecordFormatError("invalid block management table span")
    dsa, size = struct.unpack_from(">IH", data, table * 2 + selector.block * BLOCK_BYTES)
    if (dsa, size) == (NULL_ADDRESS, 0):
        raise RecordFormatError("the selected block is empty")
    info = _address(dsa)
    end = info + size * 32
    records_end = info + 4 + slots * RECORD_BYTES
    if dsa == NULL_ADDRESS or not header_size <= info < records_end <= end <= len(data):
        raise RecordFormatError("invalid parcel management info span")
    if struct.unpack_from(">HH", data, info) != (0x0064, RECORD_BYTES // 2):
        raise UnsupportedRecord("expected a level-zero management info with 28-byte rows")

    at = info + 4 + selector.slot * RECORD_BYTES
    address, size = struct.unpack_from(">IH", data, at + 2)
    if address == NULL_ADDRESS:
        raise RecordFormatError("the selected parcel slot is empty")
    if size == 0:
        at = _split_record(data, info, end, records_end, address, selector.subslot)
        address, size = struct.unpack_from(">IH", data, at + 2)
    elif selector.subslot is not None:
        raise RecordFormatError("the selected parcel is unsplit and takes no subslot")
    if address == NULL_ADDRESS or size == 0:
        raise RecordFormatError("the selected subslot is empty or has no mapped parcel")
    record = data[at:at + RECORD_BYTES]
    name = record[8:12]
    if name not in (b"0.1\0", b"0.2\0"):
        raise UnsupportedRecord("expected a level-zero record naming 0.1 or 0.2")
    basic = int.from_bytes(record[20:22], "big")
    if not 0 < basic <= size:
        raise RecordFormatError("invalid basic or full parcel slot size")
    return ParcelEntry(at, record, name[:3].decode("ascii"), _address(address), size * 32, basic * 32)


def _split_record(data: bytes, info: int, end: int, records_end: int, address: int,
                  subslot: int | None) -> int:
    split = info + address * 2
    if not records_end <= split <= end - 4:
        raise RecordFormatError("split parcel table lies outside its management info")
    kind, words = struct.unpack_from(">HH", data, split)
    if kind != 0x0164 or words != RECORD_BYTES // 2:
        raise UnsupportedRecord("unsupported level-zero split parcel table")
    count = 4
    if split + 4 + count * RECORD_BYTES > end:
        raise RecordFormatError("truncated split parcel table")
    if subslot is None or not 0 <= subslot < count:
        raise RecordFormatError("the split parcel needs an explicit subslot from 0 to %d" % (count - 1))
    return split + 4 + subslot * RECORD_BYTES
