# Two-parcel MMM+ display map

`build-display-map` compiles a small road network into two adjacent
level-zero parcels selected through the template's `PAR_MNG.ME`. It
accepts whole parcels and the observed 2 × 2 split layout. The input
envelope must intersect two populated footprints that share an edge.
All coordinates in a feature must belong to one footprint. A seam
crossing is two features with a common endpoint ID on the edge.

## Input

Each feature is a GeoJSON `LineString` with two-dimensional
`[longitude, latitude]` positions in decimal degrees. Give each
endpoint a `from_node` or `to_node` string. Reuse that string for each
incident road at a junction or seam. Give independent endpoints their
own IDs, even at the same position. An interior crossing stays separate
unless the input splits the edges and gives the resulting endpoints a
shared ID.

| Property | Meaning |
| --- | --- |
| `from_node`, `to_node` | Explicit topology. Reused IDs must quantize to the same grid point. |
| `road_type` | Four-bit road class from 0 to 15. Defaults to 3. |
| `bridge` | Boolean. Sets bit 10 of the starting shape word. Defaults to false. |

## Generated records

The writer uses the [index's angular grid](../common/README.md#bounding-box-road-export)
to assign each input point to its nearest normalized grid coordinate.
Endpoint coordinates have at most half a grid unit of quantization
error per axis. Signed byte deltas carry additional samples along each
input segment. Rounding those samples adds at most another half unit
per axis. A shape that collapses to a single point or exceeds the
record's point capacity is rejected.

One chain carries each line. Display class 1 uses scale word `F000`,
as in the sampled detailed parcels. The distribution count includes
each junction with at least three incident chains in that parcel.
Within a parcel, a junction is a closed same-node ring. At a seam,
the ring can name a node on the opposing edge using the boundary bit,
direction code and its class, chain and node indices. Unshared
endpoints carry the all-ones unlinked field.

The distribution header retains the template's geographic fields.
It declares a new road frame, absent background and name frames, and
absent auxiliary frames. The generated region list is empty. The
writer keeps each original slot address, updates the full and basic
size words in the management row, and zeroes the surplus old slot
bytes. Generated frames must fit those existing allocations.

The writer reads the surrounding road records before replacing the
two slots. Retained same-node arms that led into the replaced roads
are detached from those old junctions. Their geometry stays intact.
Those nodes lose their old boundary and navigation-distance flags.
The template continues to supply the coarse map, search and other
install targets. Route planning over the authored roads is future work.

## Packaging and readback

The existing target sizes and volume layout are reused. Both manifests
receive the updated checksums. By default the images are remastered
with their original optical labels and file catalogs. Preserving the
layout instead requires the changed files to fit their original
contiguous extents.

The install manifest is one of those files, and rewriting it can change
its length by a byte when a volume checksum gains a digit. The in-place
path therefore keeps the manifest at the size its extent already declares
(`display_map._fitted`): trailing line endings are added when the rewrite
is short, and when it is long only the carriage return of a trailing
`\r\n` pair is dropped, last one first. The stock manifest mixes the two
endings, and a line reader sees the same records either way, so the
shortened bytes are parsed again before they are used. A rewrite whose
records genuinely need more room than the extent has is refused as
unsupported, with the advice to build without `--preserve-layout`.
`build-osm-install` shares this path through `display_map._rebuild`.

The complete pair is reopened before publication.
The writer compares the installed slot and index bytes, then verifies
the exported shapes, display properties and endpoint groups for the
generated network.

## CU-P2006 check

A factory CU-P2006 guest installed a rebuilt pair, requested disc 2
and returned to disc 1 for navigation. It displayed both authored
parcels and their connecting road in the 100 m 2D view. The authored
window drew only the generated road strokes with the background and
name frames absent. The template continued to supply the coarse map.
