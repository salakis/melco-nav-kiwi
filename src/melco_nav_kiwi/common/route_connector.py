# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Insert one short connector between two existing MMM+ route nodes.

The edit keeps every stock route node, directed-link slot and cost
ordinal in place.  It appends one directed link row to the source node,
one cost record at the end of the timed cost group, one display chain in
the stock parcel, and rewires only the two display junction words that
the new chain joins.  The region frame keeps its allocation; subframes
move only inside it.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, radians
import struct

from .errors import RecordFormatError, UnsupportedRecord
from .geometry import SHAPE_HEADER, ParcelGrid, road_chains, road_classes
from .parcel import Link, LinkNode, _encode_link
from .route_region import RegionKey, RouteFrame, _angle, decode_route_frame, word

BLOCK = 32
FRAME_NAMES = (
    "nodes", "links", "costs", "upper_nodes", "upper_links", "traffic",
    "statistics", "coordinates", "road_reference", "extension_0",
    "extension_1", "extension_2", "extension_3", "extension_4",
)
UNLINKED_NODE = 0x01FFFFFF
REFERENCE_MASK = 0x01FFFFFF
FRAME_TABLE = struct.Struct(">IH")
CHAIN_HEADER = 16
NODE_STRIDE = 10
CHAIN_START = 1 << 30
CHAIN_END = 2 << 30
FORWARD_ONLY = 0x2000
REVERSE_ONLY = 0x4000
DIRECTIONS = {0: "both", 1: "forward", 2: "reverse", 3: "reserved"}
MAX_RING = 32


def _sections(data: bytes) -> list[tuple[str, int, int]]:
    """Return the region subframes in frame-table order with byte bounds."""
    header = word(data, 0) * 2
    if header != 94:
        raise UnsupportedRecord("expected the ordinary 47-word route frame header")
    entries = []
    last = header
    for index, name in enumerate(FRAME_NAMES):
        offset, length = FRAME_TABLE.unpack_from(data, 8 + 6 * index)
        if not length:
            if offset != 0xFFFFFFFF:
                raise RecordFormatError("an absent route subframe has a live offset")
            continue
        start, end = offset * 2, (offset + length) * 2
        if not header <= start < end <= len(data):
            raise RecordFormatError("a route subframe exceeds its allocation")
        if start < last:
            raise RecordFormatError("route subframes overlap or are out of order")
        last = end
        entries.append((name, start, end))
    return entries


def region_payloads(data: bytes) -> dict[str, bytes]:
    """Return each present subframe's bytes."""
    return {name: data[start:end] for name, start, end in _sections(data)}


def _repack(data: bytes, replaced: dict[str, bytes]) -> bytes:
    """Pack the subframes from the header in table order inside the allocation."""
    entries = _sections(data)
    names = {name for name, _, _ in entries}
    if set(replaced) - names:
        raise RecordFormatError("the replacement names a subframe the region lacks")
    head = bytearray(data[:94])
    body = bytearray()
    cursor = 94
    for name, start, end in entries:
        payload = replaced.get(name, data[start:end])
        if not payload or len(payload) % 2:
            raise RecordFormatError("a route subframe must be a nonempty even-length record")
        FRAME_TABLE.pack_into(head, 8 + 6 * FRAME_NAMES.index(name), cursor // 2, len(payload) // 2)
        body += payload
        cursor += len(payload)
    if cursor > len(data):
        raise UnsupportedRecord(
            "the edited region needs %d bytes but its allocation holds %d" % (cursor, len(data))
        )
    return bytes(head + body).ljust(len(data), b"\0")


@dataclass(frozen=True)
class Block:
    """One node's bounded link block."""

    start: int
    end: int
    degree: int
    width: int
    regulations: int
    upper: bool
    suffix: int


def node_blocks(frame: RouteFrame, nodes: bytes, links: bytes) -> list[Block]:
    header = word(nodes, 0) * 2
    offsets = [2 * (struct.unpack_from(">I", nodes, header + 6 * i)[0] & 0x3FFFF)
               for i in range(len(frame.nodes))] + [len(links)]
    blocks = []
    for i, node in enumerate(frame.nodes):
        flags, counts = struct.unpack_from(">IH", nodes, header + 6 * i)
        degree = ((flags >> 21) + 1) & 15
        width = 8 if node.boundary else 6
        start, end = offsets[i], offsets[i + 1]
        used = width * degree + 2 * (counts >> 8) + 2 * bool(node.upper)
        blocks.append(Block(start, end, degree, width, counts >> 8, bool(node.upper),
                            end - start - used))
    return blocks


@dataclass(frozen=True)
class ConnectorEdit:
    """One compiled route-region connector."""

    region: bytes
    report: dict


def cost_record(template: bytes, link_id: int, length: int, node: int, *,
                forward: bool, time: int) -> bytes:
    """Build a one-way timed cost record from a stock template."""
    if len(template) != 16:
        raise RecordFormatError("the cost template must be one timed record")
    record = bytearray(template)
    struct.pack_into(">IH", record, 0, link_id, 0)
    attr = word(template, 8) & 0x3FFF
    attr |= 0x8000 if forward else 0
    struct.pack_into(">H", record, 8, attr)
    if not 1 <= length < 0xFFE:
        raise UnsupportedRecord("the connector length needs a magnitude the template lacks")
    struct.pack_into(">H", record, 10, (word(template, 10) & 0xF000) | length)
    struct.pack_into(">H", record, 12, node)
    struct.pack_into(">H", record, 14, time)
    return bytes(record)


def cost_records(costs: bytes) -> tuple[int, list[bytes]]:
    header, timed, untimed = struct.unpack_from(">3H", costs, 0)
    if header != 3:
        raise UnsupportedRecord("unsupported route cost header size")
    at, records = 6, []
    for index in range(timed + untimed):
        size = 16 if index < timed else 14
        records.append(costs[at:at + size])
        at += size
    if at != len(costs):
        raise RecordFormatError("route cost records do not fill their frame")
    return timed, records


def _bearing(a: tuple[float, float], b: tuple[float, float]) -> int:
    dx = (b[0] - a[0]) * cos(radians((a[1] + b[1]) / 2))
    return round(degrees(atan2(dx, b[1] - a[1]))) % 360


def metres_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle approximation used for connector lengths and tolerances."""
    dx = (b[0] - a[0]) * cos(radians((a[1] + b[1]) / 2))
    return hypot(dx, b[1] - a[1]) * 111_320.0


def node_positions(frame: RouteFrame, coordinates: bytes) -> list[tuple[float, float]]:
    """Decode every route node position as WGS84 degrees."""
    if word(coordinates, 0) != 9:
        raise RecordFormatError("invalid route coordinate header")
    width_x, width_y = _angle(coordinates, 2), _angle(coordinates, 5)
    grids, grid_size, table, size = (2 * n for n in struct.unpack_from(">4H", coordinates, 10))
    origins = []
    for at in range(grids, grids + grid_size, 6):
        origins.append((_angle(coordinates, at + 3), _angle(coordinates, at)))
    if size != 4 * len(frame.nodes):
        raise RecordFormatError("node coordinate count disagrees with the node frame")
    result = []
    for (value,) in struct.iter_unpack(">I", coordinates[table:table + size]):
        row = value >> 24
        if row >= len(origins):
            raise RecordFormatError("a route node uses a missing grid row")
        west, south = origins[row]
        result.append(((west + width_y * ((value >> 12) & 0xFFF) / 4096.0) / 28800.0,
                       (south + width_x * (value & 0xFFF) / 4096.0) / 28800.0))
    return result


def compile_connector(data: bytes, key: RegionKey, source: int, destination: int, *,
                      positions: list[tuple[float, float]], link_id: int,
                      template_ordinal: int) -> ConnectorEdit:
    """Append one one-way link row and its cost record to a level-1 region."""
    frame = decode_route_frame(data, key)
    payloads = region_payloads(data)
    for name in ("nodes", "links", "costs", "coordinates"):
        if name not in payloads:
            raise UnsupportedRecord("the connector needs the %s subframe" % name)
    nodes, links, costs = payloads["nodes"], payloads["links"], payloads["costs"]
    if len(frame.nodes) != len(positions):
        raise RecordFormatError("route node positions do not cover the node frame")
    header, count, directed, ranks = struct.unpack_from(">4H", nodes, 0)
    base = header * 2
    if ranks != 1:
        raise UnsupportedRecord("the connector supports a single route rank")
    rank = struct.unpack_from(">5H", nodes, 8)
    if rank[0] != count or rank[2] != directed:
        raise RecordFormatError("the route rank row disagrees with the node header")
    blocks = node_blocks(frame, nodes, links)
    if not (0 <= source < len(frame.nodes) and 0 <= destination < len(frame.nodes)):
        raise RecordFormatError("the connector names a missing route node")
    if source == destination:
        raise RecordFormatError("the connector needs two different nodes")
    for ordinal in (source, destination):
        node, block = frame.nodes[ordinal], blocks[ordinal]
        if node.boundary:
            raise UnsupportedRecord("the connector needs interior attachment nodes")
        if node.upper:
            raise UnsupportedRecord("the connector needs attachment nodes without upper rows")
        if block.suffix:
            raise UnsupportedRecord("the attachment node link block carries opaque suffix bytes")
        if node.links >= 15:
            raise UnsupportedRecord("the attachment node has no free link slot")
    if any(edge.node == source and edge.target == destination and edge.region == key[1]
           for edge in frame.links):
        raise RecordFormatError("the two nodes are already linked in this region")
    if any(edge.node == destination and edge.target == source and edge.region == key[1]
           for edge in frame.links):
        raise RecordFormatError("the reverse direction already exists")

    timed, records = cost_records(costs)
    if not 0 <= template_ordinal < timed:
        raise UnsupportedRecord("the cost template must be a timed record of this region")
    spot = frame.costs[template_ordinal]
    if spot.node not in (source, destination):
        raise UnsupportedRecord("the cost template must touch an attachment node")
    if link_id in {cost.id for cost in frame.costs} or any(
            cost.id <= link_id <= cost.last_id for cost in frame.costs):
        raise RecordFormatError("the connector link ID collides with an existing cost span")

    a, b = positions[source], positions[destination]
    length = max(1, round(metres_between(a, b)))
    bearing = _bearing(a, b)
    template = records[template_ordinal]
    magnitude = word(template, 10)
    reference = max(1, (magnitude & 0xFFF) << (2 * ((magnitude >> 12) & 7)))
    tenths = max(1, word(template, 14))
    time = max(1, min(0xFFE, round(length * tenths / reference)))
    record = cost_record(template, link_id, length, source, forward=True, time=time)
    slot = blocks[source].degree
    row = struct.pack(">3H", 0x4000 | destination, len(records),
                      (0xF << 9) | (bearing & 0x1FF))
    at = blocks[source].start + blocks[source].width * slot
    edited_links = links[:at] + row + links[at:]
    flags, counts = struct.unpack_from(">IH", nodes, base + 6 * source)
    edited_nodes = bytearray(nodes)
    struct.pack_into(">I", edited_nodes, base + 6 * source,
                     (flags & ~(0xF << 21)) | ((((flags >> 21) + 1) & 0xF) << 21))
    struct.pack_into(">H", edited_nodes, 4, directed + 1)
    struct.pack_into(">H", edited_nodes, 12, rank[2] + 1)
    shift = blocks[source].width // 2
    for index, block in enumerate(blocks):
        if block.start < at:
            continue
        raw = struct.unpack_from(">I", edited_nodes, base + 6 * index)[0]
        if raw & 0x3FFFF != block.start // 2:
            raise RecordFormatError(
                "a node link offset disagrees with its block: node %d at %d holds %d" % (
                    index, block.start // 2, raw & 0x3FFFF))
        struct.pack_into(">I", edited_nodes, base + 6 * index,
                         (raw & 0xFFFC0000) | ((block.start // 2 + shift) & 0x3FFFF))
    edited_costs = bytearray(costs)
    struct.pack_into(">H", edited_costs, 2, timed + 1)
    edited_costs += record
    edited_costs = bytes(edited_costs)
    region = _repack(data, {"nodes": bytes(edited_nodes), "links": edited_links,
                            "costs": edited_costs})
    report = {
        "region": list(key), "link_id": link_id, "cost_ordinal": len(records),
        "cost_template": template_ordinal, "source": source, "destination": destination,
        "source_slot": slot, "length_m": length, "bearing": bearing,
        "time_tenths": time, "forward": True, "reverse": False,
        "nodes_growth": 0, "links_growth": len(edited_links) - len(links),
        "costs_growth": len(edited_costs) - len(costs),
        "allocation": len(data),
        "used": 94 + sum(len(value) for value in _repacked(payloads, edited_nodes,
                                                          edited_links, edited_costs)),
        "retained_subframes": sorted(set(payloads) - {"nodes", "links", "costs"}),
    }
    return ConnectorEdit(region, report)


def _repacked(payloads: dict[str, bytes], nodes: bytearray, links: bytes,
              costs: bytes) -> list[bytes]:
    replaced = {"nodes": bytes(nodes), "links": links, "costs": costs}
    return [replaced.get(name, payloads[name]) for name in _ORDER if name in payloads]


_ORDER = FRAME_NAMES


# -- display records -------------------------------------------------------


@dataclass(frozen=True)
class ChainSpan:
    """One readable display chain of a level-zero parcel slot."""

    display_class: int
    chain: int
    start: int
    end: int
    words_at: int
    count: int
    link_id: int | None
    difference: int
    attribute: int
    direction: int
    points: tuple[tuple[int, int], ...]

    @property
    def address(self) -> tuple[int, int]:
        return self.display_class, self.chain


def display_chains(slot: bytes) -> tuple[ParcelGrid, list[ChainSpan]]:
    """Read every chain of one level-zero parcel slot."""
    grid, classes, extra = road_classes(slot, 0)
    if extra:
        raise UnsupportedRecord("the connector does not handle supplementary road frames")
    spans = []
    for display_class, block in enumerate(classes):
        if block is None:
            continue
        for chain, (start, end) in enumerate(road_chains(slot, block)):
            if word(slot, start) & 0x8000:
                continue
            attribute = word(slot, start + 14)
            link_id = struct.unpack_from(">I", slot, start + 16)[0] if attribute & 0x0800 else None
            difference = word(slot, start + 20) if link_id is not None else 0
            count = word(slot, start + 4) & 0x7FF
            shape_start = start + 2 * (word(slot, start + 2) & 0xFF)
            at, points = shape_start, []
            for _ in range(count):
                _, x, y = SHAPE_HEADER.unpack_from(slot, at)
                points.append((x, y))
                at += SHAPE_HEADER.size + 2 * (word(slot, at) & 0x3FF)
            words_at = shape_start + 2 * (word(slot, start + 6) & 0xFFF)
            direction = (word(slot, shape_start) >> 13) & 3
            spans.append(ChainSpan(display_class, chain, start, end, words_at, count,
                                   link_id, difference, attribute, direction,
                                   tuple(points)))
    return grid, spans


def node_word(slot: bytes, span: ChainSpan, index: int) -> int:
    return struct.unpack_from(">I", slot, span.words_at + NODE_STRIDE * index)[0]


def node_point(slot: bytes, span: ChainSpan, index: int) -> tuple[int, int]:
    return span.points[index]


@dataclass(frozen=True)
class Anchor:
    """One existing display node used as a connector attachment."""

    span: ChainSpan
    node: int
    word: int
    point: tuple[int, int]

    @property
    def address(self) -> tuple[int, int, int]:
        return self.span.display_class, self.span.chain, self.node


def nearest_anchor(slot: bytes, grid: ParcelGrid, point: tuple[float, float], *,
                   tolerance: float) -> tuple[Anchor, float]:
    """Pick the nearest interior display node of the parcel."""
    best = None
    for span in display_chains(slot)[1]:
        for index in range(span.count):
            word = node_word(slot, span, index)
            if word & 0x20000000 or word >> 30 == 3:
                continue
            position = span.points[index]
            lon, lat = grid.geojson_position(*position)
            distance = metres_between((lon, lat), point)
            if distance > tolerance:
                continue
            if best is None or distance < best[0]:
                best = (distance, Anchor(span, index, word, position))
    if best is None:
        raise UnsupportedRecord("no interior display node lies near the route node")
    return best[1], best[0]


def reference(word: int) -> tuple[int, int, int]:
    return (word >> 21) & 0xF, (word >> 9) & 0xFFF, word & 0x1FF


def junction_ring(slot: bytes, spans: dict[tuple[int, int], ChainSpan],
                  anchor: Anchor) -> list[Anchor]:
    """Walk the closed junction ring that contains one anchor."""
    ring = [anchor]
    if anchor.word == UNLINKED_NODE:
        return ring
    address = reference(anchor.word)
    for _ in range(MAX_RING):
        if address == anchor.address:
            break
        if address in (item.address for item in ring):
            raise RecordFormatError("the junction ring does not close on its anchor")
        span = spans.get((address[0], address[1]))
        if span is None or address[2] >= span.count:
            raise UnsupportedRecord("the junction ring leaves the selected parcel")
        item = Anchor(span, address[2], node_word(slot, span, address[2]), span.points[address[2]])
        if item.point != anchor.point:
            raise RecordFormatError("the junction ring reaches a different coordinate")
        ring.append(item)
        address = reference(item.word)
    else:
        raise UnsupportedRecord("the junction ring does not close within its bound")
    if len(ring) < 2:
        raise UnsupportedRecord("the anchor must belong to a closed junction ring")
    return ring


@dataclass(frozen=True)
class DisplayEdit:
    """One compiled display-slot connector."""

    slot: bytes
    growth: int
    chain: tuple[int, int]
    report: dict


def _rebase_chain(slot: bytes, edited: bytearray, span: ChainSpan,
                  road: int, growth: int) -> None:
    """Rebase the road-relative pointers in a chain that moves as a unit."""
    shape = span.start + 2 * (word(slot, span.start + 2) & 0xFF)
    additional = span.words_at + NODE_STRIDE * span.count
    additional_end = additional + 2 * (word(slot, span.start + 8) & 0xFFF)
    regulation = additional_end + 2 * (word(slot, span.start + 10) & 0xFFF)
    regulation_end = regulation + 2 * (word(slot, span.start + 12) & 0xFFF)
    if regulation_end > span.end:
        raise RecordFormatError("the moved chain's blocks exceed its span")
    shift = growth // 2

    def rebase(at: int, value: int) -> None:
        if value + shift > 0xFFFF:
            raise UnsupportedRecord("a moved chain pointer exceeds its word")
        struct.pack_into(">H", edited, at + growth, value + shift)

    for index in range(span.count):
        node = span.words_at + NODE_STRIDE * index
        flags = word(slot, node + 4)
        pointer = word(slot, node + 6)
        at = road + 2 * pointer
        if not additional <= at <= additional_end - 2 or road + 2 * word(slot, at) != shape:
            raise UnsupportedRecord("the moved chain has an unsupported node or shape pointer")
        rebase(node + 6, pointer)
        rebase(at, word(slot, at))
        if flags & 0x0400:
            # Flags 15 through 11 select optional words before the regulation pointer.
            preceding = sum(bool(flags & bit) for bit in (0x8000, 0x4000, 0x2000, 0x1000, 0x0800))
            at += 2 * (1 + preceding)
            if at > additional_end - 2:
                raise RecordFormatError("the regulation pointer exceeds the node-additional block")
            value = word(slot, at)
            if not regulation <= road + 2 * value < regulation_end:
                raise UnsupportedRecord("the moved chain has an unsupported regulation pointer")
            rebase(at, value)
        shape += SHAPE_HEADER.size + 2 * (word(slot, shape) & 0x3FF)


def append_connector_chain(slot: bytes, first: Anchor, second: Anchor, *,
                           road_type: int, link_id: int, display_class: int) -> DisplayEdit:
    """Splice one forward-only connector chain into two existing junctions."""
    grid, spans = display_chains(slot)
    addresses = {span.address: span for span in spans}
    ring_a = junction_ring(slot, addresses, first)
    ring_b = junction_ring(slot, addresses, second)
    if first.point == second.point:
        raise UnsupportedRecord("the two anchors share one display coordinate")
    if not 1 <= road_type <= 15:
        raise UnsupportedRecord("expected a road type from 1 to 15")
    _, classes, extra = road_classes(slot, 0)
    if extra:
        raise UnsupportedRecord("the connector does not handle supplementary road frames")
    block = classes[display_class]
    if block is None:
        raise UnsupportedRecord("the selected display class is absent")
    if block.count >= 0xFFF:
        raise UnsupportedRecord("the display class exceeds its chain limit")
    if any(abs(p - q) > 127 for p, q in zip(first.point, second.point)):
        raise UnsupportedRecord("the connector is longer than one shape record")
    destination = reference(second.word)
    if second.word == UNLINKED_NODE:
        destination = second.address
    nodes = (LinkNode(*first.point, "start", reference=reference(first.word)),
             LinkNode(*second.point, "end", reference=destination))
    road = _road_start(slot)
    encoded = bytearray(_encode_link(Link(nodes, road_type), block.end - road, link_id=link_id))
    struct.pack_into(">H", encoded, 14, (road_type << 12) | 0x0CD0)
    struct.pack_into(">H", encoded, 22, word(encoded, 22) | FORWARD_ONLY)
    road_growth = len(encoded)
    if (word(encoded, 0) & 0xFFF) * 2 != road_growth:
        raise RecordFormatError("the encoded connector chain disagrees with its size word")
    growth = round_blocks(road_growth) * BLOCK
    size_at = 36 + 4 * word(slot, 34) + 4
    road_size = word(slot, size_at)
    road_end = road + 2 * road_size
    if road_size + road_growth // 2 > 0xFFFF:
        raise UnsupportedRecord("the grown road frame exceeds its size word")
    edited = bytearray(slot)
    # Rewire the two junction words first: the destination chain moves with the insert.
    struct.pack_into(">I", edited, _word_offset(first),
                     (first.word & ~REFERENCE_MASK) | (display_class << 21) |
                     (block.count << 9))
    struct.pack_into(">I", edited, _word_offset(second),
                     (second.word & ~REFERENCE_MASK) | (display_class << 21) |
                     (block.count << 9) | 1)
    edited[block.end:block.end] = encoded
    for span in spans:
        if span.start >= block.end:
            _rebase_chain(slot, edited, span, road, road_growth)
    # Put alignment outside the road frame so the following data moves by whole blocks.
    at = road_end + road_growth
    edited[at:at] = bytes(growth - road_growth)
    count_at = road + 10 + 4 * display_class
    struct.pack_into(">H", edited, count_at, (word(slot, count_at) & 0xF000) | (block.count + 1))
    for index, other in enumerate(classes):
        if other is None or other.start < block.end:
            continue
        offset_at = road + 8 + 4 * index
        struct.pack_into(">H", edited, offset_at, word(slot, offset_at) + road_growth // 2)
    struct.pack_into(">H", edited, size_at, road_size + road_growth // 2)
    for entry in range(36 + 4 * word(slot, 34), _header_size(slot) - 5, 6):
        offset = struct.unpack_from(">I", slot, entry)[0]
        if offset == 0xFFFFFFFF or not word(slot, entry + 4):
            continue
        if offset * 2 >= road_end:
            struct.pack_into(">I", edited, entry, offset + growth // 2)
    report = {
        "display_class": display_class, "chain": block.count, "link_id": link_id,
        "road_type": road_type, "growth": road_growth,
        "anchor_source": first.address, "anchor_destination": second.address,
        "ring_source": [item.address for item in ring_a],
        "ring_destination": [item.address for item in ring_b],
        "destination_reference": destination,
    }
    return DisplayEdit(bytes(edited), growth, (display_class, block.count), report)


def _word_offset(item: Anchor) -> int:
    return item.span.words_at + NODE_STRIDE * item.node


def _header_size(slot: bytes) -> int:
    return 2 * word(slot, 0)


def _road_start(slot: bytes) -> int:
    return _header_size(slot)


def parcel_frames(slot: bytes) -> dict[int, tuple[int, int, int]]:
    """Map each present parcel frame index to its table entry and bounds."""
    header = _header_size(slot)
    records = 36 + 4 * word(slot, 34)
    frames = {}
    for index, at in enumerate(range(records, header - 5, 6)):
        offset, size = struct.unpack_from(">IH", slot, at)
        if index >= 3 and not any(slot[at:header]):
            break
        if (offset, size) == (0xFFFFFFFF, 0):
            continue
        frames[index] = (at, offset * 2, size * 2)
    return frames


def basic_end(slot: bytes) -> int:
    """Return the end of the parcel's basic frames."""
    frames = parcel_frames(slot)
    return max(end for index, (_, _, end) in frames.items() if index < 3)


def round_blocks(length: int) -> int:
    return (length + BLOCK - 1) // BLOCK
