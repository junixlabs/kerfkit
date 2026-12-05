"""The safety gate: the only way bytes reach a controller.

Rule 1: read-only is the default, enforced here, in code, with an allowlist. Anything else raises Refused before a
single byte reaches the transport.

Rule 2: stopping is always allowed, starting never is: feed hold `!` and soft reset 0x18 pass in every mode.

    allowed lines (read-only):  $$  $I  $#  $G  $N
    allowed real-time bytes:    ?  (status)   !  (feed hold)   0x18 (soft reset)

Never allowed in read-only mode: M3/M4/S (laser on), G0-G3 (motion), $J= (jog), $H (home), $X (unlock), $RST,
any $n=value (settings write), ~ (cycle start/resume), and any line with control characters or embedded newlines.

Beyond read-only, the gate can be armed with exactly one program at a time, and then lets through only that
program's next line, in order:

- a frame program (laser off: M5 and S0; at most a dim dot when the owner allowed one), built by job/frame.py;
- a job program, only with an Authorization the gate itself issued for that program's hash, which the job
  controller asks for only after every run check passed (fresh frame, confirmation typed at the machine, caps).

Every armed line is re-checked here: no `$` commands, no real-time characters, no M3, no S above the ticket's cap.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass

READ_ONLY_COMMANDS = ("$$", "$I", "$#", "$G", "$N")
STATUS_QUERY = b"?"
FEED_HOLD = b"!"
SOFT_RESET = b"\x18"
STOP_BYTES = (FEED_HOLD, SOFT_RESET)
REALTIME_ALLOWED = (STATUS_QUERY, FEED_HOLD, SOFT_RESET)

_WORD = re.compile(r"([A-Z])([-+]?\d*\.?\d+)")
FRAME_WORDS = {"G": {0, 1, 21, 90}, "M": {4, 5}}
JOB_G = {0, 1, 2, 3, 17, 21, 90, 91, 94}
JOB_M = {2, 4, 5, 7, 8, 9, 30}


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


def line_problem(line: str, kind: str, max_s: float, allow_m4: bool = True) -> str | None:
    """Why this program line may not be sent, or None. Independent of the parser in job/gcode.py on purpose."""
    u = line.upper()
    if not u or u.startswith("$") or any(c in u for c in "?!~%"):
        return "system commands, real-time characters and empty lines are not allowed in a program"
    rest = _WORD.sub("", u).replace(" ", "")
    if rest:
        return f"unexpected characters {rest!r}"
    for letter, val in _WORD.findall(u):
        v = float(val)
        if letter == "M":
            allowed = FRAME_WORDS["M"] if kind == "frame" else JOB_M
            if v == 3:
                return "M3 (constant power) is never sent; use M4"
            if v not in allowed or (v == 4 and not allow_m4):
                return f"M{val} is not allowed in a {kind} program"
        elif letter == "G":
            allowed = FRAME_WORDS["G"] if kind == "frame" else JOB_G
            if v not in allowed:
                return f"G{val} is not allowed in a {kind} program"
        elif letter == "S":
            if v > max_s + 1e-9:
                return f"S{val} is above this program's cap S{max_s:g}"
        elif letter not in ("X", "Y", "F", "I", "J"):
            return f"word {letter} is not allowed"
    return None


@dataclass(frozen=True)
class Authorization:
    sha256: str
    max_s: float
    expires: float          # monotonic time
    nonce: str


class _Ticket:
    def __init__(self, kind: str, lines: list[str], max_s: float, sha256: str | None = None):
        self.kind, self.lines, self.max_s, self.sha256 = kind, lines, max_s, sha256
        self.pos = 0


class Gate:
    def __init__(self, audit=None):
        self.audit = audit
        self._lock = threading.Lock()
        self._ticket: _Ticket | None = None
        self._issued: dict[str, Authorization] = {}

    @property
    def mode(self) -> str:
        t = self._ticket
        return "readonly" if t is None else t.kind

    def _refuse(self, what, reason):
        if self.audit is not None:
            self.audit.write("refused", what=str(what), reason=reason, mode=self.mode)
        raise Refused(what, reason)

    # --- arming ----------------------------------------------------------------------------------------------------
    def arm_frame(self, lines: list[str], max_s: float = 0.0) -> None:
        """Arm a laser-off frame program (max_s > 0 only for a dim positioning dot the owner allowed)."""
        for ln in lines:
            p = line_problem(_clean(ln), "frame", max_s, allow_m4=max_s > 0)
            if p:
                self._refuse(ln, p)
        with self._lock:
            if self._ticket is not None:
                self._refuse("frame", f"a {self._ticket.kind} program is already armed")
            self._ticket = _Ticket("frame", [ln.strip().upper() for ln in lines], max_s)
        if self.audit is not None:
            self.audit.write("armed", program="frame", lines=len(lines), max_s=max_s)

    def issue_authorization(self, sha256: str, max_s: float, ttl: float = 15.0) -> Authorization:
        """Called by the job controller after every run check passed. Single use, short-lived."""
        auth = Authorization(sha256, float(max_s), time.monotonic() + ttl, secrets.token_hex(16))
        with self._lock:
            self._issued[auth.nonce] = auth
        return auth

    def arm_job(self, lines: list[str], sha256: str, auth: Authorization) -> None:
        with self._lock:
            issued = self._issued.pop(getattr(auth, "nonce", None), None)
        if issued is None or issued != auth:
            self._refuse(sha256, "no valid authorization for this job")
        if auth.sha256 != sha256:
            self._refuse(sha256, "the authorization is for a different job")
        if time.monotonic() > auth.expires:
            self._refuse(sha256, "the authorization expired")
        for ln in lines:
            p = line_problem(_clean(ln), "job", auth.max_s)
            if p:
                self._refuse(ln, p)
        with self._lock:
            if self._ticket is not None:
                self._refuse("job", f"a {self._ticket.kind} program is already armed")
            self._ticket = _Ticket("job", [ln.strip().upper() for ln in lines], auth.max_s, sha256)
        if self.audit is not None:
            self.audit.write("armed", program="job", sha256=sha256, lines=len(lines), max_s=auth.max_s)

    def disarm(self) -> None:
        with self._lock:
            t, self._ticket = self._ticket, None
        if t is not None and self.audit is not None:
            self.audit.write("disarmed", program=t.kind, sent=t.pos, total=len(t.lines))

    # --- checking --------------------------------------------------------------------------------------------------
    def check_line(self, line) -> bytes:
        """Exact bytes to send for this line, or Refused."""
        try:
            s = _clean(line)
        except Refused as exc:
            self._refuse(exc.what, exc.reason)
        u = s.upper()
        if u in READ_ONLY_COMMANDS:
            return (u + "\n").encode("ascii")
        with self._lock:
            t = self._ticket
            if t is not None and t.pos < len(t.lines) and u == t.lines[t.pos]:
                p = line_problem(u, t.kind, t.max_s, allow_m4=(t.kind == "job" or t.max_s > 0))
                if p is None:
                    t.pos += 1
                    return (u + "\n").encode("ascii")
                reason = p
            elif t is not None:
                reason = f"not the next line of the armed {t.kind} program"
            else:
                reason = "read-only mode allows only $$, $I, $#, $G and $N"
        self._refuse(line, reason)

    def check_realtime(self, b: bytes) -> bytes:
        if b in REALTIME_ALLOWED:
            return b
        self._refuse(b, "only ? (status), ! (feed hold) and 0x18 (reset) real-time bytes are allowed")
