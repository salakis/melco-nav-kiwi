# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Select and edit one existing shape on a complete two-disc MMM+ set."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from .common import DiscImage, MediaFormatError, UnsupportedMedia
from .common.errors import RecordFormatError, UnsupportedRecord
from .common.geometry import LocatedShape, locate_shape, replace_interpolation
from .common.iso9660 import check_shared_extents
from .common.manifest import (
    MANIFEST_FILE, VOLUME_DIRECTORY, InstallManifest, VolumeRecord,
    inflate_volume, parse_manifest, volume_layout, word_sum,
)
from .install import open_install_pair

MAP_TARGETS = ("0.1", "0.2")

# Empty DEFLATE blocks, starting at a byte boundary and ending in BFINAL.
# Each suffix covers a different length modulo five. An empty, non-final
# stored block adds five bytes before any of these suffixes.
EMPTY_BLOCK = bytes.fromhex("00 00 00 ff ff")
FINAL_BLOCKS = tuple(bytes.fromhex(tail) for tail in (
    "02 08 20 c0 00", "02 04 00 00 ff ff",
    "03 00", "02 0c 00", "02 08 30 00",
))


@dataclass(frozen=True)
class ShapeSelector:
    target: str
    parcel_offset: int
    display_class: int
    chain: int
    link: int


@dataclass(frozen=True)
class _Patch:
    offset: int
    before: bytes
    after: bytes


def _pack_volume(data: bytes, size: int) -> bytes:
    """Write a complete zlib stream within the original on-disc extent."""
    for level in (6, 7, 8, 9):
        stream = zlib.compressobj(level, wbits=-15)
        body = stream.compress(data)
        # A copy lets us try an ordinary final block before adding padding.
        finished = body + stream.copy().flush()
        if len(finished) + 6 == size:
            return b"\x78\x9c" + finished + struct.pack(">I", zlib.adler32(data))
        if len(finished) + 6 > size:
            continue
        body += stream.flush(zlib.Z_SYNC_FLUSH)
        spare = size - 6 - len(body)
        tail = FINAL_BLOCKS[spare % len(EMPTY_BLOCK)]
        if spare >= len(tail):
            padding = EMPTY_BLOCK * ((spare - len(tail)) // len(EMPTY_BLOCK))
            return b"\x78\x9c" + body + padding + tail + struct.pack(">I", zlib.adler32(data))
    raise UnsupportedRecord("the edited zlib stream does not fit its original extent")


def _change_checksum(manifest: bytes, name: str, checksum: int) -> bytes:
    lines = manifest.splitlines(keepends=True)
    matches = []
    for index, line in enumerate(lines):
        fields = line.split(b"\t")
        if (len(fields) == 6 and fields[0].strip() == b"CPY"
                and fields[1].strip().upper() == name.upper().encode("latin-1")):
            matches.append((index, fields))
    if len(matches) != 1:
        raise MediaFormatError("the manifest must name the edited volume once")
    index, fields = matches[0]
    field = re.fullmatch(rb"(\s*)([0-9]+)(\s*)", fields[5])
    digits = str(checksum).encode("ascii")
    if field is None or len(digits) > len(field[2]):
        raise UnsupportedRecord("the edited checksum does not fit its original manifest field")
    fields[5] = field[1] + digits.zfill(len(field[2])) + field[3]
    lines[index] = b"\t".join(fields)
    return b"".join(lines)


def _select(
    pair: list[DiscImage], manifest: InstallManifest, selector: ShapeSelector,
) -> tuple[int, int, VolumeRecord, bytes, bytes, LocatedShape]:
    if selector.target not in MAP_TARGETS:
        raise RecordFormatError("the parcel target must be 0.1 or 0.2")
    target = manifest.target(selector.target)
    if not 0 <= selector.parcel_offset < target.size:
        raise RecordFormatError("the parcel offset is outside the installed file")
    [(index, volume, offset, _)] = volume_layout(target, selector.parcel_offset, 1)
    owner = 0 if pair[0].has_member(VOLUME_DIRECTORY, volume.name) else 1
    raw = pair[owner].read_member(VOLUME_DIRECTORY, volume.name)
    data = inflate_volume(raw, volume)
    shape = locate_shape(data, offset, selector.display_class, selector.chain, selector.link)
    return owner, index, volume, raw, data, shape


def show_shape(first: str, second: str, selector: ShapeSelector) -> dict:
    """Export the selected link with endpoints suitable for a bounded edit."""
    with ExitStack() as stack:
        pair, _, manifest = open_install_pair(stack, first, second, "edit-road")
        _, _, _, _, data, shape = _select(pair, manifest, selector)
        return shape.geojson(data)


def _patches(disc: DiscImage, replacements: dict[str, tuple[bytes, bytes]]) -> list[_Patch]:
    changes = []
    spans = {}
    volume = disc.volume
    entries = {**disc.files, **{"MAP/" + k: v for k, v in disc.members("MAP").items()}}
    for name, (before, after) in replacements.items():
        size, extents = volume.file_entry(entries[name].block)
        if len(extents) != 1 or not size == len(before) == len(after):
            raise UnsupportedMedia("preserving the optical layout requires a same-size, contiguous %s" % name)
        length, block = extents[0]
        if length < size:
            raise MediaFormatError("short UDF extent for %s" % name)
        offset = (volume.partition_start + block) * volume.block_size
        spans[name] = offset, size
        changes.append(_Patch(offset, before, after))
    for name, entry in entries.items():
        _, extents = volume.file_entry(entry.block)
        for length, block in extents:
            offset = (volume.partition_start + block) * volume.block_size
            if any(name != edited and offset < start + size and start < offset + length
                   for edited, (start, size) in spans.items()):
                raise MediaFormatError("edited extent overlaps %s" % name)
    with open(disc.path, "rb") as image:
        def read_at(offset, length):
            image.seek(offset)
            return image.read(length)
        check_shared_extents(read_at, spans)
    return changes


def _copy_image(source: str, output: Path) -> None:
    if sys.platform == "darwin":
        result = subprocess.run(["/bin/cp", "-c", str(Path(source).resolve()), str(output)],
                                capture_output=True, text=True)
        if result.returncode:
            raise OSError(result.stderr.strip())
        output.chmod(output.stat().st_mode | 0o200)
    else:
        shutil.copyfile(source, output)


def _apply(image: Path, changes: list[_Patch]) -> None:
    with image.open("r+b") as handle:
        for patch in changes:
            handle.seek(patch.offset)
            if handle.read(len(patch.before)) != patch.before:
                raise MediaFormatError("the copied image differs at an edited extent")
            handle.seek(patch.offset)
            handle.write(patch.after)
        handle.flush()
        for patch in changes:
            handle.seek(patch.offset)
            if handle.read(len(patch.after)) != patch.after:
                raise MediaFormatError("the copied image did not retain its edit")


def edit_road(first: str, second: str, selector: ShapeSelector, geojson: str,
              out: str) -> tuple[str, int, int]:
    """Write two verified ISO copies with one patched shape and manifest row."""
    output = Path(out).absolute()
    if os.path.lexists(output):
        raise FileExistsError("the destination already exists: %s" % output)
    try:
        line = json.loads(Path(geojson).read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as error:
        raise RecordFormatError("cannot read the GeoJSON: %s" % error) from error
    with ExitStack() as stack:
        pair, script, manifest = open_install_pair(stack, first, second, "edit-road")
        owner, index, volume, raw, data, shape = _select(pair, manifest, selector)
        updated = replace_interpolation(data, shape.record, shape.next_record, shape.grid, line)
        if updated == data:
            raise RecordFormatError("the GeoJSON leaves the shape unchanged after quantization")
        compressed = _pack_volume(updated, len(raw))
        changed_script = _change_checksum(script, volume.name, word_sum(updated))
        edited_volume = parse_manifest(changed_script).target(selector.target).volumes[index]
        if inflate_volume(compressed, edited_volume) != updated:
            raise MediaFormatError("the edited volume did not round-trip")
        member = VOLUME_DIRECTORY + "/" + volume.name.upper()
        changes = [{MANIFEST_FILE: (script, changed_script)} for _ in pair]
        changes[owner][member] = raw, compressed
        patches = [_patches(disc, patch) for disc, patch in zip(pair, changes)]
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".kiwi-edit-") as work:
            names = ("disc1.iso", "disc2.iso")
            for name, disc, spans in zip(names, pair, patches):
                staged = Path(work, name)
                _copy_image(disc.path, staged)
                _apply(staged, spans)
            with ExitStack() as check:
                rebuilt, parsed, result = open_install_pair(
                    check, str(Path(work, names[0])), str(Path(work, names[1])), "edit-road",
                )
                if (parsed != changed_script
                        or inflate_volume(rebuilt[owner].read_member(VOLUME_DIRECTORY, volume.name),
                                          result.target(selector.target).volumes[index]) != updated):
                    raise MediaFormatError("the rebuilt images do not contain the verified edit")
            output.mkdir()
            published = []
            try:
                for name in names:
                    os.link(Path(work, name), output / name)
                    published.append(output / name)
            except OSError:
                for path in published:
                    path.unlink()
                output.rmdir()
                raise
    start = shape.record + 6
    changed = sum(a != b for a, b in zip(data[start:shape.next_record],
                                          updated[start:shape.next_record]))
    return volume.name, owner + 1, changed
