"""A small GRBL 1.1 simulator for tests and for trying the tools without a machine (port name "sim").

It answers `?`, `$$`, `$I`, `$#`, `$G`, `$N` (offsets, units and startup lines can be set by tests), accepts
G-code, and records everything it receives. It also records
every line during which a real machine's beam would be on (`fired`), so tests can prove that nothing reached a
"laser on" state without passing the safety gate. Faults can be injected: alarms, door open, silence, lost cable.

It is not a motion simulator: moves complete instantly and the state stays Idle unless a test sets it.
"""
from __future__ import annotations

import re
import threading
from collections import deque

from .base import TransportLost

# DEFAULTS_GENERIC from https://github.com/gnea/grbl/blob/master/grbl/defaults.h
GRBL_DEFAULTS: dict[int, float] = {
    0: 10, 1: 25, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 10: 1, 11: 0.010, 12: 0.002, 13: 0, 20: 0, 21: 0, 22: 0, 23: 0,
    24: 25.0, 25: 500.0, 26: 250, 27: 1.0, 30: 1000, 31: 0, 32: 0, 100: 250.0, 101: 250.0, 102: 250.0,
    110: 500.0, 111: 500.0, 112: 500.0, 120: 10.0, 121: 10.0, 122: 10.0, 130: 200.0, 131: 200.0, 132: 200.0,
}
_FLOAT_KEYS = {11, 12, 24, 25, 27, 100, 101, 102, 110, 111, 112, 120, 121, 122, 130, 131, 132}
_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")
REALTIME = {0x3F: "?", 0x21: "!", 0x7E: "~", 0x18: "reset"}


class FakeGrbl:
    def __init__(self, settings: dict | None = None, version: str = "1.1f.20170801", user_string: str = "",
                 options: str = "V", banner: bool = True):
        self.name = "sim"
        self.settings = dict(GRBL_DEFAULTS)
        if settings:
            self.settings.update(settings)
        self.version, self.user_string, self.options = version, user_string, options
        self.state, self.substate = "Idle", None
        self.pins = ""
        self.pos = [0.0, 0.0, 0.0]
        self.spindle, self.S, self.F, self.motion = "M5", 0.0, 0.0, "G0"
        self.absolute = True
        self.units, self.wcs = "G21", "G54"
        self.offsets: dict[str, tuple] = {}   # e.g. {"G54": (10.0, 5.0, 0.0), "G92": (...)}: what `$#` reports
        self.startup: dict[int, str] = {0: "", 1: ""}   # what `$N` reports
        self.received: list[bytes] = []   # every write() call, raw
        self.lines: list[str] = []         # complete lines received
        self.realtime: list[str] = []      # realtime commands received, by name
        self.fired: list[dict] = []        # lines during which the beam would be on
        self.errors_on: dict[str, int] = {}
        self.silent = False
        self.lost = False
        self.ok_delay = 0.0          # > 0: G-code lines are acknowledged after this delay and the state is Run
        self._pending_ok = 0
        self._epoch = 0
        self._partial = ""
        self._out: deque[str] = deque()
        self._cv = threading.Condition()
        if banner:
            self._emit(self.banner_line)

    @property
    def banner_line(self) -> str:
        short = self.version.rsplit(".", 1)[0] if self.version.count(".") >= 2 else self.version
        return f"Grbl {short} ['$' for help]"

    # --- helpers for tests ---------------------------------------------------------------------------------------
    @classmethod
    def demo(cls) -> "FakeGrbl":
        """GRBL defaults plus laser mode on: what `--port sim` connects to."""
        return cls(settings={32: 1})

    def inject_alarm(self, code: int) -> None:
        with self._cv:
            self.state = "Alarm"
            self._emit_locked(f"ALARM:{code}")

    def set_door(self, is_open: bool) -> None:
        with self._cv:
            if is_open:
                self.state, self.substate, self.pins = "Door", 0, "D"
                self.spindle = "M5"
            else:
                self.pins = ""
                if self.state == "Door":
                    self.state, self.substate = "Idle", None

    def go_silent(self) -> None:
        self.silent = True

    def drop(self) -> None:
        with self._cv:
            self.lost = True
            self._cv.notify_all()

    @property
    def beam_ever_on(self) -> bool:
        return bool(self.fired)

    # --- Transport interface -------------------------------------------------------------------------------------
    def write(self, data: bytes) -> None:
        with self._cv:
            if self.lost:
                raise TransportLost("simulated cable pulled")
            self.received.append(bytes(data))
            for b in data:
                if b in REALTIME:
                    self._realtime(REALTIME[b])
                elif b >= 0x80:
                    self.realtime.append(f"0x{b:02x}")
                elif b == 0x0A:
                    line, self._partial = self._partial, ""
                    self._line(line.rstrip("\r"))
                else:
                    self._partial += chr(b)

    def readline(self, timeout: float) -> str | None:
        with self._cv:
            if not self._out and not self.lost:
                self._cv.wait(timeout)
            if self.lost:
                raise TransportLost("simulated cable pulled")
            return self._out.popleft() if self._out else None

    def close(self) -> None:
        pass

    # --- internals (called with the lock held) -------------------------------------------------------------------
    def _emit(self, line: str) -> None:
        with self._cv:
            self._emit_locked(line)

    def _emit_locked(self, line: str) -> None:
        if self.silent:
            return
        self._out.append(line)
        self._cv.notify_all()

    def _status(self) -> str:
        head = self.state + (f":{self.substate}" if self.substate is not None else "")
        p = ",".join(f"{v:.3f}" for v in self.pos)
        pn = f"|Pn:{self.pins}" if self.pins else ""
        speed = self.S if self.spindle != "M5" else 0
        return f"<{head}|MPos:{p}|FS:{self.F:g},{speed:g}{pn}|WCO:0.000,0.000,0.000>"

    def _realtime(self, name: str) -> None:
        self.realtime.append(name)
        if name == "?":
            self._emit_locked(self._status())
        elif name == "!":
            if self.state in ("Run", "Jog"):
                self.state, self.substate = "Hold", 0
        elif name == "~":
            if self.state == "Hold":
                self.state, self.substate = "Run", None
        elif name == "reset":
            moving = self.state in ("Run", "Hold", "Jog")
            self._epoch += 1
            self._pending_ok = 0
            self.spindle, self.S = "M5", 0.0
            self._partial = ""
            if moving:
                self.state, self.substate = "Alarm", None
                self._emit_locked("ALARM:3")
            elif self.state != "Alarm":
                self.state, self.substate = "Idle", None
            self._emit_locked(self.banner_line)

    def _delayed_ok(self, epoch: int) -> None:
        with self._cv:
            if epoch != self._epoch or self.lost:
                return
            self._pending_ok -= 1
            self._emit_locked("ok")
            if self._pending_ok <= 0 and self.state == "Run":
                self.state = "Idle"

    def _fmt(self, k: int, v) -> str:
        return f"${k}={float(v):.3f}" if k in _FLOAT_KEYS else f"${k}={int(v)}"

    def _line(self, raw: str) -> None:
        line = raw.strip().upper()
        self.lines.append(raw)
        for pat, code in self.errors_on.items():
            if pat in line:
                self._emit_locked(f"error:{code}")
                return
        if not line:
            self._emit_locked("ok")
            return
        if line.startswith("$"):
            self._system(line)
            return
        if self.state == "Alarm":
            self._emit_locked("error:9")
            return
        self._gcode(line)
        if self.ok_delay > 0:
            self._pending_ok += 1
            if self.state == "Idle":
                self.state = "Run"
            threading.Timer(self.ok_delay, self._delayed_ok, args=(self._epoch,)).start()
        else:
            self._emit_locked("ok")

    def _system(self, line: str) -> None:
        out = []
        if line == "$$":
            out = [self._fmt(k, v) for k, v in sorted(self.settings.items())]
        elif line == "$I":
            out = [f"[VER:{self.version}:{self.user_string}]", f"[OPT:{self.options},15,128]"]
        elif line == "$#":
            out = [f"[{c}:" + ",".join(f"{v:.3f}" for v in self.offsets.get(c, (0.0, 0.0, 0.0))) + "]"
                   for c in ("G54", "G55", "G56", "G57", "G58", "G59", "G28", "G30", "G92")] + \
                  ["[TLO:0.000]", "[PRB:0.000,0.000,0.000:0]"]
        elif line == "$G":
            dist = "G90" if self.absolute else "G91"
            out = [f"[GC:{self.motion} {self.wcs} G17 {self.units} {dist} G94 {self.spindle} M9 T0 F{self.F:g} "
                   f"S{self.S:g}]"]
        elif line == "$N":
            out = [f"$N{n}={v}" for n, v in sorted(self.startup.items())]
        elif line == "$X":
            if self.state == "Alarm":
                self.state = "Idle"
                out = ["[MSG:Caution: Unlocked]"]
        elif line == "$H":
            if not self.settings.get(22):
                self._emit_locked("error:5")
                return
            self.pos = [0.0, 0.0, 0.0]
            self.state = "Idle"
        elif re.fullmatch(r"\$\d+=[-+]?\d*\.?\d+", line):
            k, v = line[1:].split("=")
            if self.state != "Idle":
                self._emit_locked("error:8")
                return
            self.settings[int(k)] = float(v)
        elif line.startswith("$J="):
            if self.state == "Alarm":
                self._emit_locked("error:9")
                return
        else:
            self._emit_locked("error:3")
            return
        for o in out:
            self._emit_locked(o)
        self._emit_locked("ok")

    def _gcode(self, line: str) -> None:
        words = _WORD.findall(line)
        target = list(self.pos)
        moved = False
        for letter, val in words:
            v = float(val)
            if letter == "G":
                g = int(v) if v.is_integer() else v
                if g in (0, 1, 2, 3):
                    self.motion = f"G{g}"
                elif g == 90:
                    self.absolute = True
                elif g == 91:
                    self.absolute = False
                elif g in (20, 21):
                    self.units = f"G{g}"
                elif g in (54, 55, 56, 57, 58, 59):
                    self.wcs = f"G{g}"
            elif letter == "M":
                if v in (3, 4, 5):
                    self.spindle = f"M{int(v)}"
            elif letter == "S":
                self.S = v
            elif letter == "F":
                self.F = v
            elif letter in "XYZ":
                i = "XYZ".index(letter)
                target[i] = v if self.absolute else self.pos[i] + v
                moved = True
        if moved:
            laser_mode = bool(self.settings.get(32))
            cutting = self.motion in ("G1", "G2", "G3") or (self.motion == "G0" and not laser_mode)
            if cutting and self.spindle in ("M3", "M4") and self.S > 0 and self.state not in ("Door",):
                self.fired.append({"line": line, "S": self.S, "mode": self.spindle})
            if self.state != "Door":
                self.pos = target
