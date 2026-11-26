# MMM runtime DVD

MMM DVDs for CU-P28 and CU-P2001E expose the logical map files directly in
the optical filesystem. The guest reads these files from the runtime
disc. Use the root file layout and a `CUP28` or `CUP2001E` module family
in `LOADING.KWI` together to identify this profile.

| File or directory | Role |
| --- | --- |
| `ALLDATA.KWI` | Catalog of map data and management frames |
| `0.1` and `0.2` | Detailed parcel files |
| `PARCEL.KWI` and `PAR_MNG.ME` | Parcel data and management |
| `REGION.KWI` | Route-planning regions |
| `INDEXDAT.KWI` and `IDX/` | Search management and index files |
| `PARAM.KWI` | Navigation parameters |

Resolve map references in the selected logical file. The NA VNS sample
stores `0.1` across six UDF allocation extents, so a reader must support
logical byte ranges that cross extent boundaries. `melco-nav-kiwi extract`
reads one such range of a root-level logical file from this profile.

The comparison set includes one European disc and one [NA VNS disc](na-vns.md).
Five sampled main-map parcels from the European disc round-tripped
byte-for-byte. The first 199 addressed route records resolved to frames
with matching ordinals and extents on each disc. A frame header for the
sampled table layout is 47 short words on the European disc and 46 on the
NA VNS disc. Check the declared size against the table and extent when
decoding a frame. The two observed sizes are sample evidence.

## Fine-level parcel lookup

The `PAR_MNG.ME` samples place their level table at byte 30. The first
level record's word offset at +36 points to the first block set. Between
these boundaries the seven level records occupy 114 bytes each on the
European sample and 142 bytes each on the NA VNS sample. Both samples
have 787 block-set records. The reader takes the first level's block-set
word offset as the end of the level table and divides the table length by
the declared level count. It checks the resulting stride and validates
each level's set span against the block-set table.
The tested named level-zero entries carry a 32-byte-block slot length
and a DSA relative to the named logical map file. A six-extent `0.1`
still has one logical address space.

The European disc was checked read-only. Independent readers agreed on
the bytes of 22 sampled indexed slots from `0.1` and `0.2` and on a range
crossing an allocation boundary. Seven sampled slots supplied 20 exact
round trips through the [ordinary shape codec](../common/README.md#ordinary-road-shape-interpolation).
See the [NA VNS runtime check](na-vns.md#runtime-dvd-check) for guest evidence.

The [two-parcel display writer](na-vns.md#two-parcel-display-authoring)
uses the 142-byte layout to relocate detailed slots and grow the named
map files. The 114-byte European layout has read-only coverage.

The [NA VNS routing check](routing.md) documents the extended region
table and a stock route across a display-parcel seam on CU-P28.
