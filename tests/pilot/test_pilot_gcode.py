import pytest

from kerfkit.pilot.grbl.protocol import BuildInfo
from kerfkit.pilot.job.frame import frame_lines
from kerfkit.pilot.job.gcode import estimate_seconds, parse_program, preflight
from kerfkit.pilot.profiles import Caps

from .helpers import JOB, SIM_SETTINGS

CAPS = Caps(max_power_percent=60, max_minutes=10)
BI = BuildInfo(version="1.1f", raw=["VER:1.1f.20170801:"])


def test_parse_normalises_and_hashes():
    p = parse_program(JOB)
    assert not p.problems
    assert p.lines[0] == "G21" and p.lines[-1] == "M5 S0"
    assert "G1 X40 Y10 F1200 S300" in p.lines
    assert p.max_s == 300 and len(p.sha256) == 64
    assert parse_program(JOB.replace("; small test job", "(other comment)")).sha256 == p.sha256
    assert parse_program(JOB.replace("S300", "S301")).sha256 != p.sha256
    x0, y0, x1, y1 = p.extents
    assert x0 == 10 and y0 == 10 and x1 == pytest.approx(40) and y1 == pytest.approx(40, abs=0.05)


@pytest.mark.parametrize("line,needle", [
    ("M3 S100", "M3"), ("$H", "system command"), ("$32=0", "system command"), ("G28", "G28"), ("G92 X0", "G92"),
    ("G20", "inch"), ("G4 P1", "dwell"), ("G1 Z5 F100", "Z moves"), ("G2 X1 Y1 R5", "R-format"), ("T1", "word T"),
    ("G1 X1 ~", "real-time"), ("G1 X1 F0", "feed"), ("M6", "M6"), ("G1 X1é", "non-ASCII"), ("HELLO", "parse"),
])
def test_refused_content(line, needle):
    p = parse_program("G21\nG90\nM4 S0\nG1 X1 Y1 F100 S10\n" + line + "\n")
    assert any(needle.lower() in pr.lower() for pr in p.problems), p.problems


def test_estimate_is_conservative():
    p = parse_program("G21\nG90\nG1 X100 Y0 F6000 S0\n")
    t = estimate_seconds(p, SIM_SETTINGS)
    assert t >= 100 / 100.0   # at least length / feed
    with pytest.raises(ValueError):
        estimate_seconds(p, {})


def test_preflight_ok_and_each_reason():
    p = parse_program(JOB)
    reasons, facts = preflight(p, SIM_SETTINGS, BI, CAPS)
    assert reasons == [] and facts["max_power_percent"] == 30
    assert any("cap" in r for r in preflight(parse_program(JOB.replace("S300", "S700")), SIM_SETTINGS, BI, CAPS)[0])
    assert any("$32" in r for r in preflight(p, {**SIM_SETTINGS, 32: 0}, BI, CAPS)[0])
    assert any("GRBL 1.1" in r for r in preflight(p, SIM_SETTINGS, BuildInfo(version="0.9j"), CAPS)[0])
    assert any("min cap" in r for r in preflight(p, SIM_SETTINGS, BI, Caps(60, 0.001))[0])
    assert any("outside the machine travel" in r for r in
               preflight(parse_program(JOB.replace("X40 Y10", "X400 Y10")), SIM_SETTINGS, BI, CAPS)[0])
    assert any("negative" in r for r in
               preflight(parse_program(JOB.replace("G0 X10 Y10", "G0 X-5 Y10")), SIM_SETTINGS, BI, CAPS)[0])
    assert any("chlorine" in r for r in preflight(p, SIM_SETTINGS, BI, CAPS, material="white PVC sheet")[0])


def test_frame_lines_laser_off():
    lines = frame_lines((10, 10, 40, 40), 3000)
    assert "M3" not in " ".join(lines) and not any(ln.startswith("M4") for ln in lines)
    assert all(("S0" in ln) for ln in lines if ln.startswith("G1") and "F" in ln)
    assert lines[-1] == "M5 S0"
    dot = frame_lines((0, 0, 5, 5), 1000, dot_s=10)
    assert "M4 S10" in dot
