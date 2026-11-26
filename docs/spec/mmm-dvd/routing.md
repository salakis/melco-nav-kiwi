# NA VNS DVD routing

The checked CU-P28 runtime DVD stores `REGION.KWI` directly. Resolve a
route region through the [common management records](../common/routing.md)
and read the logical range through the DVD's UDF extents. The route data
and display data use separate management tables. The short display
chain has its attribute at +12 and optional link ID pair at +14.

## Extended region table

This sample has levels −32, 6, 4, 2 and 1, a total of 87,522 region
rows, and 80,123 rows at level 1. The wide form has the following
observed structure.

| Location | Observation |
| --- | --- |
| Header +0, +47 | Header length 72 SW. Byte +47 is 1. |
| Header +12 | Low 16 bits of the region table's length in 32-byte blocks. Adding one block-count carry gives exactly the first route frame from the table address. The general encoding of that carry is open. |
| Final level row +2, +16 | Count word `FFFF` and extension word `8000`. |
| Header +140 | 32-bit level-1 count. It reconciles the per-level counts with the overall header total. |
| Region row +14, +16, +24 | A first-child word `FFFF` with positive count adds a 32-bit first-child ordinal at +24. The next record is then at +28. |
| Route header +2, +92, +94 | Ordinal `FFFF` accompanies a 49-word header, word `0007` and a 32-bit ordinal at +94 in the wide samples. The meaning of `0007` is open. Narrow frames use a 46-word header. |

There are 2,087 extended first-child records. The child ranges resolve
back to their parents. All 87,521 allocated frame spans tile from the
end of the padded table to logical EOF with no gaps. The route header
extension was checked at the transition and the final row. References
from directed boundary links and upper-level tables to wide ordinals
still need a dedicated trace.

## Evidence limits

CU-P28 checks cover the NA VNS sample. The European runtime layout
and CU-P2001E routing behavior need separate checks.

## Read-only guest check

CU-P28 calculated a stock route from the map cursor. The chosen road
crosses two display parcels. Its level-1 seam cost record includes
two consecutive link numbers and has reciprocal directed rows.
The two local route endpoint coordinates agree with the outer display
endpoints within 3.2 m. The display arms have a single shared seam
node and each provides one of the two link numbers. The level-2 parent
has the same span, and the level-4 parent has a wider enclosing span.

The DVD trace covered the whole level-1 route frame, three ancestor
frames and both indexed display slots. The observations do not cover
the management header and selected row on the traced read path.
A second UDF reader confirmed the management and frame bytes.
The guest overlay corroborates the path along the road at the seam.
The start marker covers part of one arm. The trace does not expose
the solver's internal ordered link list.
