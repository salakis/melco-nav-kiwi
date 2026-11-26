# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read a range of an installed file from MMM+ install volumes.

An MMM+ installation disc does not carry the map files it installs.  It
carries compressed volumes inside ``MAP`` and one install manifest that
says which volumes fill which installed file, in order.  The logical
bytes of an installed file such as ``REGION.KWI`` are the concatenation
of its expanded volumes, so a byte range is located by adding up the
declared sizes of the volumes before it.

Only the volumes the range touches are read, one at a time, and each one
is checked against its declared size and install checksum before any of
its bytes are used.  The volumes of one file are spread over the discs
of the set, so a range can cross a disc boundary; the caller supplies
the disc images that hold the volumes it needs.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .common import DiscImage, LoaderCatalog, MediaFormatError, UnsupportedMedia
from .common.parcel_index import INDEX_TARGET, ParcelEntry, ParcelIndex, ParcelSelector
from .common.manifest import (
    MANIFEST_FILE,
    VOLUME_DIRECTORY,
    InstallManifest,
    TargetRecord,
    inflate_volume,
    parse_manifest,
    volume_layout,
)
from .inspect import identify, layout_details
from .profiles import Profile

INSTALL_PROFILE = "mmm_plus_hdd"


def open_install_pair(stack: contextlib.ExitStack, first: str, second: str,
                      command: str) -> tuple[list[DiscImage], bytes, InstallManifest]:
    """Open a complete MMM+ set in disc order and verify its logical layout."""
    discs = [stack.enter_context(DiscImage(path)) for path in (first, second)]
    ordinals = []
    for disc in discs:
        profile, _ = identify(disc)
        if profile.key != INSTALL_PROFILE:
            raise UnsupportedMedia("%s requires two MMM+ installation discs" % command)
        label = profile.describe(disc).get("install_disc", {})
        if label.get("count") != 2:
            raise MediaFormatError("%s requires a two-disc installation set" % command)
        ordinals.append(label.get("current"))
    if set(ordinals) != {1, 2}:
        raise MediaFormatError("supply one disc 1 and one disc 2")
    pair = discs if ordinals[0] == 1 else list(reversed(discs))
    script = pair[0].read_file(MANIFEST_FILE)
    if script != pair[1].read_file(MANIFEST_FILE):
        raise MediaFormatError("the two discs must have identical install manifests")
    manifest = parse_manifest(script)
    if len({target.name.upper() for target in manifest.targets}) != len(manifest.targets):
        raise MediaFormatError("every installed target must occur exactly once")
    required = [r.name.upper() for target in manifest.targets for r in target.volumes]
    names = set(required)
    members = [set(disc.members(VOLUME_DIRECTORY)) for disc in pair]
    if (len(names) != len(required) or names & members[0] & members[1]
            or names - members[0] - members[1]):
        raise MediaFormatError("every manifest volume must occur exactly once across the pair")
    return pair, script, manifest


@dataclass
class InstallDisc:
    """One opened install image and the manifest it carries."""

    path: str
    media: DiscImage
    manifest: InstallManifest

    def carries(self, volume: str) -> bool:
        return self.media.has_member(VOLUME_DIRECTORY, volume)

    def volume_bytes(self, volume: str) -> bytes:
        return self.media.read_member(VOLUME_DIRECTORY, volume)


def read_install_range(image: str, media: DiscImage, companions: Sequence[str],
                       name: str, offset: int,
                       length: int) -> Tuple[bytes, Dict[str, object]]:
    """Return the requested bytes of ``name`` and a description of the read.

    ``media`` is the opened primary image.  Every companion named in
    ``companions`` must be MMM+ installation media carrying the same
    manifest as the primary one, because a range is only meaningful under
    one install layout.
    """
    primary = InstallDisc(path=os.fspath(image), media=media,
                          manifest=_manifest_of(media, image))
    target = primary.manifest.target(name)
    _check_range(target, name, offset, length)
    with contextlib.ExitStack() as stack:
        others = [_open(stack, path, primary) for path in companions]
        discs_ = [primary] + others
        data, used = _read_target(discs_, target, offset, length)
    return data, {
        "volumes": used,
        "images": len(discs_),
        "manifest_volumes": primary.manifest.volume_count(),
    }


def _manifest_of(media: DiscImage, path: str) -> InstallManifest:
    return parse_manifest(
        media.read_file(MANIFEST_FILE), "%s: %s" % (path, MANIFEST_FILE)
    )


def _open(stack: contextlib.ExitStack, path: str,
          primary: InstallDisc) -> InstallDisc:
    media = stack.enter_context(DiscImage(path))
    profile, catalog = identify(media)
    _require_install_profile(profile, catalog, media, path, primary)
    manifest = _manifest_of(media, path)
    if manifest.fingerprint() != primary.manifest.fingerprint():
        raise MediaFormatError(
            "%s carries a different install manifest from %s, so the volumes "
            "of the two discs do not describe the same installed files"
            % (path, primary.path)
        )
    return InstallDisc(path=os.fspath(path), media=media, manifest=manifest)


def _require_install_profile(profile: Profile, catalog: LoaderCatalog,
                             media: DiscImage, path: str,
                             primary: InstallDisc) -> None:
    if profile.key == INSTALL_PROFILE:
        return
    raise UnsupportedMedia(
        "%s is %s media (%s), and the companion discs of %s must be %s media"
        % (path, profile.key, profile.title, primary.path, INSTALL_PROFILE),
        layout_details(media, catalog.families),
    )


def _check_range(target: TargetRecord, name: str, offset: int,
                 length: int) -> None:
    if offset > target.size or offset + length > target.size:
        raise MediaFormatError(
            "%s holds %d bytes, so the range %d..%d lies past its end"
            % (name, target.size, offset, offset + length)
        )


def _read_target(discs: Sequence[InstallDisc], target: TargetRecord,
                 offset: int, length: int) -> Tuple[bytes, int]:
    wanted = volume_layout(target, offset, length)
    if not wanted:
        return b"", 0
    chunks: List[bytes] = []
    for index, volume, skip, take in wanted:
        disc = _disc_with(discs, volume.name, target, index)
        inflated = inflate_volume(
            disc.volume_bytes(volume.name), volume,
            "%s: volume %d of %s" % (disc.path, index, target.name),
        )
        chunk = inflated[skip:skip + take]
        if len(chunk) != take:
            raise MediaFormatError(
                "volume %s of %s supplied %d of the %d bytes its range needs"
                % (volume.name, target.name, len(chunk), take)
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if len(data) != length:
        raise MediaFormatError(
            "the install volumes of %s supplied %d of the %d requested bytes"
            % (target.name, len(data), length)
        )
    return data, len(wanted)


def _disc_with(discs: Sequence[InstallDisc], volume: str,
               target: TargetRecord, index: int) -> InstallDisc:
    volume_size = target.volumes[index].size
    for disc in discs:
        if disc.carries(volume):
            return disc
    raise MediaFormatError(
        "no supplied image carries volume %s, which covers bytes %d..%d of %s; "
        "name the disc that holds it with --disc IMAGE"
        % (
            volume, target.start_of(index),
            target.start_of(index) + volume_size, target.name,
        )
    )


def read_parcel_slot(discs: Sequence[InstallDisc], manifest: InstallManifest,
                     selector: ParcelSelector) -> Tuple[ParcelEntry, bytes]:
    """Return the index entry and bytes of one installed level-zero slot."""
    index = manifest.target(INDEX_TARGET)
    data, _ = _read_target(discs, index, 0, index.size)
    parcel_index = ParcelIndex(lambda offset, length: data[offset:offset + length],
                               index.size)
    entry = parcel_index.entry(selector)
    target = manifest.target(entry.target)
    _check_range(target, entry.target, entry.offset, entry.slot_size)
    slot, _ = _read_target(discs, target, entry.offset, entry.slot_size)
    return entry, slot


def describe_install_read(report: Dict[str, object]) -> Optional[str]:
    """Return the volume summary of an install read, if there is one."""
    volumes = report.get("volumes")
    if volumes is None:
        return None
    images = report.get("images") or 1
    return "%d %s from %d %s" % (
        volumes, "volume" if volumes == 1 else "volumes",
        images, "image" if images == 1 else "images",
    )
