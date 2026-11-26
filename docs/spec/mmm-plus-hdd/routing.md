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

Peer discovery uses touching bounds plus region numbers named by the
stock and candidate links. Incoming links from regions outside the
discovered peers, references from lower levels, implicit upper-link
correspondence and proprietary payload contents remain outside this
check. Optional node suffixes and route extension frames are bounded
and reported. This command provides an ordinary MMM+ routing check.
Wide DVD region layouts require separate validation.
