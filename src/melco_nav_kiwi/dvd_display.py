# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Author two relocated display parcels on a supported MMM runtime DVD bridge."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
import os
from pathlib import Path
import struct
import tempfile

from .common import DiscImage, MediaFormatError, RecordFormatError, UnsupportedMedia, UnsupportedRecord
from .common.display_roads import (
    author_parcels, disconnect_neighbors, export_bounds, load_network, select_parcels, verify_network,
)
from .common.iso9660 import shared_root_records
from .common.parcel_index import INDEX_TARGET, ParcelEntry, ParcelIndex
from .common.udf import SECTOR_SIZE, check_descriptor, crc16
from .edit import _Patch, _apply, _copy_image
from .export import export_roads
from .extract import EXTRACT_PROFILE
from .inspect import identify

COMMAND = "build-display-dvd"
BLOCK_SIZE = 32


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


def build_display_dvd(image: str, geojson: str, out: str) -> dict:
    """Grow the runtime map files in final-sector padding and relocate the two slots."""
    output = Path(out).absolute()
    if os.path.lexists(output):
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
        summary = []
        sizes = {}
        for (selector, entry, _, _), frame in zip(selected, frames):
            size = sizes.setdefault(entry.target, disc.file_size(entry.target))
            offset = size + len(appended[entry.target])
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

        patches = _dvd_patches(disc, read_at, edits, appended)
        bounds = export_bounds(bbox, expected)
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".kiwi-dvd-") as work:
            staged = Path(work, "authored.iso")
            _copy_image(disc.path, staged)
            _apply(staged, patches)
            with DiscImage(staged) as rebuilt, staged.open("rb") as view:
                if (rebuilt.udf_revision != disc.udf_revision or rebuilt.labels != disc.labels
                        or rebuilt.names() != disc.names()):
                    raise MediaFormatError("rebuilt runtime DVD format or catalog differs")

                def read_rebuilt(offset, length):
                    view.seek(offset)
                    return view.read(length)

                for name, payload in appended.items():
                    if rebuilt.read_file(name, sizes[name], len(payload)) != payload:
                        raise MediaFormatError("the relocated runtime DVD parcels differ")
                final_spans = {
                    name: _merged_span(rebuilt, *rebuilt.volume.file_entry(rebuilt.files[name].block))
                    for name in edits.keys() | appended.keys()
                }
                shared_root_records(read_rebuilt, final_spans)
            verify_network(expected, seam, export_roads(staged, bbox=bounds))
            os.link(staged, output)
    return {
        "parcels": summary, "bbox": bounds, "links": len(roads), "seam_junctions": seam,
        "detached_boundary_arms": detached,
        "grown_files": {name: {"old_size": sizes[name], "new_size": sizes[name] + len(payload)}
                        for name, payload in appended.items()},
    }
