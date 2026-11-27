# Traffic regulation records and their selectors

`standard` A route node's restriction rows are two-byte records that name
the arms they cover and a traffic code, and a conditional code defers to a
traffic-condition table. The display side carries the same code byte in a
container of its own.

`code` No reader or writer in this tree interprets a row or builds one:
the most any of them does with the bytes is range-check byte 0, so
everything this page says about their meaning comes from the standard and
nothing from the media.

Field names for the selector word are in
[routing.md](routing.md#nodes-and-links), the frame a row sits in is in
[route-frame.md](../mmm-dvd/route-frame.md), and the boot that would
settle the guest's behaviour is in
[guest-gates.md](../mmm-dvd/guest-gates.md). The rest of the page gives
the standard's two numbering systems, the selector's three legal
combinations, the condition tables it points at, the display container,
toolkit support and a read-only comparison.

## Evidence tags

A tag opens the claim it covers, and covers that claim to the next tag or
the end of the block. In a table it sits in the Evidence column of every
row.

| Tag | What it covers |
| --- | --- |
| `standard` | Defined by JIS D 0810:2004, cited by chapter and table, and paraphrased only: no table is reproduced. A statement that the text is silent is a statement about the text. |
| `observed` | A value read from sampled bytes, with the sample class named. |
| `guest` | Established by a cold boot or a read on the named board. |
| `code` | Inferred from what the toolkit writes or requires, with no media evidence. |

## Citations and their two series

`standard` The supplied chapter text prints table captions in a series
local to their chapter, while the running text and its cross-references
use a document-global series. The counts below are read from that copy.
This page cites the caption series throughout, and the route-frame and
field pages cite the document-global series; a chapter's offset turns one
into the other. In chapter 14 the two differ by 434: the
regulation record is caption table 24 and the body cites it as table 458.
Chapter 11 differs by 61 and chapter 13 by 423, so a caption number means
nothing without its chapter.

`standard` Section headings in the supplied chapter text lose the leading
chapter digit, so the regulation record's heading prints as 1.7.3 while its
parent section is 14.7 in the contents list and chapter 13 cites 14.11.1
for the condition table. Cite the record as 14.7.3 and the condition frame
as 14.11.

`standard` The informative annex that works through condition layouts
cites the same regulation-record section twice, once as 13.7.3 and once as
16.7.3. Chapter 13 in the supplied text has three sections, 13.1 to 13.3,
so the first citation resolves to nothing; chapter 16 is present but stops
before section 16.7, so the second cannot be checked here. Neither citation
matches the section that defines the record.

## Where a regulation row sits

`standard` A node record's count word at +4 gives the regulation count in
bits 15–8 and the inter-link cost count in bits 7–0, each from 0 to 254
(14.6.4, table 15; the split is table 17).

`standard` Inside the node's link block the arrays follow one another:
directed rows first, then the regulation rows, then the inter-link cost
rows, and after those the upper-node record number, the boundary-link
table and the statistical-cost offsets (14.7.1, table 19).

`standard` A regulation row is two bytes. A third item in its table is an
extension whose presence the node distribution header's declared record
size governs (14.7.3, table 24). The text puts that threshold at two bytes
or more, which is also the base width, so it does not say how a widening
row is told from a base one.

`code` The toolkit accepts one declared width: a level row whose
regulation record size is anything other than 1 short word is refused
(common.route_region, `common.dvd_route`). With the standard's base of
two bytes, that pins every row it reads at 2 bytes and excludes the
extension-bearing width.

`standard` A row exists only for a restricted or qualified movement. The
standard omits it when traffic is unconditionally passable, and the code
table has no value meaning open, so absence of a row — not a code — is how
a node says it restricts nothing (14.7.3, its opening note for the
omission and table 30 for the codes).

`code` The writer never builds one. The bytes after the directed rows are
carried to the next node's block verbatim, and the only requirement is
that the tail covers the regulation and upper-node counts the node
announces (common.dvd_route).

## The selector word

| Offset | Bits | Field | Evidence |
| ---: | --- | --- | --- |
| 0 | 7–4 | Incoming arm: the ordinal of one of the node's link rows | `standard` |
| 0 | 3–0 | Outgoing arm: the same ordinal series | `standard` |
| 1 | 7 | Selector: clear marks a link restriction, set an inter-link restriction | `standard` |
| 1 | 6–0 | Traffic code | `standard` |

`standard` The two nibbles are ordinals into the node's own link rows,
numbered from 0 upward in the order the rows are stored. The standard caps
a node at 15 rows, so the series ends at 14 and the value F is left over as
a reserved code (14.7.2; 14.7.3, table 25).

`standard` Byte 1 holds the selector in its high bit and the code in the
low seven (14.7.3, table 29). The selector decides which reading of a
reserved nibble applies, so the two bytes are one encoding and the second
byte is not a code with a spare flag beside it.

## Three ordinal combinations

| Incoming | Outgoing | What the row selects | Evidence |
| --- | --- | --- | --- |
| 0–14 | 0–14 | One incoming arm against one outgoing arm | `standard` |
| F | 0–14 | That outgoing arm from every incoming arm, or a link restriction on the outgoing side alone | `standard` |
| 0–14 | F | That incoming arm to every outgoing arm, or a link restriction on the incoming side alone | `standard` |

`standard` These are the three cases of section 14.7.3, one table each
(tables 26 to 28). The reserved value means the wildcard in one column and
switches the row to a one-sided link restriction, which is why the
selector bit has to be read before either nibble.

`standard` The informative annex that explains the selector says what the
wildcard is for: one row then stands for a row per arm on that side, which
is how four prohibitions into one node collapse to one. The same annex
works a case in which every movement is passable, notes the wildcard would
be current there, and then says the format writes no inter-link row at all
(annex 6, section 2.2).

`standard` A row with both nibbles reserved is not one of the three. The
available text gives no fourth combination and does not say whether such a
row occurs or what it would mean.

## Traffic codes

| Code | Meaning | Evidence |
| --- | --- | --- |
| `00` | Not examined, or unknown | `standard` |
| `01`–`7A` | Conditional prohibition; the condition is defined in a condition table | `standard` |
| `7B` | Another restriction, prohibiting | `standard` |
| `7C` | Seasonal restriction | `standard` |
| `7D`, `7E` | Reserved | `standard` |
| `7F` | Unconditional prohibition | `standard` |

`standard` This is table 30 of section 14.7.3. It has no value that grants
passage: `00` means unsurveyed, `01` to `7A` defer to a condition, `7B` and
`7C` name a restriction, and `7D` and `7E` are reserved.

`standard` The table gives a meaning per code and nothing about how a
driver should act on one. The runtime effect of `00` is not in the
available text, and neither is the effect of a reserved value a medium
happens to carry.

## Condition tables

`standard` A row holds no pointer to its condition. The code is the whole
key: a reader subtracts the frame's leading code from the code it holds,
multiplies by the declared record size and lands on the record (14.11).

### The frame and its window

`standard` A condition frame opens with a two-byte header holding a
leading code in bits 15–8 and a record count in bits 7–0, then the
declared record size in short words, then the records (14.11, tables 65
and 66).

`standard` The records are consecutive codes from the leading code upward,
one record each, so the frame covers the leading code to the leading code
plus the count less one, and nothing outside that window. A code outside
the window has no entry in that frame (14.11).

`standard` A common frame starts at code `01` and ascends, and holds at
most FC records. A region's own frame is preferred; the common frame may
be consulted only for codes below the region frame's leading code, and a
common frame must not hold a code that the region frame defines (14.11).

`observed` Neither sampled header declares a common condition frame: the
region management header's common-table address at +26 is all ones
(`FFFFFFFF`) on one MMM+ set and on the NA VNS MMM DVD. The
management-header row recording that is in
[routing.md](routing.md#address-and-region-management-records).

### The record interior

`standard` The body of the standard does not define the interior of a
condition record. The record's only field in 14.11.2 (table 68) is the
code, and the text sends the code's actual content to metadata.

`standard` Annex 7 is informative and says of itself that it is not part
of the provisions. It is also the only worked layout in the available
text: one field set for a 6-byte record and a different one for an 8-byte
record.

`standard` The 6-byte example has two forms of its own, chosen by a
selector bit inside the record, so record size is not the only key even
there. The 8-byte example keys its fields off a reason code and carries no
hour flag.

`standard` In the 6-byte example an hour flag spans 24 bits, one per hour,
and the record also groups vehicle classes and either a month-and-day span
or a weekday set. Where the vehicle bits are all clear, the note combines
the content, outside the vehicle bits, with the record that precedes it in
the order the regulation rows present their codes, and shows only the code
of the first combined record in the regulation row.

`standard` Not in the available text: how the 24 hour bits combine. The
note describes the period as a product of the bits, which cannot be read
as a set of hours, and nothing else explains it. Treat the combiner as
unknown.

`standard` Not in the available text: whether record size strictly selects
between the two layouts. The annex keys its two examples by size and then
switches inside the 6-byte example on a bit, and the body declares a size
per frame without making size a selector.

### Where a region's own table is

`standard` The common frame's address, size, filename and record size sit
in the region management distribution header (13.1, table 2).

`standard` A region frame's basic data management records pair an offset
and a size for a condition-code frame (14.2, table 3).

`standard` The available text does not tie those two together: it gives the
region frame's management record an offset and a size for a condition-code
frame, and never says that this entry is where the region's own condition
frame lives. Treat the identity of the region-internal table's location as
unknown.

`code` The toolkit keeps the region's traffic subframe as one of the slots
it carries untouched, and decodes nothing inside it (common.dvd_route
503–515). This tree adds no evidence either way.

## The display-side container

`standard` The display side stores the same code byte in a different
container: a display chain's traffic-regulation information (11.2.12,
tables 69 to 80 in this chapter's caption series).

| Position | Bits | Field | Evidence |
| --- | --- | --- | --- |
| +0 | 15–10 | Count of unconditional rows | `standard` |
| +0 | 9–4 | Count of conditional rows | `standard` |
| +0 | 3–0 | Count of compound-junction rows | `standard` |
| +2 | — | The unconditional rows | `standard` |
| after that | — | The conditional rows, then the compound-junction rows | `standard` |
| last | — | Padding to an even byte length | `standard` |

`standard` A conditional row is one code byte followed by one packed node
byte, and the code byte is defined by reference to the route-side selector
byte of 14.7.3, so the selector bit travels with it (11.2.12, table 74).

`standard` An unconditional row is the node byte alone, and its table gives
it no code field. The code byte appears again only in the conditioned
arrays (tables 74, 75 and 78).

`standard` The packed node byte holds an incoming arm number in bits 7–5,
an incoming direction bit 4, an outgoing arm number in bits 3–1 and an
outgoing direction bit 0. Arm number 0 means every direction on that side
and makes that side's direction bit invalid (table 73).

`standard` The side wildcard therefore returns here as ordinal 0 in a
3-bit field rather than as F in a 4-bit one, and the arm numbers count
appearances around the junction from 1 to 7 instead of indexing link rows.

`code` The toolkit models the container only as a size word and a pointer.
The 12-bit size at +12 of the chain header is read in short words, and a
per-node regulation pointer must land inside the block that size bounds; no
row inside the block is decoded (common.route_connector
common.display_roads).

## What the toolkit does

| Behaviour | Where | Evidence |
| --- | --- | --- |
| Accepts one declared row width, 1 short word | `common.route_region`, `common.dvd_route` | `code` |
| Reads the row count from bits 15–8 of the node's count word | `common.route_region`, `common.dvd_route` | `code` |
| Range-checks both nibbles of byte 0 and lets F through | `common.route_region` | `code` |
| Requires the node's tail to cover the counts, then carries it verbatim | `common.dvd_route` | `code` |
| Never reads byte 1: no selector, no code, no table lookup | no reference under `src/` | `code` |

`code` The one nibble check is unreachable from the suite. It runs inside
a loop over the count, and the count is zero in every frame the suite
builds: both hand-packers in the tests write a zero count word
(`tests/_route`, `tests/test_route_connector`). The only stock-media test
decodes through the DVD codec, which has no such check
(`tests.test_dvd_route`).

## Cost record access bits

`standard` The access bits are the cost record's own forward and reverse
flags, in the word at +8 of the record: bit 15 forward passable, bit 14
reverse (14.10.2, table 58; the cost-record row in
[routing.md](routing.md#cost-records-and-link-ids)).

`standard` That pair is defined to express an all-day one-way restriction
and nothing finer (14.10.2, table 58, note g). A time window, a vehicle
class or a season has no place in it, so no arrangement of these two bits
can stand in for a conditional row.

`standard` For the same one-way movement the standard also offers a pair of
link-restriction rows, one at each end node, with the reserved ordinal on
the side the row does not name (14.7.3).

## The smallest read-only comparison

`code` The procedure needs a reader that already exposes the node count
and the block offset, which this tree's reader does. Beyond that it needs
one medium, one node, no guest and no write.

1. `standard` Pick a node with a non-zero regulation count on a sampled
   medium, reading the count from bits 15–8 of the node record's count
   word. The node subframe already exposes it, so the choice costs no row
   read.
2. `standard` Bound the array. The rows start after the node's directed
   rows, at 6 bytes each, or 8 on a boundary node, and each row is 2 bytes,
   so the count and the block width must agree.
3. `standard` Tabulate byte 0: each nibble against the node's own row
   count, and F against the wildcard. A nibble above the row count that is
   not F has no row to name.
4. `standard` Tabulate byte 1 bit 7 against the shape of the selection:
   one side reserved with one ordinal, or two ordinals.
5. `code` Tabulate byte 1's low seven bits against the paired cost
   record's access pair. The tree already compares those two bits with a
   display chain's direction code
   ([routing.md](routing.md#appending-one-routed-connector), and
   `validate-route-region`). This step asks the same question of the
   regulation byte.
6. `standard` For a code in `01`–`7A`, resolve it against the condition
   frame the region frame's management record names and record whether the
   code lands inside that frame's window. This step rests on the identity
   left open above; if the entry does not read as a condition frame, drop
   the step and record why.

`code` Every tabulation in that report will be a value read from sampled
bytes, so the report names one medium, one node and the sample class it came
from. The comparison below is this page's proposal, not a rule of the
standard.

`code` The encoding is refuted by any one of these:

- a nibble other than F above the node's row count;
- two ordinals with the selector clear, or a reserved nibble with the
  selector set, if the selector is meant to follow the restriction kind;
- a conditional code with no entry in any declared condition window;
- a `7F` row whose direction pairs with an access bit still set while the
  opposed direction is open.

`code` It is confirmed when one node's rows come out clean on every
one of those counts: each nibble names a row or is F, bit 7 splits the rows
by selection shape, every conditional code lands inside a declared window,
and every `7F` row agrees with a closed access bit. That is one node of one
medium, which is what one medium can buy.

`code` The observation still missing afterwards is whether the guest
honours the code: that a `7F` arm is refused, that a conditional code is
ignored outside its window, and that `00` has an effect at all. The
guest acceptance procedure is in
[guest-gates.md](../mmm-dvd/guest-gates.md). No further read-only
comparison, on this medium or any other, closes it.
