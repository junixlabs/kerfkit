"""WiFi / telnet transport: not implemented yet.

Some GRBL controllers (ESP32 boards, FluidNC, grblHAL) accept the same protocol over a raw TCP socket, usually port 23.
The Falcon A1 is USB-only as far as our sources show, so USB comes first. When this lands it must go through the same
safety gate as serial, and the watchdog must treat a dropped socket exactly like a pulled cable.
"""
from __future__ import annotations


class TelnetTransport:
    def __init__(self, host: str, port: int = 23):
        raise NotImplementedError("WiFi/telnet transport is planned; use USB serial for now")
