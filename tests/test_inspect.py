# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""End-to-end inspection of generated on-disk images."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest

import _fixtures
import _media

from melco_nav_kiwi.common import UnsupportedMedia
from melco_nav_kiwi.inspect import inspect_image


class GeneratedMediaTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def test_identifies_generated_dvd_media(self) -> None:
        image = _fixtures.dvd_image(self.path("generated-dvd.iso"))
        report = inspect_image(image)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["profile"], "mmm_dvd")
        self.assertEqual(report["loader"]["targets"], ["CU-P28"])
        self.assertEqual(report["filesystem"]["udf_revision"], "1.02")
        self.assertEqual(report["filesystem"]["labels"]["iso9660"], "KIWI-DVD-1")
        self.assertEqual(
            [catalog["name"] for catalog in report["catalogs"]], ["ALLDATA.KWI"]
        )
        self.assertEqual(report["catalogs"][0]["data_version"], "11/02/03/04")
        self.assertNotIn("install_disc", report)

    def test_identifies_the_second_dvd_loader_family(self) -> None:
        image = _fixtures.dvd_image(
            self.path("generated-2001e.iso"), modules=_fixtures.DVD_MODULE_2001E
        )
        report = inspect_image(image)
        self.assertEqual(report["profile"], "mmm_dvd")
        self.assertEqual(report["loader"]["targets"], ["CU-P2001E"])

    def test_identifies_generated_hdd_media(self) -> None:
        image = _fixtures.hdd_image(self.path("generated-hdd.iso"),
                                    current=2, count=2)
        report = inspect_image(image)
        self.assertEqual(report["profile"], "mmm_plus_hdd")
        self.assertEqual(report["loader"]["targets"], ["CU-P2006"])
        self.assertEqual(report["install_disc"]["current"], 2)
        self.assertEqual(report["install_disc"]["count"], 2)
        self.assertEqual(report["install_disc"]["fields"]["Version"], "CUP2006_1")

    def test_reports_the_first_install_disc(self) -> None:
        image = _fixtures.hdd_image(self.path("generated-hdd-1.iso"),
                                    current=1, count=2)
        report = inspect_image(image)
        self.assertEqual(report["install_disc"]["current"], 1)
        self.assertEqual(report["install_disc"]["count"], 2)

    def test_media_without_a_disc_label_still_matches(self) -> None:
        image = _fixtures.hdd_image(self.path("generated-hdd-label.iso"),
                                    include_label=False)
        report = inspect_image(image)
        self.assertEqual(report["profile"], "mmm_plus_hdd")
        self.assertNotIn("install_disc", report)

    def test_media_title_and_volume_label_do_not_identify_the_profile(self) -> None:
        image = _fixtures.dvd_image(
            self.path("other-title.iso"), title="ANYTHING_ELSE",
            volume_id="NOT-A-KIWI-LABEL",
        )
        report = inspect_image(image)
        self.assertEqual(report["profile"], "mmm_dvd")
        self.assertEqual(report["filesystem"]["labels"]["iso9660"],
                         "NOT-A-KIWI-LABEL")

    def test_versions_do_not_identify_the_profile(self) -> None:
        image = _fixtures.dvd_image(
            self.path("other-version.iso"),
            format_text="FORMAT VERSION KIWI01-99-99",
            data_version="DATA VERSION 99/98/97/96",
            modules=(("CU-P28.ROM", "9.99"),),
        )
        report = inspect_image(image)
        self.assertEqual(report["profile"], "mmm_dvd")
        self.assertEqual(report["catalogs"][0]["format"], "KIWI01-99-99")
        self.assertEqual(report["catalogs"][0]["data_version"], "99/98/97/96")
        self.assertEqual(
            report["loader"]["systems"][0]["modules"][0]["version"], "9.99"
        )

    def test_the_file_name_does_not_identify_the_profile(self) -> None:
        original = _fixtures.dvd_image(self.path("generated-dvd.iso"))
        renamed = self.path("no-hint.bin")
        shutil.copyfile(original, renamed)
        first = inspect_image(original)
        second = inspect_image(renamed)
        self.assertEqual(first["profile"], second["profile"])
        self.assertEqual(second["image"], renamed)

    def test_both_catalogs_are_reported(self) -> None:
        image = _fixtures.dvd_image(self.path("alternate.iso"),
                                    alternate_catalog=True)
        report = inspect_image(image)
        self.assertEqual(report["profile"], "mmm_dvd")
        self.assertEqual(
            [catalog["name"] for catalog in report["catalogs"]],
            ["ALLDATA.KWI", "ALLDATA.ME3"],
        )
        self.assertNotEqual(
            report["catalogs"][0]["data_version"],
            report["catalogs"][1]["data_version"],
        )

    def test_a_loader_family_alone_is_not_enough(self) -> None:
        image = _fixtures.hdd_image(
            self.path("no-map.iso"), include_map=False, include_manifest=False
        )
        with self.assertRaises(UnsupportedMedia) as caught:
            inspect_image(image)
        details = caught.exception.details
        self.assertEqual(details["loader_families"], ["CUP2006"])
        self.assertIn("MAP", details["unmet_requirements"]["mmm_plus_hdd"])

    def test_a_layout_alone_is_not_enough(self) -> None:
        image = _fixtures.dvd_image(
            self.path("wrong-loader.iso"), modules=_fixtures.HDD_MODULE
        )
        with self.assertRaises(UnsupportedMedia) as caught:
            inspect_image(image)
        self.assertEqual(caught.exception.details["loader_families"], ["CUP2006"])

    def test_media_without_a_loader_catalog_is_rejected(self) -> None:
        image = self.path("no-loader.iso")
        _media.build_image(image, files={"ALLDATA.KWI": b"\x00" * 4096})
        with self.assertRaises(UnsupportedMedia) as caught:
            inspect_image(image)
        self.assertIn("LOADING.KWI", str(caught.exception))

    def test_conflicting_signatures_are_reported(self) -> None:
        image = self.path("ambiguous.iso")
        _media.build_image(
            image,
            files={
                "ALLDATA.KWI": _media.alldata_catalog(
                    _fixtures.DVD_FORMAT, _fixtures.DVD_DATA_VERSION, "MIXED"
                ),
                "PARCEL.KWI": b"parcel",
                "PAR_MNG.ME": b"management",
                "REGION.KWI": b"region",
                "0.1": b"parcel detail",
                "P2006.SCE": b"TGT\tPARCEL.KWI\t700\n",
                "LOADING.KWI": _media.loader_file(
                    [("MELCO", [("CU-P28.ROM", "1.02"),
                                ("CU-P2006.ROM", "1.05")])]
                ),
            },
            directories={"IDX": {}, "MAP": {}},
        )
        with self.assertRaises(UnsupportedMedia) as caught:
            inspect_image(image)
        self.assertIn("several profiles", str(caught.exception))

    def test_a_missing_image_is_reported(self) -> None:
        with self.assertRaises(OSError):
            inspect_image(self.path("absent.iso"))


if __name__ == "__main__":
    unittest.main()
