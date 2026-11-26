# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
import tempfile
import unittest

import _fixtures
from melco_nav_kiwi import cli

def pack(fmt, *values):
    return struct.pack(">" + fmt, *values)

def angles(*values):
    return b"".join((abs(a) | (0x800000 if a < 0 else 0)).to_bytes(3, "big")
                    for a in values)

def address(n):
    return ((n // 2048) << 8) | ((n % 2048) // 32)

def frame(ordinal, border=None, *, access=0xC000, foreign_node=1, upper_node=0, lower_slot=1):
    upper_links = b""
    if border is None:
        links = pack("6H", 1, 0, 0x1E00, 0, 0, 0x3E00)
        records = pack("IHIH", 0, 0, 3, 0)
        costs = ((11, 0, 0xC000, 0),)
        coords = ()
        upper = b""
    else:
        other = 1 - ordinal
        if ordinal == 0:
            rows = (1, 0, 0x3E00, ordinal, foreign_node, 1, 0x1E00, other)
            costs = ((10, 0, 0xC000, 1), (11, 0, access, 0))
        else:
            rows = (1, 1, 0x1E00, ordinal, foreign_node, 0, 0x3E00, other)
            costs = ((10, 0, 0xC000, 0), (11, 0, 0xC000, 0))
        links = pack("9H", *rows, 0) + pack("3H", 0, ordinal, 0x1E00 | (0x2000 if ordinal else 0))
        records = pack("IHIH", 0x0A200000, 0, 9, 0)
        coords = (2048 << 12, (2048 + (512 if ordinal else -512)) << 12)
        upper = pack("5H", 1, 0, 0x0C00 if ordinal == 0 else 0x0800,
                     upper_node, 0 if ordinal == 0 else 0xFFFF)
        if ordinal == 0:
            upper_links = pack("H", 0xFFF0 | lower_slot)
    coordinates = b""
    if coords:
        coordinates = (pack("H", 9) + angles(400, 400) + pack("BB4H", 1, 1, 9, 3, 12, 4)
                       + angles(400, 200) + pack("II", *coords))
    links_total = 2 if border is None else 3
    data = [pack("9H", 9, 2, links_total, 1, 2, int(border is not None), links_total, 0, 0)
            + records, links, pack("3H", 3, 0, len(costs)) +
            b"".join(pack("I5H", n, d, 0, a, 40, node) for n, d, a, node in costs),
            upper, upper_links, b"", b"", coordinates] + [b""] * 6
    head, payload = pack("4H", 47, ordinal, 0, 0), b""
    for subframe in data:
        head += pack("IH", (94 + len(payload)) // 2 if subframe else 0xFFFFFFFF, len(subframe) // 2)
        payload += subframe
    out = head + b"\x00\x00" + payload
    return out.ljust((len(out) + 31) // 32 * 32, b"\x00")

def target():
    pieces = [frame(0), frame(0, 0), frame(1, 1)]
    at = 224
    header = (pack("HBBIIH", 52, 0, 0, 4, address(128), 3) + bytes(12)
              + pack("I", 0xFFFFFFFF) + bytes(16) + pack("BBH", 3, 0, 9))
    header += pack("9H", 0x8000, 1, 12, 0, 0, 0, 0, 0, 0)
    header += pack("9H", 0x0895, 1, 12, 3, 3, 7, 1, 2, 0)
    header += pack("9H", 0x0495, 2, 12, 3, 3, 7, 1, 2, 0)
    header = header.ljust(128, b"\x00")
    header += bytes(12) + pack("3HIH", 0xFFFF, 0, 1, 0xFFFFFFFF, 0)
    for i, ((w, e), piece) in enumerate(zip(((200, 600), (200, 400), (400, 600)), pieces)):
        header += angles(600, 200, w, e)
        header += pack("3HIH", 0, 0 if not i else 0xFFFF, 2 if not i else 0,
                       address(at), len(piece) // 32)
        at += len(piece)
    assert len(header) == 224
    return header + b"".join(pieces)


class RouteValidationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.discs = [self.root / f"disc{i}.iso" for i in (1, 2)]
        payload = target()
        definition = [("REGION.KWI", "REGION.KWI",
                       [("REGION.000", payload[:260]), ("REGION.001", payload[260:])])]
        for i, disc in enumerate(self.discs):
            _fixtures.install_image(disc, targets=definition, carried=[f"REGION.00{i}"], current=i + 1)

    def validate(self, candidate=None):
        stdout, stderr = StringIO(), StringIO()
        args = ["validate-route-region", *map(str, self.discs), "--region", "1", "0"]
        if candidate is not None:
            path = self.root / "candidate.kwi"
            path.write_bytes(candidate)
            args += ["--candidate", str(path)]
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = cli.main(args)
        payload = stdout.getvalue()
        return status, json.loads(payload) if payload else None, stderr.getvalue()

    def test_shared_coordinate_and_peer_cost_succeed_without_literal_reciprocity(self):
        status, report, _ = self.validate()
        self.assertEqual(status, 0)
        self.assertEqual(report["boundary_links_checked"], 2)
        self.assertEqual(report["upper_nodes_checked"], 1)
        self.assertEqual(report["upper_links_checked"], 1)
        self.assertEqual(report["ancestor_regions"], [[2, 0]])

    def test_reports_direction_change_and_retained_inbound_break(self):
        status, report, _ = self.validate(frame(0, 0, access=0x4000, foreign_node=7))
        self.assertEqual(status, 1)
        self.assertIn("boundary_destination", [issue["kind"] for issue in report["issues"]])
        status, report, _ = self.validate(frame(0, 0, access=0x4000))
        self.assertEqual(status, 1)
        self.assertIn("boundary_access", [issue["kind"] for issue in report["issues"]])
        status, report, _ = self.validate(frame(0))
        self.assertEqual(status, 1)
        self.assertEqual(report["issues"][0]["region"], [1, 1])

    def test_rejects_bad_ancestor_and_short_candidate(self):
        status, report, _ = self.validate(frame(0, 0, upper_node=7))
        self.assertEqual(status, 1)
        self.assertEqual(report["issues"][0]["kind"], "upper_node")
        status, report, _ = self.validate(frame(0, 0, lower_slot=0))
        self.assertEqual(status, 1)
        self.assertEqual(report["issues"][0]["kind"], "upper_link_span")
        status, report, stderr = self.validate(b"\0")
        self.assertEqual(status, 1)
        self.assertIsNone(report)
        self.assertIn("truncated route distribution header", stderr)
