"""Job controller: frame a job with the laser off, and run it only when every check passes.

run() refuses unless ALL of these hold, and lists every one that does not:

- the server was started with --enable-run (otherwise run_job does not even exist);
- connected, firmware GRBL 1.1, laser mode on ($32=1), machine Idle (not Alarm, not Door);
- the program parses and contains nothing refused (M3, $ commands, G28/G92, inches, Z, ...), fits $130/$131;
- peak power <= the power cap, estimated time <= the time cap;
- a frame of this exact job hash finished within the last N minutes;
- a person confirmed this exact hash on the machine-side console (one-time code), recently, and not used before.

The confirmation is checked last, so a code is never spent on a job that would be refused anyway.
While a frame or job runs, a watchdog stops the machine on lost status, lost connection, alarm or door.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import replace

from ..link import GrblError, LinkTimeout
from ..profiles import Caps
from ..safety.gate import Refused
from ..safety.watchdog import Watchdog
from ..transport.base import TransportLost
from .frame import MAX_DOT_PERCENT, frame_lines
from .gcode import JobError, load_program, preflight


class RunRefused(Exception):
    def __init__(self, reasons: list[str], next_step: str = ""):
        self.reasons, self.next_step = reasons, next_step
        text = "Refused. " + " | ".join(reasons) + (f" Next: {next_step}" if next_step else "")
        super().__init__(text)


def effective_caps(server_caps: Caps, profile_caps: Caps) -> Caps:
    """The stricter of what the owner set at server start and what the machine profile allows."""
    return replace(server_caps,
                   max_power_percent=min(server_caps.max_power_percent, profile_caps.max_power_percent),
                   max_minutes=min(server_caps.max_minutes, profile_caps.max_minutes))


class JobController:
    def __init__(self, server, caps: Caps, broker=None, allow_frame_dot: bool = False, frame_feed: float = 3000.0,
                 line_timeout: float = 30.0, watchdog_period: float = 0.2, stale_after: float = 1.0):
        self.server = server
        self.caps = caps
        self.broker = broker
        self.allow_frame_dot = allow_frame_dot
        self.frame_feed = frame_feed
        self.line_timeout = line_timeout
        self.watchdog_period, self.stale_after = watchdog_period, stale_after
        self.frames: dict[str, float] = {}        # sha256 -> monotonic time the frame finished
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._abort = threading.Event()
        self._watchdog: Watchdog | None = None
        self.info: dict = {"phase": "idle"}

    # --- helpers ---------------------------------------------------------------------------------------------------
    def _caps(self) -> Caps:
        return effective_caps(self.caps, self.server.profile.caps)

    def _busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def state(self) -> dict:
        d = dict(self.info)
        c = self._caps()
        d["caps"] = {"max_power_percent": c.max_power_percent, "max_minutes": c.max_minutes,
                     "frame_freshness_minutes": c.frame_freshness_minutes}
        return d

    def _machine(self):
        link = self.server.need_link()
        st = link.status()
        return link, st, link.settings(), link.build_info()

    def _stream(self, kind: str, lines: list[str], arm, expected_s: float) -> str | None:
        """Send lines one by one under a watchdog. Returns None when done, else the reason it stopped."""
        link = self.server.need_link()
        self._abort.clear()
        tripped: list[str] = []
        wd = Watchdog(link, on_trip=tripped.append, period=self.watchdog_period, stale_after=self.stale_after)
        arm()
        self._watchdog = wd
        wd.start()
        self.info.update(phase="running" if kind == "job" else "framing", kind=kind, sent=0, total=len(lines),
                         reason=None, started=time.time())
        try:
            for i, line in enumerate(lines):
                if self._abort.is_set() or wd.stopping:
                    break
                link.command(line, timeout=self.line_timeout)
                self.info["sent"] = i + 1
            else:
                sent_all = time.monotonic()
                deadline = sent_all + expected_s * 2 + 30
                while time.monotonic() < deadline and not wd.stopping and not self._abort.is_set():
                    st = link.last_status
                    if st is not None and st.state == "Idle" and link.last_status_at and \
                            link.last_status_at > sent_all + 0.25:
                        break
                    time.sleep(0.1)
                else:
                    if not wd.stopping and not self._abort.is_set():
                        wd.trip("the machine did not return to Idle in time")
        except (GrblError, LinkTimeout, TransportLost, Refused) as exc:
            wd.trip(f"{type(exc).__name__}: {exc}")
        finally:
            if self._abort.is_set() and not wd.stopping:
                wd.trip(self.info.get("abort_reason") or "stop requested")
            if wd.stopping:
                wd.trip_done.wait(3.0)
            wd.stop()
            link.gate.disarm()
            self._watchdog = None
        reason = wd.tripped
        self.info.update(phase="aborted" if reason else "done", reason=reason, finished=time.time())
        return reason

    # --- frame -----------------------------------------------------------------------------------------------------
    def frame(self, path: str, dot_percent: float = 0.0, feed_mm_min: float | None = None) -> dict:
        if self._busy():
            raise RunRefused(["a job is running"], "wait for it or call stop")
        reasons = []
        dot_percent = float(dot_percent or 0.0)
        if dot_percent:
            if not self.allow_frame_dot:
                reasons.append("a visible dot needs the owner to start the server with --allow-frame-dot")
            if dot_percent > MAX_DOT_PERCENT:
                reasons.append(f"a framing dot may be at most {MAX_DOT_PERCENT:g} % of $30")
            if self.server.profile.laser_type != "diode":
                reasons.append("framing dots are only allowed on diode lasers")
        try:
            prog = load_program(path)
        except JobError as exc:
            raise RunRefused([str(exc)]) from None
        link, st, settings, _ = self._machine()
        if st.state != "Idle":
            reasons.append(f"the machine is {st.state}, not Idle")
        if st.door_open:
            reasons.append("the lid or door is open")
        reasons += prog.problems
        ext = prog.burn_extents or prog.extents
        if ext is None:
            reasons.append("the job has no XY moves")
        else:
            try:
                tx, ty = float(settings[130]), float(settings[131])
                if ext[0] < 0 or ext[1] < 0 or ext[2] > tx or ext[3] > ty:
                    reasons.append(f"the frame {ext} mm leaves the machine travel {tx:g} x {ty:g} mm")
            except (KeyError, TypeError, ValueError):
                reasons.append("could not read $130/$131")
        if reasons:
            raise RunRefused(reasons)
        s_max = float(settings.get(30) or 0)
        dot_s = round(s_max * dot_percent / 100.0, 3) if dot_percent else 0.0
        feed = float(feed_mm_min or self.frame_feed)
        lines = frame_lines(ext, feed, dot_s)
        perim = 2 * ((ext[2] - ext[0]) + (ext[3] - ext[1]))
        with self._lock:
            reason = self._stream("frame", lines, lambda: link.gate.arm_frame(lines, dot_s), perim / feed * 60)
        if reason:
            raise RunRefused([f"frame stopped: {reason}"], "check the machine, then frame again")
        self.frames[prog.sha256] = time.monotonic()
        return {"framed": prog.sha256, "extents_mm": ext, "laser": "off" if not dot_s else f"dot {dot_percent:g} %",
                "valid_for_minutes": self._caps().frame_freshness_minutes,
                "next": "Look at where the head went. If it is right, call run_job for the same file (only "
                        "available when the owner started the server with --enable-run)."}

    # --- run -------------------------------------------------------------------------------------------------------
    def _summary(self, prog, facts, material) -> dict:
        ext = prog.burn_extents or prog.extents
        c = self._caps()
        framed = self.frames.get(prog.sha256)
        return {"path": prog.path, "sha256": prog.sha256, "material": material, "extents_mm": ext,
                "size_mm": [round(ext[2] - ext[0], 1), round(ext[3] - ext[1], 1)] if ext else None,
                "peak_power_percent": facts.get("max_power_percent"), "estimated_minutes":
                facts.get("estimated_minutes"), "caps": f"{c.max_power_percent:g} % power, {c.max_minutes:g} min",
                "frame_age_s": round(time.monotonic() - framed, 1) if framed else None}

    def run(self, path: str, material: str | None = None) -> dict:
        if not getattr(self.server, "enable_run", False) or self.broker is None:
            raise RunRefused(["run mode is off: the owner must start the server with --enable-run"])
        if self._busy():
            raise RunRefused(["a job is already running"])
        try:
            prog = load_program(path)
        except JobError as exc:
            raise RunRefused([str(exc)]) from None
        link, st, settings, bi = self._machine()
        caps = self._caps()
        reasons, facts = preflight(prog, settings, bi, caps, material)
        if st.state != "Idle":
            reasons.append(f"the machine is {st.state}, not Idle")
        if st.door_open:
            reasons.append("the lid or door is open")
        framed = self.frames.get(prog.sha256)
        if framed is None:
            reasons.append("this exact job has not been framed; call frame_job with the same file first")
        elif time.monotonic() - framed > caps.frame_freshness_minutes * 60:
            reasons.append(f"the frame is older than {caps.frame_freshness_minutes:g} min; frame it again")
        if reasons:
            raise RunRefused(reasons)
        if not self.broker.consume(prog.sha256):
            self.broker.request(prog.sha256, self._summary(prog, facts, material))
            raise RunRefused(["waiting for a person at the machine to confirm this exact job"],
                             "ask the person to run `kerfkit pilot console` in a terminal next to the machine, "
                             "check the job summary and type the one-time code shown there. Then call run_job again "
                             "with the same file. You cannot confirm on their behalf.")
        auth = link.gate.issue_authorization(prog.sha256, facts["cap_s"])
        secs = facts.get("estimated_minutes", 0) * 60
        self.info = {"phase": "starting", "sha256": prog.sha256, "path": prog.path}

        def work():
            with self._lock:
                self._stream("job", prog.lines, lambda: link.gate.arm_job(prog.lines, prog.sha256, auth), secs)
        self._thread = threading.Thread(target=work, name="pilot-job", daemon=True)
        self._thread.start()
        return {"started": prog.sha256, "estimated_minutes": facts.get("estimated_minutes"),
                "peak_power_percent": facts.get("max_power_percent"),
                "note": "Running. The person must stay with the machine. Call status to follow it; stop halts it."}

    def wait(self, timeout: float) -> bool:
        t = self._thread
        if t is None:
            return True
        t.join(timeout)
        return not t.is_alive()

    # --- stop (always allowed) -------------------------------------------------------------------------------------
    def stop(self, reason: str = "stop requested") -> dict:
        self.info["abort_reason"] = reason
        self._abort.set()
        wd = self._watchdog
        if wd is not None:
            wd.trip(reason)
        elif self.server.link is not None:
            self.server.link.emergency_stop(reason)
        if self.broker is not None:
            self.broker.cancel(reason)
        return {"stopped": True, "reason": reason, "sent": ["feed hold (!)", "soft reset (0x18)"],
                "note": "After a reset during motion GRBL usually reports ALARM:3; the machine's position may be lost. "
                        "Home or re-check the origin before the next job."}


def path_ok(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))
