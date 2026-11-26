# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Author a two-disc MMM+ set with one additional display road."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import tempfile
import zlib

from .common import MediaFormatError
from .common.errors import RecordFormatError, UnsupportedRecord
from .common.manifest import (
    MANIFEST_FILE, VOLUME_DIRECTORY, InstallManifest, TargetRecord, VolumeRecord,
    inflate_volume, parse_manifest, volume_layout, word_sum,
)
from .common.parcel_index import INDEX_TARGET, ParcelEntry, ParcelSelector, locate_parcel
from .edit import _apply, _copy_image, _pack_volume, _patches
from .install import InstallDisc, _read_target, open_install_pair
from .mmm_plus_branch import (
    NodeAddress, append_branch, inspect_branch_parcel, relocate_parcel_record,
)
from .remaster import remaster_image

COMMAND = "add-branch"


def _select(discs: list[InstallDisc], manifest: InstallManifest,
            selector: ParcelSelector) -> tuple[ParcelEntry, bytes]:
    index = manifest.target(INDEX_TARGET)
    data, _ = _read_target(discs, index, 0, index.size)
    entry = locate_parcel(data, selector)
    if entry.level_stride != 114:
        raise UnsupportedRecord("add-branch requires the 114-byte index level layout")
    target = manifest.target(entry.target)
    if entry.offset + entry.slot_size > target.size:
        raise RecordFormatError("the indexed parcel slot exceeds the installed map file")
    slot, _ = _read_target(discs, target, entry.offset, entry.slot_size)
    return entry, slot


def _report(selector: ParcelSelector, entry: ParcelEntry, parcel: bytes,
            anchor: NodeAddress) -> dict[str, object]:
    return {
        "parcel": asdict(selector), "index_offset": entry.index_offset,
        "target": entry.target, "offset": entry.offset,
        "slot_size": entry.slot_size, "basic_size": entry.basic_size,
        **inspect_branch_parcel(parcel, entry.basic_size, anchor),
    }


def show_branch(first: str, second: str, selector: ParcelSelector,
                anchor: NodeAddress) -> dict[str, object]:
    """Print the logical parcel address, sizes and WGS84 junction position."""
    with ExitStack() as stack:
        pair, _, manifest = open_install_pair(stack, first, second, COMMAND)
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]
        entry, parcel = _select(discs, manifest, selector)
        return _report(selector, entry, parcel, anchor)


def _change_number(field: bytes, value: int) -> bytes:
    match = re.fullmatch(rb"(\s*)([0-9]+)(\s*)", field)
    if match is None:
        raise MediaFormatError("invalid decimal field in the install manifest")
    digits = str(value).encode("ascii").zfill(len(match[2]))
    return match[1] + digits + match[3]


def _updated_script(script: bytes, target: TargetRecord, size: int,
                    volumes: dict[str, tuple[int, int]]) -> bytes:
    lines = script.splitlines(keepends=True)
    for at, line in enumerate(lines):
        fields = line.split(b"\t")
        kind = fields[0].strip()
        if kind not in (b"TGT", b"CPY"):
            continue
        name = fields[1].strip().decode("latin-1").upper()
        if kind == b"TGT" and name == target.name.upper():
            fields[3] = _change_number(fields[3], size)
        elif kind == b"CPY" and name in volumes:
            length, checksum = volumes[name]
            for field, value in ((3, length), (4, length), (5, checksum)):
                fields[field] = _change_number(fields[field], value)
        else:
            continue
        lines[at] = b"\t".join(fields)
    return b"".join(lines)


def _volume_owner(discs: list[InstallDisc], volume: VolumeRecord) -> int:
    return 0 if discs[0].carries(volume.name) else 1


def _replacements(
    discs: list[InstallDisc], script: bytes, manifest: InstallManifest,
    entry: ParcelEntry, changed_slot: bytes, changed_record: bytes, preserve_layout: bool,
) -> tuple[bytes, list[dict[str, bytes]]]:
    target = manifest.target(entry.target)
    final = target.volumes[-1]
    index = manifest.target(INDEX_TARGET)
    volumes = []
    needed = final.size + len(changed_slot)
    maximum = max(volume.size for item in manifest.targets for volume in item.volumes)
    if needed > maximum:
        raise UnsupportedRecord("the enlarged final volume exceeds the largest volume in the source set")
    owner = _volume_owner(discs, final)
    tail = inflate_volume(discs[owner].volume_bytes(final.name), final)
    volumes.append((owner, final, tail + changed_slot))
    start = 0
    for _, volume, skip, take in volume_layout(index, entry.index_offset, len(changed_record)):
        owner = _volume_owner(discs, volume)
        old = inflate_volume(discs[owner].volume_bytes(volume.name), volume)
        if old[skip:skip + take] != entry.record[start:start + take]:
            raise MediaFormatError("the parcel index changed while preparing the edit")
        updated = old[:skip] + changed_record[start:start + take] + old[skip + take:]
        volumes.append((owner, volume, updated))
        start += take

    limits = {volume.name.upper(): (len(data), word_sum(data)) for _, volume, data in volumes}
    changed_script = _updated_script(script, target, target.size + len(changed_slot), limits)
    if preserve_layout and len(changed_script) != len(script):
        raise UnsupportedRecord("the updated manifest does not fit its original extent")
    modified = parse_manifest(changed_script)
    changed = [{MANIFEST_FILE: changed_script} for _ in discs]
    records = {v.name.upper(): v for item in modified.targets for v in item.volumes}
    for owner, volume, data in volumes:
        name = volume.name.upper()
        if preserve_layout:
            extent = len(discs[owner].volume_bytes(volume.name))
            compressed = _pack_volume(data, extent)
        else:
            compressed = zlib.compress(data)
        if inflate_volume(compressed, records[name]) != data:
            raise MediaFormatError("the edited volume did not round-trip")
        changed[owner][VOLUME_DIRECTORY + "/" + name] = compressed
    return changed_script, changed


def add_branch(first: str, second: str, selector: ParcelSelector, anchor: NodeAddress,
               geojson: str, out: str, *, preserve_layout: bool = False) -> dict[str, object]:
    """Write two verified ISOs with a relocated parcel and one added branch."""
    output = Path(out).absolute()
    if os.path.lexists(output):
        raise FileExistsError("the destination already exists: %s" % output)
    try:
        line = json.loads(Path(geojson).read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as error:
        raise RecordFormatError("cannot read the GeoJSON: %s" % error) from error
    with ExitStack() as stack:
        pair, script, manifest = open_install_pair(stack, first, second, COMMAND)
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]
        entry, slot = _select(discs, manifest, selector)
        report = _report(selector, entry, slot, anchor)
        edited = append_branch(slot, anchor, line)
        offset = manifest.target(entry.target).size
        record = relocate_parcel_record(entry.record, entry.target, entry.offset, offset, edited)
        changed_script, changes = _replacements(
            discs, script, manifest, entry, edited.parcel, record, preserve_layout,
        )
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".kiwi-branch-") as work:
            staged = Path(work, "pair")
            staged.mkdir()
            files = [staged / name for name in ("disc1.iso", "disc2.iso")]
            for index, (disc, path, updates) in enumerate(zip(pair, files, changes)):
                if preserve_layout:
                    replacements = {MANIFEST_FILE: (script, updates[MANIFEST_FILE])}
                    for name, data in updates.items():
                        _, _, member = name.partition("/")
                        if member:
                            original = discs[index].volume_bytes(member)
                            replacements[name] = original, data
                    patches = _patches(disc, replacements)
                    _copy_image(disc.path, path)
                    _apply(path, patches)
                else:
                    remaster_image(disc.path, path, replacements=updates)
            with ExitStack() as check:
                rebuilt, actual_script, actual = open_install_pair(check, *map(str, files), COMMAND)
                installed = [InstallDisc(disc.path, disc, actual) for disc in rebuilt]
                result, readback = _select(installed, actual, selector)
                if actual_script != changed_script or result.record != record or readback != edited.parcel:
                    raise MediaFormatError("the rebuilt pair does not contain the verified branch")
                inspect_branch_parcel(readback, result.basic_size, anchor)
            # Claim the destination exclusively, then expose the two verified files.
            output.mkdir()
            published = []
            try:
                for path in files:
                    dest = output / path.name
                    os.link(path, dest)
                    published.append(dest)
            except OSError:
                for path in published:
                    path.unlink()
                output.rmdir()
                raise
    return {**report, "new_offset": result.offset, "new_slot_size": result.slot_size,
            "new_basic_size": result.basic_size, "branch": edited.branch}
