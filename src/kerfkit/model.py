"""Read an SVG or DXF cut file into one model: elements (id, layer, subpaths in mm, y down).

Layer convention (the one most laser apps default to):
    CUT          stroke #FF0000, fill none, hairline
    SCORE        stroke #0000FF, fill none
    ENGRAVE      fill #000000 or #0000FF, no stroke
    CALIBRATION  stroke #00A651, or anything inside a group with id "calibration-100mm" (skipped by the checks)
DXF: layer name first (CUT / SCORE / ENGRAVE / ETCH / LABEL / CALIBRATION), then ACI colour 1 = cut, 5 = score.
Layers named LABEL / PART-NUMBER / NUMBERS are read as ENGRAVE so part labels are never cut.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import numpy as np
from svgpathtools import Line, parse_path
from svgpathtools.parser import parse_transform
from svgpathtools.path import transform as path_transform
from svgpathtools.svg_to_paths import ellipse2pathd, polygon2pathd, polyline2pathd

SVG_NS = "{http://www.w3.org/2000/svg}"
UNIT_TO_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96, "": 25.4 / 96}
REAL_UNITS = ("mm", "cm", "in", "pt", "pc")
NAMED = {"red": "#ff0000", "blue": "#0000ff", "black": "#000000", "none": "none", "white": "#ffffff",
         "green": "#008000", "lime": "#00ff00"}
CUT_RGB, SCORE_RGB, ENGRAVE_RGB, CAL_RGB = "#ff0000", "#0000ff", "#000000", "#00a651"
CLOSE_TOL = 0.01      # mm: start/end gap that still counts as closed
SAMPLE_STEP = 0.1     # mm: curve flattening step
ZERO_SEG = 0.001      # mm: a segment shorter than this has zero length
TINY_SEG = 0.05       # mm: a segment shorter than this is a node the laser stutters on
UNREADABLE = ("text", "image", "use", "foreignObject")
SKIP_TAGS = ("defs", "metadata", "title", "desc", "style", "clipPath", "mask", "symbol", "marker", "pattern",
             "linearGradient", "radialGradient", "filter")


@dataclass
class Sub:
    pts: np.ndarray      # (n, 2) mm
    closed: bool
    gap: float           # mm between start and end
    length: float        # mm along the path
    nodes: int = 0       # segments in the subpath as drawn
    zero: int = 0        # zero-length segments (< ZERO_SEG mm)
    tiny: int = 0        # very short segments (< TINY_SEG mm): excess nodes from tracing or conversion


@dataclass
class Element:
    id: str
    tag: str
    layer: str           # CUT / SCORE / ENGRAVE / CALIBRATION / UNKNOWN
    stroke: str | None
    fill: str | None
    stroke_width_mm: float | None
    subs: list = field(default_factory=list)
    names: str = ""      # id / class / layer labels of the element and its groups
    paths: list = field(default_factory=list)  # svgpathtools continuous subpaths in mm (SVG only; used by fix/refit)
    fill_rule: str = "nonzero"


@dataclass
class Doc:
    source: str                  # svg / dxf
    width_mm: float | None = None
    height_mm: float | None = None
    width_raw: str | None = None
    height_raw: str | None = None
    viewbox: tuple | None = None
    scale: tuple = (1.0, 1.0)    # mm per user unit (x, y)
    units_note: str = ""
    dxf_insunits: int | None = None
    dxf_frame: tuple | None = None  # DXF only: (mm per file unit, min x, min y) that map file coordinates (y up) to the model
    elements: list = field(default_factory=list)
    unreadable: dict = field(default_factory=lambda: {t: [] for t in UNREADABLE})


def norm_color(value):
    if value is None:
        return None
    v = value.strip().lower()
    if v in NAMED:
        return NAMED[v]
    m = re.fullmatch(r"#([0-9a-f]{3})", v)
    if m:
        return "#" + "".join(c * 2 for c in m.group(1))
    m = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", v)
    if m:
        return "#%02x%02x%02x" % tuple(int(x) for x in m.groups())
    return v


def length_mm(value):
    """(mm or None, unit) of an SVG length."""
    if value is None:
        return None, None
    m = re.fullmatch(r"\s*([0-9.eE+-]+)\s*([a-z%]*)\s*", value)
    if not m:
        return None, "?"
    num, unit = float(m.group(1)), m.group(2)
    if unit not in UNIT_TO_MM:
        return None, unit
    return num * UNIT_TO_MM[unit], unit


def classify(stroke, fill):
    if stroke == CUT_RGB:
        return "CUT"
    if stroke == SCORE_RGB:
        return "SCORE"
    if stroke == CAL_RGB:
        return "CALIBRATION"
    # engrave is a black or blue fill with no stroke; a blue stroke is SCORE
    if fill in (ENGRAVE_RGB, SCORE_RGB) and stroke in (None, "none"):
        return "ENGRAVE"
    return "UNKNOWN"


def _style(el, inherited):
    st = dict(inherited)
    for k in ("stroke", "fill", "stroke-width", "display", "visibility", "fill-rule"):
        if el.get(k) is not None:
            st[k] = el.get(k)
    for decl in (el.get("style") or "").split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            st[k.strip()] = v.strip()
    return st


def _rect_d(a):
    x, y = float(a.get("x", 0)), float(a.get("y", 0))
    w, h = float(a.get("width", 0)), float(a.get("height", 0))
    rx, ry = a.get("rx"), a.get("ry")
    if rx is None and ry is None:
        return f"M{x},{y} H{x + w} V{y + h} H{x} Z"
    rx = float(rx if rx is not None else ry)
    ry = float(ry if ry is not None else rx)
    rx, ry = min(rx, w / 2), min(ry, h / 2)
    return (f"M{x + rx},{y} H{x + w - rx} A{rx},{ry} 0 0 1 {x + w},{y + ry} V{y + h - ry} "
            f"A{rx},{ry} 0 0 1 {x + w - rx},{y + h} H{x + rx} A{rx},{ry} 0 0 1 {x},{y + h - ry} "
            f"V{y + ry} A{rx},{ry} 0 0 1 {x + rx},{y} Z")


def _flatten(sub):
    pts = []
    for seg in sub:
        if isinstance(seg, Line):
            pts.append(seg.start)
        else:
            try:
                n = max(4, int(math.ceil(seg.length(error=1e-3) / SAMPLE_STEP)))
            except Exception:
                n = 16
            pts.extend(seg.point(t) for t in np.linspace(0, 1, n, endpoint=False))
    pts.append(sub[-1].end)
    return np.array([[z.real, z.imag] for z in pts])


def _subs_of_path(p):
    out = []
    for sub in p.continuous_subpaths():
        if len(sub) == 0:
            continue
        pts = _flatten(sub)
        gap = abs(sub[0].start - sub[-1].end)
        lens = []
        for seg in sub:
            try:
                lens.append(float(seg.length(error=1e-4)))
            except Exception:
                lens.append(abs(seg.end - seg.start))
        length = float(sum(lens))
        if gap <= CLOSE_TOL and len(lens) > 1 and lens[-1] < ZERO_SEG:
            lens = lens[:-1]  # "...L x0,y0 Z": the closing line has no length and does no harm
        zero = sum(1 for x in lens if x < ZERO_SEG)
        tiny = sum(1 for x in lens if ZERO_SEG <= x < TINY_SEG)
        out.append(Sub(pts, gap <= CLOSE_TOL, float(gap), length, len(sub), zero, tiny))
    # a "Z" that closes onto the start leaves a zero-length closing line; svgpathtools keeps it in the subpath
    return out


def parse_svg(file) -> Doc:
    root = ET.parse(file).getroot()
    doc = Doc("svg")
    doc.width_raw, doc.height_raw = root.get("width"), root.get("height")
    doc.width_mm, wu = length_mm(doc.width_raw)
    doc.height_mm, hu = length_mm(doc.height_raw)
    vb = root.get("viewBox")
    if vb:
        try:
            v = tuple(float(x) for x in re.split(r"[ ,]+", vb.strip()))
            doc.viewbox = v if len(v) == 4 and v[2] > 0 and v[3] > 0 else None
        except ValueError:
            doc.viewbox = None
    # mm per user unit
    if doc.viewbox:
        sx = doc.width_mm / doc.viewbox[2] if doc.width_mm else UNIT_TO_MM["px"]
        sy = doc.height_mm / doc.viewbox[3] if doc.height_mm else sx
    else:
        sx = sy = UNIT_TO_MM["px"]
    doc.scale = (sx, sy)
    ox, oy = (doc.viewbox[0], doc.viewbox[1]) if doc.viewbox else (0.0, 0.0)
    base = np.array([[sx, 0, -ox * sx], [0, sy, -oy * sy], [0, 0, 1]])
    counter = {"n": 0}

    def eid(el, tag):
        counter["n"] += 1
        return el.get("id") or f"{tag}[{counter['n']}]"

    NAME_ATTRS = ("id", "class", "{http://www.inkscape.org/namespaces/inkscape}label", "data-name", "data-layer",
                  "{http://www.serif.com/}id")

    def walk(el, st, tf, in_cal, names=""):
        tag = el.tag.replace(SVG_NS, "") if isinstance(el.tag, str) else ""
        if not tag or tag in SKIP_TAGS:
            return
        st = _style(el, st)
        if st.get("display") == "none" or st.get("visibility") == "hidden":
            return
        in_cal = in_cal or (el.get("id") == "calibration-100mm")
        names = " ".join([names] + [el.get(a) for a in NAME_ATTRS if el.get(a)]).strip()
        if tag in UNREADABLE:
            doc.unreadable[tag].append(eid(el, tag))
            return
        if el.get("transform"):
            tf = tf @ parse_transform(el.get("transform"))
        d = None
        try:
            if tag == "path":
                d = el.get("d")
            elif tag in ("circle", "ellipse"):
                d = ellipse2pathd(el.attrib)
            elif tag == "rect":
                d = _rect_d(el.attrib)
            elif tag == "polygon":
                d = polygon2pathd(el.attrib)
            elif tag == "polyline":
                d = polyline2pathd(el.attrib)
            elif tag == "line":
                d = "M{},{} L{},{}".format(el.get("x1", 0), el.get("y1", 0), el.get("x2", 0), el.get("y2", 0))
        except Exception:
            d = None
        if d and d.strip():
            p = path_transform(parse_path(d), tf)
            stroke = norm_color(st.get("stroke"))
            fill = norm_color(st.get("fill", "#000000"))
            raw_sw = st.get("stroke-width", "1")
            sw_mm, sw_unit = length_mm(raw_sw)
            if sw_unit in REAL_UNITS:
                sw = sw_mm
            else:
                try:
                    sw = float(re.sub(r"[a-z%]+", "", raw_sw) or 1) * math.sqrt(abs(np.linalg.det(tf[:2, :2])))
                except ValueError:
                    sw = None
            layer = "CALIBRATION" if in_cal else classify(stroke, fill)
            doc.elements.append(Element(eid(el, tag), tag, layer, stroke, fill, sw, _subs_of_path(p), names,
                                        [q for q in p.continuous_subpaths() if len(q)], st.get("fill-rule", "nonzero")))
        for child in el:
            walk(child, st, tf, in_cal, names)

    walk(root, {}, base, False)
    return doc


# ------------------------------------------------------------------------------------------------ DXF

DXF_UNITS = {0: None, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}


LABEL_LAYER_KEYS = ("LABEL", "PART-NUMBER", "PART_NUMBER", "NUMBERS")


def _dxf_layer(name: str, aci: int | None):
    n = (name or "").upper()
    if "CALIBRATION" in n:
        return "CALIBRATION"
    if "ENGRAVE" in n or "ETCH" in n:
        return "ENGRAVE"
    # part labels / numbers: never cut, so read as ENGRAVE before any CUT match
    if any(k in n for k in LABEL_LAYER_KEYS):
        return "ENGRAVE"
    if "SCORE" in n:
        return "SCORE"
    if "CUT" in n:
        return "CUT"
    if aci == 1:
        return "CUT"
    if aci == 5:
        return "SCORE"
    return "UNKNOWN"


def parse_dxf(file) -> Doc:
    try:
        import ezdxf
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("DXF support needs ezdxf: pip install 'kerfkit[dxf]'") from exc
    from ezdxf import path as ezpath

    try:
        dxf = ezdxf.readfile(file)
    except ezdxf.DXFError as exc:
        raise ValueError(f"{file}: not a readable DXF file ({exc})") from exc
    doc = Doc("dxf")
    ins = dxf.header.get("$INSUNITS", 0)
    doc.dxf_insunits = ins
    k = DXF_UNITS.get(ins)
    if k is None:
        k = 1.0
        doc.units_note = f"$INSUNITS={ins} (unitless or unknown): read as mm"
    msp = dxf.modelspace()

    def entities(container):
        for e in container:
            if e.dxftype() == "INSERT":
                yield from entities(e.virtual_entities())
            else:
                yield e

    raw = []
    for n, e in enumerate(entities(msp)):
        t = e.dxftype()
        eid = f"{t}#{e.dxf.handle}" if e.dxf.hasattr("handle") and e.dxf.handle else f"{t}[{n}]"
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            doc.unreadable["text"].append(eid)
            continue
        if t in ("IMAGE", "WIPEOUT"):
            doc.unreadable["image"].append(eid)
            continue
        try:
            p = ezpath.make_path(e)
        except Exception:
            continue
        layer_name = e.dxf.layer if e.dxf.hasattr("layer") else "0"
        aci = e.dxf.color if e.dxf.hasattr("color") else None
        if aci in (None, 256):  # BYLAYER
            try:
                aci = dxf.layers.get(layer_name).color
            except Exception:
                aci = None
        subs = []
        for sp in p.sub_paths():
            v = np.array([[q.x * k, -q.y * k] for q in sp.flattening(0.01, segments=4)])
            if len(v) < 2:
                continue
            gap = float(np.hypot(*(v[0] - v[-1])))
            length = float(np.sum(np.hypot(*np.diff(v, axis=0).T)))
            subs.append(Sub(v, gap <= CLOSE_TOL, gap, length))
        raw.append(Element(eid, t, _dxf_layer(layer_name, aci), f"aci{aci}", None, None, subs, layer_name))
    # DXF y is up: flip so the model reads like an SVG (y down), origin at the drawing's top-left
    allpts = [s.pts for e in raw for s in e.subs]
    if allpts:
        a = np.vstack(allpts)
        minx, miny = a[:, 0].min(), a[:, 1].min()
        for e in raw:
            for s in e.subs:
                s.pts = s.pts - [minx, miny]
        doc.dxf_frame = (k, float(minx), float(miny))
        maxx, maxy = a[:, 0].max() - minx, a[:, 1].max() - miny
        doc.width_mm, doc.height_mm = float(maxx), float(maxy)
        doc.viewbox = (0.0, 0.0, float(maxx), float(maxy))
    doc.elements = raw
    return doc


def load(file) -> Doc:
    return parse_dxf(file) if str(file).lower().endswith(".dxf") else parse_svg(file)
