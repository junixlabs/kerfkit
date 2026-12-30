"""Geometry quality gate: every check returns pass / warn / fail / skip, a human message and the offending elements
with coordinates in mm (origin = the drawing's top-left, y down, as in the SVG).

Every threshold can be overridden through a params key (see DEFAULT_PARAMS in the README).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, LinearRing, Point, Polygon
from shapely.ops import unary_union

from .kerf import KERF_STEPS, gauge_slot_widths
from .model import CLOSE_TOL, REAL_UNITS, TINY_SEG, Doc, Sub

JOIN_TOL = 0.02        # mm: loose ends closer than this join into one chain
DUP_TOL = 0.02         # mm: two cut lines closer than this along a run burn the same line
DUP_MIN = 0.5          # mm: overlap longer than this is a double cut
BRIDGE_GAP = (0.8, 3.0)  # mm: an open cut-out inside a part with an end gap this wide is held by a deliberate bridge
STRAY_MIN = 0.5        # mm: a path shorter than this (and inside a 0.5 mm box) is a stray
HINGE_TOL = 0.5        # mm: an open cut whose both ends are this close to a score line folds there (pop-up hinge)
MAX_ITEMS = 25

# profile -> which checks apply and how hard. strict=True requires the colour convention (red cut, blue score,
# black or blue fill engrave); otherwise colours are read leniently. Pass strict=True with any profile to require it.
JOBS = {
    "box":          dict(strict=False, slots=True, fingers=True, min_bridge=1.2, one_piece=False, islands="fail"),
    "tray":         dict(strict=False, slots=True, fingers=True, min_bridge=1.2, one_piece=False, islands="fail"),
    "kerf-test":    dict(strict=False, slots=True, fingers=False, min_bridge=1.2, one_piece=False, islands="fail"),
    "ornament":     dict(strict=False, slots=False, fingers=False, min_bridge=1.5, one_piece=True, islands="fail", hang=True),
    "name":         dict(strict=False, slots=False, fingers=False, min_bridge=1.5, one_piece=True, islands="fail"),
    "silhouette":   dict(strict=False, slots=False, fingers=False, min_bridge=1.2, one_piece=True, islands="fail"),
    # an engrave-only file is valid (no cut lines needed)
    "engrave":      dict(strict=False, slots=False, fingers=False, min_bridge=1.2, one_piece=False, islands="warn", engrave_only=True),
    "layered":      dict(strict=False, slots=False, fingers=False, min_bridge=1.2, one_piece=False, islands="warn"),
    # pop-up (kirigami) card: a figure's outline is left open where it folds up, so an open cut whose two ends sit on
    # score (fold) lines is a hinge, not a broken outline
    "popup-card":   dict(strict=False, slots=False, fingers=False, min_bridge=1.2, one_piece=False, islands="warn", hinges=True),
    "refit":        dict(strict=False, slots=True, fingers=True, min_bridge=1.2, one_piece=False, islands="warn"),
    "generic":      dict(strict=False, slots=True, fingers=False, min_bridge=1.2, one_piece=False, islands="warn"),
    # generic, but the colour convention is required (red cut, blue score, black/blue fill engrave)
    "strict":       dict(strict=True, slots=True, fingers=False, min_bridge=1.2, one_piece=False, islands="warn"),
}


def r3(x):
    return None if x is None else round(float(x), 3)


def xy(p):
    return [round(float(p[0]), 2), round(float(p[1]), 2)]


@dataclass
class Check:
    id: str
    status: str
    message: str
    items: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def as_dict(self):
        d = {"id": self.id, "status": self.status, "message": self.message}
        if self.metrics:
            d["metrics"] = self.metrics
        if self.items:
            d["items"] = self.items[:MAX_ITEMS]
            if len(self.items) > MAX_ITEMS:
                d["more_items"] = len(self.items) - MAX_ITEMS
        return d


def components(g):
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    return [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon) and not p.is_empty]


# ------------------------------------------------------------------------------------------------ linework


@dataclass
class Chain:
    elements: list
    pts: np.ndarray
    closed: bool
    pieces: int


def join_open(open_subs):
    """open_subs: [(element_id, Sub)]. Chain loose ends within JOIN_TOL. Returns [Chain]."""
    n = len(open_subs)
    if not n:
        return []
    ends = []  # (sub index, which end 0/1, point)
    for i, (_, s) in enumerate(open_subs):
        ends.append((i, 0, s.pts[0]))
        ends.append((i, 1, s.pts[-1]))
    cell = JOIN_TOL
    grid = {}
    for k, (_, _, p) in enumerate(ends):
        grid.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append(k)

    def near(k):
        p = ends[k][2]
        gx, gy = int(p[0] // cell), int(p[1] // cell)
        best, bd = None, JOIN_TOL
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for m in grid.get((gx + dx, gy + dy), []):
                    if ends[m][0] == ends[k][0] or used[ends[m][0]]:
                        continue
                    d = float(np.hypot(*(ends[m][2] - p)))
                    if d <= bd:
                        best, bd = m, d
        return best

    used = [False] * n
    chains = []
    for start in range(n):
        if used[start]:
            continue
        used[start] = True
        eid, s = open_subs[start]
        pts = [s.pts]
        els = [eid]
        # extend forward from end 1, then backward from end 0
        for direction in (1, 0):
            k = 2 * start + direction
            cur_end_pt = s.pts[-1] if direction == 1 else s.pts[0]
            while True:
                # search ends near the current free end
                ends.append((-1, 0, cur_end_pt))
                m = near(len(ends) - 1)
                ends.pop()
                if m is None:
                    break
                j, which, _ = ends[m]
                used[j] = True
                sj = open_subs[j][1].pts
                seg = sj if which == 0 else sj[::-1]
                if direction == 1:
                    pts.append(seg[1:])
                    cur_end_pt = seg[-1]
                else:
                    pts.insert(0, seg[::-1][:-1])
                    cur_end_pt = seg[-1]
                els.append(open_subs[j][0])
        arr = np.vstack(pts)
        closed = len(els) > 1 and float(np.hypot(*(arr[0] - arr[-1]))) <= JOIN_TOL
        chains.append(Chain(els, arr, closed, len(els)))
    return chains


@dataclass
class Ring:
    element: str
    pts: np.ndarray
    poly: Polygon


@dataclass
class Part:
    outline: Ring
    holes: list
    material: object
    depth: int


def build_parts(rings):
    polys = []
    for r in rings:
        polys.append(r)
    depth = []
    for i, ri in enumerate(polys):
        probe = ri.poly.representative_point()
        d = 0
        for j, rj in enumerate(polys):
            if i != j and rj.poly.area > ri.poly.area and rj.poly.contains(probe) and rj.poly.contains(ri.poly.buffer(-0.001)):
                d += 1
        depth.append(d)
    parts = []
    for i, ri in enumerate(polys):
        if depth[i] % 2:
            continue
        holes = [polys[j] for j in range(len(polys)) if depth[j] == depth[i] + 1
                 and ri.poly.contains(polys[j].poly.representative_point())]
        mat = ri.poly
        for h in holes:
            mat = mat.difference(h.poly)
        parts.append(Part(ri, holes, mat, depth[i]))
    return parts


def min_width(material, hi=6.0):
    """Narrowest neck: smallest erosion radius that changes the topology, x2."""
    def topo(g):
        c = components(g)
        return len(c), sum(len(x.interiors) for x in c)
    base = topo(material)
    if topo(material.buffer(-hi, quad_segs=8)) == base:
        return 2 * hi
    lo = 0.0
    for _ in range(14):
        mid = (lo + hi) / 2
        if topo(material.buffer(-mid, quad_segs=8)) == base:
            lo = mid
        else:
            hi = mid
    return 2 * lo


MARK_NAME = re.compile(r"engrav|score|etch|raster|scribe", re.I)


def _rgb(c):
    m = re.fullmatch(r"#([0-9a-f]{6})", c or "")
    return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if m else None


def _reddish(c):
    v = _rgb(c)
    return bool(v) and v[0] >= 180 and v[1] <= 90 and v[2] <= 90


def _bluish(c):
    v = _rgb(c)
    return bool(v) and v[2] >= 170 and v[0] <= 120 and v[2] - v[1] >= 60


def lenient_layers(doc, els):
    """A user's file, read leniently: every stroked line is a cut, except
    lines named engrave/score/etch (id, class, layer) and blue lines in a file that also has red ones; fill-only
    shapes are engraving. If that would make everything a mark, everything stays a cut."""
    unknown = [e for e in els if e.layer == "UNKNOWN"]
    if not unknown:
        return
    stroked = lambda e: (e.stroke not in (None, "none")) or doc.source == "dxf"
    has_red = any(_reddish(e.stroke) for e in els if stroked(e))
    marks = [e for e in unknown if stroked(e) and (MARK_NAME.search(e.names or "") or (has_red and _bluish(e.stroke)))]
    all_stroked = [e for e in els if stroked(e)]
    if marks and len(marks) == len(all_stroked):
        marks = []
    for e in unknown:
        if e in marks:
            e.layer = "SCORE"
        elif stroked(e):
            e.layer = "CUT"
        elif e.fill not in (None, "none"):
            e.layer = "ENGRAVE"


# ------------------------------------------------------------------------------------------------ the gate


def run(doc: Doc, params: dict) -> dict:
    job = params.get("job", "generic")
    cfg = dict(JOBS.get(job, JOBS["generic"]))
    t = params.get("thickness_mm")
    kerf = params.get("kerf_mm", 0.0) or 0.0
    clearance = params.get("clearance_mm", 0.0) or 0.0
    min_bridge = params.get("min_bridge_mm", cfg["min_bridge"])
    min_hole = params.get("min_hole_mm", 1.0)
    slot_tol = params.get("slot_tol_mm", 0.01)
    stray_min = params.get("stray_min_mm", STRAY_MIN)
    strict = params.get("strict", cfg["strict"])
    checks: list[Check] = []

    # ---------------------------------------------------------------- units
    checks.append(check_units(doc, params, strict))

    # ---------------------------------------------------------------- layers
    els = [e for e in doc.elements if e.layer != "CALIBRATION"]
    cal = [e for e in doc.elements if e.layer == "CALIBRATION"]
    unknown = [e for e in els if e.layer == "UNKNOWN"]
    # a test grid's setting colours are settings, not roles: an open stroke in one is a scored/line cell (#30)
    setting_ids = {e.id for e in unknown} if params.get("test_grid") and not strict else set()
    has_red = any(e.layer == "CUT" for e in els)
    if not strict:
        lenient_layers(doc, els)
    cut = [e for e in els if e.layer == "CUT"]
    items = [{"element": e.id, "stroke": e.stroke, "fill": e.fill} for e in unknown]
    filled = [e for e in cut if e.fill not in (None, "none") and doc.source == "svg"]
    thick = [e for e in cut if e.stroke_width_mm is not None and e.stroke_width_mm > 0.1 + 1e-6]
    misnamed = [e for e in cut if MARK_NAME.search(e.names or "")]
    items += [{"element": e.id, "note": f"named '{e.names[:40]}' but drawn in cut red: the laser app cuts it"} for e in misnamed]
    items += [{"element": e.id, "note": "cut path has a fill"} for e in filled]
    items += [{"element": e.id, "note": f"cut stroke {e.stroke_width_mm:.3f} mm (> 0.1 hairline)"} for e in thick]
    counts = {k: sum(1 for e in els if e.layer == k) for k in ("CUT", "SCORE", "ENGRAVE")}
    counts["UNKNOWN_in_file"] = len(unknown)
    colour_map = {}
    for e in els:
        key = f"stroke {e.stroke}" if e.stroke not in (None, "none") else f"fill {e.fill}" if e.fill not in (None, "none") else "no colour"
        row = colour_map.setdefault(key, {"layer": e.layer, "elements": 0})
        row["elements"] += 1
        if row["layer"] != e.layer:
            row["layer"] = "MIXED"
    counts["colours"] = colour_map
    counts["CALIBRATION"] = len(cal)
    n_img = len(doc.unreadable["image"])
    counts["images"] = n_img
    marked = counts["ENGRAVE"] + counts["SCORE"] + n_img
    # engrave-only: the engrave profile, or a file that says so (is_engrave_only) checked as generic / strict.
    # Shape alone never decides it: a cut file that lost its cut lines also has only fills and images left.
    named = bool(params.get("engrave_intent")) and job in ("generic", "strict")
    mark_only = not cut and marked and (cfg.get("engrave_only") or named)
    what = (f"{n_img} raster image(s), {counts['ENGRAVE']} engrave path(s), {counts['SCORE']} score line(s)")
    why = "its name or marker says so" if named and not cfg.get("engrave_only") else "engrave profile"
    if mark_only and not unknown:
        st, msg = "pass", (f"Engrave-only file ({why}): {what}, nothing to cut out. If this piece should be cut free, "
                           "its cut outline is missing.")
        counts["engrave_only"] = True
    elif mark_only and not strict:
        st, msg = "warn", (f"Engrave-only file ({why}): {what}; {len(unknown)} element(s) in other colours were read as "
                           "engrave/score by their colour. Check the layers in your laser app.")
        counts["engrave_only"] = True
    elif not cut and marked:
        st, msg = "fail", (f"No cut lines found (cut = red #FF0000 hairline, no fill); the file only has {what}. If it is "
                           "meant to be engraved or scored only, check it with --profile engrave or say so in its name "
                           "(photo-test, engrave, etch, score-only); if it should be cut out, its cut outline is missing.")
    elif not cut:
        st, msg = "fail", "No cut lines found (cut = red #FF0000 hairline, no fill)."
    elif misnamed:
        st, msg = "fail", (f"{len(misnamed)} element(s) are named engrave/score/etch but drawn in the cut colour: laser apps "
                           "choose the operation by colour, so they will be cut through.")
    elif (unknown or filled or thick) and strict:
        st, msg = "fail", (f"{len(unknown)} element(s) not in the cut/score/engrave colours, {len(filled)} filled cut path(s), "
                           f"{len(thick)} cut stroke(s) thicker than 0.1 mm. Laser apps pick the operation by colour.")
    elif unknown and params.get("test_grid") and not (filled or thick):
        n_col = len({(e.stroke, e.fill) for e in unknown})
        st, msg = "pass", (f"Test grid: {len(unknown)} element(s) in {n_col} setting colour(s), one colour per power/speed "
                           f"setting by design; give each colour its row's settings in your laser app. "
                           f"Layers by colour: {counts['CUT']} cut, {counts['SCORE']} score, {counts['ENGRAVE']} engrave.")
        counts["test_grid_colours"] = n_col
    elif unknown or filled or thick:
        st, msg = "warn", (f"{len(unknown)} element(s) in other colours were read as cut/engrave by their colour; "
                           f"{len(filled)} filled and {len(thick)} thick cut paths. Check the layers in your laser app.")
    else:
        st, msg = "pass", f"Layers by colour: {counts['CUT']} cut, {counts['SCORE']} score, {counts['ENGRAVE']} engrave."
    if cal:
        msg += f" Calibration block present ({len(cal)} element(s), skipped by the gate)."
    checks.append(Check("layers", st, msg, items, counts))

    # ---------------------------------------------------------------- live text / unreadable
    ur = doc.unreadable
    bad = ur["text"] + ur["use"] + ur["foreignObject"]
    it = [{"element": x, "note": k} for k in ("text", "use", "foreignObject", "image") for x in ur[k]]
    if bad:
        checks.append(Check("text-outlined", "fail",
                            f"{len(ur['text'])} live text, {len(ur['use'])} clone (<use>), {len(ur['foreignObject'])} embedded "
                            "object(s): laser apps substitute fonts or drop them. Convert text to paths.", it))
    elif ur["image"]:
        checks.append(Check("text-outlined", "warn", f"{len(ur['image'])} raster image(s): engraved as a bitmap, never cut.", it))
    else:
        checks.append(Check("text-outlined", "pass", "No live text, clones or embedded objects."))

    # ---------------------------------------------------------------- strays (all layers)
    strays = []
    for e in els:
        for s in e.subs:
            span = float(np.ptp(s.pts[:, 0]) ** 2 + np.ptp(s.pts[:, 1]) ** 2) ** 0.5 if len(s.pts) else 0
            if s.length < stray_min and span < stray_min:
                strays.append({"element": e.id, "layer": e.layer, "at": xy(s.pts[0]), "length_mm": r3(s.length)})
    cut_strays = [x for x in strays if x["layer"] == "CUT"]
    if cut_strays:
        checks.append(Check("tiny-strays", "fail", f"{len(cut_strays)} cut path(s) shorter than {stray_min} mm"
                            f"{f' (+{len(strays) - len(cut_strays)} on other layers)' if len(strays) > len(cut_strays) else ''}: "
                            "stray nodes the laser fires on for nothing, or a part too small to keep.", strays))
    elif strays:
        checks.append(Check("tiny-strays", "warn", f"{len(strays)} score/engrave path(s) shorter than {stray_min} mm.", strays))
    else:
        checks.append(Check("tiny-strays", "pass", f"No path shorter than {stray_min} mm."))

    # ---------------------------------------------------------------- tiny segments / node cleanup
    zero = [(e, s) for e in els for s in e.subs if s.zero]
    tiny_total = sum(s.tiny for e in els for s in e.subs)
    nodes_total = sum(s.nodes for e in els for s in e.subs)
    zm = {"zero_length_segments": sum(s.zero for _, s in zero), "tiny_segments": tiny_total, "segments": nodes_total,
          "tiny_limit_mm": TINY_SEG}
    zitems = [{"element": e.id, "layer": e.layer, "at": xy(s.pts[0]), "zero_length": s.zero} for e, s in zero]
    if zero:
        checks.append(Check("tiny-segments", "warn", f"{zm['zero_length_segments']} zero-length segment(s) in {len(zero)} path(s)"
                            + (f" and {tiny_total} segment(s) shorter than {TINY_SEG} mm" if tiny_total else "")
                            + ": extra nodes make the laser slow down and burn a dot. `kerfkit fix` removes zero-length ones.",
                            zitems, zm))
    elif nodes_total and tiny_total > max(50, 0.2 * nodes_total):
        checks.append(Check("tiny-segments", "warn", f"{tiny_total} of {nodes_total} segments are shorter than {TINY_SEG} mm "
                            "(typical of auto-traced art): simplify the paths (Inkscape Path > Simplify, LightBurn Optimize "
                            "Shapes) so the head does not stutter.", metrics=zm))
    else:
        checks.append(Check("tiny-segments", "pass", "No zero-length segments" + (f"; {tiny_total} short segment(s) under {TINY_SEG} mm, "
                            "not enough to matter." if tiny_total else "."), metrics=zm))

    # ---------------------------------------------------------------- closed / open fragments
    cut_subs = [(e.id, s) for e in cut for s in e.subs if not (s.length < stray_min and s.length < 1e9 and
                float(np.hypot(np.ptp(s.pts[:, 0]), np.ptp(s.pts[:, 1]))) < stray_min)]
    closed_subs = [(eid, s) for eid, s in cut_subs if s.closed]
    open_subs = [(eid, s) for eid, s in cut_subs if not s.closed]
    chains = join_open(open_subs)
    still_open = [c for c in chains if not c.closed]
    joined = [c for c in chains if c.closed]
    closed_idx = len(checks)  # the closed-paths row goes here once the parts are known (slits need them)
    if joined:
        checks.append(Check("open-fragments", "warn",
                            f"{len(joined)} outline(s) close only when {sum(c.pieces for c in joined)} separate open pieces are "
                            "joined end to end. Most laser apps cut them, but as loose segments (slower, more burn marks); "
                            "join them into one closed path.",
                            [{"elements": c.elements[:6], "at": xy(c.pts[0]), "pieces": c.pieces} for c in joined]))
    else:
        checks.append(Check("open-fragments", "pass", "No outline is made of loose pieces."))

    # rings for the geometry checks
    rings, selfx = [], []
    for eid, s in closed_subs:
        if len(s.pts) < 4:
            continue
        rings.append((eid, s.pts))
    for c in joined:
        if len(c.pts) >= 4:
            rings.append((c.elements[0], c.pts))
    good = []
    for eid, pts in rings:
        poly = Polygon(pts)
        if not poly.is_valid:
            reason = shapely.is_valid_reason(poly)
            at = None
            if "[" in reason:
                try:
                    at = [round(float(v), 2) for v in reason.split("[")[1].split("]")[0].split()]
                except ValueError:
                    at = None
            lobes = sorted(components(shapely.make_valid(poly)), key=lambda g: -g.area)
            small = sum(g.area for g in lobes[1:])
            micro = small < 0.05
            selfx.append({"element": eid, "at": at, "note": reason.split("[")[0].strip(), "micro_loop": bool(micro),
                          "extra_lobes_mm2": r3(small)})
            poly = lobes[0] if lobes else Polygon()
            if micro and not poly.is_empty:
                # close the pinch the loop leaves, so it does not read as a zero-width neck
                poly = max(components(poly.buffer(0.02, join_style="mitre").buffer(-0.02, join_style="mitre")) or [poly], key=lambda g: g.area)
        if not poly.is_empty and poly.area > 1e-6:
            good.append(Ring(eid, pts, poly))
    big = [x for x in selfx if not x["micro_loop"]]
    if big:
        checks.append(Check("self-intersection", "fail", f"{len(big)} cut outline(s) cross themselves"
                            f"{f' (+{len(selfx) - len(big)} micro-loops)' if len(selfx) > len(big) else ''}: the cut shape is not the drawn one.", big + [x for x in selfx if x["micro_loop"]]))
    elif selfx:
        checks.append(Check("self-intersection", "warn", f"{len(selfx)} outline(s) touch or loop on themselves in loops under 0.05 mm² "
                            "(e.g. burn-compensation loops at inner corners): harmless but the laser stops and turns there.", selfx))
    else:
        checks.append(Check("self-intersection", "pass", "No cut outline crosses itself."))

    # ---------------------------------------------------------------- duplicates / overlapping cut lines
    lines = [(eid, LineString(pts)) for eid, pts in rings] + [(c.elements[0], LineString(c.pts)) for c in still_open if len(c.pts) >= 2]
    checks.append(check_duplicates(lines))

    # ---------------------------------------------------------------- parts
    parts = build_parts(good)
    top = [p for p in parts if p.depth == 0]
    nested = [p for p in parts if p.depth > 0]


    # open cut lines: a slit inside a part (living hinge, relief cut) is drawn open on purpose; a broken outline is not
    slits, broken, bridged, hinged, cells = [], [], [], [], []
    score_lines = [LineString(s.pts) for e in els if e.layer == "SCORE" for s in e.subs if len(s.pts) >= 2]
    stree = shapely.STRtree(score_lines) if score_lines else None

    def on_fold(p):
        pt = Point(float(p[0]), float(p[1]))
        return stree is not None and any(score_lines[j].distance(pt) <= HINGE_TOL
                                         for j in stree.query(pt.buffer(HINGE_TOL)))
    mats = [p.material for p in parts]
    mtree = shapely.STRtree(mats) if mats else None
    for c in still_open:
        line = LineString(c.pts) if len(c.pts) >= 2 else None
        gap = float(np.hypot(*(c.pts[0] - c.pts[-1])))
        inside = held = False
        within = lambda: any(mats[j].buffer(0.02).contains(line) for j in mtree.query(line))
        if line is not None and mtree is not None and gap >= 0.5 * max(line.length, 1e-9):
            inside = within()
        # a cut-out left open by a deliberate bridge (BRIDGE_GAP mm, e.g. the test strip's slots that
        # keep the slug on a honeycomb bed) sits inside a part; it is a warning, not a broken outline
        # (a nearly closed outline: at least 5x as long as its gap, so a short open stroke never counts)
        elif line is not None and mtree is not None and BRIDGE_GAP[0] <= gap <= BRIDGE_GAP[1] and line.length >= 5 * gap:
            held = within()
        item = {"element": c.elements[0] if len(c.elements) == 1 else c.elements[:4],
                "at": xy(c.pts[0]), "end": xy(c.pts[-1]), "gap_mm": r3(gap)}
        folds = gap > 0 and on_fold(c.pts[0]) and on_fold(c.pts[-1])
        if setting_ids and all(el in setting_ids for el in c.elements):
            cells.append(dict(item, note="open stroke in a test-grid setting colour: scored or line-engraved"))
        elif folds and cfg.get("hinges"):   # pop-up: figure outlines and step cuts both run fold to fold
            hinged.append(dict(item, note="both ends on a score (fold) line"))
        elif held:
            bridged.append(item)
        elif inside:
            slits.append(item)
        elif folds:
            hinged.append(dict(item, note="both ends on a score (fold) line"))
        else:
            broken.append(item)
    if not cfg.get("hinges"):
        broken += hinged   # outside the popup-card profile a fold hinge is still an open outline; say so below
    m = {"closed": len(closed_subs), "joined_from_fragments": len(joined), "open": len(broken), "slits": len(slits),
         "bridged": len(bridged), "fold_hinges": len(hinged)}
    if cells:
        m["test_grid_open_strokes"] = len(cells)
    hint = ""
    if hinged and not cfg.get("hinges"):
        hint = (f" {len(hinged)} of them end on score (fold) lines at both ends, as a pop-up card's figures do: "
                "if that is the design, check with --profile popup-card.")
    if broken:
        row = Check("closed-paths", "fail", f"{len(broken)} cut line(s) do not close (gap > {CLOSE_TOL} mm) and are not slits "
                    "inside a part: the part stays attached to the sheet or the shape is not what it looks like." + hint,
                    broken + slits + bridged, m)
    elif hinged and not slits and not bridged:
        row = Check("closed-paths", "pass", f"All {len(closed_subs) + len(joined)} cut outlines are closed; {len(hinged)} open cut(s) "
                    "run from fold line to fold line on purpose (pop-up hinges and steps).", hinged, m)
    elif bridged and not slits and params.get("allow_bridges"):
        row = Check("closed-paths", "pass", f"All {len(closed_subs) + len(joined)} cut outlines are closed; {len(bridged)} cut-out(s) "
                    "are held by a bridge on purpose (allow_bridges).", metrics=m)
    elif slits or bridged:
        kinds = "; ".join(x for x in (f"{len(slits)} slits, living-hinge or relief cuts" if slits else "",
                                      f"{len(bridged)} cut-outs held by a {BRIDGE_GAP[0]:g}–{BRIDGE_GAP[1]:g} mm bridge: push the piece "
                                      "out after cutting" if bridged else "") if x)
        row = Check("closed-paths", "warn", f"Every outline is closed; {len(slits) + len(bridged)} open cut line(s) sit inside parts "
                    f"({kinds}). Fine if intended.", slits + bridged, m)
    else:
        row = Check("closed-paths", "pass", f"All {len(closed_subs) + len(joined)} cut outlines are closed.", metrics=m)
    if cells and row.status != "fail":
        row.status = "warn"
        row.message += (f" {len(cells)} open stroke(s) in test-grid setting colours are score/line cells, not cut-outs: "
                        "give those colours a score or line setting in your laser app (a cell meant to drop out must be closed).")
        row.items = cells + row.items
    checks.insert(closed_idx, row)

    # loose pieces inside cut-outs
    if nested:
        st = cfg["islands"]
        checks.append(Check("islands", st, f"{len(nested)} piece(s) sit inside another part's cut-out"
                            + (" (loose pieces: they drop out when cut)." if st == "fail" else
                               " (fine for nested kit parts; a mistake if it should be one piece)."),
                            [{"element": p.outline.element, "at": xy(p.outline.poly.representative_point().coords[0]),
                              "area_mm2": r3(p.material.area)} for p in nested]))
    else:
        checks.append(Check("islands", "pass", "No loose piece inside a cut-out."))

    if cfg.get("one_piece"):
        n_mat = sum(len(components(p.material)) for p in parts)
        st = "pass" if len(parts) == 1 and n_mat == 1 else "fail"
        checks.append(Check("one-piece", st, f"{len(parts)} part(s), {n_mat} material region(s); this job must be one connected piece.",
                            [{"element": p.outline.element, "at": xy(p.outline.poly.representative_point().coords[0])} for p in parts] if st == "fail" else []))

    # parts overlap each other
    checks.append(check_overlap(parts, strict))

    # min bridge / feature width and min hole
    checks.append(check_bridges(parts, min_bridge))
    checks.append(check_holes(parts, min_hole))

    # bed
    checks.append(check_bed(top + nested, params))

    # slots / tabs
    if cfg["slots"] or params.get("expected_slot_mm") is not None:
        checks.extend(check_slots(parts, skip_in_model_frame(doc, params), t, kerf, clearance, slot_tol, job, cfg))
    else:
        checks.append(Check("slot-width", "skip", f"No slot joints expected for job '{job}'."))

    if cfg.get("hang") and params.get("hanging_hole", True):
        checks.append(check_hang(parts))

    fails = sum(1 for c in checks if c.status == "fail")
    warns = sum(1 for c in checks if c.status == "warn")
    allpts = [p.outline.poly for p in top]
    size = None
    if allpts:
        b = unary_union(allpts).bounds
        size = [r3(b[2] - b[0]), r3(b[3] - b[1])]
    return {
        "pass": fails == 0, "job": job, "fails": fails, "warns": warns,
        "summary": {"parts": len(top), "nested_parts": len(nested), "layout_mm": size,
                    "cut_length_mm": r3(sum(l.length for _, l in lines))},
        "checks": [c.as_dict() for c in checks],
    }


# ------------------------------------------------------------------------------------------------ checks


def check_units(doc: Doc, params, strict) -> Check:
    exp = params.get("expected_size_mm")
    m = {"width": doc.width_raw, "height": doc.height_raw, "viewBox": doc.viewbox, "mm_per_unit": [r3(s) for s in doc.scale]}
    if doc.source == "dxf":
        m = {"insunits": doc.dxf_insunits, "extent_mm": [r3(doc.width_mm), r3(doc.height_mm)]}
        if doc.dxf_insunits in (4,):
            return Check("units", "pass", "DXF in millimetres ($INSUNITS=4).", metrics=m)
        if doc.dxf_insunits in (1, 2, 5, 6):
            return Check("units", "pass", f"DXF units resolve to mm ($INSUNITS={doc.dxf_insunits}).", metrics=m)
        return Check("units", "warn", f"DXF has no unit ({doc.units_note}); most laser apps assume mm, some ask.", metrics=m)
    from .model import length_mm
    _, wu = length_mm(doc.width_raw)
    _, hu = length_mm(doc.height_raw)
    problems, warns = [], []
    if wu not in REAL_UNITS or hu not in REAL_UNITS:
        problems.append(f"width/height are '{doc.width_raw}'/'{doc.height_raw}': without mm/cm/in the size depends on the "
                        "app's DPI (72 vs 96), so slots come out 33 % off")
    if not doc.viewbox:
        warns.append("no viewBox: user units are read as px")
    elif doc.width_mm and doc.height_mm:
        sx, sy = doc.scale
        if abs(sx - sy) > 1e-3 * max(sx, sy):
            problems.append(f"viewBox and width/height have different scales across and down ({sx:.4f} vs {sy:.4f} mm/unit)")
    if strict and wu in REAL_UNITS and wu != "mm":
        warns.append(f"size written in {wu}, our generators write mm")
    if exp and doc.width_mm and doc.height_mm:
        dw, dh = doc.width_mm - exp[0], doc.height_mm - exp[1]
        if abs(dw) > 0.05 or abs(dh) > 0.05:
            problems.append(f"size {doc.width_mm:.2f} x {doc.height_mm:.2f} mm, expected {exp[0]} x {exp[1]} (±0.05)")
    if problems:
        return Check("units", "fail", "; ".join(problems + warns) + ".", metrics=m)
    if warns:
        return Check("units", "warn", "; ".join(warns) + ".", metrics=m)
    return Check("units", "pass", f"Units resolve to mm: {doc.width_mm:.2f} x {doc.height_mm:.2f} mm.", metrics=m)


def check_duplicates(lines) -> Check:
    items = []
    if not lines:
        return Check("no-duplicates", "pass", "No cut lines.")
    geoms = [l for _, l in lines]
    tree = shapely.STRtree(geoms)
    for i, (eid, li) in enumerate(lines):
        # a path that runs back over itself
        try:
            u = unary_union(li)
            self_ov = li.length - u.length
        except Exception:
            self_ov = 0
        if self_ov > DUP_MIN:
            items.append({"element": eid, "with": eid, "overlap_mm": r3(self_ov), "at": xy(li.coords[0]), "note": "path retraces itself"})
        for j in tree.query(li.buffer(DUP_TOL)):
            if j <= i:
                continue
            ov = li.intersection(geoms[j].buffer(DUP_TOL, cap_style="flat"))
            if ov.length > DUP_MIN:
                c = ov.interpolate(0.5, normalized=True)
                items.append({"element": eid, "with": lines[j][0], "overlap_mm": r3(ov.length), "at": xy((c.x, c.y))})
    if items:
        return Check("no-duplicates", "fail", f"{len(items)} place(s) where two cut lines run on top of each other for more than "
                     f"{DUP_MIN} mm: the laser burns twice there (charred, wider kerf, loose joint).", items)
    return Check("no-duplicates", "pass", "No double cut lines.")


def check_overlap(parts, strict=True) -> Check:
    mats = [p.material for p in parts]
    items = []
    if len(mats) > 1:
        tree = shapely.STRtree(mats)
        for i, a in enumerate(mats):
            for j in tree.query(a):
                if j <= i:
                    continue
                inter = a.intersection(mats[j])
                if inter.area > 0.01:
                    c = inter.representative_point()
                    share = inter.area / max(min(a.area, mats[j].area), 1e-9)
                    items.append({"element": parts[i].outline.element, "with": parts[j].outline.element,
                                  "area_mm2": r3(inter.area), "share_of_smaller": r3(share),
                                  "small_vs_large": r3(min(a.area, mats[j].area) / max(a.area, mats[j].area, 1e-9)), "at": xy((c.x, c.y))})
    if items and not strict and all(x["share_of_smaller"] < 0.5 or x["small_vs_large"] < 0.1 for x in items):
        return Check("parts-overlap", "warn", f"{len(items)} pair(s) of closed shapes cross each other (e.g. a slot drawn as a "
                     "rectangle through an edge). The laser cuts both outlines; check the result is the shape you want.", items)
    if items:
        return Check("parts-overlap", "fail", f"{len(items)} pair(s) of parts overlap: one of them is cut through.", items)
    return Check("parts-overlap", "pass", f"{len(parts)} part(s), none overlapping.")


def check_bridges(parts, min_bridge) -> Check:
    """Narrow necks (erosion changes the topology, min_width) and thin strips/spikes (material an
    opening of radius min_bridge/2 removes). A loss region shorter than 2 x min_bridge, or a sliver whose mean width
    (2 x area / perimeter) is under a quarter of min_bridge, is the tip of a sharp corner, not a feature: not counted."""
    items, narrow, tips = [], None, 0
    for p in parts:
        for m in components(p.material):
            if m.area < 1e-3:
                continue
            w = min_width(m)
            narrow = w if narrow is None else min(narrow, w)
            if w < min_bridge - 1e-3:
                r = w / 2 + 0.02
                lost = components(m.difference(m.buffer(-r, quad_segs=16).buffer(r, quad_segs=16)))
                at = None
                if lost:
                    c = min(lost, key=lambda g: _rect_info(g)[0]).representative_point()
                    at = xy((c.x, c.y))
                items.append({"element": p.outline.element, "kind": "neck", "width_mm": r3(w), "at": at})
            opened = m.buffer(-min_bridge / 2, quad_segs=16).buffer(min_bridge / 2, quad_segs=16)
            for loss in components(m.difference(opened)):
                if loss.area <= 0.3:
                    continue
                s_, l_, _ = _rect_info(loss)
                mean_w = 2 * loss.area / loss.length if loss.length else 0
                if l_ < 2 * min_bridge or mean_w < 0.25 * min_bridge:
                    tips += 1
                    continue
                try:
                    wd = 2 * shapely.maximum_inscribed_circle(loss, tolerance=0.01).length
                except Exception:
                    wd = None
                c = loss.representative_point()
                items.append({"element": p.outline.element, "kind": "thin", "at": xy((c.x, c.y)), "width_mm": r3(wd),
                              "length_mm": r3(l_), "area_mm2": r3(loss.area)})
    m = {"narrowest_neck_mm": r3(narrow), "limit_mm": min_bridge, "sharp_corner_tips": tips}
    if items:
        widths = [it["width_mm"] for it in items if it.get("width_mm") is not None]
        necks = sum(1 for it in items if it["kind"] == "neck")
        strips = len(items) - necks
        what = " and ".join(x for x in (f"{necks} neck(s)" if necks else "", f"{strips} strip(s)" if strips else "") if x)
        return Check("min-feature", "fail", f"{what} narrower than {min_bridge} mm"
                     + (f" (narrowest {min(widths):.2f} mm)" if widths else "") + ": they burn through or snap.", items, m)
    return Check("min-feature", "pass", f"Every feature and bridge is at least {min_bridge} mm"
                 + (f" (narrowest neck {narrow:.2f} mm)." if narrow is not None and narrow < 12 else "."), metrics=m)


def check_holes(parts, min_hole) -> Check:
    items, smallest = [], None
    for p in parts:
        for h in p.holes:
            try:
                d = 2 * shapely.maximum_inscribed_circle(h.poly, tolerance=0.01).length
            except Exception:
                continue
            smallest = d if smallest is None else min(smallest, d)
            if d < min_hole - 1e-3:
                c = h.poly.representative_point()
                items.append({"element": h.element, "at": xy((c.x, c.y)), "width_mm": r3(d)})
    if items:
        return Check("min-hole", "fail", f"{len(items)} cut-out(s) narrower than {min_hole} mm: they close up or char.", items,
                     {"smallest_mm": r3(smallest)})
    return Check("min-hole", "pass", "No cut-out narrower than %s mm." % min_hole, metrics={"smallest_mm": r3(smallest)})


def check_bed(parts, params) -> Check:
    bed = params.get("bed_mm")
    if not bed:
        return Check("fits-bed", "skip", "No bed size given.")
    margin = params.get("bed_margin_mm", 5.0)
    W, H = bed[0] - 2 * margin, bed[1] - 2 * margin
    over = []
    for p in parts:
        x0, y0, x1, y1 = p.outline.poly.bounds
        w, h = x1 - x0, y1 - y0
        if not ((w <= W + 1e-6 and h <= H + 1e-6) or (h <= W + 1e-6 and w <= H + 1e-6)):
            over.append({"element": p.outline.element, "at": xy((x0, y0)), "size_mm": [r3(w), r3(h)]})
    m = {"bed_mm": bed, "margin_mm": margin, "usable_mm": [r3(W), r3(H)]}
    if over:
        return Check("fits-bed", "fail", f"{len(over)} part(s) bigger than the bed's usable {W:.0f} x {H:.0f} mm "
                     f"({bed[0]} x {bed[1]} minus {margin} mm margins), even turned 90°.", over, m)
    if parts:
        b = unary_union([p.outline.poly for p in parts]).bounds
        lw, lh = b[2] - b[0], b[3] - b[1]
        m["layout_mm"] = [r3(lw), r3(lh)]
        if not ((lw <= W and lh <= H) or (lh <= W and lw <= H)):
            return Check("fits-bed", "warn", f"Every part fits, but the layout ({lw:.0f} x {lh:.0f} mm) does not fit the usable "
                         f"{W:.0f} x {H:.0f} mm in one go: nest it onto more sheets.", metrics=m)
    return Check("fits-bed", "pass", f"Fits the usable {W:.0f} x {H:.0f} mm bed area.", metrics=m)


def _rect_info(g):
    """(short, long, rectness) of a region's minimum rotated rectangle."""
    mrr = g.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)
    a, b = math.dist(c[0], c[1]), math.dist(c[1], c[2])
    return min(a, b), max(a, b), (g.area / mrr.area if mrr.area > 0 else 0)


def skip_in_model_frame(doc, params) -> dict:
    """`skip_slots_at` is read in the gate's model frame (mm, y down, origin at the
    drawing's top-left extents) unless `skip_slots_frame` is "file": then the points are in the file's own coordinates,
    which for a DXF means file units with y up (y = height - y_svg), and are moved into the model frame
    the same way the geometry is. Without this a DXF export's switched-off fit-test slots are not matched and fail."""
    keep = params.get("skip_slots_at") or []
    if not keep or params.get("skip_slots_frame") != "file" or doc.source != "dxf" or not doc.dxf_frame:
        return params
    k, minx, miny = doc.dxf_frame
    return dict(params, skip_slots_at=[[x * k - minx, -y * k - miny] for x, y in keep])


def gauge_ladder(widths, tol=0.01):
    """#26: the notch widths of a slot gauge as a ladder {notches, from_mm, to_mm, step_mm}, or None when they are not one:
    at least 3 distinct widths (within tol of each other counts once), evenly spaced (every step within 2 x tol + 0.005 mm
    of the median step) and 0.02–0.2 mm apart."""
    ws = sorted(float(w) for w in widths)
    if not ws:
        return None
    uniq = [ws[0]]
    for w in ws[1:]:
        if w - uniq[-1] > tol + 1e-9:
            uniq.append(w)
    if len(uniq) < 3:
        return None
    d = [b - a for a, b in zip(uniq, uniq[1:])]
    step = sorted(d)[len(d) // 2]
    if not 0.02 - 1e-9 <= step <= 0.2 + 1e-9 or any(abs(x - step) > 2 * tol + 0.005 for x in d):
        return None
    return {"notches": len(uniq), "from_mm": r3(uniq[0]), "to_mm": r3(uniq[-1]), "step_mm": r3(step)}


def check_slots(parts, params, t, kerf, clearance, tol, job, cfg) -> list:
    if not t:
        return [Check("slot-width", "skip", "No material thickness given: slot widths cannot be judged.")]
    exp_raw = params.get("expected_slot_mm")
    if exp_raw is not None:
        exp = exp_raw if isinstance(exp_raw, list) else [exp_raw]
        rule = "params.expected_slot_mm"
    elif job == "kerf-test" and params.get("kerf_mm") is not None:
        exp = gauge_slot_widths(t, kerf, clearance)
        rule = "sheet − kerf + clearance + gauge offset"
    elif job == "kerf-test":
        exp = gauge_slot_widths(t, None, clearance)
        rule = "sheet + clearance − kerf step"
    else:
        exp = [round(t - kerf + clearance, 3)]
        rule = "thickness − kerf + clearance"
    lo, hi = 0.8 * t, 1.2 * t   # a cut-out this close to the sheet thickness is read as a slot
    slots, fingers = [], []
    r1 = t
    r2 = max(8.0, 2.5 * t)

    def other_sheet_ladder():
        """A gauge in a kit checked at one --thickness may be the kit's gauge for another sheet (4, 6, 6.35 mm in a 3 mm
        run): its notches are outside lo–hi. Read every rectangular hole/edge slot 0.5–25 mm wide as a ladder."""
        ws = []
        for p in parts:
            for h in p.holes:
                s_, l_, rect_ = _rect_info(h.poly)
                if rect_ >= 0.9 and 0.5 <= s_ <= 25 and l_ >= 1.5 * s_:
                    ws.append(s_)
            outer_ = p.outline.poly
            closing_ = outer_.buffer(13, quad_segs=8, join_style="mitre").buffer(-13, quad_segs=8, join_style="mitre")
            for g in components(closing_.difference(outer_)):
                if g.area < 0.05:
                    continue
                s_, l_, rect_ = _rect_info(g)
                mouth_ = g.exterior.difference(outer_.exterior.buffer(1e-3)).length
                if rect_ >= 0.9 and 0.5 <= s_ <= 25 and abs(mouth_ - s_) <= 0.15 * s_ and l_ >= 0.8 * s_:
                    ws.append(s_)
        return gauge_ladder([r3(w) for w in ws], tol)

    for p in parts:
        outer = p.outline.poly
        # closed slots (holes)
        for h in p.holes:
            s, l, rect = _rect_info(h.poly)
            if rect >= 0.9 and lo <= s <= hi and l >= 1.5 * s:
                c = h.poly.centroid
                slots.append({"element": h.element, "kind": "hole-slot", "width_mm": r3(s), "length_mm": r3(l), "at": xy((c.x, c.y))})
        # edge slots: concavities with a narrow mouth
        for r, kind in ((r1, "edge"), (r2, "finger")):
            closing = outer.buffer(r, quad_segs=8, join_style="mitre").buffer(-r, quad_segs=8, join_style="mitre")
            for g in components(closing.difference(outer)):
                if g.area < 0.05:
                    continue
                s, l, rect = _rect_info(g)
                if rect < 0.9:
                    continue
                mouth = g.exterior.difference(outer.exterior.buffer(1e-3)).length
                c = g.centroid
                if kind == "edge" and lo <= s <= hi and abs(mouth - s) <= 0.15 * s and l >= 0.8 * s:
                    slots.append({"element": p.outline.element, "kind": "edge-slot", "width_mm": r3(s), "depth_mm": r3(l), "at": xy((c.x, c.y))})
                elif kind == "finger" and cfg.get("fingers") and lo <= s <= hi and l > 1.5 * s and abs(mouth - l) <= 0.15 * l:
                    fingers.append({"element": p.outline.element, "kind": "notch", "depth_mm": r3(s), "along_mm": r3(l), "at": xy((c.x, c.y))})
        if cfg.get("fingers"):
            opened = outer.buffer(-r2, quad_segs=8, join_style="mitre").buffer(r2, quad_segs=8, join_style="mitre")
            if not opened.is_empty:
                for g in components(outer.difference(opened)):
                    if g.area < 0.05 or g.area > 0.5 * outer.area:
                        continue
                    s, l, rect = _rect_info(g)
                    if rect < 0.9 or not (lo <= s <= hi) or l <= 1.5 * s:
                        continue
                    base = g.exterior.intersection(opened.boundary.buffer(1e-3)).length
                    if abs(base - l) <= 0.15 * l:
                        c = g.centroid
                        fingers.append({"element": p.outline.element, "kind": "tab", "depth_mm": r3(s), "along_mm": r3(l), "at": xy((c.x, c.y))})
    # dedupe (the same notch seen by both closings)
    seen, uniq = set(), []
    for s in slots:
        k = (s["element"], round(s["at"][0], 1), round(s["at"][1], 1))
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    slots = uniq
    # slots the caller kept as drawn on purpose (fit-test slots, uncertain matches)
    keep = params.get("skip_slots_at") or []
    kept = [s for s in slots if any(math.dist(s["at"], k) <= 1.5 for k in keep)]
    slots = [s for s in slots if s not in kept]
    bad = [dict(s, expected_mm=min(exp, key=lambda e: abs(e - s["width_mm"]))) for s in slots
           if min(abs(e - s["width_mm"]) for e in exp) > tol + 1e-9]
    out = []
    m = {"expected_mm": exp, "tolerance_mm": tol, "found": len(slots), "skipped_as_kept": len(kept),
         "widths_mm": sorted({s["width_mm"] for s in slots})[:20]}
    lad_check = None
    if bad and job == "kerf-test" and exp_raw is None:
        # #26: a slot gauge measures a kerf nobody knows yet, so it is not tied to the --kerf given to check: an evenly
        # spaced ladder of notches that covers sheet − kerf + clearance (or, with no kerf, part of the plausible
        # 0–0.3 mm kerf range) passes, whatever kerf it was drawn for and however many steps it has
        lad = gauge_ladder([s["width_mm"] for s in slots], tol)
        if lad:
            m["ladder"] = lad
            lad_txt = f"{lad['notches']} notches {lad['from_mm']:g}–{lad['to_mm']:g} mm, step {lad['step_mm']:g}"
            lw, hw = lad["from_mm"] - tol - 1e-9, lad["to_mm"] + tol + 1e-9
            if params.get("kerf_mm") is not None:
                want = round(t - kerf + clearance, 3)
                ok = lw <= want <= hw
                need = f"{want:g} mm (sheet − kerf + clearance)"
            else:
                lo_k, hi_k = round(t + clearance - max(KERF_STEPS), 3), round(t + clearance, 3)
                ok = lw <= hi_k and hw >= lo_k
                need = f"part of {lo_k:g}–{hi_k:g} mm (sheet + clearance − a 0–{max(KERF_STEPS):g} mm kerf)"
            if ok:
                lad_check = Check("slot-width", "pass", f"Slot gauge: {lad_txt}, covering {need}.", metrics=m)
            else:
                lad_check = Check("slot-width", "fail", f"Slot gauge ({lad_txt}) does not cover {need}: the notch that "
                                  "fits this sheet is not on the gauge.", [], m)
    if lad_check is not None:
        out.append(lad_check)
    elif not slots:
        st = "fail" if job == "kerf-test" else "warn" if job == "tray" else "pass"
        lad = other_sheet_ladder() if job == "kerf-test" and exp_raw is None else None
        if lad:
            m["ladder"] = lad
            out.append(Check("slot-width", "warn", f"No slots for a {t:g} mm sheet; the notches are a slot gauge for another "
                             f"sheet ({lad['notches']} notches {lad['from_mm']:g}–{lad['to_mm']:g} mm, step {lad['step_mm']:g}): "
                             f"check it with --thickness ~{lad['to_mm']:g}.", metrics=m))
        else:
            out.append(Check("slot-width", st, f"No slot-like cut-outs ({lo:.1f}–{hi:.1f} mm wide) found.", metrics=m))
    elif bad:
        out.append(Check("slot-width", "fail", f"{len(bad)} of {len(slots)} slot(s) are not {', '.join(f'{e:g}' for e in exp)} mm "
                         f"± {tol} ({rule}): the tab will be loose or will not go in.", bad, m))
    else:
        out.append(Check("slot-width", "pass", f"All {len(slots)} slot(s) measure {', '.join(f'{e:g}' for e in exp)} mm ± {tol} ({rule}).", metrics=m))
    if cfg.get("fingers"):
        # one depth, or several (tabs kept as drawn: tongues at the new sheet, tabs at the drawn one)
        fexp_raw = params.get("expected_finger_depth_mm", t)
        fexps = fexp_raw if isinstance(fexp_raw, list) else [fexp_raw]
        fexp = fexps[0] if len(fexps) == 1 else fexps
        near = lambda d: min(fexps, key=lambda e: abs(e - d))
        fbad = [dict(f, expected_mm=near(f["depth_mm"])) for f in fingers if abs(f["depth_mm"] - near(f["depth_mm"])) > max(tol, 0.01) + 1e-9]
        ftxt = " or ".join(f"{e:g}" for e in fexps)
        fm = {"expected_depth_mm": fexp, "found": len(fingers), "depths_mm": sorted({f["depth_mm"] for f in fingers})[:20]}
        if fbad:
            out.append(Check("finger-depth", "warn", f"{len(fbad)} of {len(fingers)} finger/tab notches are not {ftxt} mm deep "
                             "(the sheet thickness): the joint will stand proud or sit short.", fbad, fm))
        else:
            out.append(Check("finger-depth", "pass", f"{len(fingers)} finger/tab notches, all {ftxt} mm deep." if fingers
                             else "No finger notches found.", metrics=fm))
    return out


def check_hang(parts) -> Check:
    cands = []
    for p in parts:
        for h in p.holes:
            g = h.poly
            circ = 4 * math.pi * g.area / g.length ** 2
            d = 2 * math.sqrt(g.area / math.pi)
            if circ > 0.9 and 2.5 <= d <= 7:
                cands.append((g.bounds[1], d, h, p))
    if not cands:
        return Check("hanging-hole", "fail", "No round hanging hole 3.5–5 mm found.")
    _, d, h, p = min(cands, key=lambda c: c[0])
    wall = h.poly.exterior.distance(p.outline.poly.exterior)
    ok = 3.5 <= d <= 5.0 and wall >= 3.0
    c = h.poly.centroid
    return Check("hanging-hole", "pass" if ok else "fail",
                 f"Hanging hole {d:.2f} mm (want 3.5–5), ring {wall:.2f} mm (want ≥ 3).",
                 [] if ok else [{"element": h.element, "at": xy((c.x, c.y)), "dia_mm": r3(d), "ring_mm": r3(wall)}])
