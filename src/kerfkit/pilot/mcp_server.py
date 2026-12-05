"""kerfkit pilot MCP server (stdio, JSON-RPC 2.0, one message per line).

    kerfkit-pilot-mcp                       read-only tools (default)

Tool names, descriptions and schemas live in TOOLS below and nowhere else: docs/TOOLS.md and the README tool table
are generated from them (scripts/gen_tool_docs.py), and CI fails when the docs drift.

What an MCP client can NOT do here, by construction: send anything but the read-only allowlist to the machine,
confirm a job, or change the power/time caps. See SECURITY.md.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from dataclasses import dataclass, field
from typing import Callable

from .. import __version__
from .doctor import run_doctor
from .grbl import protocol as P
from .grbl.codes import explain_alarm
from .grbl.settings import explain_settings
from .profiles import PROFILES, get_profile
from .safety.audit import AuditLog
from .transport.serial import list_ports

PROTOCOL = "2025-06-18"
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")


@dataclass
class Tool:
    name: str
    description: str
    properties: dict = field(default_factory=dict)
    required: tuple = ()
    requires: str | None = None      # None (always), "frame" (--enable-frame or --enable-run), "run" (--enable-run)
    read_only: bool = True
    handler: Callable | None = None

    def schema(self) -> dict:
        return {"type": "object", "properties": self.properties, "required": list(self.required),
                "additionalProperties": False}

    def listing(self) -> dict:
        return {"name": self.name, "description": self.description, "inputSchema": self.schema(),
                "annotations": {"readOnlyHint": self.read_only, "destructiveHint": False,
                                "openWorldHint": False}}


def _s(desc, **kw):
    return {"type": "string", "description": desc, **kw}


def _n(desc, **kw):
    return {"type": "number", "description": desc, **kw}


# Server modes, in the order the docs list them: (label, PilotServer kwargs).
MODES = (("read-only", {}), ("--enable-frame", {"enable_frame": True}), ("--enable-run", {"enable_run": True}))

PROFILE_DESC = "Machine profile: " + ", ".join(sorted(PROFILES)) + " (aliases: falcon-a1, generic). Default generic."


class PilotServer:
    """Holds at most one machine connection. All machine access goes through GrblLink and its safety gate."""

    def __init__(self, enable_frame: bool = False, enable_run: bool = False, allow_frame_dot: bool = False,
                 caps: dict | None = None, audit: AuditLog | None = None, transport_factory=None,
                 out_dir: str | None = None):
        self.enable_run = enable_run
        self.enable_frame = enable_frame or enable_run
        self.allow_frame_dot = allow_frame_dot
        self.cap_overrides = caps or {}
        self.audit = audit
        self.transport_factory = transport_factory
        self.out_dir = out_dir or os.getcwd()
        self.link = None
        self.profile = get_profile(None)
        self.lock = threading.RLock()
        self.tools = [t for t in build_tools(self) if self._tool_enabled(t)]
        self._by_name = {t.name: t for t in self.tools}

    def _tool_enabled(self, t: Tool) -> bool:
        if t.requires is None:
            return True
        if t.requires == "frame":
            return self.enable_frame
        if t.requires == "run":
            return self.enable_run
        return False

    # --- connection ------------------------------------------------------------------------------------------------
    def _audit(self) -> AuditLog:
        if self.audit is None:
            self.audit = AuditLog()
        return self.audit

    def connect(self, port: str, profile: str | None = None, baud: int | None = None) -> dict:
        from .machine import open_link, snapshot
        with self.lock:
            self.disconnect()
            self.profile = get_profile(profile)
            transport = self.transport_factory(port) if self.transport_factory else None
            kw = {"baud": int(baud)} if baud else {}
            self.link = open_link(port, audit=self._audit(), transport=transport, gate=self._make_gate(), **kw)
            snap = snapshot(self.link)
            bi = snap.get("build_info")
            st = snap.get("status")
            return {"connected": port, "profile": self.profile.id, "banner": snap.get("banner"),
                    "firmware": bi.as_dict() if bi else None, "state": st.state if st else None,
                    "errors": snap.get("errors"), "log": str(self.audit.path) if self.audit.path else None,
                    "mode": self.mode_text()}

    def _make_gate(self):
        from .safety.gate import Gate
        return Gate(self._audit())

    def disconnect(self) -> None:
        with self.lock:
            if self.link is not None:
                self.link.close()
                self.link = None

    def need_link(self):
        if self.link is None:
            raise RuntimeError("not connected: call connect first (list_ports shows the ports)")
        if self.link.lost:
            raise RuntimeError(f"connection lost: {self.link.lost}. Check the cable and call connect again.")
        return self.link

    def mode_text(self) -> str:
        if self.enable_run:
            return "run enabled (jobs still need a fresh frame and a confirmation typed at the machine)"
        if self.enable_frame:
            return "frame enabled (laser-off framing moves allowed; no jobs)"
        return "read-only"

    # --- MCP plumbing ----------------------------------------------------------------------------------------------
    def instructions(self) -> str:
        names = ", ".join(t.name for t in self.tools)
        return (f"kerfkit pilot {__version__} reads a GRBL diode laser over USB and explains its setup. Mode: "
                f"{self.mode_text()}. Tools: {names}. Start with list_ports, then connect, then run_doctor. Setting "
                f"changes are suggestions for the person to type in their laser software; this server never writes "
                f"settings. Never tell anyone to bypass a lid or door interlock. Always remind the person to stay "
                f"with the machine while it runs.")

    def call(self, name: str, args: dict):
        tool = self._by_name.get(name)
        if tool is None:
            raise KeyError(name)
        allowed = set(tool.properties)
        extra = set(args) - allowed
        if extra:
            raise ValueError(f"unknown argument(s) for {name}: {', '.join(sorted(extra))}")
        missing = [r for r in tool.required if r not in args]
        if missing:
            raise ValueError(f"missing argument(s): {', '.join(missing)}")
        return tool.handler(args)

    def handle(self, msg: dict):
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            return None
        if method == "initialize":
            want = params.get("protocolVersion")
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": want if want in SUPPORTED else PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "kerfkit-pilot", "version": __version__},
                "instructions": self.instructions()}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [t.listing() for t in self.tools]}}
        if method == "tools/call":
            name = params.get("name")
            if name not in self._by_name:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "arguments must be an "
                                                                                          "object"}}
            try:
                result = self.call(name, args)
                text = result if isinstance(result, str) else json.dumps(result, indent=1, default=_default)
                return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}],
                                                                "isError": False}}
            except Exception as exc:  # tool errors are results, not protocol errors
                return {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}}
        if method in ("resources/list", "prompts/list"):
            key = method.split("/")[0]
            return {"jsonrpc": "2.0", "id": mid, "result": {key: []}}
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}

    def shutdown(self, reason: str = "server stopping") -> None:
        self.disconnect()


def _default(o):
    if hasattr(o, "as_dict"):
        return o.as_dict()
    return str(o)


# --- tool handlers ---------------------------------------------------------------------------------------------------
def _write_out(path: str, text: str) -> str:
    p = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)
    return p


def build_tools(server: PilotServer) -> list[Tool]:
    def t_list_ports(a):
        ports = list_ports()
        return {"ports": ports, "simulator": "sim",
                "hint": "Pick the USB port of the laser (a known USB-serial chip is named). If you are unsure, ask "
                        "the person to unplug the laser and see which port disappears. 'sim' is a built-in GRBL "
                        "simulator for trying things out."}

    def t_connect(a):
        return server.connect(a["port"], a.get("profile"), a.get("baud"))

    def t_status(a):
        link = server.need_link()
        st = link.status()
        out = {"status": st.as_dict()}
        if st.alarm and link.last_alarm is not None:
            out["alarm"] = explain_alarm(link.last_alarm, "falcon-a1" if "falcon-a1" in server.profile.id else None)
        if hasattr(server, "job_state"):
            out["job"] = server.job_state()
        return out

    def t_read_settings(a):
        link = server.need_link()
        return {"settings": {f"${k}": v for k, v in link.settings().items()},
                "build_info": link.build_info().as_dict(),
                "note": "Read-only. Back these up before changing anything."}

    def t_explain(a):
        prof = get_profile(a["profile"]) if a.get("profile") else server.profile
        if a.get("settings_text"):
            settings = P.parse_settings(a["settings_text"].splitlines())
            if not settings:
                raise ValueError("no $n=value lines found in settings_text")
        else:
            settings = server.need_link().settings()
        rows = explain_settings(settings, prof)
        only = a.get("only")
        if only:
            want = {s if s.startswith("$") else f"${s}" for s in only}
            rows = [r for r in rows if r["setting"] in want]
        return {"profile": prof.id, "settings": rows}

    def t_doctor(a):
        prof = a.get("profile") or (server.profile.id if server.link else None)
        if server.link is not None and not a.get("port"):
            with server.lock:
                return run_doctor(profile=prof, link=server.need_link())
        port = a.get("port")
        if port and server.transport_factory:
            from .machine import open_link
            link = open_link(port, audit=server._audit(), transport=server.transport_factory(port))
            try:
                return run_doctor(port=port, profile=prof, link=link)
            finally:
                link.close()
        return run_doctor(port=port, profile=prof)

    def t_grid(a):
        from .testgrid import generate_test_grid
        s_max = a.get("s_max")
        if s_max is None and server.link is not None:
            s_max = server.need_link().settings().get(30)
        if s_max is None:
            raise ValueError("s_max is needed (the machine's $30). Connect first, or pass s_max.")
        res = generate_test_grid(
            a["powers_percent"], a["speeds_mm_min"], s_max=float(s_max), cell_mm=a.get("cell_mm", 10.0),
            gap_mm=a.get("gap_mm", 3.0), mode=a.get("mode", "fill"), line_interval_mm=a.get("line_interval_mm", 0.2),
            passes=int(a.get("passes", 1)), origin_mm=tuple(a.get("origin_mm", (0.0, 0.0))),
            kerf_sheet_thickness_mm=a.get("kerf_sheet_thickness_mm"))
        base = a.get("output_basename") or "test-grid"
        if os.sep in base or "/" in base:
            raise ValueError("output_basename is a file name, not a path; use output_dir for the folder")
        d = a.get("output_dir") or server.out_dir
        files = {"gcode": _write_out(os.path.join(d, base + ".gcode"), res["gcode"]),
                 "svg": _write_out(os.path.join(d, base + ".svg"), res["svg"])}
        if "kerf_sheet_svg" in res:
            files["kerf_sheet_svg"] = _write_out(os.path.join(d, base + "-kerf.svg"), res["kerf_sheet_svg"])
        return {"files": files, "summary": res["summary"],
                "next": "Open the SVG in your laser software (one layer per cell), or run the G-code through "
                        "frame_job / run_job if this server was started with run enabled. Watch the machine for the "
                        "whole grid: a test grid can catch fire."}

    tools = [
        Tool("list_ports",
             "List the serial ports this computer can see, with the USB chip behind each (CH340, CP210x, ESP32-S3 "
             "...) and the driver it needs. Use this first to find the laser. Read-only; touches no port.",
             handler=t_list_ports),
        Tool("connect",
             "Open the laser's serial port and read its firmware, state and settings. Read-only: the safety gate "
             "lets only $$, $I, $#, $G, $N and status queries through. Only one program can hold a port, so ask "
             "the person to close Falcon Design Space, LightBurn or other laser software first. Port 'sim' is a "
             "built-in simulator.",
             {"port": _s("Serial port (e.g. /dev/ttyUSB0, COM3) or 'sim'."), "profile": _s(PROFILE_DESC),
              "baud": {"type": "integer", "description": "Baud rate; GRBL default is 115200."}},
             ("port",), handler=t_connect),
        Tool("status",
             "Live machine state (Idle, Run, Hold, Alarm, Door ...), position, feed, power and input pins. In "
             "Alarm, explains the alarm code and the next step.",
             handler=t_status),
        Tool("read_settings",
             "Read every $ setting ($$) and the firmware build info ($I) from the connected machine. Read-only.",
             handler=t_read_settings),
        Tool("explain_settings",
             "Explain each GRBL $ setting in plain language and flag the ones that are wrong for a diode laser "
             "(laser mode off, soft limits without homing, work area different from the machine profile ...). "
             "Reads the connected machine, or explains a pasted $$ dump. Never changes a setting: suggested fixes "
             "are commands for the person to type.",
             {"settings_text": _s("A pasted $$ dump (one $n=value per line). If omitted, reads the connected "
                                  "machine."),
              "profile": _s(PROFILE_DESC),
              "only": {"type": "array", "items": {"type": "string"}, "description": "Only these settings, e.g. "
                                                                                     "[\"$32\", \"$30\"]."}},
             handler=t_explain),
        Tool("run_doctor",
             "Full read-only setup check, in the order a new owner needs it: port and USB driver, firmware, alarm "
             "state, laser mode ($32), power scale ($30/$31), homing and soft limits, work area against "
             "$130/$131, lid/door reporting, then the steps only a person can do (origin and framing, focus, air "
             "assist, first-job safety). Each finding says what to do next.",
             {"port": _s("Port to check. If omitted, uses the open connection, or the only USB serial port."),
              "profile": _s(PROFILE_DESC)},
             handler=t_doctor),
        Tool("generate_test_grid",
             "Write a power x speed test grid as G-code and SVG (columns = power % of $30, rows = speed mm/min, "
             "labelled), optionally with kerfkit's slot gauge and kerf square as a second SVG. Writes files only; "
             "sends nothing to the machine. Choose powers and speeds with the person; there is no universal "
             "starting value.",
             {"powers_percent": {"type": "array", "items": {"type": "number"}, "description": "Column powers, "
                                 "percent of $30, each in (0, 100]."},
              "speeds_mm_min": {"type": "array", "items": {"type": "number"}, "description": "Row speeds in "
                                "mm/min (not mm/s)."},
              "s_max": _n("The machine's $30. Read from the connected machine if omitted."),
              "mode": _s("fill (scan lines, for engraving) or outline (for cutting).", enum=["fill", "outline"]),
              "cell_mm": _n("Cell size, default 10."), "gap_mm": _n("Gap between cells, default 3."),
              "line_interval_mm": _n("Scan line spacing for fill mode, default 0.2."),
              "passes": {"type": "integer", "description": "Passes per cell, default 1."},
              "origin_mm": {"type": "array", "items": {"type": "number"}, "description": "Lower-left corner [x, "
                            "y] in work coordinates, default [0, 0]."},
              "kerf_sheet_thickness_mm": _n("Also write kerfkit's slot gauge + kerf square for this sheet "
                                            "thickness."),
              "output_dir": _s("Directory for the files (default: the server's working directory)."),
              "output_basename": _s("File name without extension, default test-grid.")},
             ("powers_percent", "speeds_mm_min"), handler=t_grid),
    ]
    extra = getattr(server, "extra_tools", None)
    if callable(extra):
        tools += extra()
    return tools


def serve(server: PilotServer, stdin=None, stdout=None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    try:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                try:
                    out = server.handle(msg) if isinstance(msg, dict) else {
                        "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
                except Exception:  # pragma: no cover
                    traceback.print_exc(file=sys.stderr)
                    out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603,
                                                                            "message": "internal error"}}
            if out is not None:
                stdout.write(json.dumps(out) + "\n")
                stdout.flush()
    finally:
        server.shutdown("MCP client disconnected")


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="kerfkit-pilot-mcp", description="MCP server (stdio). Read-only by default.")
    ap.add_argument("--out-dir", help="where generated files go (default: current directory)")
    args = ap.parse_args(argv)
    serve(PilotServer(out_dir=args.out_dir))
    return 0
