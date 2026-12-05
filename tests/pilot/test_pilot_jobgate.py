"""The armed-program side of the gate: only the next line of the armed program, never without authorization."""
import time

import pytest

from kerfkit.pilot.job.frame import frame_lines
from kerfkit.pilot.job.gcode import parse_program
from kerfkit.pilot.safety.gate import Authorization, Gate, Refused

from .helpers import JOB


def test_frame_ticket_in_order_only():
    g = Gate()
    lines = frame_lines((0, 0, 10, 10), 1000)
    g.arm_frame(lines)
    assert g.mode == "frame"
    with pytest.raises(Refused):
        g.check_line(lines[1])            # out of order
    for ln in lines:
        assert g.check_line(ln) == (ln + "\n").encode()
    with pytest.raises(Refused):
        g.check_line("G1 X0 Y0")          # program is over
    g.disarm()
    assert g.mode == "readonly"


@pytest.mark.parametrize("bad", ["M3 S0", "G1 X1 S10", "M4 S0", "$H", "G2 X1 Y1 I1 J0", "G28"])
def test_frame_refuses_laser_or_other_words(bad):
    with pytest.raises(Refused):
        Gate().arm_frame(["G21", bad])


def test_frame_dot_needs_cap():
    Gate().arm_frame(["M4 S5", "G1 X1 F100 S5"], max_s=5)
    with pytest.raises(Refused):
        Gate().arm_frame(["M4 S6", "G1 X1 F100 S6"], max_s=5)


def test_job_needs_gate_issued_authorization():
    p = parse_program(JOB)
    g = Gate()
    forged = Authorization(p.sha256, 1000, time.monotonic() + 60, "0" * 32)
    with pytest.raises(Refused):
        g.arm_job(p.lines, p.sha256, forged)
    with pytest.raises(Refused):
        g.arm_job(p.lines, p.sha256, None)
    other = g.issue_authorization("f" * 64, 1000)
    with pytest.raises(Refused):
        g.arm_job(p.lines, p.sha256, other)
    expired = g.issue_authorization(p.sha256, 1000, ttl=-1)
    with pytest.raises(Refused):
        g.arm_job(p.lines, p.sha256, expired)
    low = g.issue_authorization(p.sha256, 100)          # S300 in the job is above this cap
    with pytest.raises(Refused):
        g.arm_job(p.lines, p.sha256, low)
    ok = g.issue_authorization(p.sha256, 600)
    g.arm_job(p.lines, p.sha256, ok)
    assert g.mode == "job"
    g.disarm()
    with pytest.raises(Refused):                          # single use
        g.arm_job(p.lines, p.sha256, ok)


def test_job_lines_must_match():
    p = parse_program(JOB)
    g = Gate()
    g.arm_job(p.lines, p.sha256, g.issue_authorization(p.sha256, 600))
    with pytest.raises(Refused):
        g.check_line("G1 X99 Y99 F100 S600")
    for ln in p.lines:
        g.check_line(ln)
