"""Parse what a GRBL 1.1 controller says: status reports (`?`), settings (`$$`), build info (`$I`), parameters (`$#`),
parser state (`$G`), startup lines (`$N`), `ok`, `error:N`, `ALARM:N`, `[MSG:...]` and the welcome banner.

Reference: https://github.com/gnea/grbl/wiki/Grbl-v1.1-Interface (message formats).
Everything here is pure parsing: no I/O, no side effects.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

STATES = ("Idle", "Run", "Hold", "Jog", "Alarm", "Door", "Check", "Home", "Sleep")

_BANNER = re.compile(r"^Grbl\s+(\S+)\s*\[.*\]\s*$")
_SETTING = re.compile(r"^\$(\d+|[A-Za-z][\w/]*)\s*=\s*(.*?)\s*(?:\(.*\))?$")
_STARTUP = re.compile(r"^\$N(\d+)\s*=\s*(.*)$")


class ProtocolError(ValueError):
    """A line that should have parsed did not."""


def _floats(s: str) -> tuple[float, ...]:
    try:
        return tuple(float(x) for x in s.split(","))
    except ValueError as exc:
        raise ProtocolError(f"bad number list: {s!r}") from exc


@dataclass
class Status:
    """One real-time status report, e.g. `<Idle|MPos:0.000,0.000,0.000|FS:0,0|WCO:0.000,0.000,0.000>`."""
    state: str
    substate: int | None = None
    mpos: tuple[float, ...] | None = None
    wpos: tuple[float, ...] | None = None
    wco: tuple[float, ...] | None = None
    feed: float | None = None
    spindle: float | None = None
    buffer: tuple[int, int] | None = None
    line_number: int | None = None
    pins: str = ""
    overrides: tuple[int, ...] | None = None
    accessories: str = ""
    raw: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def door_open(self) -> bool:
        """Door state or the door input pin is active (`Pn:...D...`)."""
        return self.state == "Door" or "D" in self.pins

    @property
    def alarm(self) -> bool:
        return self.state == "Alarm"

    def as_dict(self) -> dict:
        d = asdict(self)
        d["door_open"] = self.door_open
        return d


def is_status(line: str) -> bool:
    return line.startswith("<") and line.endswith(">")


def parse_status(line: str) -> Status:
    """Parse a GRBL 1.1 status report. GRBL 0.9 reports (comma separated) are rejected: kerfkit pilot speaks 1.1."""
    line = line.strip()
    if not is_status(line):
        raise ProtocolError(f"not a status report: {line!r}")
    parts = line[1:-1].split("|")
    head = parts[0]
    if "," in head:
        raise ProtocolError("GRBL 0.9 status format is not supported")
    state, _, sub = head.partition(":")
    if state not in STATES:
        raise ProtocolError(f"unknown machine state {state!r}")
    st = Status(state=state, substate=int(sub) if sub.isdigit() else None, raw=line)
    for p in parts[1:]:
        key, _, val = p.partition(":")
        if key == "MPos":
            st.mpos = _floats(val)
        elif key == "WPos":
            st.wpos = _floats(val)
        elif key == "WCO":
            st.wco = _floats(val)
        elif key == "FS":
            f = _floats(val)
            st.feed, st.spindle = f[0], (f[1] if len(f) > 1 else None)
        elif key == "F":
            st.feed = _floats(val)[0]
        elif key == "Bf":
            b = _floats(val)
            st.buffer = (int(b[0]), int(b[1]))
        elif key == "Ln":
            st.line_number = int(val)
        elif key == "Pn":
            st.pins = val
        elif key == "Ov":
            st.overrides = tuple(int(x) for x in _floats(val))
        elif key == "A":
            st.accessories = val
        else:
            st.extra[key] = val
    return st


def classify(line: str) -> tuple[str, object]:
    """(kind, payload) for one line from the controller.

    kinds: ok, error (int code), alarm (int code), status (Status), banner (version str), msg (text),
    feedback (text inside [...]), setting ((key, value)), startup_echo (text), empty, other (text).
    """
    s = line.strip()
    if not s:
        return "empty", None
    if s == "ok":
        return "ok", None
    if s.startswith("error:"):
        code = s[6:].strip()
        return "error", int(code) if code.isdigit() else code
    if s.startswith("ALARM:"):
        code = s[6:].strip()
        return "alarm", int(code) if code.isdigit() else code
    if is_status(s):
        try:
            return "status", parse_status(s)
        except ProtocolError:
            return "other", s
    m = _BANNER.match(s)
    if m:
        return "banner", m.group(1)
    if s.startswith("[MSG:"):
        return "msg", s[5:-1] if s.endswith("]") else s[5:]
    if s.startswith("[") and s.endswith("]"):
        return "feedback", s[1:-1]
    if s.startswith(">") and s.endswith(":ok"):
        return "startup_echo", s[1:-3]
    if s.startswith("$N"):
        return "other", s
    m = _SETTING.match(s)
    if m:
        return "setting", (m.group(1), m.group(2))
    return "other", s


def _num(v: str):
    try:
        f = float(v)
    except ValueError:
        return v
    return int(f) if f.is_integer() and "." not in v else f


def parse_settings(lines) -> dict:
    """`$$` output -> {int setting number (or str name on non-numeric firmwares): value}."""
    out: dict = {}
    for line in lines:
        kind, payload = classify(line)
        if kind != "setting":
            continue
        key, val = payload
        out[int(key) if key.isdigit() else key] = _num(val)
    return out


@dataclass
class BuildInfo:
    version: str = ""          # e.g. "1.1f"
    build_date: str = ""       # e.g. "20220810"
    user_string: str = ""      # text after the second ':' of [VER:...] (vendors put board names here)
    options: str = ""          # option letters from [OPT:...], e.g. "VNMZL+"
    block_buffer: int | None = None
    rx_buffer: int | None = None
    raw: list = field(default_factory=list)

    @property
    def is_grbl_11(self) -> bool:
        return self.version.startswith("1.1")

    @property
    def door_input_compiled(self) -> bool | None:
        """True when [OPT:] carries '+' (safety door input pin enabled). None when there was no [OPT:] line."""
        return None if not any(r.startswith("OPT:") for r in self.raw) else "+" in self.options

    def as_dict(self) -> dict:
        d = asdict(self)
        d["is_grbl_11"] = self.is_grbl_11
        d["door_input_compiled"] = self.door_input_compiled
        return d


def parse_build_info(lines) -> BuildInfo:
    """`$I` output: `[VER:1.1f.20170801:]` and `[OPT:V,15,128]` (see the GRBL 1.1 interface doc)."""
    bi = BuildInfo()
    for line in lines:
        kind, payload = classify(line)
        if kind != "feedback":
            continue
        bi.raw.append(payload)
        if payload.startswith("VER:"):
            rest = payload[4:]
            ver, _, user = rest.partition(":")
            v, _, date = ver.rpartition(".")
            # "1.1f.20170801" -> version "1.1f", date "20170801"
            if v and date.isdigit():
                bi.version, bi.build_date = v, date
            else:
                bi.version = ver
            bi.user_string = user
        elif payload.startswith("OPT:"):
            fields = payload[4:].split(",")
            bi.options = fields[0]
            if len(fields) > 1 and fields[1].isdigit():
                bi.block_buffer = int(fields[1])
            if len(fields) > 2 and fields[2].isdigit():
                bi.rx_buffer = int(fields[2])
    return bi


def parse_params(lines) -> dict:
    """`$#` output: {"G54": (x, y, z), ..., "TLO": (z,), "PRB": ((x, y, z), success)}."""
    out: dict = {}
    for line in lines:
        kind, payload = classify(line)
        if kind != "feedback" or ":" not in payload:
            continue
        key, _, val = payload.partition(":")
        if key == "PRB":
            coords, _, ok = val.rpartition(":")
            out[key] = (_floats(coords), ok == "1")
        else:
            try:
                out[key] = _floats(val)
            except ProtocolError:
                out[key] = val
    return out


def parse_gcode_state(lines) -> list[str]:
    """`$G` output `[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]` -> list of words."""
    for line in lines:
        kind, payload = classify(line)
        if kind == "feedback" and payload.startswith("GC:"):
            return payload[3:].split()
    return []


def parse_startup_lines(lines) -> dict[int, str]:
    """`$N` output `$N0=G21` -> {0: "G21"}."""
    out = {}
    for line in lines:
        m = _STARTUP.match(line.strip())
        if m:
            out[int(m.group(1))] = m.group(2)
    return out
