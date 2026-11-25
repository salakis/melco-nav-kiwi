# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""MMM runtime DVD media for CU-P28 and CU-P2001E.

The guest reads the logical map files from the runtime disc, so the root
directory holds ``ALLDATA.KWI``, the parcel and region files, the search
index directory and at least one detailed parcel file.
"""

from __future__ import annotations

from .base import DIRECTORY, FILE, Profile, Requirement

MMM_DVD = Profile(
    key="mmm_dvd",
    title="MMM runtime DVD",
    loader_families=frozenset({"CUP28", "CUP2001E"}),
    requirements=(
        Requirement(FILE, frozenset({"ALLDATA.KWI"})),
        Requirement(FILE, frozenset({"PARCEL.KWI"})),
        Requirement(FILE, frozenset({"PAR_MNG.ME"})),
        Requirement(FILE, frozenset({"REGION.KWI"})),
        Requirement(DIRECTORY, frozenset({"IDX"})),
        Requirement(FILE, frozenset({"0.1", "0.2"})),
    ),
)
