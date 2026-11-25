# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read the module catalog at the start of ``LOADING.KWI``.

A loader file starts with a two-byte system count and two reserved bytes.
Each system has a 16-byte header, one 64-byte identifier per module and
one 256-byte management record per module.  Only this catalog is read;
module payloads belong to the hardware and firmware layer.

Module names carry a hardware family, for example ``CU-P28`` or
``CU-P2001E``.  Profiles use the family to tell media apart, so the
family is normalised to letters, digits and no punctuation.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Callable, Tuple

from .errors import MediaFormatError

SYSTEM_HEADER_SIZE = 16
MODULE_IDENTIFIER_SIZE = 64
MODULE_RECORD_SIZE = 256

MANUFACTURER_OFFSET = 0
MANUFACTURER_LENGTH = 12
MODULE_COUNT_OFFSET = 12

NAME_OFFSET = 4
NAME_LENGTH = 52
VERSION_OFFSET = 56
VERSION_LENGTH = 8

FAMILY_SEPARATORS = "./\\"


def decode_text(raw: bytes) -> str:
    """Decode a NUL-padded Latin-1 text field."""
    return raw.split(b"\x00", 1)[0].decode("latin-1").strip()


def loader_family(name: str) -> str:
    """Return the hardware family of a module name.

    The family is the text before the first separator, upper-cased and
    stripped of the punctuation that varies between loaders, so
    ``CU-P28`` and ``cu p28.ROM`` both yield ``CUP28``.
    """
    head = name.strip()
    for separator in FAMILY_SEPARATORS:
        head = head.split(separator, 1)[0]
    return "".join(character for character in head if character.isalnum()).upper()


@dataclass(frozen=True)
class Module:
    """One module named by a loader catalog."""

    name: str
    version: str

    @property
    def family(self) -> str:
        return loader_family(self.name)


@dataclass(frozen=True)
class System:
    """One hardware system in a loader catalog."""

    manufacturer: str
    modules: Tuple[Module, ...]


@dataclass(frozen=True)
class LoaderCatalog:
    """The catalog part of a loader file."""

    systems: Tuple[System, ...]
    length: int

    @property
    def modules(self) -> Tuple[Module, ...]:
        return tuple(module for system in self.systems for module in system.modules)

    @property
    def families(self) -> Tuple[str, ...]:
        return tuple(sorted({module.family for module in self.modules}))


def read_loader_catalog(read_at: Callable[[int, int], bytes]) -> LoaderCatalog:
    """Read the catalog through a bounded ``read_at(offset, size)`` helper."""

    def read_exact(offset: int, size: int, what: str) -> bytes:
        data = read_at(offset, size)
        if len(data) != size:
            raise MediaFormatError("LOADING.KWI catalog is truncated at %s" % what)
        return data

    header = read_exact(0, 4, "the system count")
    count = struct.unpack_from(">H", header, 0)[0]
    if not count:
        raise MediaFormatError("LOADING.KWI lists no hardware system")
    offset = 4
    systems = []
    for index in range(count):
        system_header = read_exact(offset, SYSTEM_HEADER_SIZE, "system %d" % index)
        module_count = struct.unpack_from(">H", system_header, MODULE_COUNT_OFFSET)[0]
        offset += SYSTEM_HEADER_SIZE
        identifiers = read_exact(
            offset, MODULE_IDENTIFIER_SIZE * module_count, "the module identifiers"
        )
        offset += len(identifiers)
        # The management records are skipped: the catalog is read for the
        # module families, not for the module payloads.
        read_exact(
            offset, MODULE_RECORD_SIZE * module_count, "the module records"
        )
        offset += MODULE_RECORD_SIZE * module_count
        modules = []
        for slot in range(module_count):
            block = identifiers[
                slot * MODULE_IDENTIFIER_SIZE:(slot + 1) * MODULE_IDENTIFIER_SIZE
            ]
            modules.append(
                Module(
                    name=decode_text(block[NAME_OFFSET:NAME_OFFSET + NAME_LENGTH]),
                    version=decode_text(
                        block[VERSION_OFFSET:VERSION_OFFSET + VERSION_LENGTH]
                    ),
                )
            )
        systems.append(
            System(
                manufacturer=decode_text(
                    system_header[MANUFACTURER_OFFSET:
                                 MANUFACTURER_OFFSET + MANUFACTURER_LENGTH]
                ),
                modules=tuple(modules),
            )
        )
    return LoaderCatalog(systems=tuple(systems), length=offset)
