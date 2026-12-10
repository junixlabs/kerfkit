"""Open a connection and take a read-only snapshot of a machine."""
from __future__ import annotations

from .link import GrblError, GrblLink, LinkTimeout
from .safety.gate import Gate, Refused
from .transport.base import TransportLost
from .transport.fake import FakeGrbl
from .transport.serial import DEFAULT_BAUD, SerialTransport

SIM_PORT = "sim"


def make_transport(port: str, baud: int = DEFAULT_BAUD):
    if port == SIM_PORT:
        return FakeGrbl.demo()
    if port.startswith(("tcp://", "telnet://")):
        from .transport.telnet import TelnetTransport
        host = port.split("://", 1)[1]
        return TelnetTransport(host)
    return SerialTransport(port, baud)


def open_link(port: str, baud: int = DEFAULT_BAUD, audit=None, gate: Gate | None = None, transport=None,
              banner_timeout: float = 2.5) -> GrblLink:
    """Connect and wait briefly for the GRBL banner (opening a port resets some boards)."""
    t = transport if transport is not None else make_transport(port, baud)
    link = GrblLink(t, gate=gate, audit=audit)
    link.port = port
    link.wait_banner(banner_timeout)
    return link


def _try(fn):
    try:
        return fn(), None
    except (GrblError, LinkTimeout, TransportLost, Refused) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def snapshot(link: GrblLink) -> dict:
    """Everything the read-only commands can tell: status, build info, settings, offsets, parser state, startup lines."""
    out: dict = {"port": getattr(link, "port", None), "banner": link.banner, "errors": {}}
    for key, fn in (("status", link.status), ("build_info", link.build_info), ("settings", link.settings),
                    ("params", link.params), ("gcode_state", link.gcode_state),
                    ("startup_lines", link.startup_lines)):
        val, err = _try(fn)
        out[key] = val
        if err:
            out["errors"][key] = err
    out["last_alarm"] = link.last_alarm
    out["messages"] = list(link.messages)
    return out
