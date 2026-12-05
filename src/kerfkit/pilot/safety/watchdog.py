"""Watchdog: while a frame or job is moving the machine, poll status and stop at the first sign of trouble.

Trips on: no status answer within `stale_after` seconds, a lost connection, an ALARM, the door/lid opening (Door
state or the door pin), or an explicit trip (stop request, Ctrl-C, the MCP client going away). Tripping sends feed
hold `!` then soft reset 0x18 (both always allowed by the gate) and records why.
"""
from __future__ import annotations

import threading

from ..link import LinkTimeout
from ..transport.base import TransportLost


class Watchdog:
    def __init__(self, link, on_trip=None, period: float = 0.2, stale_after: float = 1.0):
        self.link = link
        self.on_trip = on_trip
        self.period = period
        self.stale_after = stale_after
        self.tripped: str | None = None     # set once feed hold and reset have been sent
        self.stopping = False               # set the moment a trip starts
        self.trip_done = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name="pilot-watchdog", daemon=True)
        self._listener = self._on_event

    def start(self) -> "Watchdog":
        self.link.listeners.append(self._listener)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._listener in self.link.listeners:
            self.link.listeners.remove(self._listener)
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)

    def trip(self, reason: str) -> None:
        with self._lock:
            if self.stopping:
                return
            self.stopping = True
        self.link.emergency_stop(reason)
        self.tripped = reason
        self.trip_done.set()
        self.link.cancel_pending(reason)
        self._stop.set()
        if self.on_trip:
            try:
                self.on_trip(reason)
            except Exception:  # pragma: no cover - stopping already happened
                pass

    def _on_event(self, kind, payload) -> None:
        if self._stop.is_set():
            return
        if kind == "alarm":
            threading.Thread(target=self.trip, args=(f"ALARM:{payload}",), daemon=True).start()
        elif kind == "lost":
            threading.Thread(target=self.trip, args=(f"connection lost: {payload}",), daemon=True).start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                st = self.link.status(timeout=self.stale_after)
            except LinkTimeout:
                self.trip(f"no status answer within {self.stale_after:g} s")
                return
            except TransportLost as exc:
                self.trip(f"connection lost: {exc}")
                return
            except Exception as exc:  # pragma: no cover - anything unexpected stops the machine
                self.trip(f"watchdog error: {exc}")
                return
            if st.alarm:
                self.trip("machine entered Alarm")
                return
            if st.door_open:
                self.trip("lid or door opened")
                return
            self._stop.wait(self.period)
