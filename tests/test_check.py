from conftest import EXAMPLES, svg

from kerfkit import check_file

CUT = 'fill="none" stroke="#ff0000" stroke-width="0.01"'


def status(rep, cid):
    return next(c for c in rep["checks"] if c["id"] == cid)["status"]


def test_clean_file_passes(write):
    p = write("ok.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/><path {CUT} d="M20,10 H23 V40 H20 Z"/>'))
    rep = check_file(p, thickness_mm=3.0, kerf_mm=0.0)
    assert rep["pass"], rep
    assert status(rep, "slot-width") == "pass"
    assert rep["summary"]["parts"] == 1


def test_units_in_px_fail(write):
    p = write("px.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/>', w="377.95", h="226.77"))
    assert status(check_file(p), "units") == "fail"


def test_open_path_fails(write):
    p = write("open.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 V1"/>'))
    rep = check_file(p)
    assert status(rep, "closed-paths") == "fail"
    assert not rep["pass"]


def test_double_line_fails(write):
    p = write("dup.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/><path {CUT} d="M10,0 H90"/>'))
    assert status(check_file(p), "no-duplicates") == "fail"


def test_stray_and_zero_segments(write):
    p = write("tiny.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/><path {CUT} d="M5,5 L5.2,5"/>'
                              f'<path {CUT} d="M30,20 L30,20 L40,20 L40,30 L30,30 Z"/>'))
    rep = check_file(p)
    assert status(rep, "tiny-strays") == "fail"
    assert status(rep, "tiny-segments") == "warn"


def test_thin_bridge_fails(write):
    # two holes 0.6 mm apart leave a 0.6 mm wall
    p = write("thin.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/><path {CUT} d="M20,20 H40 V40 H20 Z"/>'
                              f'<path {CUT} d="M40.6,20 H60 V40 H40.6 Z"/>'))
    rep = check_file(p)
    assert status(rep, "min-feature") == "fail"


def test_min_feature_message_names_the_failing_width(write):
    # issue #14: a thin strip on a wide part used to be reported with the part's (wide) narrowest neck
    p = write("strip.svg", svg(f'<path {CUT} d="M0,0 H60 V40 H30.7 V52 H30 V40 H0 Z"/>'))
    rep = check_file(p)
    c = next(c for c in rep["checks"] if c["id"] == "min-feature")
    assert c["status"] == "fail", c
    w = min(it["width_mm"] for it in c["items"])
    assert f"(narrowest {w:.2f} mm)" in c["message"] and "neck " not in c["message"].split("(")[1], c["message"]


def test_slot_width_against_kerf(write):
    p = write("slots.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/><path {CUT} d="M20,10 H23 V40 H20 Z"/>'))
    assert status(check_file(p, thickness_mm=3.0, kerf_mm=0.15), "slot-width") == "fail"
    assert status(check_file(p, thickness_mm=3.15, kerf_mm=0.15), "slot-width") == "pass"


def test_colour_map_metric_and_strict(write):
    p = write("col.svg", svg('<path fill="none" stroke="#e8251b" d="M0,0 H100 V60 H0 Z"/>'))
    rep = check_file(p)
    layers = next(c for c in rep["checks"] if c["id"] == "layers")
    assert layers["metrics"]["colours"]["stroke #e8251b"]["layer"] == "CUT"
    assert status(check_file(p, strict=True), "layers") == "fail"


def test_live_text_fails(write):
    p = write("text.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/><text x="10" y="10">Hi</text>'))
    assert status(check_file(p), "text-outlined") == "fail"


def test_bed(write):
    p = write("big.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/>'))
    assert status(check_file(p, bed_mm=[80, 80]), "fits-bed") == "fail"
    assert status(check_file(p, bed_mm=[300, 200]), "fits-bed") == "pass"


def test_examples_messy_panel_fails_many():
    rep = check_file(EXAMPLES / "messy-panel.svg")
    fails = {c["id"] for c in rep["checks"] if c["status"] == "fail"}
    assert {"units", "closed-paths", "no-duplicates", "tiny-strays"} <= fails


def test_dxf(tmp_path):
    ezdxf = __import__("pytest").importorskip("ezdxf")
    d = ezdxf.new()
    d.header["$INSUNITS"] = 4
    msp = d.modelspace()
    msp.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True, dxfattribs={"layer": "CUT"})
    msp.add_lwpolyline([(20, 10), (23, 10), (23, 40), (20, 40)], close=True, dxfattribs={"layer": "CUT"})
    f = tmp_path / "a.dxf"
    d.saveas(f)
    rep = check_file(f, thickness_mm=3.0)
    assert rep["pass"], rep


def test_popup_card_hinges_need_the_profile():
    from kerfkit.cli import main
    rep = check_file(EXAMPLES / "popup-card.svg")
    cp = next(c for c in rep["checks"] if c["id"] == "closed-paths")
    assert cp["status"] == "fail" and "--profile popup-card" in cp["message"]
    rep = check_file(EXAMPLES / "popup-card.svg", profile="popup-card")
    cp = next(c for c in rep["checks"] if c["id"] == "closed-paths")
    assert rep["pass"], [c for c in rep["checks"] if c["status"] == "fail"]
    assert cp["status"] == "pass" and cp["metrics"]["fold_hinges"] == 3
    assert main(["check", str(EXAMPLES / "popup-card.svg"), "--profile", "popup-card"]) == 0


def test_popup_card_still_fails_an_outline_that_is_really_open(write):
    body = ('<path d="M 0,40 L 60,40" stroke="#0000ff" fill="none"/>'
            '<path d="M 0,0 L 60,0 L 60,80 L 0,80 Z" stroke="#ff0000" fill="none"/>'
            '<path d="M 20,30 L 20,10 L 40,10 L 40,30" stroke="#ff0000" fill="none"/>')
    p = write("p.svg", svg(body, "60mm", "80mm", "0 0 60 80"))
    rep = check_file(p, profile="popup-card")
    cp = next(c for c in rep["checks"] if c["id"] == "closed-paths")
    assert cp["status"] == "fail" and cp["metrics"]["fold_hinges"] == 0


def _ladder_gauge(widths, length=12.0):
    """a plate with one closed slot per width (as a slot gauge draws its notches)"""
    body = f'<path {CUT} d="M0,0 H100 V60 H0 Z"/>'
    for i, w in enumerate(widths):
        x = 6 + i * 12
        body += f'<path {CUT} d="M{x},20 h{w} v{length} h{-w} Z"/>'
    return svg(body)


def _slot(rep):
    return next(c for c in rep["checks"] if c["id"] == "slot-width")


def test_issue26_gauge_checked_at_another_kerf_passes(tmp_path):
    from kerfkit.cli import main
    for drawn, asked in ((0, 0.1), (0.1, 0)):
        g = tmp_path / f"slot-gauge-k{drawn}.svg"
        assert main(["gauge", "-o", str(g), "--thickness", "3", "--kerf", str(drawn)]) == 0
        rep = check_file(g, thickness_mm=3, kerf_mm=asked)
        assert _slot(rep)["status"] == "pass", _slot(rep)
        assert _slot(rep)["metrics"]["ladder"]["notches"] == 5


def test_issue26_seven_notch_kerf_step_gauge_passes_at_any_plausible_kerf(write):
    # Fit's gauge: thickness - k for k = 0.00 ... 0.30 (labels = k)
    p = write("slot-gauge-3mm.svg", _ladder_gauge([3.0 - k / 100 for k in range(0, 31, 5)]))
    for kerf in (0.0, 0.1, 0.2, 0.3):
        rep = check_file(p, thickness_mm=3, kerf_mm=kerf)
        assert rep["profile"] == "kerf-test" and _slot(rep)["status"] == "pass", (kerf, _slot(rep))
        assert _slot(rep)["metrics"]["ladder"] == {"notches": 7, "from_mm": 2.7, "to_mm": 3.0, "step_mm": 0.05}
    assert _slot(check_file(p, thickness_mm=3))["status"] == "pass"      # no kerf: the legacy kerf-step scale


def test_issue26_tenth_step_spacer_comb_passes(write):
    p = write("slot-gauge-comb.svg", _ladder_gauge([2.7, 2.8, 2.9, 3.0, 3.1]))
    assert _slot(check_file(p, thickness_mm=3, kerf_mm=0.1))["status"] == "pass"


def test_issue26_uneven_or_off_range_gauge_still_fails(write):
    uneven = write("slot-gauge-uneven.svg", _ladder_gauge([2.8, 2.85, 2.9, 3.05, 3.1]))
    rep = check_file(uneven, thickness_mm=3, kerf_mm=0.1)
    assert _slot(rep)["status"] == "fail" and "ladder" not in _slot(rep)["metrics"]
    off = write("slot-gauge-off.svg", _ladder_gauge([2.5, 2.55, 2.6, 2.65, 2.7]))
    rep = check_file(off, thickness_mm=3, kerf_mm=0.05)
    assert _slot(rep)["status"] == "fail" and "does not cover 2.95 mm" in _slot(rep)["message"]


def test_ladder_does_not_relax_other_profiles(write):
    p = write("panel.svg", _ladder_gauge([2.8, 2.85, 2.9, 2.95, 3.0]))
    rep = check_file(p, thickness_mm=3, kerf_mm=0.1, profile="box")
    assert _slot(rep)["status"] == "fail"


def _grid_body():
    sq = "".join(f'<path fill="none" stroke="{c}" stroke-width="0.1" d="M{10 + 15 * i},10 h10 v10 h-10 Z"/>'
                 for i, c in enumerate(("#ff0000", "#00ff00", "#ff00ff", "#00ffff", "#ffa500")))
    return f'<path {CUT} d="M0,0 H100 V40 H0 Z"/>' + sq


def test_test_grid_colours_are_settings_not_a_warning(write):
    # a power/speed test grid draws one colour per setting on purpose: by its name, or by its marker comment
    for name, body in (("acrylic-co2-40w-test-grid.svg", _grid_body()),
                       ("renamed.svg", "<!-- kerfkit test grid -->" + _grid_body())):
        rep = check_file(write(name, svg(body)))
        lay = next(c for c in rep["checks"] if c["id"] == "layers")
        assert lay["status"] == "pass" and lay["message"].startswith("Test grid: 4 element(s) in 4"), lay
    # the same colours in any other file still warn
    lay = next(c for c in check_file(write("panel.svg", svg(_grid_body())))["checks"] if c["id"] == "layers")
    assert lay["status"] == "warn", lay
