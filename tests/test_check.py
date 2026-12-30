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


def test_issue29_prefixed_slot_gauge_is_recognised(tmp_path):
    # a pack numbers or prefixes its files, and a re-saved SVG has lost the marker comment: the name still counts
    from kerfkit import is_slot_gauge
    from kerfkit.cli import main
    g = tmp_path / "g.svg"
    assert main(["gauge", "-o", str(g), "--thickness", "3", "--kerf", "0.1"]) == 0
    bare = "".join(line for line in g.read_text().splitlines(keepends=True) if "<!--" not in line)
    for name in ("mocmakes-test-13-slot-gauge-3.0mm.svg", "kit-13-slot-gauge-3mm.svg", "kit_slot_gauge_3mm.svg",
                 "13 kerf gauge.svg", "pack-slotgauge3mm.svg"):
        p = tmp_path / name
        p.write_text(bare, encoding="utf-8")
        assert is_slot_gauge(p), name
        rep = check_file(p, thickness_mm=3, kerf_mm=0.1)
        assert rep["profile"] == "kerf-test" and _slot(rep)["status"] == "pass", (name, _slot(rep))
    # a word that only contains the letters is not a gauge, and a DXF is judged by its name alone
    for name in ("hotslot-gauges-guide.svg", "box-lid.svg", "gaugeslot.svg"):
        q = tmp_path / name
        q.write_text(bare, encoding="utf-8")
        assert not is_slot_gauge(q), name
    assert is_slot_gauge(tmp_path / "mocmakes-test-13-slot-gauge-3.2mm.dxf")
    assert check_file(tmp_path / "kit-13-slot-gauge-3mm.svg", thickness_mm=3, kerf_mm=0.1,
                      auto_gauge=False)["profile"] == "generic"


def test_issue29_gauge_refuses_a_dxf_name(tmp_path, capsys):
    from kerfkit.cli import main
    out = tmp_path / "slot-gauge-3mm.dxf"
    assert main(["gauge", "-o", str(out), "--thickness", "3"]) == 2
    assert not out.exists() and "SVG only" in capsys.readouterr().err
    assert main(["testsheet", "-o", str(tmp_path / "sheet.dxf"), "--thickness", "3"]) == 2


def _score_grid_body(marker=True):
    cols = ("#00E000", "#D0D000", "#FF8000", "#A00000", "#FF00FF", "#808080")
    cells = "".join(f'<path fill="none" stroke="{c}" stroke-width="0.01" '
                    f'd="M{5 + 15 * (i % 3)},{5 + 15 * (i // 3)} h10 v5 h-10 v5 h10"/>' for i, c in enumerate(cols))
    return ("<!-- kerfkit test grid -->" if marker else "") + f'<path {CUT} d="M1,1 H54 V34 H1 Z"/>' + cells


def test_issue30_score_test_grid_open_strokes_are_not_cuts(write):
    vb = dict(w="55mm", h="35mm", vb="0 0 55 35")
    for name, marker in (("score-test-grid.svg", True), ("mocmakes-test-10-universal-score-grid-mm.svg", False)):
        rep = check_file(write(name, svg(_score_grid_body(marker), **vb)))
        cp = next(c for c in rep["checks"] if c["id"] == "closed-paths")
        assert cp["status"] == "warn" and cp["metrics"]["test_grid_open_strokes"] == 6, (name, cp)
        assert "score/line cells" in cp["message"]
        assert rep["pass"], (name, [c for c in rep["checks"] if c["status"] == "fail"])
    # the same open strokes in a file that is not a test grid are still broken cut lines
    cp = next(c for c in check_file(write("panel.svg", svg(_score_grid_body(False), **vb)))["checks"]
              if c["id"] == "closed-paths")
    assert cp["status"] == "fail", cp
    # a broken outline in the cut colour inside a test grid still fails: only setting colours are settings
    body = _score_grid_body() + f'<path {CUT} d="M40,26 h8 v6 h-8 v-2"/>'
    cp = next(c for c in check_file(write("cut-test-grid.svg", svg(body, **vb)))["checks"] if c["id"] == "closed-paths")
    assert cp["status"] == "fail", cp
    # strict keeps failing setting colours
    assert not check_file(write("strict-test-grid.svg", svg(_score_grid_body(), **vb)), profile="strict")["pass"]


def test_issue29_gauge_for_another_sheet_in_a_kit_run_warns(write):
    # a 3 mm kit run also meets the pack's 6 mm gauge (now recognised by its prefixed name): it is a gauge for another
    # sheet, not a missing slot, so it warns and names the thickness to check it at
    body = f'<path {CUT} d="M0,0 H100 V60 H0 Z"/>'
    for i, w in enumerate((5.7, 5.8, 5.9, 6.0)):
        body += f'<path {CUT} d="M{6 + i * 14},20 h{w} v20 h{-w} Z"/>'
    rep = check_file(write("pack-13-slot-gauge-6.0mm.svg", svg(body)), thickness_mm=3, kerf_mm=0.1)
    sw = _slot(rep)
    assert rep["profile"] == "kerf-test" and sw["status"] == "warn" and "--thickness ~6." in sw["message"], sw
    # a kerf-test file with no slots at all still fails
    rep = check_file(write("plain-slot-gauge.svg", svg(f'<path {CUT} d="M0,0 H100 V60 H0 Z"/>')), thickness_mm=3)
    assert _slot(rep)["status"] == "fail"


# ---------------------------------------------------------------- engrave-only files (dogfood 29/12: photo test failed)

import kerfkit  # noqa: E402

PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==")
PHOTO_BODY = (f'<image x="10" y="10" width="20" height="6" href="{PNG}"/>'
              f'<image x="10" y="20" width="20" height="6" href="{PNG}"/>'
              '<path d="M10 40 h5 v3 h-5 z" fill="#000000" stroke="none"/>')


def _layers(path, **kw):
    return {c["id"]: c for c in kerfkit.check_file(path, **kw)["checks"]}["layers"]


def test_engrave_only_named_photo_test_passes(write):
    p = write("diode-10w-basswood-3-mm-kerf-0.15-photo-test.svg", svg(PHOTO_BODY))
    ly = _layers(p)
    assert ly["status"] == "pass" and "Engrave-only" in ly["message"], ly
    assert ly["metrics"]["images"] == 2 and ly["metrics"]["engrave_only"] is True
    assert _layers(p, profile="strict")["status"] == "pass"


def test_engrave_only_marker_comment_and_score_only(write):
    p = write("panel.svg", svg("<!-- kerfkit engrave-only -->" + PHOTO_BODY))
    assert _layers(p)["status"] == "pass"
    q = write("lid-score-only.svg", svg('<path d="M10 10 H90" stroke="#0000FF" fill="none" stroke-width="0.1"/>'))
    assert _layers(q)["status"] == "pass"


def test_same_shapes_without_intent_still_fail(write):
    # a cut file that lost its outline: fills and images left, nothing says engrave-only
    p = write("family-photo-plaque.svg", svg(PHOTO_BODY))
    ly = _layers(p)
    assert ly["status"] == "fail" and "--profile engrave" in ly["message"], ly
    # "engrave-and-cut" is a cut file: the cut lines stay required
    assert _layers(write("name-engrave-and-cut.svg", svg(PHOTO_BODY)))["status"] == "fail"
    # a cut profile ignores the name
    assert _layers(write("ornament-engrave.svg", svg(PHOTO_BODY)), profile="ornament")["status"] == "fail"


def test_engrave_only_name_with_nothing_to_laser_fails(write):
    p = write("photo-test.svg", svg(""))
    assert _layers(p)["status"] == "fail"


def test_engrave_profile_accepts_raster_only(write):
    p = write("plaque.svg", svg(f'<image x="0" y="0" width="20" height="6" href="{PNG}"/>'))
    assert _layers(p, profile="engrave")["status"] == "pass"
    assert _layers(p)["status"] == "fail"


def test_engrave_word_matching():
    yes = ["photo-test.svg", "name_engrave.svg", "lid-etch.dxf", "engraving-3mm.svg", "fold-score-only.svg", "x.raster.svg"]
    no = ["sketch.svg", "photo-plaque.svg", "engrave-and-cut.svg", "box.svg", "retching.svg", "engraver-cut-list.svg"]
    for n in yes:
        assert kerfkit.is_engrave_only(n), n
    for n in no:
        assert not kerfkit.is_engrave_only(n), n
