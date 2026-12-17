# MMM+ installed routing

`P2006.SCE` assembles the install volumes into one logical
`REGION.KWI` target. The installed filesystem delivers the same
logical offsets through FAT32. The [routing record layout](../common/routing.md)
describes addresses relative to this logical file. The display chain
has its attribute at +14 and optional link ID pair at +16.

The checked target has levels −32, 6, 4, 2 and 1, with 59,555 table
rows including the dummy root. The management header is 70 SW. Its
byte +47 is zero, the 18-byte level rows use ordinary 16-bit counts
and the region rows are 24 bytes throughout. All 59,554 allocated
region frames tile from the end of the padded management table to
logical EOF. The local route frames use a 47-word distribution
header with an extra word after the frame table. That word's guest
role is unverified.

## Read-only guest check

CU-P2006 calculated a stock route chosen in the scroll menu. Two
adjacent display parcels meet beneath the drawn route. The
level-1 cost record at the crossing covers two consecutive link
numbers. Each parcel contributes one of those numbers and the
display endpoints share the same seam node. The two route endpoint
coordinates agree with the outer display endpoints within 1.7 m.
The seam is inside that one directed route edge in either direction.

The checked level-2 parent has a wider cost span enclosing the same
two link numbers. The route crossing's own level-1 endpoints have
no direct upper-node rows. FAT32 read tracing covered the management
header, the selected region record and its complete frame, the three
ancestor frames and both display slots. Independently reassembled
install-volume bytes agree with the installed slices. The region
reads took place before selection. The calculation added `0.2` reads.

## Generated two-parcel fixture

The routing fixture has a shared approach, a fork, a direct path
and a longer path, a merge, and a shared exit. Both alternatives
cross the same display-parcel seam. Each crossing has its own
shared GeoJSON endpoint ID. The independent graph check resolves
six display links to six route cost records and twelve directed links.

| Record | Fields emitted by the fixture |
| --- | --- |
| Parcel distribution | One four-byte region-list entry copied from each selected parcel. It names the shared level-1 region. The selected parcels keep their logical addresses and both indexed sizes are updated. |
| Road frame and chains | Route calculation level 1. One chain per GeoJSON line, with a zero ID difference and chain attribute bits 11, 7, 6 and 4 set. Same-node references address the emitted display class and chain index on either side. |
| Display node | Change word `0021` and a two-byte extension with link subtype 1. The fixture writes an ordinary shape displacement in each node-additional record. |
| Region header | Same ordinal, DSA and allocated span as the template. Four populated frames for nodes, directed links, costs and coordinates. The other frame entries are absent and the unused allocation is zero-filled. |
| Node and directed links | One rank, six ordinary nodes, twelve six-byte directional rows. Links address node and cost ordinals in this region. The reverse bit orients each edge relative to its display chain. The display seam is inside this one route region. |
| Cost and node coordinates | Six costs with time and the same absolute IDs as the display chains. The lengths come from the GeoJSON geometries. Each node has one compact coordinate on the template's route grid. |
| Turn restriction trial | The fork's node record increments its regulation count. Its link block adds `01 FF` after the outgoing entries. The first byte selects local incoming ordinal 0 and outgoing ordinal 1. The second gives the inter-link flag and unconditional traffic code `7F`. |
| Verified direction restriction | On the first direct chain, shape word bits 14–13 are `10` for reverse-only. The high survey bit is clear. The corresponding route cost clears forward access at +8 bit 15 and keeps reverse access at bit 14. |

### CU-P2006 route choice

Both runs booted an installed HDD copy. The destination was selected
with the cursor on the shared exit. The unrestricted run followed the
direct branch. The restricted run followed both halves of the longer
branch and returned to the shared exit. The two overview captures were
checked against the generated display geometry and absolute link IDs.
The frame reads covered the populated route records and both parcels.

The passing control and detour differ in two logical bytes, one in
the display shape and one in the route cost. Geometry and IDs agree.
A turn-record-only trial and a cost-only forward-access trial left
the direct path selected in this setup. The verified case uses the
same direction restriction in both layers. The guest's route search
order and the effect of the display direction bit in isolation remain
open.

Both layout-preserving optical pairs were reopened. The three
affected compressed map members and both manifests passed size and
checksum validation. Every edited logical span matched the installed
HDD payload. Guest routing was verified on the HDD copies.

The template continues to supply the other regions and coarse display.
The experiment is bounded to the generated graph. Neighboring routing
and long-distance paths need separate validation before reuse as a
general-purpose region replacement.

## Appended connector on a stock region

A connector can be added between two interior nodes of one level-1
region and delivered through an ordinary two-disc install pair. The
edit appends one directed row, one timed cost record and one display
chain, and rewires the two junction words that the new chain joins.
The [shared record layout](../common/routing.md#appending-one-routed-connector)
gives the field encodings and the direction-code evidence.

Because the appended row sits inside the source node's block, every
later node's 18-bit link offset moves by the row width. The row and
cost record grow the region payload by the row width plus 16 bytes,
and the distribution frame keeps its allocation. A region with less
unused allocation than that cannot take the edit; in the tested
region the subframes were repacked inside an unchanged allocation.

The source node gains one link slot. Both attachment node ordinals
and the existing cost ordinals stay in place. The edit supports nodes
without a boundary region word, an upper-node row or an opaque block
suffix. The new link ID is one number above the highest qualified ID
of the region's cost spans and the parcel's chain spans. The same
edit is also reflected in the parcel index, because the display
chain grows the indexed slot; the command appends the enlarged slot
and points the named management record at it.

The rebuilt pair passed a fresh CU-P2006 installation, including the
disc swap, the move from `UPDATE` to `MAP`, and a cold boot. All installed
targets matched the rebuilt disc payloads. The stock boundary
itinerary matched the stock guest's route overlay. The connector test
stalled during destination selection near the edited area. Selecting a
waypoint outside the edited parcel reached guidance calculation, which
also stalled. The decoded graph and optical readback agree on the edit.
Routing over the new connector remains unverified.

## Route-region boundary trace

A stock CU-P2006 cursor route crossed from one level-1 routing
region into a neighbor. The two regions share a level-2 parent.
Registration of the route overview against the indexed display
geometry matched the two consecutive display links at the crossing
within two pixels. The same overview also followed part of a later
link span with an explicit level-2 correspondence.

The crossing exposed four different node ordinals. Using invented
letters, the source region has interior node A and boundary node B.
The destination region has boundary node B′ and interior node C.
B and B′ have the same decoded coordinate, but their node ordinals
are local to their respective regions.

| Link row | Region word | Meaning |
| --- | --- | --- |
| B → A | Source region | Local link toward the source interior. |
| B → C | Destination region | The forward cross-region row names the other region's interior node. Its cost lives in the source region. |
| B′ → C | Destination region | Local copy of the forward span and access bits. |
| C → B′ | Absent | Local reverse row for that span. It confirms the cross-region destination by resolving the destination's boundary copy. |
| B′ → A | Source region | The crossing in reverse uses the other boundary copy and the link on the source side. |

The two display spans at the crossing remain distinguishable from the
separate approach span. The cross-region row does not have a literal
C → B reciprocal endpoint. To check it, resolve C → B′ using the
destination graph, the coincident boundary coordinate, the exact
qualified cost span and the opposite direction bit. Compare forward
and reverse access in the common display orientation.

The crossing's own boundary nodes have no upper-node rows. Farther
along the observed route, a level-1 span has matching level-2
endpoints and the same inclusive cost ID span. One endpoint uses
an explicit upper-link word, the other an implicit layout. In the
explicit layout, the **nibble position is the ancestor's link slot
and its value is the lower node's link slot**. For example, `FF20`
associates ancestor slots 0 and 1 with lower slots 0 and 2. `F`
marks an unused slot. A stock case has three lower slots and only
two upper slots, which distinguishes the two ordinal spaces.
An ancestor cost can cover several lower spans. Containment uses
the complete qualified link ID, not just its 30-bit number.

The full allocations of both level-1 frames and their common
level-2 parent were read before the guidance request. FAT32
readback matched all three allocations to the original install
pair. The projected overview and the decoded graph establish
the crossing and the available upper-level correspondence. The
guest's actual hierarchy traversal and the order in which it
examined edges remain open. Two later HDD reads overlap other
level-1 frames. Their role in the selected route is unverified.

### Read-only validation

```sh
melco-nav-kiwi validate-route-region disc1.iso disc2.iso --region LEVEL ORDINAL
melco-nav-kiwi validate-route-region disc1.iso disc2.iso --region LEVEL ORDINAL \
  --candidate replacement.kwi
melco-nav-kiwi validate-route-region disc1.iso disc2.iso --region LEVEL ORDINAL \
  --parcel SET BLOCK SLOT [--subslot N] [--display-tolerance METRES]
```

Use the level-local ordinal. The optional candidate is a raw
distribution frame whose size fits the selected region's allocation.
The command keeps the two images and the candidate read-only. It
validates frame bounds and tables, local node and cost references,
regulation selectors, boundary joins and mirrored access, ancestor
node references, and explicit upper-link cost containment. It checks
incoming crossings from the reported same-level peers. JSON reports
the checked counts, affected nodes, a sample of stock cost intervals
with no exact candidate counterpart, and the evidence limits.
Diagnostics use a nonzero exit status.

With `--parcel`, the check also joins that parcel's display chains to
the region. Every chain whose qualified span covers a cost record must
carry the same direction code as that record's access bits, and a
chain whose span equals one record's own span must start and end on
that record's two route node coordinates within the tolerance. Chains
whose spans belong to other regions are counted separately, and chains
that cover several records are only measured at their outer ends.

The function behind the command also takes a `patches=` overlay of
`(offset, bytes)` pairs, applied to the route target as it is read, so a
caller can check the image it is about to write rather than the one still
on disc. The install-pair build validates the replacement region and each
rewritten peer against the same overlay (`build_osm._gate`). It checks the
same regions after reopening the mastered pair. A failure in the preflight
stops mastering for that variant.

Peer discovery uses touching bounds plus region numbers named by the
stock and candidate links. Incoming links from regions outside the
discovered peers, references from lower levels, implicit upper-link
correspondence and proprietary payload contents remain outside this
check. Optional node suffixes and route extension frames are bounded
and reported. This command provides an ordinary MMM+ routing check.
Wide DVD region layouts require separate validation.

## Authoring a region from a network

`build-osm-install` replaces one level-1 region with a frame compiled from
a road network, and `add-route-connector` works inside a stock one. The
authoring subset writes four of the fourteen subframes and drops the
rest, because the upper-level, traffic and extension tables it would
otherwise carry still describe the stock graph.

| Frame entry | Authored content |
| --- | --- |
| Nodes | Header `9` in SW, then the node count, the directed row count and one rank. The single ten-byte rank row is `(node count, 0, directed rows, FC30, 7)`; the last two words keep the values every sampled region carries and their roles are unknown. Then six-byte node records: count minus one in bits 24–21 and the node's link-block offset in SW in bits 17–0. A node stores exactly that many rows, so its block has no unused slot to skip. |
| Directed links | Six bytes per row: adjacent node ordinal in bits 12–0 with bit 14 (`4000`) set, the cost ordinal in the next word, then the direction word: `F` in the continuation field (bits 12–9, "none") with the bearing in bits 8–0, plus `2000` on the row that runs against its display shape. The cost field is fifteen bits wide and every sampled ordinal fits in twelve. Bit 14 marks 2.2% of stock rows (`38961` of `1759781`) and is not a boundary marker; its role is unknown, and the writer sets it because the accepted frame carries it on every row. |
| Costs | Header `3` in SW, the timed count and an untimed count of zero. Each record is the sixteen-byte timed form: absolute link ID, a zero difference, the word `0800`, the access word, the length in metres, the local start node and the length again. |
| Coordinates | The template's own grid rows are reused; only the sample count and the samples change. One `u32` per node holds the grid row in bits 24–31 and one twelve-bit fraction of that row's width per axis in bits 12–23 and 0–11. One LSB is 1/4096 of the row's width, and a position that does not fit any row is refused. |

The cost access word is the one field whose value a unit has been
observed to act on. The authoring subset emits `2A14` plus `8000` for
forward travel and `4000` for reverse travel:

| Direction authored | Access word |
| --- | --- |
| both | `EA14` |
| forward only | `AA14` |
| reverse only | `6A14` |

`6A14` is the word the verified one-way control ended with when its
forward bit was cleared, which is why the base is `2A14` and not `0A14`.
The remaining base bits are inherited from the sampled records and their
roles are unknown; only bits 15 and 14 are understood.

A region frame the writer produces is otherwise the ordinary one: a
47-word header whose size, ordinal and practical code come from the
template, four live entries in table order and zero fill to the
template's allocation. The region table row is never rewritten, so the
bounds, the parent, the child range, the DSA and the allocated span stay
as the stock media had them, and the region ordinal in the frame must
match the row that points at it.

Three invariants follow from that and are checked:

- the authored network must fit the allocation the template region
  occupies, or the writer refuses it rather than moving a neighbour;
- every authored coordinate must fall inside one of the template's
  coordinate grid rows;
- the two display parcels must name the same region ordinal the writer
  replaces, because the parcel's region row is what selects it.

What this subset does not carry, and therefore cannot join: upper-level
node and link rows, the traffic subframe, the road-reference subframe,
any of the five extension subframes, and the node suffixes that follow
the bounded fields. A route that leaves the replaced region, or one that
relies on a turn restriction, is outside it. Whether a unit accepts a
region whose upper-level tables are absent rather than empty has only
been observed for a network that stays inside the region.

## A generated region with its own bounds

The subset above inherits the template's row bounds and grid, which on
stock media already follow the
[standard-cell rule](../common/routing.md#how-cu-p2006-navi-reads-the-grid).
A greenfield payload whose level-1 region covers a whole generated area
(the test payload) has to set both itself.
`melco_nav_kiwi.common.route_upper.add_upper_level`, also available as
`melco-nav-kiwi add-route-upper-level REGION.KWI OUT`, does that and adds
the parent network the planner needs for long routes:

| Step | What is written |
| --- | --- |
| Bounds | Level 1 becomes the smallest cell-aligned k × k block of 4800 × 2400 cells around the old row bounds (5 × 5 for the test payload). Its level-2 parent becomes the aligned 2 × 2 block of 19200 × 9600 cells from the same corner. |
| Grids | Both frames get grids of exactly those cells, and every node is re-encoded into its cell. Positions move by at most one grid step: 1/4096 of a cell, about 4 m on level 1. |
| Level-2 network | The parent frame becomes a mirror of the level-1 graph: same nodes, rows, cost IDs and positions, with the parent's frame ordinal. |
| Upper-node rows | Each level-1 node: flag bits 29–27 = 1, the two-byte row index after its directed rows and regulations, and the row `[(degree − 1) << 12 | 0x800][own ordinal][FFFF]` (implicit mapping). Every cost record gets `upper_levels` = 1. |
| Siblings | Empty level-1 regions under the same parent (the dummy `(1,1)` of the generated table) move into a free level-1 cell of the parent. A sibling that carries a network is refused. |
| Layout | Frames are laid out again in table order and trimmed to their last 32-byte block. Every row's DSA, block count and bounds are rewritten, and the file is padded to whole 2 KiB sectors. Every frame is decoded again before the file is returned. |

Without level 2, a 20 km route across the test payload ends with `Stat(3)`: the
level-1 expansion runs 664 iterations and each search pass stops at trace
line L1041 = FF. With the mirror it calculates. Stock media use sparser
level-2 networks with their own spans: a level-2 cost span encloses the
level-1 spans it summarises, and 437 of 879 sampled level-2 costs have a
non-zero difference. Their upper rows map link slots explicitly. The
mirror is a working first version, not a copy of that design. The
automatic `mode 10` re-search every 90 s ends in `Stat(3)` on the stock
disc as well (stationary emulated vehicle), so it is not a data fault.

## Boundary rows after a replacement

A level-1 region is replaced, not extended, so the nodes the template
frame carried are gone. A same-level peer whose bounds touch the region's
can still hold a boundary row — the eight-byte row a boundary node owns,
whose last word names another region — that names the replaced region's
ordinal and one of those nodes. That row would send a route into a node
ordinal the new frame does not have, so `common.route_boundary.detach`
removes those rows before any image is written.

| Step | What it changes |
| --- | --- |
| Row | The named row goes; every row the node keeps stays byte-identical, so its block still holds exactly the number of rows its record declares. |
| Degree | Node record bits 24–21 drop by the number of rows removed. That field stores the count minus one. |
| Directed counts | The node header's word at +4 and the rank row's directed count at +12 drop by the same number. A peer with more than one rank is refused. |
| Regulation entries | A two-byte entry whose selector byte names a removed slot is dropped whole, and the selectors above it shift down one. The second byte is copied, never read. |
| Explicit upper-link mapping | Each removed lower slot becomes `F`, and each surviving lower slot shifts down by the number of removals before it. A changed slice is appended and its word offset is written in the upper-node row. Shared slices keep their original bytes. |
| Implicit upper-link mapping | The old lower slot matches the ancestor slot if the cost's upper-level range reaches that tier. If removal changes those associations, write explicit selectors and set bit 10 of the upper-node flags word. An unspecified ancestor degree is refused. |
| Offsets and packing | Each node's link-block offset in bits 17–0 is rewritten to where its block now starts, and `common.route_author.pack_frame` repacks the frame inside its original allocation, so the region that follows never moves. |

Cost records, coordinates and the region table row are not touched. The
validator keys a boundary join on the boundary node's coordinate, the cost
ID, its difference and the direction (`route_validate._boundary_index`),
so moving a coordinate or a cost would break a join the peer still needs.

Measured on the template pair: the probe region leaves 118 such rows from
four of its eight bounds-touching peers, naming 102 distinct stock node
ordinals. The repair removed those 118 rows from 118 nodes and dropped 36
regulation entries. The same build rewrote 30 explicit mapping rows and
materialized 14 implicit mapping rows across the repaired peers. The
validator reported no issues in the authored region or any of the four
peers before mastering and on optical readback.

A peer's road now dead-ends at the peer. The replaced region no longer
describes that ground, so the removed row has nowhere to lead. Marking it
erased instead — bit 15 of its first word, which the reader already skips
— would be honoured, but no stock row uses that marker (0 of 1,759,781
sampled rows), so physical removal keeps the format's own convention: a
node holds exactly its stored number of rows.

The repair runs before the build validates, and its patches are part of
the overlay the gate reads (see
[read-only validation](#read-only-validation)).

## A network split into standard cells

A payload larger than one region (a city with its surroundings, then a
country) splits the network on the standard grid instead of stretching one
region over it: one level-1 region per 4800 × 2400 cell (10′ × 5′), one
level-2 region per 19200 × 9600 parent, one level-4 region per 76800 × 38400
and one level-6 region per 307200 × 153600 cell.

| Element | Rule |
| --- | --- |
| Seams | A road that crosses a cell border is cut at the border. The two halves share one boundary node, placed exactly on the border and stored first in each frame, and each half owns a boundary row naming the other region and the node there. |
| Costs | A cost spans consecutive display link IDs (ID and difference), so a cut never renumbers a link: each half keeps the IDs of the display pieces it covers. |
| Contraction | Two costs of one cell join at a node that only they touch when the first ends there, the second starts there, their IDs run on and they share direction, class and road type. |
| Node budget | A level-1 frame stores node ordinals in 13 bits (8191). Cells keep at most 8000 nodes. |
| Link budget | A cell keeps at most 3200 costs, so its display level-1 parcel can carry a link for each of them (below). |
| Thinning | A cell over either budget leaves out `service`, `living_street`, `unclassified`, `track`, `road` and then `residential` ways, in that order, contracting again after each step. The display keeps those streets. A destination on one snaps to a kept road, and the level-0 approach legs at both ends of a route still use them. |
| Upper levels | Each region of levels 2, 4 and 6 keeps the richest road set that fits its node budget (below). Each joins its own links where only two of them meet and the IDs run on, so one upper cost spans several level-1 costs (see below). |

Stock media make the same trade in dense centres. A sampled city-centre
cell routes over 1,699 costs and 1,197 nodes. Most of its display class-1
chains are display-only: the route-target bit is set and the
route-correspondence bit is clear.

### Upper levels

Stock spans grow with the level. In one sampled level-4 region, 926 of the
2,287 costs have a difference of five or more. The level-6 cell holds 3,438
nodes for an area of 10°40′ × 5°20′. A node has one upper-node row for each
level above that keeps it: a sampled city level-1 cell has 109, 62 and 45 nodes
with one, two and three rows. A cost's `upper_levels` counts the levels
above whose network contains it.

The generated levels follow that shape:

| Element | Rule |
| --- | --- |
| Membership | Each region of a level takes the first road set of its list whose network fits 4,600 nodes, just above the largest stock upper region (4,595); the row field would allow 8,191. Level 2: `motorway` to `secondary`, then to `primary`, then `motorway` and `trunk`. Level 4: the same, with the `primary` roads that carry an E-road `int_ref` before `motorway` and `trunk`. Level 6: `motorway` to `primary`, then E-road `primary`, then `motorway` and `trunk`, then `motorway` alone. Link roads come with their class; a link road with an end no other road of the level reaches is left out, repeatedly. Each level selects from the level below, so the sets nest. A dense region steps down, a sparse one keeps the full set: the choice depends on density only. Stock shows the same pattern, keeping from 4.5 % to 67 % of its trunk and primary length at level 6 depending on density, and every motorway. |
| Joining | Two links of a level join at a node that has only them on that level, when the IDs run on and the direction, class and road type match. Level 2 joins only inside one level-1 cell. Levels 4 and 6 join inside their own cell and inside the display parcel that draws them (display levels 3 and 5); display parcels are not aligned with route cells. |
| Upper rows | A non-boundary node gets an implicit row for level 2, then level 4, then level 6, stopping at the first level that does not keep it. The row names the twin node, and its `adjacent` count is the twin's row count. |
| Slot order | Rows at a node are ordered by the level-1 cost at the node's end of each link, on every level. The level-1 rows whose cost reaches a level then line up with that level's rows, which is what the implicit mapping requires. |
| Cost `upper_levels` | The number of levels above whose chosen network holds the cost. |

Display level 2 draws level-2 costs, display level 3 level-4 costs and
display level 5 level-6 costs. Each cost becomes a link that starts at the
cost's first ID and is never joined to the next one. Roads a display level
draws but its route level leaves out take the links of the highest level
below that holds them.

In the small test payload (3,501 level-1 nodes; 784, 617 and 255 on levels
2, 4 and 6), a 30 km route across it calculates and
is drawn at the 1 km to 15 km scales. Without the upper levels the coarsest
scales draw nothing.

### Coarse display chains carry cost starts

Navi draws the calculated route at the 500 m scale and coarser from the
coarse display parcels, not from the route geometry. The route items the
map receives (`MPR_RouteData::SetRouteData`) are one level-0 approach leg at
each end and level-1 items between them. Each level-1 item names its region:
the cell bounds, the frame's ordinal, offset and size. Drawing at these
scales depends on the display chains of that cell carrying the costs' first
link IDs.

In a stock dataset, every link ID carried by a coarse display chain is the
first ID of a route cost:

| Display level | Cost level the IDs start |
| --- | --- |
| 1 (500 m, 1 km) | 1 |
| 2 (2.5 km, 5 km) | 1 or 2 |
| 3 | 4 |

A coarse chain therefore holds one link per cost. Its IDs skip numbers, so
attribute bit 6 is clear, `link_id_b_diff` is the last link's displacement
and every interior node carries its own displacement (change flag
`8000`). For example, the displacements `1, 2, 6, 9, 10, 22, 30` give
`link_id_b_diff` 30. Roads without an upper-level cost continue across a
node where no other road drawn at that level meets, keeping their first
cost's ID.

When a display parcel has no link for some of a region's costs, the
route in that region is not drawn at those scales. The level-1 drawing is
complete only when the display parcel holds every cost of the cell.
Measured on a city build before the link budget: the centre cell held
6,144 costs, and its display level-1 parcel overflowed the 64K-word road
block and left out its lowest class. That cell drew nothing between the
level-0 approach legs, while the neighbouring cell drew its part. Stock
has 92 % of the same cell's costs starting a display level-1 link.

A display link takes about 18 words, measured over 64 generated level-1
parcels. When a parcel still overflows, the builder leaves out
display-only roads first, lowest class first. Next it joins links across
undrawn junctions. It drops routed links only as a last resort, and the
build reports when it does.
