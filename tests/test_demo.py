# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the synthetic parcel demo."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import (
    decode_parcel,
    junction_rings,
    junctions,
    reference_mismatches,
)
from melco_nav_kiwi.demo import (
    EDITED_PARCEL,
    EDITED_VIEW,
    JUNCTION,
    ORIGINAL_PARCEL,
    ORIGINAL_VIEW,
    SOUTH_EAST_END,
    run_demo,
)

SVG = "{http://www.w3.org/2000/svg}"


def run(*arguments: str):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(arguments))
    return status, out.getvalue(), err.getvalue()


class DemoCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def test_writes_both_parcels_and_both_views(self) -> None:
        status, out, err = run("demo", "--out", self.directory)
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        for name in (ORIGINAL_PARCEL, EDITED_PARCEL, ORIGINAL_VIEW, EDITED_VIEW):
            path = os.path.join(self.directory, name)
            self.assertTrue(os.path.exists(path), name)
            self.assertGreater(os.path.getsize(path), 0)
        self.assertIn("byte-exact", out)
        self.assertIn(ORIGINAL_VIEW, out)

    def test_creates_a_missing_directory(self) -> None:
        target = os.path.join(self.directory, "nested", "demo")
        status, _out, _err = run("demo", "--out", target)
        self.assertEqual(status, 0)
        self.assertTrue(os.path.exists(os.path.join(target, EDITED_PARCEL)))

    def test_runs_are_byte_identical(self) -> None:
        first = os.path.join(self.directory, "first")
        second = os.path.join(self.directory, "second")
        run_demo(first)
        run_demo(second)
        for name in (ORIGINAL_PARCEL, EDITED_PARCEL, ORIGINAL_VIEW, EDITED_VIEW):
            with open(os.path.join(first, name), "rb") as handle:
                one = handle.read()
            with open(os.path.join(second, name), "rb") as handle:
                two = handle.read()
            self.assertEqual(one, two, name)

    def test_the_written_parcels_decode_again(self) -> None:
        run_demo(self.directory)
        with open(os.path.join(self.directory, ORIGINAL_PARCEL), "rb") as handle:
            original = decode_parcel(handle.read())
        with open(os.path.join(self.directory, EDITED_PARCEL), "rb") as handle:
            edited = decode_parcel(handle.read())
        self.assertEqual(len(original.links()), 3)
        self.assertEqual(len(edited.links()), 4)
        self.assertEqual(len(junctions(original)[0].arms), 3)
        self.assertEqual(len(junctions(edited)[0].arms), 4)

    def test_the_written_rings_visit_every_arm_once(self) -> None:
        run_demo(self.directory)
        for name, arms in ((ORIGINAL_PARCEL, 3), (EDITED_PARCEL, 4)):
            with open(os.path.join(self.directory, name), "rb") as handle:
                parcel = decode_parcel(handle.read())
            rings = junction_rings(parcel)
            self.assertEqual([len(ring) for ring in rings], [arms], name)
            self.assertEqual(set(rings[0]), set(junctions(parcel)[0].arms), name)

    def test_the_demo_reports_the_ring(self) -> None:
        status, out, _err = run("demo", "--out", self.directory)
        self.assertEqual(status, 0)
        self.assertIn("ring R1 -> R2 -> R3 -> R1", out)
        self.assertIn("ring R1 -> R2 -> R3 -> R4 -> R1", out)

    def test_the_added_road_keeps_its_geometry_and_connection(self) -> None:
        run_demo(self.directory)
        with open(os.path.join(self.directory, EDITED_PARCEL), "rb") as handle:
            edited = decode_parcel(handle.read())
        self.assertEqual(reference_mismatches(edited), ())
        added = edited.display_classes[0][-1]
        start, end = added.nodes[0], added.nodes[-1]
        self.assertEqual((start.x, start.y), JUNCTION)
        self.assertEqual((end.x, end.y), SOUTH_EAST_END)
        self.assertEqual(start.kind, "start")
        self.assertEqual(end.kind, "end")
        self.assertIsNotNone(start.reference)
        class_index, link_index, node_index = start.reference
        target = edited.display_classes[class_index][link_index].nodes[node_index]
        self.assertEqual((target.x, target.y), (start.x, start.y))
        self.assertEqual(target.kind, "end")
        polyline = added.polyline()
        self.assertEqual(polyline[0], JUNCTION)
        self.assertEqual(polyline[-1], SOUTH_EAST_END)
        self.assertGreater(len(polyline), 2)

    def test_both_views_share_scale_and_bounds(self) -> None:
        run_demo(self.directory)
        views = []
        for name in (ORIGINAL_VIEW, EDITED_VIEW):
            root = ElementTree.parse(os.path.join(self.directory, name)).getroot()
            views.append(root)
            self.assertEqual(root.get("viewBox"), "0 0 640 640")
        self.assertEqual(views[0].get("data-scale"), views[1].get("data-scale"))
        self.assertEqual(views[0].get("data-bounds"), views[1].get("data-bounds"))
        self.assertEqual(views[0].get("data-bounds"), "0,0,1024,1024")
        counts = [len(root.findall(SVG + "polyline")) for root in views]
        self.assertEqual(counts, [3, 4])

    def test_views_carry_only_generated_labels(self) -> None:
        run_demo(self.directory)
        root = ElementTree.parse(os.path.join(self.directory, EDITED_VIEW)).getroot()
        labels = [element.text for element in root.iter(SVG + "text")]
        self.assertIn("R1", labels)
        self.assertIn("R4", labels)
        self.assertIn("J1", labels)
        for label in labels:
            self.assertNotIn("/Users/", label or "")
            self.assertNotIn("\\", label or "")

    def test_a_missing_out_argument_is_a_usage_error(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                cli.main(["demo"])
        self.assertEqual(caught.exception.code, 2)

    def test_a_path_that_is_not_a_directory_reports_an_error(self) -> None:
        blocked = os.path.join(self.directory, "blocked")
        with open(blocked, "wb") as handle:
            handle.write(b"x")
        status, out, err = run("demo", "--out", os.path.join(blocked, "child"))
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("blocked", err)


if __name__ == "__main__":
    unittest.main()
