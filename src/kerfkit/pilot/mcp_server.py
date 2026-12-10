"""kerfkit pilot MCP server (stdio, JSON-RPC 2.0, one message per line).

    kerfkit-pilot-mcp                       read-only tools (default)
    kerfkit-pilot-mcp --enable-frame        + frame_job (laser-off framing moves)
    kerfkit-pilot-mcp --enable-run          + frame_job and run_job (needs a person at the machine-side console)

Tool names, descriptions and schemas live in TOOLS below and nowhere else: docs/TOOLS.md and the README tool table
are generated from them (scripts/gen_tool_docs.py), and CI fails when the docs drift.

What an MCP client can NOT do here, by construction: send anything but the read-only allowlist to the machine,
confirm a job, or change the power/time caps. See SECURITY.md.
"""
from __future__ import annotations

import json
import os
import sys
import signal
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Callable

from .. import __version__
from .doctor import run_doctor
from .grbl import protocol as P
from .grbl.codes import explain_alarm
from .grbl.settings import explain_settings
from .profiles import PROFILES, get_profile
from .confirm import ConfirmBroker, ConsoleServer
from .job.controller import JobController, RunRefused
from .profiles import Caps
from .safety.audit import AuditLog
from .transport.serial import list_ports

PROTOCOL = "2025-06-18"
# Run caps when the owner passes no flags. MocMakes defaults for first sessions, not manufacturer values.
DEFAULT_CAPS = Caps(max_power_percent=60.0, max_minutes=10.0, frame_freshness_minutes=10.0,
                    confirm_valid_seconds=120.0, source="kerfkit-pilot-mcp defaults")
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
MODES = (("default (read-only)", {}), ("--enable-frame", {"enable_frame": True}), ("--enable-run", {"enable_run": True}))

PROFILE_DESC = "Machine profile: " + ", ".join(sorted(PROFILES)) + " (aliases: falcon-a1, generic). Default generic."


class PilotServer:
    """Holds at most one machine connection. All machine access goes through GrblLink and its safety gate."""

    def __init__(self, enable_frame: bool = False, enable_run: bool = False, allow_frame_dot: bool = False,
                 caps: Caps | None = None, audit: AuditLog | None = None, transport_factory=None,
                 out_dir: str | None = None, start_console: bool | None = None, frame_feed: float = 3000.0,
                 watchdog_period: float = 0.2, stale_after: float = 1.0):
        self.enable_run = enable_run
        self.enable_frame = enable_frame or enable_run
        self.allow_frame_dot = allow_frame_dot
        self.audit = audit
        self.transport_factory = transport_factory
        self.out_dir = out_dir or os.getcwd()
        self.link = None
        self.profile = get_profile(None)
        self.lock = threading.RLock()
        self.caps = caps or DEFAULT_CAPS
        self.broker = None
        self.console = None
        self.controller = None
        if self.enable_run:
            self.broker = ConfirmBroker(valid_seconds=self.caps.confirm_valid_seconds, audit=None)
        if self.enable_frame:
            self.controller = JobController(self, self.caps, broker=self.broker, allow_frame_dot=allow_frame_dot,
                                            frame_feed=frame_feed, watchdog_period=watchdog_period,
                                            stale_after=stale_after)
        if self.enable_run and (start_console if start_console is not None else True):
            self.console = ConsoleServer(self.broker, stop_cb=self.stop_job, state_cb=self.job_state)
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
            if self.broker is not None:
                self.broker.audit = self.audit
                self.broker.door_cycle = self._door_cycle if self.profile.door_reports_in_status else None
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

    def _door_cycle(self, timeout: float) -> bool:
        """Wait for the lid to be opened and closed again (only used when the profile says Door is reported)."""
        link = self.need_link()
        deadline = time.monotonic() + timeout
        seen_open = False
        while time.monotonic() < deadline:
            try:
                st = link.status(timeout=1.0)
            except Exception:
                return False
            if st.door_open:
                seen_open = True
            elif seen_open:
                return True
            time.sleep(0.2)
        return False

    def job_state(self) -> dict | None:
        return self.controller.state() if self.controller is not None else None

    def stop_job(self, reason: str = "stop requested") -> dict:
        if self.controller is not None:
            return self.controller.stop(reason)
        if self.link is not None:
            self.link.emergency_stop(reason)
        return {"stopped": True, "reason": reason, "sent": ["feed hold (!)", "soft reset (0x18)"]}

    def extra_tools(self) -> list:
        return job_tools(self)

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
        if self.controller is not None and self.controller._busy():
            self.controller.stop(reason)
            self.controller.wait(5.0)
        if self.console is not None:
            self.console.close()
            self.console = None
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
        job = server.job_state()
        if job is not None:
            out["job"] = job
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

    def not_while_moving():
        job = server.job_state()
        if job is not None and job.get("phase") in ("starting", "framing", "running"):
            raise RuntimeError(f"a job is {job['phase']}: reading settings now would interleave with the stream. "
                               "Wait until it finishes, or call stop.")

    def t_doctor(a):
        not_while_moving()
        prof = a.get("profile") or (server.profile.id if server.link else None)
        extra = {"software_s_max": a.get("software_s_max"), "job": a.get("job_path")}
        if server.link is not None and not a.get("port"):
            with server.lock:
                return run_doctor(profile=prof, link=server.need_link(), **extra)
        port = a.get("port")
        if port and server.transport_factory:
            from .machine import open_link
            link = open_link(port, audit=server._audit(), transport=server.transport_factory(port))
            try:
                return run_doctor(port=port, profile=prof, link=link, **extra)
            finally:
                link.close()
        return run_doctor(port=port, profile=prof, **extra)

    def t_list_wizards(a):
        from .wizards import list_wizards
        return {"wizards": list_wizards(),
                "how": "Call run_wizard with a name. It returns the steps, the next question and a diagnosis; ask the "
                       "person the next question, then call run_wizard again with all answers so far."}

    def t_run_wizard(a):
        from .wizards import WIZARDS, run_wizard
        name = a["name"]
        if name not in WIZARDS:
            raise ValueError(f"unknown wizard {name!r}; known: {', '.join(WIZARDS)}")
        snap = None
        if server.link is not None and WIZARDS[name].needs_machine:
            not_while_moving()
            from .machine import snapshot
            with server.lock:
                snap = snapshot(server.need_link())
        return run_wizard(name, a.get("answers") or {}, snap)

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
             "Full read-only setup check, in the order a new owner needs it: port and USB driver, other programs "
             "holding the port, firmware and GRBL version, alarm state and stuck switches, laser mode ($32), power "
             "scale ($30/$31, and against the software's S-value max), homing corner, soft limits, leftover work "
             "offsets ($#), parser state ($G), startup lines ($N), top speed in mm/min and mm/s, work area against "
             "$130/$131, lid/door reporting, an optional G-code job, then the steps only a person can do (origin and "
             "framing, focus, air assist, first-job safety). Each finding says what to do next.",
             {"port": _s("Port to check. If omitted, uses the open connection, or the only USB serial port."),
              "profile": _s(PROFILE_DESC),
              "software_s_max": _n("The S-value max set in the person's laser software; compared with $30 (a "
                                   "mismatch is a common cause of a weak laser)."),
              "job_path": _s("A G-code file to read against this machine: M3 vs M4, power above $30, feed rates "
                             "against $110/$111 (mm/s vs mm/min mix-ups), travel against $130/$131. Read only.")},
             handler=t_doctor),
        Tool("list_wizards",
             "List the guided wizards for common laser problems: first-cut, no-response, alarm-homing, "
             "mirror-offset, not-firing (weak laser, $30/$32, M3/M4, mm/s vs mm/min), starting-settings and "
             "batch-drift. Each lists its questions. Read-only.",
             handler=t_list_wizards),
        Tool("run_wizard",
             "Run one wizard: returns its ordered steps (read = kerfkit reads the machine; ask = a question for "
             "the person; do = something the PERSON does in their own laser software, such as homing or framing "
             "with the laser off; info), the next unanswered question, and a diagnosis from the answers so far plus "
             "the connected machine, if any. Stateless: pass every answer each time. Read-only: it never moves the "
             "head or fires the beam, and you must not claim it did a 'do' step.",
             {"name": _s("Wizard id from list_wizards."),
              "answers": {"type": "object", "description": "Answers so far, question id -> value (a choice key "
                          "from the step's options, a number, or text). 'skip' skips an optional question.",
                          "additionalProperties": True}},
             ("name",), handler=t_run_wizard),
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


def job_tools(server: PilotServer) -> list:
    def t_frame(a):
        try:
            return server.controller.frame(a["path"], a.get("dot_percent", 0.0), a.get("feed_mm_min"))
        except RunRefused as exc:
            raise RuntimeError(str(exc)) from None

    def t_run(a):
        try:
            return server.controller.run(a["path"], a.get("material"))
        except RunRefused as exc:
            raise RuntimeError(str(exc)) from None

    def t_stop(a):
        return server.stop_job("stop requested by the assistant")

    return [
        Tool("stop",
             "Stop the machine now: feed hold, then soft reset. Always available, in every mode, and always safe to "
             "call. Use it the moment anything looks wrong.",
             handler=t_stop, read_only=False),
        Tool("frame_job",
             "Trace the bounding box of a G-code job with the laser OFF (M5, S0 on every move) so the person can "
             "see where it will land. Refuses unless the machine is Idle with the lid closed and the box fits "
             "$130/$131. A framed job hash stays valid for a few minutes; run_job needs it.",
             {"path": _s("Path to the .gcode / .nc file."),
              "dot_percent": _n("Dim positioning dot in percent of $30, at most 1. Only if the owner started the "
                                "server with --allow-frame-dot; default 0 (laser off)."),
              "feed_mm_min": _n("Framing speed in mm/min (default set at server start).")},
             ("path",), requires="frame", read_only=False, handler=t_frame),
        Tool("run_job",
             "Run a G-code job on the laser. Only exists when the owner started the server with --enable-run. "
             "Refuses unless: this exact file was framed recently, a person confirmed this exact job on the "
             "machine-side console (`kerfkit pilot console`, one-time code shown only there), peak power and "
             "estimated time are within the caps, laser mode is on, M4 only, it fits the machine, and the machine "
             "is Idle with the lid closed. The first call registers the job for confirmation and is refused; call "
             "again after the person confirms. You cannot confirm on their behalf.",
             {"path": _s("Path to the .gcode / .nc file (the same one you framed)."),
              "material": _s("What is being cut or engraved, e.g. '3 mm birch plywood'. PVC/vinyl are refused.")},
             ("path",), requires="run", read_only=False, handler=t_run),
    ]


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
    ap = argparse.ArgumentParser(prog="kerfkit-pilot-mcp", description="kerfkit pilot MCP server (stdio). Read-only "
                                 "unless the machine owner passes the flags below.")
    ap.add_argument("--out-dir", help="where generated files go (default: current directory)")
    ap.add_argument("--enable-frame", action="store_true", help="allow frame_job: laser-off framing moves")
    ap.add_argument("--enable-run", action="store_true",
                    help="allow run_job (implies --enable-frame). Every job still needs a fresh frame and a "
                         "confirmation typed by a person in `kerfkit pilot console`")
    ap.add_argument("--allow-frame-dot", action="store_true", help="allow a framing dot of at most 1 %% of $30")
    ap.add_argument("--max-power-percent", type=float, default=DEFAULT_CAPS.max_power_percent,
                    help="peak power cap in %% of $30 (default %(default)g; a machine profile may set a lower one)")
    ap.add_argument("--max-minutes", type=float, default=DEFAULT_CAPS.max_minutes,
                    help="estimated job time cap (default %(default)g)")
    ap.add_argument("--frame-valid-minutes", type=float, default=DEFAULT_CAPS.frame_freshness_minutes,
                    help="how long a frame counts for run_job (default %(default)g)")
    ap.add_argument("--frame-feed", type=float, default=3000.0, help="framing speed mm/min (default %(default)g)")
    args = ap.parse_args(argv)
    for name in ("max_power_percent", "max_minutes", "frame_valid_minutes", "frame_feed"):
        v = getattr(args, name)
        if not v > 0:
            ap.error(f"--{name.replace('_', '-')} must be > 0")
    if args.max_power_percent > 100:
        ap.error("--max-power-percent must be at most 100")
    caps = Caps(max_power_percent=args.max_power_percent, max_minutes=args.max_minutes,
                frame_freshness_minutes=args.frame_valid_minutes, confirm_valid_seconds=120.0,
                source="kerfkit-pilot-mcp command line")
    server = PilotServer(enable_frame=args.enable_frame, enable_run=args.enable_run,
                         allow_frame_dot=args.allow_frame_dot, caps=caps, out_dir=args.out_dir,
                         frame_feed=args.frame_feed)
    if args.enable_run:
        print("kerfkit-pilot-mcp: run mode enabled. Jobs need a person at `kerfkit pilot console`.", file=sys.stderr)

    def on_signal(signum, frame):
        server.shutdown(f"signal {signum}")
        raise SystemExit(130)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, on_signal)
        except (ValueError, OSError):  # pragma: no cover - not in the main thread / platform without it
            pass
    serve(server)
    return 0
