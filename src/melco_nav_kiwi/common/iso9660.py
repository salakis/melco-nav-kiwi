# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the ISO 9660 identifiers of the UDF bridge.

The KIWI media carry an ISO 9660 primary volume descriptor and, on the
sampled discs, a Joliet supplementary descriptor beside the UDF volume.
Inspection reads the identifiers recorded there. The editor also checks
that the ISO directory entries for patched files share their UDF extents.
"""

from __future__ import annotations

from typing import Callable, Dict, Iterator

from .errors import MediaFormatError
from .udf import SECTOR_SIZE

IDENTIFIER_SECTOR = 16
STANDARD_IDENTIFIER = b"CD001"
DESCRIPTOR_PRIMARY = 1
DESCRIPTOR_SUPPLEMENTARY = 2
DESCRIPTOR_TERMINATOR = 255
JOLIET_ESCAPES = (b"%/@", b"%/C", b"%/E")
LAST_IDENTIFIER_SECTOR = 32


def _volume_identifier(descriptor: bytes) -> str:
    return descriptor[40:72].decode("latin-1").strip("\x00 ")


def read_volume_identifiers(
    read_sector: Callable[[int], bytes]
) -> Dict[str, str | None]:
    """Return the ISO 9660 and Joliet volume identifiers, if present."""
    labels: Dict[str, str | None] = {"iso9660": None, "joliet": None}
    for sector in range(IDENTIFIER_SECTOR, LAST_IDENTIFIER_SECTOR):
        try:
            descriptor = read_sector(sector)
        except MediaFormatError:
            break
        if len(descriptor) != SECTOR_SIZE:
            break
        if descriptor[1:6] != STANDARD_IDENTIFIER:
            break
        kind = descriptor[0]
        if kind == DESCRIPTOR_TERMINATOR:
            break
        if kind == DESCRIPTOR_PRIMARY:
            labels["iso9660"] = _volume_identifier(descriptor)
        elif kind == DESCRIPTOR_SUPPLEMENTARY:
            if descriptor[88:91] in JOLIET_ESCAPES:
                labels["joliet"] = (
                    descriptor[40:72]
                    .decode("utf-16-be", "replace")
                    .strip("\x00 ")
                )
    return labels


def _directory_record(record: bytes) -> tuple[int, int, int]:
    if len(record) < 34 or record[1] or record[26:28] != b"\0\0" or record[25] & 0x80:
        raise MediaFormatError("unsupported ISO directory record")
    extent = int.from_bytes(record[2:6], "little")
    size = int.from_bytes(record[10:14], "little")
    if (extent != int.from_bytes(record[6:10], "big")
            or size != int.from_bytes(record[14:18], "big")):
        raise MediaFormatError("ISO directory record has conflicting extent fields")
    return extent * SECTOR_SIZE, size, record[25]


def _records(read_at: Callable[[int, int], bytes], entry: tuple[int, int, int],
             encoding: str) -> Iterator[tuple[str, int, bytes]]:
    offset, size, flags = entry
    if not flags & 2 or not 0 < size <= 8 << 20:
        raise MediaFormatError("invalid ISO directory extent")
    data = read_at(offset, size)
    if len(data) != size:
        raise MediaFormatError("truncated ISO directory")
    position = 0
    while position < len(data):
        length = data[position]
        if not length:
            position = (position // SECTOR_SIZE + 1) * SECTOR_SIZE
            continue
        end = position + length
        record = data[position:end]
        if (end > size or length < 34 or 33 + record[32] > length
                or position % SECTOR_SIZE + length > SECTOR_SIZE):
            raise MediaFormatError("truncated ISO directory record")
        address, position = offset + position, end
        name = record[33:33 + record[32]]
        if name in (b"\0", b"\1"):
            continue
        try:
            key = name.decode(encoding).split(";", 1)[0].upper()
        except UnicodeError as error:
            raise MediaFormatError("invalid ISO directory name") from error
        yield key, address, record


def _directories(read_at: Callable[[int, int], bytes], entry: tuple[int, int, int],
                 encoding: str, wanted: set[str]) -> dict[str, tuple[int, int, int]]:
    result = {}
    for key, _, record in _records(read_at, entry, encoding):
        if key in wanted:
            if key in result:
                raise MediaFormatError("ambiguous ISO file %s" % key)
            result[key] = _directory_record(record)
    if result.keys() != wanted:
        raise MediaFormatError("ISO bridge lacks %s" % ", ".join(sorted(wanted - result.keys())))
    return result


def _roots(read_at: Callable[[int, int], bytes]) -> Iterator[tuple[str, tuple[int, int, int]]]:
    for sector in range(IDENTIFIER_SECTOR, LAST_IDENTIFIER_SECTOR):
        descriptor = read_at(sector * SECTOR_SIZE, SECTOR_SIZE)
        if len(descriptor) != SECTOR_SIZE or descriptor[1:6] != STANDARD_IDENTIFIER:
            break
        kind = descriptor[0]
        if kind == DESCRIPTOR_TERMINATOR:
            break
        if kind == DESCRIPTOR_PRIMARY:
            encoding = "ascii"
        elif kind == DESCRIPTOR_SUPPLEMENTARY and descriptor[88:91] in JOLIET_ESCAPES:
            encoding = "utf-16-be"
        else:
            continue
        if descriptor[128:132] != b"\x00\x08\x08\x00":
            raise MediaFormatError("unsupported ISO logical block size")
        yield encoding, _directory_record(descriptor[156:190])


def shared_root_records(read_at: Callable[[int, int], bytes], files: dict[str, tuple[int, int]]
                        ) -> dict[str, list[tuple[int, bytes]]]:
    """Find updateable root file records in both views of a runtime DVD."""
    result = {name: [] for name in files}
    roots = dict(_roots(read_at))
    if roots.keys() != {"ascii", "utf-16-be"}:
        raise MediaFormatError("runtime DVD authoring requires ISO 9660 and Joliet roots")
    for encoding, root in roots.items():
        if root[0] + root[1] > 1 << 32:
            raise MediaFormatError("runtime DVD directory lies beyond the CU-P28 address limit")
        seen = set()
        for key, offset, raw in _records(read_at, root, encoding):
            if key not in files:
                continue
            physical, size, flags = _directory_record(raw)
            if key in seen or flags & 2 or files[key] != (physical, size):
                raise MediaFormatError(f"ISO bridge and UDF use different storage for {key}")
            seen.add(key)
            result[key].append((offset, raw))
        if seen != files.keys():
            raise MediaFormatError("runtime DVD bridge lacks a root map file")
    return result


def check_shared_extents(read_at: Callable[[int, int], bytes],
                         files: dict[str, tuple[int, int]]) -> None:
    """Check that each ISO 9660 and Joliet tree shares the given UDF spans."""
    root_names = {name for name in files if "/" not in name}
    map_names = {name[4:] for name in files if name.startswith("MAP/")}
    primary = False
    for encoding, root in _roots(read_at):
        primary |= encoding == "ascii"
        entries = _directories(read_at, root, encoding, root_names | ({"MAP"} if map_names else set()))
        found = {name: entries[name] for name in root_names}
        if map_names:
            found.update(("MAP/" + name, value) for name, value in
                         _directories(read_at, entries["MAP"], encoding, map_names).items())
        for name, (offset, size, flags) in found.items():
            if flags & 2 or files[name] != (offset, size):
                raise MediaFormatError("ISO bridge and UDF use different storage for %s" % name)
    if not primary:
        raise MediaFormatError("the source has no ISO 9660 primary volume")
