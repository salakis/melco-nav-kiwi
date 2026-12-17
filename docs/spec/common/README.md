# Common KIWI structures

See [routing records and display links](routing.md) for the field layout
of the route graph and its link IDs, and
[display chain edits](display-edits.md) for what a writer may change in a
chain and what it has to recompute.
[What decides what the map shows](generalisation.md) covers scale levels,
mask bits and how a generator selects places, POIs, roads and areas.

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
`FF FF FF FF` denotes a null address. The [MMM runtime DVD address
page](../mmm-dvd/parcel-address.md) gives the bit layout of the word and
the consumer model that the drive traces show. The
[media profiles](../README.md) describe how the logical address space is
supplied.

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

Decode checks covered `ALLDATA.KWI` on all four images and the alternate
`ALLDATA.ME3` on the NA VNS sample; the catalog has a reader and no writer.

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
checked read-only on a European MMM DVD. The same logical index reader
can use the DVD extent reader or the MMM+ installed-target reader.

## Level-zero parcel index

The samples locate their detailed parcels through `PAR_MNG.ME`. A
distribution header declares the level and set counts at bytes 26 and
28. Level records start at byte 30. The first level record's +36 word
displacement locates the set table. The resulting level strides are
114 and 142 bytes in the checked media. Set rows are 10 bytes and
address tables of six-byte block rows. Each block row gives a DSA and a
32-byte-block count for its management info.

| Offset in a level-zero slot row | Bytes | Field |
| ---: | ---: | --- |
| 2 | 4 | Logical file DSA, or a split-table displacement in short words when the slot size is zero |
| 6 | 2 | Full slot size in 32-byte blocks |
| 8 | 4 | Logical file name prefix, `0.1` or `0.2` followed by NUL |
| 20 | 2 | Basic parcel size in 32-byte blocks |

A management info starts with the words `0064 000E` and contains
28-byte rows. A null address marks an empty slot. The observed split
table starts with `0164 000E` and contains four rows of the same size.
Its displacement is relative to the management info start. The exporter
uses the full slot for source identity and the basic span to bound road
decoding.

## One-parcel road export

`export-roads` emits one GeoJSON line per pair of consecutive nodes in
an ordinary chain. The coordinates are `[longitude, latitude]`, derived
with a local spherical approximation from the parcel's PID corner and
metres per grid unit. The chain's own vertices and interpolation order
are preserved. A straight link can have zero interpolation points.

| Output property | Source |
| --- | --- |
| `display_class`, `chain`, `link` | Zero-based records in their respective parent tables |
| `road_type` | Bits 15-12 of the chain attribute word. An unsupported header gives `null`. |
| `shape_flags` | High six bits of the starting shape word, exported as an integer |
| `from_node`, `to_node` | Source node identities, canonicalized for a verified local same-node ring |

Each feature ID includes the profile, logical file, slot offset, slot
SHA-256 and source chain and link indices. This identifies a feature in
the same logical parcel, independent of ISO filenames, disc order or
physical sector placement. Node IDs use the same parcel prefix and the
source display class, chain and node index. Consecutive links share the
corresponding chain node. Across chains, node IDs merge only when the
recorded references form a closed ring at the same grid point. Boundary
nodes retain separate identities for later cross-parcel resolution.

The `kiwi.coverage` member counts exported links, omitted erased chains,
skipped links outside the ordinary grid or geographic range, ignored
supplementary road frames, unsupported chain headers and node records,
boundary nodes and unresolved same-node references. A malformed
structural bound is an error. Coverage here describes one road frame.

## Bounding-box road export

`export-roads --bbox WEST SOUTH EAST NORTH` selects level-zero cells
touching a closed rectangle in decimal degrees. Use increasing bounds
in longitude and latitude within −180 to 180 and −90 to 90 respectively.
The command traverses up to 64 cells. Empty cells are skipped and a
request outside coverage returns an empty collection.

The index header's coverage values at bytes 8, 11, 14 and 17 are north,
south, west and east. Each is a signed-magnitude 24-bit count of eighths
of an arc-second. Multiply the set, block and slot dimensions on each
axis to get the cell count, then divide that axis's coverage span by
the count to get the angular step. The reader requires a positive
integer step per axis. Sets, blocks and slots are ordered south to
north, then west to east within each row.

The parcel header's PID corner must map to the cell grid. Divide each
cell into 4,096 grid units per axis and map a point at unit `u` to
`origin + u * step / 4096`. The resulting degrees are rounded once to
binary64. Within the longitude and latitude limits that rounding is
under 0.00000000000002 degrees per axis. Geographic accuracy depends on
the source map. This angular mapping makes both encodings of a shared
edge point identical, including 4096 on the high side and 0 on the low
side. A 2 × 2 split uses restricted quadrants of the parent grid and
retains the parent's PID. In an integrated parcel, bits 15–13 of a
shape axis give the relative cell and bits 12–0 the offset in that cell.
Repeated index entries for the same logical file and slot address
produce one copy of its features.

For a boundary node, bit 29 is set in its first word and bits 27–25
name the neighbor direction, clockwise from north. Bits 24–21, 20–9
and 8–0 give the target display class, chain and node. The area reader
uses indexed footprints to find a unique target on the opposing edge
at the same normalized point. It merges node IDs only when the
references form a complete ring within the selected parcels. An
unresolved reference leaves its source ID in place.

An intersecting link is returned in full, including any vertices
outside the rectangle. Output follows index traversal, subslot,
display class, chain and link order. Feature IDs have the same scope
as the single-parcel export. `source_parcel`, `from_source_node` and
`to_source_node` trace the original records. Resolved endpoint IDs can
depend on which parcels the query includes. Coverage counts describe
all decoded slots, with `exported_links` counting the returned lines.

Two adjacent whole parcels were checked on both MMM DVDs and the MMM+
pair. Four split siblings were checked on MMM+. Integrated coordinate
words and repeated indices were tested with generated media. The
optional adjacent-parcel address table and longitude wrapping remain
outside this reader's coverage.
