# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Author a small display-only MMM+ map on two adjacent template parcels."""

from __future__ import annotations

import re

from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict
import os
from pathlib import Path
import struct
import tempfile
import zlib

from .branch_edit import _updated_script
from .common import MediaFormatError, UnsupportedRecord
from .common.display_roads import (
    author_parcels, disconnect_neighbors, export_bounds, load_network, select_parcels, verify_network,
)
from .common.manifest import MANIFEST_FILE, inflate_volume, parse_manifest, volume_layout, word_sum
from .common.parcel_index import INDEX_TARGET, ParcelIndex
from .edit import _apply, _copy_image, _pack_volume, _patches
from .export import export_roads
from .install import InstallDisc, _read_target, open_install_pair
from .remaster import remaster_image

COMMAND = "build-display-map"


def _compile(discs, manifest, roads, bbox):
    def read(name, start, length):
        return _read_target(discs, manifest.target(name), start, length)[0]

    index = ParcelIndex(lambda at, n: read(INDEX_TARGET, at, n), manifest.target(INDEX_TARGET).size)
    if index.stride != 114:
        raise UnsupportedRecord("expected the MMM+ parcel index layout")
    grid, selected = select_parcels(read, index, bbox)
    new, seam, expected = author_parcels(roads, grid, [q[3] for q in selected], [q[2] for q in selected])
    patches = defaultdict(list)
    summary = []
    for (selector, entry, old, _), contents in zip(selected, new):
        if len(contents) > len(old):
            raise UnsupportedRecord("the display parcel exceeds its template slot")
        record = bytearray(entry.record)
        struct.pack_into(">H", record, 6, len(contents) // 32)
        struct.pack_into(">H", record, 20, len(contents) // 32)
        patches[INDEX_TARGET].append((entry.index_offset, entry.record, bytes(record)))
        patches[entry.target].append((entry.offset, old, contents.ljust(len(old), b"\0")))
        summary.append({"parcel": asdict(selector), "target": entry.target, "offset": entry.offset,
                        "index_offset": entry.index_offset, "new_size": len(contents)})
    detached = disconnect_neighbors(read, index, grid, selected, patches, full_chain_header=True)
    return patches, summary, seam, detached, expected


def _volumes(discs, manifest, patches):
    edits = {}
    for name, changes in patches.items():
        target = manifest.target(name)
        for offset, old, data in changes:
            start = 0
            for _, volume, skip, take in volume_layout(target, offset, len(data)):
                if volume.name not in edits:
                    owner = next(i for i, disc in enumerate(discs) if disc.carries(volume.name))
                    compressed = discs[owner].volume_bytes(volume.name)
                    edits[volume.name] = owner, compressed, bytearray(inflate_volume(compressed, volume))
                _, _, changed = edits[volume.name]
                if changed[skip:skip + take] != old[start:start + take]:
                    raise MediaFormatError("the source span changed or overlaps another edit")
                changed[skip:skip + take] = data[start:start + take]
                start += take
    return edits


def _fitted(disc, script: bytes) -> bytes:
    """Return the manifest padded to the extent the template already owns.

    A preserved optical layout patches files in place, so the manifest has to
    keep the size the UDF entry declares.  Only blank line endings are added
    or dropped, because a manifest record is a line of tab-separated fields
    and the trailing blank lines carry nothing; a rewrite whose records need
    more room than the extent has is refused rather than silently dropped.
    """
    original = disc.media.read_file(MANIFEST_FILE)
    body = script
    if len(body) > len(original):
        body = _shortened(body, len(original))
    if len(body) > len(original):
        raise UnsupportedRecord(
            "the rewritten install manifest needs %d bytes of a %d byte extent; "
            "build without --preserve-layout" % (len(body), len(original)))
    if parse_manifest(body) != parse_manifest(script):
        raise MediaFormatError("fitting the install manifest changed its records")
    return body.ljust(len(original), b"\n")


def _shortened(script: bytes, limit: int) -> bytes:
    """Return the manifest with tail carriage returns dropped until it fits.

    The stock script mixes endings: records are separated by a newline and
    the last few carry a carriage return as well.  A line reader sees the
    same records either way, so a rewrite that outgrew its extent by a byte
    or two only loses the carriage return, never a record.
    """
    body = script
    endings = [match.start() for match in re.finditer(rb"\r\n", body)]
    for at in reversed(endings):
        if len(body) <= limit:
            break
        body = body[:at] + body[at + 1:]
    return body


def _rebuild(discs, manifest, script, edits, paths, preserve_layout):
    for target in manifest.targets:
        updates = {volume.name.upper(): (len(edits[volume.name][2]), word_sum(edits[volume.name][2]))
                   for volume in target.volumes if volume.name in edits}
        if updates:
            script = _updated_script(script, target, target.size, updates)
    if preserve_layout:
        script = _fitted(discs[0], script)
    new = parse_manifest(script)
    records = {volume.name: volume for target in new.targets for volume in target.volumes}
    changes = [{MANIFEST_FILE: script} for _ in discs]
    for name, (owner, original, data) in edits.items():
        packed = _pack_volume(data, len(original)) if preserve_layout else zlib.compress(data)
        if inflate_volume(packed, records[name]) != data:
            raise MediaFormatError("the edited volume did not round-trip")
        changes[owner]["MAP/" + name] = packed
    for disc, changeset, path in zip(discs, changes, paths):
        if preserve_layout:
            pairs = {file: (edits[file[4:]][1], packed) for file, packed in changeset.items()
                     if file.startswith("MAP/")}
            pairs[MANIFEST_FILE] = disc.media.read_file(MANIFEST_FILE), script
            patches = _patches(disc.media, pairs)
            _copy_image(disc.path, path)
            _apply(path, patches)
        else:
            remaster_image(disc.path, path, replacements=changeset)
    return script


def build_display_map(first: str, second: str, geojson: str, out: str, *,
                      preserve_layout: bool = False) -> dict:
    output = Path(out).absolute()
    if os.path.lexists(output):
        raise FileExistsError(f"the destination already exists: {output}")
    roads, bbox = load_network(geojson)
    with ExitStack() as stack, tempfile.TemporaryDirectory(
        dir=output.parent, prefix=".kiwi-display-",
    ) as work:
        pair, script, manifest = open_install_pair(stack, first, second, COMMAND)
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]
        patches, summary, seam, detached, expected = _compile(discs, manifest, roads, bbox)
        edits = _volumes(discs, manifest, patches)
        staged = Path(work, "pair")
        staged.mkdir()
        paths = [staged / f"disc{i}.iso" for i in (1, 2)]
        changed = _rebuild(discs, manifest, script, edits, paths, preserve_layout)
        bounds = export_bounds(bbox, expected)
        result = export_roads(paths[0], discs=paths[1:], bbox=bounds)
        verify_network(expected, seam, result)
        with ExitStack() as check:
            actual, actual_script, new = open_install_pair(check, *map(str, paths), COMMAND)
            if changed != actual_script:
                raise MediaFormatError("rebuilt manifest differs")
            sources = [InstallDisc(disc.path, disc, new) for disc in actual]
            for filename, changes in patches.items():
                for offset, _, data in changes:
                    value, _ = _read_target(sources, new.target(filename), offset, len(data))
                    if value != data:
                        raise MediaFormatError("a rebuilt logical map span differs")
        output.mkdir()
        published = []
        try:
            for path in paths:
                dest = output / path.name
                os.link(path, dest)
                published.append(dest)
        except OSError:
            for path in published:
                path.unlink()
            output.rmdir()
            raise
    return {"parcels": summary, "bbox": bounds, "links": len(roads),
            "seam_junctions": seam, "detached_boundary_arms": detached}
