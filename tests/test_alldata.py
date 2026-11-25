# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the ALLDATA catalog reader."""

from __future__ import annotations

import unittest

import _media

from melco_nav_kiwi.common import MediaFormatError, read_catalog_header


def reader_for(data: bytes):
    limits = []

    def read_at(offset: int, size: int) -> bytes:
        limits.append((offset, size))
        return data[offset:offset + size]

    return read_at, limits


class CatalogHeaderTest(unittest.TestCase):
    def test_reads_the_identifying_fields(self) -> None:
        data = _media.alldata_catalog(
            "FORMAT VERSION KIWI01-22-00", "DATA VERSION 11/02/03/04",
            "SYNTHETIC_DVD_1", [("PARCEL.KWI", 3550), ("REGION.KWI", 5)],
        )
        read_at, _limits = reader_for(data)
        header = read_catalog_header(read_at)
        self.assertEqual(header.format, "KIWI01-22-00")
        self.assertEqual(header.data_version, "11/02/03/04")
        self.assertEqual(header.title, "SYNTHETIC_DVD_1")
        self.assertEqual(header.logical_block_size, 32)
        self.assertEqual(header.sector_size, 2048)

    def test_reads_the_management_table(self) -> None:
        data = _media.alldata_catalog(
            "FORMAT VERSION KIWI01-22-00", "DATA VERSION 11/02/03/04",
            "SYNTHETIC_DVD_1",
            [("PARCEL.KWI", 3550), ("REGION.KWI", 5), ("PARAM.KWI", 0)],
        )
        read_at, _limits = reader_for(data)
        header = read_catalog_header(read_at)
        self.assertEqual(
            [(item.name, item.blocks) for item in header.managed_files],
            [("PARCEL.KWI", 3550), ("REGION.KWI", 5), ("PARAM.KWI", 0)],
        )

    def test_reads_only_the_catalog(self) -> None:
        data = _media.alldata_catalog(
            "FORMAT VERSION KIWI01-22-00", "DATA VERSION 11/02/03/04", "TITLE"
        )
        read_at, limits = reader_for(data)
        read_catalog_header(read_at)
        self.assertEqual(limits, [(0, 4096)])

    def test_rejects_a_truncated_catalog(self) -> None:
        data = _media.alldata_catalog(
            "FORMAT VERSION KIWI01-22-00", "DATA VERSION 11/02/03/04", "TITLE"
        )[:-16]
        read_at, _limits = reader_for(data)
        with self.assertRaises(MediaFormatError):
            read_catalog_header(read_at)


if __name__ == "__main__":
    unittest.main()
