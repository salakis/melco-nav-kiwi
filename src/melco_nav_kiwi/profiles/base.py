# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Rules shared by the media profiles.

A profile states which loader families and which root directory entries
identify its media.  Extensions, volume labels, data versions and
firmware versions are reported as metadata, never used to identify a
profile.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Dict, FrozenSet, Tuple

FILE = "file"
DIRECTORY = "directory"


@dataclass(frozen=True)
class Requirement:
    """One required name, or a group of names that fills one slot."""

    kind: str
    names: FrozenSet[str]

    def label(self) -> str:
        return " or ".join(sorted(self.names))

    def is_satisfied(self, present: Collection[str]) -> bool:
        return any(name in present for name in self.names)


@dataclass(frozen=True)
class Profile:
    """A media profile and its identification rules."""

    key: str
    title: str
    loader_families: FrozenSet[str]
    requirements: Tuple[Requirement, ...]

    def missing(self, files: Collection[str],
                directories: Collection[str]) -> Tuple[str, ...]:
        """Return the requirements the media does not satisfy."""
        absent = []
        for requirement in self.requirements:
            present = files if requirement.kind == FILE else directories
            if not requirement.is_satisfied(present):
                absent.append(requirement.label())
        return tuple(absent)

    def matches(self, files: Collection[str], directories: Collection[str],
                families: Collection[str]) -> bool:
        normalised = {family.upper() for family in families}
        if not self.loader_families.intersection(normalised):
            return False
        return not self.missing(files, directories)

    def describe(self, media) -> Dict[str, object]:
        """Return profile-specific report sections for a matched image."""
        return {}
