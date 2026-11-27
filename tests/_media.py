# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Build small synthetic UDF 1.02 / ISO 9660 bridge images for the tests.

The builder writes the descriptor grammar that the sampled media use: an
ISO 9660 primary volume descriptor with a Joliet supplementary
descriptor, a volume recognition sequence, the UDF volume descriptor
sequence, the anchor at sector 256 and a partition whose block 0 is the
file set descriptor.  Root files, one level of subdirectories and
multi-extent files are supported.

Every byte here is generated: names, catalogs, loader modules, titles
and identifiers are fictional.  The builder is test support, not part of
the installed package.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Sequence, Tuple

SECTOR = 2048
PARTITION_START = 300

ISO_PVD_SECTOR = 16
ISO_JOLIET_SECTOR = 17
ISO_TERMINATOR_SECTOR = 18
VOLUME_RECOGNITION_SECTOR = 19
ISO_ROOT_SECTOR = 22
ISO_JOLIET_ROOT_SECTOR = 23
ISO_CHILD_SECTOR = 24
UDF_VDS_SECTOR = 32
INTEGRITY_SECTOR = 64
ANCHOR_SECTOR = 256

TAG_PRIMARY_VOLUME = 1
TAG_ANCHOR = 2
TAG_PARTITION = 5
TAG_LOGICAL_VOLUME = 6
TAG_UNALLOCATED = 7
TAG_TERMINATOR = 8
TAG_INTEGRITY = 9
TAG_FILE_SET = 256
TAG_FILE_IDENTIFIER = 257
TAG_FILE_ENTRY = 261
TAG_EXTENDED_FILE_ENTRY = 266

FILE_TYPE_DIRECTORY = 4
FILE_TYPE_FILE = 5

# A fixed timestamp keeps every generated image reproducible.
TIMESTAMP = struct.pack("<BBHHBBBBBBB", 0x01, 0, 2024, 1, 1, 0, 0, 0, 0, 0, 0)


# -- descriptor tags ---------------------------------------------------


def crc16(data: bytes) -> int:
    """CRC-CCITT as used by UDF descriptor tags."""
    value = 0
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            if value & 0x8000:
                value = ((value << 1) ^ 0x1021) & 0xFFFF
            else:
                value = (value << 1) & 0xFFFF
    return value


def tagged(tag_id: int, location: int, body_length: int) -> bytearray:
    """Return a zeroed descriptor whose tag is completed by ``finish_tag``."""
    descriptor = bytearray(body_length + 16)
    struct.pack_into("<HHBBHHHI", descriptor, 0, tag_id, 2, 0, 0, 0, 0,
                     body_length, location)
    return descriptor


def finish_tag(descriptor: bytearray, body_length: int | None = None) -> bytearray:
    """Fill the CRC and the checksum of a descriptor tag."""
    if body_length is None:
        body_length = struct.unpack_from("<H", descriptor, 10)[0]
    struct.pack_into("<H", descriptor, 8,
                     crc16(bytes(descriptor[16:16 + body_length])))
    descriptor[4] = 0
    descriptor[4] = sum(descriptor[:16]) & 0xFF
    return descriptor


def dstring(text: str, length: int) -> bytes:
    """A UDF d-string: compression id 8, Latin-1 text, zero padded."""
    encoded = b"\x08" + text.encode("latin-1", "replace")
    return encoded.ljust(length, b"\x00")[:length]


# -- ISO 9660 ----------------------------------------------------------


def both16(value: int) -> bytes:
    return struct.pack("<H", value) + struct.pack(">H", value)


def both32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def iso_record(name: bytes, extent: int, size: int, is_directory: bool,
               joliet: bool = False) -> bytes:
    encoded = name.decode("ascii").encode("utf-16-be") if joliet else name
    padding = b"\x00" if len(encoded) % 2 == 0 else b""
    return (
        bytes([33 + len(encoded) + len(padding), 0])
        + both32(extent)
        + both32(size)
        + bytes([124, 1, 1, 0, 0, 0, 0])
        + bytes([0x02 if is_directory else 0x00, 0, 0])
        + both16(1)
        + bytes([len(encoded)])
        + encoded
        + padding
    )


def iso_directory(entries: Sequence[Tuple[str, int, int, bool]],
                  self_extent: int, self_size: int, parent_extent: int,
                  parent_size: int, joliet: bool = False) -> bytes:
    data = bytearray()
    data += iso_record(b"\x00", self_extent, self_size, True, joliet=joliet)
    data += iso_record(b"\x01", parent_extent, parent_size, True, joliet=joliet)
    for name, extent, size, is_directory in entries:
        data += iso_record(name.encode("ascii"), extent, size, is_directory,
                           joliet=joliet)
    return bytes(data)


def iso_volume_descriptor(volume_id: str, total_sectors: int,
                          root_extent: int, root_size: int,
                          joliet: bool = False) -> bytes:
    descriptor = bytearray(SECTOR)
    descriptor[0] = 2 if joliet else 1
    descriptor[1:6] = b"CD001"
    descriptor[6] = 1
    if joliet:
        descriptor[88:91] = b"%/E"
        descriptor[40:72] = (
            volume_id.upper()[:16].encode("utf-16-be").ljust(32, b"\x00")
        )
    else:
        descriptor[40:72] = volume_id.upper()[:32].encode("ascii").ljust(32, b" ")
    descriptor[80:88] = both32(total_sectors)
    descriptor[120:124] = both16(1)
    descriptor[124:128] = both16(1)
    descriptor[128:132] = both16(SECTOR)
    root = iso_record(b"\x00", root_extent, root_size, True, joliet=joliet)
    descriptor[156:156 + len(root)] = root
    descriptor[881] = 1
    return bytes(descriptor)


def iso_terminator() -> bytes:
    descriptor = bytearray(SECTOR)
    descriptor[0] = 0xFF
    descriptor[1:6] = b"CD001"
    descriptor[6] = 1
    return bytes(descriptor)


def volume_recognition() -> bytes:
    data = bytearray()
    for name in (b"BEA01", b"NSR02", b"TEA01"):
        descriptor = bytearray(SECTOR)
        descriptor[1:6] = name
        descriptor[6] = 1
        data += descriptor
    return bytes(data)


# -- UDF volumes -------------------------------------------------------


def udf_primary_volume_descriptor(volume_id: str) -> bytes:
    descriptor = tagged(TAG_PRIMARY_VOLUME, UDF_VDS_SECTOR, SECTOR - 16)
    descriptor[24:56] = dstring(volume_id, 32)
    return bytes(finish_tag(descriptor))


def udf_logical_volume_descriptor(volume_id: str, integrity: bool = False) -> bytes:
    descriptor = tagged(TAG_LOGICAL_VOLUME, UDF_VDS_SECTOR + 1, SECTOR - 16)
    descriptor[84:212] = dstring(volume_id, 128)
    struct.pack_into("<I", descriptor, 212, SECTOR)
    descriptor[216] = 0
    descriptor[217:240] = b"*OSTA UDF Compliant".ljust(23, b"\x00")
    struct.pack_into("<H", descriptor, 240, 0x0102)
    # Logical volume contents use: a long_ad pointing at the file set.
    struct.pack_into("<IIHH", descriptor, 248, SECTOR, 0, 0, 0)
    struct.pack_into("<I", descriptor, 264, 6)
    struct.pack_into("<I", descriptor, 268, 1)
    descriptor[272:304] = b"*synthetic test media".ljust(32, b"\x00")
    if integrity:
        struct.pack_into("<II", descriptor, 432, SECTOR, INTEGRITY_SECTOR)
    struct.pack_into("<BBHH", descriptor, 440, 1, 6, 0, 0)
    return bytes(finish_tag(descriptor))


def udf_partition_descriptor(partition_blocks: int) -> bytes:
    descriptor = tagged(TAG_PARTITION, UDF_VDS_SECTOR + 2, SECTOR - 16)
    struct.pack_into("<H", descriptor, 22, 0)
    descriptor[24:56] = b"+NSR02".ljust(32, b"\x00")
    struct.pack_into("<I", descriptor, 188, PARTITION_START)
    struct.pack_into("<I", descriptor, 192, partition_blocks)
    return bytes(finish_tag(descriptor))


def udf_unallocated_descriptor() -> bytes:
    return bytes(finish_tag(tagged(TAG_UNALLOCATED, UDF_VDS_SECTOR + 3, SECTOR - 16)))


def udf_terminator(location: int) -> bytes:
    return bytes(finish_tag(tagged(TAG_TERMINATOR, location, SECTOR - 16)))


def udf_volume_descriptors(volume_id: str, partition_blocks: int,
                           integrity: bool = False) -> bytes:
    return b"".join(
        (
            udf_primary_volume_descriptor(volume_id),
            udf_logical_volume_descriptor(volume_id, integrity=integrity),
            udf_partition_descriptor(partition_blocks),
            udf_unallocated_descriptor(),
            udf_terminator(UDF_VDS_SECTOR + 4),
        )
    )


def udf_integrity_descriptor(partition_blocks: int, free_blocks: int = 0) -> bytes:
    """One closed, single-partition logical volume integrity descriptor.

    The free-space and size entries sit in the eight bytes before the
    implementation use, which is the layout the sampled media carry.
    """
    descriptor = tagged(TAG_INTEGRITY, INTEGRITY_SECTOR, 118)
    struct.pack_into("<I", descriptor, 28, 1)
    struct.pack_into("<II", descriptor, 32, 0, 0)
    struct.pack_into("<I", descriptor, 72, 1)
    struct.pack_into("<I", descriptor, 76, 46)
    struct.pack_into("<II", descriptor, 80, free_blocks, partition_blocks)
    descriptor[88:120] = b"*synthetic test media".ljust(32, b"\x00")
    struct.pack_into("<IIHHH", descriptor, 120, 1, 1, 0x0102, 0x0102, 0x0102)
    return bytes(finish_tag(descriptor))


def udf_anchor(location: int = ANCHOR_SECTOR) -> bytes:
    descriptor = tagged(TAG_ANCHOR, location, 496)
    struct.pack_into("<II", descriptor, 16, 5 * SECTOR, UDF_VDS_SECTOR)
    struct.pack_into("<II", descriptor, 24, 0, 0)
    return bytes(finish_tag(descriptor))


def udf_file_set_descriptor(root_block: int) -> bytes:
    descriptor = tagged(TAG_FILE_SET, 0, SECTOR - 16)
    struct.pack_into("<IIHH", descriptor, 400, SECTOR, root_block, 0, 0)
    return bytes(finish_tag(descriptor))


def udf_file_entry(location: int, file_type: int, information_length: int,
                   extents: Sequence[Tuple[int, int]], unique_id: int,
                   parent_block: int, extended: bool = False,
                   allocation_length: int | None = None) -> bytes:
    """A file entry, or an extended file entry, with short allocation descriptors.

    The two descriptors share the tag, the information length and the
    allocation descriptors but place the block count, the timestamps and
    the descriptor lengths differently.  ``allocation_length`` overrides
    the declared descriptor bytes, which lets a test write a partial
    allocation descriptor.
    """
    if extended:
        descriptor = tagged(TAG_EXTENDED_FILE_ENTRY, location,
                            196 + 8 * len(extents))
        times = (80, 92, 104, 116)
        implementation_offset = 164
        unique_offset = 196
        attribute_length_offset = 204
        allocation_length_offset = 208
        allocation_start = 212
    else:
        descriptor = tagged(TAG_FILE_ENTRY, location,
                            160 + 8 * len(extents))
        times = (72, 84, 96)
        implementation_offset = 128
        unique_offset = 160
        attribute_length_offset = 168
        allocation_length_offset = 172
        allocation_start = 176
    struct.pack_into("<I", descriptor, 16, 0)
    struct.pack_into("<H", descriptor, 20, 4)
    struct.pack_into("<H", descriptor, 24, 1)
    descriptor[27] = file_type
    struct.pack_into("<I", descriptor, 28, parent_block)
    struct.pack_into("<I", descriptor, 44, 0x14A5)
    struct.pack_into("<H", descriptor, 48, 1)
    struct.pack_into("<Q", descriptor, 56, information_length)
    if extended:
        struct.pack_into("<Q", descriptor, 64, information_length)
        struct.pack_into("<Q", descriptor, 72,
                         (information_length + SECTOR - 1) // SECTOR)
    else:
        struct.pack_into("<I", descriptor, 64,
                         (information_length + SECTOR - 1) // SECTOR)
    for offset in times:
        descriptor[offset:offset + 12] = TIMESTAMP
    descriptor[implementation_offset:implementation_offset + 32] = (
        b"*synthetic test media".ljust(32, b"\x00")
    )
    struct.pack_into("<Q", descriptor, unique_offset, unique_id)
    struct.pack_into("<I", descriptor, attribute_length_offset, 0)
    struct.pack_into("<I", descriptor, allocation_length_offset,
                     8 * len(extents) if allocation_length is None
                     else allocation_length)
    offset = allocation_start
    for length, block in extents:
        struct.pack_into("<II", descriptor, offset, length, block)
        offset += 8
    return bytes(finish_tag(descriptor))


def udf_file_identifier(location: int, block: int, name: str,
                        is_directory: bool, is_parent: bool = False) -> bytes:
    # The parent entry carries a zero-length identifier.
    encoded = b"\x08" + name.encode("latin-1") if name else b""
    body = 38 + 32 + len(encoded) - 16
    record = tagged(TAG_FILE_IDENTIFIER, location, body)
    struct.pack_into("<H", record, 16, 1)
    record[18] = 0x10 if is_parent else (0x02 if is_directory else 0x00)
    record[19] = len(encoded)
    struct.pack_into("<IIHH", record, 20, SECTOR, block, 0, 0)
    struct.pack_into("<H", record, 36, 32)
    record[38 + 32:38 + 32 + len(encoded)] = encoded
    record += b"\x00" * ((4 - len(record) % 4) % 4)
    # The tag CRC covers the padded descriptor body.
    struct.pack_into("<H", record, 10, len(record) - 16)
    return bytes(finish_tag(record))


def udf_directory(location: int, parent_block: int,
                  children: Sequence[Tuple[str, int, bool]]) -> bytes:
    data = bytearray(udf_file_identifier(location, parent_block, "", True,
                                        is_parent=True))
    for name, block, is_directory in children:
        data += udf_file_identifier(location, block, name, is_directory)
    return bytes(data)


# -- KIWI catalogs -----------------------------------------------------


def loader_file(systems: Sequence[Tuple[str, Sequence[Tuple[str, str]]]]) -> bytes:
    """Build a LOADING.KWI catalog from (manufacturer, [(name, version)])."""
    data = bytearray(struct.pack(">HH", len(systems), 0))
    for manufacturer, modules in systems:
        header = bytearray(16)
        header[0:12] = manufacturer.encode("latin-1").ljust(12, b"\x00")
        struct.pack_into(">H", header, 12, len(modules))
        data += header
        for name, version in modules:
            identifier = bytearray(64)
            identifier[4:56] = name.encode("latin-1").ljust(52, b"\x00")
            identifier[56:64] = version.encode("latin-1").ljust(8, b"\x00")
            data += identifier
        for _module in modules:
            data += bytes(256)
    return bytes(data)


def alldata_catalog(format_text: str, data_version: str, title: str,
                    managed: Sequence[Tuple[str, int]] = (),
                    logical_block_size: int = 32,
                    sector_size: int = SECTOR) -> bytes:
    """Build a 4,096-byte ALLDATA catalog with the documented offsets."""
    data = bytearray(4096)
    data[0:16] = b"\xff" * 16
    data[160:224] = format_text.encode("latin-1").ljust(64, b"\x00")
    data[224:288] = data_version.encode("latin-1").ljust(64, b"\x00")
    data[288:416] = title.encode("latin-1").ljust(128, b"\x00")
    struct.pack_into(">HH", data, 472, logical_block_size, sector_size)
    struct.pack_into(">H", data, 492, 0)
    for index, (name, blocks) in enumerate(managed):
        offset = 2048 + 18 * index
        struct.pack_into(">IH", data, offset, 0x100 * (index + 1), blocks)
        data[offset + 6:offset + 18] = name.encode("latin-1").ljust(12, b"\x00")
    return bytes(data)


def disc_label(current: int, count: int, version: str = "CUP2006_1") -> bytes:
    lines = [
        "Version,%s" % version,
        "CurrentDisk,%d" % current,
        "AllDisk,%d" % count,
        "TGTCntstart,0",
        "CPYCntstart,0",
        "TGTCntend,36",
        "CPYCntend,8",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("latin-1")


# -- image assembly ----------------------------------------------------


@dataclass
class _File:
    name: str
    data: bytes
    split: Tuple[int, ...] | None = None
    fe_block: int = 0
    extents: List[Tuple[int, int]] = field(default_factory=list)


@dataclass
class _Directory:
    name: str
    members: Dict[str, _File]
    fe_block: int = 0
    data_block: int = 0
    udf_data: bytes = b""
    iso_sector: int = 0
    joliet_sector: int = 0
    iso_data: bytes = b""
    joliet_data: bytes = b""


def _blocks_for(size: int) -> int:
    return max(1, (size + SECTOR - 1) // SECTOR)


def build_image(path: str, *, volume_id: str = "KIWI-SYNTHETIC",
                files: Mapping[str, bytes] | None = None,
                directories: Mapping[str, Mapping[str, bytes]] | None = None,
                extents: Mapping[str, Sequence[int]] | None = None,
                joliet: bool = True, extended_entries: bool = False,
                partial_allocation: bool = False, contiguous_extents: bool = False,
                backup_anchor: bool = False, integrity: bool = False) -> str:
    """Write one synthetic bridge image and return its path.

    ``extents`` maps a root file name to the byte lengths of its
    allocation extents.  The chunks are written as separate runs so a
    reader has to cross extent boundaries.  ``extended_entries`` writes
    root file entries as UDF extended file entries.  ``partial_allocation``
    truncates the last allocation descriptor of every root file by four
    bytes, which leaves the directory readable and the file entry damaged.
    ``backup_anchor`` adds the trailing sector a real bridge keeps for the
    backup anchor, so the partition ends one sector before the image.
    ``integrity`` adds the logical volume integrity descriptor the logical
    volume descriptor then names.
    """
    roots = [_File(name, data, tuple(extents[name]) if extents and name in extents
                   else None)
             for name, data in (files or {}).items()]
    groups = [
        _Directory(name, {member: _File(member, data)
                          for member, data in members.items()})
        for name, members in (directories or {}).items()
    ]

    next_block = 4  # 0 file set, 1 terminator, 2 root entry, 3 root directory

    def take(count: int = 1) -> int:
        nonlocal next_block
        block = next_block
        next_block += count
        return block

    # Directory data size depends on the entry names alone, so the root
    # directory can be sized before any extent is known.
    def directory_size(names: Sequence[str]) -> int:
        return len(udf_directory(0, 0, [(name, 0, False) for name in names]))

    root_dir_size = directory_size([item.name for item in roots]
                                   + [group.name for group in groups])
    root_fe = take()
    root_dir_block = take(_blocks_for(root_dir_size))
    for item in roots:
        item.fe_block = take()
    for group in groups:
        group.fe_block = take()
        for member in group.members.values():
            member.fe_block = take()
    for group in groups:
        group.data_block = take(_blocks_for(directory_size(list(group.members))))

    def place(item: _File) -> None:
        if item.split is None:
            chunks = (len(item.data),)
        else:
            chunks = item.split
            if sum(chunks) != len(item.data):
                raise ValueError("extent lengths do not add up to the file length")
        item.extents = []
        for index, length in enumerate(chunks):
            if index and not contiguous_extents:
                take()  # an unused block keeps the extents non-contiguous
            block = take(_blocks_for(length))
            item.extents.append((length, block))

    for item in roots:
        place(item)
    for group in groups:
        for member in group.members.values():
            place(member)

    partition_blocks = next_block
    total_sectors = PARTITION_START + partition_blocks + (1 if backup_anchor else 0)

    def sector(block: int) -> int:
        return PARTITION_START + block

    # UDF directory contents.
    root_children = [(item.name, item.fe_block, False) for item in roots]
    root_children += [(group.name, group.fe_block, True) for group in groups]
    root_udf = udf_directory(root_dir_block, root_fe, root_children)
    for group in groups:
        group.udf_data = udf_directory(
            group.data_block, group.fe_block,
            [(member.name, member.fe_block, False)
             for member in group.members.values()],
        )

    # ISO 9660 and Joliet trees.  Record lengths do not depend on the
    # extent values, so one sizing pass is enough.
    for index, group in enumerate(groups):
        group.iso_sector = ISO_CHILD_SECTOR + 2 * index
        group.joliet_sector = ISO_CHILD_SECTOR + 2 * index + 1
    last_sector = ISO_CHILD_SECTOR + 2 * len(groups)
    if last_sector >= UDF_VDS_SECTOR:
        raise ValueError("too many subdirectories for this test layout")

    def iso_children(group: _Directory) -> List[Tuple[str, int, int, bool]]:
        entries = []
        for member in group.members.values():
            entries.append((member.name, sector(member.extents[0][1]),
                            len(member.data), False))
        return entries

    for group in groups:
        for joliet_tree in (False, True):
            own = group.joliet_sector if joliet_tree else group.iso_sector
            data = iso_directory(iso_children(group), own, 0,
                                 ISO_ROOT_SECTOR, 0, joliet=joliet_tree)
            if joliet_tree:
                group.joliet_data = data
            else:
                group.iso_data = data

    def root_entries(joliet_tree: bool) -> List[Tuple[str, int, int, bool]]:
        entries = [
            (item.name, sector(item.extents[0][1]), len(item.data), False)
            for item in roots
        ]
        for group in groups:
            own_sector = group.joliet_sector if joliet_tree else group.iso_sector
            size = len(group.joliet_data if joliet_tree else group.iso_data)
            entries.append((group.name, own_sector, size, True))
        return entries

    iso_root_sized = iso_directory(root_entries(False), ISO_ROOT_SECTOR, 0,
                                   ISO_ROOT_SECTOR, 0)
    iso_root = iso_directory(root_entries(False), ISO_ROOT_SECTOR,
                             len(iso_root_sized), ISO_ROOT_SECTOR,
                             len(iso_root_sized))
    joliet_root_sized = iso_directory(root_entries(True), ISO_JOLIET_ROOT_SECTOR,
                                      0, ISO_JOLIET_ROOT_SECTOR, 0, joliet=True)
    joliet_root = iso_directory(root_entries(True), ISO_JOLIET_ROOT_SECTOR,
                                len(joliet_root_sized), ISO_JOLIET_ROOT_SECTOR,
                                len(joliet_root_sized), joliet=True)
    for group in groups:
        for joliet_tree in (False, True):
            entries = iso_children(group)
            own = group.joliet_sector if joliet_tree else group.iso_sector
            parent_size = len(joliet_root_sized if joliet_tree else iso_root_sized)
            data = iso_directory(entries, own, 0, ISO_ROOT_SECTOR, parent_size,
                                 joliet=joliet_tree)
            data = iso_directory(entries, own, len(data), ISO_ROOT_SECTOR,
                                 parent_size, joliet=joliet_tree)
            if joliet_tree:
                group.joliet_data = data
            else:
                group.iso_data = data
        if max(len(group.iso_data), len(group.joliet_data)) > SECTOR:
            raise ValueError("directory %s does not fit in one sector" % group.name)
    if max(len(iso_root), len(joliet_root)) > SECTOR:
        raise ValueError("the root directory does not fit in one sector")

    with open(path, "wb") as handle:
        handle.truncate(total_sectors * SECTOR)

        def write_sector(index: int, data: bytes) -> None:
            handle.seek(index * SECTOR)
            handle.write(data)

        def write_block(block: int, data: bytes) -> None:
            handle.seek(sector(block) * SECTOR)
            handle.write(data)

        def write_runs(item: _File) -> None:
            offset = 0
            for length, block in item.extents:
                handle.seek(sector(block) * SECTOR)
                handle.write(item.data[offset:offset + length])
                offset += length

        write_sector(ISO_PVD_SECTOR, iso_volume_descriptor(
            volume_id, total_sectors, ISO_ROOT_SECTOR, len(iso_root_sized)))
        if joliet:
            write_sector(ISO_JOLIET_SECTOR, iso_volume_descriptor(
                volume_id, total_sectors, ISO_JOLIET_ROOT_SECTOR,
                len(joliet_root_sized), joliet=True))
        write_sector(ISO_TERMINATOR_SECTOR, iso_terminator())
        handle.seek(VOLUME_RECOGNITION_SECTOR * SECTOR)
        handle.write(volume_recognition())
        write_sector(ISO_ROOT_SECTOR, iso_root)
        if joliet:
            write_sector(ISO_JOLIET_ROOT_SECTOR, joliet_root)
        for group in groups:
            write_sector(group.iso_sector, group.iso_data)
            write_sector(group.joliet_sector, group.joliet_data)
        handle.seek(UDF_VDS_SECTOR * SECTOR)
        handle.write(udf_volume_descriptors(volume_id, partition_blocks, integrity=integrity))
        write_sector(ANCHOR_SECTOR, udf_anchor())
        if integrity:
            write_sector(INTEGRITY_SECTOR, udf_integrity_descriptor(partition_blocks))
        if backup_anchor:
            write_sector(total_sectors - 1, udf_anchor(total_sectors - 1))

        write_block(0, udf_file_set_descriptor(root_fe))
        write_block(1, udf_terminator(1))
        write_block(root_fe, udf_file_entry(
            root_fe, FILE_TYPE_DIRECTORY, len(root_udf),
            [(len(root_udf), root_dir_block)], 1, root_fe))
        write_block(root_dir_block, root_udf)
        for index, item in enumerate(roots, start=2):
            write_block(item.fe_block, udf_file_entry(
                item.fe_block, FILE_TYPE_FILE, len(item.data),
                item.extents, index, root_fe, extended=extended_entries,
                allocation_length=(8 * len(item.extents) - 4
                                   if partial_allocation else None)))
            write_runs(item)
        for index, group in enumerate(groups, start=100):
            write_block(group.fe_block, udf_file_entry(
                group.fe_block, FILE_TYPE_DIRECTORY, len(group.udf_data),
                [(len(group.udf_data), group.data_block)], index, root_fe))
            write_block(group.data_block, group.udf_data)
            for slot, member in enumerate(group.members.values(), start=1):
                write_block(member.fe_block, udf_file_entry(
                    member.fe_block, FILE_TYPE_FILE, len(member.data),
                    member.extents, index * 100 + slot, group.fe_block))
                write_runs(member)

    return path


# -- MMM+ install volumes ----------------------------------------------


def word_sum(data: bytes) -> int:
    """The install checksum: little-endian 32-bit words, tail zero-padded."""
    whole = len(data) // 4
    total = sum(struct.unpack_from("<%dI" % whole, data)) if whole else 0
    if len(data) % 4:
        total += int.from_bytes(data[4 * whole:], "little")
    return total & 0xFFFFFFFF


def install_manifest(targets: Sequence[Tuple[str, str, Sequence[Tuple[str, bytes]]]],
                     *, label: str = "synthetic-hdd",
                     counts: Mapping[str, int] | None = None,
                     checksums: Mapping[str, int] | None = None,
                     sizes: Mapping[str, int] | None = None) -> bytes:
    """Build a ``P2006.SCE`` install script in the documented grammar.

    ``targets`` holds ``(installed name, source name, [(volume, inflated
    bytes)])``.  ``counts`` overrides the final ``TGT`` field, which is
    not a row count; ``checksums`` and ``sizes`` override the declared
    checksum and inflated size of a volume, which lets a test write a
    volume that fails one of the checks.
    """
    lines = ["LBL\t%s\t%s" % (label, label), "CHG\t1", ""]
    for name, source, volumes in targets:
        count = (counts or {}).get(name, len(volumes))
        declared_sizes = [
            (sizes or {}).get(volume, len(data)) for volume, data in volumes
        ]
        lines.append("TGT\t%s\t%s\t%d\t%d"
                     % (name, source, sum(declared_sizes), count))
        for (volume, data), declared in zip(volumes, declared_sizes):
            checksum = (checksums or {}).get(volume, word_sum(data))
            lines.append("CPY\t%s\tN\t%d\t%d\t%d"
                         % (volume, declared, declared, checksum))
        lines.append("")
    lines.append("END")
    return ("\r\n".join(lines) + "\r\n").encode("latin-1")


def compressed_volumes(targets: Sequence[Tuple[str, str, Sequence[Tuple[str, bytes]]]]
                       ) -> Dict[str, bytes]:
    """Return the zlib stream of every volume named by ``targets``."""
    return {
        volume: zlib.compress(data)
        for _name, _source, volumes in targets
        for volume, data in volumes
    }
