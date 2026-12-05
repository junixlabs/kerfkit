from kerfkit.pilot.doctor import check_ports, format_report, pick_port, run_doctor
from kerfkit.pilot.link import GrblLink
from kerfkit.pilot.machine import snapshot
from kerfkit.pilot.transport.fake import FakeGrbl

USB = {"device": "/dev/ttyUSB0", "description": "USB Serial", "vid": "1a86", "pid": "7523", "chip": "WCH CH340",
       "driver_hint": "CH340 driver", "usb": True, "manufacturer": None, "serial_number": None}


def levels(rep):
    return {c["id"]: c["level"] for c in rep["checks"]}


def doctor_on(fake, profile="falcon-a1"):
    link = GrblLink(fake)
    link.wait_banner(1)
    try:
        return run_doctor(port="sim", profile=profile, link=link, ports=[])
    finally:
        link.close()


def test_sim_defaults_flag_laser_mode_and_work_area():
    rep = doctor_on(FakeGrbl())
    lv = levels(rep)
    assert lv["laser_mode"] == "fail"
    assert lv["work_area"] == "warn"           # 200 x 200 vs 381 x 305
    assert lv["firmware"] == "ok" and lv["state"] == "ok"
    assert lv["homing"] == "info" and lv["door"] == "todo"
    for todo in ("origin", "focus", "air_assist", "first_job"):
        assert lv[todo] == "todo"
    assert "nothing was written" in rep["note"]


def test_good_a1_like_settings_pass():
    fake = FakeGrbl(settings={32: 1, 130: 381.0, 131: 305.0, 22: 1, 20: 1})
    lv = levels(doctor_on(fake))
    assert lv["laser_mode"] == "ok" and lv["work_area"] == "ok" and lv["homing"] == "ok" and lv["soft_limits"] == "ok"


def test_soft_limits_without_homing_fail():
    lv = levels(doctor_on(FakeGrbl(settings={32: 1, 20: 1, 22: 0})))
    assert lv["soft_limits"] == "fail"


def test_alarm3_on_a1_mentions_firmware_issue():
    fake = FakeGrbl(settings={32: 1})
    fake.inject_alarm(3)
    rep = doctor_on(fake)
    state = next(c for c in rep["checks"] if c["id"] == "state")
    assert state["level"] == "fail" and "685" in state["detail"]


def test_door_open_and_door_option():
    fake = FakeGrbl(settings={32: 1}, options="V+")
    fake.set_door(True)
    rep = doctor_on(fake)
    lv = levels(rep)
    assert lv["state"] == "warn"
    door = next(c for c in rep["checks"] if c["id"] == "door")
    assert "compiled in" in door["detail"]


def test_silent_port_is_not_grbl():
    fake = FakeGrbl(banner=False)
    fake.go_silent()
    link = GrblLink(fake, timeout=0.2)
    snap = snapshot(link)
    link.close()
    rep = run_doctor(port="sim", profile="generic", snap=snap, ports=[])
    assert levels(rep)["firmware"] == "fail"


def test_ports():
    assert check_ports([], "/dev/ttyUSB0")[0].level == "fail"
    checks = check_ports([USB], None)
    assert checks[0].level == "ok" and any("CH340" in c.detail for c in checks)
    assert pick_port([USB]) == "/dev/ttyUSB0"
    assert pick_port([USB, dict(USB, device="/dev/ttyUSB1")]) is None
    assert any(c.id == "port_choice" for c in check_ports([USB], "/dev/ttyACM9"))


def test_unopenable_port_reports_hint():
    rep = run_doctor(port="/dev/does-not-exist-kp", profile="generic", ports=[])
    c = next(c for c in rep["checks"] if c["id"] == "connect")
    assert c["level"] == "fail" and "does not exist" in c["detail"]


def test_format_report_text():
    txt = format_report(doctor_on(FakeGrbl()))
    assert "[FAIL] Laser mode ($32)" in txt and "steps for you at the machine" in txt
