# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Tests for the UDF 1.02 bridge reader."""

from __future__ import annotations

import os
import struct
import tempfile
import unittest

import _fixtures
import _media

from melco_nav_kiwi.common import DiscImage, MediaFormatError


class BridgeReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def path(self, name: str) -> str:
        return os.path.join(self.directory, name)

    def test_lists_the_root_files_and_directories(self) -> None:
        image = _fixtures.dvd_image(self.path("generated.iso"))
        with DiscImage(image) as media:
            self.assertIn("ALLDATA.KWI", media.names())
            self.assertIn("LOADING.KWI", media.names())
            self.assertIn("IDX", media.directory_names())
            self.assertTrue(media.has_file("alldata.kwi"))
            self.assertFalse(media.has_directory("ALLDATA.KWI"))

    def test_reads_the_volume_metadata(self) -> None:
        image = _fixtures.dvd_image(self.path("generated.iso"),
                                    volume_id="KIWI-DVD-1")
        with DiscImage(image) as media:
            self.assertEqual(media.udf_revision, "1.02")
            self.assertEqual(media.labels["iso9660"], "KIWI-DVD-1")
            self.assertEqual(media.labels["joliet"], "KIWI-DVD-1")
            self.assertEqual(media.labels["udf"], "KIWI-DVD-1")
            self.assertEqual(media.partition["start_block"],
                             _media.PARTITION_START)
            self.assertEqual(media.partition["block_size"], _media.SECTOR)

    def test_reads_file_contents(self) -> None:
        image = _fixtures.dvd_image(self.path("generated.iso"))
        with DiscImage(image) as media:
            self.assertEqual(media.read_file("REGION.KWI"), b"region" * 100)

    def test_reads_a_bounded_range_across_allocation_extents(self) -> None:
        data = bytes(range(256)) * 40
        image = _fixtures.dvd_image(
            self.path("generated.iso"),
            extents={"0.1": [1013, 2039, len(data) - 1013 - 2039]},
        )
        with DiscImage(image) as media:
            self.assertEqual(media.read_file("0.1"), data)
            # The range starts in the first extent, crosses the second
            # extent boundary and ends inside the third extent.
            self.assertEqual(media.read_file("0.1", 900, 3600), data[900:4500])
            self.assertEqual(media.read_file("0.1", 1013, 2039),
                             data[1013:3052])

    def test_reads_a_range_that_ends_past_the_declared_size(self) -> None:
        image = _fixtures.dvd_image(self.path("generated.iso"))
        with DiscImage(image) as media:
            data = media.read_file("REGION.KWI", 10, 10_000)
            self.assertEqual(data, (b"region" * 100)[10:])

    def test_reads_an_extended_file_entry(self) -> None:
        image = _media.build_image(
            self.path("extended.iso"),
            files={"EXTENDED.KWI": b"extended" * 300},
            extended_entries=True,
        )
        with DiscImage(image) as media:
            self.assertEqual(media.read_file("EXTENDED.KWI"), b"extended" * 300)

    def test_offset_past_the_end_returns_no_bytes(self) -> None:
        image = _fixtures.dvd_image(self.path("generated.iso"))
        with DiscImage(image) as media:
            self.assertEqual(media.read_file("REGION.KWI", 10_000), b"")

    def test_rejects_an_image_without_a_udf_anchor(self) -> None:
        path = self.path("not-a-disc.iso")
        with open(path, "wb") as handle:
            handle.write(b"\0" * (300 * _media.SECTOR))
        with self.assertRaises(MediaFormatError):
            DiscImage(path)

    def test_rejects_a_corrupt_descriptor(self) -> None:
        image = _fixtures.dvd_image(self.path("generated.iso"))
        with open(image, "r+b") as handle:
            # Break the anchor body without touching its tag.
            handle.seek(_media.ANCHOR_SECTOR * _media.SECTOR + 300)
            handle.write(b"\x00\x01")
        with self.assertRaises(MediaFormatError):
            DiscImage(image)

    def test_rejects_a_partial_allocation_descriptor(self) -> None:
        image = _media.build_image(
            self.path("partial.iso"),
            files={"PARTIAL.KWI": b"partial" * 200},
            partial_allocation=True,
        )
        with DiscImage(image) as media:
            with self.assertRaises(MediaFormatError) as caught:
                media.read_file("PARTIAL.KWI")
        self.assertIn("allocation descriptors", str(caught.exception))

    def test_rejects_a_truncated_file(self) -> None:
        image = _media.build_image(
            self.path("truncated.iso"),
            files={"LARGE.KWI": b"x" * 6 * _media.SECTOR},
        )
        os.truncate(image, os.path.getsize(image) - 2 * _media.SECTOR)
        with DiscImage(image) as media:
            with self.assertRaises(MediaFormatError):
                media.read_file("LARGE.KWI")


class DescriptorTagTest(unittest.TestCase):
    def test_generated_tags_are_self_consistent(self) -> None:
        descriptor = _media.udf_anchor()
        self.assertEqual(descriptor[4], (sum(descriptor[:16]) - descriptor[4]) % 256)
        crc_length = struct.unpack_from("<H", descriptor, 10)[0]
        self.assertEqual(
            struct.unpack_from("<H", descriptor, 8)[0],
            _media.crc16(descriptor[16:16 + crc_length]),
        )


if __name__ == "__main__":
    unittest.main()
