# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the loader catalog reader."""

from __future__ import annotations

import unittest

import _media

from melco_nav_kiwi.common import MediaFormatError, read_loader_catalog
from melco_nav_kiwi.common.loading import loader_family


def reader_for(data: bytes):
    limits = []

    def read_at(offset: int, size: int) -> bytes:
        limits.append(offset + size)
        return data[offset:offset + size]

    return read_at, limits


class LoaderCatalogTest(unittest.TestCase):
    def test_reads_names_versions_and_families(self) -> None:
        data = _media.loader_file([
            ("MELCO", [("CU-P28.ROM", "1.02"), ("CU-P2001E.ROM", "2.11")]),
        ])
        read_at, _limits = reader_for(data)
        catalog = read_loader_catalog(read_at)
        self.assertEqual(len(catalog.systems), 1)
        self.assertEqual(catalog.systems[0].manufacturer, "MELCO")
        self.assertEqual(
            [module.name for module in catalog.modules],
            ["CU-P28.ROM", "CU-P2001E.ROM"],
        )
        self.assertEqual(
            [module.version for module in catalog.modules], ["1.02", "2.11"]
        )
        self.assertEqual(catalog.families, ("CUP2001E", "CUP28"))

    def test_reads_several_systems(self) -> None:
        data = _media.loader_file([
            ("MELCO", [("CU-P28.ROM", "1.02")]),
            ("HARNESS", [("CU-P2006.ROM", "0.90")]),
        ])
        read_at, _limits = reader_for(data)
        catalog = read_loader_catalog(read_at)
        self.assertEqual(len(catalog.systems), 2)
        self.assertEqual(
            [module.family for module in catalog.modules], ["CUP28", "CUP2006"]
        )

    def test_reads_no_more_than_the_catalog(self) -> None:
        data = _media.loader_file([
            ("MELCO", [("CU-P28.ROM", "1.02"), ("CU-P2001E.ROM", "2.11")]),
        ])
        read_at, limits = reader_for(data)
        catalog = read_loader_catalog(read_at)
        self.assertEqual(catalog.length, len(data))
        self.assertEqual(max(limits), len(data))

    def test_rejects_a_truncated_catalog(self) -> None:
        data = _media.loader_file([("MELCO", [("CU-P28.ROM", "1.02")])])
        read_at, _limits = reader_for(data[:-8])
        with self.assertRaises(MediaFormatError):
            read_loader_catalog(read_at)

    def test_rejects_an_empty_catalog(self) -> None:
        read_at, _limits = reader_for(b"\x00\x00\x00\x00")
        with self.assertRaises(MediaFormatError):
            read_loader_catalog(read_at)


class FamilyTest(unittest.TestCase):
    def test_normalises_the_loader_family(self) -> None:
        self.assertEqual(loader_family("CU-P28.ROM"), "CUP28")
        self.assertEqual(loader_family("cu p28"), "CUP28")
        self.assertEqual(loader_family("CU-P28/1.00"), "CUP28")
        self.assertEqual(loader_family("  CU-P2001E  "), "CUP2001E")
        self.assertEqual(loader_family("CU-P2006"), "CUP2006")
        self.assertEqual(loader_family(""), "")


if __name__ == "__main__":
    unittest.main()
