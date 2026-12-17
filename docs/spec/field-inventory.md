# Field inventory

The display side and the route side meet on this page. The neighbouring
[simple parcel and road records](mmm-plus-hdd/parcels.md#parcel-frame)
table the demo's parcel frame, its
[distribution header](mmm-plus-hdd/parcels.md#distribution-header) and its
[named level-zero parcel](mmm-plus-hdd/parcels.md#locate-a-named-level-zero-parcel);
the [NA VNS route frame codec](mmm-dvd/route-frame.md#what-the-frame-is)
tables the level-1 frame it re-encodes. This page adds the fields those
rows leave out, the structures no page carries yet, and one evidence class
per statement.

| Tag | Meaning |
| --- | --- |
| standard | Defined by JIS D 0810:2004, cited by section and table. Paraphrased, never quoted, never a reproduced table. |
| observed | A value or offset seen in the sampled bytes. The cell names the sample class: NA VNS MMM DVD, a European MMM DVD, or one MMM+ set. |
| guest | Established by a guest cold boot or a guest read on the named board: CU-P28 for the NA VNS disc, CU-P2006 for an MMM+ installation. |
| code | Inferred from what the toolkit writes or requires, with no media evidence. |

Offsets are byte offsets from the start of the named structure unless the
units column gives another base (code). Table numbers here are the
document-global series the standard's running text uses; a page that cites
chapter captions gives a different number for the same table. A short word
(SW) is two bytes and a storage block (BS) is 32 bytes, as on the neighbouring
pages (code).
Every integer is big-endian except where the byte-order column says
otherwise (code). An unknown stays written as unknown.

## Parcel distribution header

The header is 86 bytes and the reader fixes that length, so every field
below is bounded by it (code). The neighbouring page tables the whole-word
rows; the rows here are the sub-fields, sentinels and write support
(standard §11.1.1, tables 63–76).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 12 | 2 | BE | bits 15–14, parcel kind | `1` split frame, `2` integrated parcel, `3` whole parcel; `C000` is the demo word, so kind `3` | `common.geometry.road_classes`, `common.road_area.footprint`, `display_roads.select_parcels` | both profiles; kind `2` is accepted only where a footprint bound is supplied | read; the demo writes `C000` | code for the two-bit reading; standard §11.1.1, table 65 gives the word a split/merge identifier plus a neighbouring-parcel flag |
| 12 | 2 | BE | bits 9–8, split type number | `1` to `3` selects which of the level record's split dimension pairs applies | `common.road_area.footprint` (`flags >> 8 & 3`) | split parcels only | read | standard §11.1.1, table 65 (type number) with §10.1, table 36 (three dimension pairs); the bit position is code |
| 12 | 2 | BE | bits 7–4 latitude and bits 3–0 longitude, each a relative value or a base-parcel count minus one | on a split parcel the low nibble plus twice the high nibble is the subslot index; on an integrated parcel the pair gives one less than the covered cell count per axis | `common.road_area.footprint` | split and integrated parcels | read | standard §11.1.1, table 65 for the meaning; code for the nibble order |
| 14 | 4 | BE | region number `0`–`255` plus five auxiliary flags | `0` in the demo; both writers carry the source word through unchanged | `common.parcel` (`practical_code`), `display_roads._parcel` | both | preserve | standard §11.1.1, table 66; code for the preserved read and write |
| 18 | 2 | BE | height-information flag, base-map scale basis and scale identifier | `003A` is the demo word: no height information, identifier `58` | `common.parcel` (`base_map_flag`) | both | preserve | standard §11.1.1, table 67; code for the demo value |
| 20 | 2 | BE | bit 15 unit, bits 14–0 magnitude: metres × 100 when clear, whole metres when set | `0019` is 25, so 0.25 m per LSB in the demo; a zero length is refused | `common.parcel` (`_metres`), `common.geometry`, `common.road_export` | both | read, write | standard §11.1.1, table 68; code for bit 15 and the zero rule |
| 22 | 2 | BE | the same word for the Y axis, averaged over the left and right sides | `0019` again in the demo, so the two axes carry the same scale | the same three consumers | both | read, write | standard §11.1.1, table 68; code |
| 28 | 4 | BE | DSA in the logical address space of the route-guidance frame | `FFFFFFFF` means no guidance frame; both display writers write that and zero the size | `display_roads._parcel`, `common.parcel` | both | write, preserve | standard §11.1.1, item i; code for the writers |
| 32 | 2 | BS | size of the route-guidance frame | `0` with a null address; the standard gives the size no meaning when the address is null | the same two | both | write, preserve | standard §11.1.1, item j; code for the writers |
| 34 | 2 | BE | count of route-calculation region numbers | `0` in the demo, zeroed by the display-map writer and copied from the template by the runtime writer; a nonzero count moves the frame records by four bytes per row | `common.geometry.road_classes`, `display_roads._parcel`, `route_connector.parcel_frames` | both | read, preserve | standard §11.1.1, item k; code for the four-byte step |
| 36 + 4 × i | 4 | BE | one route-calculation region number: a level number and a region ordinal | not decoded; the readers only step over four bytes per row, so the split of the word is unknown | the same three | both | preserve | standard §11.1.1, tables 69–70 for the two field names; code for the width |
| 36 + 4 × n + 6 × j | 6 each | BE | neighbouring-parcel address records, displacement in SW and size in SW | on a full slot these carry the neighbouring parcel address records; the display writer rewrites every six-byte row as `FFFFFFFF` and `0` | `display_roads._parcel`, `common.parcel` | both | write, preserve | standard §11.1.1, tables 71–75; observed (one MMM+ set) that a full slot carries them where the demo requires zero |

Two writers treat this header differently, and the difference is in the
byte rather than in a profile name (code). The display-map form truncates
the header at offset 36, clears the region count, nulls the guidance pair
and sets bit 13 of the word at +12 (code). The runtime form keeps the
source's region records and the +12 word, and still nulls the guidance
pair (code).

### The container a grown parcel leaves behind

Three container fields grow with a parcel grown past its slot, and the word
that records how many blocks it now occupies does not (code). That last
one is a disagreement with a doc claim (code).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 56 | 8 | LE | UDF file-entry information length, bytes | grows by the appended payload | `dvd_display._udf_tail` | NA VNS DVD | write | code; [optical metadata fields](mmm-dvd/optical-metadata.md#file-entry) records the descriptor layout |
| 176 + `L_EA` + `L_AD` − 8 | 4 | LE | length of the last short allocation descriptor, bytes | grows by the appended payload | `dvd_display._udf_tail` | NA VNS DVD | write | code |
| 64 | 8 | LE | logical blocks recorded | no writer updates it | `dvd_display._udf_tail` writes neither word | NA VNS DVD | read only | code, and it disagrees with the doc: `optical-metadata.md` records this word as equal to the information length rounded up on every sampled file, while a grown file keeps its old value |
| 10 | 8 | LE then BE | ISO 9660 and Joliet extent length, four bytes in each order | both recordings carry the grown length | `dvd_display._dvd_patches` | NA VNS DVD | write | code |

## Level-zero slot and split table

A level-zero slot is a 28-byte record in a management info block (code).
A zero full size turns its address word into a displacement to a split
table, so one record shape carries both cases (standard §10.2, and code
for the sampled offsets).

### Level-zero slot

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 2 | 4 | BE | DSA: bits 31–8 sector, bits 5–0 in-sector 32-byte block | `FFFFFFFF` means an empty slot; bits 7–6 are preserved by every writer | `common.parcel_index._entry`, `dvd_display._relocate`, `mmm_plus_branch.relocate_parcel_record` | one MMM+ set and the NA VNS disc | read, write | observed (one MMM+ set and the NA VNS MMM DVD) for the DSA arithmetic; standard §10.2 for the address and the `FFFFFFFF` sentinel |
| 6 | 2 | BS | whole-slot size | `0` marks a split slot, and the word at +2 is then a split-table displacement in SW; the branch writer stores the rounded full length here | `common.parcel_index.entry`, `mmm_plus_branch.relocate_parcel_record`, `dvd_display._relocate`, `build_osm._span_patches` | both | read, write | guest (CU-P2006) installed and displayed a branch whose slot rows these writers had rewritten; standard §10.2 for the `0000` split marker |
| 8 | 4 | ASCII | NUL-terminated logical file name | `0.1` or `0.2`; any other name is refused | `common.parcel_index._entry`, `mmm_plus_branch.relocate_parcel_record` | one MMM+ set | read only | observed (one MMM+ set); no standard table names this field |
| 12 | 8 | BE | preserved bytes | not decoded | the three writers | both | preserve | code |
| 20 | 2 | BS | basic-part size, from the slot start to the end of the road, background and name frames | `0 < basic <= full` is required; the branch writer grows it with the payload | `common.parcel_index._entry`, `mmm_plus_branch`, `dvd_display._relocate`, `build_osm._span_patches` | both | read, write | standard §10.2 (the basic-part size); code for the bound |
| 22 | 6 | BE | preserved words | not decoded | the three writers | both | preserve | code |

### Split table

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | table type | `0164`; every other value is refused | `common.parcel_index._split_table` | one MMM+ set | read only | observed (one MMM+ set); no standard table gives this type number |
| 2 | 2 | SW | record stride | `000E`, so 28 bytes; any other stride is refused | `common.parcel_index._split_table` | one MMM+ set | read only | observed (one MMM+ set) |
| 4 + 28 × i | 28 × 4 | BE | four region-address records, each the same shape as a slot | each row carries its own address at +2, its own size at +6, its name at +8 and its basic size at +20 | `common.parcel_index.entry`, `common.parcel_index._entry`, `cell_entries` | one MMM+ set | read only | code; these four rows are what the neighbouring page leaves at one line, and guest (CU-P2006) displayed a branch installed into one of them |

A subslot is reached only through these four rows, and the reader proves
each of the following before it follows one (code). The subslot index must
be given and must lie in 0 to 3, because the table is fixed at four rows
(code). The subslot's own address must not be
`FFFFFFFF` and its own size must not be zero, so a nested split is refused
rather than followed (code). Its name must be `0.1` or `0.2` and its basic
size must be at least one block and no larger than its full size (code).
Where the parcel kind is `1`, the level record's split pair for that type
must be two by two and the subslot index must be twice the latitude index plus
the longitude index, which is what ties the four rows to the four quadrants
(code).

## Management info header and level record

The management info block opens with four bytes and then an array of
28-byte slot rows in recorded order (code). The level records follow the
distribution header at a stride of 114 or 142 bytes, two observed forms
(observed, one MMM+ set).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | management info type, at the block start | `0064` | `common.parcel_index._block` | one MMM+ set | read only | observed (one MMM+ set) |
| 2 | 2 | SW | record stride, at the block start | `000E`, so 28-byte rows; any other stride is refused | `common.parcel_index._block` | one MMM+ set | read only | code |
| 4 + 28 × i | 28 | BE | slot array, at the block start | one row per parcel slot of the block | `common.parcel_index.entry` | one MMM+ set | read only | code |

The level record carries the level number and the two level counts in its
first word, then the five display-scale flags and the dimension pairs
(standard §10.1, table 36).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | bits 15–10 level number; bits 7–4 count merged from the level above; bits 3–0 count split to the level below | exactly one level-zero row must exist; the route-side level record reuses bits 7–4 and 3–0 for its basic and extension frame-record counts | `common.parcel_index._read_header`; `common.route_region` and `common.dvd_route` for the route word | both | read only | standard §10.1, table 37 and §13.1, table 428; code for the reader |
| 2 | 2 | BE | count of the level's parcel basic and extension frame records | not decoded | none | — | preserve | standard §10.1, table 36 names the field; the offset follows the table order, so the placement is code |
| 4 | 20 | BE | five display-scale flags, four bytes each | `FFFFFFFF` for an unused flag | none | — | preserve | standard §10.1, item h |
| 24 | 2 | bytes plus one | block-set management count, latitude then longitude | each byte stores the count minus one; the reader multiplies the two | `common.parcel_index.area` | one MMM+ set | read only | code; standard §10.1, table 36 names the field |
| 26 | 2 | bytes plus one | block management count, latitude then longitude | the same form | `common.parcel_index._block`, `area` | one MMM+ set | read only | code |
| 28 | 2 | bytes plus one | parcel management count, latitude then longitude | the same form; the split lookup steps from this pair, two bytes per split kind | `common.parcel_index`, `common.road_area.footprint` | one MMM+ set | read only | code |
| 30 | 2 | bytes plus one | split parcel management count, type 1 | exposed as `divisions(1)`; each byte is the count minus one | `common.parcel_index.divisions` | one MMM+ set | read only | standard §10.1, table 36 for the field and its permitted values; code for the offset |
| 32 | 2 | bytes plus one | split parcel management count, type 2 | exposed as `divisions(2)` | `common.parcel_index.divisions` | one MMM+ set | read only | standard §10.1, table 36 for the field and its permitted values; code for the offset |
| 34 | 2 | bytes plus one | split parcel management count, type 3 | exposed as `divisions(3)` | `common.parcel_index.divisions` | one MMM+ set | read only | standard §10.1, table 36 for the field and its permitted values; code for the offset |
| 36 | 2 | SW | displacement from the parcel index start to the level's first block-set record | read as `2 × value − sets_offset`, then divided by the ten-byte set stride | `common.parcel_index._read_header` | one MMM+ set | read only | standard §10.1, item m; code for the arithmetic |
| 38 | 2 | SW | node record size for the level | not decoded | none | — | preserve | standard §10.1, table 36 |
| 40 | — | BE | extension area, one or more words | presence is judged from the record size, which is why the two strides exist; its length is the difference between the 114- and 142-byte strides | `common.parcel_index._read_header` | one MMM+ set | preserve | standard §10.1, table 36; observed (one MMM+ set) for the two strides |

The three split pairs sit two bytes apart, so type 1 is read at +30 and
type 3 at +34, while the lookup that picks one starts from the
parcel-management pair at +28 (code). A byte stores the count minus one,
and the standard limits each count to a power of two from 1 to 256
(standard §10.1, table 36).

The route-side level record carries the region count, the six record
sizes and the extension word, and those three rows are in the route
region section below rather than repeated here (standard §13.1,
table 427).

## Road frame and display classes

The road frame opens with eight bytes, then a four-byte row per display
class and per additional frame (standard §11.2.1, table 81). The reader
requires the header size to equal `8 + 4 × (n + m)` in bytes (code).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 2 | 2 | BE | count of nodes with three or more arms | `FFFF` is the standard's invalid value; the display writer writes its own count of three-arm coordinates | `common.parcel` (`intersection_total`), `display_roads._parcel` | both | write, preserve | standard §11.2.1, item a; code for the writers |
| 5 | 1 | — | count of additional data records | the runtime writer requires at most one, and writes one traffic-code record into it | `display_roads._parcel`, `common.geometry.road_classes` | runtime form only | write | standard §11.2.1, item d (traffic-code frame, compound-node frame, extension, in that order); code for the writer's limit |
| 6 | 2 | BE | bits 15–10 level of the corresponding route-calculation data | the demo reader requires bits 9–0 clear; both writers write `0` | `common.parcel` | both | read, write | standard §11.2.1, table 82 (bits 15–10); code for the zero rule |
| 8 + 4 × i | 4 | BE | displacement in SW from the road frame start, then a polyline count in bits 11–0 | `FFFF` with a zero count marks an absent class; the demo reader also requires bits 15–12 of the count word clear | `common.geometry.road_classes`, `common.parcel`, `route_connector.display_chains` | both | read, write | standard §11.2.2 (offset `FFFF` and count `0000` when absent); code for the reserved bits |
| 8 + 4 × n | 4 | BE | additional-record displacement in SW, then a size word | the reader takes only the first word of each row | `common.geometry.road_classes` | both | read | code |

### The display-class word

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | bits 15–12, the selected scale set | `8` in the demo word, `F` in a display-map word, `E` in the sampled runtime word | `common.parcel` (`DISPLAY_SCALE_WORD`), `display_roads._parcel` | demo `8000`, display map `F000`, runtime template word | read, write | observed (NA VNS MMM DVD) for `E002`; code for the two written words; what a scale set means is unknown |
| 0 | 2 | BE | bits 3–0, an erase flag field | `0` in the demo word and required to be `2` by the runtime writer | `common.parcel`, `display_roads._parcel` | demo and runtime | read, write | code; read elsewhere as an elevation-block erase flag, and the meaning of either value is unknown |
| 0 | 2 | BE | the whole word | the demo reader accepts `8000` and nothing else, so a class word it does not know is refused rather than rebuilt | `common.parcel` | demo | read only | code; guest (CU-P28) rendered an authored parcel pair that reused the template's own word |

### Frames the writers synthesise

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 | BE | traffic-code record: displacement in SW, then the frame size in SW | count word `2`, so four payload bytes; payload `01 00 00 04` | `display_roads._parcel` | runtime form | write | code; standard §11.2.3, table 85 gives the row its offset and size, and no page decodes this payload |
| 0 | 2 | BE | display-layer frame: leading count word | an odd count from 1 to 65, taken from the template's own frame | `display_roads._empty_display_layer` | runtime form | read, write | code; the count's meaning is unknown |
| 2 | 4 × (count // 2) | BE | the pairs that follow the count word | `FFFF 0000` repeated, which is the absent-class encoding of a class row | `display_roads._empty_display_layer` | runtime form | write | code |

The runtime writer gives the two frame rows after the road frame a
synthesised frame of this shape, so a reader sees a header that declares
absent classes and no payload (code). Both frames come from the template
rather than from the authored network, so a build cannot grow them (code).

### Chain header in both widths

The wide header is 16 bytes and the runtime header is 14, and the
attribute word moves with the width (code for the wide one, and observed on
the NA VNS MMM DVD for the runtime one). The sampled runtime chains
keep one size word at +10 and start their attributes at +12, which is the
layout checked on 1,701 chains of four fine-level parcels (observed, NA
VNS MMM DVD).

A routed chain uses the wide header and adds the ID pair, 22 bytes in
total (guest: the two-parcel fixture a CU-P2006 unit routed over, and
observable in its display slots). It sets attribute bit 11, so the pair
is present, and carries `4CD0` at road type 4: bit 10, bit 7, bit 6 and
bit 4 as well (code for the flags, guest for the accepted form). The
display-only writer sets the same ID pair but keeps `0840`.

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 | BE | bits 27–16 link-string size in SW, bits 15–8 flags, bits 7–0 header size in SW | the demo writes header size `8`, the runtime writer `7`; the demo reader rejects bits 31–28 and 15–8 | `common.parcel`, `common.geometry.chain_shapes`, `display_roads._parcel` | both | read, write | standard §11.2, table 91 (erased, time, two extension and street-address flags with the two sizes); code for the widths |
| 4 | 2 | BE | node count in bits 10–0 | the standard allows 1 to 511; the demo rejects bits 15–11 | the same three | both | read, write | standard §11.2, table 92; code for the reserved bits |
| 6 | 2 | BE | shape block size in SW | the demo rejects bits 15–12 | the same three | both | read, write | standard §11.2, table 93; code for the reserved bits |
| 8 | 2 | BE | node-additional block size in SW | the demo writes one two-byte record per node and rejects anything else | `common.parcel` | both | read, write | standard §11.2, table 94 |
| 10 | 2 | BE | elevation block size in SW in the wide header; the runtime display class controls which optional headers are present | zero in generated chains | `common.parcel`, `common.route_connector._rebase_chain` | both | read, write | standard §11.2, table 95; code for the zero |
| 12 | 2 | BE | regulation block size in SW on the wide header; the attribute word on the runtime header | zero in generated wide headers; the narrow header uses this offset for attributes | `common.parcel`, `route_connector.display_chains` | width-dependent | read, write | standard §11.2, tables 90 and 96; code for the shift |
| 14 | 2 | BE | attribute word on the wide header | road type in bits 15–12; bit 11 an ID pair follows, bit 10 set by the connector, bit 9 a four-byte field the readers skip, bit 7 route target, bit 6 omitted differences, bit 4 route-calculation correspondence; a routed chain at road type 4 carries `4CD0`, a display-only chain `0840` | `common.parcel`, `common.road_export`, `route_connector`, `display_roads._routed_chain` | wide header | read, write | standard §11.2, table 98; code for the flags the writers set; guest for the `4CD0` form (the CU-P2006 two-parcel fixture) |
| 16, or 14 on the runtime header | 6 | BE | after the attribute word, when bit 11 is set: a 32-bit number then its endpoint difference | the runtime parcel encoder writes zero difference; stock chains can span multiple IDs | `common.parcel` (`_encode_link`), `route_connector` | both widths | write | code |

## Chain body

The chain body is the shape block, the node records and the
node-additional block, in that order, and the reader requires them to tile
the chain exactly (code).

### Shape record

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | bits 9–0 interpolation point count, bits 15–10 flags | bit 10 marks a bridge; bits 14–13 carry a direction code; the display exporter returns the raw flags | `common.parcel`, `common.road_export` | both | read, write | standard §11.2.8 and code for the exported flag word |
| 2 | 4 | BE | X then Y of the node, in parcel LSB | `0` to `4,095` in a single-frame parcel; an integrated parcel uses the low 13 bits and puts the sub-parcel index in bits 15–13 | `common.parcel`, `common.road_export._integrated_axis` | both | read, write | code; observed (one MMM+ set) that an integrated parcel exists |
| 6 | 2 × count | BE | interpolation points as signed 8-bit deltas per axis | cumulative from the previous point; a step outside −128 to 127 LSB is refused, and a point outside the frame is refused | `common.parcel`, `display_roads._interpolate`, `common.geometry.replace_interpolation` | both | read, write | guest (CU-P28): one edited interpolation byte changed a displayed bend |

### Node record

The record is ten bytes: the attribute word, the change-flag word, the
additional-record offset and the sub-link type (code). Its bit
assignments are the ones the display reader enforces; the route side has
a six-byte record of its own, in the last section (code).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 | BE | word 0: bits 31–30 node kind, 29 boundary, 28 median, 27–25 adjacent direction, 24–21 display class, 20–9 chain, 8–0 node index | kind `3` is reserved and refused; a chain of `FFF` needs the whole field below bit 25 set, so `01FFFFFF`, `41FFFFFF` or `81FFFFFF`. On a boundary node (a chain end on a parcel edge) bit 29 is set, bits 27–25 give the adjacent parcel (0 north, 2 east, 4 south, 6 west) and bits 24–0 name the partner node **in that parcel** | `common.parcel`, `common.road_export`, `display_roads._drawn_node`, `common.parcel_boundaries` (writes boundary nodes) | both | read, write | code for the kinds and the sentinel; observed (one MMM+ set: all 84 boundary nodes of five parcels of one test country) for the boundary form; guest (CU-P2006): guidance creation stops at a parcel edge whose boundary node keeps `FFF` |
| 4 | 2 | BE | word 1: node-additional change flags | bits 15–11 each select one optional word ahead of the regulation pointer; the demo requires the whole word clear, and a routed chain carries `0021` there instead (bits 5 and 0) | `route_connector._rebase_chain`, `common.parcel`, `display_roads._routed_chain` | both; the optional-word reading is the wide writer's | read, write | code; guest for the `0021` form (the CU-P2006 two-parcel fixture) |
| 6 | 2 | BE | word 2: node-additional offset in SW from the road frame start | every writer recomputes it and the demo rejects a record that does not point at its own node-additional row | `common.parcel`, `display_roads._parcel` | both | read, write | code |
| 8 | 2 | BE | word 3: sub-link type | zero in the demo and display writers, which refuse a nonzero value; a routed chain carries `0800` | `common.parcel`, `display_roads._routed_chain` | both | read, write | code for the zero; guest for the `0800` form (the CU-P2006 two-parcel fixture); the role of the bits is unknown |

### Node-additional record

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | displacement in SW from the road frame start to the node's shape record | one two-byte row per node; a moved chain rewrites it, and the connector rebases later chains by the growth | `common.parcel`, `route_connector._rebase_chain` | both | read, write | code |

The block's size word is the only bound on this record, so a row count
that disagrees with the node count is refused rather than padded (code).

## Route region management

Two readers walk the same management header, and they differ in one byte
and in the wide count form (code). The profile byte is `0` on the ordinary
MMM+ layout and `1` on the NA VNS one (code), and the ordinary reader
requires the level stride to be nine words (code).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 12 | 2 | BS | region table size as a 16-bit block count | the low 16 bits only; the reader checks the low word against the walked rows and allows the high word to carry once | `common.dvd_route.RouteTable` | NA VNS | read only | observed (NA VNS MMM DVD): the sampled table runs past 65,535 blocks and the carry is not stored |
| 26 | 4 | BE | common traffic-condition table DSA | `FFFFFFFF`, with a zero size at +30, in one MMM+ set and the NA VNS MMM DVD | no reader reads it; both readers require bytes 14–25 to be zero | both | read only | observed (one MMM+ set and the NA VNS MMM DVD) |
| 47 | 1 | — | profile byte | `0` ordinary MMM+, `1` NA VNS | `common.route_region.RegionTable`, `common.dvd_route.RouteTable` | both | read only | code; observed (one MMM+ set and the NA VNS MMM DVD) that the two layouts exist |
| 48 | 2 | SW | level record stride | `9` words, so 18 bytes | the same two | both | read only | code |
| 50 + 18 × i | 18 | BE | level records, coarsest first after the dummy row | the dummy row's level word is `8000`, which decodes to level −32 | the same two | both | read only | standard §13.1, table 425 and §13.1, table 428; code for the dummy |

The level record itself carries the six record sizes the two readers
check (code). On the ordinary layout a non-dummy row must read `12` for
the region record and `3`, `3`, `7`, `1`, `2` for node, link, cost,
regulation and inter-link cost (code). On the NA VNS layout the same five
words must read `3`, `3`, `7`, `1`, `2` and the flags word's low ten bits
`95`, whose two nibbles are the basic frame-record count `9` and the
extension count `5` (code). Fourteen table entries in the frame are
exactly those two counts (code).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | bits 15–10 signed level number, bits 7–4 basic frame-record count, bits 3–0 extension frame-record count | level −32 marks the dummy; levels run coarse to fine and a repeated or rising level is refused | the two readers | both | read only | standard §13.1, table 428; code for the ordering rule |
| 2 | 2 | BE | region record count for the level | `FFFF` on the finest NA VNS row selects the 32-bit count word after the last level record, and the reader refuses the wide form without it | `common.dvd_route.RouteTable` | NA VNS | read only | observed (NA VNS MMM DVD) |
| 4 | 12 | BE | six record sizes in SW: region, node, link, cost, regulation, inter-link cost | the sizes the readers check, as above | the two readers | both | read only | standard §13.1, table 427; code for the checked values |
| 16 | 2 | BE | level extension word | `8000` on the finest NA VNS row and zero elsewhere; a nonzero word is allowed only on the last row | `common.dvd_route.RouteTable` | NA VNS | read only | observed (NA VNS MMM DVD); the meaning is open |

### Region row and the wide ordinal

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 12 | BE | bounds: north, south, west, east, three-byte sign-magnitude angles in 1/8″ | CU-P2006 Navi maps points into the region with these bounds, not the grid header; a level-1 or level-2 region must be a k × k block of standard cells (4800 × 2400 or 19200 × 9600) on multiples of the cell, k ≤ 7 | `common.route_region.RegionTable`, `common.route_upper.add_upper_level` (writes), `common.route_grid.grid_problems` (checks) | ordinary MMM+ | read, write | standard §13.2; guest (CU-P2006) for the standard-cell rule: the scale word `0x29C8` and a 0.092° route shift on a non-aligned region |
| 12 | 6 | BE | parent ordinal, first-child word and child count | no parent at the top; a child range must hold the row that names it | `common.route_region.RegionTable.parent`, `common.dvd_route` | both | read only | standard §13.2, table 430; code for the checks |
| 14 | 2 | BE | first-child ordinal, or `FFFF` for the wide form | `FFFF` with a positive child count adds a 32-bit first-child word at +24, so the next row starts at +28 | `common.dvd_route.RouteTable` | NA VNS | read only | observed (NA VNS MMM DVD) |
| 18 | 4 | BE | frame DSA, with the allocated length in BS at +22 | `FFFFFFFF` in the dummy row only; a frame must lie past the table and inside the target | both readers | both | read only | standard §13.2 (frame address and length); code for the bounds |

A wide ordinal is a reference the codec refuses rather than follows: when
the frame's +2 word is `FFFF` the header grows to 49 words and the
32-bit ordinal sits at +94, behind a word `0007` whose meaning is open
(observed, NA VNS MMM DVD).

## Route distribution frame

The header is 46 words on the NA VNS layout and 47 on the ordinary MMM+
one (code). Its first two words are the size in SW and the region number,
then a six-byte entry per frame (standard §14.1, table 436), and the
standard allows nine basic entries (standard §14.1, table 437).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | SW | whole header size | `46` accepted by the NA VNS codec and `47` by the ordinary reader; any other value is refused | `common.dvd_route._subframes`, `common.route_region._frames` | both | read only | standard §14.1, table 436 (the size of the whole header); code for the two widths |
| 2 | 2 | BE | region number | must equal the region row's ordinal; `FFFF` selects the wide form and is refused | the same two | both | read only | standard §14.1, item b; code for the refusal |
| 4 | 4 | BE | practical management code | carried from the source frame unchanged, and zero in the traced headers | `common.dvd_route.encode_route_frame` | both | preserve | standard §14.1, item c; observed (one MMM+ set and the NA VNS MMM DVD) that the traced headers carry zero |
| 8 + 6 × i | 6 | BE | entry `i`: displacement in SW from the frame start, then size in SW | entry absent when the size is `0` and the displacement is `FFFFFFFF`; a size of zero with a live displacement is refused | both codecs | both | read, write | standard §14.1, table 437 (size `0000` when there is no data); code for the all-ones displacement |
| 8 | 54 | BE | the nine basic entries: nodes, links, costs, upper nodes, upper links, traffic, statistical costs, node coordinates, road references | the DVD codec decodes nodes, links, costs and coordinates; it preserves remaining subframes as bytes | `common.dvd_route`, `route_region.FRAME_NAMES` | both | read, write | standard §14.1, table 437 |
| 62 | 30 | BE | the five extension entries | extension data-frame records, six bytes each | the same two | both | preserve | standard §14.3, tables 438–439; observed (one MMM+ set and the NA VNS MMM DVD) that five follow the nine |
| 92 | 2 | BE | the extra header word of the 47-word form | one word, and no page gives it a role | `common.route_region._frames` (bounds only) | ordinary MMM+ only | read only | observed (one MMM+ set); the role is unknown |
| — | — | — | zero fill before a subframe, under 32 bytes | a fill must be zero and its length is recorded, so a frame re-encodes to the same bytes | `common.dvd_route._subframes`, `encode_route_frame` | both | read, write | observed (NA VNS MMM DVD): one sampled frame leaves 20 bytes before its companion table |
| — | — | — | the whole frame, over its allocation | a repack keeps the frame's own length and zero-fills the slack, so a rewrite that needs more room is refused instead of moving the region that follows | `route_author.pack_frame`, `common.route_boundary.detach` | ordinary MMM+ | read, write | code; the extended region table allows only the allocation the row declares (standard §13.2) |
| 8 + 6 × 5 | 6 | BE | the traffic entry | `FFFFFFFF` with size `0`, which is what an absent traffic frame is; a zero-word slot with a live displacement is refused | both codecs | both | read only | code; standard §14.1, table 437 lists the traffic-code data frame among the nine |

## Node subframe and its records

The node subframe is a four-word header, one ten-byte rank row per rank
and one six-byte record per node, and the header size must equal
`8 + 10 × ranks` bytes (code). The route readers check every count below
against the rows that follow (code).

### Node subframe header and rank rows

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 8 | BE | header size in SW, node count, directed link count, rank count | the node count may not exceed 8,192 and must equal the sum of the rank row counts; the boundary repair rewrites the directed count at +4 in place | `common.dvd_route._nodes_and_links`, `common.route_region`, `common.route_boundary._rewrite` | both | read, write | standard §14.6, table 444; code for the node bound |
| 8 + 10 × i | 10 | BE | rank row: node count, boundary count, directed count, coverage word, rank word | the writer recomputes the first three and refuses a rank row that disagrees; the boundary repair decrements the directed count at +4 of the row in place | `common.dvd_route._node_bytes`, `common.route_boundary._rewrite` | both | read, write | code; standard §14.6, table 445 names the row |
| 16 | 2 | BE | bits 3–1 rank level, bit 0 average-time presence; bits 15–4 have no verified role | carried unchanged by the DVD codec | `common.dvd_route` | both | preserve | code for the carry; the bit split is the one the profile page records, not one this reader checks |

### Route node record

The record is six bytes, and the two words below are its whole content
(code). The link-block offset is in short words from the link subframe
start, so a block's bounds come from the next node's offset and the end of
the subframe (standard §14.6, table 450, item h).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 | BE | bits 31 erased, 30 boundary upper table present, 29–27 same-node upper-level existence range, 26 compound junction, 25 boundary node, 24–21 link record count minus one, 20 parcel boundary, 19 signal, 18 rotary, 17–0 link-block offset in SW | a range of `0` means no upper-level twin; a count of `F` is the standard's no-records value and decodes to zero rows here; the writer keeps bits 31–25 and 20–18 and recomputes 24–21 and 17–0, and the boundary repair decrements 24–21 and rewrites 17–0 for every node behind a removed row | `common.dvd_route.Node`, `common.route_region`, `common.route_boundary._rewrite` | both | read, write | standard §14.6, tables 449–450; code for the recomputed fields |
| 4 | 2 | BE | high byte regulation record count, low byte inter-link cost count | each count runs 0 to 254; the reader takes the high byte as the regulation rows and requires at least two bytes per row after the directed rows; the boundary repair decrements the high byte by the entries it drops and keeps the low one | the same three | both | read, write | standard §14.6, table 451; code for the byte order |
| — | 2 each | BE | after the last directed row: regulation selectors, two bytes each, and when the upper count is nonzero the upper-row index word | carried verbatim; a row selector nibble of `F` means every arm; only the first of the two bytes is read, and the boundary repair drops an entry that selects a removed slot and shifts the selectors above it down one | `common.dvd_route.Node.tail`, `common.route_region._upper`, `common.route_boundary._regulations` | both | preserve; the repair rewrites the selector byte | code; the second byte's selector bit and traffic code stay unknown to this toolkit |

### The rows a block holds

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | row width × degree | BE | the node's directed rows, from its link-block offset until the first regulation row | exactly the stored degree of rows: there is no fixed slot table, an unused slot spends no bytes, and the next node's offset follows the last row stored; the row width is 6, or 8 when the owner carries the boundary-node flag | `common.route_region.decode_route_frame`, `common.route_boundary._rewrite` | both | read, write | code; observed (one MMM+ set) that every sampled block is exactly `width × degree` plus its regulation and suffix bytes |
| row width × degree | 2 × regulations | BE | the regulation entries of this node | one entry per restricted movement, two bytes each | `common.route_region`, `common.dvd_route.Node.tail` | both | preserve | code; the standard's row width is two bytes, which is the only width the reader accepts (standard §14.7.3, table 24) |

### Directed link rows

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 6 or 8 | BE | the whole row | six bytes inside one region, eight when the owner carries the boundary-node flag, which is the only thing that changes the width | `common.dvd_route.Node.row_width`, `common.route_region` | both | read, write | standard §14.7, item h (the word is absent when the node is not a boundary node); code for the two widths |
| 0 | 2 | BE | bits 15 erased, 14 infrastructure, 12–0 adjacent node ordinal | the standard gives the node number 0 to 8,191; an erased row is skipped by the reader and no sampled stock row sets it (0 of 1,759,781); bit 14 is the `4000` flag the MMM+ writer sets, present on 2.2% of stock rows (`38961` of `1759781`) and not a boundary marker, which is node bit 25 — what bit 14 marks is unknown | `common.route_region`, `common.dvd_route`, `route_author._frames` | both | read, write | standard §14.7, table 455; observed (one MMM+ set) for the two counts |
| 2 | 2 | BE | bit 15 upper, bits 14–0 cost record ordinal | the same cost record may serve both directions of one link, so two rows can share an ordinal; every cost ordinal on the sampled media fits in twelve bits | `common.dvd_route`, `common.route_region` | both | read, write | standard §14.7, table 456; observed (one MMM+ set) for the twelve-bit range |
| 4 | 2 | BE | bits 15, 14, 13 urban, quasi-urban and reverse; 12–9 continuation; 8–0 bearing in degrees | `F` in the continuation means none, so `1E00` is that field with a bearing under 256 rather than a constant; one of the two reciprocal rows carries the reverse bit, and that is the only bit of the word the region reader acts on | `common.dvd_route.Link`, `common.route_region`, `route_author._frames` | both | read, write | standard §14.7, table 457 (bearing measured to a point 40 m along the link); code for the field split (`dvd_route.Link.continuation`, `.bearing`) and for the one bit the region reader acts on |
| 6 | 2 | BE | adjacent region ordinal, present only on a row owned by a boundary node | `FFFF` is the standard's no-region value, and the codec treats a target outside the named region as a reference it does not resolve | `common.dvd_route.Node.row_width`, `common.route_region` | both | read, write | standard §14.7, item h |

### Cost records

The subframe is a three-word header and then two groups: records with a
time word, then records without one (code). The standard's basic stride is
14 bytes and the time word adds two (standard §14.10, table 489).

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 6 | BE | header: size in SW, then the timed and untimed record counts | `3` for the size; a group size that does not fill the subframe is refused | both readers | both | read, write | standard §14.10, table 488; code for the recomputed counts |
| 0 | 4 | BE | record: absolute link number, bits 31–30 the representation qualifier | a number of zero is refused; a span that runs past the 30-bit space is refused | `common.dvd_route.Cost` | both | read, write | standard §14.10, table 490; code for the bounds |
| 4 | 2 | BE | inclusive endpoint difference | `0` for one link number | the same two | both | read, write | standard §14.10, table 489 |
| 6 | 2 | BE | bits 15–13 upper-level existence range, then weighting class, toll, bypass and interior signal count | range 0 means no ancestor link, otherwise the number of route tiers reached by this link | `common.dvd_route.Cost`, `common.route_region._costs`, `common.route_boundary` | both | read, preserve | standard §14.10, table 491. On the sampled MMM+ pair, all 28 qualifying lower slots in the 14 edited implicit rows joined an ancestor cost at the same slot before repair |
| 8 | 2 | BE | access and class word: forward, reverse, centre line, opposite-lane crossing, equal-cost, statistical-cost bits, then lane/width, link kind and road type | bit 15 permits forward travel and bit 14 permits reverse travel | `common.dvd_route.Cost` | NA VNS | read, write | standard §14.10, table 492 |
| 10 | 2 | BE | bit 15 unassigned, bits 14–12 exponent `k`, bits 11–0 magnitude; length is magnitude × 4^k metres | the DVD codec preserves the stored word | both writers | both | read, write | standard §14.10, table 493 excludes magnitudes `FFE` and `FFF`, yet `dvd_route.length_word` can write both while `route_connector.cost_record` refuses them |
| 10 | 2 | BE | the length word as the connector appends it: the template's exponent kept, the computed length written as the magnitude | the connector bounds the magnitude but never the exponent it inherits | `route_connector.cost_record` | ordinary MMM+ | write | code, and it disagrees with the standard's encoding: a template word with a nonzero exponent makes the appended record state length × 4^k rather than the length computed |
| 10 | 2 | BE | the length word as the route walk reads it: the whole sixteen-bit word is added as metres | equal to the magnitude only when the exponent is zero; the authored records write a zero exponent, so an authored frame and its own walk agree | `common.route_region.shortest_route`, `route_author._metres` | ordinary MMM+ | read, write | code |
| 12 | 2 | BE | endpoint node ordinal, preferring the forward start node | a cost must name an endpoint that owns one of its rows | both writers | both | read, write | standard §14.10, item o; code for the check |
| 14 | 2 | BE | time word: bit 15 unassigned, bits 14–12 exponent `m`, bits 11–0 magnitude in units of 4^m tenths of a second | the DVD codec preserves the stored word | `common.dvd_route.time_word`, `common.route_connector.cost_record` | NA VNS | read, write | standard §14.10, table 494 makes `FFF` infinite and `FFE` unknown, and a computed length can land on either magnitude without meaning it |

Two of those rows carry a disagreement with a doc or with the standard,
and neither is resolved here: the length magnitudes and the appended
record's exponent (code). Both are stated in the evidence column rather
than settled in favour of one side (code).

### Coordinate subframe

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 2 | BE | header size in SW | `9`; any other value is refused | both readers | both | read | standard §14.12; code for the value |
| 2 | 6 | BE | latitude and longitude grid widths, three bytes each, sign and magnitude | a non-positive width is refused; for CU-P2006 they must equal the level's standard cell (level 1: 2400 latitude, 4800 longitude; level 2: 9600, 19200) | both readers, `common.route_grid` | both | read, write | standard §14.12; code; guest (CU-P2006) for the standard-cell values |
| 8 | 2 | — | grid rows then columns, one byte each | a zero dimension is refused; for CU-P2006 rows = columns = k, the region row's cell count per axis | both readers, `common.route_grid` | both | read, write | code; guest (CU-P2006) for the square rule; stock levels 4 and 6 are 2 × 1 and 1 × 2 and are refused by the writers |
| 10 | 8 | SW | grid table offset and size, then sample table offset and size | the two tables must tile the subframe, and the sample size must be four bytes per node | both readers | both | read, write | code |
| 18 + 6 × i | 6 | BE | grid row: south latitude then west longitude | one row per cell of the declared grid, row-major from the south-west cell with longitude fastest; for CU-P2006 each origin is the region's south-west corner plus whole cells | both readers, `common.route_grid` | both | read, write | code; guest (CU-P2006): the cell index × 4096 is the local offset |
| 18 + 6 × cells | 4 | BE | bits 31–24 grid row, 23–12 X, 11–0 Y | the cell index must name a row of the declared grid | both readers | both | read, write | standard §14.12; code for the packing |

The display parcel and the route frame quantize independently, so a
coordinate join has to be compared within the route grid's own step
instead of for equality (code).

### Upper-node rows

| Offset | Width | Byte order | Units or pointer base | Values and sentinels | Consumer | Profile or variant | Support | Evidence |
| ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 | BE | table header: row count, then a reserved word | the reserved word has no verified role | `common.route_region._upper` | ordinary MMM+ | read only | observed (one MMM+ set) that the table begins this way; the reserved role is unknown |
| 4 + 6 × i | 6 | BE | row: flags, ancestor node ordinal, upper-link displacement in SW from mapping frame start | the final row of a node has the end flag set. For a changed slice, the repair writes its displacement at row +4 | `common.route_region._upper`, `common.route_boundary` | ordinary MMM+ | read, write | standard §14.8, tables 482–483 and code |
| 4 + 6 × i | 2 | BE | bits 15–12 adjacent count minus one, bit 11 end flag, bit 10 mapping present, 9–0 open | count field `F` is unspecified. With bit 10 clear, a lower link whose cost reaches this tier maps to its same ancestor slot | `common.route_region._upper`, `common.route_boundary` | ordinary MMM+ | read, write | standard §14.8, table 483. Reference repair verifies the explicit costs against the ancestor spans |
| 2 × word offset | 2 × ⌈count / 4⌉ | BE | four selectors per word, least-significant nibble first | position is the ancestor slot and value the lower slot. `F` is unused, including padding and removed lower slots | `common.route_region._upper`, `common.route_boundary`, `route_validate` | ordinary MMM+ | read, write | standard §14.9, tables 484–486, and matched qualified cost spans on an MMM+ pair |
