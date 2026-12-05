from kerfkit.pilot.grbl.codes import ALARMS, ERRORS, explain_alarm, explain_error, explain_options
from kerfkit.pilot.grbl.settings import SETTINGS, explain_setting, explain_settings
from kerfkit.pilot.profiles import PROFILES, get_profile
from kerfkit.pilot.transport.fake import GRBL_DEFAULTS


def by(rows, n):
    return next(r for r in rows if r["setting"] == f"${n}")


def test_every_grbl_setting_explained():
    assert set(SETTINGS) == set(GRBL_DEFAULTS)
    for n, info in SETTINGS.items():
        assert info.meaning and info.grbl_default == GRBL_DEFAULTS[n]


def test_laser_mode_off_fails_on():
    assert explain_setting(32, 0, {32: 0})["verdict"] == "fail"
    assert explain_setting(32, 1, {32: 1})["verdict"] == "ok"


def test_soft_limits_need_homing():
    assert explain_setting(20, 1, {20: 1, 22: 0})["verdict"] == "fail"
    assert explain_setting(20, 1, {20: 1, 22: 1})["verdict"] != "fail"


def test_min_spindle_below_max():
    assert explain_setting(31, 1000, {30: 1000, 31: 1000})["verdict"] == "fail"


def test_work_area_vs_a1_profile():
    a1 = get_profile("falcon-a1")
    rows = explain_settings({130: 200.0, 131: 305.0}, a1)
    assert by(rows, 130)["verdict"] == "warn" and by(rows, 131)["verdict"] == "ok"


def test_masks_decoded():
    assert "X, Y" in explain_setting(3, 3)["value_meaning"]
    assert "machine position" in explain_setting(10, 1)["value_meaning"]


def test_unknown_and_named_settings():
    assert explain_setting(999, 1)["name"] == "Unknown"
    assert explain_setting("Laser/Mode", 1)["verdict"] == "info"


def test_codes_complete():
    assert set(ALARMS) == set(range(1, 11))
    assert set(ERRORS) == set(range(1, 18)) | set(range(20, 39))
    assert "machine_note" in explain_alarm(3, "falcon-a1")
    assert "machine_note" not in explain_alarm(3)
    assert explain_error(99)["name"] == "Unknown error"
    assert explain_options("V+")[1]["meaning"].startswith("safety door")


def test_profiles_are_sourced():
    a1 = get_profile("a1")
    assert a1.work_area_mm == (381.0, 305.0) and a1.laser_type == "diode"
    assert a1.expected_settings == {}          # never guessed
    assert a1.door_reports_in_status is None   # not verified yet
    for fact in a1.facts.values():
        assert fact["source"].startswith("https://")
    for issue in a1.known_issues:
        assert issue["source"].startswith("https://")
    assert "not a manufacturer value" in a1.caps.source
    assert len(PROFILES) >= 2
