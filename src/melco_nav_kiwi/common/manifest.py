# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the ``P2006.SCE`` install manifest and its compressed volumes.

An MMM+ installation disc carries one plaintext, tab-separated install
script at the root.  It names each file the installer writes on the HDD
(a ``TGT`` record) and the ordered volumes that are expanded into it
(``CPY`` records).  The volumes themselves sit in the ``MAP`` directory
of the disc as zlib streams, so the logical bytes of an installed file
are the concatenation of its inflated volumes.

Records, one per line of CR/LF separated text::

    LBL  <label> <source>
    CHG  1
    TGT  <hdd-name> <source> <total-size> <count>
    CPY  <volume> N <size> <size> <checksum>
    END

The ``CPY`` rows of one target, in file order, are the layout: row *n*
covers the half-open byte interval given by the sizes of every earlier
row.  The count field of a ``TGT`` record is not a row count - on the
sampled install pair it agrees with the number of ``CPY`` rows for only
four of 171 targets - so the rows are counted here and the field is
kept for reporting only.

Each volume declares its inflated size twice, in two fields that agree
on every sampled row, and the install checksum: the sum of the
little-endian 32-bit words of the inflated volume plus a zero-padded
tail word, modulo 2**32.  The checksum is the only integrity the
installer checks, so it is verified here before a volume's bytes are
used.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass
from typing import Mapping, Tuple

from .errors import MediaFormatError, UnsupportedRecord

MANIFEST_FILE = "P2006.SCE"
VOLUME_DIRECTORY = "MAP"
VOLUME_FLAGS = frozenset({"N"})
CHECKSUM_MODULUS = 1 << 32


def word_sum(data: bytes) -> int:
    """Return the install checksum of an inflated volume.

    The value is the sum of the little-endian 32-bit words of ``data``
    plus a zero-padded tail word, modulo 2**32.
    """
    whole = len(data) // 4
    total = sum(struct.unpack_from("<%dI" % whole, data)) if whole else 0
    if len(data) % 4:
        total += int.from_bytes(data[4 * whole:], "little")
    return total % CHECKSUM_MODULUS


@dataclass(frozen=True)
class VolumeRecord:
    """One ``CPY`` row: a compressed volume and the size it expands to."""

    name: str
    flag: str
    size: int
    checksum: int


@dataclass(frozen=True)
class TargetRecord:
    """One ``TGT`` row and the volumes that fill it, in manifest order."""

    name: str
    source: str
    size: int
    declared_volumes: int
    volumes: Tuple[VolumeRecord, ...]

    def span(self) -> int:
        """Return the number of bytes the declared volumes expand to."""
        return sum(volume.size for volume in self.volumes)

    def start_of(self, index: int) -> int:
        """Return the logical offset where volume ``index`` begins."""
        return sum(volume.size for volume in self.volumes[:index])


@dataclass(frozen=True)
class InstallManifest:
    """The install script of one MMM+ disc."""

    label: str
    targets: Tuple[TargetRecord, ...]

    def target(self, name: str) -> TargetRecord:
        """Return the target record for an installed file name."""
        folded = name.upper()
        for target in self.targets:
            if target.name.upper() == folded:
                return target
        names = sorted(target.name for target in self.targets)
        shown = ", ".join(names[:4]) + (", ..." if len(names) > 4 else "")
        raise MediaFormatError(
            "the install manifest names no %s file; it names %d targets such "
            "as %s" % (name, len(names), shown)
        )

    def volume_count(self) -> int:
        """Return the number of ``CPY`` rows over every target."""
        return sum(len(target.volumes) for target in self.targets)

    def fingerprint(self) -> str:
        """Return a digest of the parsed records, for comparing discs."""
        digest = hashlib.sha256()
        digest.update(("LBL\t%s\n" % self.label).encode("latin-1"))
        for target in self.targets:
            digest.update(
                (
                    "TGT\t%s\t%s\t%d\n"
                    % (target.name, target.source, target.size)
                ).encode("latin-1")
            )
            for volume in target.volumes:
                digest.update(
                    (
                        "CPY\t%s\t%s\t%d\t%d\n"
                        % (volume.name, volume.flag, volume.size, volume.checksum)
                    ).encode("latin-1")
                )
        return digest.hexdigest()


def parse_manifest(data: bytes, where: str = MANIFEST_FILE) -> InstallManifest:
    """Parse an install script and return its records.

    Unknown records, short records and targets whose declared size does
    not match the volumes that fill them are rejected: a range read from
    a layout that does not add up would start at the wrong byte.
    """
    # Latin-1 decodes every byte, so a damaged script surfaces as an
    # unknown or short record rather than as a decode error.
    text = data.decode("latin-1")
    label = ""
    targets = []
    current = None
    ended = False
    for number, line in enumerate(text.splitlines(), start=1):
        fields = line.split("\t")
        kind = fields[0].strip()
        if not kind:
            continue
        if ended:
            raise MediaFormatError(
                "%s line %d: records continue after END" % (where, number)
            )
        if kind == "LBL":
            if len(fields) != 3:
                raise MediaFormatError(
                    "%s line %d: LBL carries %d fields, not 3"
                    % (where, number, len(fields))
                )
            label = fields[1].strip()
        elif kind == "CHG":
            if len(fields) != 2:
                raise MediaFormatError(
                    "%s line %d: CHG carries %d fields, not 2"
                    % (where, number, len(fields))
                )
        elif kind == "TGT":
            if len(fields) != 5:
                raise MediaFormatError(
                    "%s line %d: TGT carries %d fields, not 5"
                    % (where, number, len(fields))
                )
            current = {
                "name": fields[1].strip(),
                "source": fields[2].strip(),
                "size": _number(fields[3], where, number, "TGT size"),
                "count": _number(fields[4], where, number, "TGT count"),
                "volumes": [],
            }
            targets.append(current)
        elif kind == "CPY":
            if len(fields) != 6:
                raise MediaFormatError(
                    "%s line %d: CPY carries %d fields, not 6"
                    % (where, number, len(fields))
                )
            if current is None:
                raise MediaFormatError(
                    "%s line %d: CPY row before the first TGT record"
                    % (where, number)
                )
            name = fields[1].strip()
            flag = fields[2].strip()
            if flag not in VOLUME_FLAGS:
                raise UnsupportedRecord(
                    "%s line %d: volume %s uses copy flag %r, and only the "
                    "compressed %s records are read"
                    % (where, number, name, flag, "/".join(sorted(VOLUME_FLAGS)))
                )
            first = _number(fields[3], where, number, "CPY size")
            second = _number(fields[4], where, number, "CPY size")
            if first != second:
                raise MediaFormatError(
                    "%s line %d: volume %s declares %d and %d bytes"
                    % (where, number, name, first, second)
                )
            current["volumes"].append(
                (
                    name,
                    flag,
                    first,
                    _number(fields[5], where, number, "CPY checksum"),
                )
            )
        elif kind == "END":
            ended = True
        else:
            raise MediaFormatError(
                "%s line %d: unknown record %r" % (where, number, kind)
            )
    if not targets:
        raise MediaFormatError("%s: the install script names no target" % where)
    records = tuple(_target(entry, where) for entry in targets)
    return InstallManifest(label=label, targets=records)


def _number(text: str, where: str, line: int, what: str) -> int:
    value = text.strip()
    if not value.isdigit():
        raise MediaFormatError(
            "%s line %d: %s is %r, not a decimal number" % (where, line, what, text)
        )
    return int(value)


def _target(entry: Mapping[str, object], where: str) -> TargetRecord:
    volumes = tuple(
        VolumeRecord(name=name, flag=flag, size=size, checksum=checksum)
        for name, flag, size, checksum in entry["volumes"]
    )
    target = TargetRecord(
        name=str(entry["name"]),
        source=str(entry["source"]),
        size=int(entry["size"]),
        declared_volumes=int(entry["count"]),
        volumes=volumes,
    )
    if not volumes:
        raise MediaFormatError(
            "%s: target %s has no CPY volume" % (where, target.name)
        )
    if target.span() != target.size:
        raise MediaFormatError(
            "%s: target %s declares %d bytes but its %d volumes expand to %d"
            % (where, target.name, target.size, len(volumes), target.span())
        )
    return target


def inflate_volume(raw: bytes, volume: VolumeRecord,
                   where: str = MANIFEST_FILE) -> bytes:
    """Expand one volume and check its size and install checksum.

    A volume that expands to another size, that carries bytes after its
    compressed stream or that fails the checksum raises
    :class:`MediaFormatError` before any of its bytes are used.
    """
    stream = zlib.decompressobj()
    try:
        inflated = stream.decompress(raw) + stream.flush()
    except zlib.error as error:
        raise MediaFormatError(
            "%s: volume %s is not a readable compressed volume (%s)"
            % (where, volume.name, error)
        ) from None
    if not stream.eof:
        raise MediaFormatError(
            "%s: volume %s has an incomplete compressed stream"
            % (where, volume.name)
        )
    if stream.unused_data:
        raise MediaFormatError(
            "%s: volume %s carries %d bytes after its compressed stream"
            % (where, volume.name, len(stream.unused_data))
        )
    if len(inflated) != volume.size:
        raise MediaFormatError(
            "%s: volume %s expands to %d bytes, not the declared %d"
            % (where, volume.name, len(inflated), volume.size)
        )
    checksum = word_sum(inflated)
    if checksum != volume.checksum:
        raise MediaFormatError(
            "%s: volume %s fails its install checksum: %d, declared %d"
            % (where, volume.name, checksum, volume.checksum)
        )
    return inflated


def read_manifest(read_file) -> InstallManifest:
    """Read and parse the install script through ``read_file(name)``."""
    return parse_manifest(read_file(MANIFEST_FILE))


def volume_layout(target: TargetRecord, offset: int,
                  length: int) -> Tuple[Tuple[int, VolumeRecord, int, int], ...]:
    """Return the volumes covering ``offset .. offset + length``.

    Each entry is ``(index, volume, skip, take)``: the bytes of ``volume``
    from ``skip`` for ``take`` bytes belong at the requested range.  Only
    the volumes the range touches are returned, in manifest order.
    """
    if length <= 0:
        return ()
    end = offset + length
    wanted = []
    position = 0
    for index, volume in enumerate(target.volumes):
        start = position
        position += volume.size
        if position <= offset or start >= end:
            continue
        skip = max(0, offset - start)
        take = min(position, end) - (start + skip)
        wanted.append((index, volume, skip, take))
    return tuple(wanted)
