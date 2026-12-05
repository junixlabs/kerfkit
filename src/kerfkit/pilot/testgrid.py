"""Power x speed test grid as G-code and SVG.

Columns are power (percent of $30), rows are speed (mm/min). Each cell is a filled square (scan lines) or an outline,
labelled with single-stroke numbers from kerfkit's font. Optionally adds kerfkit's slot gauge / kerf test sheet as a
second SVG, so one session gives both the power/speed answer and the kerf.

This only writes files. Nothing is sent to a machine: run the G-code through the gated job path (frame first, confirm
at the machine) or open the SVG in your laser software and set each cell's power and speed there.

All sizes are parameters. The defaults are layout choices, not recommended laser settings: there is no universal
starting power or speed, which is the point of running a grid.
"""
from __future__ import annotations

from xml.sax.saxutils import quoteattr

from .. import font
from ..svgout import n4, poly_d

LABEL_H = 3.0   # label text height, mm


def _fmt(x: float) -> str:
    return n4(round(x, 4))


def _check(powers, speeds, cell_mm, gap_mm, line_interval_mm, passes):
    if not powers or not speeds:
        raise ValueError("give at least one power and one speed")
    if any(not (0 < p <= 100) for p in powers):
        raise ValueError("powers are percent of $30 and must be in (0, 100]")
    if any(s <= 0 for s in speeds):
        raise ValueError("speeds must be > 0 mm/min")
    if len(powers) * len(speeds) > 400:
        raise ValueError("more than 400 cells; split the grid")
    if cell_mm <= 0 or gap_mm < 0 or line_interval_mm <= 0 or passes < 1:
        raise ValueError("cell_mm > 0, gap_mm >= 0, line_interval_mm > 0 and passes >= 1 are required")
    if cell_mm / line_interval_mm > 2000:
        raise ValueError("line_interval_mm is too small for this cell size")


def _label_strokes(text: str, x: float, y_top: float) -> list[list[tuple[float, float]]]:
    """Polylines (mm, y down) with the label's top-left at (x, y_top)."""
    return font.text(text, x, y_top + LABEL_H, LABEL_H)


def generate_test_grid(powers_percent, speeds_mm_min, s_max: float = 1000.0, cell_mm: float = 10.0,
                       gap_mm: float = 3.0, mode: str = "fill", line_interval_mm: float = 0.2, passes: int = 1,
                       origin_mm=(0.0, 0.0), label_power_percent: float | None = None,
                       label_speed_mm_min: float | None = None, labels: bool = True,
                       kerf_sheet_thickness_mm: float | None = None, kerf_guess_mm: float = 0.15) -> dict:
    """Returns {"gcode", "svg", "kerf_sheet_svg" (optional), "summary"}.

    s_max: the machine's $30 (S value for 100 %). Labels are scored at label_power_percent / label_speed_mm_min
    (default: the lowest power and the highest speed in the grid).
    """
    powers = [float(p) for p in powers_percent]
    speeds = [float(s) for s in speeds_mm_min]
    _check(powers, speeds, cell_mm, gap_mm, line_interval_mm, passes)
    if mode not in ("fill", "outline"):
        raise ValueError("mode is 'fill' or 'outline'")
    if s_max <= 0:
        raise ValueError("s_max ($30) must be > 0")
    lp = min(powers) if label_power_percent is None else float(label_power_percent)
    ls = max(speeds) if label_speed_mm_min is None else float(label_speed_mm_min)
    if not (0 < lp <= 100) or ls <= 0:
        raise ValueError("label power must be in (0, 100] and label speed > 0")

    # Layout in a y-down frame (like the SVG); converted to machine Y-up for the G-code.
    speed_txt = [f"{s:g}" for s in speeds]
    power_txt = [f"{p:g}" for p in powers]
    left = (max(font.text_width(t, LABEL_H) for t in speed_txt) + 3.0) if labels else 0.0
    top = (LABEL_H + 3.0) * 2 if labels else 0.0
    pitch = cell_mm + gap_mm
    width = left + len(powers) * pitch - gap_mm
    height = top + len(speeds) * pitch - gap_mm

    cells = []
    for j, sp in enumerate(speeds):
        for i, pw in enumerate(powers):
            x0, y0 = left + i * pitch, top + j * pitch
            cells.append({"power_percent": pw, "speed_mm_min": sp, "s": round(s_max * pw / 100.0, 3),
                          "box_mm": [x0, y0, x0 + cell_mm, y0 + cell_mm]})

    strokes: list[list[tuple[float, float]]] = []
    if labels:
        strokes += _label_strokes("P", 0.0, 0.0)
        strokes += _label_strokes("F", 0.0, LABEL_H + 3.0)
        for i, t in enumerate(power_txt):
            cx = left + i * pitch + cell_mm / 2 - font.text_width(t, LABEL_H) / 2
            strokes += _label_strokes(t, cx, LABEL_H + 3.0)
        for j, t in enumerate(speed_txt):
            cy = top + j * pitch + cell_mm / 2 - LABEL_H / 2
            strokes += _label_strokes(t, 0.0, cy)

    ox, oy = float(origin_mm[0]), float(origin_mm[1])

    def mx(x):  # layout x -> machine X
        return ox + x

    def my(y):  # layout y (down) -> machine Y (up)
        return oy + (height - y)

    g = ["; kerfkit pilot test grid", f"; powers % of $30={s_max:g}: {', '.join(power_txt)}",
         f"; speeds mm/min: {', '.join(speed_txt)}", f"; mode {mode}, cell {cell_mm:g} mm, passes {passes}",
         f"; area {width:.1f} x {height:.1f} mm, lower-left at X{ox:g} Y{oy:g}",
         "G21", "G90", "M5 S0", "M4 S0"]
    if strokes:
        s_lab = round(s_max * lp / 100.0, 3)
        g.append(f"; labels at {lp:g} % / {ls:g} mm/min")
        for pl in strokes:
            g.append(f"G0 X{_fmt(mx(pl[0][0]))} Y{_fmt(my(pl[0][1]))}")
            for k, (x, y) in enumerate(pl[1:]):
                head = f"G1 F{ls:g} S{s_lab:g} " if k == 0 else "G1 "
                g.append(f"{head}X{_fmt(mx(x))} Y{_fmt(my(y))}")
    for c in cells:
        x0, y0, x1, y1 = c["box_mm"]
        g.append(f"; cell {c['power_percent']:g} % {c['speed_mm_min']:g} mm/min")
        for _ in range(passes):
            if mode == "outline":
                g.append(f"G0 X{_fmt(mx(x0))} Y{_fmt(my(y0))}")
                pts = [(x1, y0), (x1, y1), (x0, y1), (x0, y0)]
                for k, (x, y) in enumerate(pts):
                    head = f"G1 F{c['speed_mm_min']:g} S{c['s']:g} " if k == 0 else "G1 "
                    g.append(f"{head}X{_fmt(mx(x))} Y{_fmt(my(y))}")
            else:
                n = max(1, int(round(cell_mm / line_interval_mm)))
                step = cell_mm / n
                for k in range(n + 1):
                    y = y0 + k * step
                    xa, xb = (x0, x1) if k % 2 == 0 else (x1, x0)
                    g.append(f"G0 X{_fmt(mx(xa))} Y{_fmt(my(y))}")
                    head = f"G1 F{c['speed_mm_min']:g} S{c['s']:g} " if k == 0 else "G1 "
                    g.append(f"{head}X{_fmt(mx(xb))}")
    g += ["M5 S0", "; end"]

    svg = [f'<?xml version="1.0" encoding="UTF-8"?>',
           f'<svg xmlns="http://www.w3.org/2000/svg" width="{_fmt(width)}mm" height="{_fmt(height)}mm" '
           f'viewBox="0 0 {_fmt(width)} {_fmt(height)}">',
           f"<!-- kerfkit pilot test grid: columns = power % of $30, rows = speed mm/min. Set each cell's power and "
           f"speed from its data- attributes. -->"]
    for c in cells:
        x0, y0, x1, y1 = c["box_mm"]
        d = poly_d([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        style = 'fill="#000000" stroke="none"' if mode == "fill" else 'fill="none" stroke="#ff0000" ' \
                                                                     'stroke-width="0.01"'
        cid = f"cell-p{c['power_percent']:g}-f{c['speed_mm_min']:g}".replace(".", "_")
        svg.append(f'<g id={quoteattr(cid)} data-power-percent="{c["power_percent"]:g}" '
                   f'data-speed-mm-min="{c["speed_mm_min"]:g}" {style}><path d="{d}"/></g>')
    if strokes:
        svg.append(f'<g id="labels" fill="none" stroke="#0000ff" stroke-width="0.01" '
                   f'data-power-percent="{lp:g}" data-speed-mm-min="{ls:g}">')
        svg += [f'<path d="{poly_d(pl, False)}"/>' for pl in strokes]
        svg.append("</g>")
    svg.append("</svg>")

    out = {"gcode": "\n".join(g) + "\n", "svg": "\n".join(svg) + "\n",
           "summary": {"cells": len(cells), "size_mm": [round(width, 2), round(height, 2)],
                       "origin_mm": [ox, oy], "s_max": s_max, "mode": mode, "passes": passes,
                       "max_s": max(c["s"] for c in cells), "label_s": round(s_max * lp / 100.0, 3) if labels else None,
                       "columns_power_percent": powers, "rows_speed_mm_min": speeds,
                       "note": "Starting points are yours to choose; this grid is how you find the right ones. "
                               "Nothing was sent to a machine."}}
    if kerf_sheet_thickness_mm:
        from ..gauge import test_sheet
        ksvg, info = test_sheet(float(kerf_sheet_thickness_mm), float(kerf_guess_mm))
        out["kerf_sheet_svg"] = ksvg
        out["summary"]["kerf_sheet"] = info
    return out
