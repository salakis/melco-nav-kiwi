# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Author two relocated display parcels on a supported MMM runtime DVD bridge."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
import os
from pathlib import Path
import struct
import tempfile
from typing import Dict, Mapping, Sequence, Tuple

from .common import DiscImage, MediaFormatError, RecordFormatError, UnsupportedMedia, UnsupportedRecord
from .common.allocation import (
    Geometry, MapEntry, VolumePlan, allocation_map, free_runs, plan_growth, sector_owners,
)
from .common.display_roads import (
    author_parcels, disconnect_neighbors, export_bounds, load_network, select_parcels, verify_network,
)
from .common.iso9660 import (
    catalog_path_records, retarget_record, shared_root_records, volume_descriptors,
    volume_space_size, with_volume_space,
)
from .common.parcel_index import INDEX_TARGET, ParcelEntry, ParcelIndex
from .common.udf import (
    SECTOR_SIZE, TAG_ANCHOR, TAG_EXTENDED_FILE_ENTRY, TAG_FILE_ENTRY, TAG_FILE_IDENTIFIER,
    TAG_FILE_SET, VOLUME_DESCRIPTOR_TAGS, check_descriptor, crc16, partition_descriptors,
    refresh_descriptor, write_extents,
)
from .edit import _Patch, _apply, _copy_image
from .export import export_roads
from .extract import EXTRACT_PROFILE
from .inspect import identify

COMMAND = "build-display-dvd"
BLOCK_SIZE = 32
ENCODINGS = ("ascii", "utf-16-be")
TREES = ("iso9660", "joliet")
DESCRIPTOR_TAGS = VOLUME_DESCRIPTOR_TAGS + (
    TAG_FILE_SET, TAG_FILE_ENTRY, TAG_EXTENDED_FILE_ENTRY, TAG_FILE_IDENTIFIER,
)


def _relocate(entry: ParcelEntry, offset: int, length: int) -> bytes:
    sector, within = divmod(offset, SECTOR_SIZE)
    if within % BLOCK_SIZE or length % BLOCK_SIZE or sector >= 1 << 24:
        raise RecordFormatError("the relocated DVD parcel is outside the DSA address space")
    dsa, = struct.unpack_from(">I", entry.record, 2)
    record = bytearray(entry.record)
    struct.pack_into(">IH", record, 2, sector << 8 | (dsa & 0xC0) | within // BLOCK_SIZE,
                     length // BLOCK_SIZE)
    struct.pack_into(">H", record, 20, length // BLOCK_SIZE)
    return bytes(record)


def _file_extents(disc: DiscImage) -> dict[int, tuple[int, tuple[tuple[int, int], ...]]]:
    volume = disc.volume
    entries = {}
    pending = [volume.root_block]
    while pending:
        directory = pending.pop()
        if directory in entries:
            raise UnsupportedMedia("runtime DVD contains shared directory storage")
        entries[directory] = volume.file_entry(directory)
        for entry in volume.entries(directory):
            if entry.is_directory:
                pending.append(entry.block)
            else:
                if entry.block in entries:
                    raise UnsupportedMedia("runtime DVD contains shared file storage")
                entries[entry.block] = volume.file_entry(entry.block)
    return entries


def _check_unshared(files, block: int) -> None:
    owned = files[block][1]
    for length, start in owned:
        end = start + (length + SECTOR_SIZE - 1) // SECTOR_SIZE
        for other, (_, extents) in files.items():
            if other == block:
                continue
            if start <= other < end or any(
                start < at + (count + SECTOR_SIZE - 1) // SECTOR_SIZE and at < end
                for count, at in extents
            ):
                raise UnsupportedMedia("a changed runtime file shares an optical sector")


def _merged_span(disc: DiscImage, size: int, extents: tuple[tuple[int, int], ...]) -> tuple[int, int]:
    if not extents:
        raise UnsupportedMedia("a changed runtime file has no recorded extent")
    start = (disc.volume.partition_start + extents[0][1]) * SECTOR_SIZE
    at = start
    for length, block in extents:
        if (disc.volume.partition_start + block) * SECTOR_SIZE != at or not length:
            raise UnsupportedMedia("runtime DVD writer needs a contiguous ISO file extent")
        at += length
    if at - start != size:
        raise UnsupportedMedia("the runtime file size disagrees with its allocation descriptors")
    return start, size


def _udf_tail(disc: DiscImage, block: int, old_size: int, last: tuple[int, int], growth: int) -> _Patch:
    sector = disc.volume.partition_start + block
    before = disc.volume.sector(sector)
    check_descriptor(before, (261,), "runtime DVD file entry", block)
    flags, = struct.unpack_from("<H", before, 34)
    attrs, count = struct.unpack_from("<II", before, 168)
    end = 176 + attrs + count
    crc_length, = struct.unpack_from("<H", before, 10)
    if flags & 7 or not count or end > SECTOR_SIZE:
        raise UnsupportedMedia("runtime DVD writer needs checksummed short allocation descriptors")
    if struct.unpack_from("<II", before, end - 8) != last:
        raise MediaFormatError("the final DVD extent differs from its checked file entry")
    after = bytearray(before)
    struct.pack_into("<Q", after, 56, old_size + growth)
    struct.pack_into("<I", after, end - 8, last[0] + growth)
    crc_length = max(crc_length, end - 16)
    struct.pack_into("<H", after, 10, crc_length)
    struct.pack_into("<H", after, 8, crc16(after[16:16 + crc_length]))
    after[4] = (sum(after[:16]) - after[4]) % 256
    return _Patch(sector * SECTOR_SIZE, before, bytes(after))


def _dvd_patches(disc: DiscImage, read_at, edits, appended: dict[str, bytes]) -> list[_Patch]:
    files = _file_extents(disc)
    blocks = {name: disc.files[name].block for name in edits.keys() | appended.keys()}
    spans = {}
    for name, block in blocks.items():
        _check_unshared(files, block)
        spans[name] = _merged_span(disc, *files[block])
    catalog = shared_root_records(read_at, spans)
    patches = []
    for name, payload in appended.items():
        start, size = spans[name]
        last = files[blocks[name]][1][-1]
        padding = -last[0] % SECTOR_SIZE
        if len(payload) > padding or size + len(payload) >= 1 << 32:
            raise UnsupportedRecord(f"authored parcels exceed the final sector padding in {name}")
        old = read_at(start + size, padding)
        if len(old) != padding or any(old):
            raise UnsupportedMedia(f"final sector padding in {name} is not entirely empty")
        patches.append(_Patch(start + size, old[:len(payload)], payload))
        patches.append(_udf_tail(disc, blocks[name], size, last, len(payload)))
        for at, before in catalog[name]:
            after = bytearray(before)
            struct.pack_into("<I", after, 10, size + len(payload))
            struct.pack_into(">I", after, 14, size + len(payload))
            patches.append(_Patch(at, before, bytes(after)))
    for name, rows in edits.items():
        start, size = spans[name]
        for offset, before, after in rows:
            if offset < 0 or offset + len(before) > size or len(before) != len(after):
                raise RecordFormatError("a runtime DVD edit exceeds its original file span")
            patches.append(_Patch(start + offset, before, after))
    patches.sort(key=lambda p: p.offset)
    if any(a.offset + len(a.before) > b.offset for a, b in zip(patches, patches[1:])):
        raise MediaFormatError("runtime DVD edits overlap")
    return patches


@dataclass(frozen=True)
class _Write:
    """One planned write, with the purpose and metadata the report carries."""

    offset: int
    before: bytes
    after: bytes
    purpose: str
    fields: Tuple[Tuple[str, object, object], ...] = ()

    def patch(self) -> _Patch:
        return _Patch(self.offset, self.before, self.after)

    def report(self) -> dict:
        return {
            "offset": self.offset,
            "length": len(self.after),
            "purpose": self.purpose,
            "old_sha256": sha256(self.before).hexdigest() if self.before else None,
            "new_sha256": sha256(self.after).hexdigest(),
            "old_hex": self.before.hex(),
            "new_hex": self.after.hex(),
            "old_bytes": len(self.before),
            "new_bytes": len(self.after),
            "fields": [{"field": name, "old": old, "new": new}
                       for name, old, new in self.fields],
        }



def _entry_span(volume, entry: MapEntry) -> Tuple[int, int]:
    """Return the physical start and information length of one map entry."""
    if not entry.contiguous():
        raise UnsupportedMedia("runtime DVD writer needs a contiguous file extent")
    return (volume.partition_start + entry.runs()[0][0]) * SECTOR_SIZE, entry.information_length


def _extent_report(volume, extents: Sequence[Tuple[int, int]]) -> list[dict]:
    """Return one report entry per allocation extent."""
    return [{"length": length, "block": block, "sector": volume.partition_start + block}
            for length, block in extents]


def _carries_descriptor(block: int, data: bytes) -> bool:
    """Say whether a partition block starts with a valid UDF descriptor."""
    if len(data) < 16:
        return False
    try:
        check_descriptor(data, DESCRIPTOR_TAGS, "partition block", block)
    except MediaFormatError:
        return False
    return True


def _free_report(volume, runs, cleared, read_at) -> Tuple[list, list, int]:
    """Split unallocated runs into free space and volume structure.

    A run counts as volume structure when its first sector starts with a
    valid UDF descriptor, so the free space a plan reports never names a
    sector the volume still uses.  ``cleared`` names blocks a planned write
    zeroes, which are free even though the source still holds a descriptor
    there.
    """
    free, structures, blocks = [], [], 0
    for run in runs:
        at = (volume.partition_start + run.first) * SECTOR_SIZE
        report = {"first_block": run.first, "first_sector": volume.partition_start + run.first,
                  "blocks": run.blocks, "bytes": run.bytes}
        if run.first not in cleared and _carries_descriptor(
                run.first, read_at(at, SECTOR_SIZE)):
            structures.append(report)
            continue
        report["zeroed"] = run.first in cleared or not any(read_at(at, run.bytes))
        free.append(report)
        blocks += run.blocks
    return free, structures, blocks


def _anchor_source(read_at, volume) -> Tuple[int | None, bytes]:
    """Return the last sector and the anchor descriptor the growth carries over.

    A backup anchor addresses the sequences the volume already uses, so a
    moved copy keeps that descriptor and only takes a new location.  A
    source that ends without one borrows the main anchor at sector 256.
    """
    last = volume.image_sectors - 1
    data = read_at(last * SECTOR_SIZE, SECTOR_SIZE)
    if len(data) == SECTOR_SIZE:
        try:
            check_descriptor(data, (TAG_ANCHOR,), "backup anchor volume descriptor", last)
        except MediaFormatError:
            return None, volume.anchor()
        return last, data
    return None, volume.anchor()


def _growth_writes(disc: DiscImage, read_at, plan: VolumePlan,
                   payloads: Mapping[str, bytes], edits, entries: Sequence[MapEntry]
                   ) -> Tuple[list[_Write], dict, Dict[int, bytes]]:
    """Build the writes and the report for a plan that allocates new sectors."""
    volume = disc.volume
    geometry = Geometry(volume.partition_start, volume.partition_blocks, volume.image_sectors)
    by_block = {entry.block: entry for entry in entries}
    names = {entry.block: "/".join(entry.path) for entry in entries}
    integrity = volume.integrity_entries()
    writes: list[_Write] = []
    growth_report, relocation_report = [], []

    for growth in plan.growths:
        block = growth.entry.block
        name = names[block]
        payload = payloads[name]
        if len(payload) != growth.payload:
            raise RecordFormatError("the authored payload of %s changed size" % name)
        pad = growth.payload_at - growth.entry.information_length
        payload_at = (volume.partition_start + growth.first) * SECTOR_SIZE - pad
        if pad:
            empty = read_at(payload_at, pad)
            if len(empty) != pad or any(empty):
                raise UnsupportedMedia(f"final sector padding in {name} is not entirely empty")
        start = payload_at + pad
        writes.append(_Write(
            start, read_at(start, growth.blocks * SECTOR_SIZE),
            payload.ljust(growth.blocks * SECTOR_SIZE, b"\0"),
            "authored payload in newly allocated sectors of %s" % name,
        ))
        last_extent, last_block = growth.entry.extents[-1]
        tail = _udf_tail(disc, block, growth.entry.information_length, (last_extent, last_block),
                         growth.information_length - growth.entry.information_length)
        writes.append(_Write(
            tail.offset, tail.before, tail.after, "udf file entry of %s" % name,
            (("information length", growth.entry.information_length,
              growth.information_length),
             ("final extent length", last_extent, growth.extents[-1][0]),
             ("descriptor tag CRC and checksum", "recorded", "rewritten")),
        ))
        growth_report.append({
            "file": name,
            "file_entry_block": block,
            "old_information_length": growth.entry.information_length,
            "new_information_length": growth.information_length,
            "old_extents": _extent_report(volume, growth.entry.extents),
            "new_extents": _extent_report(volume, growth.extents),
            "payload": len(payload),
            "payload_file_offset": growth.payload_at,
            "payload_offset": start,
            "pad_bytes": pad,
            "new_sectors": {"first_block": growth.first,
                            "first_sector": volume.partition_start + growth.first,
                            "blocks": growth.blocks},
        })

    moved: Dict[int, bytes] = {}
    for relocation in plan.relocations:
        entry = relocation.entry
        name = names[entry.block]
        origin = (volume.partition_start + entry.runs()[0][0]) * SECTOR_SIZE
        content = read_at(origin, relocation.reused)
        if len(content) != relocation.reused:
            raise MediaFormatError("the source ended inside a relocated allocation")
        target = (volume.partition_start + relocation.first) * SECTOR_SIZE
        before = read_at(target, relocation.reused)
        writes.append(_Write(target, before, content,
                             "relocated allocation of %s" % name))
        where = "file entry at block %d" % entry.block
        address = (volume.partition_start + entry.block) * SECTOR_SIZE
        descriptor = volume.sector(volume.partition_start + entry.block)
        updated = bytearray(descriptor)
        check_descriptor(updated, (TAG_FILE_ENTRY, TAG_EXTENDED_FILE_ENTRY), where, entry.block)
        covered = write_extents(updated, where, relocation.extents)
        refresh_descriptor(updated, cover=covered - 16)
        writes.append(_Write(
            address, descriptor, bytes(updated), "udf file entry of %s" % name,
            (("first extent block", entry.runs()[0][0], relocation.first),
             ("descriptor tag CRC and checksum", "recorded", "rewritten")),
        ))
        moved[entry.block] = content
        relocation_report.append({
            "file": name,
            "file_entry_block": entry.block,
            "information_length": entry.information_length,
            "bytes": relocation.reused,
            "old_extents": _extent_report(volume, entry.extents),
            "new_extents": _extent_report(volume, relocation.extents),
            "old_sector": volume.partition_start + entry.runs()[0][0],
            "new_sector": volume.partition_start + relocation.first,
            "content_sha256": sha256(content).hexdigest(),
        })

    for sector, descriptor in partition_descriptors(volume):
        updated = bytearray(descriptor)
        struct.pack_into("<I", updated, 192, plan.partition_blocks)
        refresh_descriptor(updated)
        writes.append(_Write(
            sector * SECTOR_SIZE, descriptor, bytes(updated),
            "udf partition descriptor at sector %d" % sector,
            (("partition length", geometry.partition_blocks, plan.partition_blocks),),
        ))

    descriptors = volume_descriptors(read_at)
    if descriptors.keys() != set(ENCODINGS):
        raise MediaFormatError("runtime DVD authoring requires ISO 9660 and Joliet descriptors")
    for tree, encoding in zip(TREES, ENCODINGS):
        sector, descriptor = descriptors[encoding]
        if volume_space_size(descriptor) != geometry.image_sectors:
            raise MediaFormatError("the %s volume space size disagrees with the image" % tree)
        writes.append(_Write(
            sector * SECTOR_SIZE, descriptor, with_volume_space(descriptor, plan.image_sectors),
            "%s volume descriptor at sector %d" % (tree, sector),
            (("volume space size", geometry.image_sectors, plan.image_sectors),),
        ))

    wanted = {growth.entry.path: _entry_span(volume, growth.entry) for growth in plan.growths}
    wanted.update({relocation.entry.path: _entry_span(volume, relocation.entry)
                   for relocation in plan.relocations})
    records = catalog_path_records(read_at, wanted)
    for growth in plan.growths:
        for index, (at, record) in enumerate(records[growth.entry.path]):
            writes.append(_Write(
                at, record, retarget_record(record, size=growth.information_length),
                "%s directory record of %s" % (TREES[index], names[growth.entry.block]),
                (("size", growth.entry.information_length, growth.information_length),),
            ))
    for relocation in plan.relocations:
        for index, (at, record) in enumerate(records[relocation.entry.path]):
            writes.append(_Write(
                at, record, retarget_record(
                    record, extent=(volume.partition_start + relocation.first) * SECTOR_SIZE),
                "%s directory record of %s" % (TREES[index], names[relocation.entry.block]),
                (("absolute LBA",
                  volume.partition_start + relocation.entry.runs()[0][0],
                  volume.partition_start + relocation.first),),
            ))

    cleared = set()
    last, anchor = _anchor_source(read_at, volume)
    if last is not None and last != plan.anchor_sector:
        writes.append(_Write(
            last * SECTOR_SIZE, anchor, bytes(SECTOR_SIZE),
            "old backup anchor volume descriptor at sector %d" % last,
            (("descriptor", "present", "cleared"),),
        ))
        cleared.add(last - volume.partition_start)
    moved_anchor = bytearray(anchor)
    refresh_descriptor(moved_anchor, location=plan.anchor_sector)
    write_at = plan.anchor_sector * SECTOR_SIZE
    writes.append(_Write(
        write_at, read_at(write_at, SECTOR_SIZE), bytes(moved_anchor),
        "backup anchor volume descriptor at sector %d" % plan.anchor_sector,
        (("location", last if last is not None else 256, plan.anchor_sector),),
    ))

    spans = {}
    for name in edits.keys() | payloads.keys():
        entry = by_block.get(disc.files[name].block)
        if entry is None:
            raise MediaFormatError("the runtime DVD has no allocation for %s" % name)
        spans[name] = _entry_span(volume, entry)
    for name, rows in edits.items():
        start, size = spans[name]
        for offset, before, after in rows:
            if offset < 0 or offset + len(before) > size or len(before) != len(after):
                raise RecordFormatError("a runtime DVD edit exceeds its original file span")
            writes.append(_Write(start + offset, before, after,
                                 "runtime record edit in %s" % name))
    free, structures, free_blocks = _free_report(volume, plan.unallocated, cleared, read_at)
    if integrity is not None:
        sector = volume.integrity_sector
        before = volume.sector(sector)
        updated = bytearray(before)
        struct.pack_into("<I", updated, 80, free_blocks)
        struct.pack_into("<I", updated, 84, plan.partition_blocks)
        refresh_descriptor(updated)
        writes.append(_Write(
            sector * SECTOR_SIZE, before, bytes(updated),
            "udf logical volume integrity descriptor at sector %d" % sector,
            (("free space blocks", integrity[0], free_blocks),
             ("partition size", integrity[1], plan.partition_blocks),
             ("descriptor tag CRC and checksum", "recorded", "rewritten")),
        ))
    writes.sort(key=lambda write: write.offset)
    _check_overlap(writes)

    report = {
        "mode": "allocate-sectors",
        "growth": growth_report,
        "relocations": relocation_report,
        "freed": [{"first_block": run.first, "first_sector": volume.partition_start + run.first,
                   "blocks": run.blocks, "bytes": run.bytes} for run in plan.freed],
        "free": free,
        "volume_structure": structures,
        "volume": {
            "partition_start": plan.partition_start,
            "old_partition_blocks": geometry.partition_blocks,
            "new_partition_blocks": plan.partition_blocks,
            "old_image_sectors": geometry.image_sectors,
            "new_image_sectors": plan.image_sectors,
            "old_image_bytes": geometry.image_sectors * SECTOR_SIZE,
            "new_image_bytes": plan.image_sectors * SECTOR_SIZE,
            "appended_sectors": plan.appended_sectors,
            "appended_bytes": plan.appended_sectors * SECTOR_SIZE,
            "new_anchor_sector": plan.anchor_sector,
        },
        "integrity": {
            "sector": volume.integrity_sector if integrity is not None else None,
            "offset": (volume.integrity_sector * SECTOR_SIZE
                       if integrity is not None else None),
            "old_free_space_blocks": integrity[0] if integrity is not None else 0,
            "new_free_space_blocks": free_blocks,
            "old_partition_blocks": integrity[1] if integrity is not None else 0,
            "new_partition_blocks": plan.partition_blocks,
            "updated": integrity is not None,
            "free_space_rule": (
                "the free-space entry becomes the number of partition blocks no file "
                "entry, directory extent, allocation extent or identified volume "
                "descriptor claims, which is the only count the writer can prove"
            ),
        },
        "metadata": [{"location": write.purpose, "offset": write.offset, "field": name,
                      "old": old, "new": new}
                     for write in writes for name, old, new in write.fields],
        "patches": [write.report() for write in writes],
        "moved": {names[block]: sha256(content).hexdigest()
                  for block, content in moved.items()},
    }
    return writes, report, moved


def _check_overlap(writes: Sequence[_Write]) -> None:
    """Refuse a plan whose writes would touch the same byte twice."""
    for first, second in zip(writes, writes[1:]):
        if first.offset + max(len(first.before), len(first.after)) > second.offset:
            raise MediaFormatError("runtime DVD edits overlap")


def _verify_growth(path: Path, plan: VolumePlan, payloads: Mapping[str, bytes],
                   moved: Mapping[int, bytes]) -> None:
    """Reopen a rebuilt image and check every planned reference."""
    with DiscImage(path) as rebuilt, path.open("rb") as view:
        volume = rebuilt.volume

        def read_at(offset, length):
            view.seek(offset)
            return view.read(length)

        entries = allocation_map(volume)
        sector_owners(entries)
        by_block = {entry.block: entry for entry in entries}
        for growth in plan.growths:
            entry = by_block[growth.entry.block]
            if (entry.extents != growth.extents
                    or entry.information_length != growth.information_length):
                raise MediaFormatError("the rebuilt file does not carry the planned extents")
            payload = payloads["/".join(entry.path)]
            if volume.read(entry.block, growth.payload_at, len(payload)) != payload:
                raise MediaFormatError("the rebuilt file does not carry the authored payload")
        for relocation in plan.relocations:
            entry = by_block[relocation.entry.block]
            if (entry.extents != relocation.extents
                    or entry.information_length != relocation.entry.information_length):
                raise MediaFormatError("the rebuilt relocation changed its size or run")
            if volume.read(entry.block) != moved[entry.block]:
                raise MediaFormatError("the relocated file lost bytes")
        if (volume.partition_blocks != plan.partition_blocks
                or volume.image_sectors != plan.image_sectors):
            raise MediaFormatError("the rebuilt volume length differs from the plan")
        volume.anchor(plan.anchor_sector)
        descriptors = volume_descriptors(read_at)
        for tree, encoding in zip(TREES, ENCODINGS):
            if volume_space_size(descriptors[encoding][1]) != plan.image_sectors:
                raise MediaFormatError("the rebuilt %s volume space size differs" % tree)
        claimed = set()
        for entry in entries:
            claimed.add(entry.block)
            for block, count in entry.runs():
                claimed.update(range(block, block + count))
        runs = free_runs(claimed, volume.partition_blocks)
        if runs != plan.unallocated:
            raise MediaFormatError("the rebuilt free space differs from the plan")
        _, _, free_blocks = _free_report(volume, runs, set(), read_at)
        integrity = volume.integrity_entries()
        if integrity is not None and integrity[0] != free_blocks:
            raise MediaFormatError("the rebuilt integrity free space differs from the map")
        wanted = {}
        for growth in plan.growths:
            entry = by_block[growth.entry.block]
            wanted[entry.path] = _entry_span(volume, entry)
        for relocation in plan.relocations:
            entry = by_block[relocation.entry.block]
            wanted[entry.path] = _entry_span(volume, entry)
        catalog_path_records(read_at, wanted)


def build_display_dvd(image: str, geojson: str, out: str | None = None, *,
                      allocate_sectors: bool = False, dry_run: bool = False) -> dict:
    """Author adjacent display parcels and relocate them on a runtime DVD.

    Allocate new sectors when requested. A dry run computes the same
    patch plan without writing an image.
    """
    if out is None and not dry_run:
        raise RecordFormatError("the build needs a destination image")
    output = Path(out).absolute() if out is not None else None
    if output is not None and not dry_run and os.path.lexists(output):
        raise FileExistsError(f"the destination already exists: {output}")
    roads, bbox = load_network(geojson)
    with DiscImage(image) as disc, open(image, "rb") as source:
        profile, _ = identify(disc)
        if profile.key != EXTRACT_PROFILE:
            raise UnsupportedMedia("build-display-dvd requires an MMM runtime DVD")
        index = ParcelIndex(disc.file_reader(INDEX_TARGET), disc.file_size(INDEX_TARGET))
        if index.stride != 142:
            raise UnsupportedRecord("build-display-dvd requires the 142-byte runtime level layout")
        grid, selected = select_parcels(disc.read_file, index, bbox)
        frames, seam, expected = author_parcels(
            roads, grid, [item[3] for item in selected], [item[2] for item in selected],
            full_chain_header=False,
        )
        edits, appended = defaultdict(list), defaultdict(bytes)
        detached = disconnect_neighbors(
            disc.read_file, index, grid, selected, edits, full_chain_header=False,
        )
        sizes, totals = {}, defaultdict(int)
        for (_, entry, _, _), frame in zip(selected, frames):
            sizes.setdefault(entry.target, disc.file_size(entry.target))
            totals[entry.target] += len(frame)
        plan = None
        bases = {}
        entries = ()
        if allocate_sectors:
            volume = disc.volume
            entries = allocation_map(volume)
            geometry = Geometry(volume.partition_start, volume.partition_blocks,
                                volume.image_sectors)
            blocks = {disc.files[name].block: name for name in totals}
            plan = plan_growth(entries, geometry,
                               {block: totals[name] for block, name in blocks.items()})
            bases = {blocks[growth.entry.block]: growth.payload_at
                     for growth in plan.growths}
        summary = []
        for (selector, entry, _, _), frame in zip(selected, frames):
            size = sizes.setdefault(entry.target, disc.file_size(entry.target))
            offset = bases.get(entry.target, size) + len(appended[entry.target])
            record = _relocate(entry, offset, len(frame))
            edits[INDEX_TARGET].append((entry.index_offset, entry.record, record))
            appended[entry.target] += frame
            summary.append({
                "parcel": asdict(selector), "target": entry.target, "index_offset": entry.index_offset,
                "old_offset": entry.offset, "new_offset": offset, "old_slot_size": entry.slot_size,
                "new_slot_size": len(frame),
            })

        def read_at(offset, length):
            source.seek(offset)
            return source.read(length)

        growth = None
        moved = {}
        if plan is None:
            patches = _dvd_patches(disc, read_at, edits, appended)
            writes = []
        else:
            writes, growth, moved = _growth_writes(disc, read_at, plan, appended, edits, entries)
            patches = [write.patch() for write in writes]
        bounds = export_bounds(bbox, expected)
        report = {
            "parcels": summary, "bbox": bounds, "links": len(roads), "seam_junctions": seam,
            "detached_boundary_arms": detached,
            "grown_files": {name: {"old_size": sizes[name],
                                   "new_size": bases.get(name, sizes[name]) + len(payload)}
                            for name, payload in appended.items()},
        }
        if writes:
            report["patches"] = [write.report() for write in writes]
        if dry_run:
            report["dry_run"] = True
            if growth is not None:
                report.update(growth)
            return report
        if output is None:
            raise RecordFormatError("the build needs a destination image")
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".kiwi-dvd-") as work:
            staged = Path(work, "authored.iso")
            _copy_image(disc.path, staged)
            _apply(staged, patches)
            if plan is not None:
                if staged.stat().st_size != plan.image_sectors * SECTOR_SIZE:
                    raise MediaFormatError("the rebuilt image length differs from the plan")
                _verify_growth(staged, plan, appended, moved)
            with DiscImage(staged) as rebuilt, staged.open("rb") as view:
                if (rebuilt.udf_revision != disc.udf_revision or rebuilt.labels != disc.labels
                        or rebuilt.names() != disc.names()):
                    raise MediaFormatError("rebuilt runtime DVD format or catalog differs")

                def read_rebuilt(offset, length):
                    view.seek(offset)
                    return view.read(length)

                for name, payload in appended.items():
                    if rebuilt.read_file(name, bases.get(name, sizes[name]), len(payload)) != payload:
                        raise MediaFormatError("the relocated runtime DVD parcels differ")
                final_spans = {
                    name: _merged_span(rebuilt, *rebuilt.volume.file_entry(rebuilt.files[name].block))
                    for name in edits.keys() | appended.keys()
                }
                shared_root_records(read_rebuilt, final_spans)
            verify_network(expected, seam, export_roads(staged, bbox=bounds))
            os.link(staged, output)
    if growth is not None:
        report.update(growth)
    return report
