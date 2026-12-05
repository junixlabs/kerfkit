"""What every transport (USB serial, WiFi/telnet, the simulator) provides.

A transport moves bytes and nothing else. It never decides what may be sent: that is the safety gate's job, and the
gate sits in front of every transport (see kerfkit.pilot.link.GrblLink).
"""
from __future__ import annotations

from typing import Protocol


class TransportLost(ConnectionError):
    """The connection to the controller is gone (cable pulled, port closed, controller rebooted)."""


class Transport(Protocol):
    name: str

    def write(self, data: bytes) -> None:
        """Send raw bytes. Raises TransportLost when the connection is gone."""

    def readline(self, timeout: float) -> str | None:
        """One line without its line ending, or None if nothing arrived within timeout seconds."""

    def close(self) -> None:
        ...
