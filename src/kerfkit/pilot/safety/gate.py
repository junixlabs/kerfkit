"""The safety gate: the only way bytes reach a controller.

Rule 1: read-only is the default, enforced here, in code, with an allowlist. Anything else raises Refused before a
single byte reaches the transport.

Rule 2: stopping is always allowed, starting never is: feed hold `!` and soft reset 0x18 pass in every mode.

    allowed lines (read-only):  $$  $I  $#  $G  $N
    allowed real-time bytes:    ?  (status)   !  (feed hold)   0x18 (soft reset)

Never allowed in read-only mode: M3/M4/S (laser on), G0-G3 (motion), $J= (jog), $H (home), $X (unlock), $RST,
any $n=value (settings write), ~ (cycle start/resume), and any line with control characters or embedded newlines.
"""
from __future__ import annotations

READ_ONLY_COMMANDS = ("$$", "$I", "$#", "$G", "$N")
STATUS_QUERY = b"?"
FEED_HOLD = b"!"
SOFT_RESET = b"\x18"
STOP_BYTES = (FEED_HOLD, SOFT_RESET)
REALTIME_ALLOWED = (STATUS_QUERY, FEED_HOLD, SOFT_RESET)


class Refused(PermissionError):
    """The gate would not send this. Nothing was written to the controller."""

    def __init__(self, what, reason: str):
        self.what = what
        self.reason = reason
        super().__init__(f"refused {what!r}: {reason}")


def _clean(line) -> str:
    if not isinstance(line, str):
        raise Refused(line, "only text lines can be sent")
    if any(ord(c) < 32 or ord(c) > 126 for c in line):
        raise Refused(line, "control, line-break or non-ASCII characters are not allowed in a line")
    return line.strip()


class Gate:
    """Read-only gate. Job programs (frame, run) are added by later layers and still pass through check_line."""

    mode = "readonly"

    def __init__(self, audit=None):
        self.audit = audit

    def _refuse(self, what, reason):
        exc = Refused(what, reason)
        if self.audit is not None:
            self.audit.write("refused", what=str(what), reason=reason, mode=self.mode)
        raise exc

    def check_line(self, line) -> bytes:
        """Exact bytes to send for this line, or Refused."""
        try:
            s = _clean(line)
        except Refused as exc:
            self._refuse(exc.what, exc.reason)
        u = s.upper()
        if u in READ_ONLY_COMMANDS:
            return (u + "\n").encode("ascii")
        self._refuse(line, "read-only mode allows only $$, $I, $#, $G and $N")

    def check_realtime(self, b: bytes) -> bytes:
        if b in REALTIME_ALLOWED:
            return b
        self._refuse(b, "only ? (status), ! (feed hold) and 0x18 (reset) real-time bytes are allowed")
