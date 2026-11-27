# Parcel address word

`PAR_MNG.ME` addresses level-zero parcels with a four-byte big-endian word.
The [level-zero parcel index](../common/README.md#level-zero-parcel-index)
places that word at +2 of a 28-byte slot record; the same word locates the
management blocks inside `PAR_MNG.ME` itself. It is neither an optical
sector number nor a UDF block number: it is a byte offset in one selected
logical file, encoded in two units.

The bit fields are the KIWI encoding, the counts below are what one disc
shows, and the read formula is what the drive traces show the guest asking
for. The sections below keep those three kinds of statement apart.

## Field layout

| Bits | Width | Field |
| ---: | ---: | --- |
| 31-8 | 24 | Sector in the file, in 2,048-byte units |
| 7-6 | 2 | Flags |
| 5-0 | 6 | Sub-block index, in 32-byte units |

The byte offset in the file is `sector * 2048 + sub-block * 32`, so the
sub-block field selects one of 64 positions inside a block. `FF FF FF FF`
marks an empty slot and is not an address.

The offset is relative to the first byte of the file that the row names,
`0.1` or `0.2` for a parcel slot and `PAR_MNG.ME` itself for a management
block. The block unit is 2,048 bytes, the same size as an optical sector,
but the count starts at the file and not at the volume. The optical
container supplies the file and its first extent, as described under
[optical metadata fields](optical-metadata.md).

A management block row is 6 bytes: this word followed by a block count in
32-byte units.

A slot record also carries the full slot size at +6 and the basic size at
+20, both in 32-byte units. The two are different numbers: the full slot
bounds the whole parcel, the basic size bounds its road decoding.

## Sampled values

| Quantity | Observation |
| --- | --- |
| Non-empty level-zero slot rows | 1,970,805 |
| Rows naming `0.1` | 926,674 |
| Rows naming `0.2` | 1,044,131 |
| Distinct sub-block offsets | 64, every multiple of 32 from 0 to 2,016 |
| Rows with flag value 0 | 1,970,644 |
| Rows with flag value 1 | 63 |
| Rows with flag value 2 | 49 |
| Rows with flag value 3 | 49 |
| Management block rows | 11,317, each landing on the `0064 000E` header |

The sector field stays inside the named file: under each name the largest
value is one less than that file's block count. Both maxima are far below
the field's 2^24-1 limit, so a file can be addressed up to 32 GiB from its
first byte; that bound follows from the field width and is not a tested
guest limit.

All 161 rows with a non-zero flag name `0.1`. Every management block row
holds flag 0. The meaning of the three non-zero flag values is open.

## Consumer model

The CU-P28 drive traces on the sampled disc read a parcel at

```
offset = first extent LBA * 2048 + sector * 2048
length = ceil((sub-block * 32 + full slot size) / 2048) * 2048
```

The first extent LBA is the absolute sector that the file's ISO 9660 or
Joliet record names, not a partition block. The length starts at the
sub-block offset and is rounded up to whole blocks, so the request always
covers the slot and never splits a block.

Six of the 58 traced reads are exactly such pairs. Three of the six
distinguish the sub-block term in the length: without it each would ask for
one block less. All six use the full slot size at +6; the basic size at +20
is smaller in every case and reproduces none of them. These requests start
at the block boundary even when the slot starts part-way into the block,
which matches a consumer that seeks to `offset` and reads `length`.

The same arithmetic resolves the management block rows: every one of the
11,317 addresses lands on the `0064 000E` header of a management info
inside `PAR_MNG.ME`, at any of the 64 sub-block positions.

## One run or an extent walk

`first extent LBA + sector` and a walk of the UDF allocation descriptors
give the same address whenever the file is one contiguous run. The sample
is that case: every file the index addresses is either a single extent or,
for `0.1`, six adjacent extents, so both models name the same block for
every traced slot. The traces therefore show which addresses the guest
reads but not which of the two models it computes. A file with a gap
between extents would separate them, and the sample has none.

What the traces do establish is the requirement on the writer. While the
file stays one run, an ISO 9660 record naming its first extent is a
complete address, and the guest's block reads return the file's bytes. A
file whose extents are not adjacent would be read at the wrong place by the
first model; the sample cannot say what the guest would do with one.

## Write rule

- Keep the word at a 32-byte boundary. `sector` is `offset // 2048` and
  `sub-block` is `(offset % 2048) // 32`.
- Keep `sector` inside the named file, and keep the file's information
  length at least `offset + slot length`.
- Copy the two flag bits from the row being replaced instead of clearing
  them; they are non-zero on 161 sampled rows.
- Update both size fields in 32-byte units. A reader rounds the full slot
  size up, so the value has to cover the payload, not the road subset.
- Keep the named file one contiguous run if a consumer may use the first
  extent's LBA, and keep the ISO 9660 and Joliet record of that extent
  equal to the UDF first extent.

## Open questions

The three non-zero flag values have no traced use. A file that is not one
run, a slot whose sector lies past a non-adjacent extent, and CU-P2001E
are untested; the [two-parcel authoring
check](na-vns.md#two-parcel-display-authoring) and the traces it cites
cover contiguous files only.
