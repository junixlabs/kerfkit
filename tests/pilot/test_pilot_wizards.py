"""Wizards: read-only, stateless, and their diagnoses follow the answers. Simulator settings are test values."""
import json

import pytest

from kerfkit.pilot.cli import main as pilot_main
from kerfkit.pilot.link import GrblLink
from kerfkit.pilot.machine import snapshot
from kerfkit.pilot.transport.fake import FakeGrbl
from kerfkit.pilot.wizards import WIZARDS, list_wizards, run_wizard, settings_diff

from .helpers import make_server

GOOD = {32: 1, 30: 1000, 22: 1, 20: 1, 23: 1, 110: 6000.0, 111: 6000.0, 130: 300.0, 131: 200.0}
READ_ONLY = {"$$", "$I", "$#", "$G", "$N"}


def snap_of(fake):
    link = GrblLink(fake)
    link.wait_banner(1)
    try:
        return snapshot(link)
    finally:
        link.close()


def ids(rep):
    return {c["id"]: c for c in rep["diagnosis"]}


def test_seven_wizards_listed():
    assert [w["id"] for w in list_wizards()] == ["first-cut", "no-response", "alarm-homing", "mirror-offset",
                                                 "not-firing", "starting-settings", "batch-drift"]


@pytest.mark.parametrize("name", list(WIZARDS))
def test_every_wizard_is_read_only_on_the_machine(name):
    fake = FakeGrbl(settings=GOOD)
    snap = snap_of(fake)
    rep = run_wizard(name, {}, snap)
    assert rep["diagnosis"] and rep["steps"]
    assert {ln.strip().upper() for ln in fake.lines} <= READ_ONLY
    assert not fake.fired and set(fake.realtime) <= {"?"}
    for s in rep["steps"]:
        assert s["kind"] in ("read", "ask", "do", "info")


def test_next_question_and_stateless_answers():
    rep = run_wizard("mirror-offset", {})
    assert rep["next_question"]["id"] == "result" and not rep["done"]
    rep = run_wizard("mirror-offset", {"result": "mirrored_x"})
    assert rep["next_question"]["id"] == "jog_ok"   # shown only for mirrored results
    rep = run_wizard("mirror-offset", {"result": "mirrored_x", "jog_ok": "yes"})
    assert rep["done"] and ids(rep)["w_origin"]["level"] == "fail"
    rep = run_wizard("mirror-offset", {"result": "rotated", "jog_ok": "no"})
    assert ids(rep)["w_dir"]["level"] == "fail"


def test_bad_answers_are_reported_not_used():
    rep = run_wizard("mirror-offset", {"result": "sideways", "colour": "red"})
    assert len(rep["answer_problems"]) == 2 and rep["next_question"]["id"] == "result"


def test_mirror_shift_finds_offsets():
    fake = FakeGrbl(settings=GOOD)
    fake.offsets = {"G92": (7.0, 2.0, 0.0)}
    rep = run_wizard("mirror-offset", {"result": "shifted"}, snap_of(fake))
    assert ids(rep)["w_offsets"]["level"] == "fail" and "G92 X7 Y2" in ids(rep)["w_offsets"]["detail"]
    rep = run_wizard("mirror-offset", {"result": "scaled"}, snap_of(FakeGrbl(settings=GOOD)))
    assert "$100=250" in ids(rep)["w_scale"]["detail"]


def test_alarm_wizard_reads_alarm_and_switches():
    fake = FakeGrbl(settings=GOOD)
    fake.inject_alarm(9)
    fake.pins = "X"
    rep = run_wizard("alarm-homing", {"when": "homing", "has_switches": "no"}, snap_of(fake))
    d = ids(rep)
    assert d["w_alarm"]["title"] == "ALARM:9" and d["w_pins"]["level"] == "fail"
    assert d["w_no_switches"]["level"] == "fail" and "$22=0" in d["w_no_switches"]["fix"]
    assert "X toward its min end" in d["w_homing"]["detail"]


def test_not_firing_power_scale_units_and_m3(tmp_path):
    job = tmp_path / "j.gcode"
    job.write_text("G21\nM3 S1200\nG1 X10 Y10 F600\nM5\n")
    snap = snap_of(FakeGrbl(settings={**GOOD, 32: 0}))
    rep = run_wizard("not-firing", {"symptom": "burn_dots", "frame_only": "no", "software_s_max": "255",
                                    "speed": "300", "speed_unit": "mm_s", "job_file": str(job)}, snap)
    d = ids(rep)
    assert d["w_laser_mode"]["level"] == "fail"
    assert d["w_s_max"]["level"] == "fail" and "26 %" in d["w_s_max"]["detail"]
    assert d["w_speed"]["level"] == "warn" and "18000 mm/min" in d["w_speed"]["detail"]
    assert d["w_job"]["title"] == "M3/M4" and d["w_job_s"]["level"] == "fail"


def test_fast_no_cut_slow_number_points_at_units():
    rep = run_wizard("not-firing", {"symptom": "fast_no_cut", "frame_only": "no", "speed": "25",
                                    "speed_unit": "mm_min"}, snap_of(FakeGrbl(settings=GOOD)))
    assert "very slow" in ids(rep)["w_speed"]["fix"] and ids(rep)["w_fast"]["level"] == "todo"


def test_starting_settings_brackets_given_values_only():
    rep = run_wizard("starting-settings", {"goal": "cut"})
    assert ids(rep)["w_source"]["level"] == "todo" and "w_grid" not in ids(rep)
    rep = run_wizard("starting-settings", {"goal": "cut", "start_power_percent": 80, "start_speed": 4,
                                           "speed_unit": "mm_s", "material": "plywood", "thickness_mm": 3},
                     snap_of(FakeGrbl(settings=GOOD)))
    g = ids(rep)["w_grid"]
    assert "--powers 60,80,100 --speeds 180,240,300 --s-max 1000 --mode outline" in g["fix"]
    assert "w_top" not in ids(rep)


def test_starting_settings_flags_unit_mixup():
    rep = run_wizard("starting-settings", {"goal": "engrave", "start_power_percent": 30, "start_speed": 3000,
                                           "speed_unit": "mm_s"}, snap_of(FakeGrbl(settings=GOOD)))
    assert ids(rep)["w_top"]["level"] == "warn"


def test_batch_drift_settings_diff_and_batch(tmp_path):
    backup = tmp_path / "good.txt"
    backup.write_text("$30=1000\n$32=1\n$110=6000.000\n")
    snap = snap_of(FakeGrbl(settings={**GOOD, 30: 255}))
    rep = run_wizard("batch-drift", {"baseline_settings": str(backup), "new_batch": "yes",
                                     "other_materials": "fine", "coupon": "no"}, snap)
    d = ids(rep)
    assert d["w_settings_changed"]["level"] == "fail" and "$30 1000 -> 255" in d["w_settings_changed"]["detail"]
    assert d["w_batch"]["level"] == "warn" and d["w_coupon"]["level"] == "todo"
    assert settings_diff({1: 2.0}, {1: 2}) == []


def test_no_response_with_a_live_controller_clears_the_link():
    rep = run_wizard("no-response", {}, snap_of(FakeGrbl(settings=GOOD)))
    assert ids(rep)["w_answer"]["level"] == "ok"
    rep = run_wizard("no-response", {"machine_power": "yes", "port_listed": "no"})
    assert ids(rep)["w_port"]["level"] == "fail"


def test_cli_wizard_list_and_answers(capsys):
    assert pilot_main(["wizard"]) == 0
    assert "batch-drift" in capsys.readouterr().out
    assert pilot_main(["wizard", "mirror-offset", "--port", "sim", "--no-input", "--answer", "result=shifted",
                       "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["machine_read"] and rep["done"]
    assert pilot_main(["wizard", "nope"]) == 2


def test_mcp_wizard_tools_read_only(tmp_path):
    server, fakes = make_server(tmp_path)
    names = {t.name for t in server.tools}
    assert {"list_wizards", "run_wizard"} <= names
    tools = {t.name: t for t in server.tools}
    assert tools["run_wizard"].read_only and tools["list_wizards"].read_only
    server.connect("sim", None, None)
    rep = tools["run_wizard"].handler({"name": "not-firing", "answers": {"symptom": "weak"}})
    assert rep["machine_read"] and "w_weak" in ids(rep)
    assert {ln.strip().upper() for ln in fakes[0].lines} <= READ_ONLY and not fakes[0].fired
    rep = tools["run_doctor"].handler({"software_s_max": 255})
    assert any(c["id"] == "s_max_match" and c["level"] == "fail" for c in rep["checks"])


def test_mcp_reads_refused_while_a_job_moves(tmp_path):
    server, _ = make_server(tmp_path, enable_run=True)
    tools = {t.name: t for t in server.tools}
    server.connect("sim", None, None)
    server.controller.info = {"phase": "running"}
    with pytest.raises(RuntimeError, match="job is running"):
        tools["run_wizard"].handler({"name": "alarm-homing"})
    with pytest.raises(RuntimeError, match="job is running"):
        tools["run_doctor"].handler({})
    assert tools["run_wizard"].handler({"name": "starting-settings"})["machine_read"] is False
