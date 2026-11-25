# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""A disc image as the inspection layer sees it.

This joins the UDF volume with the ISO 9660 identifiers and exposes the
root directory as a lookup of files and directories.  File contents are
read on demand and always through a bounded range, so inspection never
loads a whole map file.
"""

from __future__ import annotations

import os
from typing import Callable, Dict, Tuple

from . import iso9660
from .errors import MediaFormatError
from .udf import Entry, UDFVolume, read_file_range


class DiscImage:
    """A read-only disc image with a UDF root directory."""

    def __init__(self, path: str) -> None:
        self.path = os.fspath(path)
        self.volume = UDFVolume(self.path)
        try:
            self._labels = iso9660.read_volume_identifiers(self.volume.sector)
            self.entries = self.volume.entries(self.volume.root_block)
        except Exception:
            self.volume.close()
            raise
        self.files: Dict[str, Entry] = {}
        self.directories: Dict[str, Entry] = {}
        self._members: Dict[str, Dict[str, Entry]] = {}
        for entry in self.entries:
            key = entry.name.upper()
            target = self.directories if entry.is_directory else self.files
            target.setdefault(key, entry)

    # -- lifecycle -----------------------------------------------------

    def close(self) -> None:
        self.volume.close()

    def __enter__(self) -> "DiscImage":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    # -- volume metadata -----------------------------------------------

    @property
    def udf_revision(self) -> str:
        return self.volume.revision_text

    @property
    def udf_label(self) -> str | None:
        return self.volume.logical_volume_label or None

    @property
    def labels(self) -> Dict[str, str | None]:
        return {
            "iso9660": self._labels["iso9660"],
            "joliet": self._labels["joliet"],
            "udf": self.udf_label,
        }

    @property
    def partition(self) -> Dict[str, int]:
        return {
            "start_block": self.volume.partition_start,
            "blocks": self.volume.partition_blocks,
            "block_size": self.volume.block_size,
        }

    # -- file access ---------------------------------------------------

    def names(self) -> Tuple[str, ...]:
        """Return the root file names as they appear on the medium."""
        return tuple(entry.name for entry in self.entries if not entry.is_directory)

    def directory_names(self) -> Tuple[str, ...]:
        return tuple(entry.name for entry in self.entries if entry.is_directory)

    def has_file(self, name: str) -> bool:
        return name.upper() in self.files

    def has_directory(self, name: str) -> bool:
        return name.upper() in self.directories

    def read_file(self, name: str, offset: int = 0,
                  limit: int | None = None) -> bytes:
        entry = self._require_file(name)
        return self.volume.read(entry.block, offset, limit)

    def file_size(self, name: str) -> int:
        """Return the information length a root file declares."""
        entry = self._require_file(name)
        return self.volume.file_entry(entry.block)[0]

    def file_reader(self, name: str) -> Callable[[int, int], bytes]:
        """Return a bounded ``read_at(offset, size)`` reader for a file."""
        entry = self._require_file(name)
        return read_file_range(self.volume, entry.block)

    # -- directory access ----------------------------------------------

    def has_member(self, directory: str, name: str) -> bool:
        """Say whether a root directory holds a file of this name."""
        return name.upper() in self.members(directory)

    def members(self, directory: str) -> Dict[str, Entry]:
        """Return the files inside a root directory, keyed by upper-case name."""
        key = directory.upper()
        if key not in self._members:
            if not self.has_directory(directory):
                raise MediaFormatError(
                    "the media has no %s directory" % directory
                )
            entry = self.directories[key]
            listing: Dict[str, Entry] = {}
            for item in self.volume.entries(entry.block):
                if not item.is_directory:
                    listing.setdefault(item.name.upper(), item)
            self._members[key] = listing
        return self._members[key]

    def read_member(self, directory: str, name: str) -> bytes:
        """Read a whole file from inside a root directory."""
        try:
            entry = self.members(directory)[name.upper()]
        except KeyError:
            raise MediaFormatError(
                "the %s directory holds no %s file" % (directory, name)
            ) from None
        return self.volume.read(entry.block)

    def _require_file(self, name: str) -> Entry:
        try:
            return self.files[name.upper()]
        except KeyError:
            raise MediaFormatError("the media has no %s file" % name) from None
