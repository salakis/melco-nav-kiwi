# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""MMM+ HDD installation media for CU-P2006.

CU-P2006 installs its runtime map from compressed volumes in ``MAP/``
under the control of the ``P2006.SCE`` manifest.  ``DKLABEL.DAT``
records which disc of the set a pressed disc is.
"""

from __future__ import annotations

from typing import Dict

from .base import DIRECTORY, FILE, Profile, Requirement

DKLABEL_FILE = "DKLABEL.DAT"
DKLABEL_LIMIT = 4096

CURRENT_DISC_FIELD = "CurrentDisk"
DISC_COUNT_FIELD = "AllDisk"


def read_disc_label(media) -> Dict[str, str]:
    """Read the ``Key,Value`` lines of ``DKLABEL.DAT``."""
    if not media.has_file(DKLABEL_FILE):
        return {}
    text = media.read_file(DKLABEL_FILE, 0, DKLABEL_LIMIT).decode("latin-1")
    fields: Dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition(",")
        if separator:
            fields[key.strip()] = value.strip()
    return fields


def _ordinal(value: str | None) -> int | None:
    if value and value.isascii() and value.isdigit():
        return int(value)
    return None


class MmmPlusHddProfile(Profile):
    """The MMM+ installation profile, which also reports its disc ordinal."""

    def describe(self, media) -> Dict[str, object]:
        fields = read_disc_label(media)
        if not fields:
            return {}
        disc: Dict[str, object] = {"fields": fields}
        current = _ordinal(fields.get(CURRENT_DISC_FIELD))
        count = _ordinal(fields.get(DISC_COUNT_FIELD))
        if current is not None:
            disc["current"] = current
        if count is not None:
            disc["count"] = count
        return {"install_disc": disc}


MMM_PLUS_HDD = MmmPlusHddProfile(
    key="mmm_plus_hdd",
    title="MMM+ HDD installation",
    loader_families=frozenset({"CUP2006"}),
    requirements=(
        Requirement(FILE, frozenset({"ALLDATA.KWI"})),
        Requirement(FILE, frozenset({"P2006.SCE"})),
        Requirement(DIRECTORY, frozenset({"MAP"})),
    ),
)
