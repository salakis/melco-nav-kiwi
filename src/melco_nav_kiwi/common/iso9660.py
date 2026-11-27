# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the ISO 9660 identifiers of the UDF bridge.

The KIWI media carry an ISO 9660 primary volume descriptor and, on the
sampled discs, a Joliet supplementary descriptor beside the UDF volume.
Inspection reads the identifiers recorded there. The editor also checks
that the ISO directory entries for patched files share their UDF extents.
"""

from __future__ import annotations

import struct
from typing import Callable, Dict, Iterator, Tuple

from .errors import MediaFormatError, UnsupportedRecord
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
    for _, encoding, descriptor in _views(read_at):
        yield encoding, _directory_record(descriptor[156:190])


def _views(read_at: Callable[[int, int], bytes]
           ) -> Iterator[Tuple[int, str, bytes]]:
    """Yield the sector, encoding and bytes of each readable ISO view."""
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
        yield sector, encoding, descriptor


def _directory_children(read_at: Callable[[int, int], bytes],
                        entry: Tuple[int, int, int], encoding: str
                        ) -> Dict[str, Tuple[int, Tuple[int, int, int]]]:
    """Map a directory's child names to their record addresses and extents."""
    found: Dict[str, Tuple[int, Tuple[int, int, int]]] = {}
    for key, address, raw in _records(read_at, entry, encoding):
        if key in found:
            raise MediaFormatError("ambiguous ISO name %s" % key)
        found[key] = address, _directory_record(raw)
    return found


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


def volume_descriptors(read_at: Callable[[int, int], bytes]
                       ) -> Dict[str, Tuple[int, bytes]]:
    """Return the sector and bytes of each ISO 9660 and Joliet descriptor."""
    return {encoding: (sector, descriptor)
            for sector, encoding, descriptor in _views(read_at)}


def volume_space_size(descriptor: bytes) -> int:
    """Read a volume descriptor's both-ended volume space size in sectors."""
    if descriptor[80:84] != descriptor[84:88][::-1]:
        raise MediaFormatError("ISO volume space size disagrees between its two copies")
    return int.from_bytes(descriptor[80:84], "little")


def with_volume_space(descriptor: bytes, sectors: int) -> bytes:
    """Return a volume descriptor with a new both-ended volume space size."""
    if not 0 <= sectors < 1 << 32:
        raise UnsupportedRecord("volume space size %d does not fit its ISO field" % sectors)
    updated = bytearray(descriptor)
    updated[80:84] = struct.pack("<I", sectors)
    updated[84:88] = struct.pack(">I", sectors)
    return bytes(updated)


def _named_record(read_at: Callable[[int, int], bytes], entry: Tuple[int, int, int],
                  encoding: str, name: str) -> Tuple[int, Tuple[int, int, int], bytes]:
    """Return the one record a directory holds for a name."""
    matches = [(address, raw) for key, address, raw in _records(read_at, entry, encoding)
               if key == name.upper()]
    if not matches:
        raise MediaFormatError("the ISO bridge has no %s" % name)
    if len(matches) > 1:
        raise MediaFormatError("ambiguous ISO name %s" % name)
    address, raw = matches[0]
    return address, _directory_record(raw), raw


def _nested(read_at: Callable[[int, int], bytes], entry: Tuple[int, int, int],
            encoding: str, name: str) -> Tuple[int, int, int]:
    """Descend into one named directory record."""
    _, child, _ = _named_record(read_at, entry, encoding, name)
    if not child[2] & 2:
        raise MediaFormatError("%s is not an ISO directory" % name)
    if not 0 < child[1] <= 8 << 20 or child[0] + child[1] > 1 << 32:
        raise MediaFormatError("ISO directory %s lies beyond the CU-P28 address limit" % name)
    return child


def catalog_path_records(read_at: Callable[[int, int], bytes],
                         files: Dict[Tuple[str, ...], Tuple[int, int]]
                         ) -> Dict[Tuple[str, ...], Tuple[Tuple[int, bytes], ...]]:
    """Find the records that name each path in both ISO trees.

    ``files`` maps a path of directory names and one file name to the
    physical byte offset and size the UDF volume records.  A path has to
    appear exactly once below each root and name the same storage, which is
    what lets a caller rewrite the record without guessing which copy, or
    which file, it found.  Each result holds the record's byte address and
    its bytes, in ASCII then Joliet order.
    """
    roots = dict(_roots(read_at))
    if roots.keys() != {"ascii", "utf-16-be"}:
        raise MediaFormatError("runtime DVD authoring requires ISO 9660 and Joliet roots")
    result: Dict[Tuple[str, ...], Tuple[Tuple[int, bytes], ...]] = {}
    for path, span in files.items():
        if not path or any(not name for name in path):
            raise MediaFormatError("a catalog path needs at least one file name")
        if roots["ascii"][0] + roots["ascii"][1] > 1 << 32:
            raise MediaFormatError("runtime DVD directory lies beyond the CU-P28 address limit")
        records = []
        for encoding in ("ascii", "utf-16-be"):
            entry = roots[encoding]
            for name in path[:-1]:
                entry = _nested(read_at, entry, encoding, name)
            address, extent, raw = _named_record(read_at, entry, encoding, path[-1])
            if extent[2] & 2:
                raise MediaFormatError(
                    "%s is an ISO directory" % "/".join(path)
                )
            if (extent[0], extent[1]) != span:
                raise MediaFormatError(
                    "ISO bridge and UDF use different storage for %s" % "/".join(path)
                )
            records.append((address, raw))
        result[path] = tuple(records)
    return result


def retarget_record(record: bytes, extent: int | None = None,
                    size: int | None = None) -> bytes:
    """Return a directory record with a new extent and data length.

    Both values are stored twice, little-endian and big-endian, so a
    rewrite keeps the two copies equal.  ``extent`` is a physical byte
    offset and ``size`` a byte length, which is what the UDF volume records
    name.
    """
    physical, length, _ = _directory_record(record)
    if extent is None:
        extent = physical
    if size is None:
        size = length
    if extent % SECTOR_SIZE or not 0 <= extent // SECTOR_SIZE < 1 << 32:
        raise UnsupportedRecord("ISO directory record extent %d does not fit its sector field" % extent)
    if not 0 <= size < 1 << 32:
        raise UnsupportedRecord("ISO directory record size %d does not fit its field" % size)
    updated = bytearray(record)
    struct.pack_into("<I", updated, 2, extent // SECTOR_SIZE)
    struct.pack_into(">I", updated, 6, extent // SECTOR_SIZE)
    struct.pack_into("<I", updated, 10, size)
    struct.pack_into(">I", updated, 14, size)
    return bytes(updated)
