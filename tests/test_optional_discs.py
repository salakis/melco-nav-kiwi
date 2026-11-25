# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Optional checks against privately supplied disc images.

Set ``MELCO_NAV_KIWI_IMAGES`` to a list of image paths separated by the
platform path separator to run these.  Without it the checks skip, so
the offline suite stays reproducible from generated media alone.
"""

from __future__ import annotations

import os
import unittest

from melco_nav_kiwi.common import MediaError
from melco_nav_kiwi.inspect import inspect_image

IMAGE_LIST = os.environ.get("MELCO_NAV_KIWI_IMAGES", "")
IMAGES = [path for path in IMAGE_LIST.split(os.pathsep) if path]


@unittest.skipUnless(IMAGES, "set MELCO_NAV_KIWI_IMAGES to local disc images")
class LocalDiscTest(unittest.TestCase):
    def test_every_supplied_image_is_identified(self) -> None:
        for path in IMAGES:
            with self.subTest(image=os.path.basename(path)):
                try:
                    report = inspect_image(path)
                except MediaError as error:
                    self.fail("%s: %s" % (os.path.basename(path), error))
                self.assertEqual(report["status"], "ok")
                self.assertIn(report["profile"], ("mmm_dvd", "mmm_plus_hdd"))
                self.assertEqual(report["filesystem"]["udf_revision"], "1.02")
                self.assertTrue(report["catalogs"])
                for catalog in report["catalogs"]:
                    self.assertTrue(catalog["format"].startswith("KIWI"))
                if report["profile"] == "mmm_plus_hdd":
                    self.assertIn("install_disc", report)
                    self.assertLessEqual(
                        report["install_disc"]["current"],
                        report["install_disc"]["count"],
                    )


if __name__ == "__main__":
    unittest.main()
