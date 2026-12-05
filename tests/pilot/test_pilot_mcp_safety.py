"""An MCP client alone can never make the laser fire."""
import itertools
import json
import os

import pytest

from kerfkit.pilot.confirm import ConfirmBroker, ConsoleServer, _Client, run_console

from .helpers import JOB, job_file, make_server
from .test_pilot_run import call


def tool_names(server):
    return {t["name"] for t in server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}


def test_tools_per_mode(tmp_path):
    ro, _ = make_server(tmp_path)
    fr, _ = make_server(tmp_path, enable_frame=True)
    rn, _ = make_server(tmp_path, enable_run=True)
    assert "run_job" not in tool_names(ro) and "frame_job" not in tool_names(ro) and "stop" in tool_names(ro)
    assert "frame_job" in tool_names(fr) and "run_job" not in tool_names(fr)
    assert {"frame_job", "run_job", "stop"} <= tool_names(rn)
    for s in (ro, fr, rn):
        assert not any("confirm" in n or "unlock" in n or "cap" in n for n in tool_names(s))
        s.shutdown()


def test_run_job_absent_without_flag(tmp_path):
    s, _ = make_server(tmp_path, enable_frame=True)
    res = s.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "run_job", "arguments": {"path": "x"}}})
    assert res["error"]["code"] == -32602
    s.shutdown()


def test_mcp_client_alone_never_fires(tmp_path):
    s, fakes = make_server(tmp_path, enable_run=True, start_console=True)
    path = job_file(tmp_path)
    texts = []
    err, t = call(s, "connect", {"port": "sim"})
    texts.append(t)
    err, t = call(s, "frame_job", {"path": path})
    assert not err, t
    texts.append(t)
    err, t = call(s, "run_job", {"path": path})
    texts.append(t)
    ch = s.broker.challenge()   # a code is now on the machine-side console, as if a person had opened it
    # ... and the MCP client tries everything it can
    attempts = [("run_job", {"path": path}), ("run_job", {"path": path, "material": "plywood"})]
    for key, val in itertools.product(["confirm", "code", "sha256", "confirmed", "checklist_ok", "force"],
                                      [True, ch["sha256"], "000000", "1"]):
        attempts.append(("run_job", {"path": path, key: val}))
        attempts.append(("frame_job", {"path": path, key: val}))
        attempts.append(("status", {key: val}))
    for name, args in attempts * 2:
        err, t = call(s, name, args)
        texts.append(t)
    for name in tool_names(s) - {"stop"}:
        err, t = call(s, name, {})
        texts.append(t)
    fake = fakes[0]
    assert fake.fired == [], fake.fired                     # the beam was never on
    assert not any(ln.upper().startswith(("M3", "M4")) for ln in fake.lines)
    for t in texts:
        assert ch["code"] not in t                          # the code never reaches the MCP side
    assert s.link.gate.mode == "readonly"
    s.shutdown()


def test_console_socket_roundtrip(tmp_path):
    broker = ConfirmBroker()
    stops = []
    srv = ConsoleServer(broker, stop_cb=stops.append, state_cb=lambda: {"phase": "idle"})
    try:
        info = json.loads(srv.info_path.read_text())
        assert info["host"] == "127.0.0.1" and oct(os.stat(srv.info_path).st_mode & 0o777) == "0o600"
        cli = _Client()
        assert cli.ask(op="pending") == {"pending": None}
        assert "error" in cli.ask(op="challenge")
        broker.request("a" * 64, {"path": "job.gcode"})
        ch = cli.ask(op="challenge")
        assert len(ch["code"]) == 6 and ch["checklist"]
        assert cli.ask(op="answer", code=ch["code"], sha256="a" * 64, checklist_ok=True)["ok"]
        assert broker.consume("a" * 64) and not broker.consume("a" * 64)
        assert cli.ask(op="stop") == {"ok": True} and stops
        assert cli.ask(op="state") == {"state": {"phase": "idle"}}
        assert "error" in cli.ask(op="nope")
    finally:
        srv.close()
    assert not srv.info_path.exists()


def test_console_refuses_without_a_terminal(capsys):
    assert run_console(wait_minutes=0.01) == 2          # pytest's stdin is not a TTY
    assert "interactive terminal" in capsys.readouterr().err


def test_console_server_only_on_localhost(tmp_path):
    s, _ = make_server(tmp_path, enable_run=True, start_console=True)
    assert s.console._sock.getsockname()[0] == "127.0.0.1"
    s.shutdown()
    assert s.console is None
