import pytest

from conftest import EXAMPLES, svg

from kerfkit import check_file, fix_svg


def step(r, sid):
    return next(s for s in r.steps if s.id == sid)


def test_messy_panel_fixed(tmp_path):
    r = fix_svg(EXAMPLES / "messy-panel.svg")
    out = tmp_path / "fixed.svg"
    out.write_text(r.svg)
    assert step(r, "dedupe").changed == 1
    assert step(r, "gaps").changed >= 1
    assert step(r, "degenerate").changed >= 1
    assert 'width="100mm"' in r.svg
    rep = check_file(out)
    st = {c["id"]: c["status"] for c in rep["checks"]}
    assert st["units"] == "pass"
    assert st["no-duplicates"] == "pass"
    assert st["closed-paths"] == "pass"
    assert st["layers"] == "pass"


def test_fill_only_becomes_cut(write):
    p = write("fill.svg", svg('<path fill="#336699" d="M10,10 H40 V40 H10 Z"/>'))
    r = fix_svg(p)
    assert step(r, "fills").changed == 1
    assert 'stroke="#ff0000"' in r.svg and "M10,10" in r.svg


def test_colour_map_override(write):
    p = write("c.svg", svg('<path fill="none" stroke="#00ff00" d="M0,0 H100 V60 H0 Z"/>'
                           '<path fill="none" stroke="#ff0000" d="M10,10 H20 V20 H10 Z"/>'))
    r = fix_svg(p)
    assert any(s["key"] == "stroke:#00ff00" and s["layer"] == "keep" for s in r.styles)
    r2 = fix_svg(p, colour_map={"stroke:#00ff00": "cut"})
    assert r2.summary["cut_paths"] == 2


def test_gap_too_wide_left_open(write):
    p = write("g.svg", svg('<path fill="none" stroke="#ff0000" d="M0,0 H100 V60 H0 V2"/>'))
    r = fix_svg(p, gap_max=0.2)
    assert step(r, "gaps").changed == 0
    assert r.warnings
    r2 = fix_svg(p, gap_max=3)
    assert step(r2, "gaps").changed == 1


def test_kerf_offset_grows_outline(tmp_path, write):
    p = write("k.svg", svg('<path fill="none" stroke="#ff0000" d="M10,10 H50 V50 H10 Z"/>'
                           '<path fill="none" stroke="#ff0000" d="M20,20 H30 V30 H20 Z"/>'))
    r = fix_svg(p, kerf=0.2)
    out = tmp_path / "o.svg"
    out.write_text(r.svg)
    from kerfkit.model import load
    from shapely.geometry import Polygon
    polys = sorted((Polygon(s.pts) for e in load(out).elements for s in e.subs), key=lambda q: -q.area)
    w0 = polys[0].bounds[2] - polys[0].bounds[0]
    w1 = polys[1].bounds[2] - polys[1].bounds[0]
    assert abs(w0 - 40.2) < 0.02 and abs(w1 - 9.8) < 0.02


@pytest.mark.parametrize("cx,r,dpi", [(141.73, 15.5, 72), (100.123, 1, 72), (50, 80, 96)])
def test_circle_stays_clean_after_rounding(write, cx, r, dpi):
    # Rounding a circle's half-arc end points and radius separately used to leave the radius a
    # hair longer than half the chord, so the two large arcs overlapped and check reported a loop.
    body = (f'<circle cx="{cx}" cy="140.86" r="{r}" fill="none" stroke="#ff0000" stroke-width="1"/>'
            '<rect x="1" y="1" width="281" height="281" fill="none" stroke="#ff0000"/>')
    p = write("circle.svg", svg(body, w="283.46", h="283.46", vb="0 0 283.46 283.46"))
    out = write("fixed.svg", fix_svg(p, dpi=dpi).svg)
    st = {c["id"]: c["status"] for c in check_file(out)["checks"]}
    assert st["self-intersection"] == "pass"
    assert st["closed-paths"] == "pass"


def _dxf(tmp_path, layers):
    ezdxf = __import__("pytest").importorskip("ezdxf")
    d = ezdxf.new()
    d.header["$INSUNITS"] = 4
    msp = d.modelspace()
    for layer, pts in layers:
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
    f = tmp_path / "part.dxf"
    d.saveas(f)
    return str(f)


def test_fix_reads_dxf_through_the_check_loader(tmp_path):
    # issue #11: `kerfkit fix` on a DXF used to end in an XML ParseError
    from kerfkit import check_file
    f = _dxf(tmp_path, [("CUT", [(0, 0), (100, 0), (100, 60), (0, 60)]),
                        ("ENGRAVE", [(10, 10), (30, 10), (30, 20), (10, 20)])])
    r = fix_svg(f)
    assert abs(r.size_mm[0] - 100) < 0.01 and abs(r.size_mm[1] - 60) < 0.01
    assert {s["key"]: s["layer"] for s in r.styles} == {"layer:CUT": "cut", "layer:ENGRAVE": "engrave"}
    assert r.summary["cut_paths"] == 1 and r.summary["engrave_paths"] == 1
    out = tmp_path / "fixed.svg"
    out.write_text(r.svg)
    rep = check_file(str(out))
    assert rep["fails"] == 0, rep


def test_fix_dxf_unknown_layers_are_the_cut_unless_a_cut_layer_exists(tmp_path):
    r = fix_svg(_dxf(tmp_path, [("0", [(0, 0), (50, 0), (50, 50), (0, 50)])]))
    assert r.styles[0]["layer"] == "cut"
    r2 = fix_svg(_dxf(tmp_path, [("CUT", [(0, 0), (50, 0), (50, 50), (0, 50)]),
                                 ("NOTES", [(5, 5), (8, 5), (8, 8), (5, 8)])]))
    assert {s["key"]: s["layer"] for s in r2.styles} == {"layer:CUT": "cut", "layer:NOTES": "keep"}
    r3 = fix_svg(_dxf(tmp_path, [("0", [(0, 0), (50, 0), (50, 50), (0, 50)])]),
                 colour_map={"layer:0": "engrave"})
    assert r3.summary["engrave_paths"] == 1 and r3.summary["cut_paths"] == 0
