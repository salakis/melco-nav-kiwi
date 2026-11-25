# Common KIWI structures

## Optical media and binary fields

The two MMM DVDs and two MMM+ installation DVDs in the comparison set
use a UDF 1.02 / ISO 9660 bridge with 2,048-byte sectors. Follow the UDF
anchor and volume descriptors to the partition and root file entry.
Read logical files in allocation-extent order. An extent boundary changes
the physical read location while the logical byte offset stays continuous.

KIWI catalog integers are big-endian. UDF descriptors use little-endian
integers. Short-word sizes and displacements use two-byte units.
`BS` counts logical blocks, which the sampled `ALLDATA` headers declare
as 32 bytes.

A data sector address (`DSA`) uses three bytes for the sector number.
On the sampled discs the bottom six bits of the fourth byte give the
intra-sector block index. With the declared sizes the byte offset within
the selected address space is `sector * 2048 + block * 32`.
`FF FF FF FF` denotes a null address. The [media profiles](../README.md)
describe how the logical address space is supplied.

A four-byte PID axis stores a sign bit and whole arc-seconds across two
big-endian words. Bits 14–0 of the first word are the high seconds bits.
Bits 15–11 of the second word are the low seconds bits, followed by the
three-bit eighth-arc-second fraction at bits 10–8. A latitude-longitude
pair is eight bytes.

## ALLDATA

The sampled catalogs are 4,096 bytes. Offsets below are byte offsets
from the start of the catalog.

| Offset | Bytes | Field |
| ---: | ---: | --- |
| 160 | 64 | KIWI format identifier |
| 224 | 64 | Data version |
| 288 | 128 | Disc title |
| 456 | 16 | Coverage rectangle encoded as two PID pairs |
| 472 | 2 | Logical block size |
| 474 | 2 | Sector size |
| 492 | 256 | Level management information |
| 2048 | 864 | Management table of 48 records, 18 bytes each |

Each management record contains a four-byte DSA, a two-byte block count,
and a 12-byte NUL-padded file name. A named external file can have a zero
address. Block counts describe the managed frames and can differ from
the size of the logical file that holds them. File roles and values may
vary with the media profile.

Byte-exact decode and encode checks covered `ALLDATA.KWI` on all four
images and the alternate `ALLDATA.ME3` on the NA VNS sample.

## LOADING.KWI catalog

The file starts with a two-byte system count and two reserved bytes.
For each system, a 16-byte header has a 12-byte manufacturer ID, a
two-byte module count and two reserved bytes. It is followed by one
64-byte identifier per module and then one 256-byte management record
per module, in the same order.

The name and version fields start at bytes 4 and 56 of the identifier.
The management record places the DSA at byte 250 and the block count at
byte 254. Inspection can identify the module families from the catalog
alone. Module payloads belong to the hardware and firmware layer.

## Ordinary road shape interpolation

An ordinary shape record starts with three big-endian 16-bit words.
Bits 9–0 of the first word count the interpolation points before the
next node. The following words are the node's X and Y coordinates.
The supported coordinates are integers from 0 to 4,095. After this
six-byte header, each interpolation point is a signed byte pair
`dx, dy`, relative to the preceding point. Read the next endpoint from
the next shape record. The parcel corner and scale map grid units to
geographic positions.

`common.geometry` locates these records from the road frame's declared
class, chain and shape sizes. A same-size edit keeps both endpoints,
the interpolation count and the rest of the chain. Each replacement
delta must lie in the range −128 to 127. This subset has rendered in the
[MMM+ guest](../mmm-plus-hdd/parcels.md#replace-one-links-shape-from-geojson)
and the [NA VNS guest](../mmm-dvd/na-vns.md#runtime-dvd-check), and was
checked read-only on a European MMM DVD. Parcel management and media
delivery remain profile-specific.
