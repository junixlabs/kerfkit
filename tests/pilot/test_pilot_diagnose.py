"""The ten extra doctor checks, against the simulator. Settings here are simulator test values, not machine values."""
from kerfkit.pilot.diagnose import check_port_busy, find_port_holders, home_corner, scan_job
from kerfkit.pilot.doctor import format_paste, run_doctor
from kerfkit.pilot.link import GrblLink
from kerfkit.pilot.transport.fake import FakeGrbl

GOOD = {32: 1, 30: 1000, 22: 1, 20: 1, 23: 3, 110: 6000.0, 111: 6000.0, 130: 300.0, 131: 200.0}
READ_ONLY = {"$$", "$I", "$#", "$G", "$N"}


def doctor(fake, **kw):
    link = GrblLink(fake)
    link.wait_banner(1)
    try:
        return run_doctor(port="sim", profile="generic", link=link, ports=[], with_snapshot=True, **kw)
    finally:
        link.close()


def by_id(rep):
    return {c["id"]: c for c in rep["checks"]}


def assert_read_only(fake):
    assert {ln.strip().upper() for ln in fake.lines} <= READ_ONLY, fake.lines
    assert set(fake.realtime) <= {"?"} and not fake.fired


def test_clean_machine_reads_ok_and_sends_only_reads():
    fake = FakeGrbl(settings=GOOD)
    c = by_id(doctor(fake))
    for cid in ("grbl_version", "limit_pins", "offsets", "modal", "startup_blocks"):
        assert c[cid]["level"] == "ok", (cid, c[cid])
    assert c["home_corner"]["level"] == "todo" and "front left" in c["home_corner"]["detail"]
    assert c["s_max_match"]["level"] == "todo" and c["speed_units"]["level"] == "info"
    assert "100 mm/s" in c["speed_units"]["detail"]
    assert "port_busy" in c  # listed as ok for the simulator
    assert_read_only(fake)


def test_old_grbl_has_no_laser_mode():
    fake = FakeGrbl(settings=GOOD, version="0.9j.20160726")
    assert by_id(doctor(fake))["grbl_version"]["level"] == "fail"


def test_stuck_limit_switch():
    fake = FakeGrbl(settings=GOOD)
    fake.pins = "XY"
    c = by_id(doctor(fake))["limit_pins"]
    assert c["level"] == "fail" and "X limit switch" in c["detail"] and "$5" in c["detail"]


def test_offsets_g92_and_active_wcs():
    fake = FakeGrbl(settings=GOOD)
    fake.offsets = {"G92": (12.5, 3.0, 0.0), "G54": (40.0, 0.0, 0.0), "G55": (1.0, 1.0, 0.0)}
    c = by_id(doctor(fake))
    assert c["offsets"]["level"] == "warn" and "X12.5 Y3" in c["offsets"]["detail"]
    assert c["offsets_wcs"]["level"] == "warn" and "G10 L2 P1 X0 Y0" in c["offsets_wcs"]["fix"]
    assert c["offsets_other"]["level"] == "info" and "G55" in c["offsets_other"]["detail"]


def test_modal_inches_relative_and_beam_left_on():
    fake = FakeGrbl(settings=GOOD)
    fake.units, fake.absolute, fake.spindle, fake.S = "G20", False, "M4", 300.0
    c = by_id(doctor(fake))
    assert c["modal_units"]["level"] == c["modal_distance"]["level"] == c["modal_beam"]["level"] == "warn"


def test_startup_line_that_fires_fails():
    fake = FakeGrbl(settings=GOOD)
    fake.startup = {0: "G21", 1: "M4 S500"}
    c = by_id(doctor(fake))["startup_blocks"]
    assert c["level"] == "fail" and "$N1=" in c["fix"]
    fake2 = FakeGrbl(settings=GOOD)
    fake2.startup = {0: "G21 G90", 1: ""}
    assert by_id(doctor(fake2))["startup_blocks"]["level"] == "info"


def test_software_s_max_mismatch_both_ways():
    fake = FakeGrbl(settings=GOOD)
    c = by_id(doctor(fake, software_s_max=255))["s_max_match"]
    assert c["level"] == "fail" and "26 %" in c["detail"]
    c = by_id(doctor(FakeGrbl(settings={**GOOD, 30: 255}), software_s_max=1000))["s_max_match"]
    assert c["level"] == "fail" and "already full power" in c["detail"]
    assert by_id(doctor(FakeGrbl(settings=GOOD), software_s_max=1000))["s_max_match"]["level"] == "ok"


JOB_M3 = """G21
G90
M3 S1500
G0 X10 Y10
G1 X400 Y10 F30
G1 X10 Y10 F9000
M5
"""


def test_job_read_against_machine(tmp_path):
    p = tmp_path / "job.gcode"
    p.write_text(JOB_M3)
    fake = FakeGrbl(settings=GOOD)
    c = by_id(doctor(fake, job=str(p)))
    assert c["job_m3"]["level"] == "warn"
    assert c["job_power"]["level"] == "fail" and "S1500" in c["job_power"]["detail"]
    assert c["job_speed"]["level"] == "warn" and "F9000" in c["job_speed"]["detail"]
    assert c["job_speed_low"]["level"] == "warn"
    assert c["job_travel"]["level"] == "fail" and "X400" in c["job_travel"]["detail"]
    assert_read_only(fake)  # the job file is read from disk, never sent


def test_job_without_burn_moves(tmp_path):
    p = tmp_path / "cold.gcode"
    p.write_text("G21\nG90\nG0 X10 Y10\nG1 X20 Y10 F1000\n")
    c = by_id(doctor(FakeGrbl(settings=GOOD), job=str(p)))
    assert c["job_fires"]["level"] == "warn" and c["job_travel"]["level"] == "ok"


def test_scan_job_counts():
    f = scan_job("G21\nM4 S200\nG1 X1 Y1 F600\nG1 X2 F1200\nM5\nG1 X3\n")
    assert f["m4_lines"] == 1 and f["burn_moves"] == 2 and f["burn_feed_max"] == 1200 and f["max_s"] == 200


def test_port_holders():
    names = ["/opt/lightburn/lightburn", "/usr/bin/python3 -m kerfkit", "screen", "/usr/bin/screenfetch",
             "falcon design space.exe", "/usr/lib/xorg/xcs-helper"]
    assert find_port_holders(names) == ["LightBurn", "screen", "Falcon Design Space"]
    assert check_port_busy(names, connected=False)[0].level == "fail"
    assert check_port_busy([], connected=None)[0].level == "ok"
    assert check_port_busy(None, connected=None)[0].level == "info"


def test_home_corner_mask():
    assert home_corner({22: 1, 23: 0}) == {"x_end": "max", "y_end": "max", "corner_if_y_points_back": "back-right"}
    assert home_corner({22: 1, 23: 1})["corner_if_y_points_back"] == "back-left"
    assert home_corner({22: 0, 23: 3}) is None


def test_paste_block_holds_settings_and_findings():
    fake = FakeGrbl(settings=GOOD)
    fake.offsets = {"G92": (5.0, 0.0, 0.0)}
    text = format_paste(doctor(fake))
    assert text.startswith("```") and "$32=1" in text and "$N:" in text and "WARN Work offsets" in text
