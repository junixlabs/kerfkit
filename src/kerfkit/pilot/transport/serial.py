"""USB serial transport (pyserial) and port discovery."""
from __future__ import annotations

import time

from .base import TransportLost

# GRBL 1.1 talks at 115200 baud by default (BAUD_RATE in https://github.com/gnea/grbl/blob/master/grbl/config.h).
DEFAULT_BAUD = 115200

# Common USB-serial chips on hobby laser controllers, by USB vendor:product id.
# IDs from the USB ID repository (http://www.linux-usb.org/usb.ids). Which chip a given machine uses is not assumed:
# this only names the chip so the doctor can say "this looks like a USB-serial adapter" and point at the right driver.
KNOWN_CHIPS: dict[tuple[int, int], dict] = {
    (0x1A86, 0x7523): {"chip": "WCH CH340", "driver": "CH340/CH341 driver (built into Linux and recent macOS; "
                                                       "Windows may need the WCH driver)"},
    (0x1A86, 0x55D4): {"chip": "WCH CH9102", "driver": "CH9102/CH343 driver (WCH)"},
    (0x10C4, 0xEA60): {"chip": "Silicon Labs CP210x", "driver": "CP210x VCP driver (Silicon Labs)"},
    (0x0403, 0x6001): {"chip": "FTDI FT232R", "driver": "FTDI VCP driver"},
    (0x303A, 0x1001): {"chip": "Espressif ESP32-S2/S3 native USB", "driver": "built-in USB CDC (no extra driver on "
                                                                            "current Windows, macOS and Linux)"},
    (0x2341, 0x0043): {"chip": "Arduino Uno (ATmega16U2)", "driver": "Arduino driver / built-in CDC"},
}


PYSERIAL_HINT = 'pyserial is not installed. Install the pilot extra: pip install "kerfkit[pilot]"'


def _pyserial():
    try:
        import serial  # noqa: F401
        from serial.tools import list_ports as lp
    except ImportError as exc:
        raise RuntimeError(PYSERIAL_HINT) from exc
    return serial, lp


def describe_chip(vid: int | None, pid: int | None) -> dict | None:
    if vid is None or pid is None:
        return None
    return KNOWN_CHIPS.get((vid, pid))


def list_ports() -> list[dict]:
    """Serial ports the OS can see, with the USB ids and a chip guess when the ids are known."""
    _, lp = _pyserial()
    out = []
    for p in lp.comports():
        chip = describe_chip(p.vid, p.pid)
        out.append({
            "device": p.device,
            "description": p.description,
            "vid": f"{p.vid:04x}" if p.vid is not None else None,
            "pid": f"{p.pid:04x}" if p.pid is not None else None,
            "manufacturer": p.manufacturer,
            "serial_number": p.serial_number,
            "chip": chip["chip"] if chip else None,
            "driver_hint": chip["driver"] if chip else None,
            "usb": p.vid is not None,
        })
    return out


class SerialTransport:
    """pyserial wrapper with line reassembly. Opening a port can reset some controllers (DTR); callers wait for the
    banner before asking anything."""

    def __init__(self, port: str, baud: int = DEFAULT_BAUD):
        serial, _ = _pyserial()

        self.name = port
        try:
            self._s = serial.Serial(port, baud, timeout=0.05, write_timeout=2.0)
        except (serial.SerialException, OSError) as exc:
            raise TransportLost(open_error_hint(port, exc)) from exc
        self._buf = b""

    def write(self, data: bytes) -> None:
        import serial

        try:
            self._s.write(data)
            self._s.flush()
        except (serial.SerialException, OSError) as exc:
            raise TransportLost(str(exc)) from exc

    def readline(self, timeout: float) -> str | None:
        import serial

        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            if b"\n" in self._buf:
                line, _, self._buf = self._buf.partition(b"\n")
                return line.decode("utf-8", "replace").rstrip("\r")
            try:
                chunk = self._s.read(self._s.in_waiting or 1)
            except (serial.SerialException, OSError) as exc:
                raise TransportLost(str(exc)) from exc
            if chunk:
                self._buf += chunk
                continue
            if time.monotonic() >= deadline:
                return None

    def close(self) -> None:
        try:
            self._s.close()
        except Exception:  # pragma: no cover
            pass


def open_error_hint(port: str, exc: Exception) -> str:
    """Plain-language reason a port would not open."""
    msg = str(exc)
    low = msg.lower()
    if "busy" in low or "in use" in low or "access is denied" in low or "resource temporarily" in low:
        return (f"{port} is in use by another program. Close Falcon Design Space, LightBurn, LaserGRBL, Rayforge or "
                f"any serial monitor, then try again. ({msg})")
    if "permission" in low:
        return (f"No permission to open {port}. On Linux add yourself to the 'dialout' group "
                f"(sudo usermod -aG dialout $USER) and log in again. ({msg})")
    if "no such file" in low or "could not open port" in low or "filenotfound" in low:
        return f"{port} does not exist. Is the cable plugged in and the machine switched on? ({msg})"
    return f"Could not open {port}: {msg}"
