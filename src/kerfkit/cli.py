"""kerfkit command line.

    kerfkit check FILE [--profile box] [--thickness 3 --kerf 0.15] [--bed 400x300] [--json]
    kerfkit fix FILE -o OUT.svg [--gap-max 0.2] [--map 'stroke:#e8251b=cut'] [--kerf 0.15] [--json]
    kerfkit slot --thickness 3 --kerf 0.15 [--clearance 0.05] [--drawn 2.9]
    kerfkit kerf part|hole|square|comb|gauge ...
    kerfkit refit FILE -o OUT.svg --thickness 3.2 --kerf 0.15 [--design-thickness 3]
    kerfkit gauge -o gauge.svg --thickness 3 [--kerf 0.15]
    kerfkit testsheet -o test.svg --thickness 3 [--kerf 0.15]
"""
from __future__ import annotations

import argparse
import json
import sys

from . import __version__, check_file, fix_svg, kerf as K, refit_slots, slot_gauge, test_sheet

ICON = {"pass": "ok  ", "warn": "WARN", "fail": "FAIL", "skip": "skip"}


def _size(s):
    try:
        w, h = s.lower().replace("×", "x").split("x")
        return [float(w), float(h)]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use WxH in mm, e.g. 400x300") from exc


def _print_report(rep, verbose):
    print(f"{rep['file']}  [{rep['profile']}]" + (f"  ({rep['profile_note']})" if rep.get("profile_note") else ""))
    for c in rep["checks"]:
        print(f"  {ICON.get(c['status'], c['status'])}  {c['id']:<18} {c['message']}")
        if verbose or c["status"] == "fail":
            for it in c.get("items", [])[:5]:
                at = it.get("at")
                extra = ", ".join(f"{k}={v}" for k, v in it.items() if k not in ("at", "element", "elements") and v is not None)
                print(f"        - {it.get('element', it.get('elements', ''))}" + (f" at {at} mm" if at else "") + (f"  {extra}" if extra else ""))
            if c.get("more_items"):
                print(f"        ... and {c['more_items']} more")
    s = rep["summary"]
    verdict = "PASS" if rep["pass"] else "FAIL"
    print(f"{verdict}: {rep['fails']} fail, {rep['warns']} warn · {s['parts']} part(s), layout {s['layout_mm']} mm, "
          f"cut length {round((s['cut_length_mm'] or 0) / 1000, 2)} m")


def cmd_check(a):
    params = {"profile": a.profile, "min_bridge_mm": a.min_feature, "min_hole_mm": a.min_hole,
              "auto_gauge": not a.no_auto_gauge}
    for k, v in (("thickness_mm", a.thickness), ("kerf_mm", a.kerf), ("clearance_mm", a.clearance),
                 ("bed_mm", a.bed), ("expected_size_mm", a.size), ("expected_slot_mm", a.slot)):
        if v is not None:
            params[k] = v
    if a.strict:
        params["strict"] = True
    params = {k: v for k, v in params.items() if v is not None}
    code = 0
    out = []
    for f in a.files:
        rep = check_file(f, **params)
        out.append(rep)
        code = code or (0 if rep["pass"] else 1)
        if not a.json:
            _print_report(rep, a.verbose)
    if a.json:
        print(json.dumps(out[0] if len(out) == 1 else out, indent=2))
    return code


def cmd_fix(a):
    cmap = {}
    for m in a.map or []:
        k, _, v = m.rpartition("=")
        cmap[k] = v
    r = fix_svg(a.file, dpi=a.dpi, gap_max=a.gap_max, colour_map=cmap or None, kerf=a.kerf,
                dedupe=not a.no_dedupe, gaps=not a.no_gaps, colours=not a.no_colours)
    with open(a.output, "w", encoding="utf-8") as fh:
        fh.write(r.svg)
    if a.json:
        print(json.dumps(r.as_dict(), indent=2))
        return 0
    print(f"{a.file} -> {a.output}  ({r.size_mm[0]:.1f} x {r.size_mm[1]:.1f} mm)")
    for s in r.steps:
        mark = "fixed" if s.applied and s.changed else "  -  "
        print(f"  {mark}  {s.label}: {s.before}" + (f" -> {s.after}" if s.after and s.changed else ""))
        if s.note and s.changed:
            print(f"         {s.note}")
    for w in r.warnings:
        print(f"  note   {w['text']}" + (f" at {w['at']}" if w.get("at") else ""))
    print("  colours: " + "; ".join(f"{st['key']} -> {st['layer']} ({st['count']})" for st in r.styles))
    print("Run `kerfkit check` on the output: thin bridges, small holes and slot widths are reported, never changed.")
    return 0


def cmd_slot(a):
    w = K.slot_width(a.thickness, a.kerf, a.clearance)
    res = {"draw_slot_mm": w, "thickness_mm": a.thickness, "kerf_mm": a.kerf, "clearance_mm": a.clearance,
           "draw_hole_for_dowel_mm": None}
    if a.dowel:
        res["draw_hole_for_dowel_mm"] = K.hole_diameter(a.dowel, a.kerf, a.clearance)
    if a.drawn is not None:
        res["as_drawn"] = K.slot_verdict(a.drawn, a.thickness, a.kerf, a.clearance).as_dict()
    if a.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Draw slots {w:.3f} mm wide  (sheet {a.thickness:g} + clearance {a.clearance:g} - kerf {a.kerf:g}).")
    if a.dowel:
        print(f"Draw holes for a {a.dowel:g} mm dowel at {res['draw_hole_for_dowel_mm']:.3f} mm.")
    if a.drawn is not None:
        print(res["as_drawn"]["message"])
    return 0


def cmd_kerf(a):
    fn = {"part": K.kerf_from_part, "hole": K.kerf_from_hole, "square": K.kerf_from_square}
    if a.method in fn:
        k = fn[a.method](a.a, a.b)
    elif a.method == "comb":
        k = K.kerf_from_comb(a.a, a.b, int(a.cuts))
    else:
        k = K.kerf_from_gauge(a.a, a.b)
    print(json.dumps({"kerf_mm": k}) if a.json else f"kerf = {k:.3f} mm")
    return 0


def cmd_refit(a):
    svg, rep = refit_slots(a.file, a.thickness, a.kerf, a.clearance, a.design_thickness)
    with open(a.output, "w", encoding="utf-8") as fh:
        fh.write(svg)
    if a.json:
        print(json.dumps(rep, indent=2))
        return 0
    dt = rep["design_thickness_mm"]
    print(f"{a.file} -> {a.output}")
    print(f"  {rep['slots']} closed slot(s) found" + (f" (drawn for about {dt:g} mm{', guessed' if rep['design_thickness_guessed'] else ''})" if dt else ""))
    for c in rep["changes"][:10]:
        print(f"    at {c['at']} mm: {c['before_mm']:.3f} -> {c['after_mm']:.3f} mm (as drawn: {c['as_drawn']})")
    print(f"  {rep['note']}")
    return 0


def _svg_only(path):
    """gauge/testsheet draw SVG; a .dxf name used to get SVG text that `check` then refused as "not a DXF file" (#29)."""
    if str(path).lower().endswith(".dxf"):
        print(f"kerfkit: {path}: this command writes SVG only; give a .svg name (convert it to DXF in your CAD app).",
              file=sys.stderr)
        return False
    return True


def cmd_gauge(a):
    if not _svg_only(a.output):
        return 2
    svg, rows = slot_gauge(a.thickness, a.kerf)
    with open(a.output, "w", encoding="utf-8") as fh:
        fh.write(svg)
    if a.json:
        print(json.dumps(rows, indent=2))
        return 0
    print(f"Slot gauge for a {a.thickness:g} mm sheet, drawn for kerf {a.kerf:g} mm -> {a.output}")
    for r in rows:
        print(f"  notch {r['drawn_mm']:.3f} mm: if it is the snug one, use kerf {r['kerf_if_snug_mm']:.3f}")
    return 0


def cmd_testsheet(a):
    if not _svg_only(a.output):
        return 2
    svg, info = test_sheet(a.thickness, a.kerf, tuple(a.sheet))
    with open(a.output, "w", encoding="utf-8") as fh:
        fh.write(svg)
    if a.json:
        print(json.dumps(info, indent=2))
        return 0
    print(f"Test sheet {info['size_mm'][0]:g} x {info['size_mm'][1]:g} mm -> {a.output}")
    print("  1. Slot gauge: push the key into each notch; the number over the snug one is your kerf.")
    print("  2. Kerf square: measure the 20 mm hole and the square that drops out, then")
    print("     kerfkit kerf square HOLE SQUARE")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["pilot"]:  # machine setup lives in its own parser (kerfkit.pilot.cli), opt-in extra
        from .pilot.cli import main as pilot_main
        return pilot_main(argv[1:])
    p = argparse.ArgumentParser(prog="kerfkit", description="Check, fix and fit laser cutting files (SVG/DXF).")
    p.add_argument("--version", action="version", version=f"kerfkit {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="check SVG/DXF files before cutting")
    c.add_argument("files", nargs="+")
    c.add_argument("--profile", default="generic", help="generic, strict, box, tray, kerf-test, ornament, name, "
                   "silhouette, engrave, layered, refit, popup-card. Slot gauges (slot-gauge/test-gauge/kerf-gauge anywhere in "
                   "the name as a word, or made by `kerfkit gauge`/`testsheet`) are checked as kerf-test whatever the profile")
    c.add_argument("--no-auto-gauge", action="store_true",
                   help="check slot gauges with --profile too, instead of kerf-test")
    c.add_argument("--thickness", type=float, help="sheet thickness mm (enables the slot-width check)")
    c.add_argument("--kerf", type=float)
    c.add_argument("--clearance", type=float)
    c.add_argument("--slot", type=float, help="expected drawn slot width mm (instead of thickness - kerf)")
    c.add_argument("--min-feature", type=float, help="minimum bridge / feature width mm (default 1.2)")
    c.add_argument("--min-hole", type=float, help="minimum cut-out width mm (default 1.0)")
    c.add_argument("--bed", type=_size, help="bed size WxH mm, e.g. 400x300")
    c.add_argument("--size", type=_size, help="expected document size WxH mm")
    c.add_argument("--strict", action="store_true", help="require red cut / blue score / black engrave colours")
    c.add_argument("--json", action="store_true")
    c.add_argument("-v", "--verbose", action="store_true")
    c.set_defaults(fn=cmd_check)

    f = sub.add_parser("fix", help="apply safe automatic repairs and write a clean mm SVG")
    f.add_argument("file")
    f.add_argument("-o", "--output", required=True)
    f.add_argument("--gap-max", type=float, default=0.2, help="close open ends up to this gap mm (default 0.2)")
    f.add_argument("--dpi", default="auto", help="auto (96) or 72 for pixel files from old Illustrator")
    f.add_argument("--map", action="append", help="colour mapping, e.g. 'stroke:#e8251b=cut' or 'fill:#333333=engrave'")
    f.add_argument("--kerf", type=float, default=0.0, help="also offset cut outlines by kerf/2 (default off)")
    f.add_argument("--no-dedupe", action="store_true")
    f.add_argument("--no-gaps", action="store_true")
    f.add_argument("--no-colours", action="store_true")
    f.add_argument("--json", action="store_true")
    f.set_defaults(fn=cmd_fix)

    s = sub.add_parser("slot", help="slot width to draw for a sheet and kerf")
    s.add_argument("--thickness", type=float, required=True)
    s.add_argument("--kerf", type=float, default=0.0)
    s.add_argument("--clearance", type=float, default=0.0)
    s.add_argument("--drawn", type=float, help="judge a slot already drawn this wide")
    s.add_argument("--dowel", type=float, help="also: hole to draw for a dowel / pin of this diameter")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_slot)

    k = sub.add_parser("kerf", help="work out your kerf from a test cut")
    k.add_argument("method", choices=["part", "hole", "square", "comb", "gauge"],
                   help="part DRAWN MEASURED | hole DRAWN MEASURED | square HOLE SQUARE | "
                        "comb DRAWN_TOTAL MEASURED_TOTAL --cuts N | gauge DRAWN_KERF SNUG_OFFSET")
    k.add_argument("a", type=float)
    k.add_argument("b", type=float)
    k.add_argument("--cuts", type=int, default=1)
    k.add_argument("--json", action="store_true")
    k.set_defaults(fn=cmd_kerf)

    r = sub.add_parser("refit", help="refit closed slots to your sheet thickness and kerf")
    r.add_argument("file")
    r.add_argument("-o", "--output", required=True)
    r.add_argument("--thickness", type=float, required=True)
    r.add_argument("--kerf", type=float, default=0.0)
    r.add_argument("--clearance", type=float, default=0.0)
    r.add_argument("--design-thickness", type=float, help="the sheet the file was drawn for (guessed if omitted)")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_refit)

    g = sub.add_parser("gauge", help="generate a slot gauge + key")
    g.add_argument("-o", "--output", required=True)
    g.add_argument("--thickness", type=float, required=True)
    g.add_argument("--kerf", type=float, default=0.15)
    g.add_argument("--json", action="store_true")
    g.set_defaults(fn=cmd_gauge)

    t = sub.add_parser("testsheet", help="generate a small test sheet: slot gauge, key and kerf square")
    t.add_argument("-o", "--output", required=True)
    t.add_argument("--thickness", type=float, required=True)
    t.add_argument("--kerf", type=float, default=0.15)
    t.add_argument("--sheet", type=_size, default=[150.0, 60.0])
    t.add_argument("--json", action="store_true")
    t.set_defaults(fn=cmd_testsheet)

    sub.add_parser("pilot", help="laser machine setup, read-only by default (beta; pip install 'kerfkit[pilot]'). "
                                 "See 'kerfkit pilot --help'")

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (ValueError, OSError, RuntimeError) as exc:  # bad input, missing file, missing optional extra: one line
        print(f"kerfkit: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
