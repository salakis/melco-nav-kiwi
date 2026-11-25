# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Rebuild the files of one MMM+ installation disc as a UDF bridge."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Dict, Iterator, Mapping

from .common import DiscImage, MediaError, MediaFormatError
from .common.errors import UnsupportedMedia
from .inspect import identify, layout_details
from .install import INSTALL_PROFILE

HDIUTIL = "/usr/bin/hdiutil"
BLOCK_BYTES = 1 << 20
DISC_NAME = re.compile(r"[A-Z0-9_]{1,8}(?:\.[A-Z0-9_]{1,3})?", re.ASCII)


def _file_blocks(disc: DiscImage, block: int) -> Iterator[bytes]:
    size = disc.volume.file_entry(block)[0]
    for offset in range(0, size, BLOCK_BYTES):
        yield disc.volume.read(block, offset, min(BLOCK_BYTES, size - offset))


def _catalog(disc: DiscImage) -> Dict[str, int]:
    """Describe the exact flat root and MAP layout this writer supports."""
    if disc.directory_names() != ("MAP",):
        raise UnsupportedMedia("remaster requires a root with one MAP directory")
    entries = {entry.name: entry.block for entry in disc.entries
               if not entry.is_directory}
    members = disc.volume.entries(disc.directories["MAP"].block)
    for entry in members:
        if entry.is_directory or not DISC_NAME.fullmatch(entry.name):
            raise UnsupportedMedia("unsupported MAP member %r" % entry.name)
        path = "MAP/" + entry.name
        if path in entries:
            raise MediaFormatError("duplicate disc file %s" % path)
        entries[path] = entry.block
    if len(disc.names()) != len(disc.files):
        raise MediaFormatError("duplicate root file on the disc")
    for name in disc.names():
        if name == "MAP" or not DISC_NAME.fullmatch(name):
            raise UnsupportedMedia("unsupported root file %r" % name)
    return entries


def _author(tree: Path, image: Path, labels: Dict[str, str | None]) -> None:
    command = [HDIUTIL, "makehybrid", "-iso", "-joliet", "-udf",
               "-udf-version", "1.02", "-default-volume-name", "KIWI"]
    for key, option in (("iso9660", "-iso-volume-name"),
                        ("joliet", "-joliet-volume-name"),
                        ("udf", "-udf-volume-name")):
        if labels[key]:
            command.extend((option, labels[key]))
    result = subprocess.run(
        [*command, "-o", str(image), str(tree)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if result.returncode:
        raise MediaError("hdiutil makehybrid failed (%d)\n%s"
                         % (result.returncode, result.stdout.strip()))


def remaster_image(image: str, out: str, *,
                   replacements: Mapping[str, bytes] | None = None) -> int:
    """Publish a verified copy of the disc's files in a new ISO image.

    A caller may supply replacement contents for existing files by their
    root or MAP path. Verify the original catalog, volume labels and
    SHA-256 of every authored file against the chosen contents. Return
    the count of verified files.
    """
    output = Path(out).absolute()
    if os.path.lexists(output):
        raise FileExistsError("the destination already exists: %s" % output)
    if not os.path.isfile(HDIUTIL):
        raise MediaError("remaster requires macOS hdiutil")
    with DiscImage(image) as source:
        profile, catalog = identify(source)
        if profile.key != INSTALL_PROFILE:
            raise UnsupportedMedia(
                "remaster requires %s media" % INSTALL_PROFILE,
                layout_details(source, catalog.families),
            )
        files = _catalog(source)
        replacements = replacements or {}
        unknown = replacements.keys() - files.keys()
        if unknown:
            raise MediaFormatError("replacement files absent from source: %s"
                                   % ", ".join(sorted(unknown)))
        labels = source.labels
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".kiwi-") as work:
            tree = Path(work) / "files"
            (tree / "MAP").mkdir(parents=True)
            hashes = {}
            for name, block in files.items():
                digest = hashlib.sha256()
                chunks = ((replacements[name],) if name in replacements
                          else _file_blocks(source, block))
                with (tree / name).open("xb") as handle:
                    for data in chunks:
                        handle.write(data)
                        digest.update(data)
                hashes[name] = digest.digest()

            rebuilt = Path(work) / "rebuilt.iso"
            _author(tree, rebuilt, labels)
            with DiscImage(rebuilt) as disc:
                copies = _catalog(disc)
                if copies.keys() != files.keys() or disc.udf_revision != "1.02":
                    raise MediaFormatError(
                        "the rebuilt disc catalog or UDF revision differs"
                    )
                rebuilt_labels = disc.labels
                for key, label in labels.items():
                    if label is not None and rebuilt_labels[key] != label:
                        raise MediaFormatError("the rebuilt %s label differs" % key)
                for name, block in copies.items():
                    digest = hashlib.sha256()
                    for data in _file_blocks(disc, block):
                        digest.update(data)
                    if digest.digest() != hashes[name]:
                        raise MediaFormatError("the rebuilt file %s differs" % name)
            # The hard-link publish fails if the caller's path now exists.
            os.link(rebuilt, output)
    return len(files)
