"""Shared fixtures for the gated job path. Settings here are test values for the simulator, not machine values."""
import time

from kerfkit.pilot.mcp_server import PilotServer
from kerfkit.pilot.profiles import Caps
from kerfkit.pilot.transport.fake import FakeGrbl

SIM_SETTINGS = {32: 1, 30: 1000, 130: 300.0, 131: 200.0, 110: 6000.0, 111: 6000.0, 120: 500.0, 121: 500.0}

JOB = """; small test job
G21
G90
M4 S0
G0 X10 Y10
G1 X40 Y10 F1200 S300
G1 X40 Y30
G2 X30 Y40 I-10 J0
G1 X10 Y10
M5 S0
"""


def make_server(tmp_path, settings=None, caps=None, fake_kwargs=None, **kw):
    fakes = []

    def factory(port):
        f = FakeGrbl(settings={**SIM_SETTINGS, **(settings or {})}, **(fake_kwargs or {}))
        fakes.append(f)
        return f
    kw.setdefault("start_console", False)
    s = PilotServer(transport_factory=factory, out_dir=str(tmp_path), watchdog_period=0.05, stale_after=0.5,
                    caps=caps or Caps(max_power_percent=60, max_minutes=10, frame_freshness_minutes=10,
                                      confirm_valid_seconds=120), **kw)
    return s, fakes


def job_file(tmp_path, text=JOB, name="job.gcode"):
    p = tmp_path / name
    p.write_text(text)
    return str(p)


def confirm_at_console(server, checklist_ok=True):
    """What a person does in `kerfkit pilot console`: read the code shown there and type it back."""
    ch = server.broker.challenge()
    return server.broker.answer(ch["code"], ch["sha256"], checklist_ok)


def wait_done(server, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.controller.state()["phase"] in ("done", "aborted"):
            return server.controller.state()
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {server.controller.state()}")
