"""kerfkit MCP server (stdio, JSON-RPC 2.0, one message per line). No dependencies beyond kerfkit itself.

Run:  kerfkit-mcp            (or: python -m kerfkit.mcp_server)
Tools: check_laser_file, fix_laser_svg, slot_width, kerf_from_test, refit_slots, make_slot_gauge, make_test_sheet.
Files are read from and written to local paths; SVG text can be passed inline instead of a path.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback

from . import __version__, check_file, fix_svg, kerf as K, refit_slots, slot_gauge, test_sheet

PROTOCOL = "2025-06-18"
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")

_FILE = {
    "path": {"type": "string", "description": "Path to a local .svg or .dxf file on this machine. Give either path "
                                              "or svg."},
    "svg": {"type": "string", "description": "The SVG document as text, used instead of path (SVG only, not DXF)."},
}
_OUT = {"output_path": {"type": "string", "description": "Local path to write the resulting SVG to. If omitted, the "
                                                         "SVG text is returned as a second text block in the result."}}
_NUM = lambda d: {"type": "number", "description": d}  # noqa: E731
_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WRITES = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

TOOLS = [
    {"name": "check_laser_file",
     "title": "Check a laser cutting file",
     "description": "Check an SVG or DXF laser cutting file before it goes to the laser. Read-only: the file is not "
                    "changed. Runs these checks: units and real size, colour-to-layer mapping (cut/score/engrave), "
                    "live text, open paths, double or overlapping cut lines, tiny stray paths and zero-length "
                    "segments, self-intersections, minimum feature/bridge width, minimum hole, loose islands, bed fit "
                    "and (when thickness_mm is given) slot widths against thickness and kerf. All lengths are in mm. "
                    "Returns JSON: pass (true when nothing failed), fails, warns, summary (parts, layout_mm, "
                    "cut_length_mm) and checks, a list of {id, status pass/warn/fail/skip, message, items with "
                    "locations in mm from the top-left corner}. Use this first on any file; use fix_laser_svg "
                    "afterwards to repair what it reports, and refit_slots when only the slot widths are wrong.",
     "annotations": {"title": "Check a laser cutting file", **_RO},
     "inputSchema": {"type": "object", "properties": {
         **_FILE,
         "profile": {"type": "string", "description": "What the file is, which sets the rules: generic (default), "
                                                      "strict, box, tray, kerf-test, ornament, name, silhouette, "
                                                      "engrave, layered, refit, popup-card (open cuts that run from "
                                                      "fold line to fold line are hinges). A slot gauge is always "
                                                      "checked as kerf-test."},
         "thickness_mm": _NUM("Measured sheet thickness in mm. Turns on the slot-width check."),
         "kerf_mm": _NUM("Laser kerf in mm (the full width of material the beam removes, typically 0.05-0.3)."),
         "clearance_mm": _NUM("Wanted joint play in mm; 0 = press fit (default)."),
         "min_bridge_mm": _NUM("Narrowest feature or bridge allowed, in mm (default 1.2)."),
         "min_hole_mm": _NUM("Narrowest cut-out allowed, in mm (default 1.0)."),
         "bed_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                    "description": "Laser bed size [width, height] in mm, for the bed-fit check."},
     }}},
    {"name": "fix_laser_svg",
     "title": "Repair an SVG for laser cutting",
     "description": "Apply the safe automatic repairs to an SVG and produce a clean millimetre SVG: real size in mm, "
                    "zero-length segments removed, colours mapped to cut (red hairline) / score (blue) / engrave "
                    "(black fill), fill-only shapes turned into cut outlines when unambiguous, double cuts merged, "
                    "open ends closed up to gap_max_mm. Optional kerf compensation. It never changes bridges, holes "
                    "or slot widths. The input file is left as it is: the result goes to output_path or is "
                    "returned as text. Returns JSON (steps taken, warnings for what is left, styles found, size_mm, "
                    "summary) plus the SVG. Reads SVG, or DXF by path (needs ezdxf; DXF layer names become the style "
                    "keys, curves become fine polylines). Run check_laser_file "
                    "on the result to confirm; to change slot widths use refit_slots instead.",
     "annotations": {"title": "Repair an SVG for laser cutting", **_WRITES},
     "inputSchema": {"type": "object", "properties": {
         **_FILE, **_OUT,
         "gap_max_mm": _NUM("Close open path ends that are at most this far apart, in mm (default 0.2)."),
         "kerf_mm": _NUM("Kerf in mm. If > 0, cut outlines are offset by kerf/2 (outlines out, holes in) so parts "
                         "come out at drawn size. Default 0 = no compensation."),
         "colour_map": {"type": "object", "additionalProperties": {"type": "string"},
                        "description": "Override the layer guess per style key, e.g. {\"stroke:#e8251b\": \"cut\"}. "
                                       "Layers: cut, score, engrave, remove, keep. Style keys are listed in a "
                                       "previous result's styles."},
     }}},
    {"name": "slot_width",
     "title": "Slot width for a sheet and kerf",
     "description": "Calculate the slot width to draw so a sheet of a given thickness fits once cut: thickness + "
                    "clearance - kerf, in mm. Pure calculation, no files. Optionally judges a slot width already in "
                    "a design (drawn_mm: tight / ok / loose, with the width it cuts at and the width to redraw at) "
                    "and sizes a round hole for a dowel or pin. Returns JSON {draw_slot_mm, as_drawn?, "
                    "draw_hole_for_dowel_mm?}. Use this for one number; use refit_slots to change every slot in an "
                    "SVG, and kerf_from_test if the kerf is not known yet.",
     "annotations": {"title": "Slot width for a sheet and kerf", **_RO},
     "inputSchema": {"type": "object", "required": ["thickness_mm"], "properties": {
         "thickness_mm": _NUM("Measured sheet thickness in mm (measure with calipers; nominal 3 mm ply is often "
                              "2.7-3.2)."),
         "kerf_mm": _NUM("Kerf in mm (default 0)."),
         "clearance_mm": _NUM("Wanted play in mm; 0 = press fit (default)."),
         "drawn_mm": _NUM("A slot width already in the file, in mm, to judge."),
         "dowel_mm": _NUM("Dowel or pin diameter in mm, to size a hole for.")}}},
    {"name": "kerf_from_test",
     "title": "Kerf from a measured test cut",
     "description": "Work out the laser kerf in mm from caliper measurements of a test cut. Pure calculation, no "
                    "files. Methods and what a and b mean (all mm): square = a hole and the square that dropped "
                    "out of it (a = hole width, b = square width); part = an outside part (a = drawn, b = "
                    "measured); hole = a hole (a = drawn, b = measured); comb = a strip cut into pieces (a = drawn "
                    "total, b = measured total of the pieces pushed together, cuts = number of cuts); gauge = a slot "
                    "gauge from make_slot_gauge or make_test_sheet (a = kerf the gauge was drawn for, b = offset of "
                    "the notch that holds the key snugly). Returns JSON {kerf_mm}. Feed the result to slot_width, "
                    "refit_slots or fix_laser_svg.",
     "annotations": {"title": "Kerf from a measured test cut", **_RO},
     "inputSchema": {"type": "object", "required": ["method", "a", "b"], "properties": {
         "method": {"type": "string", "enum": ["square", "part", "hole", "comb", "gauge"],
                    "description": "Which test was cut: square, part, hole, comb or gauge (see the tool description "
                                   "for what a and b are)."},
         "a": _NUM("First measurement in mm (its meaning depends on method)."),
         "b": _NUM("Second measurement in mm (its meaning depends on method)."),
         "cuts": {"type": "integer", "minimum": 1, "description": "Comb method only: number of cuts in the strip."}}}},
    {"name": "refit_slots",
     "title": "Refit slots to a real sheet",
     "description": "Redraw the closed rectangular slots of an SVG for a real sheet thickness and kerf, e.g. a "
                    "design drawn for 3 mm that will be cut from 2.8 mm plywood. Each slot keeps its centre, angle "
                    "and length; only its width changes, to thickness + clearance - kerf. Edge notches, tabs and "
                    "finger joints are left as drawn. The input file is left as it is: the result goes to "
                    "output_path or is returned as text. Returns JSON (target_mm, design_thickness_mm and whether it "
                    "was guessed, number of slots changed, each change) plus the SVG. For a single number use "
                    "slot_width; for general repairs use fix_laser_svg.",
     "annotations": {"title": "Refit slots to a real sheet", **_WRITES},
     "inputSchema": {"type": "object", "required": ["thickness_mm"], "properties": {
         **_FILE, **_OUT,
         "thickness_mm": _NUM("Real sheet thickness in mm, as measured."),
         "kerf_mm": _NUM("Kerf in mm (default 0)."),
         "clearance_mm": _NUM("Wanted play in mm; 0 = press fit (default)."),
         "design_thickness_mm": _NUM("Thickness in mm the file was drawn for; guessed from the slots if omitted.")}}},
    {"name": "make_slot_gauge",
     "title": "Make a slot gauge",
     "description": "Generate a slot gauge SVG for finding the right kerf on a sheet: a strip with five notches "
                    "drawn at thickness - kerf + (-0.10, -0.05, 0, +0.05, +0.10) mm, each engraved with the kerf to "
                    "use if it is the snug one, plus a key cut from the same sheet. Returns JSON {notches: "
                    "[{offset_mm, drawn_mm, kerf_if_snug_mm}]} plus the SVG (or writes it to output_path). After "
                    "cutting, read the snug notch and pass it to kerf_from_test with method gauge. Use "
                    "make_test_sheet instead to get the gauge and a kerf square on one sheet.",
     "annotations": {"title": "Make a slot gauge", **_WRITES},
     "inputSchema": {"type": "object", "required": ["thickness_mm"], "properties": {
         **_OUT,
         "thickness_mm": _NUM("Measured sheet thickness in mm."),
         "kerf_mm": _NUM("Kerf guess in mm to centre the gauge on (default 0.15).")}}},
    {"name": "make_test_sheet",
     "title": "Make a kerf test sheet",
     "description": "Generate a small kerf test sheet SVG (about 115 x 47 mm): the slot gauge and key from "
                    "make_slot_gauge plus a 20 mm square cut from a square hole. Cut it once, then measure: the "
                    "square method of kerf_from_test (hole and square) or its gauge method (snug notch) gives the "
                    "kerf. Returns JSON {size_mm, gauge notches, kerf_square instructions} plus the SVG (or writes "
                    "it to output_path). Use this when starting with a new material or machine; use make_slot_gauge "
                    "when only the gauge is wanted.",
     "annotations": {"title": "Make a kerf test sheet", **_WRITES},
     "inputSchema": {"type": "object", "required": ["thickness_mm"], "properties": {
         **_OUT,
         "thickness_mm": _NUM("Measured sheet thickness in mm."),
         "kerf_mm": _NUM("Kerf guess in mm to draw the gauge for (default 0.15).")}}},
]

def _src(args):
    if args.get("path"):
        return os.path.expanduser(args["path"]), None
    if args.get("svg"):
        fd, tmp = tempfile.mkstemp(suffix=".svg")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(args["svg"])
        return tmp, tmp
    raise ValueError("give either path or svg")


def _emit_svg(args, svg, extra):
    out = args.get("output_path")
    if out:
        out = os.path.expanduser(out)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(svg)
        extra["output_path"] = out
        return [{"type": "text", "text": json.dumps(extra, indent=1)}]
    return [{"type": "text", "text": json.dumps(extra, indent=1)}, {"type": "text", "text": svg}]


def call_tool(name, args):
    if name == "check_laser_file":
        path, tmp = _src(args)
        try:
            params = {k: args[k] for k in ("profile", "thickness_mm", "kerf_mm", "clearance_mm", "min_bridge_mm",
                                           "min_hole_mm", "bed_mm") if args.get(k) is not None}
            rep = check_file(path, **params)
        finally:
            if tmp:
                os.unlink(tmp)
        if tmp:
            rep["file"] = "(inline svg)"
        return [{"type": "text", "text": json.dumps(rep, indent=1)}]
    if name == "fix_laser_svg":
        path, tmp = _src(args)
        try:
            r = fix_svg(path, gap_max=args.get("gap_max_mm", 0.2), kerf=args.get("kerf_mm", 0.0) or 0.0,
                        colour_map=args.get("colour_map"))
        finally:
            if tmp:
                os.unlink(tmp)
        return _emit_svg(args, r.svg, r.as_dict())
    if name == "slot_width":
        t, k, c = args["thickness_mm"], args.get("kerf_mm", 0.0) or 0.0, args.get("clearance_mm", 0.0) or 0.0
        res = {"draw_slot_mm": K.slot_width(t, k, c)}
        if args.get("drawn_mm") is not None:
            res["as_drawn"] = K.slot_verdict(args["drawn_mm"], t, k, c).as_dict()
        if args.get("dowel_mm"):
            res["draw_hole_for_dowel_mm"] = K.hole_diameter(args["dowel_mm"], k, c)
        return [{"type": "text", "text": json.dumps(res)}]
    if name == "kerf_from_test":
        m, a, b = args["method"], args["a"], args["b"]
        fn = {"square": K.kerf_from_square, "part": K.kerf_from_part, "hole": K.kerf_from_hole, "gauge": K.kerf_from_gauge}
        k = K.kerf_from_comb(a, b, int(args.get("cuts", 1))) if m == "comb" else fn[m](a, b)
        return [{"type": "text", "text": json.dumps({"kerf_mm": k})}]
    if name == "refit_slots":
        path, tmp = _src(args)
        try:
            svg, rep = refit_slots(path, args["thickness_mm"], args.get("kerf_mm", 0.0) or 0.0,
                                   args.get("clearance_mm", 0.0) or 0.0, args.get("design_thickness_mm"))
        finally:
            if tmp:
                os.unlink(tmp)
        return _emit_svg(args, svg, rep)
    if name == "make_slot_gauge":
        svg, rows = slot_gauge(args["thickness_mm"], args.get("kerf_mm", 0.15))
        return _emit_svg(args, svg, {"notches": rows})
    if name == "make_test_sheet":
        svg, info = test_sheet(args["thickness_mm"], args.get("kerf_mm", 0.15))
        return _emit_svg(args, svg, info)
    raise KeyError(name)


def handle(msg):
    """One JSON-RPC message in, one response dict out (None for notifications)."""
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None  # notification (initialized, cancelled, ...)
    if method == "initialize":
        want = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want if want in SUPPORTED else PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "kerfkit", "version": __version__},
            "instructions": "kerfkit checks, fixes and fits laser cutting files. Check a file with check_laser_file "
                            "before cutting; fix_laser_svg repairs what is safe to repair automatically. Results are "
                            "geometry checks, not a test cut: suggest a small test cut (make_test_sheet)."}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        if name not in {t["name"] for t in TOOLS}:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
        try:
            content = call_tool(name, params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": content, "isError": False}}
        except Exception as exc:  # tool errors are results, not protocol errors
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                                                            "isError": True}}
    if method in ("resources/list", "prompts/list"):
        key = method.split("/")[0]
        return {"jsonrpc": "2.0", "id": mid, "result": {key: []}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            try:
                out = handle(msg)
            except Exception:  # pragma: no cover
                traceback.print_exc(file=sys.stderr)
                out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": "internal error"}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
