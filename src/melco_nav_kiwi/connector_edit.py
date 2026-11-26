# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Add one routed connector between two stock MMM+ road nodes."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib

from .common import MediaFormatError
from .common.errors import RecordFormatError, UnsupportedRecord
from .common.manifest import (
    MANIFEST_FILE, InstallManifest, inflate_volume, parse_manifest, volume_layout, word_sum,
)
from .common.parcel_index import INDEX_TARGET, ParcelSelector
from .common.route_connector import (
    BLOCK, Anchor, append_connector_chain, basic_end, compile_connector, display_chains,
    metres_between, nearest_anchor, node_positions, parcel_frames, region_payloads,
    round_blocks,
)
from .common.route_region import TARGET, RegionKey, RegionTable, decode_route_frame
from .edit import _apply, _copy_image, _pack_volume, _patches
from .install import InstallDisc, _read_target, open_install_pair, read_parcel_slot

COMMAND = "add-route-connector"


def _numeric(value: object, name: str) -> int:
    if type(value) is not int or value < 0:
        raise RecordFormatError("the connector GeoJSON needs a nonnegative integer %s" % name)
    return value


def _line(value: object) -> dict:
    if not isinstance(value, dict) or value.get("type") != "FeatureCollection":
        raise RecordFormatError("expected a connector GeoJSON FeatureCollection")
    features = value.get("features")
    if not isinstance(features, list) or len(features) != 1:
        raise RecordFormatError("the connector GeoJSON needs exactly one feature")
    feature = features[0]
    if not isinstance(feature, dict) or feature.get("type") != "Feature":
        raise RecordFormatError("the connector is not a GeoJSON Feature")
    geometry, properties = feature.get("geometry"), feature.get("properties")
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise RecordFormatError("the connector needs a LineString geometry")
    if not isinstance(properties, dict):
        raise RecordFormatError("the connector needs a properties object")
    points = geometry.get("coordinates")
    if (not isinstance(points, list) or not 2 <= len(points) <= 3
            or not all(isinstance(p, list) and len(p) == 2
                       and all(type(v) in (int, float) for v in p) for p in points)):
        raise RecordFormatError("the connector needs two or three geographic positions")
    road_type = properties.get("road_type", 4)
    if type(road_type) is not int or not 1 <= road_type <= 15:
        raise RecordFormatError("the connector needs a road type from 1 to 15")
    return {
        "points": [tuple(map(float, point)) for point in points],
        "source": _numeric(properties.get("from_node"), "from_node"),
        "destination": _numeric(properties.get("to_node"), "to_node"),
        "road_type": road_type,
    }


def _region_reader(discs: list[InstallDisc], manifest: InstallManifest):
    target = manifest.target(TARGET)
    cache: dict[int, bytes] = {}

    def volume(index: int) -> bytes:
        if index not in cache:
            record = target.volumes[index]
            owner = next(disc for disc in discs if disc.carries(record.name))
            cache[index] = inflate_volume(owner.volume_bytes(record.name), record)
        return cache[index]

    def read(offset: int, length: int) -> bytes:
        return b"".join(volume(index)[start:start + count]
                        for index, _, start, count in volume_layout(target, offset, length))

    return RegionTable(read, target.size)


def _next_link_id(region_bytes: bytes, region: RegionKey, slot: bytes) -> tuple[int, dict]:
    frame = decode_route_frame(region_bytes, region)
    region_spans = sorted((cost.id, cost.last_id) for cost in frame.costs)
    _, chains = display_chains(slot)
    display_spans = sorted((chain.link_id, chain.link_id + chain.difference)
                           for chain in chains if chain.link_id is not None)
    highest = max([span[1] for span in region_spans + display_spans] or [0])
    candidate = highest + 1
    for start, end in region_spans + display_spans:
        if start <= candidate <= end:
            candidate = end + 1
    if candidate > 0x3FFFFFFF:
        raise UnsupportedRecord("the connector link ID exceeds its 30-bit field")
    return candidate, {
        "region_spans": len(region_spans), "display_spans": len(display_spans),
        "highest_observed": highest, "region_highest": region_spans[-1][1] if region_spans else 0,
        "display_highest": display_spans[-1][1] if display_spans else 0,
    }


def _relocated_record(record: bytes, target: str, old_offset: int, new_offset: int,
                      old_slot: int, old_basic: int, new_basic: int) -> bytes:
    if len(record) != 28 or record[8:12] != target.encode() + b"\0":
        raise UnsupportedRecord("expected a named level-zero management entry")
    address, size = struct.unpack_from(">IH", record, 2)
    current = (address >> 8) * 2048 + (address & 0x3F) * BLOCK
    if (address == 0xFFFFFFFF or current != old_offset or size * BLOCK != old_slot
            or struct.unpack_from(">H", record, 20)[0] * BLOCK != old_basic):
        raise RecordFormatError("the management entry does not match the original parcel")
    if new_offset < old_offset + old_slot or new_offset % BLOCK or new_offset // 2048 >= 1 << 24:
        raise RecordFormatError("the relocated parcel needs a later, block-aligned address")
    full = round_blocks(old_slot + (new_basic - old_basic))
    basic = round_blocks(new_basic)
    if full > 0xFFFF or basic > full:
        raise UnsupportedRecord("the enlarged parcel does not fit its management size fields")
    address = ((new_offset // 2048) << 8) | (address & 0xC0) | ((new_offset % 2048) // BLOCK)
    result = bytearray(record)
    struct.pack_into(">IH", result, 2, address, full)
    struct.pack_into(">H", result, 20, basic)
    return bytes(result)


def _change_number(field: bytes, value: int) -> bytes:
    import re
    match = re.fullmatch(rb"(\s*)([0-9]+)(\s*)", field)
    if match is None:
        raise MediaFormatError("invalid decimal field in the install manifest")
    return match[1] + str(value).encode("ascii").zfill(len(match[2])) + match[3]


def _script(script: bytes, target: str, size: int,
            volumes: dict[str, tuple[int, int]]) -> bytes:
    lines = script.splitlines(keepends=True)
    for at, line in enumerate(lines):
        fields = line.split(b"\t")
        kind = fields[0].strip()
        if kind not in (b"TGT", b"CPY"):
            continue
        name = fields[1].strip().decode("latin-1").upper()
        if kind == b"TGT" and name == target.upper():
            fields[3] = _change_number(fields[3], size)
        elif kind == b"CPY" and name in volumes:
            length, checksum = volumes[name]
            for field, value in ((3, length), (4, length), (5, checksum)):
                fields[field] = _change_number(fields[field], value)
        else:
            continue
        lines[at] = b"\t".join(fields)
    return b"".join(lines)


def add_route_connector(first: str, second: str, geojson: str, out: str, *,
                        selector: ParcelSelector, region: RegionKey,
                        display_class: int | None = None, tolerance: float = 25.0,
                        template_ordinal: int | None = None,
                        preserve_layout: bool = False) -> dict:
    """Write two verified ISOs with one routed connector and its display chain."""
    output = Path(out).absolute()
    if os.path.lexists(output):
        raise FileExistsError("the destination already exists: %s" % output)
    try:
        line = _line(json.loads(Path(geojson).read_text(encoding="utf-8")))
    except (UnicodeError, ValueError) as error:
        raise RecordFormatError("cannot read the GeoJSON: %s" % error) from error
    with ExitStack() as stack:
        pair, script, manifest = open_install_pair(stack, first, second, COMMAND)
        discs = [InstallDisc(disc.path, disc, manifest) for disc in pair]
        table = _region_reader(discs, manifest)
        row = table.region(region)
        region_bytes, _ = _read_target(
            discs, manifest.target(TARGET), row.start, row.length)
        frame = decode_route_frame(region_bytes, region)
        payloads = region_payloads(region_bytes)
        positions = node_positions(frame, payloads["coordinates"])
        entry, slot = read_parcel_slot(discs, manifest, selector)
        if entry.level_stride != 114:
            raise UnsupportedRecord("the connector needs the 114-byte index level layout")
        grid, chains = display_chains(slot)
        source, destination = line["source"], line["destination"]
        for ordinal, role in ((source, "from_node"), (destination, "to_node")):
            if ordinal >= len(frame.nodes):
                raise RecordFormatError("%s names a missing route node" % role)
            if metres_between(line["points"][0 if role == "from_node" else -1],
                              positions[ordinal]) > tolerance:
                raise RecordFormatError(
                    "the %s position is farther than %.1f m from node %d" % (role, tolerance, ordinal))
        first_anchor, first_error = nearest_anchor(slot, grid, positions[source],
                                                  tolerance=tolerance)
        second_anchor, second_error = nearest_anchor(slot, grid, positions[destination],
                                                     tolerance=tolerance)
        display_length = round(metres_between(
            grid.geojson_position(*first_anchor.point),
            grid.geojson_position(*second_anchor.point)))
        link_id, id_report = _next_link_id(region_bytes, region, slot)
        template = template_ordinal
        if template is None:
            edges = [edge.cost for edge in frame.links
                     if edge.node in (source, destination) and edge.region == region[1]
                     and frame.costs[edge.cost].node in (source, destination)]
            if not edges:
                raise UnsupportedRecord("the attachment nodes have no local cost to copy")
            template = min(edges)
        compiled = compile_connector(region_bytes, region, source, destination,
                                     positions=positions, link_id=link_id,
                                     template_ordinal=template)
        target_class = first_anchor.span.display_class if display_class is None else display_class
        edited_slot = append_connector_chain(slot, first_anchor, second_anchor,
                                             road_type=line["road_type"], link_id=link_id,
                                             display_class=target_class)
        old_basic = entry.basic_size
        new_basic = entry.basic_size + edited_slot.growth
        slot_bytes = edited_slot.slot
        target = manifest.target(entry.target)
        new_offset = target.size
        record = _relocated_record(entry.record, entry.target, entry.offset, new_offset,
                                   entry.slot_size, entry.basic_size, new_basic)
        volumes: dict[str, list] = {}

        def volume_record(name: str):
            return next(v for item in manifest.targets for v in item.volumes if v.name == name)

        def block(name: str) -> bytearray:
            if name not in volumes:
                owner = next(index for index, disc in enumerate(discs) if disc.carries(name))
                record_volume = volume_record(name)
                volumes[name] = [owner, bytearray(inflate_volume(
                    discs[owner].volume_bytes(name), record_volume))]
            return volumes[name][1]

        def patch(name: str, offset: int, old: bytes, data: bytes) -> None:
            data_volume = block(name)
            if data_volume[offset:offset + len(old)] != old:
                raise MediaFormatError("the source span changed or overlaps another edit")
            data_volume[offset:offset + len(data)] = data

        def apply_target(name: str, patches: list[tuple[int, bytes, bytes]],
                         appended: bytes) -> None:
            record_target = manifest.target(name)
            for offset, old, data in patches:
                start = 0
                for _, volume, skip, take in volume_layout(record_target, offset, len(data)):
                    patch(volume.name, skip, old[start:start + take], data[start:start + take])
                    start += take
            if appended:
                block(record_target.volumes[-1].name).extend(appended)

        apply_target(TARGET, [(row.start, region_bytes, compiled.region)], b"")
        apply_target(INDEX_TARGET, [(entry.index_offset, entry.record, record)], b"")
        apply_target(entry.target, [], slot_bytes)
        limits = {name.upper(): (len(data), word_sum(data)) for name, (_, data) in volumes.items()}
        changed_script = _script(script, entry.target,
                                 manifest.target(entry.target).size + len(slot_bytes), limits)
        if preserve_layout and len(changed_script) != len(script):
            raise UnsupportedRecord("the updated manifest does not fit its original extent")
        modified = parse_manifest(changed_script)
        records = {volume.name.upper(): volume
                   for item in modified.targets for volume in item.volumes}
        changes: list[dict[str, tuple[bytes, bytes]]] = [{} for _ in discs]
        for name, (owner, data) in volumes.items():
            original = discs[owner].volume_bytes(name)
            packed = (_pack_volume(bytes(data), len(original)) if preserve_layout
                      else zlib.compress(bytes(data)))
            if inflate_volume(packed, records[name.upper()]) != bytes(data):
                raise MediaFormatError("the edited volume did not round-trip")
            if preserve_layout and len(packed) != len(original):
                raise MediaFormatError("the edited volume does not fit its optical extent")
            changes[owner]["MAP/" + name] = (original, packed)
        for index in range(len(discs)):
            changes[index][MANIFEST_FILE] = (discs[index].media.read_file(MANIFEST_FILE),
                                             changed_script)
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".kiwi-connector-") as work:
            staged = Path(work, "pair")
            staged.mkdir()
            files = [staged / name for name in ("disc1.iso", "disc2.iso")]
            for disc, path, updates in zip(pair, files, changes):
                if preserve_layout:
                    patches = _patches(disc, updates)
                    _copy_image(disc.path, path)
                    _apply(path, patches)
                else:
                    from .remaster import remaster_image
                    replacements = {name: data for name, (_, data) in updates.items()}
                    remaster_image(disc.path, path, replacements=replacements)
            with ExitStack() as check:
                rebuilt, actual_script, actual = open_install_pair(
                    check, *map(str, files), COMMAND)
                if actual_script != changed_script:
                    raise MediaFormatError("the rebuilt pair carries a different manifest")
                installed = [InstallDisc(disc.path, disc, actual) for disc in rebuilt]
                readback, _ = _read_target(installed, actual.target(TARGET), row.start,
                                           row.length)
                if readback != compiled.region:
                    raise MediaFormatError("the rebuilt pair carries a different route region")
                read_entry, read_slot = read_parcel_slot(installed, actual, selector)
                if read_entry.record != record or read_slot != slot_bytes:
                    raise MediaFormatError("the rebuilt pair carries a different parcel")
                if actual.target(entry.target).size != manifest.target(entry.target).size + len(slot_bytes):
                    raise MediaFormatError("the rebuilt pair declares a different map size")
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
        return {
            "command": COMMAND,
            "discs": [str(output / "disc1.iso"), str(output / "disc2.iso")],
            "parcel": asdict(selector), "parcel_target": entry.target,
            "old_offset": entry.offset, "new_offset": new_offset,
            "old_slot_size": entry.slot_size, "new_slot_size": len(slot_bytes),
            "old_basic_size": entry.basic_size, "new_basic_size": round_blocks(new_basic) * BLOCK,
            "region": list(region), "region_offset": row.start,
            "route": compiled.report, "display": edited_slot.report,
            "display_length_m": display_length,
            "anchor_error_m": {"source": round(first_error, 2),
                               "destination": round(second_error, 2)},
            "link_id": link_id, "id_search": id_report,
            "volumes": sorted(volumes),
        }
