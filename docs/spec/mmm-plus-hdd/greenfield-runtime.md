# What a generated map needs at runtime

A map built from OpenStreetMap alone, with no stock records, has to
satisfy more than the readers in this package check. This page lists the
runtime requirements found on the CU-P2006 (`CUP2006.SHx.ORG_v00002104`)
with a generated install of a small test country. Each was found from a Navi crash or
error, confirmed against the EU-2250 stock pair and then fixed in the
generated files. Addresses refer to `Navi.exe` unless stated.

All integers are big-endian. `SW` means a 16-bit word.

## Map coverage record

Navi decides whether a position lies inside the map with a coverage
record in `PAR_MNG.ME`. The loader (0x2C2A8) takes `ALLDATA.KWI`
management record 34, the one that names `PAR_MNG.ME`, and reads its
u16 at +4. That value times 32 is the record's byte offset in
`PAR_MNG.ME`. An offset of 0 is rejected. Nothing else reads this field.

| Offset | Size | Field |
| ---: | ---: | --- |
| 0 | 2 | Polygon point count `P` |
| 2 | 2 | Rectangle count `R` |
| 4 | 8 × P | Points, latitude then longitude |
| 4 + 8P | 16 × R | Rectangles: minimum then maximum (latitude, longitude) |

Each coordinate is a 32-bit sign-magnitude value in 1/2048 arc-seconds
(1/256 of the usual 1/8″ unit); Navi shifts it right by 8 and multiplies
by 125 to get milliseconds. In memory the pair is stored as
(longitude, latitude). The test (MapManager virtual 49, 0x2220C) first
tries the rectangles (0x69ED4). If none contains the position, it runs
a point-in-polygon test (0x69C6C) that reads the first point before
checking the count. **An empty polygon therefore crashes Navi** (access
violation at 0x69CB0) whenever the position, for example the stored
startup position, lies outside every rectangle.

Stock places the record directly after the distribution header. Its
+4 equals the header length rounded up to 32 bytes (EU-2250: `0x09DE`,
80,832; 13 points and 3 rectangles outlining Europe). Declare more than the
authored extent: see [Disclaimer timing](#disclaimer-timing) for what
happens when the map starts outside the record. A generated file
whose index tables start right after the header can instead append the
record and point +4 at it. A closed five-point
ring plus one rectangle around the authored extent is enough.

Navi reads `PAR_MNG.ME` in 4 KiB pages. A file that ends inside a page
produces `NFile::Read() DataError` when the last page is read, so pad it
to a multiple of 4,096 bytes.

## Parcel frame table

An absent frame is `FFFFFFFF` with size 0. A real offset with size 0
makes the reader fetch at offset − 2 and crash (0x47F56). A writer that
removes every record from a frame has to write the absent form.

## Zone dictionary (`IDX\ZDICZONE.IDX`)

Each of the nine language units starts with the search detail record.
Field `f[k]` is the u32 at unit + 20 + 4k (`kiwi_search.zdic_units`).
`f[3]`, `f[5]`, `f[14]` and `f[16]` are not sizes. They are word offsets
from the `SRBT` record at unit + 16 to the catdef, catdata, finddef and
finddata entries that follow the title. All nine stock EU units satisfy
this. The zone lookup (0x6A57C) follows `f[5]` to the catdata entry and
`f[16]` to the finddata entry, so a wrong value sends it outside the
file. A shorter title moves the entries, and these four fields with
them.

The sizes follow `encode_zdic`: `f[2]` and `f[13]` are definition-record
counts × 8, `f[4]` is the catdata size (2 + 5 × SELN), `f[9]`, `f[10]`
and `f[11]` are the l1 size, count and offset (whole table from 0),
`f[15]` is the finddata size, and `f[17]` and `f[18]` are the largest
leaf size and leaf count.

## Zone tables (`ZONZSEL.IDX`, `ZONZSRC.IDX`)

When Navi can't open these at startup, Destination → Address shows "A
read error has occurred". `ZONZSEL` (`DFSR/SRSZ`, the country picker) is
one frame. Its catdata starts with VDID u32, DESL u16, SFTO u32, SFBO
u32 and SELN u32, followed by 12-byte zone records (BFRL, NFRL, SZCD,
then the name, ruby and TPNM strings). `ZONZSRC` (`DFSA/SRZN`) holds five
frames: address, POI, intersection, and ZIP for address and for POI.
Each frame's catdata is SELN u32 followed by 24-byte records (SZCD u8,
DCFN u8, NXKD/NXFN u16, NXST u32, then the 16-character target file,
for example `IDX\SADSR001.IDX`). `INDEXDAT.KWI` addresses each
`ZONZSRC` frame by word offset, in the u32 before the
`IDX\ZONZSRC.IDX` name. The area and street keys of zone *n* (SZCD *n*)
use the high byte 2 × *n*, so zone 1 uses `0x02`.

## Address search (`IDX\SADSR001.IDX`, `IDX\SADINF01.IDX`)

`SADSRnnn.IDX` is the address search for zone `nnn`. It has three DFSR
units:

| Unit | Record | Content |
| --- | --- | --- |
| 0 | `SRMX` "STREET ADDRESS" | every street of the zone, name `STREET<TAB>CITY` |
| 0 | `SRHA` "CITY" | city records: `ARCD` key, search key, `NXST` to the city's tree in unit 2, `RLXY` |
| 2 | `SRMX` "STREET ADDRESS / CITY" | one prefix tree and street list per city |
| 3 | `SRT1` "ADDRESS RANGE" | house-number ranges, each pointing at a `SADINF01` record |

A street record is: BFRL and NFRL (word links), `FGFZ` `FF`, `STFG`
`3F 00 00`, `STID` u32, `NXKD/NXFN` `0x51`, `NXST` u32 (word offset of
its first range in SRT1), `NXCT` u32 (range count), then `LGNO` and the
name, padded to even. Alternative readings of a street (`MAJOR,AV.`
for `AVENUE MAJOR`) are separate records with the same `STID`,
`NXST` and `NXCT`. A city record is: BFRL and NFRL, `ARCD`, `MXKY` u32,
`FGFZ` `FF`, the key (length + Latin-1 characters), `STFG` `0x27`,
`NXKD/NXFN` `0x41`, `NXST` u32 and `RLXY` (`0x60` + 3-byte latitude +
3-byte longitude in 1/8″). Article names are filed twice, for example
`LA VILLE` and `VILLE,LA`.

A range record is 18 bytes: BFRL, NFRL, `POIO` u32 (word offset of the
target in the `SADINF01` data frame), `POIC` u16 = 1, `FGSA`, `STAD`
(`20 FF FF` for no numbers, `20 a b` for a house-number pair), `ARCD`
(count 1 + u32) and `STFG` 0. `FGSA` and the whole `STAD` must equal the
target record's (`kiwi_search.poio_check_sad`). Stock streets have either
one no-number range (`FGSA` `0x80`) or only house-number ranges, never
both. Stock never uses `POIO` 0.

Catdata is a prefix tree. A node is `FNST` (word offset of its first
record), `FNCT` (record count), `FNLT` (0, street layers only) and
`SELN`, followed by `SELN` choices of key byte, `NEXT` u32 (word offset
from the catdata start) and one pad byte. These rules rebuild the stock
SADSR001 city layer byte for byte and the street layers node for node:

* Records are sorted by the accent-folded key, ties broken by raw
  Latin-1 bytes.
* A node's children group its records by the folded next character.
  Every literal character in a group is a choice that leads to the same
  child (`CASA` and `CASÀ`), except at the root, which offers only the
  plain letter.
* A node that becomes unique (count 1 under a parent with at least two
  records) gets one more character level if its parent has two or more
  child groups. That child, and any child of a node that is already
  unique, is a leaf.
* Nodes are laid out breadth first. The per-city trees of unit 2 are
  concatenated in city order, and each city's `NXST` names its root.

Stock also appends one extra record per street whose name starts with
an accented letter, reachable only from a raw-letter root choice. The
generator leaves this out.

The unit headers, record titles and definition frames are the same for
every zone. The generator copies them from
the stock file and recomputes every offset, size and count. City,
street, coordinate and link content comes only from OSM: settlements and
streets from `address-source.json`, house-number targets from the
pipeline's `SADINF01.IDX`, and one new no-number target per street
without numbers, placed at the street's midpoint with the nearest
emitted link ID. On the unit this gives
Country → City → Street → Number and Information with the OSM
coordinates: a house number reads the position of its OSM node.

## Background areas at level 0

The stock level-0 parcels of the test country carry only built-up areas (kind
`0x140`): one or two coarse outlines per parcel with 14 to 74 vertices,
an occasional park, rivers as lines, and no forest, scrub or rock
polygons. Mountain cells without built-up land have no parcel. A direct
OSM conversion produces dozens of saw-toothed landcover polygons per
parcel. These come from stair-stepped landcover imports, then vertex
simplification, then clipping.

The generator keeps every area class but generalizes it, at
every level (level 0 in `0.1`, levels 1 and up in `PARCEL.KWI`):

| Kind | Treatment |
| --- | --- |
| `0x161`, `0x163`, `0x164`, `0x166`, `0x16C`, `0x16D` (wood/forest, orchard, scrub/heath, farmland, wetland, sand) | softened hard: close 70 m, open 45 m, blur 35 m, keep ≥ 2 ha; built-up, park and water are cut out as holes |
| `0x140`, `0x142` (built-up, industrial) | merged: close 45 m, open 25 m, blur 15 m, keep ≥ 1 ha |
| `0x141` (park, grass, meadow) | close 25 m, open 15 m, keep ≥ 0.5 ha |
| `0x122` (water) | close 10 m, no opening, keep ≥ 300 m² |
| `0x123` water areas | dropped |
| `0x123` water lines (levels 0 to 2) | replaced by the OSM `waterway=river` ways; streams dropped |

The polygons of each (slot, kind, scale) group are rasterized at 512
cells per parcel side and edge-padded so that tile edges don't erode.
The mask is closed, opened, blurred and thresholded. Radii are given in
metres, with floors of 3 cells for close and blur and 2 cells for open,
so that coarse levels smooth too. The outlines are then traced,
smoothed (three Chaikin passes) and simplified (Douglas–Peucker).

The frame has no hole construct, so a hole is spliced into its outer
ring through a zero-width bridge (out and back along the same edge
between the closest vertex pair). A raster keyhole cut shows on the unit
as a white slit, so it isn't used. Named areas are smoothed one at a
time and keep their name pointer. Points, POIs, labels and the shield
tail stay byte for byte. Each changed parcel is appended to its file,
and its slot address, whole size and basic size are rewritten (basic
size at +20 on level 0 and at +8 on other levels).

## Street names under the cursor

The cursor bar takes the street and settlement from the parcel's
guidance frame, not from the road chains. The generator joins every
chain to its OSM edge through the chain's link ID and writes one basic
record per chain start, with the road-name table `r<TAB>REF`,
`s<TAB>STREET`, `8<TAB>SETTLEMENT` and `0<TAB>CC<TAB>COUNTRY` (ISO code and name). It
also sets node-additional `0x2000` offsets and flag `0x0080`. The
guidance frame follows the main part at a 32-byte boundary, located by
header +28 (DSA) and +32 (32-byte block count). The slot's basic size
covers the main part only. Because the road frame grows, every slot's
leading word (the previous slot's road-frame end in SW) is recomputed.
On the unit the cursor bar then reads `STREET, SETTLEMENT`.

## Routing

The generated `REGION.KWI` carries one level-1 route region
(4,077 nodes, 9,556 directed links, 4,778 cost records). Its cost link IDs
cover 4,996 of the 5,033 display link IDs. On the unit, with level 1
alone, a short route (about 100 m) calculates (`OnRouteCalcStatEvent
Stat(2)`, "Indicated route"). A route from town A to town B, about 20 km
away, fails with
`Stat(3)` and "There is a problem with the route calculation".

The planner keeps a line-numbered trace that never reaches the debug
output. The helpers at 0x3122E4 to 0x312400 pass (buffer, size, source
line) to a logger method; a QEMU plugin hooked at those calls prints
every record. With level 1 alone, the level-1 expansion runs 664 iterations
(L17024). Each search pass (L5111 = 1, 2, 3) then ends at L1041 with 0xFF,
before L5052 → L5005 → status 3.

Two rules fix long routes, and both are now part of the package:

1. **A level-2 parent network.** Level 2 mirrors the level-1 graph, and
   every level-1 node gets an implicit upper-node row naming its twin
   ([generated region](routing.md#a-generated-region-with-its-own-bounds)).
2. **Standard-cell regions.** CU-P2006 maps points into a region with the
   region row's bounds, one scale for both axes and a cell-aligned origin
   ([how Navi reads the grid](../common/routing.md#how-cu-p2006-navi-reads-the-grid)).
   Level 1 becomes the smallest aligned k × k block of 4800 × 2400 cells
   (5 × 5 for the test payload) and level 2 an aligned 2 × 2 block of 19200 × 9600
   cells. Both grids declare exactly those cells.

`melco-nav-kiwi add-route-upper-level IN OUT`
(`melco_nav_kiwi.common.route_upper`, `common.route_grid`) writes both.
Its output for the test payload is byte-identical to the REGION.KWI
verified on the unit.

### How the routing rules were found

Rule 1 came from the planner trace. Rule 2 came from running the
**stock** EU-2250-01 install and the generated payload through the same
key script with the same hooks ([method](#differential-method)):

* Route items. The map receives a route through
  `MPR_RouteData::SetRouteData` (0x4B62B8). Hooks at 0x4B6502 (item
  coordinates in 1/1000″), 0x4B651E and 0x4B6528 list each item. Stock
  gives 89 items from the car to town B.
  With the mirror alone, the generated route came as **one** item of 541
  links: the search had climbed to level 2 at the start node. Nothing
  was drawn, because `MPR_RouteArwMakeThread::RouteArwMake` (0x517014)
  takes the 0x51B944 branch and never reaches `SetArwData*`.
* The planner's nearby-link search (0x399560) boxes the vehicle position
  (radii 1000, 4000, 8000; the box is ±radius/2) and asks the level-1
  region for node-to-node segments (0x39E650 → 0x3BF7F8 → 0x72D8C). With
  the copied grid (one 1548″ × 1008″ cell, 19″ off the bounds) it found
  none. The guest's scale word, `N − 1 = 0x29C8`, gave the formula.
* With a centred 4 × 4 window, the search found 50 candidates, but every
  route item came back shifted by +0.092° / +0.047°: 2664 units, the
  window's west edge modulo 4800. Aligning the window to cell multiples
  gave 242 items from the car to town B, and the route draws at every
  scale. An 8 × 8 level-2 grid under the template's Europe-sized bounds
  gives N ≈ 105000, which overflows 16 bits and breaks even the first
  calculation.
* The automatic `mode 10` re-search every 90 s ends in `Stat(3)` on the
  **stock** disc too (stationary emulated vehicle, MatMode 4). It is not
  a data fault.

### Guidance creation across parcel edges

The route to town B then drew, but showed "Indicated route" where stock
shows the street name, and no voice prompt played. A
whole-program profile (every Navi function entry with its return
address, from the first `RouteCalcRequest` on) and a walk up the stock
call graph from what the generated run never executed located the
branch point:

* The planner state loop (0x30DE38) calls the guide-link creator step
  (`vt+0xB4` = 0x3CB530). Stock: ten results of 0, each followed by a
  guide-point creator pass, then 1. Generated: −1 on the first call.
* Inside, the creation pass (0x3CCB14) and the per-link generator
  (0x3CD248) ran like stock's up to the end of the first pass. There,
  0x40E08 → 0x70E28 → 0x6DBF4 returned 0 instead of 1. That function
  reads the node-connection word of the node where the route leaves the
  parcel. It needs bit 29 and a same-node chain other than `FFF`, then
  follows the reference into the adjacent parcel.
* Stock boundary nodes name their partner in the adjacent parcel and the
  direction (0/2/4/6). The generator wrote `FFF` and direction 0 on every
  one ([boundary nodes](parcels.md#boundary-nodes)).

`melco_nav_kiwi.common.parcel_boundaries.link_boundaries` now runs in the
generator once every parcel of a level is built. With it, the step returns 0 ten times and then 1, as
on stock. `GetStreetInfo` runs 2899 times (stock 2641) and the guide-point
pipeline 240 times (stock 277). Stock-only functions after the route
request fell from 894 to 412, and the whole route draws over every
display level.

The guidance bar still reads "Indicated route". The remaining stock-only
branches are content the generator does not write yet:

* intersection guidance records read through `MpRGMap` (0x41E74 →
  0x2784C, 0x27888, 0x27894, 0x1C9B4);
* node regulation records (0x77884, which scans regulation rows);
* lane data;
* route-number shields (`NCanvas::DrawTextC` from 0x4FC374).

Name lookups are not one of them: `GetStreetInfo` → 0x6EAF0 runs only
for links inside multi-link chains, which the generator does not build.

### Differential method

The stock EU-2250-01 install and the generated payload were booted on
the same emulated unit with the same unit state and GPS replay. The
stock HDD was built from the install discs, with every routing, display
and small search target in full and the large foreign search indexes as
verified prefixes. Both units were driven to the same destination with
the same key sequence; the stock unit first switches the country to the
test country. A QEMU plugin then provided:

* entry registers at chosen PCs, placed at call return addresses to read
  results;
* memory dumps at a register;
* a whole-program call-edge profile: each Navi function entry counted
  with its return address, from the first route request on;
* the planner's line trace.

The call graph of the stock run was walked up from functions the
generated run never executed until a caller that both runs execute. That
caller holds the branch, and its decompiled code names the data it
tested.

## Disclaimer timing

Pressing Enter at the disclaimer before the first GPS fix can raise
`HMB_Painter::DoChangeAnim QueueEmpty` as a fatal error when the coverage
record does not contain the stored startup position. Navi stops and the
disclaimer stays on screen. Stock data does not do this.

Until the GPS fix the map is centred on the stored position. After each
map redraw (event 0x1800), MapPanel (0x445294) tests that position with
0x44A6F8, which returns 3 when the coverage test fails. MapPanel then
posts event 0x2088 with an invalid position (0x80000000) and requests
another redraw. Each 0x2088 makes the HMI resend every animation of the
map screen through `HMB_ScreenPainter::ChangeAnimation` (HMBLib.dll), so
the loop fills the painter's 16 KiB animation queue. When the queue is
full, `NBinaryQueue::Push` fails. `HMB_ScreenPainter::Draw` still queues
its draw request but loses the end marker (`0x10xxxx`) it pushes to the
animation queue, and logs `HMB_Painter::DrawRequestQueue Full !`.
`DoChangeAnimations` then empties the queue without finding the marker
and raises `QueueEmpty`, which is fatal.

Declaring the whole PAR_MNG grid (5.333 to 90.667° N, −36.333 to
134.333° E) as covered avoids the loop. Outside the authored roads the
map is drawn empty.

## Seeing the guest's own log

A QEMU plugin prints every coredll
`OutputDebugStringW` and `NKDbgPrintfW` call. It also prints the
`DEBUG_EVENT` that the guest's JIT debugger (`JitDbgr.EXE`) receives
when a process faults, including the exception code and address. Most
diagnoses above started from that log. Load it with `light=1` to keep
only these cheap hooks.
