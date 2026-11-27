# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Allocation of new sectors for a grown runtime DVD map file.

Every image here is generated.  The fixtures put one map file at the end of
its last sector with a short padding and one file right behind it, which is
the shape a growth past the last allocated sector has to handle.
"""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
import tempfile
import unittest

import _fixtures
import _media
from test_display_map import network
from test_dvd_display import SLOT, SECTOR, _slot

from melco_nav_kiwi import cli
from melco_nav_kiwi.common import DiscImage, UnsupportedMedia, UnsupportedRecord
from melco_nav_kiwi.common.allocation import (
    Geometry, MapEntry, Run, allocation_map, free_runs, plan_growth, sector_owners,
)
from melco_nav_kiwi.common.geometry import chain_shapes, road_chains, road_classes
from melco_nav_kiwi.common.iso9660 import (
    catalog_path_records, retarget_record, volume_descriptors, volume_space_size,
)
from melco_nav_kiwi.common.udf import (
    TAG_FILE_ENTRY, check_descriptor, refresh_descriptor, write_extents,
)
from melco_nav_kiwi.dvd_display import build_display_dvd

INDEX = "PAR_MNG.ME"
TARGET = "0.1"
OWNER = "IDX/INDEXDAT.KWI"
OWNER_BYTES = b"index" * 100


def _target_bytes(padding: int = 32) -> bytes:
    """Return a map file whose last sector keeps the given padding."""
    slots = _slot(0, 1000) + _slot(1 / 24, 2000)
    return slots + bytes((SECTOR - padding - len(slots) % SECTOR) % SECTOR)


def _entries(rows) -> tuple:
    """Build map entries from ``(path, block, length, extents, is_directory)``."""
    return tuple(MapEntry(tuple(path), block, length, tuple(map(tuple, extents)), is_directory)
                 for path, block, length, extents, is_directory in rows)


def _chain_words(payload: bytes) -> dict:
    """Return each display chain's node words by ``(class, chain, node)``."""
    _, classes, _ = road_classes(payload)
    words = {}
    for display_class, block in enumerate(classes):
        if block is None:
            continue
        for index, (chain, end) in enumerate(road_chains(payload, block)):
            header = 2 * (struct.unpack_from(">H", payload, chain + 2)[0] & 0xFF)
            nodes = struct.unpack_from(">H", payload, chain + 4)[0] & 0x7FF
            _, shapes_end = chain_shapes(payload, chain, end, header_bytes=header)
            for node in range(nodes):
                words[display_class, index, node] = struct.unpack_from(
                    ">I", payload, shapes_end + 10 * node)[0]
    return words


class AllocationUnitTest(unittest.TestCase):
    """The planner works on plain data, so its refusals need no image."""

    def test_free_runs_report_the_gaps_between_claims(self):
        self.assertEqual([(run.first, run.blocks) for run in free_runs({1, 2, 5}, 8)],
                         [(0, 1), (3, 2), (6, 2)])
        self.assertEqual(free_runs(set(), 0), ())
        self.assertEqual(free_runs({0, 1}, 2), ())
        self.assertEqual(Run(6, 2).bytes, 4096)
        self.assertEqual(Run(6, 2).end, 8)

    def test_a_shared_block_is_refused(self):
        entries = _entries([
            (("a",), 4, 2048, [(2048, 10)], False),
            (("b",), 5, 2048, [(2048, 10)], False),
        ])
        with self.assertRaisesRegex(UnsupportedMedia, "shares block 10"):
            sector_owners(entries)

    def test_a_file_entry_block_that_owns_the_next_sector_is_refused(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("a",), 4, 4096, [(4096, 10)], False),
            (("b",), 12, 100, [(100, 14)], False),
        ])
        with self.assertRaisesRegex(UnsupportedMedia, "holds the file entry"):
            plan_growth(entries, Geometry(300, 64, 365), {4: 512})

    def test_a_directory_that_owns_the_next_sector_is_refused(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("map",), 4, 4096, [(4096, 10)], False),
            (("sub",), 5, 2048, [(2048, 12)], True),
        ])
        with self.assertRaisesRegex(UnsupportedMedia, "a directory cannot move"):
            plan_growth(entries, Geometry(300, 64, 365), {4: 512})

    def test_two_grown_files_that_need_one_sector_are_refused(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("a",), 4, 2048, [(2048, 10)], False),
            (("b",), 5, 2048, [(2048, 11)], False),
        ])
        with self.assertRaisesRegex(UnsupportedRecord, "grown files overlap"):
            plan_growth(entries, Geometry(300, 64, 365), {4: 512, 5: 512})

    def test_a_growth_that_would_leave_the_partition_is_refused(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("a",), 4, 2048, [(2048, 363)], False),
        ])
        with self.assertRaisesRegex(UnsupportedMedia, "leave the partition"):
            plan_growth(entries, Geometry(300, 364, 365), {4: 512})

    def test_a_target_with_a_padded_allocation_is_refused(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("a",), 4, 1000, [(4096, 10)], False),
        ])
        with self.assertRaisesRegex(UnsupportedMedia, "last sector boundary is ambiguous"):
            plan_growth(entries, Geometry(300, 64, 365), {4: 512})

    def test_an_owner_with_a_short_allocation_is_refused(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("a",), 4, 2048, [(2048, 10)], False),
            (("b",), 5, 4096, [(1000, 11)], False),
        ])
        with self.assertRaisesRegex(UnsupportedMedia, "records 1000 bytes"):
            plan_growth(entries, Geometry(300, 64, 365), {4: 512})

    def test_the_new_tail_moves_the_anchor_to_the_last_sector(self):
        entries = _entries([
            ((), 2, 2048, [(2048, 3)], True),
            (("a",), 4, 2048, [(2048, 10)], False),
            (("b",), 5, 900, [(900, 11)], False),
        ])
        plan = plan_growth(entries, Geometry(300, 12, 313), {4: 512})
        self.assertEqual((plan.appended_sectors, plan.anchor_sector), (2, 314))
        self.assertEqual(plan.image_sectors, 315)
        self.assertEqual(plan.partition_blocks, 14)
        self.assertEqual(plan.relocations[0].first, 13)
        self.assertEqual([(run.first, run.blocks) for run in plan.unallocated],
                         [(0, 2), (6, 4), (12, 1)])


class CatalogUnitTest(unittest.TestCase):
    """The record and descriptor rewrites keep every copy in step."""

    def _record(self, extent: int = 5, size: int = 900) -> bytes:
        record = bytearray(34)
        record[0] = 34
        struct.pack_into("<I", record, 2, extent)
        struct.pack_into(">I", record, 6, extent)
        struct.pack_into("<I", record, 10, size)
        struct.pack_into(">I", record, 14, size)
        return bytes(record)

    def test_retarget_record_writes_both_byte_orders(self):
        updated = retarget_record(self._record(), extent=7 * SECTOR, size=1234)
        self.assertEqual(struct.unpack_from("<I", updated, 2)[0], 7)
        self.assertEqual(struct.unpack_from(">I", updated, 6)[0], 7)
        self.assertEqual(struct.unpack_from("<I", updated, 10)[0], 1234)
        self.assertEqual(struct.unpack_from(">I", updated, 14)[0], 1234)

    def test_retarget_record_refuses_an_unaligned_extent(self):
        with self.assertRaises(UnsupportedRecord):
            retarget_record(self._record(), extent=1000)

    def test_write_extents_keeps_the_descriptor_count(self):
        descriptor = bytearray(SECTOR)
        struct.pack_into("<HHBBHHHI", descriptor, 0, TAG_FILE_ENTRY, 2, 0, 0, 0, 0, 296, 9)
        struct.pack_into("<II", descriptor, 168, 132, 8)
        struct.pack_into("<II", descriptor, 176 + 132, 900, 11)
        updated = bytearray(descriptor)
        self.assertEqual(write_extents(updated, "entry", ((900, 12),)), 316)
        self.assertEqual(struct.unpack_from("<II", updated, 176 + 132), (900, 12))
        with self.assertRaises(UnsupportedRecord):
            write_extents(updated, "entry", ((900, 12), (900, 13)))
        with self.assertRaises(UnsupportedRecord):
            write_extents(updated, "entry", ((900, 1 << 32),))

    def test_refresh_descriptor_recomputes_the_tag_and_extends_the_body(self):
        descriptor = bytearray(SECTOR)
        struct.pack_into("<HHBBHHHI", descriptor, 0, TAG_FILE_ENTRY, 2, 0, 0, 0, 0, 100, 9)
        descriptor[16:116] = bytes(range(100))
        refresh_descriptor(descriptor)
        check_descriptor(bytes(descriptor), (TAG_FILE_ENTRY,), "entry", 9)
        # The CRC the tag carries is the builder's own CRC-CCITT over the
        # hundred body bytes the length word declares, not the value a
        # reader sharing this module's function would agree with.
        self.assertEqual(struct.unpack_from("<H", descriptor, 8)[0],
                         _media.crc16(bytes(descriptor[16:116])))
        descriptor[300] = 0x5A
        refresh_descriptor(descriptor, cover=296)
        check_descriptor(bytes(descriptor), (TAG_FILE_ENTRY,), "entry", 9)
        self.assertEqual(struct.unpack_from("<H", descriptor, 8)[0],
                         _media.crc16(bytes(descriptor[16:312])))
        self.assertEqual(struct.unpack_from("<H", descriptor, 10)[0], 296)
        refresh_descriptor(descriptor, location=11)
        check_descriptor(bytes(descriptor), (TAG_FILE_ENTRY,), "moved entry", 11)


class DvdAllocationTest(unittest.TestCase):
    """End-to-end builds on generated media."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.source = self.work / "source.iso"
        self.output = self.work / "grown.iso"
        self.geojson = self.work / "map.geojson"
        fixture = network()
        for road, kind in zip(fixture["features"], (3, 6, 3, 3, 4)):
            road["properties"]["road_type"] = kind
        self.geojson.write_text(json.dumps(fixture), encoding="utf-8")
        self.target = _target_bytes()

    def write_source(self, *, backup_anchor=True, integrity=False, extents=None,
                     contiguous=True, target=None):
        """Write one generated DVD whose map file nearly fills its last sector."""
        data = self.target if target is None else target
        index = _fixtures.area_index([0, SLOT], SLOT, TARGET, level_stride=142)
        _fixtures.dvd_image(
            self.source, overrides={TARGET: data, INDEX: index},
            extents=extents if extents is not None else {TARGET: [SECTOR, len(data) - SECTOR]},
            contiguous_extents=contiguous, backup_anchor=backup_anchor, integrity=integrity,
        )

    def build(self, **options):
        return build_display_dvd(str(self.source), str(self.geojson), str(self.output),
                                 **options)

    def test_it_allocates_new_sectors_and_moves_the_following_file(self):
        self.write_source()
        original = self.source.read_bytes()
        source_sectors = len(original) // SECTOR
        report = self.build(allocate_sectors=True)
        self.assertEqual(self.source.read_bytes(), original)

        growth = report["growth"][0]
        self.assertEqual(growth["file"], TARGET)
        self.assertEqual(growth["pad_bytes"], 32)
        self.assertEqual(growth["payload_file_offset"], 4096)
        self.assertEqual(growth["new_information_length"],
                         growth["payload_file_offset"] + growth["payload"])
        self.assertEqual(growth["new_sectors"]["blocks"], 1)
        self.assertEqual(report["relocations"][0]["file"], OWNER)

        with DiscImage(self.output) as disc:
            volume = disc.volume
            entries = {"/".join(entry.path): entry for entry in allocation_map(volume)}
            target, owner = entries[TARGET], entries[OWNER]
            self.assertEqual(target.information_length, growth["new_information_length"])
            self.assertEqual(target.extents,
                             tuple((item["length"], item["block"])
                                   for item in growth["new_extents"]))
            self.assertTrue(target.contiguous())
            self.assertEqual(len(target.extents), 2)
            with DiscImage(self.source) as source:
                _, placed = source.volume.file_entry(source.files[TARGET].block)
            appended = sum(item["new_slot_size"] for item in report["parcels"])
            # The fixture's own placement: 2,048 bytes in the first block and
            # 2,016 in the second, so the last 32 bytes of that sector are
            # free and the payload starts there.  The grown extent is
            # therefore 2,016 + 32 + the authored parcels long, and it keeps
            # the block the fixture put it in.
            (first_bytes, first_block), (last_bytes, last_block) = placed
            self.assertEqual((first_bytes, last_bytes), (SECTOR, SECTOR - 32))
            self.assertEqual(target.extents,
                             ((first_bytes, first_block),
                              (last_bytes + 32 + appended, last_block)))
            self.assertEqual(owner.information_length, len(OWNER_BYTES))
            self.assertEqual(owner.extents,
                             tuple((item["length"], item["block"])
                                   for item in report["relocations"][0]["new_extents"]))
            self.assertEqual(volume.read(owner.block), OWNER_BYTES)
            self.assertEqual(volume.partition_blocks, report["volume"]["new_partition_blocks"])
            self.assertEqual(volume.image_sectors, report["volume"]["new_image_sectors"])
            self.assertEqual(volume.image_sectors, source_sectors + 2)
            volume.anchor(volume.image_sectors - 1)

            def read_at(offset, length):
                with self.output.open("rb") as handle:
                    handle.seek(offset)
                    return handle.read(length)

            wanted = {target.path: ((volume.partition_start + target.runs()[0][0]) * SECTOR,
                                    target.information_length),
                      owner.path: ((volume.partition_start + owner.runs()[0][0]) * SECTOR,
                                   owner.information_length)}
            records = catalog_path_records(read_at, wanted)
            self.assertEqual(sorted(records), sorted(wanted))
            self.assertTrue(all(len(found) == 2 for found in records.values()))
            for _, (_, descriptor) in volume_descriptors(read_at).items():
                self.assertEqual(volume_space_size(descriptor), volume.image_sectors)

        self.assertEqual(report["volume"]["appended_sectors"], 2)
        self.assertEqual(report["volume"]["new_image_bytes"], self.output.stat().st_size)
        self.assertEqual(report["grown_files"][TARGET]["new_size"],
                         growth["new_information_length"])
        self.assertEqual([(run["first_block"], run["blocks"]) for run in report["freed"]],
                         [(growth["new_sectors"]["first_block"], 1)])
        purposes = [patch["purpose"] for patch in report["patches"]]
        offsets = [patch["offset"] for patch in report["patches"]]
        self.assertEqual(offsets, sorted(offsets))
        self.assertEqual(len(offsets), len(set(offsets)))
        self.assertTrue(any(purpose.startswith("backup anchor") for purpose in purposes))
        self.assertTrue(any(purpose.startswith("old backup anchor") for purpose in purposes))
        for patch in report["patches"]:
            if patch["old_bytes"]:
                self.assertTrue(patch["old_sha256"])
            else:
                self.assertIsNone(patch["old_sha256"])
        self.assertTrue(any(entry["field"] == "information length"
                            for entry in report["metadata"]))

    def test_the_dry_run_prints_the_plan_without_writing(self):
        self.write_source()
        original = self.source.read_bytes()
        with redirect_stdout(StringIO()) as output:
            status = cli.main(["build-display-dvd", str(self.source),
                               "--geojson", str(self.geojson),
                               "--allocate-sectors", "--dry-run"])
        self.assertEqual(status, 0)
        report = json.loads(output.getvalue())
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["mode"], "allocate-sectors")
        self.assertFalse(self.output.exists())
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(report["volume"]["new_image_bytes"],
                         report["volume"]["new_image_sectors"] * SECTOR)
        self.assertTrue(report["patches"])
        self.assertTrue(report["metadata"])
        for patch in report["patches"]:
            self.assertIn("purpose", patch)
            if patch["old_bytes"]:
                self.assertRegex(patch["old_sha256"], "^[0-9a-f]{64}$")
            else:
                self.assertIsNone(patch["old_sha256"])

    def test_the_default_path_still_grows_inside_the_padding(self):
        self.write_source(target=_target_bytes(1024))
        with redirect_stdout(StringIO()) as output:
            status = cli.main(["build-display-dvd", str(self.source),
                               "--geojson", str(self.geojson), "--out", str(self.output)])
        self.assertEqual(status, 0)
        report = json.loads(output.getvalue())
        self.assertNotIn("growth", report)
        self.assertNotIn("dry_run", report)
        self.assertEqual(self.output.stat().st_size, self.source.stat().st_size)
        with DiscImage(self.source) as media:
            original = media.volume.file_entry(media.files[TARGET].block)[0]
        # Two 1,024-byte slots and the padding that fills out their sector.
        self.assertEqual(original, 3072)
        with DiscImage(self.output) as disc:
            volume = disc.volume
            entries = {"/".join(entry.path): entry for entry in allocation_map(volume)}
            target = entries[TARGET]
            image = self.output.read_bytes()
            wanted = {target.path: ((volume.partition_start + target.runs()[0][0]) * SECTOR,
                                     target.information_length)}
            records = catalog_path_records(lambda at, length: image[at:at + length], wanted)
        # The two authored parcels are appended inside that last sector, so
        # both catalogue records have to say the file grew by their length.
        appended = sum(item["new_slot_size"] for item in report["parcels"])
        self.assertEqual(report["grown_files"][TARGET]["new_size"], original + appended)
        self.assertEqual(len(records[target.path]), 2)
        for _, record in records[target.path]:
            self.assertEqual(struct.unpack_from("<I", record, 10)[0], original + appended)
            self.assertEqual(struct.unpack_from(">I", record, 14)[0], original + appended)

    def test_the_junction_ring_and_the_seam_arms_carry_their_codes(self):
        """The words at one shared coordinate, in ring order, and the seam's code.

        ``west`` ends at ``junction``, where ``dead`` and ``seam`` also start,
        so the first parcel holds three arms at that coordinate: class 3
        chain 0 node 1, class 1 chain 0 node 0 and class 3 chain 1 node 0, in
        the order the fixture lists them.  Each word names the next arm in its
        low 21 bits — 0x0E000000 is the runtime node form — and the last names
        the first, so reading the three in that order closes the ring.
        ``seam`` is shared with the second footprint rather than with an arm
        of its own, which is why its arm sets 0x20000000 and a direction
        code: east (2) from the first parcel, west (6) from the second.
        """
        self.write_source(target=_target_bytes(1024))
        with redirect_stdout(StringIO()) as output:
            status = cli.main(["build-display-dvd", str(self.source),
                               "--geojson", str(self.geojson), "--out", str(self.output)])
        self.assertEqual(status, 0)
        report = json.loads(output.getvalue())
        with DiscImage(self.output) as disc:
            payloads = [disc.read_file(item["target"], item["new_offset"], item["new_slot_size"])
                        for item in report["parcels"]]
        words = [_chain_words(payloads[0])[arm] for arm in ((3, 0, 1), (1, 0, 0), (3, 1, 0))]
        self.assertEqual(words, [0x8E200000, 0x4E600200, 0x4E600001])
        self.assertEqual([(word >> 21 & 0xF, word >> 9 & 0xFFF, word & 0x1FF) for word in words],
                         [(1, 0, 0), (3, 1, 0), (3, 0, 1)])
        seam = (_chain_words(payloads[0])[3, 1, 1], _chain_words(payloads[1])[3, 0, 0])
        self.assertEqual(seam, (0xA4600000, 0x6C600201))
        self.assertEqual([word >> 25 & 7 for word in seam], [2, 6])

    def test_the_default_path_refuses_a_payload_that_outgrows_the_padding(self):
        self.write_source()
        with self.assertRaisesRegex(UnsupportedRecord, "padding"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_a_second_build_cannot_reuse_the_destination(self):
        self.write_source()
        self.output.write_bytes(b"occupied")
        with self.assertRaises(FileExistsError):
            self.build(allocate_sectors=True)

    def test_a_non_contiguous_owner_is_refused(self):
        index = _fixtures.area_index([0, SLOT], SLOT, TARGET, level_stride=142)
        files = {
            "ALLDATA.KWI": _media.alldata_catalog(
                _fixtures.DVD_FORMAT, _fixtures.DVD_DATA_VERSION, _fixtures.DVD_TITLE,
                [("PARCEL.KWI", 3550), ("REGION.KWI", 5)]),
            "LOADING.KWI": _media.loader_file([("MELCO", _fixtures.DVD_MODULE)]),
            "PARCEL.KWI": b"parcel" * 200,
            INDEX: index,
            "REGION.KWI": b"region" * 100,
            TARGET: self.target,
            "SPLIT.KWI": b"split" * 500,
        }
        _media.build_image(self.source, files=files,
                           directories={"IDX": {"INDEXDAT.KWI": OWNER_BYTES}},
                           extents={"SPLIT.KWI": [1200, 1300]})
        with self.assertRaisesRegex(UnsupportedMedia, "not one contiguous extent"):
            self.build(allocate_sectors=True)
        self.assertFalse(self.output.exists())

    def test_a_non_contiguous_target_is_refused(self):
        self.write_source(extents={TARGET: [SECTOR, SLOT,
                                            len(self.target) - SECTOR - SLOT]}, contiguous=False)
        with self.assertRaisesRegex(UnsupportedMedia, "cannot grow in place"):
            self.build(allocate_sectors=True)
        self.assertFalse(self.output.exists())

    def test_the_integrity_descriptor_follows_the_grown_partition(self):
        self.write_source(integrity=True)
        report = self.build(allocate_sectors=True)
        integrity = report["integrity"]
        self.assertTrue(integrity["updated"])
        self.assertEqual(integrity["sector"], _media.INTEGRITY_SECTOR)
        self.assertEqual(integrity["offset"], _media.INTEGRITY_SECTOR * SECTOR)
        self.assertEqual(integrity["old_free_space_blocks"], 0)
        self.assertEqual(integrity["old_partition_blocks"],
                         report["volume"]["old_partition_blocks"])
        self.assertEqual(integrity["new_partition_blocks"],
                         report["volume"]["new_partition_blocks"])
        self.assertEqual(integrity["new_free_space_blocks"],
                         sum(run["blocks"] for run in report["free"]))
        patch = [item for item in report["patches"]
                 if item["purpose"].startswith("udf logical volume integrity descriptor")]
        self.assertEqual(len(patch), 1)
        fields = {row["field"]: (row["old"], row["new"]) for row in patch[0]["fields"]}
        self.assertEqual(fields["partition size"],
                         (integrity["old_partition_blocks"], integrity["new_partition_blocks"]))
        self.assertEqual(fields["free space blocks"],
                         (0, integrity["new_free_space_blocks"]))
        with DiscImage(self.output) as disc:
            self.assertEqual(disc.volume.integrity_entries(),
                             (integrity["new_free_space_blocks"],
                              integrity["new_partition_blocks"]))
            self.assertEqual(disc.volume.partition_blocks, integrity["new_partition_blocks"])

    def test_a_volume_without_an_integrity_descriptor_is_left_alone(self):
        self.write_source()
        report = self.build(allocate_sectors=True)
        self.assertFalse(report["integrity"]["updated"])
        self.assertIsNone(report["integrity"]["sector"])
        self.assertFalse([item for item in report["patches"]
                          if "integrity" in item["purpose"]])


if __name__ == "__main__":
    unittest.main()
