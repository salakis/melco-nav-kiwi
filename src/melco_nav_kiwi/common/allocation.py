# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Plan the sectors a grown map file and the files behind it come to use.

An MMM runtime DVD carries a UDF 1.02 partition without a space bitmap, so
the file tree is the only allocation map: a file entry block, a directory
extent and every allocation extent name the sectors a logical file owns.
This module walks that tree, joins the claims into one sector map and plans
the change the display writer needs when an authored payload no longer
fits the unused tail of its map file: which files own the sectors the
growth needs, where those files move, and how the partition, the image and
the backup anchor grow with them.

The planner works on plain data.  It reads a volume only through
``UDFVolume.file_entry`` and ``UDFVolume.entries`` and never writes, so a
caller can run it against an image it will not modify and report the plan
before any byte changes.  Every case it cannot prove stays an error.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Dict, Mapping, Sequence, Tuple

from .errors import RecordFormatError, UnsupportedMedia, UnsupportedRecord
from .udf import SECTOR_SIZE, UDFVolume


def _blocks(length: int) -> int:
    """Return the number of sectors a byte length occupies."""
    return (length + SECTOR_SIZE - 1) // SECTOR_SIZE


def _label(entry: "MapEntry") -> str:
    return "/".join(entry.path) or "the root directory"


@dataclass(frozen=True)
class MapEntry:
    """One logical file or directory and the partition blocks it owns."""

    path: Tuple[str, ...]
    block: int
    information_length: int
    extents: Tuple[Tuple[int, int], ...]
    is_directory: bool

    def runs(self) -> Tuple[Tuple[int, int], ...]:
        """Return ``(first block, block count)`` for each extent."""
        return tuple((block, _blocks(length)) for length, block in self.extents)

    def sectors(self) -> int:
        """Return the number of partition blocks the extents occupy."""
        return sum(_blocks(length) for length, _ in self.extents)

    def extent_bytes(self) -> int:
        """Return the byte length the allocation extents cover."""
        return sum(length for length, _ in self.extents)

    def contiguous(self) -> bool:
        """Say whether the extents form one increasing, gap-free run."""
        at = None
        for length, block in self.extents:
            if length <= 0 or (at is not None and block != at):
                return False
            at = block + _blocks(length)
        return at is not None


@dataclass(frozen=True)
class Run:
    """A contiguous run of partition blocks."""

    first: int
    blocks: int

    @property
    def end(self) -> int:
        """Return one past the run's last block."""
        return self.first + self.blocks

    @property
    def bytes(self) -> int:
        """Return the run's length in bytes."""
        return self.blocks * SECTOR_SIZE


@dataclass(frozen=True)
class Geometry:
    """The partition and image a plan has to stay inside."""

    partition_start: int
    partition_blocks: int
    image_sectors: int


@dataclass(frozen=True)
class Growth:
    """One map file that grows into freshly allocated sectors."""

    entry: MapEntry
    payload_at: int
    information_length: int
    extents: Tuple[Tuple[int, int], ...]
    first: int
    blocks: int

    @property
    def payload(self) -> int:
        """Return the payload length the growth has to hold."""
        return self.information_length - self.payload_at


@dataclass(frozen=True)
class Relocation:
    """One owner file moved out of the way, with its size unchanged."""

    entry: MapEntry
    extents: Tuple[Tuple[int, int], ...]
    first: int
    blocks: int

    @property
    def reused(self) -> int:
        """Return the byte length the relocation has to copy."""
        return self.entry.extent_bytes()


@dataclass(frozen=True)
class VolumePlan:
    """Everything a writer has to patch to grow the volume."""

    growths: Tuple[Growth, ...]
    relocations: Tuple[Relocation, ...]
    partition_start: int
    partition_blocks: int
    image_sectors: int
    anchor_sector: int
    appended_sectors: int
    freed: Tuple[Run, ...]
    unallocated: Tuple[Run, ...]


def added_blocks(plan: VolumePlan, geometry: Geometry) -> int:
    """Return how many partition blocks a plan adds to the volume."""
    return plan.partition_blocks - geometry.partition_blocks


def allocation_map(volume: UDFVolume) -> Tuple[MapEntry, ...]:
    """Return every directory and file the UDF tree reaches.

    The walk starts at the root file entry and follows the directory
    entries, so it sees nested files that ``DiscImage.names()`` does not
    list.  A block reached twice, or two entries with one path, means the
    volume stores shared or ambiguous structure, which the writer refuses
    to reason about.
    """
    entries = []
    seen: Dict[int, Tuple[str, ...]] = {}
    pending = [((), volume.root_block, True)]
    while pending:
        path, block, is_directory = pending.pop()
        if block in seen:
            raise UnsupportedMedia(
                "the runtime DVD shares file entry block %d between %s and %s"
                % (block, "/".join(seen[block]) or "the root directory",
                   "/".join(path) or "the root directory")
            )
        seen[block] = path
        length, extents = volume.file_entry(block)
        entries.append(MapEntry(path, block, length, extents, is_directory))
        if is_directory:
            for item in volume.entries(block):
                pending.append((path + (item.name,), item.block, item.is_directory))
    entries.sort(key=lambda item: (item.path, item.block))
    paths = [item.path for item in entries]
    if len(set(paths)) != len(paths):
        raise UnsupportedMedia("the runtime DVD names two entries with one path")
    return tuple(entries)


def sector_owners(entries: Sequence[MapEntry]) -> Dict[int, MapEntry]:
    """Join every claim into one block-to-entry map.

    A file entry occupies its own block and each allocation extent occupies
    the blocks it spans, so a block owned twice means two files share
    storage and the plan cannot tell which one a rewrite would keep.
    """
    owners: Dict[int, MapEntry] = {}
    for entry in entries:
        claims = [(entry.block, 1)]
        claims.extend((block, _blocks(length)) for length, block in entry.extents)
        for block, count in claims:
            for at in range(block, block + count):
                if at in owners:
                    raise UnsupportedMedia(
                        "the runtime DVD shares block %d between %s and %s"
                        % (at, _label(owners[at]), _label(entry))
                    )
                owners[at] = entry
    return owners


def free_runs(claimed: Collection[int], blocks: int) -> Tuple[Run, ...]:
    """Return the maximal runs of partition blocks no claim covers."""
    runs = []
    at = 0
    for block in sorted(block for block in claimed if block < blocks):
        if block > at:
            runs.append(Run(at, block - at))
        at = block + 1
    if at < blocks:
        runs.append(Run(at, blocks - at))
    return tuple(runs)


def _growth(entry: MapEntry, payload: int, geometry: Geometry) -> Growth:
    """Return how one file grows into the sectors that follow it."""
    if entry.is_directory:
        raise UnsupportedRecord("%s is a directory and cannot hold a payload" % _label(entry))
    if not payload:
        raise RecordFormatError("an authored payload needs at least one byte")
    if not entry.extents:
        raise UnsupportedMedia("%s records no allocation extent" % _label(entry))
    if entry.extent_bytes() != entry.information_length:
        raise UnsupportedMedia(
            "%s records %d bytes for an information length of %d, so its last "
            "sector boundary is ambiguous"
            % (_label(entry), entry.extent_bytes(), entry.information_length)
        )
    if not entry.contiguous():
        raise UnsupportedMedia(
            "%s is not one contiguous extent, so it cannot grow in place" % _label(entry)
        )
    length = entry.information_length
    boundary = -(-length // SECTOR_SIZE) * SECTOR_SIZE
    information_length = boundary + payload
    last_extent, last_block = entry.extents[-1]
    grown = last_extent + (information_length - length)
    if grown >= 1 << 30:
        raise UnsupportedRecord(
            "the grown extent of %s overflows its allocation descriptor" % _label(entry)
        )
    first = last_block + _blocks(last_extent)
    blocks = _blocks(grown) - _blocks(last_extent)
    if first + blocks > geometry.partition_blocks:
        raise UnsupportedMedia(
            "growing %s would leave the partition at block %d" % (_label(entry), first + blocks)
        )
    return Growth(entry, boundary, information_length,
                  entry.extents[:-1] + ((grown, last_block),), first, blocks)


def plan_growth(entries: Sequence[MapEntry], geometry: Geometry,
                payloads: Mapping[int, int]) -> VolumePlan:
    """Plan where each payload lands and which files move out of the way.

    ``payloads`` maps a file entry block to the byte length to append.  The
    payload goes at the first sector boundary at or after the file's end,
    so the allocation always grows by at least one sector.  The files that
    own the sectors the growth needs move whole, as one contiguous run each,
    to a new tail behind the image, and the partition grows to cover that
    tail.
    """
    if not payloads:
        raise RecordFormatError("the plan needs at least one authored payload")
    by_block: Dict[int, MapEntry] = {}
    for entry in entries:
        if entry.block in by_block:
            raise UnsupportedMedia("the runtime DVD shares a file entry block")
        by_block[entry.block] = entry
    owners = sector_owners(entries)

    growths = []
    needed: Dict[int, int] = {}
    moving: Dict[int, MapEntry] = {}
    for block in sorted(payloads):
        entry = by_block.get(block)
        if entry is None:
            raise RecordFormatError("the payload names no file entry block")
        growth = _growth(entry, payloads[block], geometry)
        for at in range(growth.first, growth.first + growth.blocks):
            if at in needed:
                raise UnsupportedRecord("two grown files need block %d" % at)
            needed[at] = block
            owner = owners.get(at)
            if owner is None:
                continue
            if owner.block == at:
                raise UnsupportedMedia(
                    "block %d holds the file entry of %s, which cannot move"
                    % (at, _label(owner))
                )
            if owner.block == block:
                raise UnsupportedRecord("%s already owns block %d" % (_label(owner), at))
            if owner.block in payloads:
                raise UnsupportedRecord("the grown files overlap at block %d" % at)
            if owner.is_directory:
                raise UnsupportedMedia(
                    "%s owns block %d, which the growth needs, but a directory cannot move"
                    % (_label(owner), at)
                )
            if not owner.contiguous():
                raise UnsupportedMedia(
                    "%s owns block %d but is not one contiguous extent"
                    % (_label(owner), at)
                )
            if owner.extent_bytes() < owner.information_length:
                raise UnsupportedMedia(
                    "%s records %d bytes for an information length of %d"
                    % (_label(owner), owner.extent_bytes(), owner.information_length)
                )
            moving[owner.block] = owner
        growths.append(growth)

    relocations = []
    cursor = geometry.image_sectors
    for block in sorted(moving):
        entry = moving[block]
        count = entry.sectors()
        first = cursor - geometry.partition_start
        if first < 0:
            raise UnsupportedMedia("the appended tail starts before the partition")
        cursor += count
        placed = []
        at = first
        for length, _ in entry.extents:
            placed.append((length, at))
            at += _blocks(length)
        relocations.append(Relocation(entry, tuple(placed), first, count))

    final: Dict[int, int] = {}
    for entry in entries:
        final[entry.block] = entry.block
    for entry in entries:
        if entry.block in moving:
            continue
        for block, count in entry.runs():
            for at in range(block, block + count):
                if at in final:
                    raise UnsupportedRecord("the allocation map overlaps block %d" % at)
                final[at] = entry.block
    for growth in growths:
        for at in range(growth.first, growth.first + growth.blocks):
            if at in final:
                raise UnsupportedRecord("the grown allocation would overlap block %d" % at)
            final[at] = growth.entry.block
    for relocation in relocations:
        at = relocation.first
        for length, _ in relocation.entry.extents:
            for block in range(at, at + _blocks(length)):
                if block in final:
                    raise UnsupportedRecord("the relocation would overlap block %d" % block)
                final[block] = relocation.entry.block
            at += _blocks(length)

    highest = max(final) if final else 0
    partition_blocks = max(geometry.partition_blocks, highest + 1)
    image_sectors = cursor + 1
    anchor_sector = cursor
    if anchor_sector < geometry.partition_start + partition_blocks:
        raise RecordFormatError("the appended anchor would fall inside the partition")
    if geometry.partition_start + partition_blocks > image_sectors:
        raise RecordFormatError("the grown partition does not fit the image")
    return VolumePlan(
        growths=tuple(growths), relocations=tuple(relocations),
        partition_start=geometry.partition_start, partition_blocks=partition_blocks,
        image_sectors=image_sectors, anchor_sector=anchor_sector,
        appended_sectors=image_sectors - geometry.image_sectors,
        freed=tuple(Run(relocation.entry.runs()[0][0], relocation.entry.sectors())
                    for relocation in relocations),
        unallocated=free_runs(final, partition_blocks),
    )
