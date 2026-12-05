import pytest

from kerfkit.pilot.link import GrblError, GrblLink, LinkTimeout
from kerfkit.pilot.machine import open_link, snapshot
from kerfkit.pilot.safety.audit import AuditLog
from kerfkit.pilot.transport.base import TransportLost
from kerfkit.pilot.transport.fake import FakeGrbl


def test_snapshot_from_sim():
    link = open_link("sim")
    snap = snapshot(link)
    link.close()
    assert snap["banner"] == "1.1f"
    assert snap["status"].state == "Idle"
    assert snap["build_info"].is_grbl_11
    assert snap["settings"][32] == 1 and snap["settings"][130] == 200.0
    assert "G54" in snap["params"] and "M5" in snap["gcode_state"]
    assert not snap["errors"]


def test_every_byte_logged(tmp_path):
    audit = AuditLog(tmp_path / "s.jsonl")
    link = GrblLink(FakeGrbl(), audit=audit)
    link.wait_banner(1)
    link.settings()
    link.status()
    link.close()
    recs = audit.records()
    tx = [r["data"] for r in recs if r["kind"] == "tx"]
    assert tx == ["$$\n", "?"]
    assert any(r["kind"] == "rx" and r["data"] == "ok" for r in recs)


def test_grbl_error_raised():
    fake = FakeGrbl()
    fake.errors_on["$G"] = 3
    link = GrblLink(fake)
    with pytest.raises(GrblError) as e:
        link.gcode_state()
    assert e.value.code == 3
    link.close()


def test_silent_controller_times_out():
    fake = FakeGrbl()
    fake.go_silent()
    link = GrblLink(fake, timeout=0.3)
    with pytest.raises(LinkTimeout):
        link.settings()
    with pytest.raises(LinkTimeout):
        link.status(timeout=0.3)
    link.close()


def test_lost_cable():
    fake = FakeGrbl()
    link = GrblLink(fake)
    fake.drop()
    with pytest.raises(TransportLost):
        link.settings()
    assert link.lost
    link.emergency_stop("test")  # must not raise
    link.close()


def test_alarm_remembered():
    fake = FakeGrbl()
    link = GrblLink(fake)
    fake.inject_alarm(9)
    st = link.status()
    assert st.alarm and link.last_alarm == 9
    link.close()


def test_emergency_stop_sends_hold_then_reset():
    fake = FakeGrbl()
    link = GrblLink(fake)
    link.emergency_stop("test")
    assert fake.realtime[-2:] == ["!", "reset"]
    link.close()
