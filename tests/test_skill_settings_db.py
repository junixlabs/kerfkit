"""The laser-settings skill's database: every row is sourced, ranges are sane, and lookup.py reads it."""
import importlib.util
import json
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "laser-settings"
DB = json.loads((SKILL / "settings-db.json").read_text(encoding="utf-8"))


def _lookup():
    spec = importlib.util.spec_from_file_location("lookup", SKILL / "lookup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_row_has_a_source_and_confidence():
    assert DB["rows"]
    for r in DB["rows"]:
        assert r["source_url"].startswith("http"), r["id"]
        assert r["confidence"] in ("high", "medium", "low"), r["id"]
        assert r.get("source_quote"), r["id"]


def test_ranges_are_ordered_and_in_bounds():
    for r in DB["rows"]:
        for key, lo, hi in (("power_pct", 0, 100), ("speed_mm_s", 0, 2000), ("passes", 1, 50)):
            v = r.get(key)
            if v is None:
                continue
            assert len(v) == 2 and v[0] <= v[1], (r["id"], key, v)
            assert lo <= v[0] and v[1] <= hi, (r["id"], key, v)


def test_mm_min_matches_mm_s():
    for r in DB["rows"]:
        if r.get("speed_mm_s"):
            assert [round(x * 60) for x in r["speed_mm_s"]] == r["speed_mm_min"], r["id"]


def test_lookup_filters_and_keeps_sources(capsys):
    lk = _lookup()
    rows = lk.find(DB, cls="diode-10w", operation="cut")
    assert rows and all(r["machine_class"] == "diode-10w" and r["operation"] == "cut" for r in rows)
    assert lk.main(["--class", "diode-10w", "--material", "wood-ply", "--thickness", "3", "--operation", "cut"]) == 0
    out = capsys.readouterr().out
    assert "http" in out and "starting points" in out.lower()


def test_no_gap_is_filled():
    for c in DB["cells"]:
        if c["cell"] is None:
            continue
        ids = set(c["cell"]["rows"])
        assert ids <= {r["id"] for r in DB["rows"]}
