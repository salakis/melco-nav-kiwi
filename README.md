# melco-nav-kiwi

KIWI format documentation and tools for inspecting and editing Melco map media.

The current profiles cover Volvo RTI MMM and MMM+. The goal is to turn vector
map data, such as GeoJSON or OpenStreetMap, into media a navigation unit can use.

The `melco-nav-kiwi` command identifies a disc image,
reads a byte range of a logical map file — either from a runtime DVD or
from the install volumes of an MMM+ disc set — and generates an offline
parcel demo. It can also rebuild an MMM+ installation ISO from
user-supplied media with its file contents preserved, and build a routed
MMM+ installation pair, with a detour variant, from one OpenStreetMap
file.

| Profile | Identified loader targets | Map source |
| --- | --- | --- |
| [MMM DVD](docs/spec/mmm-dvd/README.md) | CU-P28, CU-P2001E | Logical map files read from a runtime DVD |
| [MMM+ HDD](docs/spec/mmm-plus-hdd/README.md) | CU-P2006 | Logical map files installed from compressed DVD volumes |

Each media profile describes how to find and read its logical map files.
Profiles reuse KIWI record layouts verified across media. The [specification
index](docs/spec/README.md) links to those layouts and the verification results
for each profile and hardware target.

The hardware checks cited in those notes were made on
[melco-nav-emu](https://github.com/salakis/melco-nav-emu), a QEMU-based
emulator for the same head units. It runs a unit's own firmware and map
data, so it can install a disc this package rebuilt. This package reads and
writes media; the emulator boots it. Install it separately.

## Install

The package needs Python 3.9 or newer, needs no third-party Python package
and was developed and tested with Python 3.9.6 and 3.15.2. The rebuild,
branch and connector commands also call the macOS `hdiutil` tool.

```
python3 -m pip install .
```

That installs the `melco-nav-kiwi` command. `python3 -m pip install -e .`
installs it in place for work on the sources. Without access to a package
index, `python3 -m pip install --no-build-isolation .` skips the download,
but the environment then needs `setuptools` 77 or newer: older releases
cannot read the package discovery table or the licence metadata in
`pyproject.toml`.

## Inspect a disc image

```
melco-nav-kiwi inspect image.iso
melco-nav-kiwi inspect --json first.iso second.iso
```

The command reads the UDF directory, the loader catalog and the catalog
headers, and reports:

- the media profile and the loader targets named by `LOADING.KWI`;
- the filesystem: UDF revision, sector size, partition location and the
  ISO 9660, Joliet and UDF volume labels;
- the root file and directory counts, and their names under `--json`;
- the catalogs: format identifier, data version, title and managed file
  names, with both `ALLDATA.KWI` and `ALLDATA.ME3` when both are present;
- the install disc ordinal from `DKLABEL.DAT` on MMM+ installation media.

Extensions, volume labels, titles, data versions and firmware versions are
reported but never used to choose a profile. The profile comes from the
root file layout together with the module families in `LOADING.KWI`, so
the image's own file name carries no weight. Inspection reads filesystem
and loader metadata.

One bad image does not stop the rest: the command prints a diagnostic,
continues with the remaining images and exits nonzero. `--json` writes one
array in argument order, with an error entry for each image that failed.

## Generate a demo parcel

```
melco-nav-kiwi demo --out demo-out
```

The command generates a fictional parcel with a T-junction, decodes it and
requires a byte-exact re-encode. The junction is one ring of same-node
references: every arm references the next and the last one references the
first. The command then adds one connected road, inserts it in that ring,
encodes the edited model and decodes the edited bytes again. It checks that
the new road starts on the junction, that its reference reaches the
identical coordinate and that the references still close one ring, so
following them from any arm visits every arm exactly once. Both views are
drawn from the decoded bytes at the same scale and extent.

It writes four files into the directory you name:

| File | Content |
| --- | --- |
| `demo-parcel-original.kwi` | Generated parcel frame before the edit |
| `demo-parcel-edited.kwi` | The same frame with one road added |
| `demo-original.svg` | View of the decoded original |
| `demo-edited.svg` | View of the decoded edit |

The bytes come from a local grid, not from a disc, and the frames use a
synthetic origin. The [simple parcel record page](docs/spec/mmm-plus-hdd/parcels.md)
lists the fields the demo writes and the structures it rejects.

## Extract a file range

On a runtime DVD the logical files are stored at the root, so the image
itself holds the bytes:

```
melco-nav-kiwi extract image.iso REGION.KWI --offset 0 --length 512 --out region-head.bin
melco-nav-kiwi extract image.iso 0.1 --offset 1024 --length 4096 --out parcel-page.bin
```

The offset and length count bytes of the logical file, so a range keeps
its place across the allocation extents the file is stored in.

An MMM+ installation disc does not hold the installed files. It holds
compressed volumes under `MAP/` and an install script that orders them,
so the range is assembled from the volumes of one installed file and the
other discs of the set are named with `--disc`:

```
melco-nav-kiwi extract disc1.iso REGION.KWI --offset 0 --length 4096 \
    --disc disc2.iso --out region-head.bin
melco-nav-kiwi extract disc2.iso REGION.KWI --offset 419431400 --length 512 \
    --out region-tail.bin
```

Only the volumes that cover the requested range are read, one at a time,
so an image that holds no needed volume can be left out. Every supplied
image must carry the same install script as the primary one, and each
volume must expand to its declared size and pass its install checksum
before any of its bytes are used. A missing volume, a companion with a
different install layout, a short volume and a failed checksum each exit
nonzero with a diagnostic.

The command reuses the profile detection `inspect` prints. An image that
matches neither profile is rejected with the layout it saw, a missing
logical file and a range past the end of the file exit nonzero, and a
runtime DVD rejects `--disc` because its logical files are at the root.

The destination is written after the range has been read completely, and
the bytes move into place with a rename, so a failed read leaves the path
you named as it was: no partial file appears and an existing file keeps
its contents.

The images are read-only input. A destination that resolves to a supplied
source image is refused before anything is opened — the same path, a
relative spelling of it, a symbolic link or a hard link — so a mistyped
`--out` cannot replace a disc image with the bytes it was read from.

## Export roads

`export-roads` reads level-zero slots through `PAR_MNG.ME` and prints a
GeoJSON `FeatureCollection`. Use `--bbox` with decimal degrees in west,
south, east, north order. To select one indexed parcel directly, give
the zero-based set, block and slot with `--parcel` and add `--subslot`
for a four-way split. An MMM runtime DVD is one image. For MMM+, supply
both discs of the set.

```sh
melco-nav-kiwi export-roads disc1.iso --disc disc2.iso \
  --bbox "$WEST" "$SOUTH" "$EAST" "$NORTH"
melco-nav-kiwi export-roads runtime.iso --parcel "$SET" "$BLOCK" "$SLOT"
```

An area may span up to 64 level-zero cells. The command returns whole
links that touch the box, preserving their source IDs and joining
verified boundary nodes. An empty area returns an empty collection.
The `kiwi` member reports source slots and coverage counts.
See the [area selection and seam rules](docs/spec/common/README.md#bounding-box-road-export)
and the [spec inventory](docs/spec/inventory.md) for the tested layouts.

## Validate a route region

```sh
melco-nav-kiwi validate-route-region disc1.iso disc2.iso --region LEVEL ORDINAL
melco-nav-kiwi validate-route-region disc1.iso disc2.iso --region LEVEL ORDINAL \
  --candidate replacement.kwi
melco-nav-kiwi validate-route-region disc1.iso disc2.iso --region LEVEL ORDINAL \
  --parcel SET BLOCK SLOT
```

The read-only MMM+ check reports local references, incoming and
outgoing crossings among neighboring regions, and explicit ancestor
link mappings. An optional raw replacement is checked in memory
against the retained stock regions. `--parcel` additionally joins that
parcel's display chains to the region: the direction code of each
chain must agree with the access bits of every cost record its link-ID
span covers, and a chain that carries exactly one record must start
and end on that record's route nodes. See the
[validation scope](docs/spec/mmm-plus-hdd/routing.md#read-only-validation).

## Build a two-parcel MMM+ display map

```sh
melco-nav-kiwi build-display-map disc1.iso disc2.iso \
  --geojson roads.geojson --out authored
```

Supply a `FeatureCollection` of `LineString` roads with `from_node` and
`to_node` strings in their properties. Use the same ID at connected
endpoints. Split a road at the parcel edge and give both halves the
same edge-node ID. The command locates the two parcels from the input
coordinates, replaces their detailed map frames, and verifies the
geometry and node graph through `export-roads` before publishing both
ISOs. Add `--preserve-layout` to reuse existing optical extents when
the changed files fit. That path keeps the install manifest at the size
its extent declares by adding or dropping only trailing line endings, and
refuses a rewrite whose records need more room.

The command uses an existing install pair as a template. It authors
two detailed display parcels. The template supplies the coarse map and
the other install targets. See the [input and encoding rules](docs/spec/mmm-plus-hdd/display-map.md).

## Build a two-parcel MMM runtime DVD

```sh
melco-nav-kiwi build-display-dvd runtime.iso \
  --geojson roads.geojson --out authored.iso
```

This command accepts the same GeoJSON geometry and endpoint IDs. It uses
the tested 142-byte runtime index layout and accepts road types 2 to 9;
types 3, 4 and 6 were exercised on CU-P28. It relocates two adjacent
detailed parcels to the end of their map files, grows the logical files
into verified final-sector padding, and updates the UDF, ISO 9660 and
Joliet lengths. The source disc stays read-only. The generated roads and
seam are checked by bbox export before the output is published.

Add `--allocate-sectors` when the payload does not fit that padding. The
writer then places it at the first sector boundary at or after the file
end, moves the files that own the sectors it needs to a new tail behind the
image, and grows the partition, the image, the logical volume integrity
descriptor and the backup anchor with them. It refuses anything it cannot
prove: a non-contiguous or non-leaf owner, a record it finds twice, an
address or a length that does not fit its field, or an allocation that
would overlap. Add `--dry-run` to print the report without writing an
image; it lists the payload offsets, the old and new extents, the freed and
remaining free ranges, the volume growth, every metadata field and the
ordered patch list with the SHA-256 of the bytes each patch replaces. The
source is never modified.

The authored DVD cold-booted and displayed both parcels on CU-P28 at
1/16 mile. The template supplies the coarse map and route data. See the
[DVD layout and guest check](docs/spec/mmm-dvd/na-vns.md#two-parcel-display-authoring).

## Read a DVD route frame

```sh
melco-nav-kiwi read-route-frame runtime.iso --region 1 ORDINAL --walk START END
```

The command reads the named level-1 frame and reports its node, directed
row and cost counts. The optional walk uses stored lengths and direction
bits within the selected region. Regulations and hierarchy are outside
this walk's scope. Generated DVD routing remains unverified on CU-P28.
See the [route frame layout](docs/spec/mmm-dvd/route-frame.md).

## Rebuild an MMM+ installation disc

```
melco-nav-kiwi remaster disc1.iso --out rebuilt-disc1.iso
melco-nav-kiwi remaster disc2.iso --out rebuilt-disc2.iso
```

`remaster` uses macOS `hdiutil` to write a UDF 1.02, ISO 9660 and
Joliet bridge. It handles one disc at a time. The source must use uppercase
8.3 names in a flat root and a single flat `MAP/` directory. The command
keeps the manifest, compressed volumes and all other files byte-identical
and verifies the file catalog, each file's SHA-256 and the recorded volume
labels before publishing to a new path. Allow room beside the output
path for both a temporary copy of the source files and the resulting ISO.
The remaining commands use Python's standard library.

The rebuilt ISO has new filesystem metadata and sector placement. The
[melco-nav-emu](https://github.com/salakis/melco-nav-emu) `cup2006` machine
installed a rebuilt two-disc pair and displayed its map. A second
installation also displayed a single
[GeoJSON shape edit](docs/spec/mmm-plus-hdd/parcels.md#replace-one-links-shape-from-geojson)
delivered through the same MMM+ disc layout.

## Edit one MMM+ road shape

Use a known parcel byte offset in the installed `0.1` or `0.2` file.
Display class, chain within the class, and link within the chain are
zero-based. Export the selected link so you can keep its endpoints and
number of positions when you reshape it.

```sh
melco-nav-kiwi edit-road disc1.iso disc2.iso --target 0.2 \
  --parcel-offset "$PARCEL_OFFSET" --class 0 --chain 0 --link 0 --show > road.geojson

melco-nav-kiwi edit-road disc1.iso disc2.iso --target 0.2 \
  --parcel-offset "$PARCEL_OFFSET" --class 0 --chain 0 --link 0 \
  --geojson road.geojson --out edited
```

Supply both members of one two-disc set. The command sorts by recorded
disc number and writes `disc1.iso` and `disc2.iso` to a new directory.
It keeps the input ISOs read-only. The road frame must fit in one
compressed volume. The repacked stream and the updated decimal checksum
must fit their existing extents so the optical layout and installed
file offsets stay the same. Both manifests and the edited volume are
checked before the command publishes the pair.

On macOS the command uses copy-on-write clones where the filesystem
supports them. A regular copy on other filesystems needs space for
both output images. See the
[road shape constraints](docs/spec/mmm-plus-hdd/parcels.md#replace-one-links-shape-from-geojson).

## Add one MMM+ road branch

Select a level-zero parcel by `SET BLOCK SLOT` from `PAR_MNG.ME`. The
set number is zero-based across the entire block-set table. The block
and slot numbers are zero-based within their respective parent tables.
Supply `--subslot N` for a split parcel. The junction selector gives the
zero-based display class, chain and node within that parcel.

```sh
melco-nav-kiwi add-branch disc1.iso disc2.iso \
  --parcel "$SET" "$BLOCK" "$SLOT" --junction "$CLASS" "$CHAIN" "$NODE" --show

melco-nav-kiwi add-branch disc1.iso disc2.iso \
  --parcel "$SET" "$BLOCK" "$SLOT" --junction "$CLASS" "$CHAIN" "$NODE" \
  --geojson branch.geojson --out edited
```

`--show` reports the logical file, parcel address and sizes, and the
selected anchor as `[longitude, latitude]`. Use that position to start
an eight-position GeoJSON `LineString` lying inside the parcel. Its
anchor must be an existing closed junction with at least three arms.
The edit adds one display-only dead-end road and writes `disc1.iso`
and `disc2.iso` to a new directory after readback of both discs.
The selected parcel's slot must be a whole number of 32-byte blocks,
and its enlarged final install volume must fit within the largest
inflated volume size already present in the supplied set.

The default uses the macOS `hdiutil` rebuild and needs space for the two
output images plus an unpacked copy of the disc being mastered. Use
`--preserve-layout` when the new streams and both manifests fit their
existing optical extents. That option can use copy-on-write ISO copies
on APFS and checks that the original filesystem catalogs agree on the
locations of the edited files. It reports an error when an edit would
require a larger extent. Either workflow keeps the input images read-only.
See the [parcel and index layouts](docs/spec/mmm-plus-hdd/parcels.md#locate-a-named-level-zero-parcel).

## Add one routed connector

`add-route-connector` is experimental. It writes one short road between
two existing interior route nodes of a single level-1 region and adds
its display chain to the given parcel. Select route nodes by their
ordinals in the region. The GeoJSON line's two ends must lie within
`--tolerance` metres of them.

```sh
melco-nav-kiwi add-route-connector disc1.iso disc2.iso \
  --region "$LEVEL" "$ORDINAL" --parcel "$SET" "$BLOCK" "$SLOT" \
  --geojson connector.geojson --out edited
```

The command appends one directed row, one cost record and one display
chain. Stock node, link-slot and cost ordinals stay in place, and the
region keeps its allocation. The new link ID is one number above the
highest qualified ID of the region and the parcel. The parcel grows.
The command appends the enlarged slot and moves the named management record
to it. Both discs are reopened and compared with the planned edit before
they are written to the new directory. `--template-cost` selects the
stock cost record whose encodings are copied, `--display-class` the
class that receives the chain and `--preserve-layout` the in-place
mastering path. See the [record layout](docs/spec/common/routing.md#appending-one-routed-connector).

The rebuilt pair passed a fresh CU-P2006 install and cold boot. The
stock boundary route matched its control run. The connector test
stalled during destination selection and guidance calculation.

## Build a routed MMM+ installation pair from OpenStreetMap

`build-osm-install` compiles one `.osm` file into two complete MMM+
installation pairs. The normal pair carries the whole input network; the
detour pair carries the same network with one connection removed. Each
pair replaces one level-1 route region and the two display parcels that
share its seam, repairs the boundary rows that pointed into the replaced
region, and leaves the rest of the template map as it was.

```sh
melco-nav-kiwi build-osm-install template/disc1.iso template/disc2.iso \
  --osm fixtures/two-path.osm --out out/routed --preserve-layout
```

That writes `out/routed/normal/disc1.iso`, `out/routed/normal/disc2.iso`
and the same two names under `out/routed/detour/`, plus `build.json`. The
command refuses an existing output directory and needs a template pair
whose two discs the installer reads as disc 1 and disc 2.

The input is ordinary OSM XML with invented coordinates in the example
below. Ways are split at any node another way also uses, so a shared node
id is a junction; endpoints become the route nodes, ordered by their
numeric id.

```xml
<osm version="0.6">
  <node id="1" lat="0.0090" lon="0.0080"/>
  <node id="2" lat="0.0120" lon="0.0080"/>
  <node id="3" lat="0.0140" lon="0.0080"/>
  <node id="4" lat="0.0130" lon="0.0130"/>
  <node id="5" lat="0.0160" lon="0.0080"/>
  <node id="6" lat="0.0190" lon="0.0080"/>
  <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/></way>
  <way id="11"><nd ref="2"/><nd ref="3"/><tag k="highway" v="primary"/></way>
  <way id="12"><nd ref="3"/><nd ref="5"/><tag k="highway" v="primary"/></way>
  <way id="13"><nd ref="2"/><nd ref="4"/><tag k="highway" v="primary"/></way>
  <way id="14"><nd ref="4"/><nd ref="5"/><tag k="highway" v="primary"/></way>
  <way id="15"><nd ref="5"/><nd ref="6"/><tag k="highway" v="primary"/></way>
</osm>
```

`highway=motorway`, `motorway_link`, `trunk`, `trunk_link`, `primary` and
`primary_link` map to road type 4, the one class whose routed encoding a
unit has accepted. Any other value is reported and skipped. `oneway`
selects which way round a link may be travelled; `access=no`,
`motor_vehicle=no`, a roundabout without an explicit `oneway`, a layer
conflict at a shared node and an OSM restriction relation are reported as
unsupported and stop the command before any media is written, because
each could change the graph. Everything else is reported with the tag it
came from and carries on. The [input page](docs/spec/mmm-plus-hdd/osm-input.md)
lists every diagnostic.

The display footprint comes from the input extent: exactly two parcels
must share a seam inside one level-1 region, or the command reports how
many it found and writes nothing. `--region LEVEL ORDINAL` names the
region instead of deriving it. `--drop-way ID` selects the connection the
detour pair removes; without it the command removes the highest-numbered
way on the cheapest route whose removal still leaves a route, so the same
input always yields the same detour. A named way is refused unless it lies
on that route and its removal leaves a route between the dead ends.

Replacing a region leaves boundary rows in the neighbouring regions that
name nodes the new frame no longer has. The command removes those rows and
adjusts the nodes that owned them, so a peer's road now ends at the peer.
The [boundary repair](docs/spec/mmm-plus-hdd/routing.md#boundary-rows-after-a-replacement)
lists the fields it rewrites.

Before either image is written, the composed route target — the
replacement frame plus every repair — is run through the region validator,
and an issue stops the build. Before either pair is published the command
reopens it and checks the route region bytes, both display slots, the seam
junction count and the cheapest route. It also walks the input graph a
second time, compares each build's way sequence with that walk, and
compares the two builds with each other, so a disagreement between what
was authored and what the media carries stops the build. `build.json`
records what each variant carries: the authored link ids and their
lengths, the node order, the expected way sequence, the route the media
carries, the boundary rows the repair removed, the validator result, and
the way-sequence comparison between the two builds.

One invocation replaces one level-1 region and the two display parcels that
share its seam, and removes the boundary rows that pointed into the replaced
region. A fully generated region, the MMM runtime DVD form and a verified
one-way remain open; [the routed authoring notes](docs/spec/mmm-plus-hdd/routing.md)
list what is still unknown.

## Give a generated route region a level-2 network

```sh
melco-nav-kiwi add-route-upper-level REGION.KWI REGION.out.KWI [--region 1 0]
```

For a `REGION.KWI` whose level-1 region carries a network covering a whole
generated area, as a greenfield payload's does:

* the level-2 parent becomes a mirror of that network;
* every level-1 node gets an implicit upper-node row naming its twin;
* both regions are re-laid as cell-aligned square blocks of standard
  cells, with coordinate grids that match.

CU-P2006 needs all three to plan, draw and re-plan a long route. The rules
and their guest evidence are in [how Navi reads the
grid](docs/spec/common/routing.md#how-cu-p2006-navi-reads-the-grid) and
[a generated region](docs/spec/mmm-plus-hdd/routing.md#a-generated-region-with-its-own-bounds).
The command prints what it wrote: bounds, cell counts, node and link
counts, and moved sibling regions. It refuses a region that already has
upper rows, a non-empty sibling region, or an extent larger than 7 × 7
cells.

## Link parcel boundary nodes

`melco_nav_kiwi.common.parcel_boundaries.link_boundaries` takes every
built parcel of one level, keyed by `(row, column)`. It points each chain
end on a parcel edge at its partner in the adjacent parcel, together with
that parcel's direction. Factory media carry these references, and
CU-P2006 needs them to build guidance across parcels. Only the 4-byte node
words change, and a second run changes nothing. Generators call it after
building a level ([boundary nodes](docs/spec/mmm-plus-hdd/parcels.md#boundary-nodes)).

## Tests

```
python3 -m unittest discover -s tests
```

The suite writes generated UDF 1.02 / ISO 9660 images, generated install
manifests with compressed volumes and generated parcel frames into a
temporary directory. It covers both profiles, both loader families, the
alternate catalog, install disc numbering, invalid media, a bounded read
across allocation extents, an assembled range across a volume and a disc
boundary, the install script's record grammar and checksum, a missing
volume, a mismatched companion manifest, a damaged volume, source-image
protection for the primary and a companion image, the parcel round trip,
the decoded edit, the demo command, rebuilding a generated installation
image, the OpenStreetMap reader and its diagnostics, the route-region
writer's encodings and refusals, and the decisions the install-pair
command makes before it writes media. The authoring integration test runs
when macOS `hdiutil` is available. No disc image is needed.

Set `MELCO_NAV_KIWI_IMAGES` to a list of local image paths separated by the
platform path separator to add read-only checks against privately supplied
discs, including the runtime-DVD frame checks. Those checks skip when the
variable is empty.

## Scope and licence

This project is independent work. It is not affiliated with, endorsed by or
supported by Volvo, Mitsubishi Electric (MELCO) or any navigation-system
vendor. Product names and model numbers identify the media a layout was
observed on; they remain the property of their owners. No map data, disc
image or vendor manual is distributed here. The tests build their own media
and never need a disc.

The code and documentation are released under the [MIT licence](LICENSE).
That licence is one-way compatible with the emulator above, which is
`GPL-2.0-or-later`: [melco-nav-emu](https://github.com/salakis/melco-nav-emu)
may include this code and ship the combined work under the GPL, while this
package stays MIT for everyone else. Nothing from that repository is
included here, so this tree carries no QEMU or GPL obligation.
