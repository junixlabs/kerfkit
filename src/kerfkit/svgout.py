"""Write geometry back out as a plain laser SVG: millimetres, one <path> per shape, grouped by layer."""
from __future__ import annotations

import math
from xml.sax.saxutils import quoteattr

from svgpathtools import Arc, CubicBezier, Line, QuadraticBezier

LAYER_STYLE = {
    "cut": 'fill="none" stroke="#ff0000" stroke-width="0.01"',
    "score": 'fill="none" stroke="#0000ff" stroke-width="0.01"',
    "engrave": 'fill="#000000" stroke="none"',
}
LAYER_ORDER = ("engrave", "score", "cut", "asis")


def n4(x: float) -> str:
    x = 0.0 if abs(x) < 5e-5 else float(x)
    s = f"{x:.4f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def pt(z: complex) -> str:
    return f"{n4(z.real)},{n4(z.imag)}"


def seg_d(seg) -> str:
    if isinstance(seg, Line):
        return "L" + pt(seg.end)
    if isinstance(seg, CubicBezier):
        return f"C{pt(seg.control1)} {pt(seg.control2)} {pt(seg.end)}"
    if isinstance(seg, QuadraticBezier):
        return f"Q{pt(seg.control)} {pt(seg.end)}"
    if isinstance(seg, Arc):
        r = seg.radius
        rx, ry = n4(r.real), n4(r.imag)
        if rx == ry:
            rx = ry = n4(_semicircle_radius(seg, float(rx)))
        return f"A{rx},{ry} {n4(seg.rotation)} {int(seg.large_arc)} {int(seg.sweep)} {pt(seg.end)}"
    raise TypeError(type(seg))


def _rounded(z: complex) -> complex:
    return complex(float(n4(z.real)), float(n4(z.imag)))


def _semicircle_radius(seg, r: float) -> float:
    """Radius to write for a circular arc so a half circle stays a half circle after rounding.

    A circle comes out as two half-circle arcs. Rounding the end points and the radius to
    4 decimals separately can leave the radius a hair longer than half the chord; with the
    large-arc flag set, each arc then sweeps a little past 180 degrees and the two arcs
    cross, so the outline loops on itself. When the radius is within rounding of half the
    rounded chord, write half the chord rounded down: SVG scales a radius that is too short
    up to exactly the half circle.
    """
    half = abs(_rounded(seg.end) - _rounded(seg.start)) / 2
    if half > 0 and abs(r - half) <= 2e-4:
        return math.floor(half * 1e4) / 1e4
    return r


def sub_d(segs, closed: bool) -> str:
    if not segs:
        return ""
    d = "M" + pt(segs[0].start) + "".join(seg_d(s) for s in segs)
    return d + ("Z" if closed else "")


def poly_d(coords, closed: bool = True) -> str:
    coords = list(coords)
    if closed and len(coords) > 1 and coords[0] == coords[-1]:
        coords = coords[:-1]
    if not coords:
        return ""
    return "M" + "L".join(f"{n4(x)},{n4(y)}" for x, y in coords) + ("Z" if closed else "")


def write_svg(width: float, height: float, layers: dict, asis_style: dict | None = None, comment: str = "") -> str:
    """layers: {"cut": [d, ...], "score": [...], "engrave": [...], "asis": [(d, stroke, fill), ...]}."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<svg xmlns="http://www.w3.org/2000/svg" width="{n4(width)}mm" height="{n4(height)}mm" '
           f'viewBox="0 0 {n4(width)} {n4(height)}">']
    if comment:
        out.append(f"<!-- {comment.replace('--', '-')} -->")
    for name in LAYER_ORDER:
        items = layers.get(name) or []
        if not items:
            continue
        if name == "asis":
            out.append('<g id="unassigned">')
            for d, stroke, fill in items:
                out.append(f'<path d={quoteattr(d)} stroke={quoteattr(stroke or "none")} fill={quoteattr(fill or "none")}/>')
        else:
            out.append(f'<g id="{name}" {LAYER_STYLE[name]}>')
            out.extend(f"<path d={quoteattr(d)}/>" for d in items if d)
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"
