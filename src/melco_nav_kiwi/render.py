# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Draw decoded parcel geometry as a deterministic SVG view.

The renderer works from the decoded model only: a local grid in metres,
the link polylines, node positions and the coordinates that several links
share.  It adds no text from the media and no timestamp, so the same
parcel always produces the same file.
"""

from __future__ import annotations

import html
from typing import List, Optional, Sequence, Tuple

from .common.parcel import Junction, Parcel, junctions

WIDTH = 640
MARGIN = 72
ROAD_COLOUR = "#1d3f66"
JUNCTION_COLOUR = "#b03a2e"
GRID_COLOUR = "#e2e4e7"
TEXT_COLOUR = "#3d4148"
NOTE_COLOUR = "#6b7076"
GRID_STEPS: Tuple[float, ...] = (16.0, 32.0, 64.0, 128.0, 256.0, 512.0, 1024.0, 2048.0)


def parcel_bounds(parcel: Parcel) -> Tuple[float, float, float, float]:
    """Return the parcel frame extent in local metres."""
    return (0.0, 0.0, parcel.frame_metres_x, parcel.frame_metres_y)


def union_bounds(bounds: Sequence[Tuple[float, float, float, float]]):
    """Return the smallest extent that covers every given extent."""
    if not bounds:
        raise ValueError("at least one extent is needed")
    return (min(item[0] for item in bounds), min(item[1] for item in bounds),
            max(item[2] for item in bounds), max(item[3] for item in bounds))


def _grid_step(span: float) -> float:
    for step in GRID_STEPS:
        if span / step <= 6.0:
            return step
    return GRID_STEPS[-1]


def _text(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return "%d" % int(round(value))
    return "%.1f" % value


def render_parcel(parcel: Parcel, title: str,
                  bounds: Optional[Tuple[float, float, float, float]] = None,
                  note: str = "") -> str:
    """Return an SVG document for one decoded parcel."""
    x0, y0, x1, y1 = bounds or parcel_bounds(parcel)
    span_x = max(x1 - x0, 1e-6)
    span_y = max(y1 - y0, 1e-6)
    plot = WIDTH - 2 * MARGIN
    plot_height = WIDTH - 2 * MARGIN - 32
    scale = min(plot / span_x, plot_height / span_y)      # pixels per metre
    left = MARGIN
    top = MARGIN + 24
    right = left + span_x * scale
    bottom = top + span_y * scale

    def screen(x_metres: float, y_metres: float) -> Tuple[float, float]:
        return (left + (x_metres - x0) * scale,
                bottom - (y_metres - y0) * scale)

    step = _grid_step(max(span_x, span_y))
    lines: List[str] = []
    lines.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" data-scale="%.6f" data-bounds="%s,%s,%s,%s">'
        % (WIDTH, WIDTH, WIDTH, WIDTH, scale, _text(x0), _text(y0),
           _text(x1), _text(y1))
    )
    lines.append('<title>%s</title>' % html.escape(title))
    lines.append('<rect width="100%" height="100%" fill="#ffffff"/>')
    lines.append('<text x="%d" y="%d" font-family="Helvetica, Arial, sans-serif" '
                 'font-size="17" fill="%s">%s</text>'
                 % (MARGIN, MARGIN - 24, TEXT_COLOUR, html.escape(title)))

    # Grid and axis labels, in metres.
    value = round(x0 / step) * step
    while value <= x1 + 1e-9:
        px, _ = screen(value, y0)
        lines.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                     'stroke="%s" stroke-width="1"/>'
                     % (px, top, px, bottom, GRID_COLOUR))
        lines.append('<text x="%.2f" y="%.2f" font-family="Helvetica, Arial, '
                     'sans-serif" font-size="11" fill="%s" text-anchor="middle">%s</text>'
                     % (px, bottom + 16, NOTE_COLOUR, _text(value)))
        value += step
    value = round(y0 / step) * step
    while value <= y1 + 1e-9:
        _, py = screen(x0, value)
        lines.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                     'stroke="%s" stroke-width="1"/>'
                     % (left, py, right, py, GRID_COLOUR))
        lines.append('<text x="%.2f" y="%.2f" font-family="Helvetica, Arial, '
                     'sans-serif" font-size="11" fill="%s" text-anchor="end">%s</text>'
                     % (left - 8, py + 4, NOTE_COLOUR, _text(value)))
        value += step
    lines.append('<text x="%.2f" y="%.2f" font-family="Helvetica, Arial, '
                 'sans-serif" font-size="11" fill="%s" text-anchor="end">local metres</text>'
                 % (right, top - 8, NOTE_COLOUR))

    # Roads, numbered in frame order.
    for number, (_class_index, link) in enumerate(parcel.links(), start=1):
        points = [screen(x * parcel.metres_per_lsb_x, y * parcel.metres_per_lsb_y)
                  for x, y in link.polyline()]
        path = " ".join("%.2f,%.2f" % point for point in points)
        lines.append('<polyline points="%s" fill="none" stroke="%s" '
                     'stroke-width="3" stroke-linecap="round" '
                     'stroke-linejoin="round"/>' % (path, ROAD_COLOUR))
        label = "R%d" % number
        anchor = points[len(points) // 2]
        lines.append('<text x="%.2f" y="%.2f" font-family="Helvetica, Arial, '
                     'sans-serif" font-size="12" fill="%s">%s</text>'
                     % (anchor[0] + 6, anchor[1] - 6, ROAD_COLOUR, label))

    # J junctions, numbered from the south-west corner.
    for number, junction in enumerate(_ordered_junctions(parcel), start=1):
        x_metres, y_metres = junction.metres(parcel)
        px, py = screen(x_metres, y_metres)
        lines.append('<circle cx="%.2f" cy="%.2f" r="6" fill="%s" '
                     'stroke="#ffffff" stroke-width="2"/>'
                     % (px, py, JUNCTION_COLOUR))
        lines.append('<text x="%.2f" y="%.2f" font-family="Helvetica, Arial, '
                     'sans-serif" font-size="12" fill="%s">J%d</text>'
                     % (px + 9, py + 4, JUNCTION_COLOUR, number))

    if note:
        lines.append('<text x="%d" y="%d" font-family="Helvetica, Arial, '
                     'sans-serif" font-size="11" fill="%s">%s</text>'
                     % (MARGIN, WIDTH - 24, NOTE_COLOUR, html.escape(note)))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def _ordered_junctions(parcel: Parcel) -> Tuple[Junction, ...]:
    return tuple(sorted(junctions(parcel),
                        key=lambda item: (item.y, item.x)))
