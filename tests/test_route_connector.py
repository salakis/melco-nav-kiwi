# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
import tempfile
import unittest

import _fixtures
from melco_nav_kiwi import cli
from melco_nav_kiwi.common import RecordFormatError, UnsupportedRecord
from melco_nav_kiwi.common.parcel import Link, LinkNode, Parcel, Pid, encode_parcel
from melco_nav_kiwi.common.route_connector import (
    Anchor, append_connector_chain, compile_connector, display_chains, junction_ring,
    nearest_anchor, node_positions, node_word, region_payloads,
)
from melco_nav_kiwi.common.route_region import RegionTable, decode_route_frame
from melco_nav_kiwi.route_validate import _display_join

REGION = (1, 0)
SLOT_SIZE = 1024
GROWTH = 22


def angles(*values):
    return b"".join((abs(a) | (0x800000 if a < 0 else 0)).to_bytes(3, "big") for a in values)


def address(n):
    return ((n // 2048) << 8) | ((n % 2048) // 32)


def route_frame(*, costs=(11, 12), allocated=288, boundary=False):
    """Three nodes: 0 and 1 reach node 2 and are not linked to each other."""
    first = 8 if boundary else 6
    second = first + 6
    nodes = struct.pack(">4H", 9, 3, 4, 1) + struct.pack(">5H", 3, 0, 4, 0, 0)
    for flags in (0x2000000 if boundary else 0, first // 2,
                  second // 2 | (1 << 21)):
        nodes += struct.pack(">IH", flags, 0)
    links = struct.pack(">3H", 2, 0, 0x4001)
    if boundary:
        links += struct.pack(">H", 0)
    links += struct.pack(">3H", 2, 1, 0x4001)
    links += struct.pack(">3H", 0, 0, 0x4001) + struct.pack(">3H", 1, 1, 0x4001)
    costs_frame = struct.pack(">3H", 3, 2 + len(costs) - 2, 0)
    for number, node in zip(costs, (0, 1, 2)):
        costs_frame += struct.pack(">I", number)
        costs_frame += struct.pack(">6H", 0, 0x0800, 0xC000, 0x0400, node, 40)
    coordinates = (struct.pack(">H", 9) + angles(26490, 26490)
                   + struct.pack(">BB4H", 1, 1, 9, 3, 12, 6) + angles(0, 0)
                   + struct.pack(">3I", 0x2001, 0x2002, 0x3003))
    frames = [nodes, links, costs_frame, b"", b"", b"", b"", coordinates] + [b""] * 6
    head, body = struct.pack(">4H", 47, REGION[1], 0, 0), b""
    for payload in frames:
        head += struct.pack(">IH", (94 + len(body)) // 2 if payload else 0xFFFFFFFF,
                            len(payload) // 2)
        body += payload
    data = head + b"\0\0" + body
    return data.ljust(allocated, b"\0")


def region_target(allocated=288):
    """A two-level route management table with one level-1 region at 224."""
    frame = route_frame(allocated=allocated)
    header = struct.pack(">HBBIIH", 43, 0, 0, 2, address(128), 2)
    header += bytes(12) + struct.pack(">I", 0xFFFFFFFF) + bytes(16)
    header += struct.pack(">BBH", 2, 0, 9)
    assert len(header) == 50
    levels = struct.pack(">9H", 0x8000, 1, 12, 0, 0, 0, 0, 0, 0)
    levels += struct.pack(">9H", 0x0495, 1, 12, 3, 3, 7, 1, 2, 0)
    table = angles(600, 200, 600, 200) + struct.pack(">3HIH", 0xFFFF, 0, 1,
                                                     0xFFFFFFFF, 0)
    table += angles(600, 200, 200, 600) + struct.pack(">3HIH", 0, 0, 1,
                                                      address(224), len(frame) // 32)
    assert len(table) == 48
    assert len(header) + len(levels) == 86
    return (header + levels).ljust(128, b"\0") + table.ljust(96, b"\0") + frame


def display_slot(size=SLOT_SIZE, *, later_class=False):
    """Four chains meeting in two closed junctions 100 units apart."""
    chains = (
        Link((LinkNode(100, 100, "start"), LinkNode(200, 100, "end", (0, 1, 1))), road_type=4),
        Link((LinkNode(300, 100, "start"), LinkNode(200, 100, "end", (0, 0, 1))), road_type=4),
        Link((LinkNode(100, 200, "start"), LinkNode(200, 200, "end", (0, 3, 1))), road_type=4),
        Link((LinkNode(300, 200, "start"), LinkNode(200, 200, "end", (0, 2, 1))), road_type=4),
    )
    classes = (chains,)
    if later_class:
        classes += ((Link((LinkNode(100, 300, "start"), LinkNode(200, 300, "end")), road_type=4),),)
    parcel = Parcel(corner_lon=Pid.from_degrees(0.0), display_classes=classes,
                    split_merge_id=0xC000)
    return bytes(encode_parcel(parcel)).ljust(size, b"\0")


def anchors(slot):
    """The two junction anchors the connector joins: chain 0 end and chain 2 end."""
    _, spans = display_chains(slot)
    chosen = []
    for span in (spans[0], spans[2]):
        chosen.append(Anchor(span, 1, node_word(slot, span, 1), span.points[1]))
    return chosen


def region_parts(allocated=288):
    data = region_target(allocated)
    table = RegionTable(lambda offset, length: data[offset:offset + length], len(data))
    row = table.region(REGION)
    return data, data[row.start:row.start + row.length], table


class ConnectorCompileTest(unittest.TestCase):
    def compile(self, data, **options):
        frame = decode_route_frame(data, REGION)
        positions = node_positions(frame, region_payloads(data)["coordinates"])
        options.setdefault("link_id", 5000)
        options.setdefault("template_ordinal", 0)
        return compile_connector(data, REGION, 0, 1, positions=positions, **options)

    def test_appends_one_row_and_one_cost_without_moving_ordinals(self):
        data = route_frame()
        compiled = self.compile(data)
        edited = decode_route_frame(compiled.region, REGION)
        stock = decode_route_frame(data, REGION)
        self.assertEqual(len(edited.nodes), 3)
        self.assertEqual([node.links for node in edited.nodes], [2, 1, 2])
        self.assertEqual(len(edited.links), len(stock.links) + 1)
        self.assertEqual(len(edited.costs), len(stock.costs) + 1)
        self.assertEqual([(cost.id, cost.difference, cost.forward, cost.reverse)
                          for cost in edited.costs[:2]],
                         [(cost.id, cost.difference, cost.forward, cost.reverse)
                          for cost in stock.costs])
        self.assertEqual((edited.costs[2].id, edited.costs[2].node,
                          edited.costs[2].forward, edited.costs[2].reverse),
                         (5000, 0, True, False))
        added = [edge for edge in edited.links if edge.node == 0 and edge.slot == 1]
        self.assertEqual([(edge.target, edge.cost, edge.reverse) for edge in added], [(1, 2, False)])
        self.assertEqual([(edge.node, edge.slot, edge.target, edge.cost)
                          for edge in edited.links if edge.node != 0 or edge.slot == 0],
                         [(edge.node, edge.slot, edge.target, edge.cost)
                          for edge in stock.links if edge.node != 0 or edge.slot == 0])
        self.assertEqual(edited.coordinates, stock.coordinates)
        report = compiled.report
        self.assertEqual((report["links_growth"], report["costs_growth"]), (6, 16))
        self.assertEqual(report["used"], 94 + sum(
            len(value) for value in region_payloads(compiled.region).values()))
        self.assertLessEqual(report["used"], report["allocation"])
        self.assertEqual(report["retained_subframes"], ["coordinates"])
        self.assertEqual(report["length_m"], 25)
        self.assertEqual(report["bearing"], 0)
        self.assertEqual(len(compiled.region), len(data))

    def test_rejects_a_repeated_direction(self):
        first = self.compile(route_frame()).region
        with self.assertRaises(RecordFormatError):
            self.compile(first)
        reverse = self.compile(route_frame(), link_id=6000)
        frame = decode_route_frame(reverse.region, REGION)
        positions = node_positions(frame, region_payloads(reverse.region)["coordinates"])
        with self.assertRaises(RecordFormatError):
            compile_connector(reverse.region, REGION, 1, 0, positions=positions,
                              link_id=6001, template_ordinal=0)

    def test_rejects_a_colliding_link_id(self):
        for link_id in (11, 12):
            with self.assertRaises(RecordFormatError):
                self.compile(route_frame(), link_id=link_id)

    def test_rejects_an_allocation_that_cannot_grow(self):
        data = route_frame().rstrip(b"\0")
        self.assertLess(len(data), len(route_frame()))
        with self.assertRaises(UnsupportedRecord):
            self.compile(data)

    def test_rejects_an_unrelated_cost_template(self):
        with self.assertRaises(UnsupportedRecord):
            self.compile(route_frame(costs=(11, 12, 13)), template_ordinal=2)
        with self.assertRaises(UnsupportedRecord):
            self.compile(route_frame(), template_ordinal=2)

    def test_rejects_boundary_and_upper_attachment_nodes(self):
        data = route_frame(boundary=True)
        frame = decode_route_frame(data, REGION)
        positions = node_positions(frame, region_payloads(data)["coordinates"])
        self.assertTrue(frame.nodes[0].boundary)
        with self.assertRaises(UnsupportedRecord):
            compile_connector(data, REGION, 0, 1, positions=positions,
                              link_id=5000, template_ordinal=0)


class ConnectorDisplayTest(unittest.TestCase):
    def test_splices_a_one_way_chain_between_two_junctions(self):
        slot = display_slot()
        grid, spans = display_chains(slot)
        first, second = anchors(slot)
        self.assertEqual([span.count for span in spans], [2, 2, 2, 2])
        self.assertNotEqual(first.point, second.point)
        addresses = {span.address: span for span in spans}
        self.assertEqual([item.address for item in junction_ring(slot, addresses, first)],
                         [(0, 0, 1), (0, 1, 1)])
        self.assertEqual([item.address for item in junction_ring(slot, addresses, second)],
                         [(0, 2, 1), (0, 3, 1)])
        edited = append_connector_chain(slot, first, second, road_type=4, link_id=7000,
                                        display_class=0)
        _, after = display_chains(edited.slot)
        self.assertEqual(len(after), len(spans) + 1)
        self.assertEqual(edited.chain, (0, 4))
        added = [span for span in after if span.address == edited.chain][0]
        self.assertEqual((added.link_id, added.difference), (7000, 0))
        self.assertEqual(added.points, (first.point, second.point))
        self.assertEqual(added.attribute & 0xF000, 4 << 12)
        self.assertTrue(added.attribute & 0x0CD0 == 0x0CD0)
        self.assertFalse(added.attribute & 0x2000)
        direction = struct.unpack_from(">H", edited.slot, added.start + 22)[0]
        self.assertEqual(direction & 0x6000, 0x2000)
        addresses = {span.address: span for span in after}
        for item, expected in ((first, [(0, 0, 1), (0, 4, 0), (0, 1, 1)]),
                               (second, [(0, 2, 1), (0, 4, 1), (0, 3, 1)])):
            span = addresses[item.span.address]
            anchor = Anchor(span, item.node, node_word(edited.slot, span, item.node),
                            span.points[item.node])
            self.assertEqual([other.address for other in junction_ring(edited.slot, addresses, anchor)],
                             expected)
        self.assertGreater(edited.growth, 0)
        self.assertEqual(len(edited.slot), len(slot) + edited.growth)

    def test_rebases_road_relative_pointers_and_preserves_the_slot_tail(self):
        slot = bytearray(display_slot(later_class=True)[:-4] + b"tail")
        _, before = display_chains(slot)
        old = before[-1]
        road = 2 * struct.unpack_from(">H", slot)[0]
        additional = old.words_at + 10 * old.count
        regulation = old.end + 2
        # Add a regulation pointer to the first node of the last chain.
        slot[additional + 2:old.end] = struct.pack(
            ">HHH", (regulation - road) // 2,
            struct.unpack_from(">H", slot, additional + 2)[0], 0x0102)
        del slot[old.end + 4:old.end + 8]
        struct.pack_into(">H", slot, old.words_at + 4, 0x0400)
        struct.pack_into(">H", slot, old.words_at + 16, (additional + 4 - road) // 2)
        struct.pack_into(">H", slot, old.start, (old.end - old.start + 4) // 2)
        struct.pack_into(">H", slot, old.start + 8, 3)
        struct.pack_into(">H", slot, old.start + 12, 1)
        road_size = 36 + 4 * struct.unpack_from(">H", slot, 34)[0] + 4
        struct.pack_into(">H", slot, road_size, (old.end + 4 - road) // 2)
        slot = bytes(slot)
        first, second = anchors(slot)
        edit = append_connector_chain(slot, first, second, road_type=4, link_id=7000,
                                      display_class=0)
        _, after = display_chains(edit.slot)
        spans = {span.address: span for span in after}
        moved = spans[1, 0]
        self.assertEqual(moved.start - old.start, 58)
        self.assertEqual(edit.growth, 64)
        self.assertEqual(edit.slot[-4:], b"tail")
        for span in (spans[edit.chain], moved):
            header_words = struct.unpack_from(">H", edit.slot, span.start + 2)[0]
            shape = span.start + 2 * (header_words & 0xFF)
            additional = span.words_at + 10 * span.count
            for index in range(span.count):
                pointer = struct.unpack_from(">H", edit.slot, span.words_at + 10 * index + 6)[0]
                record_at = additional + 2 * index
                if span == moved and index == 1:
                    record_at += 2
                self.assertEqual(road + 2 * pointer, record_at)
                shape_pointer = struct.unpack_from(">H", edit.slot, road + 2 * pointer)[0]
                self.assertEqual(road + 2 * shape_pointer, shape + 6 * index)
        additional = moved.words_at + 10 * moved.count
        regulation_pointer = struct.unpack_from(">H", edit.slot, additional + 2)[0]
        self.assertEqual(road + 2 * regulation_pointer, moved.end - 2)
        self.assertEqual(edit.slot[moved.end - 2:moved.end], b"\x01\x02")

    def test_rejects_two_anchors_at_one_coordinate(self):
        slot = display_slot()
        first, _ = anchors(slot)
        _, spans = display_chains(slot)
        partner = Anchor(spans[1], 1, node_word(slot, spans[1], 1), spans[1].points[1])
        with self.assertRaises(UnsupportedRecord):
            append_connector_chain(slot, first, partner, road_type=4, link_id=7000,
                                   display_class=0)

    def test_rejects_a_connector_longer_than_one_shape_record(self):
        slot = display_slot()
        first, _ = anchors(slot)
        far = Link((LinkNode(100, 400, "start"), LinkNode(200, 400, "end")), road_type=4)
        parcel = Parcel(corner_lon=Pid.from_degrees(0.0),
                        display_classes=((far,),), split_merge_id=0xC000)
        wide = bytes(encode_parcel(parcel)).ljust(SLOT_SIZE, b"\0")
        _, spans = display_chains(wide)
        second = Anchor(spans[0], 1, node_word(wide, spans[0], 1), spans[0].points[1])
        with self.assertRaises(UnsupportedRecord):
            append_connector_chain(slot, first, second, road_type=4, link_id=7000,
                                   display_class=0)

    def test_nearest_anchor_keeps_the_tolerance(self):
        slot = display_slot()
        grid, _ = display_chains(slot)
        exact = grid.geojson_position(200, 200)
        found, error = nearest_anchor(slot, grid, exact, tolerance=1.0)
        self.assertEqual(found.point, (200, 200))
        self.assertEqual(round(error, 3), 0.0)
        near = grid.geojson_position(200, 260)
        found, error = nearest_anchor(slot, grid, near, tolerance=100.0)
        self.assertEqual(found.point, (200, 200))
        self.assertAlmostEqual(error, 15.0, places=3)
        with self.assertRaises(UnsupportedRecord):
            nearest_anchor(slot, grid, near, tolerance=1.0)


class ConnectorCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.first, self.second = (self.work / ("source%d.iso" % i) for i in (1, 2))
        self.geojson = self.work / "connector.geojson"
        self.output = self.work / "edited"
        self.data = region_target()
        self.slot = display_slot()
        definition = [
            ("REGION.KWI", "REGION.KWI", [("REGION.000", self.data)]),
            ("0.2", "0.2", [("2.000", self.slot)]),
            ("PAR_MNG.ME", "PAR_MNG.ME",
             [("PAR_MNG.000", bytes(_fixtures.parcel_index(len(self.slot), split=False)))]),
        ]
        _fixtures.install_image(self.first, targets=definition,
                                carried=["REGION.000", "2.000", "PAR_MNG.000"],
                                volume_id="KIWI_CONNECTOR_1")
        _fixtures.install_image(self.second, targets=definition, carried=[],
                                current=2, volume_id="KIWI_CONNECTOR_2")

    def positions(self):
        _, region, _ = region_parts()
        frame = decode_route_frame(region, REGION)
        return node_positions(frame, region_payloads(region)["coordinates"])

    def test_command_reports_the_edit_and_leaves_the_sources_alone(self):
        first, second = self.positions()[:2]
        self.geojson.write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"from_node": 0, "to_node": 1, "road_type": 4},
                "geometry": {"type": "LineString", "coordinates": [list(first), list(second)]},
            }],
        }), encoding="utf-8")
        before = [path.read_bytes() for path in (self.first, self.second)]
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = cli.main([
                "add-route-connector", str(self.first), str(self.second),
                "--region", str(REGION[0]), str(REGION[1]),
                "--parcel", "0", "0", "0", "--geojson", str(self.geojson),
                "--out", str(self.output),
            ])
        self.assertEqual(status, 0, stderr.getvalue())
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["link_id"], 13)
        self.assertEqual(report["route"]["links_growth"], 6)
        self.assertEqual(report["route"]["costs_growth"], 16)
        self.assertEqual(report["display"]["growth"], 58)
        self.assertEqual(report["display"]["chain"], 4)
        self.assertEqual(report["volumes"], ["2.000", "PAR_MNG.000", "REGION.000"])
        self.assertEqual(report["new_slot_size"], 1088)
        self.assertEqual(before, [path.read_bytes() for path in (self.first, self.second)])
        self.assertTrue((self.output / "disc1.iso").exists())
        self.assertTrue((self.output / "disc2.iso").exists())


class ConnectorValidateTest(unittest.TestCase):
    """The display join check reads the same parcel the connector rewires."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.first, self.second = (self.work / ("source%d.iso" % i) for i in (1, 2))
        self.geojson = self.work / "connector.geojson"
        self.output = self.work / "edited"
        definition = [
            ("REGION.KWI", "REGION.KWI", [("REGION.000", region_target())]),
            ("0.2", "0.2", [("2.000", display_slot())]),
            ("PAR_MNG.ME", "PAR_MNG.ME",
             [("PAR_MNG.000", bytes(_fixtures.parcel_index(SLOT_SIZE, split=False)))]),
        ]
        for index, disc in enumerate((self.first, self.second)):
            _fixtures.install_image(
                disc, targets=definition,
                carried=["REGION.000", "2.000", "PAR_MNG.000"] if index == 0 else [],
                current=index + 1, volume_id="KIWI_CONNECTOR_V%d" % (index + 1))

    def validate(self, pair, *, parcel=True, tolerance=None):
        args = ["validate-route-region", *map(str, pair), "--region", str(REGION[0]),
                str(REGION[1])]
        if parcel:
            args += ["--parcel", "0", "0", "0"]
        if tolerance is not None:
            args += ["--display-tolerance", str(tolerance)]
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = cli.main(args)
        return status, json.loads(stdout.getvalue() or "null"), stderr.getvalue()

    def test_stock_pair_has_no_link_ids_to_join(self):
        status, report, stderr = self.validate((self.first, self.second))
        self.assertEqual(status, 0, stderr)
        self.assertEqual(report["display"]["chains"], 4)
        self.assertEqual(report["display"]["chains_with_link_id"], 0)
        self.assertEqual(report["display"]["costs_matched"], 0)
        self.assertEqual(report["issues"], [])
        self.assertIn("chains of other parcels", " ".join(report["limits"]))

    def test_edited_pair_joins_its_display_chain(self):
        first, second = self.positions()
        self.geojson.write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"from_node": 0, "to_node": 1, "road_type": 4},
                "geometry": {"type": "LineString", "coordinates": [list(first), list(second)]},
            }],
        }), encoding="utf-8")
        with redirect_stdout(StringIO()) as out:
            status = cli.main([
                "add-route-connector", str(self.first), str(self.second),
                "--region", str(REGION[0]), str(REGION[1]),
                "--parcel", "0", "0", "0", "--geojson", str(self.geojson),
                "--out", str(self.output),
            ])
        self.assertEqual(status, 0)
        built = json.loads(out.getvalue())
        pair = (self.output / "disc1.iso", self.output / "disc2.iso")
        status, report, stderr = self.validate(pair)
        self.assertEqual(status, 0, stderr)
        display = report["display"]
        self.assertEqual(display["chains"], 5)
        self.assertEqual(display["chains_with_link_id"], 1)
        self.assertEqual(display["identity_chains"], 1)
        self.assertEqual(display["costs_matched"], 1)
        self.assertEqual(display["access_agree"], 1)
        self.assertLess(display["links"][0]["endpoint_m"], 0.5)
        self.assertEqual(display["links"][0]["span"], [built["link_id"], built["link_id"]])
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["nodes"], 3)
        self.assertEqual(report["directed_links"], 5)

    def test_join_rejects_span_and_access_changes(self):
        region = region_target()
        table = RegionTable(lambda offset, length: region[offset:offset + length],
                            len(region))
        row = table.region(REGION)
        stock = region[row.start:row.start + row.length]
        frame = decode_route_frame(stock, REGION)
        positions = node_positions(frame, region_payloads(stock)["coordinates"])
        compiled = compile_connector(stock, REGION, 0, 1, positions=positions,
                                     link_id=5000, template_ordinal=0)
        graph = decode_route_frame(compiled.region, REGION)
        first, second = anchors(display_slot())
        edited = append_connector_chain(display_slot(), first, second, road_type=4,
                                        link_id=5000, display_class=0)
        _, chains = display_chains(edited.slot)
        added = [span for span in chains if span.address == edited.chain][0]
        display, issues = _display_join(edited.slot, graph, positions, 30.0)
        self.assertEqual((display["costs_matched"], issues), (1, []))
        moved = bytearray(edited.slot)
        struct.pack_into(">I", moved, added.start + 16, 4999)
        display, issues = _display_join(bytes(moved), graph, positions, 30.0)
        self.assertEqual((display["chains_elsewhere"], display["costs_matched"], issues),
                         (1, 0, []))
        flipped = bytearray(edited.slot)
        struct.pack_into(">H", flipped, added.start + 22, 0x4000)
        _, issues = _display_join(bytes(flipped), graph, positions, 30.0)
        self.assertEqual([issue["kind"] for issue in issues], ["display_access"])
        shifted = bytearray(edited.slot)
        shape = added.start + 22
        struct.pack_into(">H", shifted, shape + 8, second.point[0] + 40)
        _, issues = _display_join(bytes(shifted), graph, positions, 1.0)
        self.assertEqual([issue["kind"] for issue in issues], ["display_geometry"])
        self.assertGreater(issues[0]["error_m"], 1.0)

    def positions(self):
        _, region, _ = region_parts()
        frame = decode_route_frame(region, REGION)
        return node_positions(frame, region_payloads(region)["coordinates"])[:2]


if __name__ == "__main__":
    unittest.main()
