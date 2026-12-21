import json

from conftest import EXAMPLES

from kerfkit.cli import main
from kerfkit.mcp_server import handle


def test_cli_check_exit_codes(capsys):
    assert main(["check", str(EXAMPLES / "box-side-3mm.svg")]) == 0
    assert main(["check", str(EXAMPLES / "messy-panel.svg")]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_kerf_test_checks_gauge_at_its_supplied_kerf(tmp_path, capsys):
    gauge = str(tmp_path / "gauge.svg")
    assert main(["gauge", "-o", gauge, "--thickness", "2.8", "--kerf", "0.12"]) == 0
    capsys.readouterr()
    args = ["check", gauge, "--profile", "kerf-test", "--thickness", "2.8", "--json"]

    assert main([*args, "--kerf", "0.12"]) == 0
    report = json.loads(capsys.readouterr().out)
    slot = next(c for c in report["checks"] if c["id"] == "slot-width")
    assert slot["metrics"]["found"] == 5
    assert slot["metrics"]["expected_mm"] == [2.58, 2.63, 2.68, 2.73, 2.78]

    # #26: a gauge drawn for 0.12 still measures a 0.15 kerf (2.65 mm is on its ladder) ...
    assert main([*args, "--kerf", "0.15"]) == 0
    report = json.loads(capsys.readouterr().out)
    slot = next(c for c in report["checks"] if c["id"] == "slot-width")
    assert slot["status"] == "pass" and slot["metrics"]["ladder"]["notches"] == 5
    # ... but not a 0.4 kerf: 2.4 mm is off the gauge
    assert main([*args, "--kerf", "0.4"]) == 1
    report = json.loads(capsys.readouterr().out)
    slot = next(c for c in report["checks"] if c["id"] == "slot-width")
    assert slot["status"] == "fail" and "does not cover 2.4 mm" in slot["message"]


def test_kerf_test_without_kerf_keeps_legacy_ladder(tmp_path, capsys):
    gauge = str(tmp_path / "gauge.svg")
    assert main(["gauge", "-o", gauge, "--thickness", "3", "--kerf", "0.1"]) == 0
    capsys.readouterr()
    assert main(["check", gauge, "--profile", "kerf-test", "--thickness", "3", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    slot = next(c for c in report["checks"] if c["id"] == "slot-width")
    assert slot["metrics"]["expected_mm"] == [2.7, 2.75, 2.8, 2.85, 2.9, 2.95, 3.0]


def test_cli_fix_and_slot(tmp_path, capsys):
    out = tmp_path / "f.svg"
    assert main(["fix", str(EXAMPLES / "messy-panel.svg"), "-o", str(out)]) == 0
    assert out.exists()
    assert main(["slot", "--thickness", "3", "--kerf", "0.15", "--json"]) == 0
    assert '"draw_slot_mm": 2.85' in capsys.readouterr().out
    assert main(["kerf", "square", "20.16", "19.84"]) == 0


def rpc(method, params=None, mid=1):
    return handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def test_mcp_roundtrip(tmp_path):
    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
    assert init["result"]["serverInfo"]["name"] == "kerfkit"
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = {t["name"] for t in rpc("tools/list")["result"]["tools"]}
    assert {"check_laser_file", "fix_laser_svg", "slot_width", "kerf_from_test", "refit_slots",
            "make_slot_gauge", "make_test_sheet"} == tools
    r = rpc("tools/call", {"name": "check_laser_file", "arguments": {"path": str(EXAMPLES / "messy-panel.svg")}})
    rep = json.loads(r["result"]["content"][0]["text"])
    assert rep["pass"] is False
    out = tmp_path / "fixed.svg"
    r = rpc("tools/call", {"name": "fix_laser_svg", "arguments": {"path": str(EXAMPLES / "messy-panel.svg"),
                                                                 "output_path": str(out)}})
    assert not r["result"]["isError"] and out.exists()
    r = rpc("tools/call", {"name": "slot_width", "arguments": {"thickness_mm": 3, "kerf_mm": 0.15}})
    assert json.loads(r["result"]["content"][0]["text"])["draw_slot_mm"] == 2.85
    r = rpc("tools/call", {"name": "check_laser_file", "arguments": {"svg": "<svg"}})
    assert r["result"]["isError"]
    assert "error" in rpc("nope/nope")


def test_cli_fix_on_dxf_and_bad_dxf_give_no_traceback(tmp_path, capsys):
    ezdxf = __import__("pytest").importorskip("ezdxf")
    d = ezdxf.new()
    d.header["$INSUNITS"] = 4
    d.modelspace().add_lwpolyline([(0, 0), (40, 0), (40, 30), (0, 30)], close=True, dxfattribs={"layer": "CUT"})
    f = tmp_path / "p.dxf"
    d.saveas(f)
    assert main(["fix", str(f), "-o", str(tmp_path / "p.svg")]) == 0
    assert "40.0 x 30.0 mm" in capsys.readouterr().out
    bad = tmp_path / "bad.dxf"
    bad.write_text("<svg/>")
    assert main(["fix", str(bad), "-o", str(tmp_path / "b.svg")]) == 2
    err = capsys.readouterr().err
    assert err.startswith("kerfkit:") and "Traceback" not in err


def test_cli_missing_ezdxf_is_one_line(tmp_path, capsys, monkeypatch):
    import builtins
    real = builtins.__import__

    def no_ezdxf(name, *a, **kw):
        if name == "ezdxf" or name.startswith("ezdxf."):
            raise ImportError("no ezdxf")
        return real(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", no_ezdxf)
    f = tmp_path / "p.dxf"
    f.write_text("0\nEOF\n")
    assert main(["check", str(f)]) == 2
    err = capsys.readouterr().err
    assert "pip install 'kerfkit[dxf]'" in err and err.count("\n") == 1


def test_gauge_keeps_kerf_test_under_a_kit_profile(tmp_path, capsys):
    gauge = str(tmp_path / "gauge.svg")
    assert main(["gauge", "-o", gauge, "--thickness", "3", "--kerf", "0.1"]) == 0
    capsys.readouterr()
    kit = ["check", gauge, "--profile", "box", "--thickness", "3", "--kerf", "0.1", "--json"]
    assert main(kit) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["profile"] == "kerf-test" and "box" in report["profile_note"]
    slot = next(c for c in report["checks"] if c["id"] == "slot-width")
    assert slot["metrics"]["expected_mm"] == [2.8, 2.85, 2.9, 2.95, 3.0]

    assert main([*kit, "--no-auto-gauge"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["profile"] == "box" and "profile_note" not in report


def test_gauge_found_by_name_without_the_marker(tmp_path, capsys):
    src = tmp_path / "g.svg"
    assert main(["gauge", "-o", str(src), "--thickness", "3", "--kerf", "0.1"]) == 0
    capsys.readouterr()
    text = "\n".join(line for line in src.read_text().splitlines() if "kerfkit slot gauge" not in line)
    plain, named = tmp_path / "plain.svg", tmp_path / "slot-gauge-3mm.svg"
    plain.write_text(text)
    named.write_text(text)
    args = ["--profile", "box", "--thickness", "3", "--kerf", "0.1"]
    assert main(["check", str(plain), *args]) == 1
    assert main(["check", str(named), *args]) == 0
