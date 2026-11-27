# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the UDF 1.02 volume that carries KIWI map files.

Only what a metadata inspection needs is implemented: the anchor at sector
256, the main volume descriptor sequence, the partition, the file set
descriptor, directory entries, allocation extents and bounded file reads.

The sampled Volvo media are UDF 1.02 volumes bridged to ISO 9660 with
2,048-byte sectors.  Logical files can be split over several allocation
extents, so a read keeps its logical offset across extent boundaries.
Descriptor integers are little-endian; KIWI catalog integers are
big-endian and live in :mod:`melco_nav_kiwi.common.alldata`.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from typing import Callable, Tuple

from .errors import MediaFormatError, UnsupportedRecord

SECTOR_SIZE = 2048
ANCHOR_SECTOR = 256

TAG_PRIMARY_VOLUME = 1
TAG_ANCHOR = 2
TAG_IMPLEMENTATION_USE = 4
TAG_PARTITION = 5
TAG_LOGICAL_VOLUME = 6
TAG_UNALLOCATED = 7
TAG_TERMINATOR = 8
TAG_INTEGRITY = 9

VOLUME_DESCRIPTOR_TAGS = tuple(range(TAG_PRIMARY_VOLUME, TAG_TERMINATOR + 1))
TAG_FILE_SET = 256
TAG_FILE_IDENTIFIER = 257
TAG_FILE_ENTRY = 261
TAG_EXTENDED_FILE_ENTRY = 266

EXTENT_LENGTH_MASK = 0x3FFFFFFF
EXTENT_TYPE_ALLOCATED = 0

CHARACTERISTIC_DIRECTORY = 0x02

COMPRESSION_8_BIT = 8
COMPRESSION_16_BIT = 16


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _u64(data: bytes, offset: int) -> int:
    return struct.unpack_from("<Q", data, offset)[0]


def crc16(data: bytes) -> int:
    """Return the CRC-CCITT value that UDF stores in descriptor tags."""
    value = 0
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            if value & 0x8000:
                value = ((value << 1) ^ 0x1021) & 0xFFFF
            else:
                value = (value << 1) & 0xFFFF
    return value


def check_descriptor(data: bytes, expected: Tuple[int, ...], where: str,
                     location: int | None = None) -> None:
    """Validate a UDF descriptor tag.

    The tag checksum is the sum of the other fifteen tag bytes modulo
    256, and the tag CRC covers the descriptor body declared by its own
    length field.
    """
    if len(data) < 16:
        raise MediaFormatError("%s: descriptor is shorter than its tag" % where)
    tag_id = _u16(data, 0)
    if tag_id not in expected:
        raise MediaFormatError(
            "%s: expected descriptor tag %s, found %d"
            % (where, " or ".join(str(value) for value in expected), tag_id)
        )
    version = _u16(data, 2)
    if version != 2:
        raise MediaFormatError("%s: unsupported descriptor version %d" % (where, version))
    if data[4] != (sum(data[:16]) - data[4]) % 256:
        raise MediaFormatError("%s: descriptor tag checksum mismatch" % where)
    crc_length = _u16(data, 10)
    if crc_length and _u16(data, 8) != crc16(data[16:16 + crc_length]):
        raise MediaFormatError("%s: descriptor tag CRC mismatch" % where)
    if location is not None:
        recorded = _u32(data, 12)
        if recorded != location:
            raise MediaFormatError(
                "%s: descriptor records location %d, expected %d"
                % (where, recorded, location)
            )


def refresh_descriptor(descriptor: bytearray, location: int | None = None,
                      cover: int | None = None) -> None:
    """Recompute a descriptor tag after its body changed.

    ``location`` rewrites the tag's own location field.  ``cover`` extends
    the declared CRC length, which the runtime file entries need when an
    edit reaches past the body they check, and never shortens it.
    """
    if location is not None:
        if not 0 <= location < 1 << 32:
            raise UnsupportedRecord(
                "descriptor location %d does not fit its tag" % location
            )
        struct.pack_into("<I", descriptor, 12, location)
    length = _u16(descriptor, 10)
    if cover is not None and cover > length:
        length = cover
        struct.pack_into("<H", descriptor, 10, length)
    if 16 + length > len(descriptor):
        raise UnsupportedRecord(
            "descriptor CRC length %d exceeds the %d written bytes"
            % (length, len(descriptor))
        )
    struct.pack_into("<H", descriptor, 8, crc16(descriptor[16:16 + length]))
    descriptor[4] = 0
    descriptor[4] = sum(descriptor[:16]) & 0xFF


def allocation_span(data: bytes, where: str) -> Tuple[int, int]:
    """Return the first allocation descriptor offset and the extent end.

    A file entry and an extended file entry place the descriptor lengths
    at different offsets, so the caller names the descriptor in ``where``.
    """
    if _u16(data, 0) == TAG_EXTENDED_FILE_ENTRY:
        extended_attributes = _u32(data, 204)
        allocation_length = _u32(data, 208)
        start = 212 + extended_attributes
    else:
        extended_attributes = _u32(data, 168)
        allocation_length = _u32(data, 172)
        start = 176 + extended_attributes
    if allocation_length % 8:
        raise MediaFormatError(
            "%s: allocation descriptors take %d bytes, which is not a "
            "whole number of 8-byte descriptors" % (where, allocation_length)
        )
    end = start + allocation_length
    if end > len(data):
        raise MediaFormatError("%s: allocation descriptors are truncated" % where)
    return start, end


def write_extents(descriptor: bytearray, where: str,
                  extents: Tuple[Tuple[int, int], ...]) -> int:
    """Replace a file entry's allocation descriptors in place.

    The descriptor count has to stay the same, so a caller can only move
    or resize the extents a file entry already declares.  Returns the
    offset one past the last descriptor.
    """
    start, end = allocation_span(bytes(descriptor), where)
    if len(extents) * 8 != end - start:
        raise UnsupportedRecord(
            "%s: %d extents do not fit the %d recorded descriptors"
            % (where, len(extents), (end - start) // 8)
        )
    offset = start
    for length, block in extents:
        if not 0 < length < 1 << 30 or not 0 < block < 1 << 32:
            raise UnsupportedRecord(
                "%s: extent (%d, %d) does not fit its allocation descriptor"
                % (where, length, block)
            )
        struct.pack_into("<II", descriptor, offset, length, block)
        offset += 8
    return end


def decode_identifier(raw: bytes) -> str:
    """Decode a UDF file identifier, which starts with a compression id."""
    if not raw:
        return ""
    compression = raw[0]
    if compression == COMPRESSION_8_BIT:
        return raw[1:].decode("latin-1")
    if compression == COMPRESSION_16_BIT:
        return raw[1:].decode("utf-16-be", "replace")
    raise MediaFormatError(
        "directory entry uses unsupported name compression %d" % compression
    )


@dataclass(frozen=True)
class Entry:
    """One directory entry, without reading the file it points at."""

    name: str
    is_directory: bool
    block: int


def _extent_length(field: int, where: str) -> int:
    extent_type = field >> 30
    if extent_type != EXTENT_TYPE_ALLOCATED:
        raise MediaFormatError(
            "%s: unsupported allocation extent type %d" % (where, extent_type)
        )
    return field & EXTENT_LENGTH_MASK


class UDFVolume:
    """A UDF volume opened read-only on a disc image."""

    def __init__(self, path: str) -> None:
        self.path = os.fspath(path)
        self._handle = open(self.path, "rb")
        try:
            self._size = os.fstat(self._handle.fileno()).st_size
            self._read_anchor()
            self._read_volume_descriptors()
            self._read_file_set()
        except Exception:
            self._handle.close()
            raise

    # -- lifecycle -----------------------------------------------------

    def close(self) -> None:
        self._handle.close()

    def __enter__(self) -> "UDFVolume":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    # -- volume structure ----------------------------------------------

    def _read_bytes(self, offset: int, length: int, where: str) -> bytes:
        if offset < 0 or length < 0:
            raise MediaFormatError("%s: negative read range" % where)
        if offset + length > self._size:
            raise MediaFormatError(
                "%s: the image ends before byte offset %d (%d bytes needed)"
                % (where, offset, length)
            )
        self._handle.seek(offset)
        data = self._handle.read(length)
        if len(data) != length:
            raise MediaFormatError("%s: short read from the image" % where)
        return data

    def _read_sector(self, sector: int, where: str) -> bytes:
        return self._read_bytes(sector * SECTOR_SIZE, SECTOR_SIZE, where)

    def sector(self, index: int) -> bytes:
        """Read one volume sector by number."""
        return self._read_sector(index, "volume sector %d" % index)

    def _read_anchor(self) -> None:
        where = "anchor volume descriptor"
        data = self._read_sector(ANCHOR_SECTOR, where)
        check_descriptor(data, (TAG_ANCHOR,), where, ANCHOR_SECTOR)
        self.main_length = _u32(data, 16)
        self.main_sector = _u32(data, 20)
        self.reserve_length = _u32(data, 24)
        self.reserve_sector = _u32(data, 28)
        if not self.main_length:
            raise MediaFormatError("%s: no main volume descriptor sequence" % where)

    def _read_volume_descriptors(self) -> None:
        if self.main_length % SECTOR_SIZE:
            raise MediaFormatError(
                "volume descriptor sequence length %d is not sector aligned"
                % self.main_length
            )
        where = "volume descriptor sequence"
        data = self._read_bytes(
            self.main_sector * SECTOR_SIZE, self.main_length, where
        )
        self.partition_start = None
        self.partition_blocks = None
        self.block_size = SECTOR_SIZE
        self.revision = None
        self.logical_volume_label = None
        self.primary_volume_label = None
        self.file_set_block = 0
        self.integrity_length = 0
        self.integrity_sector = 0
        for index in range(0, self.main_length, SECTOR_SIZE):
            descriptor = data[index:index + SECTOR_SIZE]
            if not any(descriptor[:16]):
                continue
            sector = self.main_sector + index // SECTOR_SIZE
            tag_id = _u16(descriptor, 0)
            if tag_id not in VOLUME_DESCRIPTOR_TAGS:
                raise MediaFormatError(
                    "volume descriptor at sector %d has unrecognised tag %d"
                    % (sector, tag_id)
                )
            check_descriptor(descriptor, VOLUME_DESCRIPTOR_TAGS,
                             "volume descriptor", sector)
            if tag_id == TAG_PARTITION:
                self.partition_start = _u32(descriptor, 188)
                self.partition_blocks = _u32(descriptor, 192)
            elif tag_id == TAG_LOGICAL_VOLUME:
                self.block_size = _u32(descriptor, 212)
                domain = descriptor[216:248]
                self.revision = _u16(domain, 24)
                self.logical_volume_label = self._dstring(descriptor[84:212])
                file_set = _u32(descriptor, 252)
                self.file_set_block = file_set
                integrity = struct.unpack_from("<II", descriptor, 432)
                self.integrity_length, self.integrity_sector = integrity
            elif tag_id == TAG_PRIMARY_VOLUME:
                self.primary_volume_label = self._dstring(descriptor[24:56])
            elif tag_id == TAG_TERMINATOR:
                break
        if self.partition_start is None or self.partition_blocks is None:
            raise MediaFormatError("volume has no partition descriptor")
        if self.revision is None or self.logical_volume_label is None:
            raise MediaFormatError("volume has no logical volume descriptor")
        if self.block_size != SECTOR_SIZE:
            raise MediaFormatError(
                "logical block size %d is not supported" % self.block_size
            )

    @staticmethod
    def _dstring(raw: bytes) -> str:
        """Decode a UDF d-string, whose first byte is a compression id."""
        if not raw or not raw[0]:
            return ""
        if raw[0] != COMPRESSION_8_BIT:
            raise MediaFormatError(
                "volume identifier uses unsupported compression %d" % raw[0]
            )
        return raw[1:].split(b"\x00", 1)[0].decode("latin-1").strip()

    def _read_file_set(self) -> None:
        where = "file set descriptor"
        data = self._read_partition_block(self.file_set_block, where)
        check_descriptor(data, (TAG_FILE_SET,), where, self.file_set_block)
        self.root_block = _u32(data, 404)

    @property
    def revision_text(self) -> str:
        """Return the UDF revision as ``major.minor`` text."""
        if self.revision is None:
            return "unknown"
        return "%d.%02x" % (self.revision >> 8, self.revision & 0xFF)

    @property
    def image_size(self) -> int:
        """Return the length of the image in bytes."""
        return self._size

    @property
    def image_sectors(self) -> int:
        """Return the length of the image in whole sectors."""
        if self._size % SECTOR_SIZE:
            raise MediaFormatError(
                "the image length %d is not a whole number of sectors" % self._size
            )
        return self._size // SECTOR_SIZE

    def anchor(self, sector: int = ANCHOR_SECTOR) -> bytes:
        """Read and validate one anchor volume descriptor."""
        where = "anchor volume descriptor"
        data = self._read_sector(sector, where)
        check_descriptor(data, (TAG_ANCHOR,), where, sector)
        return data

    def integrity_entries(self) -> Tuple[int, int] | None:
        """Return the integrity descriptor's free-space and size entries.

        The logical volume descriptor names the integrity sequence.  A
        volume that maintains none reports ``None``; otherwise the entry
        has to describe exactly one partition, with its free-space and size
        entries in the eight bytes before the implementation use.  The size
        entry has to agree with the partition descriptor, which is what lets
        a caller prove the field's meaning before it rewrites it.
        """
        if not self.integrity_length:
            return None
        where = "logical volume integrity descriptor"
        data = self._read_sector(self.integrity_sector, where)
        check_descriptor(data, (TAG_INTEGRITY,), where, self.integrity_sector)
        partitions = _u32(data, 72)
        implementation = _u32(data, 76)
        start = 16 + _u16(data, 10) - implementation
        if partitions != 1 or start != 88:
            raise UnsupportedRecord(
                "%s: %d partitions and %d bytes of implementation use leave "
                "no single free-space and size pair" % (where, partitions, implementation)
            )
        free, size = _u32(data, 80), _u32(data, 84)
        if size != self.partition_blocks:
            raise MediaFormatError(
                "%s: size entry %d disagrees with the partition length %d"
                % (where, size, self.partition_blocks)
            )
        if free > self.partition_blocks:
            raise MediaFormatError(
                "%s: free space entry %d exceeds the partition" % (where, free)
            )
        return free, size

    # -- partition access ----------------------------------------------

    def _read_partition_block(self, block: int, where: str) -> bytes:
        if block >= self.partition_blocks:
            raise MediaFormatError(
                "%s: block %d lies outside the partition" % (where, block)
            )
        offset = (self.partition_start + block) * self.block_size
        return self._read_bytes(offset, self.block_size, where)

    def _read_blocks(self, block: int, within: int, count: int,
                     where: str) -> bytes:
        if block + (within + count + self.block_size - 1) // self.block_size > (
            self.partition_blocks
        ):
            raise MediaFormatError(
                "%s: allocation extent at block %d lies outside the partition"
                % (where, block)
            )
        offset = (self.partition_start + block) * self.block_size + within
        return self._read_bytes(offset, count, where)

    # -- file entries --------------------------------------------------

    def file_entry(self, block: int) -> Tuple[int, Tuple[Tuple[int, int], ...]]:
        """Return the information length and allocation extents of a file.

        A file entry and an extended file entry share the tag, the
        information length and the allocation descriptors but place the
        descriptor lengths at different offsets.
        """
        where = "file entry at block %d" % block
        data = self._read_partition_block(block, where)
        check_descriptor(
            data, (TAG_FILE_ENTRY, TAG_EXTENDED_FILE_ENTRY), where, block
        )
        information_length = _u64(data, 56)
        start, end = allocation_span(data, where)
        extents = []
        for offset in range(start, end, 8):
            length = _extent_length(
                _u32(data, offset), "%s extent %d" % (where, len(extents))
            )
            extents.append((length, _u32(data, offset + 4)))
        return information_length, tuple(extents)

    def read(self, block: int, offset: int = 0, limit: int | None = None) -> bytes:
        """Read a logical file range, keeping the offset across extents."""
        if offset < 0 or (limit is not None and limit < 0):
            raise ValueError("invalid file range")
        where = "file at block %d" % block
        information_length, extents = self.file_entry(block)
        remaining = max(0, information_length - offset)
        if limit is not None:
            remaining = min(remaining, limit)
        chunks = []
        skip = offset
        for length, start in extents:
            if not remaining:
                break
            if skip >= length:
                skip -= length
                continue
            take = min(length - skip, remaining)
            chunks.append(self._read_blocks(start, skip, take, where))
            remaining -= take
            skip = 0
        if remaining:
            raise MediaFormatError(
                "%s: allocation extents end %d bytes before the declared size"
                % (where, remaining)
            )
        return b"".join(chunks)

    # -- directories ---------------------------------------------------

    def entries(self, block: int) -> Tuple[Entry, ...]:
        """Return the directory entries stored in a directory file."""
        where = "directory at block %d" % block
        data = self.read(block)
        entries = []
        offset = 0
        while offset + 38 <= len(data):
            record = data[offset:]
            check_descriptor(record, (TAG_FILE_IDENTIFIER,), where)
            name_length = record[19]
            implementation_length = _u16(record, 36)
            total = (38 + implementation_length + name_length + 3) // 4 * 4
            if total > len(record):
                raise MediaFormatError("%s: directory entry is truncated" % where)
            if name_length:
                raw = record[
                    38 + implementation_length:38 + implementation_length + name_length
                ]
                characteristics = record[18]
                entries.append(
                    Entry(
                        name=decode_identifier(raw),
                        is_directory=bool(characteristics & CHARACTERISTIC_DIRECTORY),
                        block=_u32(record, 24),
                    )
                )
            offset += total
        return tuple(entries)


def read_file_range(volume: UDFVolume, block: int) -> Callable[[int, int], bytes]:
    """Return a bounded ``read_at(offset, size)`` reader for a logical file."""

    def read_at(offset: int, size: int) -> bytes:
        return volume.read(block, offset, size)

    return read_at


def partition_descriptors(volume: UDFVolume) -> Tuple[Tuple[int, bytes], ...]:
    """Return the sector and bytes of every partition descriptor copy.

    An anchor names a main and a reserve volume descriptor sequence, and
    each sequence carries its own copy of the partition descriptor, so a
    caller that grows the partition has to rewrite every copy.  The copies
    must agree on the partition they describe.
    """
    copies: Tuple[Tuple[int, bytes], ...] = ()
    for length, start in (
        (volume.main_length, volume.main_sector),
        (volume.reserve_length, volume.reserve_sector),
    ):
        if not length:
            continue
        if length % SECTOR_SIZE:
            raise MediaFormatError(
                "volume descriptor sequence length %d is not sector aligned" % length
            )
        found = []
        for sector in range(start, start + length // SECTOR_SIZE):
            data = volume.sector(sector)
            if not any(data[:16]):
                continue
            tag_id = _u16(data, 0)
            if tag_id not in VOLUME_DESCRIPTOR_TAGS:
                raise MediaFormatError(
                    "volume descriptor at sector %d has unrecognised tag %d"
                    % (sector, tag_id)
                )
            check_descriptor(data, VOLUME_DESCRIPTOR_TAGS, "volume descriptor", sector)
            if tag_id == TAG_PARTITION:
                found.append((sector, data))
            elif tag_id == TAG_TERMINATOR:
                break
        if len(found) != 1:
            raise MediaFormatError(
                "volume descriptor sequence at sector %d carries %d partition "
                "descriptors, expected one" % (start, len(found))
            )
        copies += tuple(found)
    if not copies:
        raise MediaFormatError("the volume declares no partition descriptor")
    described = {(_u32(data, 188), _u32(data, 192)) for _, data in copies}
    if len(described) != 1:
        raise MediaFormatError(
            "the partition descriptor copies describe different partitions"
        )
    return copies
