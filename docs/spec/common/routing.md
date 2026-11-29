# Routing records and display links

The routing graph, the detailed road drawing and the optical filesystem
have separate address spaces. `PAR_MNG.ME` addresses display parcels.
`REGION.KWI` addresses route calculation regions. A display parcel edge
can pass through a single route region. The join between the two graphs
is the link ID and its span, with coordinates and direction as checks.

This page covers record layouts checked on one MMM+ set and one NA VNS
MMM DVD. Names and units drawn from JIS D 0810:2004 sections 13 and 14
and the road link ID definitions in section 11.2.7 describe the format.
The route side's own cross-reference prints that section as 10.2.6.
The profile pages distinguish observed media values, guest read
coverage and unresolved behavior.

## Address and region management records

Numbers are big-endian. A short word (SW) is two bytes. A storage block
(BS) is 32 bytes. Offsets shown in the tables are byte offsets from the
start of the record.

| Offset | Size | Management header field |
| --- | --- | --- |
| 0 | 2 | Header size in SW, including levels and extension. |
| 2 | 1 | Region-management record type. Sampled value 0. |
| 3 | 1 | Padding or reserved. Sampled value 0. |
| 4 | 4 | Total region record count, including the dummy root. |
| 8 | 4 | Region table DSA. |
| 12 | 2 | Region table size in BS. See the [NA VNS wide counts](../mmm-dvd/routing.md#extended-region-table). |
| 14 | 12 | Region table filename. A zero-filled field accompanies an inline table. |
| 26 | 4 | Common traffic-condition table DSA. All ones in both samples. |
| 30 | 2 | Common traffic-condition table size in BS. |
| 32 | 12 | Common traffic-condition filename. |
| 44 | 2 | Common traffic-condition record size in SW. |
| 46 | 1 | Level count. |
| 47 | 1 | Profile-specific header byte. See the NA VNS extension. |
| 48 | 2 | Level record stride in SW. |
| 50 | variable | Level records, coarsest first after the dummy. |

A DSA uses bits 31–8 for the 2,048-byte sector and bits 5–0
for the 32-byte position in that sector. Bits 7–6 are clear on
the route DSAs checked on both profiles. Use the address relative to
the logical target, starting before any FAT, install-volume or UDF
translation. All ones marks an absent DSA.

| Offset | Size | Level record field |
| --- | --- | --- |
| 0 | 2 | Bits 15–10 signed level number (dummy is −32), 9–8 reserved, 7–4 basic frame count, 3–0 extension frame count. |
| 2 | 2 | Region count in this level. |
| 4, 6, 8, 10, 12, 14 | 2 each | Region, node, link, cost, regulation and inter-link cost record sizes in SW. Link size is the base without the boundary region number. |
| 16 | 2 | Level extension word at the observed 18-byte stride. Profile-specific interpretation. |

The base region record is 24 bytes. The NA VNS sample also has 28-byte
records in part of the table.

| Offset | Size | Region record field |
| --- | --- | --- |
| 0, 3, 6, 9 | 3 each | North, south, west and east bounds. Bit 23 is S/W and bits 22–0 are magnitude in 1/8 arcseconds. |
| 12 | 2 | Parent region ordinal at the preceding level. The root has no parent. |
| 14 | 2 | First child ordinal at the next level. All ones with zero children marks a leaf in the checked layout. |
| 16 | 2 | Child count. Children occupy contiguous ordinals. |
| 18 | 4 | Route distribution frame DSA. All ones in the dummy root. |
| 22 | 2 | Allocated length in BS, including alignment padding. |

A region ordinal is local to its level. The order of all rows in the
table gives a separate global index. Reading a frame by its exact DSA
and matching the embedded ordinal provides an independent check on
the management row.

## Route distribution frame

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 2 | Distribution header length in SW. |
| 2 | 2 | Region ordinal. NA VNS uses an extension when this word is `FFFF`. |
| 4 | 4 | Practical management code in the standard. Zero in the traced headers. Guest uses of individual bits are unverified. |
| 8 + 6 × i | 4 | Frame displacement from the start of this distribution frame, in SW. |
| 12 + 6 × i | 2 | Frame size in SW. A zero size marks absence. Sampled absent entries also have all-ones displacement. |

The nine basic entries in order are nodes, directed links, link costs,
upper nodes, upper links, traffic conditions, statistical costs, node
coordinates and road references. Five extension entries follow in both
samples. Use the declared header length and bound each populated
entry by its region allocation. Sizes and offsets identify the present
extension slots. The payload meanings of those slots remain open.
The ordinary MMM+ header has one additional word at +92. Its role is
unknown. Header and subframe gaps are outside the declared payloads.

## Nodes and links

The node header has four 16-bit fields at offsets 0, 2, 4 and 6. They
give header length in SW, node count, directed link count and rank
count. The sampled rank entries are 10 bytes from offset 8.

| Rank offset | Size | Field |
| --- | --- | --- |
| 0, 2, 4 | 2 each | Node count, boundary-node count and directed link count for this rank. |
| 6 | 2 | Road-type coverage field. Its per-bit Melco interpretation is open. |
| 8 | 2 | Bits 3–1 rank level and bit 0 average-time presence. Bits 15–4 have no verified role. |

Node records follow at the declared header end, grouped in rank order.

| Offset | Bits | Node record |
| --- | --- | --- |
| 0 | 31, 30 | Erased node, boundary upper-link table present. |
| 0 | 29–27 | Upper-node existence range. A positive value accompanies an upper-node reference after the node's outgoing links and regulations. |
| 0 | 26, 25 | Compound junction, route-region boundary node. |
| 0 | 24–21 | Outgoing record count minus one. `F` means no outgoing records. |
| 0 | 20, 19, 18 | Parcel boundary, traffic signal, roundabout. |
| 0 | 17–0 | Offset of this node's first link block, in SW from the link-frame start. |
| 4 | 15–8, 7–0 | Regulation count, inter-link cost count. |

The link frame interleaves one block per node. Use the next node's
offset and the overall frame end as bounds. The ordinary directed
rows come first, followed by regulation rows and the two-byte
upper-node row index when its count is positive. The block can then
carry a boundary-to-upper table, inter-link costs and statistical
cost offsets. Retain the suffix as opaque wherever variant sizes
or ordering lack evidence.

The directed rows occupy exactly the node's stored degree times the row
width: there is no fixed slot table, and a slot the node does not declare
occupies no bytes, so the next node's offset follows the last row it
stores. The reader bounds each block by `width × degree + 2 ×
regulations`, plus the upper-row index word when the node announces one,
and then by the next offset (`common.route_region.decode_route_frame`),
so a count and the rows that follow it have to agree. `F` in bits 24–21
decodes to zero rows.

| Offset | Bits | Directed link record |
| --- | --- | --- |
| 0 | 15, 14, 13, 12–0 | Erased-row marker, infrastructure in the standard's reading, unassigned in the sampled interpretation, adjacent node ordinal. A set erased marker makes the reader skip the row, and no sampled stock row sets it. Bit 14 is the `4000` flag the MMM+ writer sets on every authored row: it marks 2.2% of stock rows (`38961` of `1759781`) and is not a boundary marker, which is the node's bit 25. What bit 14 marks is unknown. |
| 2 | 15, 14–0 | Upper bit retained raw, cost record ordinal in the source region. Resolve the cost even when the destination node is in another region. On the sampled media every cost ordinal fits in twelve bits, so bits 14 and 13 are clear there; the field itself is fifteen bits wide. |
| 4 | 15, 14, 13 | Urban/suburban, quasi-urban motorway, reverse relative to display shape. |
| 4 | 12–9 | Outgoing ordinal for the continuation from the incoming link. `F` means none. `1E00` is that field with `F` and a bearing under 256, not a constant: the writer adds the bearing in bits 8–0, so a bearing of 256° or more changes bit 8. |
| 4 | 8–0 | Bearing clockwise from north in degrees, measured along the link over at most 40 m. |
| 6 | 15–0 | Adjacent region ordinal at this level. Present only on links owned by a route-region boundary node. The standard reserves `FFFF`. |

The regulation word uses bits 15–12 for incoming link ordinal, bits
11–8 for outgoing ordinal, bit 7 for an inter-link restriction
(clear for a link restriction), and bits 6–0 for the traffic code.
An ordinal `F` selects all arms for that side. In the standard, `7F` is an
unconditional prohibition. Conditional records refer to a condition
table. The handling of time and vehicle classes by these guests has
yet to be checked. [Regulation records](regulations.md) give the
selector encoding, the condition frame a conditional code names, and
what the standard leaves to metadata.

The readers here decode only the first of the two bytes, which carries
both selectors; the second byte is skipped as a pair of bytes
(`common.route_region.decode_route_frame` advances two per entry), so the
selector bit and the traffic code the standard places in it have no
decoded meaning in this toolkit yet. A row is two bytes wide whatever it
selects.

### Optional link-block suffixes

JIS section 14 tables 31–44 define these fields. Their layout is
independent of the ordinal carried by the ordinary directed row.

| Record | Fields | Melco evidence and open attributes |
| --- | --- | --- |
| Inter-link cost | At +0, high and low nibbles select incoming and outgoing arms, with `F` as the wildcard. At +1, a packed byte carries the count of nodes excluded from straight-through preference, compound-junction flag, length multiplier and time multiplier. At +2 is the length magnitude, with units of 4^k metres. At +3 is the time magnitude where represented, with units of 4^m tenths of a second and `FE`/`FF` for unknown/infinite. | The traced boundary rows do not require this record. The packed byte positions, the rank-dependent size and alignment of observed variants, and treatment in the guest need checks. |
| Statistical-cost offset | Offset relative to the statistical-cost table for each directed link whose cost enables statistical costs. The offsets follow link order. | Offset width and populated table layout are unverified in the traced regions. |
| Boundary-to-upper table | Standard declares a size word followed by entries. Entry +0 is the attribute word. Bits 15–13 select relative ancestor depth, 12–9 its link ordinal, 8–5 the local link ordinal, 4 an explicit upper region, 3 separate opposite-direction costs, and 2–0 the entry size in SW. Then come upper node, length, optional opposite length, optional region, time and optional opposite time. | Some stock nodes have a suffix after the last bounded field. The standard's size word and entry sequence do not yet account for every sampled Melco suffix. Word widths, cost encodings and values of the observed vendor variants remain open. The validator bounds these bytes as a whole. |

## Cost records and link IDs

The cost header stores size in SW at +0, record count with time at +2
and record count without time at +4. Records with time come first.
The observed base stride is 14 bytes, plus two bytes in the first
group.

| Offset | Bits or size | Cost record |
| --- | --- | --- |
| 0 | 4 bytes | Absolute link ID `A`. Bits 31–30 are the network representation qualifier and bits 29–0 the medium-wide number. The standard reserves number 0 and uses all ones in the number field for unspecified. |
| 4 | 2 bytes | Inclusive endpoint difference `B − A`. A zero difference represents one link number. |
| 6 | 15–13, 12–11, 10, 9, 8–0 | Upper-link existence range, traffic weighting class, toll, bypass, interior signal count. |
| 8 | 15, 14, 13, 12, 11, 10 | Forward allowed, reverse allowed, center line, crossing the opposite lane allowed, same cost in both directions, statistical cost present. |
| 8 | 9–7, 6–4, 3–0 | Lane/width code, link kind, road type. Profile-specific value mappings and cost weights remain open. |
| 10 | 15, 14–12, 11–0 | Unassigned high bit, length exponent `k`, magnitude. Length is magnitude × 4^k metres. The standard excludes magnitudes `FFE` and `FFF`. |
| 12 | 2 bytes | A local endpoint node ordinal. The standard prefers the forward start when both endpoints are local. |
| 14 | 15, 14–12, 11–0 | Optional time word. Unassigned high bit, exponent `m`, magnitude in units of 4^m tenths of a second. The standard gives `FFE` unknown and `FFF` infinite. |

Only the two access bits at +8 are understood well enough to author. The
MMM+ writer emits the sampled base `2A14` with them:

| Direction the record permits | Word at +8 |
| --- | --- |
| both | `EA14` |
| forward only | `AA14` |
| reverse only | `6A14` |

`6A14` is the word a verified control ended with when the forward bit of
a stock record was cleared, which fixes the base at `2A14` rather than the
standard's low bits alone (guest, one MMM+ installation). The roles of the
remaining base bits are unknown. The length word at +10 is authored as a
plain metre count with a zero exponent; a stock medium may encode the same
length with a nonzero exponent, and the readers here do not normalise the
two forms.

The display chain attribute uses bit 11 for an ID pair, bit 7 for
route target, bit 6 for omitted per-node differences and bit 4 for
route-calculation correspondence. The optional pair immediately after
the attribute is `u32 A, u16 (B − A)`. At an interior display node,
change bit 15 means the node-additional record carries a difference
from `A` immediately after the shape offset. If the chain omits
differences, each succeeding segment starts one ID after its
predecessor. Given consecutive segment starts `S` and `T`, the
first segment covers numbers `S…T−1`; the last segment ends at
`B`. Compare qualified IDs as well as number spans and use the
directed-link reverse bit to orient the matched geometry.

## Appending one routed connector

A connector between two existing interior route nodes fits without
moving any stock route record. The supported subset appends one directed
link row to the source node's block, one cost record at the end of the
timed cost group and one chain at the end of one display class. It
rewires the two display junction words that the new chain joins, and it
rebases the pointers of every display chain that moves behind the insert.
Cost ordinals, the other node offsets, the boundary coordinates and the
ancestor correspondence stay in place, so a stock route that crosses
the region keeps its links.

| Touched field | Encoding and scope | What the edit changes |
| --- | --- | --- |
| Node outgoing count | Node record bits 24–21, count minus one | Source node only |
| Directed count | Node header +4 and the rank row at +4 | Plus one |
| Node link offset | Node record bits 17–0, in SW from the link-frame start | Every node whose block starts after the inserted row moves by the row width |
| Directed link row | Six bytes on an interior owner, eight with the boundary region word | One appended row in the source block |
| Cost header | +2 timed count, +4 untimed count | The appended record is a timed record |
| Cost record | 16 bytes, `A` and difference 0 | Appended after the last timed record |
| Display chain | Chain attribute at +14, optional ID pair at +16 | One chain appended at the end of one display class |
| Display node word | Bits 31–30 kind, 21–9 class and chain, 8–0 arm | The two junction words gain the new chain and its arm |
| Display chain pointers | Road-frame-relative SW offsets from the node to its additional record, and from the additional record to the shape and optional regulation records | The new chain uses the road-frame base. The edit rebases these pointers in later chains by the amount they move. |

The connector grows the road frame by 58 bytes. Six zero bytes after
the road frame keep the following frames and the unchanged slot tail
64 bytes farther into the slot. The management record's basic and full
lengths both grow by two 32-byte blocks.

The direction of a display chain is a two-bit code in the shape
attribute word of its first shape record, bits 14–13: `01`
forward-only, `10` reverse-only and `00` both ways. On one level-1
region and its display parcel, 388 cost records matched their chains
with `01` against forward-only access, `10` against reverse-only and
`00` against access both ways, so the code and the cost record's
access bits at +8 agree in every case. Bit 15 of the shape attribute word
is clear in the same sample; its role is unverified, and nothing here reads
it.

The display node kind bits mark the chain arm: a first arm uses 1, a
last arm uses 2 and an interior point uses 0. A junction ring is
closed when every arm at that coordinate names the next arm and the
last names the first. Splicing a chain therefore rewrites the two
attachment words to point at the new chain and leaves the ring closed
through the new chain's own references.

Give the new link ID one number above the highest qualified ID used by
the region's cost spans and the parcel's chain spans, then check the
whole set again for a collision. The connector writes `A` as that
number with difference 0, so its cost span covers exactly one link.

Inserting the row and the cost record grows the region payload by the
row width plus 16 bytes. The distribution frame keeps its allocation:
subframes repack from the declared header end in frame-table order, so
the edit needs that many bytes of unused allocation. A frame with less
slack can move the connector to a region with room or omit the edit.

A chain whose span covers several cost records is drawn to the outer
nodes of the span. Only a chain whose span equals one cost record's
own span is drawn exactly end to end, which is the case the connector
writes.

## Coordinates and upper links

| Offset | Size | Node coordinate header |
| --- | --- | --- |
| 0 | 2 | Header length in SW. |
| 2, 5 | 3 each | Latitude and longitude grid widths in 1/8 arcseconds. |
| 8, 9 | 1 each | Latitude and longitude grid dimensions. |
| 10, 12, 14, 16 | 2 each | Grid table offset and size, then coordinate table offset and size. All in SW. |

The grid row gives south latitude and west longitude in two 24-bit
sign/magnitude fields. Each node coordinate word uses bits 31–24 for
grid row, 23–12 for X and 11–0 for Y. Add the unsigned coordinate
times the grid width divided by 4,096 to the grid origin. Route nodes
are quantized independently of the display parcel. Validate matching
coordinates within the applicable grid error and keep native IDs.

### How CU-P2006 Navi reads the grid

The header widths and origins above are what a decoder needs. CU-P2006
Navi does **not** use them when it maps a point into a region (`0x72578`,
called by the planner's nearby-link search `0x72D8C` and by the conversion
of route links back to degrees):

| Rule | Evidence |
| --- | --- |
| The frame of the mapping is the region **row bounds** in the REGION table, not the grid header. | Conversion object fields +0x10…+0x24 hold the row bounds of the queried region (guest memory). |
| One local scale serves both axes: `N = 8192 × lon_extent / 9600` at level 1, i.e. 4096 local units per standard cell of 4800 (lon) × 2400 (lat) 1/8″. | The guest held `N − 1 = 0x29C8` for a generated region of lon extent 12536: 12536 × 8192 / 9600 = 10697.4. |
| A node's local position is its grid row (cell) index × 4096 plus its 12-bit fraction, per axis. | Per-row offset tables `0x0000, 0x1000, …` in the region object. |
| Local units go back to degrees from a **cell-aligned** origin. | A generated region centred 2660 units east of a 4800 multiple put every route item 2664 units (0.092°) east of the stock positions of the same route. |

So a region the firmware can search and draw is **k × k standard cells**
(latitude extent = longitude extent / 2), its bounds sit on multiples of
the cell, and its grid declares exactly those cells with matching origins.
Stock level-1 regions are 2 × 2 such cells (the sampled Andorra region has
origins 43200 = 9 × 4800 and 1224000 = 510 × 2400). The level-2 standard
cell is 19200 × 9600, the stock level-2 grid width. `N = k × 4096` lives in
a signed 16-bit local coordinate, so k ≤ 7. A region that breaks the rule
still decodes and still routes, but the nearby-link search finds no link
near the vehicle and route links come back at the wrong position. The
route is then drawn nowhere and cannot be re-planned from the car.

Stock levels 4 and 6 use non-square grids (2 × 1 cells of 307200 ×
153600, and 1 × 2 cells of 1228800 × 614400). How Navi scales those was
not traced, so the writers refuse those levels.

`melco_nav_kiwi.common.route_grid` holds the rule: `STANDARD_CELL`,
`aligned_window` (the smallest aligned k × k window that holds an
extent), `regrid` (re-encode every node into the cell that holds it,
checked to move by at most one grid step) and `grid_problems` (every way
a frame departs from the rule, for validators). Negative coordinates use
the same sign-magnitude angles as the rows, and the alignment floors
towards −∞. That case has not been seen on a guest.

### Upper-node rows

The upper-node table begins with a 16-bit count and a 16-bit reserved
word. The role of the reserved word is unverified in the guest.

| Row offset | Bits | Observed ordinary upper-node row |
| --- | --- | --- |
| 0 | 15–12 | Ancestor adjacency count minus one, `F` unspecified. |
| 0 | 11 | End of the rows for this lower node. |
| 0 | 10 | Explicit upper-link mapping present. |
| 0 | 9–0 | No verified meaning. |
| 2 | 15–0 | Ancestor node ordinal in the corresponding ancestor region. |
| 4 | 15–0 | Upper-link displacement in SW. A fixed `FFFF` accompanies clear mapping-present in the sampled three-word rows. |

The row index in the link block is zero-based. Consecutive rows
refer to successive ancestors through the region management tree.
The packed link words use four four-bit fields from least-significant
to most-significant. The [MMM+ trace](../mmm-plus-hdd/routing.md#route-region-boundary-trace)
establishes which side each field indexes. A nibble of `F` is unmapped:
the validator skips it and counts no link for it
(`route_validate._validate`). Upper links can aggregate
multiple lower costs. The guest's choice to ascend or stay local is open.

## Evidence limits

A drive or HDD read identifies an address range. A request can include
alignment bytes and adjacent records. Prefetch during boot proves that
records reached the guest. Route arrows and an independent ID/span
join establish a stronger link to the selected geometry. Exact
internal search order, weights, treatment of optional fields and
route-writer acceptance require separate evidence.

The display join can be checked without the guest. Resolve each chain
of one parcel, match its qualified ID span against the region's cost
records and compare the chain's direction code with their access bits.
For a chain that covers exactly one cost record with the same span,
compare both chain ends with the two route node coordinates within the
route grid's own quantization. Chains that cover several records, and
chains whose spans belong to other regions, are expected in a parcel
and are not by themselves disagreements.

## Example seam join

For an invented pair of display links, let the first parcel store
`A=100, diff=0` and the second `A=101, diff=0`. Suppose their native
edge nodes resolve to one shared display coordinate. A cost record
with `A=100, diff=1` covers both display links. Follow its distinct
directed link rows to the outer endpoints. One row follows the
display order and the reverse row travels from the second parcel
toward the first. When the route endpoints have no region-boundary
bit, both route nodes are local to their route region. No extra
route node is required at the display seam.

The sampled stock routes on both profiles exhibited this exact
two-to-one relationship. Comparing only exact ID-pair equality for
individual display features would miss both seam arms.
