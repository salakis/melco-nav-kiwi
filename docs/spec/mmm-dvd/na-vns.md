# North American VNS

The North American DVD sample uses the [MMM runtime DVD profile](README.md).
Its loader catalog lists both CU-P28 and CU-P2001E module families.

The sampled disc includes `ALLDATA.KWI` and `ALLDATA.ME3`. Each declares
KIWI 1.22 and uses the [common catalog layout](../common/README.md).
The two catalogs carry distinct data versions and management records.
The disc also contains `STARTUP.ME3`. Treat the catalogs as separate
inputs. Which one the guest selects remains open.

The sampled route frames use a 46-word header for the checked table
layout. The [ordinary shape codec](../common/README.md#ordinary-road-shape-interpolation)
can edit the checked subset of road interpolation records in place.

## Road chain header

The tested NA VNS chains use a 14-byte base header. Their display-class
word `E002` sets the elevation-header erase bit. One size word remains
at offset 10, the chain attribute word starts at offset 12, and optional
fields start at offset 14. Header length and the remaining block spans
balanced with this layout on 1,701 chains from four fine-level parcels.
The sampled chains used ten-byte node records. Use the high nibble of the
attribute word for road type. A second sample with this layout would help
establish how widely the variant applies.

## Runtime DVD check

CU-P28 rendered the original disc and a rebuilt UDF 1.02, ISO 9660 and
Joliet bridge with byte-identical file payloads. The rebuild relocated
the root and `IDX` directories, ISO path tables and both catalogs while
retaining the original map extents. All three filesystem views agreed on
the layout. The rebuilt image produced the same map pixels as the original.

The guest rejected a rebuild whose ISO root directory was placed above
the 4 GiB byte boundary. The drive trace shows the request at the root
address modulo 4 GiB. The successful rebuild placed its directory metadata
below the boundary. Some map reads from the original disc reach beyond
4 GiB, so this observation concerns the tested directory lookup path.

A same-size edit of one named level-zero parcel changed one interpolation
byte. The guest read the edited range and displayed the bend. This check
used CU-P28. CU-P2001E guest acceptance remains open.

## Two-parcel display authoring

`build-display-dvd` uses the [GeoJSON endpoint convention](../mmm-plus-hdd/display-map.md#input)
to select and replace two adjacent level-zero parcels. A seam crossing
uses a feature on each side with a shared endpoint ID. Each side encodes
the same geographic point plus an opposing edge direction and a reciprocal
node reference. The writer detaches retained neighboring nodes that led
to the old parcel roads. Their shapes stay intact.

The tested writer maps road types 3, 4 and 6 to native display classes
3, 2 and 1. It uses the template's class records, reuses distinct link
IDs from the replaced roads, and writes local links without route-target
or route-correspondence fields. It writes empty background and name
tables in the template's class layout and an empty traffic-code frame
in the template's supplementary slot. Coarse, route and other map
data come from the template. Routing over authored roads remains open.

Each generated slot is appended at a 32-byte boundary. Its new
`PAR_MNG.ME` row updates the logical DSA and both lengths. The DSA
uses a 24-bit sector number and a six-bit block index. The writer
preserves the two intervening flags. By default growth must fit verified
zero padding within the final sector of each touched map file. The writer
updates UDF information length, the final short allocation descriptor
and the descriptor CRC, plus both byte orders of the ISO 9660 and
Joliet file lengths. The changed files occupy contiguous optical sectors
even where UDF divides a file into extents. The rebuilt image keeps its
sector count, and the roots stay below the observed 4 GiB lookup boundary.

In the tested rebuild, two relocated slots grew `0.1` by 960 bytes
across its existing six-extent layout. All 194 files agreed across the
three catalogs. Bbox readback returned all five authored roads with one
closed seam and a separate bridge crossing. CU-P28 cold-booted from the
rebuilt DVD, read the relocated payload, and displayed the network from
both sides of the seam at 1/16 mile in the 2D map. This check covers
CU-P28 on the 142-byte layout and that display scale.

## New-sector allocation

`--allocate-sectors` places an authored payload at the first 2,048-byte
boundary at or after the map file's byte end instead of inside the final
sector padding, so the allocation always grows by at least one sector.
The sectors behind a map file belong to other files on these media, so the
writer discovers their owners from the UDF allocation map and refuses
anything it cannot prove.

It accepts only these shapes:

- the grown file is one contiguous run whose extents reach its information
  length, and its last extent ends inside the partition;
- every owner of a needed sector is a leaf file with one contiguous extent
  and a recorded length that covers its information length, and no two
  files claim the same block;
- each owner's ISO 9660 and Joliet record is found exactly once per tree
  and names the same storage as its UDF entry;
- the appended tail, the grown partition and the moved anchor stay inside
  the image, and every rewritten value fits its field.

Each owner keeps its size and one contiguous extent. It moves to the first
sector behind the old end of the image, in file-entry order, and the
backup anchor moves into the new last sector. The writer patches every UDF
file entry it changes (short allocation descriptors, information length
when it grows, tag CRC and checksum), every copy of the UDF partition
descriptor, the logical volume integrity descriptor, both byte orders of
the ISO 9660 and Joliet volume space size, and the directory records of
every changed file in both trees. It clears the sector the old anchor
leaves behind. A volume whose integrity descriptor does not carry exactly
one free-space and one size entry for one partition is refused, because the
writer cannot then keep it coherent.

The integrity free-space entry is recomputed as the number of partition
blocks that no file entry, directory extent, allocation extent or
identified volume descriptor claims. The recorded value is not carried
forward: it already disagrees with the unclaimed blocks on the sampled
media, and the computed count is the only one the writer can prove.

Relocated data lands above 4 GiB because the tail follows the old image
end. Reads through the UDF extents do cross that boundary on these discs,
which the existing map files already demonstrate. An address read through
the ISO 9660 directory instead would wrap at 4 GiB, so a later guest check
has to show the moved file is still reachable; the roots themselves stay
below the boundary.

`--dry-run` runs the whole plan, including every refusal, and prints the
report instead of writing an image. Under `--allocate-sectors` the report
lists the payload offsets, the old and new extents and lengths of the grown
file and of each relocation, the freed and remaining free ranges, the
partition and image growth, every metadata field and the ordered patch list
with the SHA-256 of the bytes each patch replaces.
