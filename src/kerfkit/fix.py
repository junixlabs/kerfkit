"""fix_svg: the safe automatic repairs, written back as a clean millimetre SVG.

Fixes (each can be switched off):
    units       real size in mm (pixel files read at 96 DPI, or 72 for old Illustrator exports)
    degenerate  zero-length segments and empty paths removed
    colours     every colour mapped to cut / score / engrave / remove / keep; cut and score become hairlines with no
                fill, engrave becomes a black fill
    fills       fill-only shapes mapped to cut become their outline (only when unambiguous: no stroked cut lines in the
                file and one fill colour)
    dedupe      cut paths lying on top of a longer cut path (within 0.05 mm) removed
    gaps        open cut paths whose ends meet within gap_max joined or closed, only where each end has exactly one
                partner
    kerf        optional: closed cut outlines offset by kerf/2 (outlines grow, holes shrink) so parts come out at the
                drawn size. Curves become fine polylines. Off by default.
What it never touches: thin bridges, small holes, self-intersections, loose islands, slot widths. Those stay as
findings, with locations, for `check` to report and for you to decide.
"""
from __future__ import annotations

import colorsys
import math
import re
from dataclasses import asdict, dataclass, field

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union
from svgpathtools import Line

from .model import CLOSE_TOL, UNIT_TO_MM, ZERO_SEG, length_mm, parse_dxf, parse_svg
from .svgout import poly_d, sub_d, write_svg

COINCIDENT_TOL = 0.05  # mm: a cut path within this of a longer one is a double cut
STRAY_MIN = 0.5  # mm: an open path shorter than this (and inside a box this size) is a stray node
KERF_MAX = 1.0
LAYERS = ("cut", "score", "engrave", "remove", "keep")


@dataclass
class FixStep:
    id: str
    label: str
    applied: bool
    changed: int
    before: str
    after: str
    note: str = ""


@dataclass
class FixResult:
    svg: str
    steps: list
    warnings: list
    styles: list
    size_mm: tuple
    summary: dict = field(default_factory=dict)

    def as_dict(self, with_svg: bool = False):
        d = {"steps": [asdict(s) for s in self.steps], "warnings": self.warnings, "styles": self.styles,
             "size_mm": [round(v, 3) for v in self.size_mm], "summary": self.summary}
        if with_svg:
            d["svg"] = self.svg
        return d


# ------------------------------------------------------------------------------------------------ colours


def _hsv(c):
    m = re.fullmatch(r"#([0-9a-f]{6})", c or "")
    if not m:
        return None
    r, g, b = (int(m.group(1)[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return h * 360, s, v


def is_reddish(c):
    x = _hsv(c)
    return bool(x) and x[1] >= 0.45 and x[2] >= 0.35 and (x[0] <= 20 or x[0] >= 330)


def is_bluish(c):
    x = _hsv(c)
    return bool(x) and x[1] >= 0.35 and x[2] >= 0.25 and 180 <= x[0] <= 260


def is_dark(c):
    x = _hsv(c)
    return bool(x) and x[2] <= 0.3


def is_white(c):
    x = _hsv(c)
    return bool(x) and x[2] >= 0.95 and x[1] <= 0.05


def style_key(stroke, fill):
    s = stroke if stroke not in (None, "none") else None
    f = fill if fill not in (None, "none") else None
    if s and f:
        return f"both:{s}|{f}", "both", s, f
    if s:
        return f"stroke:{s}", "stroke", s, None
    if f:
        return f"fill:{f}", "fill", None, f
    return "none", "none", None, None


def guess_layers(styles: list[dict]) -> dict:
    """Fill in st["guess"] for every style; returns flags about the fills."""
    strokes = sorted({s["stroke"] for s in styles if s["stroke"]})
    reddish = any(is_reddish(c) for c in strokes)

    def stroke_guess(c):
        if c == "#ff0000" or is_reddish(c):
            return "cut"
        if c == "#0000ff" or is_bluish(c):
            return "score"
        if len(strokes) == 1:
            return "cut"  # the only stroke colour in the file is the cut
        if is_dark(c) and not reddish:
            return "cut"
        return "keep"

    for st in styles:
        if st["type"] == "stroke":
            st["guess"] = stroke_guess(st["stroke"])
        elif st["type"] == "both":
            sc = st["stroke"]
            if sc in ("#ff0000", "#0000ff") or is_reddish(sc) or is_bluish(sc):
                st["guess"] = stroke_guess(sc)
            else:
                st["guess"] = "engrave" if is_dark(st["fill"]) and is_dark(sc) else "keep"
        elif st["type"] == "none":
            st["guess"] = "remove"
    any_cut = any(s["type"] in ("stroke", "both") and s.get("guess") == "cut" for s in styles)
    fill_only = [s for s in styles if s["type"] == "fill"]
    fill_colours = sorted({s["fill"] for s in fill_only})
    fills_to_cut = not any_cut and len(fill_colours) == 1
    for st in fill_only:
        if fills_to_cut:
            st["guess"] = "cut"
        elif st["fill"] == "#000000" or is_dark(st["fill"]):
            st["guess"] = "engrave"
        elif any_cut and not is_white(st["fill"]) and re.fullmatch(r"#[0-9a-f]{6}", st["fill"] or ""):
            st["guess"] = "engrave"
        else:
            st["guess"] = "keep"
    return {"fills_to_cut": fills_to_cut, "fills_ambiguous": not any_cut and len(fill_colours) > 1}


# ------------------------------------------------------------------------------------------------ helpers


def _seg_len(seg):
    try:
        return float(seg.length(error=1e-4))
    except Exception:
        return abs(seg.end - seg.start)


def _flatten(segs, step=0.1):
    pts = [segs[0].start]
    for s in segs:
        if isinstance(s, Line):
            pts.append(s.end)
            continue
        n = max(2, int(math.ceil(_seg_len(s) / step)))
        pts.extend(s.point(t) for t in np.linspace(0, 1, n + 1)[1:])
    return [(z.real, z.imag) for z in pts]


def _densify(segs, step=0.1):
    out = [(segs[0].start.real, segs[0].start.imag)]
    for s in segs:
        n = max(1, int(math.ceil(_seg_len(s) / step)))
        out.extend((z.real, z.imag) for z in (s.point(t) for t in np.linspace(0, 1, n + 1)[1:]))
    return out


class Sub:
    __slots__ = ("segs", "closed", "poly")

    def __init__(self, segs, closed, poly=None):
        self.segs = segs
        self.closed = closed
        self.poly = poly  # [(x, y)] when the subpath was rebuilt as a polyline

    def start(self):
        return self.poly[0] if self.poly else (self.segs[0].start.real, self.segs[0].start.imag)

    def end(self):
        return self.poly[-1] if self.poly else (self.segs[-1].end.real, self.segs[-1].end.imag)

    def length(self):
        if self.poly:
            return LineString(self.poly).length if len(self.poly) > 1 else 0.0
        return sum(_seg_len(s) for s in self.segs)

    def points(self, step=0.1):
        return list(self.poly) if self.poly else _densify(self.segs, step)

    def d(self):
        return poly_d(self.poly, self.closed) if self.poly else sub_d(self.segs, self.closed)


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _at(p):
    return [round(p[0], 2), round(p[1], 2)]


# ------------------------------------------------------------------------------------------------ main


def fix_svg(text_or_path, *, units=True, dpi="auto", degenerate=True, colours=True, fills=True, dedupe=True,
            gaps=True, gap_max=0.2, colour_map=None, kerf=0.0) -> FixResult:
    """Fix one SVG or DXF (a path, or SVG text). colour_map: {style key: layer}, style keys as listed in
    result.styles. A DXF is read through the same loader as `check` (needs the `dxf` extra); its style keys are its
    layer names ("layer:CUT"), and curves arrive as fine polylines."""
    import io
    src = text_or_path
    is_dxf = isinstance(src, str) and not src.lstrip().startswith("<") and src.lower().endswith(".dxf")
    if isinstance(src, (bytes, str)) and (isinstance(src, bytes) or src.lstrip().startswith("<")):
        src = io.BytesIO(src if isinstance(src, bytes) else src.encode("utf-8"))
    doc = _dxf_as_paths(parse_dxf(src)) if is_dxf else parse_svg(src)
    steps: list[FixStep] = []
    warnings: list[dict] = []
    if is_dxf and doc.units_note:
        warnings.append({"text": f"DXF {doc.units_note}. Check the size below before cutting."})

    # ---- units: the model is already in mm (px read at 96 DPI). 72 DPI rescales px files by 96/72.
    _, wu = length_mm(doc.width_raw)
    _, hu = length_mm(doc.height_raw)
    unit_kind = "abs" if wu in ("mm", "cm", "in", "pt", "pc") and hu in ("mm", "cm", "in", "pt", "pc") else \
        "px" if doc.width_raw else "none"
    if is_dxf:
        unit_kind = "abs"  # DXF coordinates are already scaled to mm by $INSUNITS; the DPI option does not apply
    k = 1.0
    if units and unit_kind != "abs" and dpi in (72, "72"):
        k = 96 / 72
    W = (doc.width_mm or (doc.viewbox[2] * doc.scale[0] if doc.viewbox else None))
    H = (doc.height_mm or (doc.viewbox[3] * doc.scale[1] if doc.viewbox else None))
    if not W or not H:
        W = H = None
    else:
        if unit_kind != "abs" and doc.width_mm is None and doc.viewbox:
            W, H = doc.viewbox[2] * UNIT_TO_MM["px"], doc.viewbox[3] * UNIT_TO_MM["px"]
        W, H = W * k, H * k

    def S(seg):
        return seg.scaled(k) if k != 1 else seg

    # ---- items
    zero_segs = empty = strays = 0
    items = []
    for e in doc.elements:
        subs = []
        for p in e.paths:
            segs = [S(s) for s in p]
            gap0 = abs(segs[0].start - segs[-1].end)
            if degenerate:
                keep = [s for s in segs if _seg_len(s) >= ZERO_SEG]
                zero_segs += len(segs) - len(keep)
                if not keep:
                    empty += 1
                    continue
                for i in range(1, len(keep)):  # re-attach after a removed segment
                    if keep[i].start != keep[i - 1].end:
                        keep[i] = _with_start(keep[i], keep[i - 1].end)
                segs = keep
            closed = gap0 <= CLOSE_TOL
            if degenerate and not closed:
                pts = _densify(segs, 0.05)
                xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                if sum(_seg_len(s) for s in segs) < STRAY_MIN and math.hypot(max(xs) - min(xs), max(ys) - min(ys)) < STRAY_MIN:
                    strays += 1
                    continue
            subs.append(Sub(segs, closed))
        if is_dxf:
            key, typ, stroke, fill = f"layer:{e.names or '0'}", "layer", None, None
        else:
            key, typ, stroke, fill = style_key(e.stroke, e.fill)
        items.append({"e": e, "subs": subs, "key": key, "type": typ, "stroke": stroke, "fill": fill,
                      "fill_rule": e.fill_rule})
    unreadable = {t: len(v) for t, v in doc.unreadable.items() if v}
    if unreadable.get("text"):
        warnings.append({"text": f"{unreadable['text']} live text object(s) left out: convert text to paths in your "
                                 "design app (Inkscape: Path > Object to Path; Illustrator: Type > Create Outlines).",
                         "blocking": True})
    if unreadable.get("image"):
        warnings.append({"text": f"{unreadable['image']} embedded picture(s) left out: the fixed file holds vector "
                                 "geometry only. Engrave pictures from the original file."})
    if unreadable.get("use") or unreadable.get("foreignObject"):
        warnings.append({"text": "Clones (<use>) or embedded objects left out: unlink clones and convert them to paths.",
                         "blocking": True})

    # ---- colours
    smap: dict[str, dict] = {}
    for it in items:
        st = smap.setdefault(it["key"], {"key": it["key"], "type": it["type"], "stroke": it["stroke"], "fill": it["fill"],
                                         "count": 0, "guess": None, "layer": None, "from_layer": set()})
        st["count"] += 1
        st["from_layer"].add(it["e"].layer)
    styles = list(smap.values())
    flags = guess_layers(styles)
    if is_dxf:
        _guess_dxf_layers(styles, items)
    for st in styles:
        picked = (colour_map or {}).get(st["key"])
        st["layer"] = picked if picked in LAYERS else st["guess"]
        st["from_layer"] = sorted(st["from_layer"])
    KL = {"CUT": "cut", "SCORE": "score", "ENGRAVE": "engrave"}

    def layer_of(it):
        if not colours:
            return KL.get(it["e"].layer, "asis")
        L = smap[it["key"]]["layer"]
        if L == "cut" and it["type"] == "fill" and not fills:
            return "asis"
        return "asis" if L == "keep" else L

    for it in items:
        it["layer"] = layer_of(it)
    recoloured = sum(1 for it in items if colours and it["layer"] not in ("asis", "remove")
                     and (KL.get(it["e"].layer) != it["layer"] or not _standard(it)))
    removed = sum(1 for it in items if it["layer"] == "remove")

    def line(dests):
        c = {}
        for d in dests:
            c[d] = c.get(d, 0) + 1
        return " · ".join(f"{v} {n}" for n, v in c.items()) or "no shapes"
    steps.append(FixStep("colours", "Colours to laser layers (cut red, score blue, engrave black)", colours,
                         recoloured + removed,
                         line(KL.get(it["e"].layer, "unassigned") for it in items),
                         line(("unassigned" if it["layer"] == "asis" else it["layer"]) for it in items
                              if it["layer"] != "remove") + (f" · {removed} removed" if removed else "")))
    if flags["fills_ambiguous"] and colours and any(it["type"] == "fill" and it["layer"] == "asis" for it in items):
        warnings.append({"text": "Filled shapes in several colours and no cut lines: which fill is the cut is a guess, so "
                                 "none was made. Pass a colour map, e.g. --map 'fill:#336699=cut'."})

    # ---- fills -> cut outlines
    fill_cut = [it for it in items if it["type"] == "fill" and it["layer"] == "cut" and it["subs"]]
    outlines = 0
    if fill_cut:
        regions, n_in, per_in = [], 0, 0.0
        for it in fill_cut:
            polys = []
            for s in it["subs"]:
                pts = _flatten(s.segs, 0.05)
                if len(pts) >= 3:
                    polys.append(Polygon(pts).buffer(0))
                    n_in += 1
                    per_in += Polygon(pts).exterior.length
                s.closed = True
            if it["fill_rule"] == "evenodd":
                g = None
                for p in polys:
                    g = p if g is None else g.symmetric_difference(p)
                regions.append(g)
            else:
                regions.append(_nonzero_union(polys))
        merged = unary_union([r for r in regions if r is not None and not r.is_empty])
        rings = []
        for g in getattr(merged, "geoms", [merged]):
            if g.is_empty or g.geom_type != "Polygon":
                continue
            rings.append(list(g.exterior.coords))
            rings.extend(list(r.coords) for r in g.interiors)
        per_out = sum(LineString(r).length for r in rings)
        if len(rings) == n_in and abs(per_out - per_in) <= 2e-3 * max(per_in, 1):
            outlines = n_in  # the shapes do not overlap: their own outlines (curves kept) are the cut
            mode = "curves kept"
        else:
            fill_cut[0]["subs"] = [Sub(None, True, r) for r in rings]
            for it in fill_cut[1:]:
                it["subs"] = []
            outlines = len(rings)
            mode = "overlapping shapes merged into one outline"
        steps.append(FixStep("fills", "Filled shapes to cut outlines", fills and colours, outlines,
                             f"{len(fill_cut)} fill-only shape(s) set to cut", f"{outlines} cut outline(s), {mode}",
                             "No cut lines in the file and one fill colour, so its outline is the cut. Map that colour "
                             "to engrave if you only want to engrave." if flags["fills_to_cut"] else ""))

    # ---- dedupe (cut layer)
    def cut_subs():
        return [(it, s) for it in items if it["layer"] == "cut" for s in it["subs"]]
    cands = []
    for it, s in cut_subs():
        pts = s.points(0.1)
        if len(pts) < 2:
            continue
        ls = LineString(pts)
        cands.append((ls.length, it, s, ls))
    cands.sort(key=lambda c: -c[0])
    kept, dupes = [], []
    for L, it, s, ls in cands:
        covered = None
        for kl in kept:
            if kl[1].covers(ls):
                covered = kl
                break
        if covered:
            dupes.append((it, s, ls))
        else:
            kept.append((ls, ls.buffer(COINCIDENT_TOL, cap_style="round")))
    if dedupe:
        for it, s, _ in dupes:
            it["subs"] = [x for x in it["subs"] if x is not s]
    steps.append(FixStep("dedupe", "Double cuts merged", dedupe, len(dupes) if dedupe else 0,
                         f"{len(dupes)} cut path(s) lying on top of another cut line",
                         "one copy of each kept" if dedupe and dupes else "",
                         f"First at {_at(dupes[0][2].coords[0])} mm." if dupes else ""))

    # ---- gaps: join / close open cut paths where the ends are unambiguous
    open_list = [(it, s) for it, s in cut_subs() if not s.closed]
    open_before = len(open_list)
    gmax = max(0.0, min(5.0, float(gap_max or 0)))
    ends = []
    for i, (_, s) in enumerate(open_list):
        ends.append((i, 0, s.start()))
        ends.append((i, 1, s.end()))
    partners = [[f for f in range(len(ends)) if f != e and _dist(ends[e][2], ends[f][2]) <= gmax] for e in range(len(ends))]
    link, ambiguous, stray, too_far = {}, [], [], []
    for ei, (i, end, p) in enumerate(ends):
        ps = partners[ei]
        if not ps:
            if end == 1:
                too_far.append(p)
            continue
        if len(ps) > 1 or len(partners[ps[0]]) != 1:
            ambiguous.append(p)
            continue
        fi = ps[0]
        if ends[fi][0] == i:
            L = open_list[i][1].length()
            if L < max(1.0, 10 * _dist(p, ends[fi][2])):
                if end == 0:
                    stray.append(p)
                continue
        link[ei] = fi
    closed_n = joined_n = 0
    if gaps and gmax > 0 and open_list:
        used = set()

        def piece(i, rev):
            pts = open_list[i][1].points(0.05)
            return pts[::-1] if rev else pts

        def walk(start_i, start_end):
            pts = piece(start_i, start_end == 1)
            used.add(start_i)
            members = [start_i]
            cur, out_end = start_i, (0 if start_end == 1 else 1)
            cycle = False
            while True:
                ei = cur * 2 + out_end
                if ei not in link:
                    break
                fi = link[ei]
                fj, fend, _ = ends[fi]
                if fj == start_i:
                    cycle = fend == start_end
                    break
                if fj in used:
                    break
                nxt = piece(fj, fend == 1)
                pts = pts + (nxt[1:] if _dist(pts[-1], nxt[0]) <= CLOSE_TOL else nxt)
                used.add(fj)
                members.append(fj)
                cur, out_end = fj, (0 if fend == 1 else 1)
            return pts, cycle, members

        results = []
        for i in range(len(open_list)):
            for end in (0, 1):
                if i in used:
                    break
                if (i * 2 + end) not in link:
                    results.append(walk(i, end))
        for i in range(len(open_list)):
            if i not in used:
                results.append(walk(i, 0))
        for pts, cycle, members in results:
            if len(members) == 1 and not cycle:
                continue
            owner_it, owner = open_list[members[0]]
            member_subs = {id(open_list[m][1]) for m in members}
            for m in members:
                it = open_list[m][0]
                it["subs"] = [x for x in it["subs"] if id(x) not in member_subs or x is owner]
            if cycle and _dist(pts[0], pts[-1]) <= CLOSE_TOL:
                pts = pts[:-1]
            if len(members) == 1:  # a path closing on itself keeps its curves
                owner.closed = True
            else:
                owner.poly, owner.segs, owner.closed = pts, None, cycle
            closed_n += 1 if cycle else 0
            joined_n += len(members) - 1
    open_after = sum(1 for _, s in cut_subs() if not s.closed)
    steps.append(FixStep("gaps", f"Small gaps closed (up to {gmax:g} mm)", gaps and gmax > 0, open_before - open_after,
                         f"{open_before} open cut path(s)",
                         f"{open_after} open ({closed_n} closed, {joined_n} joined onto a neighbour)" if gaps else ""))
    if open_after:
        for lst, why in ((too_far, f"with no other end within {gmax:g} mm (raise --gap-max only if that gap really "
                                   "should be closed)"),
                         (ambiguous, f"with more than one end within {gmax:g} mm (ambiguous, left open)"),
                         (stray, "on very short paths (stray stubs, left as they are)")):
            if lst:
                warnings.append({"text": f"{len(lst)} open end(s) {why}", "at": [_at(p) for p in lst[:5]]})

    # ---- kerf compensation
    kerf = max(0.0, min(KERF_MAX, float(kerf or 0)))
    if kerf > 0:
        n = _kerf_offset(items, kerf, warnings)
        steps.append(FixStep("kerf", f"Kerf compensation ({kerf:g} mm: outlines out, holes in by {kerf / 2:g} mm)", True, n,
                             "drawn size", f"{n} closed cut outline(s) offset", "Curves were turned into 0.05 mm polylines."))

    # ---- units / degenerate rows
    steps.insert(0, FixStep("degenerate", "Zero-length segments and stray nodes removed", degenerate,
                            zero_segs + empty + strays,
                            f"{zero_segs} zero-length segment(s), {empty} empty path(s), {strays} stray node(s) "
                            f"under {STRAY_MIN} mm", "0" if degenerate else ""))
    steps.insert(0, FixStep("units", "Real size in millimetres", units, int(unit_kind != "abs" or k != 1),
                            f"DXF $INSUNITS={doc.dxf_insunits}" if is_dxf else
                            f'width="{doc.width_raw}" height="{doc.height_raw}"',
                            f"{W:.2f} x {H:.2f} mm" if W else "mm",
                            "Pixel sizes read at 72 DPI." if k != 1 else
                            "Pixel sizes read at 96 DPI (Inkscape, LightBurn, browsers)." if unit_kind != "abs" else ""))

    # ---- write
    layers = {"cut": [], "score": [], "engrave": [], "asis": []}
    allpts = []
    for it in items:
        if it["layer"] == "remove":
            continue
        for s in it["subs"]:
            d = s.d()
            if not d:
                continue
            allpts.extend(s.points(1.0))
            if it["layer"] == "asis":
                layers["asis"].append((d, it["stroke"] or ("#000000" if is_dxf else None), it["fill"]))
            else:
                layers[it["layer"]].append(d)
    if not W and allpts:
        a = np.array(allpts)
        W, H = float(a[:, 0].max()), float(a[:, 1].max())
    W, H = W or 100.0, H or 100.0
    svg = write_svg(W, H, layers, comment="fixed with kerfkit")
    summary = {"changed": sum(s.changed for s in steps if s.applied), "cut_paths": len(layers["cut"]),
               "score_paths": len(layers["score"]), "engrave_paths": len(layers["engrave"]),
               "unassigned_paths": len(layers["asis"])}
    return FixResult(svg, steps, warnings, styles, (W, H), summary)


def _dxf_as_paths(doc):
    """DXF elements carry flattened polylines only; give fix the same continuous-path form it reads from an SVG."""
    for e in doc.elements:
        e.paths = []
        for sub in e.subs:
            pts = [complex(float(x), float(y)) for x, y in sub.pts]
            segs = [Line(a, b) for a, b in zip(pts, pts[1:])]
            if segs:
                e.paths.append(segs)
    return doc


DXF_LAYER_GUESS = {"CUT": "cut", "SCORE": "score", "ENGRAVE": "engrave", "CALIBRATION": "keep"}


def _guess_dxf_layers(styles, items):
    """A DXF has no colours to read: guess from the layer kerfkit's loader assigned (layer name, then ACI colour 1 =
    cut, 5 = score). With no layer recognised as cut, unrecognised layers are the cut; otherwise they are kept."""
    kind = {}
    for it in items:
        kind.setdefault(it["key"], it["e"].layer)
    any_cut = any(v == "CUT" for v in kind.values())
    for st in styles:
        if st["type"] != "layer":
            continue
        g = DXF_LAYER_GUESS.get(kind.get(st["key"]))
        st["guess"] = g or ("keep" if any_cut else "cut")


def _standard(it):
    return (it["type"] == "stroke" and it["stroke"] in ("#ff0000", "#0000ff")) or (it["type"] == "fill" and it["fill"] == "#000000")


def _with_start(seg, z):
    """The segment moved so that it starts at z (only its start point; for re-attaching after a dropped zero segment)."""
    from svgpathtools import Arc, CubicBezier, QuadraticBezier
    if isinstance(seg, Line):
        return Line(z, seg.end)
    if isinstance(seg, CubicBezier):
        return CubicBezier(z, seg.control1, seg.control2, seg.end)
    if isinstance(seg, QuadraticBezier):
        return QuadraticBezier(z, seg.control, seg.end)
    if isinstance(seg, Arc):
        return Line(z, seg.start) if abs(z - seg.start) > 1e-9 else seg
    return seg


def _nonzero_union(polys):
    """Approximate nonzero fill: outer shapes unioned, shapes fully inside an odd number of others cut out when wound
    the other way. Good for the usual 'letter with counters' case."""
    if not polys:
        return None
    polys = sorted(polys, key=lambda p: -p.area)
    g = None
    for p in polys:
        if g is None:
            g = p
        elif g.contains(p.buffer(-1e-6)) and g.difference(p).area < g.area:
            g = g.difference(p)  # a counter (hole of a letter)
        else:
            g = g.union(p)
    return g


def _kerf_offset(items, kerf, warnings):
    h = kerf / 2
    n = 0
    rings = []
    for it in items:
        if it["layer"] != "cut":
            continue
        for s in it["subs"]:
            if s.closed:
                pts = s.points(0.05)
                if len(pts) >= 3:
                    rings.append((it, s, Polygon(pts).buffer(0)))
    # nesting depth: even depth = an outline (grows), odd = a hole (shrinks)
    for it, s, poly in rings:
        if poly.is_empty:
            continue
        probe = poly.representative_point()
        depth = sum(1 for _, s2, p2 in rings if s2 is not s and p2.area > poly.area and p2.contains(probe))
        g = poly.buffer(h if depth % 2 == 0 else -h, join_style="round", quad_segs=8)
        if g.is_empty:
            warnings.append({"text": "A hole smaller than the kerf vanished when compensated; it was left as drawn.",
                             "at": _at((probe.x, probe.y))})
            continue
        if g.geom_type != "Polygon":
            g = max(g.geoms, key=lambda q: q.area)
        s.poly, s.segs, s.closed = list(g.exterior.coords), None, True
        n += 1
    return n
