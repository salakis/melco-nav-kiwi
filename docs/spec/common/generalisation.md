# What decides what the map shows

A display map is a pyramid of parcel levels. Each level holds its own copy of
the content for a band of display scales. Whether a road, area, POI or place
name appears on the screen depends on three things:

1. **The level that holds it.** Navi reads only the level that covers the current
   scale.
2. **The record's scale flags.** Each level declares up to five scale
   denominators. Every road class, background record and name record carries a
   flag mask that selects which of those scales draw it.
3. **The renderer.** It handles drawing order, user POI-category settings and
   any runtime label collision handling (not yet traced, see
   [Open questions](#open-questions)).

Items 1 and 2 are decided entirely when the map is built. A generator therefore
has to make the cartographic decisions itself, at each scale. The rest of this
page gives the stock evidence and the selection model the OSM generator
follows.

## Levels and scales

`PAR_MNG.ME` level records, EU-2250 (and the generated index):

| Level | Scale denominators | Mask bit per scale |
| --- | --- | --- |
| 0 | 12,500 · 25,000 · 6,250 | 16+8 · 4 · 2 |
| 1 | 50,000 · 100,000 | 16 · 8 |
| 2 | 200,000 · 400,000 | 16 · 8 |
| 3 | 800,000 · 1,600,000 | 16 · 8 |
| 5 | 3,200,000 · 6,400,000 | 16 · 8 |
| 7 | 12,800,000 · 25,600,000 | 16 · 8 |
| 8 | 51,200,000 | 16 |

On levels 1 and up, the mask bit of scale *k* is `16 >> k`. A record with
mask 24 draws at both scales of its level; one with mask 16 only at the
nearer scale. Level 0 lists an empty first slot, so its scales take bits 8, 4
and 2. Stock always sets bit 16 together with 8, which gives the observed
level-0 masks 2, 24, 26, 28 and 30: the combinations of 1:6,250 (2),
1:12,500 (24) and 1:25,000 (4).

## Place names in stock

A lowland window of 1.5° × 4.5° holding two metropolitan cities, A and B,
with a third large city, C, at its edge. Town T lies 25 km from A. These are
the place-name records (name class 3) per level:

| Level | Place labels | Places at the far scale (mask 8) |
| --- | --- | --- |
| 1 | 11,676 | 5,200 (every village has a label at 1:50k; fewer at 1:100k) |
| 2 | 290 | 145, town T included |
| 3 | 14 | 7: A, B, C, a regional capital, two mid-sized towns and town W (below) |
| 5 | 5 | 2: A and B (C only at 1:3.2M) |
| 7 | 0 | Europe-wide only 33 labels, all at the near scale |

What this shows:

* **One record per scale.** A place shown at both scales of a level has two
  label records (mask 16 and mask 8), each with its own position, not one
  record with mask 24. Label placement is decided per scale.
* **Selection is by importance and by spacing, not by population alone.**
  Level 3 keeps town W (about 14,000 inhabitants), the largest town in an
  otherwise empty area, but drops two towns of 70,000–75,000 that lie inside
  the area A and C already label. Town T first appears at level 2, once the
  scale leaves room beside A.
* **Above level 2 there are no place symbols.** Level 1 carries 0xA100 place
  points (6,486 in the window) and level 2 carries 145. From level 3 up, places
  are labels only.
* Name class 7 (mask 0) names a background feature (a lake, a river or an
  area). It is drawn with that feature, so it follows the feature's selection.

## POIs in stock

* Each level carries a fixed set of POI kinds: 287 at level 0, 236 at level 1
  and 16 at level 2. Level 2 keeps airports (0x9500), a few transport kinds
  and the place points. Level 3 has none.
* Level-1 POIs are also thinned per scale (Europe-wide counts): 210,097 draw
  only at 1:50,000 (mask 16), 196,567 at both scales (24) and 3,249 only at
  1:100,000 (8).
* A level-k POI is the same feature as a level-0 POI. Higher levels select
  from lower ones.

## What the generator does today

Checked against the small test build:

* Place labels are written once, with mask 8, at levels 1 and 2. At 1:50,000 no
  place names are drawn.
* No place labels at level 3 and up. The generator had removed settlements
  above level 2 because level 3 has no 0xA100 points, but stock does carry
  labels there.
* POI and road masks are constant per level (roads 14 at level 0 and 24 above,
  POIs 8 at level 1). Nothing is thinned between the two scales of a level.

## Selection model

Everything below runs on OSM data with parameters in **screen units**. A
parameter is a size or a distance on the display. The scale of each record
comes from the level table. The only use of stock is to calibrate the few free
constants once, Europe-wide, and then to check the result.

### Importance

Each candidate gets one importance value. The value is OSM-derived and does
not depend on the area being built:

* **Places.** Ordered by:
  1. capital rank: national capital, then the capital of a region
     (`admin_level` 4), then a district seat (6);
  2. `place` (city > town > village > hamlet > suburb);
  3. `population`, compared on a log scale.

  A national capital outranks any other place.
* **Roads.** Through-traffic importance on the routing graph, i.e. how much
  of the shortest-path traffic between settlements, weighted by their
  importance, a road carries. Ties are broken by `highway` rank. This replaces
  the fixed tag→class table, which only matched one country's road network.
* **POIs.** A tier per kind, such as airport, then hospital, then fuel
  station. Within a tier the order is by name, brand or size.

### Place names: explicit thresholds, then collision

Stock level 3 shows town W and another small town but not the two larger
towns near A and C. That comes from filling empty space: the largest place in each area
is kept, however small it is. OpenMapTiles does the same for places without
a curated rank, keeping 4 per 128-pixel grid cell up to zoom 8. It makes a map
look evenly filled, but the choice can't be explained to a driver. The
generator doesn't fill space at coarse scales. A place is shown when it passes
an importance threshold for the scale and isn't hidden by a more important
label.

How open map styles decide:

| Source | Coarse scales | Collisions |
| --- | --- | --- |
| openstreetmap-carto | Thresholds by population score: ≥ 3,000,000 from zoom 4, ≥ 400,000 from zoom 5, ≥ 70,000 from zoom 6; capitals from zoom 4–5; towns from zoom 9, villages from 12 | The renderer drops overlapping labels, ranked by importance class |
| OpenMapTiles / MapTiler | Rank from the Natural Earth `scalerank` of the matching city (matched by Wikidata or name within 50 km); min zoom `max(3, rank − 1)`; unranked towns from zoom 7, villages from 8 | Sort by rank, place type, population and name length; grid limit for unranked places |
| Natural Earth populated places | Curated `scalerank` / `min_zoom`; "regional significance over population census" | — |

The level scales correspond roughly to web zooms 5–6 (level 7), 7 (level 5),
9 (level 3), 11 (level 2) and 13 (level 1). Our rule therefore takes the
OpenMapTiles approach for the backbone and openstreetmap-carto's population
thresholds as the fallback:

1. **Importance key**, in this order, all from OSM plus Natural Earth (public
   domain), with no stock data:
   1. national capital;
   2. Natural Earth `scalerank`, joined by Wikidata;
   3. regional capital (`capital=4` or `admin_level` 4);
   4. `population` on a log scale;
   5. `place` type.
2. **Threshold per level**, a constant table that is easy to read and review:

   | Level | Shown |
   | --- | --- |
   | 8, 7 | national capitals, and cities with `scalerank` ≤ 2 |
   | 5 | `scalerank` ≤ 4 or population ≥ 500,000; regional capitals |
   | 3 | population ≥ 100,000; regional capitals |
   | 2 | every city, and towns ≥ 10,000 |
   | 1 | every town and village; hamlets at the nearer scale only |

3. **Collision per scale.** Visit by importance. A label whose screen box
   overlaps an accepted label is dropped, or written only for the nearer
   scale.

In the same window, level 5 then shows A, B and C. A regional capital next
to B overlaps it and is dropped. Level 3 adds five cities that have at least
100,000 inhabitants or are regional capitals, and drops town W. A large city
outside the window with a low `scalerank` appears from level 7. These
outcomes follow from the table and can be predicted before a build.

### Selection at a scale: importance with spatial exclusion

For each level and each of its scales:

1. Take the candidates that the next-finer scale kept. Each level is a subset
   of the one below, so no feature appears at a coarse scale without being
   shown at the finer ones.
2. Visit them by decreasing importance.
3. Accept a candidate unless an already accepted one lies within its
   exclusion radius. The radius is the label or symbol footprint on the
   screen (a constant in mm) converted to ground distance at that scale.

Candidates are first limited by the level's threshold (above, for places),
so this step only resolves overlaps. The national capital is always taken
first, and town T is excluded at 1:400,000 and above by A's radius (25 km
apart).

The same procedure selects POIs (per kind tier) and thins roads. A road is
kept at a level when its importance rank falls within the radical-law share
of the network for that scale step.

### Geometry

* **Lines.** Simplified to a tolerance of about 0.35 mm on screen at the
  level's farthest scale. Stock measures 36 m at level 1 (1:100k), about
  145 m at level 2 (1:400k) and about 580 m at level 3 (1:1.6M), the same
  0.36 mm each time.
* **Areas.** Not drawn polygon by polygon: see [Areas](#areas). Coarser
  levels keep an area when it covers at least 4 mm² at the level's farthest
  scale.
* **Labels.** One record per scale, each positioned at that scale. A record
  shown at both scales is written twice.

### Format rules (hard constraints)

These are what the renderer accepts, kept as explicit tables with their
evidence:

* area, line and POI kinds per level;
* no place symbols above level 2;
* no place labels at level 0;
* frame size limits;
* mask bits per scale.

## Checks

These are run on every build, in addition to the stock parity band:

* **Hierarchy invariant.** No accepted place, POI or road has a more
  important rejected candidate inside its exclusion radius at the same scale.
  This catches a small town shown in place of a capital, however it arises.
* **Golden places.** Every national capital is labelled at levels 3 to 7. Every
  regional capital and every city above a population threshold is labelled at
  levels 2 and 3.
* **Subset invariant.** The content of each scale is contained in the
  content of the next-finer scale.
* **Screen density.** Labels and symbols per screen area at each scale stay
  within the band measured on stock.
* **Guest screenshots.** Screenshots at each of the 14 scales on the emulated
  unit, compared side by side with stock for a reference area.

## Open questions

* **Runtime collision.** Whether Navi drops overlapping labels at runtime or
  draws everything its mask selects. The per-scale label records suggest that
  placement is done offline. One guest test would settle it: two overlapping
  place labels in one parcel.
* **Draw order** for different importances and display classes within a frame.
* **POI category settings** on the unit. Which kind codes each user setting
  shows or hides; this decides whether generated kinds react to those settings.
* **Mask meaning at level 0** for its third scale (1:6,250, bit 4).

## Areas

### What stock draws

Six samples of about 20 × 20 km were compared with OSM of the same boxes:

* a dense urban conurbation;
* a capital city;
* a rural region of villages;
* a coastal market town;
* a hill-town region;
* a small mountain country.

Stock draws areas as follows:

* **Built-up is a filled settlement envelope.** No stock area record has a
  hole or a second ring. Features inside a town are drawn on top of the
  envelope, not cut out of it:
  * In the capital, 113 of 114 parks lying inside the town are drawn on top of it.
  * Industrial areas lie on top of built-up in 68–97 % of cases.
  * Parks at the edge of a town are left outside the envelope.
  * The capital is one shape that spans its river. Its built-up area is 258 km²,
    twice the 130 km² of OSM `landuse=residential`.
* **Levels 0 and 1 share the same shapes.** Level 0 adds no detail at
  1:12,500.
* **Sizes.**
  * Towns are at least 1–3 ha; a typical village is about 5 ha.
  * A typical edge segment is 70–120 m long.
  * A sample holds 50–230 built-up polygons. OSM has 400–7,000 urban
    landuse fragments in the same box.
* **Kinds, by overlap with OSM.**
  * *Industrial* covers OSM industrial plus commercial and retail land.
  * *Cemetery* matches cemeteries.
  * *Sports* means golf courses and large sports centres; pitches are not
    drawn.
  * Parking is essentially absent.
  * Gardens, village greens, grass and meadows are never shown as park. Up
    to 98 % of that area is drawn as built-up or not drawn at all.
* **Park/green is mostly forest,** but not consistently. 75–90 % of it
  overlaps OSM forest. The share of forest shown varies by region: 75 % in
  the hill-town region, about 45 % in the capital and the conurbation, 1 % in
  the village region and none in the mountain country. Protected-area
  boundaries do not explain the choice. It reflects the coverage of the
  stock map's sources, not a rule that OSM could reproduce.

### Model

Areas are generalised once, for the far scale of level 1 (1:100,000, where
1 mm is 100 m), and drawn at levels 0 and 1, as in stock. Distances are
given in screen millimetres.

1. **Built-up envelope.**
   * *Source:* residential, commercial, retail, industrial, railway,
     construction, garage, education, religious and institutional land,
     plus schools, universities, hospitals and parking.
   * *Merging:* gaps up to 0.5 mm are closed everywhere. Gaps up to 1.5 mm
     are closed between and around towns, where a town is a piece of at
     least 100 mm² (1 km²).
   * *Holes and strips:* holes are filled, except holes over 10 mm² that are
     at least 30 % open land (forest, fields, meadows, water, parks).
     Strips narrower than 0.5 mm are removed.
   * *Size:* pieces under 5 mm² are kept only when they contain a settlement
     node, which drops isolated farmsteads mapped as residential. The
     minimum is 2 mm².
   * *Edges:* simplified to 0.25 mm.
2. **Overlays** are drawn on top of the envelope. Each is merged, stripped of
   specks, and has holes under a size threshold filled.

   | Layer | Source | Merge gap | Strips removed under | Minimum |
   | --- | --- | --- | --- | --- |
   | Park | `leisure=park` | 0.25 mm | 0.2 mm | 1 mm² |
   | Industrial | industrial, commercial, retail | 0.25 mm | 0.5 mm | 2 mm² |
   | Cemetery | cemetery, grave yard | 0.1 mm | – | 1 mm² |
   | Sports | golf course, sports centre, stadium | 0.1 mm | – | 2 mm² |
   | Lake, river | water areas, riverbanks | 0.1 mm | 0.2 / 0.1 mm | 1 mm² |

3. **Not drawn:**
   * gardens, grass, meadows, village greens, recreation grounds,
     allotments, pitches, playgrounds and parking;
   * forest and other natural landcover.

   Their raw polygons are dropped, not mapped to a kind.

Measured on the samples, the envelope's overlap with stock built-up
(intersection over union) is:

* 0.76 in the capital and 0.68 in the conurbation;
* 0.47–0.59 in the rural samples.

The rural figure is limited by the two sources outlining villages
differently, not by the merge distances. The polygon count per sample is
close to stock: the capital has 588 polygons against stock's 1,318 records (stock
records are cut at parcel boundaries), and our former output had 50,663.

### Forest: measured, not drawn

The map is kept light, so forest is not drawn. The generator keeps the
option measured for adding it later:

* forest and wood drawn as park green;
* drawn *below* the built-up envelope;
* gaps up to 1 mm merged, strips under 1 mm removed;
* holes under 10 mm² filled;
* 5 mm² (5 ha) minimum.

On the samples, this layer:

* reproduces 84–91 % of stock's green in the conurbation, the village region
  and the hill-town region;
* draws far more than stock where stock shows little forest. It covers 40 %
  of the village region, against stock's 1 %, and most of the mountain country.

To enable it, add the layer to the overlays, draw it first, and stop
treating `landuse=forest` / `natural=wood` as handled. A larger minimum at
level 2 would keep that level light.

## Implementation status

The OSM generator follows this model:

| Part | State |
| --- | --- |
| Scale ladder and masks | Every level's scales, nearest first, with their mask bits |
| Place names | Importance key, level thresholds and per-scale collision. One label record per scale; symbols only at levels 1 and 2; nothing at level 0. Natural Earth ranks are supported but not yet joined. |
| POIs | Kind tiers; level 0 shows all tiers, levels 1 and 2 only the top tier; per-scale collision; each level chooses among the POIs of the level below |
| Roads | Route groups ranked by highway rank and length; kept per scale up to 0.135 mm of road per mm² of screen; display class is the farthest scale the road reaches (class 4 ≥ 1:1.6M, 3 ≥ 1:800k, 2 ≥ 1:400k); each class's mask covers the scales it reaches. Two road styles: *stock* draws at each coarse level the roads its route level holds; *shortbread* sets the farthest level per `highway` class, as the Shortbread vector-tile schema does (motorway 7, trunk 5, primary and secondary 3, tertiary 2, residential and unclassified 1, service 0), within the same frame limits |
| Lines | 0.35 mm tolerance at each level's farthest scale; the border is drawn at levels 0–3; rivers at levels 0–1; streams are not drawn |
| Areas | Built-up envelope and overlays (see [Areas](#areas)) at levels 0–1; kinds per level as format rules; minimum 4 mm² at the farthest scale above level 1; no forest; landcover only with `--landcover` |

The small test payload (OSM 2026-10-16) with this model:

* Place names: the capital is the only label from level 3 up. Level 2
  shows 5 names at 1:200,000 and 4 at 1:400,000. Level 1 shows 58 at
  1:50,000 and 45 at 1:100,000.
* Roads, by display class 4/3/2/1: 36 / 20 / 51 / 415 km (80 % class 1).
  Stock Europe-wide is about 3 / 6 / 13 / 78 %.
* Road km against stock for the same area, per level 0/1/2/3: ×1.15, ×1.42, ×1.11,
  ×1.23.
* Level-0 areas:

  | | Records | Vertices |
  | --- | --- | --- |
  | Before | 854 | 4,804 |
  | Now | 120 | 864 |
  | Stock | 59 | 957 |

  Most of the difference from stock is 1–5 ha mountain lakes, which stock
  does not draw there.

Next:

1. **Natural Earth join** for the place backbone.
2. **Collision behaviour on the unit,** then a calibration of the mm constants
   from screenshots at every scale.
3. **Level-2 tertiary roads.** Stock keeps part of its tertiary roads at
   level 2 as a connected network; the share kept falls with the density
   of tertiary roads around them. A selection by continuous road length,
   distance from the classified network and that density, kept connected,
   is the planned replacement for the current all-or-nothing choice.

Country-sized inputs are built in tiles: areas, roads and names are
computed per tile, with an overlap of a few millimetres at the design scale,
and each tile writes into its own range of link IDs.
