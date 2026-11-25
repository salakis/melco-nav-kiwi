# melco-nav-kiwi

KIWI format documentation and tools for inspecting and editing Melco map media.

The current profiles cover Volvo RTI MMM and MMM+. The goal is to turn vector
map data, such as GeoJSON or OpenStreetMap, into media a navigation unit can use.

The `melco-nav-kiwi` command identifies a disc image,
reads a byte range of a logical map file — either from a runtime DVD or
from the install volumes of an MMM+ disc set — and generates an offline
parcel demo. It can also rebuild an MMM+ installation ISO from
user-supplied media with its file contents preserved.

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

The package needs Python 3.9 or newer, uses only the standard library and
was developed and tested with Python 3.9.6 and 3.15.2.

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
- the root file and directory names;
- the catalogs: format identifier, data version, title and managed file
  names, with both `ALLDATA.KWI` and `ALLDATA.ME3` when both are present;
- the install disc ordinal from `DKLABEL.DAT` on MMM+ installation media.

Extensions, volume labels, titles, data versions and firmware versions are
reported but never used to choose a profile. The profile comes from the
root file layout together with the module families in `LOADING.KWI`, so a
file name carries no weight. Inspection never reads map data, parcel
contents or install volumes.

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
The selected parcel's logical file must end on a 32-byte boundary,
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
the decoded edit, the demo command and rebuilding a generated installation
image. The authoring integration test runs when macOS `hdiutil` is
available. No disc image is needed.

Set `MELCO_NAV_KIWI_IMAGES` to a list of local image paths separated by the
platform path separator to add read-only checks against privately supplied
discs. Those checks skip when the variable is empty.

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
