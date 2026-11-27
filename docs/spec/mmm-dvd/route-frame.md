# NA VNS route frame codec

The codec decodes and re-encodes the 46-short-word route distribution
frame. `RouteTable` reads the extended region table.

## What the frame is

A frame is the `blocks * 32` byte range a region row points at, through
either the DSA at row +18 or the logical offset
`(DSA >> 8) * 2048 + (DSA & 63) * 32`. Everything inside it is relative to
the frame start. On this disc the level-1 header is 46 short words; a
frame whose ordinal reaches the 16-bit sentinel uses a 49-word form and
**this codec refuses it** rather than guessing, which excludes about 18 %
of the level-1 frames (2,084 of 11,447 sampled) in the measured sweep.

| Slot | Content | Codec |
| --- | --- | --- |
| `nodes` | header, one rank row, one 6-byte record per node | decoded and written |
| `links` | 6-byte rows, 8-byte on a node with bit 25, then bytes the codec carries | rows decoded and written, the rest carried |
| `costs` | header, a timed group of 16-byte records and an untimed group of 14 | decoded and written |
| `coordinates` | header, grid table, one 4-byte sample per node | decoded and written |
| `upper_nodes`, `upper_links`, `traffic`, `statistics`, `road_reference`, `ext_0…ext_4` | — | carried verbatim |

The bytes after the last row of a node's block are carried as part of that
node: on a stock frame they hold the node's regulation selectors, its
upper-node index and, on 21 of the sampled 874 nodes, a table whose length
varies between 4 and 34 bytes.

Subframes are laid out in slot order and a frame may start a few zero
bytes after its predecessor — the sampled frame leaves 20 bytes before
`extension_2`, which is how that subframe reaches a 32-byte boundary. The
codec records each gap's length, requires the bytes to be zero, and
refuses a nonzero gap rather than reproducing it. Bytes past the last
subframe must be zero up to the allocation.

## Companion table and rank row

The sampled level-1 frames contain `extension_2`. Its size is six
bytes per cost record plus an 18-byte preamble. The codec preserves
the raw bytes. The meaning of each record remains open.

The first three rank words give the node count, boundary-node count,
and directed-row count. The encoder checks all three against the
frame. The sampled frames omit the upper-node slot when it has no rows.

## Boundary nodes

Measured on one sample — every level-1 row of a single retail disc, 80,123
frames:

* **Every level-1 frame carries at least one boundary-flagged node**, a node
  whose flag word has bit 25 set. The smallest stock frames carry exactly
  one, and the rank row's second word counts them.
* **A boundary node's link rows are eight bytes**, not six: the extra word
  at +6 is the ordinal of the region the row's target ordinal is defined in.
  A row that stays inside the tile names the tile; a row that leaves it
  names the neighbour, and its target ordinal is that region's, not this
  one's.
* **Every boundary node sits exactly on the tile's bounding-box edge**, and
  at least one of its rows crosses into the neighbouring region.
* **The neighbour holds the mirror**: a node at the same coordinate, with
  its own rows describing the same roads, and its own cost record for each
  shared road carrying the same link number and the same length. The pair is
  consistent because it describes a point on the seam, which belongs to
  neither tile alone.
* **Allocation slack is limited.** The largest trailing gap observed in
  the sampled frames is 30 bytes. A boundary edit must account for both
  regions' allocations and incoming references.

The requirement for a boundary node in a generated frame remains
unverified in the guest.

## What it proves

`decode_route_frame` followed by `encode_route_frame` reproduces the whole
allocation, padding included, for every sampled frame the codec accepts:
9,363 level-1 frames from the sampled DVD, all byte-identical. The test
suite repeats this on a spread of whole frames of a privately supplied
image (`MELCO_NAV_KIWI_IMAGES`) and, with generated media only, on frames
packed field by field by the test helper.

A corrupted frame is refused, not repaired: the node count, the directed
row count, the rank count, the first block offset, the block order, a cost
group's size, a row's cost ordinal, a coordinate on a missing grid cell and
nonzero fill each raise `RecordFormatError`, and any header size other than
46 raises `UnsupportedRecord`.

The consistency checks the codec makes:

1. the header is 46 words and the ordinal equals the region row's;
2. every present subframe follows the previous one, ends inside the
   allocation, and fills its declared length in words;
3. node block offsets are ascending, the first is zero and the last block
   ends at the link subframe's end;
4. the rank row's first three words equal the node count, the boundary node
   count and the directed row count;
5. `6 + 16 × timed + 14 × untimed` equals the cost subframe length, every
   row's cost ordinal is inside it, and every cost record names an endpoint
   that owns one of its rows;
6. the coordinate table holds exactly one 4-byte sample per node, on a grid
   row the subframe itself declares.

## Reading it back

`RouteTable` walks the management header, the level rows and the 24- or
28-byte region rows, and refuses a layout it cannot prove: the profile
byte, the level record sizes, the order of the levels, the wide count form
at the finest level, the 16-bit table block count against the walked row
size, and the table's own span against the file. It answers two questions a
writer needs: which level-1 row holds a box, and what bytes its frame
occupies.

`route_path.shortest_route` walks a decoded frame. A directed row may be
travelled when its own direction is allowed: the row that follows the
display shape needs the forward bit of its cost record, the row flagged as
the reverse needs the reverse bit, and an edge costs the record's length in
metres. The model applies the two access bits to the stored directed rows.
Guest behavior for one-way movement on this DVD remains open.
