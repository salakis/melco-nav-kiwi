# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the command line interface."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

import _fixtures
import _media

from melco_nav_kiwi import cli


def run(*arguments: str):
    """Run the CLI and capture its streams and exit status."""
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(arguments))
    return status, out.getvalue(), err.getvalue()


class InspectCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def test_text_output_names_both_profiles(self) -> None:
        dvd = _fixtures.dvd_image(self.path("first.iso"))
        hdd = _fixtures.hdd_image(self.path("second.iso"), current=2, count=2)
        status, out, err = run("inspect", dvd, hdd)
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        self.assertIn("mmm_dvd", out)
        self.assertIn("mmm_plus_hdd", out)
        self.assertIn("install disc: 2 of 2", out)
        self.assertIn("CU-P2006", out)
        self.assertIn("KIWI-DVD-1", out)

    def test_json_is_one_array_in_argument_order(self) -> None:
        hdd = _fixtures.hdd_image(self.path("second.iso"), current=2, count=2)
        dvd = _fixtures.dvd_image(self.path("first.iso"))
        status, out, err = run("inspect", "--json", hdd, dvd)
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        reports = json.loads(out)
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0]["image"], hdd)
        self.assertEqual(reports[0]["profile"], "mmm_plus_hdd")
        self.assertEqual(reports[1]["image"], dvd)
        self.assertEqual(reports[1]["profile"], "mmm_dvd")

    def test_a_failed_image_does_not_stop_the_others(self) -> None:
        dvd = _fixtures.dvd_image(self.path("first.iso"))
        broken = self.path("broken.iso")
        with open(broken, "wb") as handle:
            handle.write(b"\0" * (64 * _media.SECTOR))
        status, out, err = run("inspect", broken, dvd)
        self.assertEqual(status, 1)
        self.assertIn("mmm_dvd", out)
        self.assertIn(broken, err)

    def test_json_reports_the_error_and_the_result(self) -> None:
        dvd = _fixtures.dvd_image(self.path("first.iso"))
        status, out, err = run("inspect", "--json", self.path("absent.iso"), dvd)
        self.assertEqual(status, 1)
        self.assertIn("absent.iso", err)
        reports = json.loads(out)
        self.assertEqual(reports[0]["status"], "error")
        self.assertIn("absent.iso", reports[0]["error"])
        self.assertEqual(reports[1]["status"], "ok")

    def test_a_damaged_file_entry_is_reported_before_the_next_image(self) -> None:
        good = _fixtures.dvd_image(self.path("good.iso"))
        damaged = _fixtures.dvd_image(self.path("damaged.iso"),
                                      partial_allocation=True)
        status, out, err = run("inspect", damaged, good)
        self.assertEqual(status, 1)
        self.assertIn(damaged, err)
        self.assertIn("allocation descriptors", err)
        self.assertIn("mmm_dvd", out)
        self.assertIn(good, out)

        status, out, err = run("inspect", "--json", damaged, good)
        self.assertEqual(status, 1)
        reports = json.loads(out)
        self.assertEqual([report["status"] for report in reports],
                         ["error", "ok"])
        self.assertIn("allocation descriptors", reports[0]["error"])
        self.assertEqual(reports[1]["image"], good)

    def test_unrecognised_media_reports_the_layout(self) -> None:
        image = _fixtures.hdd_image(self.path("hdd.iso"), include_map=False,
                                    include_manifest=False)
        status, out, err = run("inspect", "--json", image)
        self.assertEqual(status, 1)
        report = json.loads(out)[0]
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["details"]["loader_families"], ["CUP2006"])
        self.assertIn("MAP", report["details"]["unmet_requirements"]["mmm_plus_hdd"])

        status, out, err = run("inspect", image)
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("loader families: CUP2006", err)
        self.assertIn("mmm_plus_hdd still needs", err)

    def test_the_version_flag_reports_the_package_version(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as caught:
                cli.main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("melco-nav-kiwi", out.getvalue())


if __name__ == "__main__":
    unittest.main()
