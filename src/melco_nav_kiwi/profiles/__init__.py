# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Media profiles and their identification rules."""

from __future__ import annotations

from typing import Collection, Iterable, Mapping, Tuple

from . import mmm_dvd, mmm_plus_hdd
from .base import DIRECTORY, FILE, Profile, Requirement

PROFILES: Tuple[Profile, ...] = (mmm_dvd.MMM_DVD, mmm_plus_hdd.MMM_PLUS_HDD)

MODELS: Mapping[str, str] = {
    "CUP28": "CU-P28",
    "CUP2001E": "CU-P2001E",
    "CUP2006": "CU-P2006",
}


def model_name(family: str) -> str:
    """Return the hardware name of a loader family."""
    return MODELS.get(family, family)


def detect(files: Collection[str], directories: Collection[str],
           families: Collection[str]) -> Tuple[Profile, ...]:
    """Return every profile whose signature the media satisfies."""
    return tuple(
        profile for profile in PROFILES
        if profile.matches(files, directories, families)
    )


def targets(families: Iterable[str]) -> Tuple[str, ...]:
    """Return the sorted hardware names of the loader families."""
    return tuple(sorted({model_name(family) for family in families}))


__all__ = [
    "DIRECTORY",
    "FILE",
    "MODELS",
    "PROFILES",
    "Profile",
    "Requirement",
    "detect",
    "model_name",
    "targets",
]
