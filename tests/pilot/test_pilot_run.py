"""Every refusal path of the gated job path, the watchdog, and the end-to-end happy path (person confirms)."""
import json
import time

import pytest

from kerfkit.pilot.job.controller import RunRefused
from kerfkit.pilot.job.gcode import parse_program
from kerfkit.pilot.profiles import Caps

from .helpers import JOB, confirm_at_console, job_file, make_server, wait_done


def connected(tmp_path, **kw):
    s, fakes = make_server(tmp_path, **kw)
    s.connect("sim")
    return s, fakes[0]


def refused(fn, *a, **kw):
    with pytest.raises(RunRefused) as e:
        fn(*a, **kw)
    return " | ".join(e.value.reasons)


def ready(tmp_path, text=JOB, **kw):
    s, fake = connected(tmp_path, enable_run=True, **kw)
    path = job_file(tmp_path, text)
    s.controller.frame(path)
    return s, fake, path


# --- happy path ---------------------------------------------------------------------------------------------------
def test_frame_is_laser_off(tmp_path):
    s, fake = connected(tmp_path, enable_frame=True)
    res = s.controller.frame(job_file(tmp_path))
    assert res["laser"] == "off" and not fake.fired
    assert any(ln.startswith("G1") for ln in fake.lines) and "M5 S0" in fake.lines
    assert s.link.gate.mode == "readonly"
    s.shutdown()


def test_full_run_after_person_confirms(tmp_path):
    s, fake, path = ready(tmp_path)
    assert "waiting for a person" in refused(s.controller.run, path)
    ok, msg = confirm_at_console(s)
    assert ok, msg
    res = s.controller.run(path, material="3 mm birch plywood")
    assert res["started"] == parse_program(JOB).sha256
    st = wait_done(s)
    assert st["phase"] == "done", st
    assert fake.fired and max(f["S"] for f in fake.fired) == 300
    sent = [r["data"].strip() for r in s.audit.records() if r["kind"] == "tx" and r["data"] != "?"]
    for ln in parse_program(JOB).lines:
        assert ln in sent                                  # every line logged
    assert s.link.gate.mode == "readonly"
    # the confirmation was used up: the same job needs a new one
    s.controller.frames[parse_program(JOB).sha256] = time.monotonic()
    assert "waiting for a person" in refused(s.controller.run, path)
    s.shutdown()


# --- refusal paths ------------------------------------------------------------------------------------------------
def test_refused_without_frame(tmp_path):
    s, fake = connected(tmp_path, enable_run=True)
    assert "not been framed" in refused(s.controller.run, job_file(tmp_path))
    assert s.broker.pending() is None                     # nothing registered for confirmation
    s.shutdown()


def test_refused_when_frame_is_stale(tmp_path):
    s, fake, path = ready(tmp_path)
    sha = parse_program(JOB).sha256
    s.controller.frames[sha] = time.monotonic() - 11 * 60
    assert "older than" in refused(s.controller.run, path)
    s.shutdown()


def test_refused_when_framed_file_differs(tmp_path):
    s, fake, path = ready(tmp_path)
    other = job_file(tmp_path, JOB.replace("S300", "S310"), "other.gcode")
    assert "not been framed" in refused(s.controller.run, other)
    s.shutdown()


def test_refused_without_confirmation_and_with_wrong_one(tmp_path):
    s, fake, path = ready(tmp_path)
    refused(s.controller.run, path)                       # registers the request
    ch = s.broker.challenge()
    wrong = "000000" if ch["code"] != "000000" else "111111"
    assert s.broker.answer(wrong, ch["sha256"], True) == (False, "wrong code")
    assert "waiting for a person" in refused(s.controller.run, path)
    assert not fake.fired
    s.shutdown()


def test_refused_when_checklist_not_confirmed(tmp_path):
    s, fake, path = ready(tmp_path)
    refused(s.controller.run, path)
    ok, msg = confirm_at_console(s, checklist_ok=False)
    assert not ok and "checklist" in msg
    assert "waiting for a person" in refused(s.controller.run, path)
    s.shutdown()


def test_confirmation_for_another_job_does_not_count(tmp_path):
    s, fake, path = ready(tmp_path)
    s.broker.request("e" * 64, {"path": "other"})
    ch = s.broker.challenge()
    assert s.broker.answer(ch["code"], ch["sha256"], True)[0]
    assert "waiting for a person" in refused(s.controller.run, path)
    assert not fake.fired
    s.shutdown()


def test_confirmation_expires(tmp_path):
    s, fake, path = ready(tmp_path)
    refused(s.controller.run, path)
    confirm_at_console(s)
    s.broker._confirmed["at"] -= 121
    assert "waiting for a person" in refused(s.controller.run, path)
    s.shutdown()


def test_code_changes_with_job(tmp_path):
    s, fake, path = ready(tmp_path)
    refused(s.controller.run, path)
    ch = s.broker.challenge()
    s.broker.request("d" * 64, {"path": "changed"})       # a different job replaced the pending one
    ok, msg = s.broker.answer(ch["code"], ch["sha256"], True)
    assert not ok
    s.shutdown()


@pytest.mark.parametrize("change,needle", [
    (("S300", "S700"), "cap"),
    (("G0 X10 Y10", "G0 X10 Y10\nM3 S10"), "M3"),
    (("G0 X10 Y10", "G0 X10 Y10\n$H"), "system command"),
    (("G0 X10 Y10", "G28"), "G28"),
    (("G1 X40 Y30", "G1 X40 Y300"), "outside the machine travel"),
])
def test_refused_program_content(tmp_path, change, needle):
    s, fake = connected(tmp_path, enable_run=True)
    path = job_file(tmp_path, JOB.replace(*change))
    sha = parse_program(JOB.replace(*change)).sha256
    s.controller.frames[sha] = time.monotonic()           # even with a frame on record
    assert needle in refused(s.controller.run, path)
    assert not fake.fired
    s.shutdown()


def test_refused_over_time_cap(tmp_path):
    s, fake, path = ready(tmp_path, caps=Caps(60, 0.01, 10, 120))
    assert "min cap" in refused(s.controller.run, path)
    s.shutdown()


def test_profile_caps_only_lower(tmp_path):
    s, fake, path = ready(tmp_path, caps=Caps(100, 100, 10, 120))
    assert s.controller._caps().max_power_percent == 60    # generic profile keeps 60 %
    s.shutdown()


def test_refused_with_laser_mode_off(tmp_path):
    s, fake = connected(tmp_path, enable_run=True, settings={32: 0})
    path = job_file(tmp_path)
    s.controller.frames[parse_program(JOB).sha256] = time.monotonic()
    assert "$32" in refused(s.controller.run, path)
    s.shutdown()


def test_refused_pvc(tmp_path):
    s, fake, path = ready(tmp_path)
    assert "chlorine" in refused(s.controller.run, path, material="vinyl sticker")
    s.shutdown()


def test_refused_in_alarm_and_with_door_open(tmp_path):
    s, fake, path = ready(tmp_path)
    fake.inject_alarm(1)
    assert "Alarm" in refused(s.controller.run, path)
    fake.state = "Idle"
    fake.set_door(True)
    assert "lid or door is open" in refused(s.controller.run, path)
    assert "lid or door is open" in refused(s.controller.frame, path)
    s.shutdown()


def test_refused_on_unknown_firmware(tmp_path):
    s, fake = connected(tmp_path, enable_run=True, fake_kwargs={"version": "0.9j.20160303"})
    path = job_file(tmp_path)
    s.controller.frame(path)
    assert "GRBL 1.1" in refused(s.controller.run, path)
    s.shutdown()


def test_run_mode_off(tmp_path):
    s, fake = connected(tmp_path, enable_frame=True)
    path = job_file(tmp_path)
    s.controller.frame(path)
    assert "--enable-run" in refused(s.controller.run, path)
    s.shutdown()


def test_frame_dot_rules(tmp_path):
    s, fake = connected(tmp_path, enable_frame=True)
    path = job_file(tmp_path)
    assert "--allow-frame-dot" in refused(s.controller.frame, path, dot_percent=0.5)
    s.shutdown()
    s, fake = connected(tmp_path, enable_frame=True, allow_frame_dot=True)
    assert "at most 1" in refused(s.controller.frame, path, dot_percent=2)
    res = s.controller.frame(path, dot_percent=1)
    assert res["laser"] == "dot 1 %" and max(f["S"] for f in fake.fired) == 10   # 1 % of $30=1000
    s.shutdown()


def test_refused_while_running(tmp_path):
    s, fake, path = ready(tmp_path)
    fake.ok_delay = 0.2
    refused(s.controller.run, path)
    confirm_at_console(s)
    s.controller.run(path)
    assert "already running" in refused(s.controller.run, path)
    assert "running" in refused(s.controller.frame, path)
    s.controller.stop("test")
    wait_done(s)
    s.shutdown()


# --- watchdog -----------------------------------------------------------------------------------------------------
def started(tmp_path):
    s, fake, path = ready(tmp_path)
    fake.ok_delay = 0.15
    refused(s.controller.run, path)
    confirm_at_console(s)
    s.controller.run(path)
    time.sleep(0.3)
    return s, fake


def assert_stopped(s, fake, reason_part):
    st = wait_done(s)
    assert st["phase"] == "aborted" and reason_part.lower() in st["reason"].lower(), st
    assert "!" in fake.realtime and "reset" in fake.realtime
    assert fake.realtime.index("!") < len(fake.realtime) - 1 - fake.realtime[::-1].index("reset")
    assert st["sent"] < st["total"]
    assert s.link.gate.mode == "readonly"


def test_watchdog_door_opens(tmp_path):
    s, fake = started(tmp_path)
    fake.set_door(True)
    assert_stopped(s, fake, "door")
    s.shutdown()


def test_watchdog_alarm(tmp_path):
    s, fake = started(tmp_path)
    fake.inject_alarm(1)
    assert_stopped(s, fake, "Alarm")
    s.shutdown()


def test_watchdog_silent_controller(tmp_path):
    s, fake = started(tmp_path)
    fake.go_silent()
    st = wait_done(s)
    assert st["phase"] == "aborted" and "no status" in st["reason"]
    assert "!" in fake.realtime and "reset" in fake.realtime
    s.shutdown()


def test_watchdog_cable_pulled(tmp_path):
    s, fake = started(tmp_path)
    n = len(fake.lines)
    fake.drop()
    st = wait_done(s)
    assert st["phase"] == "aborted" and "lost" in st["reason"].lower()
    assert len(fake.lines) == n                            # nothing more was sent
    assert any(r["kind"] == "stop" for r in s.audit.records())
    s.shutdown()


def test_stop_tool_and_client_disconnect(tmp_path):
    s, fake = started(tmp_path)
    err, txt = call(s, "stop")
    assert not err and json.loads(txt)["stopped"]
    assert_stopped(s, fake, "stop requested")
    s.shutdown()
    s, fake = started(tmp_path)
    s.shutdown("MCP client disconnected")                 # what serve() does when stdin closes, and on Ctrl-C
    assert "!" in fake.realtime and "reset" in fake.realtime


def call(server, name, args=None):
    res = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": name, "arguments": args or {}}})
    if "error" in res:
        return True, res["error"]["message"]
    return res["result"]["isError"], res["result"]["content"][0]["text"]
