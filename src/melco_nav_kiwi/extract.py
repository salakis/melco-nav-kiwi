# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Write a byte range of one logical map file from an identified image.

Two media carry the logical files, and each is read differently:

* an MMM runtime DVD holds them at its root, so the range is read through
  the UDF allocation extents of one root file such as ``REGION.KWI`` or
  ``0.1``;
* an MMM+ installation disc holds them as compressed volumes under
  ``MAP``, ordered by the ``P2006.SCE`` install manifest, so the range is
  assembled from the volumes of one installed file; the caller names the
  other discs of the set with ``--disc`` when it needs their volumes.

Neither path writes before the whole range has been read: the bytes are
published with a rename, so a failed read leaves the destination as it
was.  No path may name a supplied source image: the images are read-only
input, and an output path that resolves to one of them is rejected before
anything is opened.
"""

from __future__ import annotations

import os
import tempfile
from typing import Dict, Sequence

from .common import DiscImage, MediaFormatError, SourceOverwriteError
from .common.errors import UnsupportedMedia
from .install import INSTALL_PROFILE, describe_install_read, read_install_range
from .inspect import identify, layout_details

EXTRACT_PROFILE = "mmm_dvd"


def extract_range(image: str, name: str, offset: int, length: int, out: str,
                  discs: Sequence[str] = ()) -> Dict[str, object]:
    """Write ``length`` bytes of ``name`` from ``offset`` to ``out``.

    The primary image decides how the range is read: a runtime DVD is
    read from its root directory, an installation disc through its
    install manifest, where ``discs`` names the other discs of the set.
    """
    _reject_source_destination(out, [image, *discs])
    if offset < 0 or length < 0:
        raise MediaFormatError(
            "the range offset %d and length %d must not be negative"
            % (offset, length)
        )
    report: Dict[str, object] = {
        "image": os.fspath(image),
        "file": name,
        "offset": offset,
        "length": length,
        "out": os.fspath(out),
    }
    with DiscImage(image) as media:
        profile, catalog = identify(media)
        if profile.key == EXTRACT_PROFILE:
            if discs:
                raise UnsupportedMedia(
                    "%s is %s media, which holds its logical files at the "
                    "root; the companion discs are read only for %s media"
                    % (image, EXTRACT_PROFILE, INSTALL_PROFILE),
                    layout_details(media, catalog.families),
                )
            data = _read_dvd_range(media, name, offset, length)
            report["profile"] = EXTRACT_PROFILE
        elif profile.key == INSTALL_PROFILE:
            data, details = read_install_range(
                image, media, discs, name, offset, length
            )
            report["profile"] = INSTALL_PROFILE
            report.update(details)
        else:
            raise UnsupportedMedia(
                "extract reads %s root files and %s install volumes, not %s "
                "media (%s)"
                % (EXTRACT_PROFILE, INSTALL_PROFILE, profile.key, profile.title),
                layout_details(media, catalog.families),
            )
    _write_atomically(out, data)
    return report


def _read_dvd_range(media: DiscImage, name: str, offset: int,
                    length: int) -> bytes:
    size = media.file_size(name)
    if offset > size or offset + length > size:
        raise MediaFormatError(
            "%s holds %d bytes, so the range %d..%d lies past its end"
            % (name, size, offset, offset + length)
        )
    data = media.read_file(name, offset, length)
    if len(data) != length:
        raise MediaFormatError(
            "%s returned %d of %d bytes for the range %d..%d"
            % (name, len(data), length, offset, offset + length)
        )
    return data


def _reject_source_destination(out: str, images: Sequence[str]) -> None:
    """Refuse a destination that resolves to one of the source images.

    The same path, another spelling of it, a symbolic link and a hard
    link all count: the comparison is made on the resolved name and, for
    a destination that exists, on the device and inode of the file it
    opens.
    """
    if not images:
        return
    destination = os.path.realpath(os.path.abspath(out))
    for image in images:
        resolved = os.path.realpath(os.path.abspath(image))
        if destination == resolved:
            raise SourceOverwriteError(
                "the destination %s is the source image %s, which is "
                "read-only input" % (out, image),
                image=image,
            )
        if _same_file(out, image):
            raise SourceOverwriteError(
                "the destination %s is a link to the source image %s, which "
                "is read-only input" % (out, image),
                image=image,
            )


def _same_file(first: str, second: str) -> bool:
    """Say whether two paths name one existing file."""
    try:
        a = os.stat(first)
        b = os.stat(second)
    except OSError:
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _write_atomically(out: str, data: bytes) -> None:
    """Write ``data`` at ``out`` without leaving a partly written file."""
    directory = os.path.dirname(os.path.abspath(out))
    handle, temporary = tempfile.mkstemp(dir=directory, prefix=".extract-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, _default_mode())
        os.replace(temporary, out)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _default_mode() -> int:
    """Return the mode a plain ``open`` would give a new file."""
    current = os.umask(0)
    os.umask(current)
    return 0o666 & ~current


def format_extract(report: Dict[str, object]) -> str:
    """Render an extraction report as one line of text."""
    length = report["length"]
    line = "%s: %d %s from %s at offset %d of %s (%s" % (
        report["out"], length, "byte" if length == 1 else "bytes",
        report["file"], report["offset"], report["image"], report["profile"],
    )
    volumes = describe_install_read(report)
    if volumes:
        return "%s, %s)" % (line, volumes)
    return line + ")"
