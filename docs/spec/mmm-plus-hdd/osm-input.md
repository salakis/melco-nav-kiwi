# OpenStreetMap input for a routed MMM+ pair

`build-osm-install` compiles one `.osm` file into the road network the
[MMM+ routing records](routing.md#authoring-a-region-from-a-network)
carry, and writes two installation pairs: a normal pair with the whole
network and a detour pair with one connection removed. The reader is
`common.osm`; the command is `build_osm.py`.

The input is ordinary OSM XML. The reader accepts `<node>` with `lat`
and `lon`, `<way>` with `<nd ref>` and `<tag>`, and `<relation>` with
`<tag>` and `<member>`. A `<bounds>` or `<meta>` element at the top level
is refused, because neither takes part in the network. Ids must be
non-negative decimal integers; a way may appear before the nodes it
references.

An input is compiled in one pass and never re-read, so every statement
below is a property of the file, not of a database extract:

- A way is split wherever an interior node is also used by another way,
  and wherever the same node occurs twice in it. A closed way therefore
  becomes its own ring, and a way that shares a middle node becomes two
  segments.
- Each segment keeps the way's id and records a zero-based segment index.
  Its two ends are OSM node ids written as decimal strings, so two ways
  that name the same node are joined by construction. A crossing that does
  not share a node id stays two separate roads and creates no junction.
- Route nodes are ordered by ascending numeric id when every id is a
  decimal integer, and lexicographically otherwise. Directed rows follow
  the input order.
- The extent is the bounding box of every used node.

## Accepted tags

| Tag | Values | Effect |
| --- | --- | --- |
| `highway` | `motorway`, `motorway_link`, `trunk`, `trunk_link`, `primary`, `primary_link` | road type 4, the one class whose routed encoding a unit has accepted |
| `highway` | any other value, or absent | reported as `unsupported_highway` and the way is skipped |
| `oneway` | `yes`, `true`, `1` / `-1`, `reverse` / `no`, `0`, absent | `forward`, `reverse` or `both` travel in the cost record |
| `oneway` | `reversible`, `alternating`, any other value | `unsupported_oneway`, fatal |
| `access`, `motor_vehicle` | `no`, `private` | `unsupported_access`, fatal |
| `junction` | `roundabout` without an `oneway` tag | `unsupported_implicit_oneway`, fatal |
| `junction` | any other value | reported as `ignored_tag` |
| `bridge` | `yes`, `viaduct` | the display shape flag |
| `layer` | differing values on ways that share a node, highest at least 1 | `unsupported_grade_separation`, fatal; the over-passing ways are skipped |
| `maxspeed`, `lanes`, `surface`, `smoothness`, `name`, `ref`, `layer`, `tunnel`, `width`, `cycleway`, `footway`, `sidewalk`, `lit`, `incline` | any | one `ignored_tag` diagnostic per tag, with a count and at most eight ids |
| `<relation>` with `restriction` | any | `unsupported_restriction`, fatal |

A fatal diagnostic means the statement could change the graph, so the
command refuses the input before it opens an image:

```
melco-nav-kiwi: the input has 1 unsupported statement that could change
connectivity: way 12 is closed to general traffic (12)
```

Everything else is reported and carried on. A skipped way that would
otherwise carry traffic is listed with its id so a caller can decide
whether to re-cut the input.

## What the command writes

```
melco-nav-kiwi build-osm-install template/disc1.iso template/disc2.iso \
  --osm two-path.osm --out out/routed --preserve-layout
```

| Output | Content |
| --- | --- |
| `normal/disc1.iso`, `normal/disc2.iso` | the whole input network |
| `detour/disc1.iso`, `detour/disc2.iso` | the same network with one way removed |
| `build.json` | what each variant carries and what the readback measured |

The display footprint comes from the input extent: exactly two level-zero
parcels must intersect it and share one seam, and the level-1 route region
that holds both is replaced. `--region LEVEL ORDINAL` names the region
instead, and the two parcels keep their logical addresses. A fixture that
covers one parcel, or three, or two that do not touch, is reported and
nothing is written.

The detour pair removes the highest-numbered way on the cheapest route
whose removal still leaves a route between the two dead ends, so the same
input always yields the same detour. `--drop-way ID` names the way
instead. It is refused when the input has no such way, when the way does
not lie on the normal cheapest route between the two dead ends (the
detour pair would then repeat the normal build), and when removing it
leaves no route at all.

The command requires exactly two nodes of degree one. They are the route
endpoints the readback walks between, and any other count is refused with
the number found.

Replacing the region leaves the boundary rows of its neighbours naming
node ordinals the new frame does not have. Before anything is written,
`common.route_boundary.detach` removes each such row and adjusts the node
that owned it — stored degree, both directed counts, its link-block offset
and any regulation entry that selected the removed slot — repacking every
peer inside the allocation it already had. The [boundary repair
step](routing.md#boundary-rows-after-a-replacement) gives the fields it
rewrites and the measurement behind it. A peer's road then dead-ends at
the peer.

The composed route target — the replacement frame plus every boundary
repair — is validated through the route-region validator before either
image exists, and an issue it reports stops the build.

Both pairs are reopened before they are published. Each readback checks
the region bytes, both display slots, the seam junction count and the
cheapest route, and compares that route with a second walk over the input
graph, so a reader disagreement stops the build instead of reaching a
unit.

The two variants are then compared with each other: the removed way has to
be on the normal route, absent from the detour route, and the two way
sequences have to differ.

## `build.json`

The report holds the input, one object per variant and the comparison
between them.

| Key | Content |
| --- | --- |
| `command`, `nodes`, `links`, `junctions`, `diagnostics`, `detour_way` | the input: node and link counts, the junction ids, every diagnostic, and the way the detour removes |
| `region`, `parcels` | the `LEVEL ORDINAL` pair of the replaced region and the two selected parcels |
| `variants.normal`, `variants.detour` | one object per pair, below |
| `distinct` | `way`, `normal_ways`, `detour_ways`, `normal_metres`, `detour_metres` and `shared_ids`, the link ids both routes use |

| Variant key | Content |
| --- | --- |
| `links`, `nodes` | the authored link ids with their ends, lengths and directions, and the node order |
| `expected_route`, `route` | the way sequence the input graph gives, and the one the media carries with its distance, cost ids and node ordinals |
| `features`, `seam_junctions`, `bytes` | what the export and the seam check measured, and the size of both images |
| `detached_boundary_arms` | the number of display nodes detached from the replaced parcels |
| `detached_boundary_links` | totals for `references`, `nodes` and `regulations`, then one `peers` row per repaired region with its own counts and the numbers of changed explicit and implicit mappings |
| `boundary_gate` | the pre-write validator result for the authored region, plus boundary and hierarchy check counts and diagnostics for every `rewritten_peers` entry |

## Limits

The command replaces one level-1 region and two display parcels. The
region's table row, its bounds and its allocation stay as the template
had them, and the authored region carries no boundary, upper-level,
traffic or extension subframes, so a route that would leave the region is
outside this subset. Every parcel, region and road outside the authored
extent, and outside the repaired boundary rows, is inherited from the
template.

The replaced region is an island. Its authored frame has no boundary node
and therefore no cross-region row, and the rows its neighbours held toward
it are removed rather than redirected, so nothing in the rebuilt map
crosses that boundary: a road that met the replaced region now ends at its
peer, and the authored graph starts inside the region.

`oneway` is authored from the two access bits a unit has been observed to
respect, but travel against a one-way has not been observed on a unit.
The display chain carries no marking that would show the direction, so a
one-way road looks like a two-way road on the map.
