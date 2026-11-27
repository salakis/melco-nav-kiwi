# Optical metadata fields

The [MMM runtime DVD profile](README.md) is a UDF 1.02 volume bridged to
ISO 9660 and Joliet over 2,048-byte logical blocks. The UDF tree is the
allocation map: a file entry, a directory extent and every allocation
extent name the blocks a logical file owns. The ISO 9660 and Joliet trees
name the same files by absolute sector, and the guest reads that
description.

This page lays out the descriptor fields that record a file's extents and
the volume's end. It keeps what ECMA-167, UDF 2.01 and ECMA-119 define
apart from what the sampled disc shows. Offsets are bytes from the start of
a descriptor; integers are little-endian unless a field is one of the
both-byte-order ISO 9660 pairs. A block and a sector are both 2,048 bytes.

## Descriptor tags

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 2 | Tag identifier |
| 2 | 2 | Descriptor version, 2 |
| 4 | 1 | Tag checksum |
| 5 | 1 | Reserved |
| 6 | 2 | Tag serial number |
| 8 | 2 | Descriptor CRC |
| 10 | 2 | Descriptor CRC length |
| 12 | 4 | Tag location |

The checksum is the sum of the other fifteen tag bytes modulo 256. The CRC
uses the CCITT polynomial `0x1021` with a zero initial value and covers the
number of body bytes that the CRC length declares; that length can stop
before the end of the descriptor. The tag location is the descriptor's own
block number in the space that holds it, the partition for a file entry and
the volume for a volume descriptor.

The sample uses version 2 tags and serial number 0. Every descriptor read
for the checks below carries a valid checksum and CRC: two anchors, twelve
volume descriptors, the integrity descriptor and its terminating
descriptor, the file set descriptor, 196 file entries and 197 directory
entries.

## File entry

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 16 | Descriptor tag, identifier 261 |
| 16 | 20 | ICB tag; file type at byte 27 |
| 56 | 8 | Information length |
| 64 | 8 | Logical blocks recorded |
| 168 | 4 | Length of extended attributes, `L_EA` |
| 172 | 4 | Length of allocation descriptors, `L_AD` |
| 176 | `L_EA` | Extended attributes |
| 176 + `L_EA` | `L_AD` | Allocation descriptors, 8 bytes each |

In the ICB tag, file type 4 marks a directory and 5 a regular file. `L_AD`
is a multiple of 8 and the list holds `L_AD / 8` descriptors. Each
allocation descriptor is a `short_ad`:

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 4 | Extent length: bits 31-30 extent type, bits 29-0 length in bytes |
| 4 | 4 | Extent block: logical block number inside the partition |

Type 0 means recorded and allocated, type 1 allocated but not recorded,
type 2 not allocated and type 3 a continuation of the descriptor list.
Only type 0 describes file data. The length is a byte count, not a block
count, and the position is a partition block, not an optical sector.

The information length is the file's byte count, and the extents may cover
more than that, so a reader stops at the information length and does not
assume the last extent ends there. In the sample the two are equal on every
entry.

The descriptors are the file's runs in logical order. The first holds
logical byte 0 and each later one starts at the sum of the lengths before
it, so a reader that wants byte `n` takes the descriptor whose cumulative
range contains `n`. Nothing in the descriptor repeats that offset: it is
fixed by the order and by `L_AD`.

### Sampled values

| Quantity | Observation |
| --- | --- |
| File entries | 196: 194 files and two directories |
| Allocation descriptors | 201, every one type 0 |
| `L_EA` | 132 on every entry, so the list starts at byte 308 |
| `L_AD` | 8 on 195 entries and 48 on one |
| Extents per file | one on 193 files and six on one |
| Extent lengths | five of 2^29 bytes and one shorter final extent on the six-extent file |
| Information length | equals the sum of the extent lengths on all 196 entries |
| Logical blocks recorded | equals the information length rounded up to a block on all 194 files |
| Physical order | the six extents are in ascending block order and contiguous |
| Overlap | no two entries claim the same block |

The six-extent file is the only file with more than one extent, and its
descriptors also fix its physical order: each starts at the block after the
previous extent ends. A reader that walks the list and a reader that adds a
block offset to the first extent's address see the same bytes. Every other
file is a single extent, so the sample cannot show a non-contiguous file.

190 of the 194 files end part-way through a block, and the unused tail of
that block is zero in every case.

### Descriptor CRC and its length

Every sampled file entry records the same CRC length, 300. `16 + 300` is
316, which is exactly `176 + 132 + 8`, the end of a one-descriptor
allocation list. The 195 single-descriptor entries are therefore covered to
their last body byte, while the six-descriptor entry leaves 40 bytes of its
list outside the CRC. The recorded CRC is valid over the declared range on
every entry.

A consumer must use the recorded length and must not infer coverage from
`L_AD`. A writer must recompute the CRC over the declared range after any
change inside it, and can raise the length when it edits bytes beyond that
range. The tested rebuild that grew the six-descriptor file by 960 bytes
records 340, which is `16 + 340 = 356`, the end of the grown list, with a
different CRC. Both values validate, so the coverage is a per-descriptor
choice and not a media constant.

### The run has to stay contiguous

A consumer that holds only the first extent's LBA addresses the file as
`first extent LBA + relative block`. That reproduces the file's bytes only
while the logical order matches the physical order of the blocks that
follow the first extent:

```
block(k + 1) = block(k) + ceil(length(k) / 2048)
```

The six-extent file meets this exactly. Each of the first five extents is
262,144 blocks long, every later descriptor starts at the block after the
previous extent, and the sixth ends inside its last block. The file is one
uninterrupted run from its first block, which is also why one ISO 9660
record can describe it.

A writer that keeps such an address working has to keep the run. A gap, an
extent that starts before the previous one ends, or a boundary that is not
at a block edge breaks the equality, and the guest reads a whole block from
the sector that holds the address, including bytes before the slot and
after it. The [parcel address word](parcel-address.md) gives the consumer
side of the same rule.

## Partition descriptor

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 16 | Descriptor tag, identifier 5 |
| 16 | 4 | Volume descriptor sequence number |
| 20 | 2 | Partition flags |
| 22 | 2 | Partition number |
| 24 | 32 | Partition contents |
| 56 | 128 | Partition contents use |
| 184 | 4 | Access type |
| 188 | 4 | Partition starting location, in volume blocks |
| 192 | 4 | Partition length, in blocks |
| 196 | 32 | Implementation identifier |

The pair at +188 and +192 is what a writer has to keep coherent: the
partition's first volume block and its block count. An extent block is
relative to the first, while an ISO 9660 record is absolute, so
`record LBA = partition starting location + extent block`. The sample obeys
that for all 194 files in both ISO trees.

The sample records sequence number 2, flags 1, partition number 0, contents
`02` followed by the registration identifier `+NSR02`, and access type 1.
Its implementation identifier names the mastering tool.

### Both sequences

The anchor names two volume descriptor sequences. Each is a 32,768-byte
extent and holds six descriptors followed by unused blocks: primary (0),
implementation use (1), partition (2), logical volume (3), unallocated
space (4) and terminator. The partition descriptor appears in both with the
same payload. The two copies differ only in the tag location at +12 and the
tag checksum at +4 that it forces, so their CRC is identical. A writer that
patches one copy and not the other leaves the volume with two different
partition lengths.

The unallocated space descriptor is empty: no extents and a CRC length of
8. It describes space outside the partitions. The sampled file data and the
UDF directory tree lie inside the partition; the volume descriptors,
anchors, integrity descriptor, ISO 9660 path tables and both ISO root
directories lie outside it, before the partition start.

The logical volume descriptor in the same sequence declares the 2,048-byte
block size at +212 and revision 1.02 at +240. It also names the integrity
sequence, covered below, and a type 1 partition map that refers to the
partition by number, not by length.

### Anchor and the recorded end

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 16 | Descriptor tag, identifier 2 |
| 16 | 8 | Main volume descriptor sequence extent: length, location |
| 24 | 8 | Reserve volume descriptor sequence extent: length, location |

UDF 2.01 requires the anchor in sector 256 and allows further copies at
N-256 and N-1. The sample keeps the sector 256 anchor and a second copy in
the last sector of the image; sector N-256 holds file data and no anchor.
The two copies are byte-identical except the tag location and the checksum,
and their CRC is the same.

Three independent scalars then describe where the recorded volume ends:

| Field | Sample relation |
| --- | --- |
| ISO 9660 and Joliet volume space size | image block count |
| Partition starting location + partition length | image block count - 1 |
| Second anchor's tag location | image block count - 1 |

A volume that grows by K blocks changes four things:

- the partition length in both partition descriptors gains K;
- the integrity size table entry gains K;
- the volume space size of the primary and Joliet descriptors gains K, in
  both byte orders of each;
- the second anchor moves to the new last block and records that block as
  its tag location.

The main and reserve sequences, the integrity descriptor and the partition
start stay where they are. The block that held the old anchor then lies
inside the partition, so it has to be overwritten like any other partition
block. Leaving the old descriptor there would put an anchor inside file
data and leave a copy whose location no longer names it.

## Logical volume integrity descriptor

The logical volume descriptor names one integrity sequence extent. In the
sample it is 4,096 bytes: the integrity descriptor and a terminating
descriptor. Both volume descriptor sequences name the same extent.

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 16 | Descriptor tag, identifier 9 |
| 16 | 12 | Recording date and time |
| 28 | 4 | Integrity type |
| 32 | 8 | Next integrity extent: length, location |
| 40 | 32 | Logical volume contents use |
| 72 | 4 | Number of partitions |
| 76 | 4 | Length of implementation use |
| 80 | 4 x partitions | Free space table |
| 80 + 4 x partitions | 4 x partitions | Size table |
| 88 | implementation use length | Implementation use |

With one partition the free-space entry is at +80, the size entry at +84
and the implementation use from +88. UDF spends the first 32 bytes of that
use on an implementation identifier, which the sample fills with the same
tool name as the partition descriptor. The sample records one partition, a
46-byte implementation use and a CRC length of 118, which ends at byte
134 = `88 + 46`, the end of that use. The next integrity extent is zero,
and the sequence ends with a terminating descriptor in the following
block.

The size table entry is the partition length. The sample agrees, and a
volume whose partition grows has to carry the new length here as well as in
the two partition descriptors.

The free space entry is the number of unallocated blocks in the partition.
The sample records 0, while a walk of the file entries leaves 13 blocks in
one unclaimed run, so the field is not maintained on this medium. A writer
computes it from the allocation map instead of carrying the recorded value
forward.

## ISO 9660 and Joliet

| Sector | Descriptor |
| ---: | --- |
| 16 | Primary volume descriptor, type 1 |
| 17 | Supplementary volume descriptor, type 2, escape `%/E` |
| 18 | Volume descriptor set terminator, type 255 |
| 19-21 | `BEA01`, `NSR02`, `TEA01` |

The last three are boot records that announce the UDF bridge. The two
volume descriptors carry the same size fields:

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 80 | 4 | Volume space size in logical blocks, little-endian |
| 84 | 4 | The same, big-endian |
| 128 | 2 | Logical block size, little-endian, 2,048 |
| 130 | 2 | The same, big-endian |
| 156 | 34 | Root directory record |

A directory record carries its two 32-bit quantities twice:

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 0 | 1 | Record length |
| 2 | 4 | Extent location in logical blocks, little-endian |
| 6 | 4 | The same, big-endian |
| 10 | 4 | Data length in bytes, little-endian |
| 14 | 4 | The same, big-endian |
| 25 | 1 | File flags |
| 32 | 1 | Identifier length |
| 33 | n | Identifier |

Bit 7 of the file flags is the multi-extent marker: when it is set, a later
record with the same name continues the file. Extent location is an
absolute block, data length is a byte count, and the two copies of each
have to be equal. ECMA-119 defines the volume space size in 8.4 and the
directory record fields in 9.1.

### Sampled values

| Quantity | Primary tree | Joliet tree |
| --- | ---: | ---: |
| File records | 194 | 194 |
| Records whose two byte orders agree | 194 | 194 |
| Records with the multi-extent flag set | 0 | 0 |
| Names that appear twice in one directory | 0 | 0 |
| Shortest and longest record | 44 and 54 bytes | 50 and 68 bytes |
| Root record | 34 bytes, one block | 34 bytes, one block |

All 194 records in each tree name the same extent location and data length
as the file's UDF entry, so the two descriptions agree over the whole
sample. The primary tree spells identifiers as `NAME.EXT;1`; the Joliet
tree stores them as UTF-16BE without the version suffix. Both volume
descriptors record the image's block count as the volume space size, in
both byte orders, and that count includes the last sector where the second
anchor sits.

### Write rule

A file has one record per tree. When its extent or length changes, both
byte orders of both records have to carry the new values. The extent
location has to stay inside the recorded volume, so the volume space size
has to grow before a file can be placed in the new blocks. A record's
32-bit data length caps one extent at 4 GiB, and this bridge does not use
the multi-extent form, so a writer that needs more, or a second record for
one file, produces a shape that the sample does not exercise and the guest
has not been tested on.

## Evidence and limits

Read-only checks on one MMM DVD sample: 196 UDF file entries, both volume
descriptor sequences, both anchors, the integrity descriptor and 194
records in each ISO tree. One tested rebuild supplies the grown file entry.
Guest evidence is 58 CU-P28 drive reads: none touches a UDF anchor, the
volume descriptor sequences, the integrity descriptor or the partition
head, and three are one-block reads of index file heads above 4 GiB.

Not checked here: the European sample disc, CU-P2001E, a volume with more
than one partition, rewritable media, multi-extent ISO records and files
larger than 4 GiB. The checksum, CRC and byte-order rules are exercised
only on this sample.
