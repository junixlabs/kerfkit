import io
import json

from kerfkit.pilot.mcp_server import PilotServer, serve
from kerfkit.pilot.transport.fake import FakeGrbl

READ_ONLY_TOOLS = {"list_ports", "connect", "status", "read_settings", "explain_settings", "run_doctor",
                   "generate_test_grid", "list_wizards", "run_wizard", "stop"}


def rpc(server, method, params=None, mid=1):
    return server.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def call(server, name, args=None):
    res = rpc(server, "tools/call", {"name": name, "arguments": args or {}})
    r = res["result"]
    return r["isError"], r["content"][0]["text"]


def sim_server(**kw):
    fakes = []

    def factory(port):
        f = FakeGrbl.demo()
        fakes.append(f)
        return f
    s = PilotServer(transport_factory=factory, **kw)
    return s, fakes


def test_initialize_and_list_read_only():
    s, _ = sim_server()
    init = rpc(s, "initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert init["serverInfo"]["name"] == "kerfkit-pilot" and "read-only" in init["instructions"]
    names = {t["name"] for t in rpc(s, "tools/list")["result"]["tools"]}
    assert names == READ_ONLY_TOOLS
    for t in rpc(s, "tools/list")["result"]["tools"]:
        assert t["description"] and t["inputSchema"]["additionalProperties"] is False
        assert t["annotations"]["readOnlyHint"] is (t["name"] != "stop")


def test_connect_status_settings_explain_doctor(tmp_path):
    s, fakes = sim_server()
    err, txt = call(s, "connect", {"port": "sim", "profile": "falcon-a1"})
    assert not err and json.loads(txt)["firmware"]["version"] == "1.1f"
    err, txt = call(s, "status")
    assert not err and json.loads(txt)["status"]["state"] == "Idle"
    err, txt = call(s, "read_settings")
    assert json.loads(txt)["settings"]["$32"] == 1
    err, txt = call(s, "explain_settings", {"only": ["$32", "130"]})
    rows = json.loads(txt)["settings"]
    assert [r["setting"] for r in rows] == ["$32", "$130"]
    err, txt = call(s, "run_doctor")
    rep = json.loads(txt)
    assert not err and rep["profile"] == "creality-falcon-a1-10w"
    # nothing but read-only bytes ever reached the simulator
    sent = b"".join(fakes[0].received)
    for line in sent.split(b"\n"):
        assert line.strip(b"?") in (b"", b"$$", b"$I", b"$#", b"$G", b"$N"), line
    assert not fakes[0].fired


def test_explain_pasted_dump_without_machine():
    s, _ = sim_server()
    err, txt = call(s, "explain_settings", {"settings_text": "$32=0\n$30=1000\n", "profile": "falcon-a1"})
    rows = json.loads(txt)["settings"]
    assert next(r for r in rows if r["setting"] == "$32")["verdict"] == "fail"


def test_grid_files(tmp_path):
    s, _ = sim_server(out_dir=str(tmp_path))
    call(s, "connect", {"port": "sim"})
    err, txt = call(s, "generate_test_grid", {"powers_percent": [10, 20], "speeds_mm_min": [1500],
                                              "kerf_sheet_thickness_mm": 3})
    assert not err, txt
    files = json.loads(txt)["files"]
    assert set(files) == {"gcode", "svg", "kerf_sheet_svg"}
    assert (tmp_path / "test-grid.gcode").read_text().startswith("; kerfkit pilot test grid")
    err, txt = call(s, "generate_test_grid", {"powers_percent": [10], "speeds_mm_min": [1], "output_basename":
                                              "../x"})
    assert err


def test_errors_are_results():
    s, _ = sim_server()
    err, txt = call(s, "status")
    assert err and "not connected" in txt
    err, txt = call(s, "connect", {"port": "sim", "confirm": True})
    assert err and "unknown argument" in txt
    assert rpc(s, "tools/call", {"name": "run_job", "arguments": {}})["error"]["code"] == -32602
    assert rpc(s, "nope")["error"]["code"] == -32601


def test_stdio_roundtrip():
    s, _ = sim_server()
    inp = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"tools/list"}\nnot json\n'
                      '{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    out = io.StringIO()
    serve(s, inp, out)
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert len(lines) == 2 and lines[1]["error"]["code"] == -32700


def test_docs_are_fresh():
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, str(root / "scripts" / "gen_pilot_tool_docs.py"), "--check"], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
