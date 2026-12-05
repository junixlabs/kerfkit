import pytest

from kerfkit.pilot.grbl import protocol as P


def test_status_idle_full():
    s = P.parse_status("<Idle|MPos:1.000,2.500,0.000|Bf:15,128|FS:0,0|Pn:XY|WCO:0.000,0.000,0.000>")
    assert s.state == "Idle" and s.mpos == (1.0, 2.5, 0.0) and s.buffer == (15, 128)
    assert s.feed == 0 and s.spindle == 0 and s.pins == "XY" and not s.door_open


def test_status_substate_and_door():
    s = P.parse_status("<Door:1|MPos:0.000,0.000,0.000|FS:0,0|Pn:D>")
    assert s.state == "Door" and s.substate == 1 and s.door_open
    s = P.parse_status("<Hold:0|WPos:5.000,5.000,0.000|F:1200|Ov:100,100,100|A:S>")
    assert s.state == "Hold" and s.wpos == (5.0, 5.0, 0.0) and s.feed == 1200 and s.overrides == (100, 100, 100)
    assert s.accessories == "S"


def test_door_pin_without_door_state():
    assert P.parse_status("<Idle|MPos:0,0,0|Pn:D>").door_open


def test_status_rejects_grbl09_and_garbage():
    with pytest.raises(P.ProtocolError):
        P.parse_status("<Idle,MPos:0.000,0.000,0.000,WPos:0.000,0.000,0.000>")
    with pytest.raises(P.ProtocolError):
        P.parse_status("<Flying|MPos:0,0,0>")
    with pytest.raises(P.ProtocolError):
        P.parse_status("ok")


def test_classify():
    assert P.classify("ok") == ("ok", None)
    assert P.classify("error:22") == ("error", 22)
    assert P.classify("ALARM:3") == ("alarm", 3)
    assert P.classify("Grbl 1.1f ['$' for help]") == ("banner", "1.1f")
    assert P.classify("[MSG:'$H'|'$X' to unlock]") == ("msg", "'$H'|'$X' to unlock")
    assert P.classify("$32=1") == ("setting", ("32", "1"))
    assert P.classify("[GC:G0 G54]")[0] == "feedback"
    assert P.classify(">G54G20:ok") == ("startup_echo", "G54G20")
    assert P.classify("")[0] == "empty"


def test_settings_numbers_and_names():
    s = P.parse_settings(["$0=10", "$11=0.010", "$32=1", "$130=381.000", "$Laser/Mode=1", "ok"])
    assert s[0] == 10 and s[11] == 0.01 and s[32] == 1 and s[130] == 381.0 and s["Laser/Mode"] == 1


def test_build_info():
    bi = P.parse_build_info(["[VER:1.1f.20220810:CV40]", "[OPT:VNMZL+,35,1024]", "ok"])
    assert bi.version == "1.1f" and bi.build_date == "20220810" and bi.user_string == "CV40"
    assert bi.options == "VNMZL+" and bi.block_buffer == 35 and bi.rx_buffer == 1024
    assert bi.is_grbl_11 and bi.door_input_compiled is True
    bi = P.parse_build_info(["[VER:1.1h.20190825:]", "[OPT:V,15,128]"])
    assert bi.door_input_compiled is False
    assert P.parse_build_info([]).door_input_compiled is None


def test_params_gcode_state_startup():
    p = P.parse_params(["[G54:1.000,2.000,0.000]", "[TLO:0.000]", "[PRB:0.000,0.000,0.000:1]"])
    assert p["G54"] == (1.0, 2.0, 0.0) and p["TLO"] == (0.0,) and p["PRB"] == ((0.0, 0.0, 0.0), True)
    assert P.parse_gcode_state(["[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]"])[6] == "M5"
    assert P.parse_startup_lines(["$N0=G21", "$N1="]) == {0: "G21", 1: ""}
