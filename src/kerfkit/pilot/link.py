"""GrblLink: one connection to one controller, behind the safety gate, with every byte logged.

A reader thread sorts incoming lines: status reports go to `last_status`, `ok`/`error:N` answer the command in
flight, `ALARM:N` and the banner are remembered. Only one command is in flight at a time.
"""
from __future__ import annotations

import queue
import threading
import time

from .grbl import protocol as P
from .safety.audit import NullAudit
from .safety.gate import FEED_HOLD, SOFT_RESET, STATUS_QUERY, Gate
from .transport.base import TransportLost


class GrblError(RuntimeError):
    def __init__(self, command: str, code):
        self.command, self.code = command, code
        super().__init__(f"{command!r} -> error:{code}")


class LinkTimeout(TimeoutError):
    pass


class GrblLink:
    def __init__(self, transport, gate: Gate | None = None, audit=None, timeout: float = 3.0):
        self.transport = transport
        self.audit = audit if audit is not None else NullAudit()
        self.gate = gate if gate is not None else Gate(self.audit)
        if self.gate.audit is None:
            self.gate.audit = self.audit
        self.timeout = timeout
        self.banner: str | None = None
        self.last_status: P.Status | None = None
        self.last_status_at: float | None = None
        self.last_alarm: int | None = None
        self.messages: list[str] = []
        self.lost: str | None = None
        self._responses: queue.Queue = queue.Queue()
        self._collect: list[str] = []
        self._cmd_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._status_cv = threading.Condition()
        self._status_seq = 0
        self._banner_event = threading.Event()
        self._closing = threading.Event()
        self.listeners: list = []   # callables(kind, payload) for watchdogs
        self._reader = threading.Thread(target=self._read_loop, name="grbl-reader", daemon=True)
        self._reader.start()

    # --- reading ---------------------------------------------------------------------------------------------------
    def _read_loop(self) -> None:
        while not self._closing.is_set():
            try:
                line = self.transport.readline(0.05)
            except TransportLost as exc:
                self._on_lost(str(exc))
                return
            except Exception as exc:  # pragma: no cover - defensive
                self._on_lost(f"reader failed: {exc}")
                return
            if line is None:
                continue
            kind, payload = P.classify(line)
            if kind == "empty":
                continue
            if kind != "status":
                self.audit.rx(line)
            if kind == "status":
                with self._status_cv:
                    self.last_status = payload
                    self.last_status_at = time.monotonic()
                    self._status_seq += 1
                    self._status_cv.notify_all()
            elif kind in ("ok", "error"):
                lines, self._collect = self._collect, []
                self._responses.put((kind, payload, lines))
            elif kind == "alarm":
                self.last_alarm = payload
            elif kind == "banner":
                self.banner = payload
                self._banner_event.set()
            elif kind == "msg":
                self.messages.append(payload)
                self._collect.append(line)
            else:
                self._collect.append(line)
            for fn in list(self.listeners):
                try:
                    fn(kind, payload)
                except Exception:  # pragma: no cover - a listener must never kill the reader
                    pass

    def _on_lost(self, why: str) -> None:
        if self._closing.is_set() or self.lost:
            return
        self.lost = why
        self.audit.write("lost", reason=why)
        self._responses.put(("lost", why, []))
        with self._status_cv:
            self._status_cv.notify_all()
        for fn in list(self.listeners):
            try:
                fn("lost", why)
            except Exception:  # pragma: no cover
                pass

    # --- writing ---------------------------------------------------------------------------------------------------
    def _write(self, data: bytes) -> None:
        if self.lost:
            raise TransportLost(self.lost)
        with self._write_lock:
            self.audit.tx(data)
            try:
                self.transport.write(data)
            except TransportLost as exc:
                self._on_lost(str(exc))
                raise

    def realtime(self, b: bytes) -> None:
        self._write(self.gate.check_realtime(b))

    def wait_banner(self, timeout: float = 2.5) -> str | None:
        self._banner_event.wait(timeout)
        return self.banner

    def command(self, line: str, timeout: float | None = None) -> list[str]:
        """Send one line through the gate and wait for ok. Returns the lines that came before ok."""
        data = self.gate.check_line(line)   # raises Refused before anything is written
        return self._send_checked(data, line, timeout)

    def _send_checked(self, data: bytes, line: str, timeout: float | None = None) -> list[str]:
        with self._cmd_lock:
            while not self._responses.empty():   # drop stale answers
                self._responses.get_nowait()
            self._collect = []
            self._write(data)
            try:
                kind, payload, lines = self._responses.get(timeout=timeout or self.timeout)
            except queue.Empty:
                raise LinkTimeout(f"no answer to {line!r} within {timeout or self.timeout:g} s") from None
            if kind == "lost":
                raise TransportLost(payload)
            if kind == "cancelled":
                raise LinkTimeout(f"{line!r} cancelled: {payload}")
            if kind == "error":
                raise GrblError(line, payload)
            return lines

    def status(self, timeout: float = 1.0) -> P.Status:
        with self._status_cv:
            seq = self._status_seq
        self.realtime(STATUS_QUERY)
        deadline = time.monotonic() + timeout
        with self._status_cv:
            while self._status_seq == seq:
                left = deadline - time.monotonic()
                if left <= 0 or self.lost:
                    break
                self._status_cv.wait(left)
            if self._status_seq == seq:
                if self.lost:
                    raise TransportLost(self.lost)
                raise LinkTimeout(f"no status report within {timeout:g} s")
            return self.last_status

    # --- read-only queries -----------------------------------------------------------------------------------------
    def settings(self) -> dict:
        return P.parse_settings(self.command("$$"))

    def build_info(self) -> P.BuildInfo:
        return P.parse_build_info(self.command("$I"))

    def params(self) -> dict:
        return P.parse_params(self.command("$#"))

    def gcode_state(self) -> list[str]:
        return P.parse_gcode_state(self.command("$G"))

    def startup_lines(self) -> dict:
        return P.parse_startup_lines(self.command("$N"))

    def cancel_pending(self, reason: str) -> None:
        """Wake a command waiting for ok (after a stop, GRBL drops its buffer and never answers)."""
        self._responses.put(("cancelled", reason, []))

    # --- stopping (always allowed) ---------------------------------------------------------------------------------
    def emergency_stop(self, reason: str = "") -> None:
        """Feed hold, then soft reset. Never raises: stopping must not fail because something else went wrong."""
        self.audit.write("stop", reason=reason)
        for b in (FEED_HOLD, SOFT_RESET):
            try:
                self.realtime(b)
            except Exception as exc:
                self.audit.write("stop_failed", byte=b.hex(), error=str(exc))
            time.sleep(0.05)

    def close(self) -> None:
        self._closing.set()
        try:
            self.transport.close()
        finally:
            self._reader.join(timeout=1.0)
