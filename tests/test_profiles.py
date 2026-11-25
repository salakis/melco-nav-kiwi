# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the media profile rules."""

from __future__ import annotations

import unittest

from melco_nav_kiwi.profiles import PROFILES, detect, model_name, targets

DVD_FILES = frozenset({
    "ALLDATA.KWI", "PARCEL.KWI", "PAR_MNG.ME", "REGION.KWI", "0.1",
    "LOADING.KWI",
})
DVD_DIRECTORIES = frozenset({"IDX"})
HDD_FILES = frozenset({"ALLDATA.KWI", "P2006.SCE", "LOADING.KWI"})
HDD_DIRECTORIES = frozenset({"MAP"})


class ProfileTest(unittest.TestCase):
    def test_the_runtime_dvd_rule_accepts_both_loader_families(self) -> None:
        for family in ("CUP28", "CUP2001E"):
            with self.subTest(family=family):
                matches = detect(DVD_FILES, DVD_DIRECTORIES, {family})
                self.assertEqual([profile.key for profile in matches], ["mmm_dvd"])

    def test_the_install_rule_accepts_only_cup2006(self) -> None:
        matches = detect(HDD_FILES, HDD_DIRECTORIES, {"CUP2006"})
        self.assertEqual([profile.key for profile in matches], ["mmm_plus_hdd"])
        self.assertEqual(detect(HDD_FILES, HDD_DIRECTORIES, {"CUP28"}), ())
        self.assertEqual(detect(HDD_FILES, HDD_DIRECTORIES, {"CUP2001E"}), ())

    def test_the_runtime_rule_rejects_another_loader_family(self) -> None:
        self.assertEqual(detect(DVD_FILES, DVD_DIRECTORIES, {"CUP2006"}), ())

    def test_a_detailed_parcel_file_can_be_either_name(self) -> None:
        files = (DVD_FILES - {"0.1"}) | {"0.2"}
        self.assertEqual(len(detect(files, DVD_DIRECTORIES, {"CUP28"})), 1)

    def test_the_detailed_parcel_file_is_required(self) -> None:
        files = DVD_FILES - {"0.1"}
        self.assertEqual(detect(files, DVD_DIRECTORIES, {"CUP28"}), ())
        missing = next(profile for profile in PROFILES
                       if profile.key == "mmm_dvd").missing(files, DVD_DIRECTORIES)
        self.assertIn("0.1 or 0.2", missing)

    def test_the_search_index_directory_is_required(self) -> None:
        self.assertEqual(detect(DVD_FILES, frozenset(), {"CUP28"}), ())
        missing = next(profile for profile in PROFILES
                       if profile.key == "mmm_dvd").missing(DVD_FILES, frozenset())
        self.assertEqual(missing, ("IDX",))

    def test_a_complete_mix_matches_both_profiles(self) -> None:
        files = DVD_FILES | HDD_FILES
        directories = DVD_DIRECTORIES | HDD_DIRECTORIES
        matches = detect(files, directories, {"CUP28", "CUP2006"})
        self.assertEqual(
            sorted(profile.key for profile in matches), ["mmm_dvd", "mmm_plus_hdd"]
        )

    def test_loader_families_are_compared_without_case(self) -> None:
        self.assertEqual(len(detect(DVD_FILES, DVD_DIRECTORIES, {"cup28"})), 1)

    def test_targets_and_model_names(self) -> None:
        self.assertEqual(model_name("CUP28"), "CU-P28")
        self.assertEqual(model_name("CUP2001E"), "CU-P2001E")
        self.assertEqual(model_name("CUP2006"), "CU-P2006")
        self.assertEqual(model_name("UNKNOWN"), "UNKNOWN")
        self.assertEqual(targets(["CUP2001E", "CUP28"]), ("CU-P2001E", "CU-P28"))


if __name__ == "__main__":
    unittest.main()
