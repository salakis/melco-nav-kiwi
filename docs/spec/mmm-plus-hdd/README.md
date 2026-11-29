# MMM+ HDD installation

The [two-parcel display writer](display-map.md) uses an existing install
pair to package a small authored road network, and
[`build-osm-install`](osm-input.md) compiles an OpenStreetMap file into a
routed region and a normal and detour install pair, repairing the
[boundary rows](routing.md#boundary-rows-after-a-replacement) its
replacement invalidates. [What a generated map needs at
runtime](greenfield-runtime.md) covers the coverage record, zone tables,
address search and area generalization that a map without stock records
needs on the CU-P2006.

CU-P2006 uses install DVDs with compressed volumes under `MAP/`. The
installed files form the guest's runtime map, so a byte of an installed
file has to be assembled from the volumes of the set before it can be
read. A `CUP2006` module family in `LOADING.KWI`, the root `P2006.SCE`
script and the `MAP/` directory together identify this profile.
`DKLABEL.DAT` records the disc number and disc count under `CurrentDisk`
and `AllDisk`.

## Assemble logical files

`P2006.SCE` is a text manifest with tab-separated fields. Each `TGT`
group names an output file and its expected size. The following `CPY`
records name the input volumes in assembly order and declare their
inflated sizes and checksums. Use the manifest's order to append the
inflated payloads to the output file. For example, `REGION.*` volumes
assemble into `REGION.KWI`, and the `1.*` family assembles into `0.1`.
Use the assembled file as the address space for its map references.

Each checked volume begins with a zlib stream header. Calculate the
install checksum over the inflated bytes by summing little-endian
32-bit words modulo 2³². Zero-pad a partial final word for the sum.
The output size is the sum of the actual inflated sizes, including only
bytes present in the inflated payloads.

Count `CPY` records rather than trusting the count field of a `TGT`
line. That field is not a row count: on the sampled pair it agrees with
the number of rows for four of 171 targets, so a reader that trusts it
either stops early or runs past the target.

On the sampled install pair, the manifest named all 2,772 distinct
volumes across both discs. The inflated sizes and checksums matched on
five sampled volumes. These checks describe the observed set. Use the
manifest and disc labels supplied with each release.

## Read one range

```
melco-nav-kiwi extract disc1.iso REGION.KWI --offset 0 --length 4096 \
    --disc disc2.iso --out region-head.bin
```

An installed file such as `REGION.KWI` is never stored whole. The
command locates its `TGT` record, adds up the declared inflated sizes of
the `CPY` rows that follow it and reads only the rows that cover the
requested range, one volume at a time. `--disc` names the other images
of the set; an image that holds no needed volume can be left out, and a
range served by the first disc alone needs no companion at all.

Every supplied image must identify as this profile and carry the same
manifest as the primary one. A companion that holds a different install
layout describes different installed files, so the range would start at
the wrong byte; the command reports the mismatch and stops.

Before a volume's bytes are used, its inflated length must equal the
size declared in both `CPY` size fields and its install checksum must
match. The zlib stream must reach its end and have no trailing bytes.
A missing volume, a short or long volume, a failed checksum and
a mismatched manifest each leave the destination as it was: the range is
assembled in memory, written beside the destination and moved into place
with a rename, so no partial file appears and an existing file keeps its
contents.

The range reader treats every supplied image as read-only. A destination
that resolves to a source image is refused before any image is opened,
whether it repeats the same path, spells it another way, or reaches it
through a symbolic link or a hard link.

## Rebuild install media

`remaster` writes a new UDF 1.02, ISO 9660 and Joliet bridge for each
source disc. The manifest, disc label file, compressed volumes and
remaining root files keep their original contents. Preserving the manifest
and its inputs preserves the logical installed files. Sector locations,
directory ordering and optical filesystem metadata can change. See the
[command and requirements](../../../README.md#rebuild-an-mmm-installation-disc).

## Map records

The [installed routing check](routing.md) traces a stock CU-P2006 route
from the installed region records to two indexed display parcels.

The installed files hold the runtime map. The [simple parcel record
page](parcels.md) describes the small main-map subset that the
`melco-nav-kiwi demo` command writes and reads: one parcel frame, one road
frame and its link chains.
