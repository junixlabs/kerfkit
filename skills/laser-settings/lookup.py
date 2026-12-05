#!/usr/bin/env python3
"""Look up published starting settings in settings-db.json (next to this file). Standard library only.

  python3 lookup.py --class diode-10w --material wood-ply --thickness 3 --operation cut
  python3 lookup.py --model "Falcon A1" --material basswood
  python3 lookup.py --list                      # classes, materials and how many rows each has
  python3 lookup.py ... --json                  # machine-readable

Rows for the exact model come first, then the rest of the class. Every row keeps its source URL and confidence.
The "spread" line is the lowest and highest value among the rows shown, not a recommendation: there is no
universal setting, so the result is always the start of a test grid, never the final answer.
"""
import argparse
import json
import sys
from pathlib import Path

DB = Path(__file__).with_name("settings-db.json")
CONF = {"high": 0, "medium": 1, "low": 2}


def load(path=DB):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _rng(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return [v, v]
    return list(v)


def _fmt(v, unit=""):
    r = _rng(v)
    if r is None:
        return "-"
    a, b = r
    s = f"{a:g}" if a == b else f"{a:g}-{b:g}"
    return s + unit


def _tol(th):
    return 0.5 if th < 1.2 else 0.3  # card and paper: thickness matters less than for plywood


def find(db, cls=None, material=None, thickness=None, operation=None, model=None):
    rows = []
    for r in db["rows"]:
        if cls and r["machine_class"] != cls:
            continue
        if material and material not in (r["material"], r.get("material_family")):
            continue
        if operation and r["operation"] != operation:
            continue
        if thickness is not None and r.get("thickness_mm") is not None and abs(float(r["thickness_mm"]) - thickness) > _tol(thickness):
            continue
        rows.append(r)
    if model:
        m = model.lower()
        rows.sort(key=lambda r: (m not in (r.get("machine_model") or "").lower(), CONF.get(r["confidence"], 3)))
    else:
        rows.sort(key=lambda r: CONF.get(r["confidence"], 3))
    return rows


def spread(rows, key):
    vals = [_rng(r.get(key)) for r in rows if r.get(key) is not None]
    if not vals:
        return None
    return [min(v[0] for v in vals), max(v[1] for v in vals)]


def gaps(db, cls, material, thickness, operation):
    out = []
    for g in db.get("gaps", []):
        if cls and g["machine_class"] != cls:
            continue
        if material and g["material"] not in (material, {"basswood": "wood-ply", "birch-ply": "wood-ply"}.get(material)):
            continue
        if operation and g["operation"] != operation:
            continue
        if thickness is not None and g.get("thickness_mm") is not None and abs(float(g["thickness_mm"]) - thickness) > _tol(thickness):
            continue
        out.append(g)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--class", dest="cls", help="diode-5w, diode-10w, diode-20w, co2-40w, co2-60w")
    ap.add_argument("--material", help="e.g. wood-ply (any plywood), basswood, birch-ply, mdf, cardstock, acrylic, leather, cork")
    ap.add_argument("--thickness", type=float, help="mm (matches within 0.3 mm; 0.5 mm below 1.2 mm)")
    ap.add_argument("--operation", choices=["cut", "score", "engrave"])
    ap.add_argument("--model", help="machine model text, ranks its own rows first")
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    db = load(a.db)
    if a.list:
        counts = {}
        for r in db["rows"]:
            counts.setdefault(r["machine_class"], {}).setdefault(r["material"], 0)
            counts[r["machine_class"]][r["material"]] += 1
        print(json.dumps(counts, indent=1) if a.json else "\n".join(
            f"{c}: " + ", ".join(f"{m} ({n})" for m, n in sorted(ms.items())) for c, ms in sorted(counts.items())))
        return 0
    rows = find(db, a.cls, a.material, a.thickness, a.operation, a.model)
    g = gaps(db, a.cls, a.material, a.thickness, a.operation)
    if a.json:
        print(json.dumps({"rows": rows, "spread": {k: spread(rows, k) for k in ("power_pct", "speed_mm_s", "passes")},
                          "gaps": g, "note": db.get("disclaimer")}, indent=1))
        return 0
    print(db.get("disclaimer", ""))
    if not rows:
        print("\nNo published value for this combination. Start from a wide test grid instead (see SKILL.md).")
    for r in rows:
        sp = _rng(r.get("speed_mm_s"))
        mm = r.get("speed_mm_min") or (None if sp is None else [round(sp[0] * 60), round(sp[1] * 60)])
        mmmin = "" if mm is None else f" ({_fmt(mm)} mm/min)"
        print(f"\n- {r.get('machine_model') or r['machine_class']} | {r['material']} {_fmt(r.get('thickness_mm'), ' mm')} "
              f"| {r['operation']}: power {_fmt(r.get('power_pct'), '%')}, speed {_fmt(r.get('speed_mm_s'), ' mm/s')}{mmmin}, "
              f"passes {_fmt(r.get('passes'))}, air {r.get('air_assist') or '-'}"
              + (f", {r['lpi']:g} lpi" if r.get("lpi") else "")
              + f"\n  [{r['confidence']}] {r['source_url']}" + (f"\n  note: {r['notes']}" if r.get("notes") else ""))
    if len(rows) > 1:
        print("\nSpread of the rows above (not a recommendation): power "
              f"{_fmt(spread(rows, 'power_pct'), '%')}, speed {_fmt(spread(rows, 'speed_mm_s'), ' mm/s')}, "
              f"passes {_fmt(spread(rows, 'passes'))}")
    for x in g:
        print(f"\nGap: no sourced value for {x['machine_class']} {x['material']} {_fmt(x.get('thickness_mm'), ' mm')} {x['operation']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
