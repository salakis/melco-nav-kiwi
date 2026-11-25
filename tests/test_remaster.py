# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""The authoring checks use a generated install disc."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zlib

import _fixtures
import _media

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import DiscImage, MediaFormatError
from melco_nav_kiwi.common.errors import UnsupportedMedia
from melco_nav_kiwi.extract import extract_range
from melco_nav_kiwi.remaster import HDIUTIL, remaster_image


class RemasterTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.source = self.work / "source.iso"
        self.output = self.work / "copy.iso"
        self.name = "REGION.KWI"
        self.volumes = [("REGION.%03d" % i, bytes((i,)) * 512) for i in range(20)]
        _fixtures.install_image(
            self.source,
            targets=[(self.name, self.name, self.volumes)],
            carried=[name for name, _ in self.volumes],
            volume_id="KIWI_TEST_1",
        )

    def test_an_existing_output_is_preserved(self):
        self.output.write_bytes(b"kept")
        with self.assertRaises(FileExistsError):
            remaster_image(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), b"kept")

    def test_the_source_cannot_be_the_destination(self):
        before = self.source.read_bytes()
        with self.assertRaises(FileExistsError):
            remaster_image(self.source, self.source)
        self.assertEqual(self.source.read_bytes(), before)

    def test_runtime_dvd_is_outside_the_authoring_profile(self):
        dvd = self.work / "dvd.iso"
        _fixtures.dvd_image(dvd)
        with patch("melco_nav_kiwi.remaster.os.path.isfile", return_value=True):
            with self.assertRaisesRegex(UnsupportedMedia, "requires mmm_plus_hdd"):
                remaster_image(dvd, self.output)
        self.assertFalse(self.output.exists())

    def test_a_backend_that_changes_bytes_cannot_publish(self):
        def change_one_volume(_tree, path, _labels):
            name = self.volumes[0][0]
            _fixtures.install_image(
                path,
                targets=[(self.name, self.name, self.volumes)],
                carried=[item for item, _ in self.volumes],
                damaged={name: b"changed"},
                volume_id="KIWI_TEST_1",
            )

        with patch("melco_nav_kiwi.remaster.os.path.isfile", return_value=True):
            with patch("melco_nav_kiwi.remaster._author", side_effect=change_one_volume):
                with self.assertRaisesRegex(MediaFormatError, "MAP/REGION.000 differs"):
                    remaster_image(self.source, self.output)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(shutil.which(HDIUTIL), "macOS hdiutil is unavailable")
    def test_hybrid_disc_preserves_labels_catalog_and_extract(self):
        with redirect_stdout(StringIO()) as report:
            status = cli.main(["remaster", str(self.source), "--out", str(self.output)])
        self.assertEqual(status, 0)
        self.assertIn("verified 24 files", report.getvalue())
        with DiscImage(self.source) as source, DiscImage(self.output) as output:
            self.assertEqual(source.labels, output.labels)
            self.assertEqual(len(output.members("MAP")), 20)
        expected = self.volumes[-2][1][-4:] + self.volumes[-1][1][:4]
        extracted = self.work / "range"
        extract_range(self.output, self.name, 19 * 512 - 4, 8, extracted)
        self.assertEqual(extracted.read_bytes(), expected)

    @unittest.skipUnless(shutil.which(HDIUTIL), "macOS hdiutil is unavailable")
    def test_replacement_can_grow_an_authored_file(self):
        name = "REGION.019"
        payload = bytes(range(256)) * 16
        volumes = [*self.volumes[:-1], (name, payload)]
        manifest = _media.install_manifest([(self.name, self.name, volumes)])
        replacements = {"P2006.SCE": manifest, "MAP/" + name: zlib.compress(payload)}
        self.assertEqual(remaster_image(self.source, self.output, replacements=replacements), 24)
        with DiscImage(self.source) as source, DiscImage(self.output) as output:
            self.assertNotEqual(source.read_member("MAP", name),
                                output.read_member("MAP", name))
            self.assertEqual(output.read_file("P2006.SCE"), manifest)
        result = self.work / "replacement"
        extract_range(self.output, self.name, 19 * 512, len(payload), result)
        self.assertEqual(result.read_bytes(), payload)
