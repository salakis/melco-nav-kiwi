# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Read independently assembled route frames from synthetic runtime DVDs."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

import _fixtures
import _route

from melco_nav_kiwi.cli import main
from melco_nav_kiwi.common.errors import MediaFormatError, UnsupportedMedia, UnsupportedRecord
from melco_nav_kiwi.route_readback import read_route_frame, walk


KEY = (1, 0)


class RouteReadbackTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)

    def image(self, *, count=1, bounds=(-3500000, 690000, -3400000, 710000)):
        path = self.work / "runtime.iso"
        frame = _route.graph(nodes=3, ordinal=KEY[1])
        return _fixtures.dvd_image(str(path), overrides={
            "REGION.KWI": _route.route_file(count, frame, bounds=bounds),
        })

    def test_walk_reads_costs_from_the_image(self):
        key, frame = read_route_frame(self.image())
        self.assertEqual(key, KEY)
        self.assertEqual(frame.costs[0].length, 250)
        self.assertEqual(walk(frame, 0, 2), {
            "from": 0, "to": 2, "metres": 502, "ids": [1000, 1002], "nodes": [0, 1, 2],
        })

    def test_cli_reports_the_requested_walk(self):
        output = StringIO()
        with redirect_stdout(output):
            result = main(["read-route-frame", self.image(), "--region", "1", "0",
                           "--walk", "0", "2"])
        self.assertEqual(result, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["walk"]["ids"], [1000, 1002])
        self.assertNotIn("routes", report)

    def test_a_region_above_level_one_is_refused(self):
        with self.assertRaisesRegex(UnsupportedRecord, "reads a level-1 region"):
            read_route_frame(self.image(), (2, 0))

    def test_a_frame_outside_its_rows_bounds_is_refused(self):
        with self.assertRaisesRegex(MediaFormatError, "outside the bounds"):
            read_route_frame(self.image(bounds=(100, 100, 200, 200)))

    def test_media_that_is_not_a_runtime_dvd_is_refused(self):
        path = self.work / "install.iso"
        _fixtures.hdd_image(str(path))
        with self.assertRaisesRegex(UnsupportedMedia, "mmm_plus_hdd"):
            read_route_frame(str(path))

    def test_a_table_with_two_owner_candidates_needs_a_key(self):
        path = self.image(count=2)
        with self.assertRaisesRegex(UnsupportedRecord, "2 owning regions"):
            read_route_frame(path)
        self.assertEqual(read_route_frame(path, KEY)[0], KEY)
