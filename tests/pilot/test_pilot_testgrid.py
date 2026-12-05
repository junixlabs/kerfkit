import re

import pytest

from kerfkit.pilot.testgrid import generate_test_grid


def test_grid_gcode_and_svg():
    r = generate_test_grid([20, 40], [1000, 3000], s_max=1000, cell_mm=10, gap_mm=2, kerf_sheet_thickness_mm=3)
    g, svg = r["gcode"], r["svg"]
    assert r["summary"]["cells"] == 4 and r["summary"]["max_s"] == 400
    assert "M3" not in g                        # dynamic M4 only
    assert g.count("M4 S0") == 1 and g.strip().splitlines()[-2] == "M5 S0"
    s_vals = {float(x) for x in re.findall(r"S(\d+(?:\.\d+)?)", g)}
    assert s_vals <= {0.0, 200.0, 400.0}
    assert {float(x) for x in re.findall(r"F(\d+(?:\.\d+)?)", g)} == {1000.0, 3000.0}
    assert svg.count('data-power-percent="40"') == 2 and 'id="labels"' in svg
    assert "kerf" in r["kerf_sheet_svg"].lower()
    xs = [float(x) for x in re.findall(r"X(-?\d+(?:\.\d+)?)", g)]
    ys = [float(y) for y in re.findall(r"Y(-?\d+(?:\.\d+)?)", g)]
    w, h = r["summary"]["size_mm"]
    assert min(xs) >= 0 and max(xs) <= w + 1e-6 and min(ys) >= 0 and max(ys) <= h + 1e-6


def test_outline_and_origin():
    r = generate_test_grid([50], [600], s_max=255, mode="outline", origin_mm=(100, 50), labels=False)
    assert r["summary"]["max_s"] == 127.5
    xs = [float(x) for x in re.findall(r"X(-?\d+(?:\.\d+)?)", r["gcode"])]
    assert min(xs) == 100 and max(xs) == 110
    assert 'stroke="#ff0000"' in r["svg"]


@pytest.mark.parametrize("kw", [dict(powers_percent=[0], speeds_mm_min=[100]),
                                dict(powers_percent=[101], speeds_mm_min=[100]),
                                dict(powers_percent=[10], speeds_mm_min=[0]),
                                dict(powers_percent=[], speeds_mm_min=[100]),
                                dict(powers_percent=[10], speeds_mm_min=[100], mode="spiral"),
                                dict(powers_percent=list(range(1, 30)), speeds_mm_min=list(range(1, 30)))])
def test_bad_input(kw):
    with pytest.raises(ValueError):
        generate_test_grid(**kw)
