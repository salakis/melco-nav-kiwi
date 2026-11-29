# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Compile OpenStreetMap XML into the ordinary road-network model.

The reader keeps what the display and routing writers can encode: road
order, node identity at junctions, a road type, a bridge flag and a
travel direction. A way is cut at every node another way uses and at
every node it uses twice, so a junction keeps one node id and a closed
way keeps its ring.

A gap in the input becomes a diagnostic instead of a guess. Every
diagnostic carries a stable kind, and ``fatal`` marks the kinds that
can change the authored connectivity:

``unsupported_highway``
    No ``highway`` tag, or one whose road type is unverified. Reported
    and skipped, but not fatal: the way carries no road to lose.
``unsupported_access``
    ``access`` or ``motor_vehicle`` denies general traffic.
``unsupported_oneway``
    A ``oneway`` value that is not a fixed direction, such as
    ``reversible`` or ``alternating``.
``unsupported_implicit_oneway``
    ``junction=roundabout`` without a ``oneway`` tag.
``unsupported_grade_separation``
    Two ways meet at a shared node with different ``layer`` values.
``degenerate_geometry``
    A way that does not span two distinct positions.
``unsupported_restriction``
    A relation that carries a ``restriction`` tag.
``unknown_way``
    A ``drop_way`` target the network does not hold.
``ignored_tag``
    A tag that the model does not encode, reported once per tag.

Only road type 4 has a verified routed encoding, so ``SUPPORTED_HIGHWAYS``
maps the six motorway, trunk and primary values to it and nothing else.
``ROUTED_ROAD_TYPE`` names that value for callers that author routed
chains.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import cos, hypot, radians
from pathlib import Path
import re
from xml.etree import ElementTree

from .errors import RecordFormatError
from .geometry import METRES_PER_DEGREE_LATITUDE
from .road_area import check_bbox

SUPPORTED_HIGHWAYS: dict[str, int] = {
    "motorway": 4,
    "motorway_link": 4,
    "trunk": 4,
    "trunk_link": 4,
    "primary": 4,
    "primary_link": 4,
}
ROUTED_ROAD_TYPE = 4

# Tags with no place in the model, reported once per tag with a way count.
_IGNORED_TAGS = (
    "maxspeed", "lanes", "surface", "smoothness", "name", "ref", "layer", "tunnel",
    "width", "cycleway", "footway", "sidewalk", "lit", "incline", "junction",
)
_DENIED = frozenset(("no", "private"))
_FORWARD = frozenset(("yes", "true", "1"))
_REVERSE = frozenset(("-1", "reverse"))
_TWO_WAY = frozenset(("no", "0"))
_REFERENCE_LIMIT = 8
_IDENTITY = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class OsmRoad:
    """One road segment in OSM node order."""

    way_id: int
    segment: int
    ends: tuple[str, str]
    points: tuple[tuple[float, float], ...]
    road_type: int
    bridge: bool
    direction: str


@dataclass(frozen=True)
class Diagnostic:
    """One reported feature of the input."""

    kind: str
    detail: str
    ids: tuple[str, ...]
    fatal: bool


@dataclass(frozen=True)
class OsmNetwork:
    """The compiled roads, their shared node ids and everything reported."""

    roads: tuple[OsmRoad, ...]
    junctions: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...]
    bounds: tuple[float, float, float, float]  # west, south, east, north


@dataclass(frozen=True)
class _Way:
    """A way with the tag decisions the reader makes once."""

    way_id: int
    nodes: tuple[str, ...]
    tags: dict[str, str]
    road_type: int | None
    direction: str | None
    layer: int
    bridge: bool


def read_osm(text: str) -> OsmNetwork:
    """Compile OSM XML into roads, junctions and diagnostics."""
    positions, ways, restrictions = _read_document(text)
    diagnostics = []
    candidates = []
    for way in ways:
        _check_references(way, positions)
        reason = _assess(way)
        if reason is None:
            candidates.append(way)
        else:
            diagnostics.append(reason)
    for relation in restrictions:
        diagnostics.append(Diagnostic(
            "unsupported_restriction",
            f"relation {relation} carries a restriction tag; turn restrictions are not encoded",
            (relation,), True,
        ))
    candidates, conflicts = _grade_separation(candidates)
    diagnostics += conflicts
    roads, junctions, collapsed = _split(candidates, positions)
    diagnostics += collapsed
    kept = {road.way_id for road in roads}
    diagnostics += _ignored_tags([way for way in candidates if way.way_id in kept])
    if not roads:
        raise RecordFormatError("the input has no supported road")
    return OsmNetwork(tuple(roads), junctions, tuple(diagnostics), _bounds(roads))


def load_osm(path: str) -> OsmNetwork:
    """Read an OSM XML file and compile it."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise RecordFormatError(f"cannot read the OSM XML: {error}") from error
    return read_osm(text)


def to_geojson(network: OsmNetwork) -> dict:
    """Return the FeatureCollection that ``display_roads.read_network`` accepts."""
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[longitude, latitude] for longitude, latitude in road.points],
                },
                "properties": {
                    "from_node": road.ends[0],
                    "to_node": road.ends[1],
                    "road_type": road.road_type,
                    "bridge": road.bridge,
                },
            }
            for road in network.roads
        ],
    }


def drop_way(network: OsmNetwork, way_id: int) -> OsmNetwork:
    """Return the network without one way's segments, with new junctions and bounds."""
    roads = [road for road in network.roads if road.way_id != way_id]
    diagnostics = network.diagnostics
    if len(roads) == len(network.roads):
        diagnostics = diagnostics + (Diagnostic(
            "unknown_way",
            f"way {way_id} is not in the network, so nothing was dropped",
            (str(way_id),), True,
        ),)
    if not roads:
        raise RecordFormatError("the input has no supported road")
    return OsmNetwork(tuple(roads), _junctions(roads), diagnostics, _bounds(roads))


def describe(network: OsmNetwork) -> str:
    """Return a short plain-text summary for a command's report."""
    ways = len({road.way_id for road in network.roads})
    text = (f"{_plural(len(network.roads), 'segment')} from {_plural(ways, 'way')}, "
            f"{_plural(len(network.junctions), 'junction')}, "
            f"{round(_length(network.roads))} m of road")
    if network.diagnostics:
        fatal = sum(1 for item in network.diagnostics if item.fatal)
        text += (f"; {_plural(len(network.diagnostics), 'diagnostic')}"
                 f" ({fatal} fatal)")
    return text + "; bounds " + ", ".join(_degree(value) for value in network.bounds)


def _plural(number: int, word: str) -> str:
    """Return a count with its word in the matching number."""
    return f"{number} {word}{'' if number == 1 else 's'}"


def _degree(value: float) -> str:
    """Format one degree value without trailing zeros."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _length(roads: tuple[OsmRoad, ...]) -> float:
    """Return the total road length in metres at each segment's mid latitude."""
    total = 0.0
    for road in roads:
        for (x, y), (next_x, next_y) in zip(road.points, road.points[1:]):
            scale = METRES_PER_DEGREE_LATITUDE * cos(radians((y + next_y) / 2))
            total += hypot((next_x - x) * scale, (next_y - y) * METRES_PER_DEGREE_LATITUDE)
    return total


def _root(text: str) -> ElementTree.Element:
    """Parse the document and check that it is an OSM one."""
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise RecordFormatError(f"cannot read the OSM XML: {error}") from error
    if root.tag != "osm":
        raise RecordFormatError(f"expected an osm element, not {root.tag!r}")
    return root


def _read_document(text: str) -> tuple[dict[str, tuple[float, float]], list[_Way], list[str]]:
    """Read node positions, ways and restricted relation ids in document order."""
    positions: dict[str, tuple[float, float]] = {}
    ways: list[_Way] = []
    restrictions: list[str] = []
    for element in _root(text):
        if element.tag == "node":
            _read_node(element, positions)
        elif element.tag == "way":
            ways.append(_read_way(element))
        elif element.tag == "relation":
            _read_relation(element, restrictions)
        else:
            raise RecordFormatError(f"unexpected {element.tag!r} element in the OSM document")
    return positions, ways, restrictions


def _identity(element: ElementTree.Element, name: str) -> str:
    """Return an element's non-negative decimal id."""
    text = element.get("id")
    if text is None:
        raise RecordFormatError(f"{name} has no id attribute")
    if not _IDENTITY.fullmatch(text.strip()):
        raise RecordFormatError(f"{name} {text!r} has a non-integer id")
    return str(int(text))


def _angle(element: ElementTree.Element, node: str, name: str, limit: float) -> float:
    """Return one node coordinate in decimal degrees."""
    text = element.get(name)
    if text is None:
        raise RecordFormatError(f"node {node} has no numeric {name}")
    try:
        value = float(text)
    except ValueError:
        raise RecordFormatError(f"node {node} has no numeric {name}") from None
    if not -limit <= value <= limit:
        raise RecordFormatError(f"node {node} has {name} {value!r} outside the valid range")
    return value


def _read_node(element: ElementTree.Element, positions: dict[str, tuple[float, float]]) -> None:
    """Store one node position under its decimal id."""
    node = _identity(element, "node")
    if node in positions:
        raise RecordFormatError(f"node {node} appears twice")
    positions[node] = (_angle(element, node, "lon", 180.0),
                       _angle(element, node, "lat", 90.0))
    for child in element:
        if child.tag != "tag":
            raise RecordFormatError(f"node {node} has an unexpected {child.tag!r} element")


def _tag(element: ElementTree.Element, tags: dict[str, str], owner: str) -> str:
    """Store one tag and return its key, rejecting a half-written pair."""
    key, value = element.get("k"), element.get("v")
    if key is None or value is None:
        raise RecordFormatError(f"{owner} has a tag without k and v")
    tags[key.strip()] = value.strip()
    return key.strip()


def _reference(element: ElementTree.Element, way: str) -> str:
    """Return one way node reference as a decimal id."""
    text = element.get("ref")
    if text is None:
        raise RecordFormatError(f"way {way} has a node reference without a ref attribute")
    if not _IDENTITY.fullmatch(text.strip()):
        raise RecordFormatError(f"way {way} has a non-integer node reference {text!r}")
    return str(int(text))


def _read_way(element: ElementTree.Element) -> _Way:
    """Read one way's ordered node references and its tag decisions."""
    way = _identity(element, "way")
    nodes: list[str] = []
    tags: dict[str, str] = {}
    for child in element:
        if child.tag == "nd":
            nodes.append(_reference(child, way))
        elif child.tag == "tag":
            _tag(child, tags, f"way {way}")
        else:
            raise RecordFormatError(f"way {way} has an unexpected {child.tag!r} element")
    return _Way(int(way), tuple(nodes), tags, SUPPORTED_HIGHWAYS.get(tags.get("highway", "")),
                _direction(tags), _layer(tags), _bridge(tags))


def _read_relation(element: ElementTree.Element, restrictions: list[str]) -> None:
    """Record the relations that carry a turn restriction."""
    relation = _identity(element, "relation")
    restricted = False
    for child in element:
        if child.tag == "tag":
            key = _tag(child, {}, f"relation {relation}")
            restricted = restricted or key == "restriction"
        elif child.tag != "member":
            raise RecordFormatError(
                f"relation {relation} has an unexpected {child.tag!r} element")
    if restricted:
        restrictions.append(relation)


def _direction(tags: dict[str, str]) -> str | None:
    """Map the oneway tag onto the three supported directions."""
    value = tags.get("oneway", "").strip().lower()
    if not value or value in _TWO_WAY:
        return "both"
    if value in _FORWARD:
        return "forward"
    if value in _REVERSE:
        return "reverse"
    return None


def _layer(tags: dict[str, str]) -> int:
    """Return the layer tag as an integer, or zero when it is absent or odd."""
    try:
        return int(tags.get("layer", "").strip())
    except ValueError:
        return 0


def _bridge(tags: dict[str, str]) -> bool:
    """Return whether the way is tagged as a bridge."""
    return tags.get("bridge", "").strip().lower() in ("yes", "viaduct")


def _assess(way: _Way) -> Diagnostic | None:
    """Return the diagnostic that leaves a way out, or None to keep it."""
    if way.road_type is None:
        highway = way.tags.get("highway")
        detail = (f"way {way.way_id} has highway {highway!r}, which has no verified road type"
                  if highway else f"way {way.way_id} has no highway tag")
        return Diagnostic("unsupported_highway", detail, (str(way.way_id),), False)
    for name in ("access", "motor_vehicle"):
        value = way.tags.get(name, "").strip().lower()
        if value in _DENIED:
            return Diagnostic(
                "unsupported_access",
                f"way {way.way_id} has {name}={value}; access restrictions are not encoded",
                (str(way.way_id),), True,
            )
    if way.direction is None:
        return Diagnostic(
            "unsupported_oneway",
            f"way {way.way_id} has oneway={way.tags.get('oneway', '')!r}, "
            "which is not a fixed direction",
            (str(way.way_id),), True,
        )
    if _roundabout(way) and "oneway" not in way.tags:
        return Diagnostic(
            "unsupported_implicit_oneway",
            f"way {way.way_id} is a roundabout without a oneway tag; the implied "
            "direction is not guessed",
            (str(way.way_id),), True,
        )
    return None


def _roundabout(way: _Way) -> bool:
    """Return whether the way is tagged as a roundabout."""
    return way.tags.get("junction", "").strip().lower() == "roundabout"


def _check_references(way: _Way, positions: dict[str, tuple[float, float]]) -> None:
    """Raise when a way names a node the document does not define."""
    for node in way.nodes:
        if node not in positions:
            raise RecordFormatError(f"way {way.way_id} refers to node {node}, "
                                    "which the document does not define")


def _grade_separation(ways: list[_Way]) -> tuple[list[_Way], list[Diagnostic]]:
    """Refuse the ways that claim a vertical separation at a shared node."""
    owners: dict[str, list[_Way]] = defaultdict(list)
    for way in ways:
        for node in set(way.nodes):
            owners[node].append(way)
    dropped = set()
    diagnostics = []
    for node in sorted(owners, key=int):
        group = owners[node]
        layers = {way.layer for way in group}
        if len(group) < 2 or len(layers) < 2 or max(layers) < 1:
            continue
        over = sorted((way for way in group if way.layer >= 1), key=lambda way: way.way_id)
        dropped.update(way.way_id for way in over)
        crossed = ", ".join(f"way {way.way_id} (layer {way.layer})" for way in group)
        diagnostics.append(Diagnostic(
            "unsupported_grade_separation",
            f"node {node} joins {crossed}; a grade-separated crossing is not encoded",
            (node,) + tuple(str(way.way_id) for way in over), True,
        ))
    return [way for way in ways if way.way_id not in dropped], diagnostics


def _split(ways: list[_Way], positions: dict[str, tuple[float, float]]
           ) -> tuple[list[OsmRoad], tuple[str, ...], list[Diagnostic]]:
    """Cut every way into segments at shared nodes and repeated nodes."""
    shared = Counter(node for way in ways for node in set(way.nodes))
    roads: list[OsmRoad] = []
    diagnostics = []
    for way in ways:
        if len({positions[node] for node in way.nodes}) < 2:
            diagnostics.append(Diagnostic(
                "degenerate_geometry",
                f"way {way.way_id} does not span two distinct positions",
                (str(way.way_id),), True,
            ))
            continue
        repeated = Counter(way.nodes)
        cuts = [index for index, node in enumerate(way.nodes)
                if shared[node] > 1 or repeated[node] > 1]
        for segment, (start, end) in enumerate(_runs(len(way.nodes), cuts)):
            nodes = way.nodes[start:end + 1]
            roads.append(OsmRoad(
                way.way_id, segment, (nodes[0], nodes[-1]),
                tuple(positions[node] for node in nodes),
                way.road_type, way.bridge, way.direction or "both",
            ))
    return roads, _junctions(roads), diagnostics


def _runs(length: int, cuts: list[int]) -> list[tuple[int, int]]:
    """Return the inclusive index runs that break at each cut."""
    edges = sorted({0, length - 1}.union(cuts))
    return list(zip(edges, edges[1:]))


def _junctions(roads: list[OsmRoad]) -> tuple[str, ...]:
    """Return the node ids that two or more road ends share, ascending."""
    counts = Counter(node for road in roads for node in road.ends)
    return tuple(sorted((node for node, count in counts.items() if count > 1), key=int))


def _bounds(roads: list[OsmRoad]) -> tuple[float, float, float, float]:
    """Return the tight bounds of every used node position."""
    xs, ys = zip(*(point for road in roads for point in road.points))
    bounds = (min(xs), min(ys), max(xs), max(ys))
    check_bbox(bounds)
    return bounds


def _ignored_tags(ways: list[_Way]) -> list[Diagnostic]:
    """Report the tags the model does not encode, once per tag."""
    counts: Counter[str] = Counter()
    owners: dict[str, list[str]] = defaultdict(list)
    for way in ways:
        for tag in _IGNORED_TAGS:
            if tag not in way.tags or (tag == "junction" and _roundabout(way)):
                continue
            counts[tag] += 1
            if len(owners[tag]) < _REFERENCE_LIMIT:
                owners[tag].append(str(way.way_id))
    return [Diagnostic(
        "ignored_tag",
        f"tag {tag!r} on {_plural(counts[tag], 'way')} is not encoded",
        tuple(owners[tag]), False,
    ) for tag in _IGNORED_TAGS if tag in counts]
