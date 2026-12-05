"""The read-only gate: every forbidden command is refused before any byte reaches the transport."""
import pytest

from kerfkit.pilot.link import GrblLink
from kerfkit.pilot.safety.gate import Gate, Refused
from kerfkit.pilot.transport.fake import FakeGrbl

FORBIDDEN = [
    "M3", "M3 S1000", "M4 S1", "m4 s1", "S1000", "G0 X10", "G1 X10 F100", "G2 X1 Y1 I1", "g1x1",
    "$H", "$X", "$J=G91 X10 F1000", "$32=1", "$30=1000", "$RST=*", "$RST=$", "$RST=#", "$SLP", "$C",
    "$$\nM3 S1000", "$I\rG1 X1", "$$ M3", "~", "!", "?", "", "   ", "$N0=M3 S1000", "$#=1", "\x18",
    "$$\x00", "$É", 42, None, b"$$",
]


@pytest.mark.parametrize("cmd", FORBIDDEN)
def test_forbidden_lines_refused_and_nothing_written(cmd):
    fake = FakeGrbl()
    link = GrblLink(fake)
    before = list(fake.received)
    with pytest.raises(Refused):
        link.command(cmd)
    assert fake.received == before
    assert not fake.fired
    link.close()


@pytest.mark.parametrize("cmd", ["$$", "$I", "$#", "$G", "$N", " $$ ", "$i", "$g"])
def test_allowlist(cmd):
    assert Gate().check_line(cmd) == (cmd.strip().upper() + "\n").encode()


@pytest.mark.parametrize("b", [b"~", b"\x85", b"\x99", b"\x9e", b"\xa0", b"x", b"??", b"!\x18"])
def test_realtime_refused(b):
    with pytest.raises(Refused):
        Gate().check_realtime(b)


@pytest.mark.parametrize("b", [b"?", b"!", b"\x18"])
def test_realtime_allowed(b):
    assert Gate().check_realtime(b) == b


def test_refusals_are_audited():
    from kerfkit.pilot.safety.audit import NullAudit
    a = NullAudit()
    g = Gate(a)
    with pytest.raises(Refused):
        g.check_line("M3 S1")
    assert a.records()[-1]["kind"] == "refused"
