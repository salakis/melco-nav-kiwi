# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Resolve level-zero slots in the sampled Melco parcel index."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor
import struct
from typing import Callable, Iterator

from .errors import RecordFormatError, UnsupportedRecord

INDEX_TARGET = "PAR_MNG.ME"
LEVEL_TABLE = 30
LEVEL_STRIDES = (114, 142)
FIRST_SET = 36
SET_BYTES = 10
BLOCK_BYTES = 6
RECORD_BYTES = 28
NULL_ADDRESS = 0xFFFFFFFF
ANGLE_UNITS = 28_800
MAX_AREA_CELLS = 64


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
    level_stride: int


def _axes(data: bytes, at: int) -> tuple[int, int]:
    return data[at] + 1, data[at + 1] + 1


def _dimensions(data: bytes, at: int) -> int:
    rows, columns = _axes(data, at)
    return rows * columns


def _address(dsa: int) -> int:
    return (dsa >> 8) * 2048 + (dsa & 0x3F) * 32


def locate_parcel(data: bytes, selector: ParcelSelector) -> ParcelEntry:
    """Resolve a parcel in an in-memory copy of PAR_MNG.ME."""
    return read_parcel_entry(lambda offset, size: data[offset:offset + size], len(data), selector)


def read_parcel_entry(read_at: Callable[[int, int], bytes], file_size: int,
                      selector: ParcelSelector) -> ParcelEntry:
    """Read the distribution header and one selected management block."""
    return ParcelIndex(read_at, file_size).entry(selector)


def _read_header(read_at: Callable[[int, int], bytes], file_size: int
                 ) -> tuple[bytes, int, int, int, tuple[int, int, int, int]]:
    prefix_size = LEVEL_TABLE + FIRST_SET + 2
    if file_size < prefix_size:
        raise RecordFormatError("truncated parcel index header")
    prefix = read_at(0, prefix_size)
    if len(prefix) != prefix_size:
        raise RecordFormatError("truncated parcel index header")
    header_size = int.from_bytes(prefix[:2], "big") * 2
    levels, sets = struct.unpack_from(">HH", prefix, 26)
    sets_at = int.from_bytes(prefix[-2:], "big") * 2
    tables_at = sets_at + sets * SET_BYTES
    if not levels or not sets or not prefix_size <= sets_at <= tables_at <= header_size <= file_size:
        raise RecordFormatError("parcel index tables exceed the declared header")
    stride, remainder = divmod(sets_at - LEVEL_TABLE, levels)
    if remainder or stride not in LEVEL_STRIDES:
        raise UnsupportedRecord("unsupported parcel index level stride")
    data = read_at(0, header_size)
    if len(data) != header_size:
        raise RecordFormatError("truncated parcel index distribution header")

    layout = []
    for at in range(LEVEL_TABLE, sets_at, stride):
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
    return data, stride, sets_at, tables_at, level_zero[0]


def _angle(data: bytes, at: int) -> int:
    word = int.from_bytes(data[at:at + 3], "big")
    return (-1 if word & 0x800000 else 1) * (word & 0x7FFFFF)


def _cell_range(low: float, high: float, start: int, step: int, count: int) -> range:
    # Include cells touching an edge. Allow for decimal degree conversion at
    # integer boundaries (this allowance is under 4e-12 degrees).
    first = ceil((low * ANGLE_UNITS - start - 1e-7) / step) - 1
    last = floor((high * ANGLE_UNITS - start + 1e-7) / step)
    return range(max(first, 0), min(last + 1, count))


@dataclass(frozen=True)
class IndexGrid:
    west: int
    south: int
    dx: int
    dy: int

    def position(self, x: int, y: int, units_per_cell: int = 1) -> list[float]:
        return [
            (self.west * units_per_cell + x * self.dx) / (ANGLE_UNITS * units_per_cell),
            (self.south * units_per_cell + y * self.dy) / (ANGLE_UNITS * units_per_cell),
        ]


class ParcelIndex:
    """One validated header, with management blocks loaded on demand."""

    def __init__(self, read_at: Callable[[int, int], bytes], file_size: int):
        self.read_at = read_at
        self.file_size = file_size
        self.data, self.stride, self.sets_at, self.tables_at, level = _read_header(read_at, file_size)
        self.first, self.count, _, self.level_at = level
        self.blocks = _dimensions(self.data, self.level_at + 26)
        self.slots = _dimensions(self.data, self.level_at + 28)
        self._blocks = {}

    def divisions(self, kind: int) -> tuple[int, int]:
        """Return the row and column counts for a split type."""
        return _axes(self.data, self.level_at + 28 + kind * 2) if 1 <= kind <= 3 else (0, 0)

    def _block(self, selector: ParcelSelector) -> tuple[str | None, int, bytes]:
        _, table, words = struct.unpack_from(">HII", self.data, self.sets_at + selector.block_set * SET_BYTES)
        if (table, words) == (NULL_ADDRESS, 0):
            return "block set", 0, b""
        if words * 2 != self.blocks * BLOCK_BYTES or not self.tables_at <= table * 2 <= len(self.data) - words * 2:
            raise RecordFormatError("invalid block management table span")
        dsa, size = struct.unpack_from(">IH", self.data, table * 2 + selector.block * BLOCK_BYTES)
        if (dsa, size) == (NULL_ADDRESS, 0):
            return "block", 0, b""
        info = _address(dsa)
        span = size * 32
        records_end = 4 + self.slots * RECORD_BYTES
        if (dsa == NULL_ADDRESS or info < len(self.data) or records_end > span
                or info + span > self.file_size):
            raise RecordFormatError("invalid parcel management info span")
        data = self.read_at(info, span)
        if len(data) != span:
            raise RecordFormatError("truncated parcel management info")
        if struct.unpack_from(">HH", data) != (0x0064, RECORD_BYTES // 2):
            raise UnsupportedRecord("expected a level-zero management info with 28-byte rows")
        return None, info, data

    def _management(self, selector: ParcelSelector) -> tuple[str | None, int, bytes]:
        if not self.first <= selector.block_set < self.first + self.count:
            raise RecordFormatError("the selected block set is outside level zero")
        if not (0 <= selector.block < self.blocks and 0 <= selector.slot < self.slots):
            raise RecordFormatError("the selected block or parcel slot is outside level zero")
        key = (selector.block_set, selector.block)
        if key not in self._blocks:
            self._blocks[key] = self._block(selector)
        return self._blocks[key]

    def entry(self, selector: ParcelSelector) -> ParcelEntry:
        empty, info, data = self._management(selector)
        if empty:
            raise RecordFormatError(f"the selected {empty} is empty")
        at = 4 + selector.slot * RECORD_BYTES
        address, size = struct.unpack_from(">IH", data, at + 2)
        if address == NULL_ADDRESS:
            raise RecordFormatError("the selected parcel slot is empty")
        if size == 0:
            rows = _split_table(data, 4 + self.slots * RECORD_BYTES, address)
            if selector.subslot is None or not 0 <= selector.subslot < len(rows):
                raise RecordFormatError("the split parcel needs an explicit subslot from 0 to 3")
            at = rows[selector.subslot]
            address, size = struct.unpack_from(">IH", data, at + 2)
        elif selector.subslot is not None:
            raise RecordFormatError("the selected parcel is unsplit and takes no subslot")
        if address == NULL_ADDRESS or size == 0:
            raise RecordFormatError("the selected subslot is empty or has no mapped parcel")
        return _entry(data, info, at, self.stride)

    def cell_entries(self, selector: ParcelSelector) -> Iterator[tuple[ParcelSelector, ParcelEntry]]:
        empty, info, data = self._management(selector)
        if empty:
            return
        at = 4 + selector.slot * RECORD_BYTES
        address, size = struct.unpack_from(">IH", data, at + 2)
        if address == NULL_ADDRESS:
            return
        if size:
            yield selector, _entry(data, info, at, self.stride)
            return
        rows = _split_table(data, 4 + self.slots * RECORD_BYTES, address)
        for subslot, at in enumerate(rows):
            child_address, child_size = struct.unpack_from(">IH", data, at + 2)
            if child_address == NULL_ADDRESS:
                continue
            if not child_size:
                raise UnsupportedRecord("nested parcel splits are unsupported")
            child = ParcelSelector(selector.block_set, selector.block, selector.slot, subslot)
            yield child, _entry(data, info, at, self.stride)

    def area(self, bbox: tuple[float, float, float, float],
             ) -> tuple[IndexGrid, Iterator[tuple[int, int, ParcelSelector]]]:
        """Map a rectangle to row-major level-zero cells and their selectors."""
        rows, cols = _axes(self.data, self.level_at + 24)
        block_rows, block_cols = _axes(self.data, self.level_at + 26)
        slot_rows, slot_cols = _axes(self.data, self.level_at + 28)
        height, width = rows * block_rows * slot_rows, cols * block_cols * slot_cols
        north, south, west, east = (_angle(self.data, at) for at in (8, 11, 14, 17))
        dx, x_extra = divmod(east - west, width)
        dy, y_extra = divmod(north - south, height)
        if dx <= 0 or dy <= 0 or x_extra or y_extra:
            raise UnsupportedRecord("irregular level-zero angular grid")
        xs = _cell_range(bbox[0], bbox[2], west, dx, width)
        ys = _cell_range(bbox[1], bbox[3], south, dy, height)
        if len(xs) * len(ys) > MAX_AREA_CELLS:
            raise RecordFormatError(f"the bounding box covers more than {MAX_AREA_CELLS} level-zero cells")

        def cells() -> Iterator[tuple[int, int, ParcelSelector]]:
            for y in ys:
                by, py = divmod(y, slot_rows)
                sy, by = divmod(by, block_rows)
                for x in xs:
                    bx, px = divmod(x, slot_cols)
                    sx, bx = divmod(bx, block_cols)
                    yield x, y, ParcelSelector(
                        self.first + sy * cols + sx,
                        by * block_cols + bx, py * slot_cols + px,
                    )

        return IndexGrid(west, south, dx, dy), cells()


def _entry(data: bytes, info: int, at: int, stride: int) -> ParcelEntry:
    address, size = struct.unpack_from(">IH", data, at + 2)
    record = data[at:at + RECORD_BYTES]
    name = record[8:12]
    if name not in (b"0.1\0", b"0.2\0"):
        raise UnsupportedRecord("expected a level-zero record naming 0.1 or 0.2")
    basic = int.from_bytes(record[20:22], "big")
    if not 0 < basic <= size:
        raise RecordFormatError("invalid basic or full parcel slot size")
    return ParcelEntry(info + at, record, name[:3].decode("ascii"), _address(address),
                       size * 32, basic * 32, stride)


def _split_table(data: bytes, records_end: int, address: int) -> range:
    split = address * 2
    end = len(data)
    if not records_end <= split <= end - 4:
        raise RecordFormatError("split parcel table lies outside its management info")
    kind, words = struct.unpack_from(">HH", data, split)
    if kind != 0x0164 or words != RECORD_BYTES // 2:
        raise UnsupportedRecord("unsupported level-zero split parcel table")
    count = 4
    if split + 4 + count * RECORD_BYTES > end:
        raise RecordFormatError("truncated split parcel table")
    return range(split + 4, split + 4 + count * RECORD_BYTES, RECORD_BYTES)
