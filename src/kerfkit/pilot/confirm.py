"""Confirmation at the machine: the step an MCP client cannot do.

How it works:

1. `run_job` (MCP) can only *request* a confirmation for one exact job hash. It never sees or accepts a code.
2. A person runs `kerfkit pilot console` in a terminal next to the machine. The console must be an interactive
   terminal (stdin and stdout are TTYs). It connects to the server over a local socket and asks for a challenge.
3. The server makes a fresh one-time code and sends it only to that console, together with the job summary, the
   caps and the safety checklist. The code is never written to the MCP channel or to the log.
4. The person reads the summary and types the code back, then answers the checklist. If the machine reports its
   lid as a GRBL Door state (profile says so), they must also open and close the lid within 30 s.
5. The server records a confirmation for that hash, valid for a short time and for one run.

What this protects against: an assistant connected only through MCP starting a job by itself, a job different
from the one the person looked at, and a confirmation given long before the job. It does not stop a program with
full shell access on the same computer from imitating the console; see SECURITY.md.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

CHECKLIST = (
    "The lid and front door are closed, and no interlock is bypassed.",
    "Fume extraction is running.",
    "Air assist is on (if the machine has it).",
    "A fire extinguisher is within reach.",
    "The material is not PVC, vinyl or anything containing chlorine.",
    "I will stay with the machine for the whole job and can reach the emergency stop.",
)
MAX_ATTEMPTS = 3


def state_dir() -> Path:
    base = os.environ.get("KERFKIT_PILOT_HOME") or os.path.join(os.path.expanduser("~"), ".kerfkit", "pilot")
    return Path(base)


class ConfirmBroker:
    def __init__(self, valid_seconds: float = 120.0, challenge_seconds: float = 120.0, door_cycle=None, audit=None):
        self.valid_seconds = valid_seconds
        self.challenge_seconds = challenge_seconds
        self.door_cycle = door_cycle      # callable(timeout) -> bool, set when the profile says Door is reported
        self.audit = audit
        self._lock = threading.Lock()
        self._pending: dict | None = None        # {"sha256", "summary", "at"}
        self._challenge: dict | None = None      # {"code", "sha256", "at", "attempts"}
        self._confirmed: dict | None = None      # {"sha256", "at"}

    def _log(self, kind, **kw):
        if self.audit is not None:
            self.audit.write(kind, **kw)

    def request(self, sha256: str, summary: dict) -> None:
        with self._lock:
            if self._pending and self._pending["sha256"] == sha256:
                return
            self._pending = {"sha256": sha256, "summary": summary, "at": time.monotonic()}
            self._challenge = None
            if self._confirmed and self._confirmed["sha256"] != sha256:
                self._confirmed = None
        self._log("confirm_requested", sha256=sha256)

    def pending(self) -> dict | None:
        with self._lock:
            if not self._pending:
                return None
            return {"sha256": self._pending["sha256"], "summary": self._pending["summary"],
                    "age_s": round(time.monotonic() - self._pending["at"], 1)}

    def challenge(self) -> dict:
        """For the machine-side console only."""
        with self._lock:
            if not self._pending:
                raise LookupError("no job is waiting for confirmation")
            code = f"{secrets.randbelow(10 ** 6):06d}"
            self._challenge = {"code": code, "sha256": self._pending["sha256"], "at": time.monotonic(), "attempts": 0}
            out = {"code": code, "sha256": self._pending["sha256"], "summary": self._pending["summary"],
                   "checklist": list(CHECKLIST), "expires_in_s": self.challenge_seconds,
                   "door_cycle_required": self.door_cycle is not None}
        self._log("confirm_challenge", sha256=out["sha256"])   # the code itself is never logged
        return out

    def answer(self, code: str, sha256: str, checklist_ok: bool) -> tuple[bool, str]:
        with self._lock:
            ch = self._challenge
            if not ch:
                return False, "no challenge is open; ask for a new code"
            if time.monotonic() - ch["at"] > self.challenge_seconds:
                self._challenge = None
                return False, "the code expired; ask for a new one"
            if ch["sha256"] != sha256 or not self._pending or self._pending["sha256"] != sha256:
                return False, "the job changed since the code was shown; check it again"
            ch["attempts"] += 1
            if not hmac.compare_digest(str(code).strip(), ch["code"]):
                if ch["attempts"] >= MAX_ATTEMPTS:
                    self._challenge = None
                    return False, "wrong code three times; ask for a new one"
                return False, "wrong code"
            if not checklist_ok:
                self._challenge = None
                return False, "the checklist was not confirmed; nothing will run"
        if self.door_cycle is not None and not self.door_cycle(30.0):
            with self._lock:
                self._challenge = None
            return False, "the lid was not opened and closed within 30 s"
        with self._lock:
            self._challenge = None
            self._confirmed = {"sha256": sha256, "at": time.monotonic()}
        self._log("confirmed", sha256=sha256)
        return True, f"confirmed; the job may start within {self.valid_seconds:g} s"

    def consume(self, sha256: str) -> bool:
        """True once per confirmation, for the confirmed hash, before it expires."""
        with self._lock:
            c = self._confirmed
            if not c or c["sha256"] != sha256:
                return False
            if time.monotonic() - c["at"] > self.valid_seconds:
                self._confirmed = None
                return False
            self._confirmed = None
            self._pending = None
        self._log("confirmation_used", sha256=sha256)
        return True

    def cancel(self, reason: str = "") -> None:
        with self._lock:
            self._pending = self._challenge = self._confirmed = None
        self._log("confirm_cancelled", reason=reason)


class ConsoleServer:
    """Local socket (127.0.0.1) the machine-side console talks to. Its address is written to console.json."""

    def __init__(self, broker: ConfirmBroker, stop_cb=None, state_cb=None):
        self.broker, self.stop_cb, self.state_cb = broker, stop_cb, state_cb
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(2)
        self._sock.settimeout(0.5)
        self.port = self._sock.getsockname()[1]
        self._closing = threading.Event()
        d = state_dir()
        d.mkdir(parents=True, exist_ok=True)
        self.info_path = d / "console.json"
        fd = os.open(self.info_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"host": "127.0.0.1", "port": self.port, "pid": os.getpid()}, fh)
        self._thread = threading.Thread(target=self._accept, name="pilot-console", daemon=True)
        self._thread.start()

    def _accept(self):
        while not self._closing.is_set():
            try:
                conn, _ = self._sock.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _reply(self, req: dict) -> dict:
        op = req.get("op")
        if op == "pending":
            return {"pending": self.broker.pending()}
        if op == "challenge":
            try:
                return self.broker.challenge()
            except LookupError as exc:
                return {"error": str(exc)}
        if op == "answer":
            ok, msg = self.broker.answer(req.get("code", ""), req.get("sha256", ""), bool(req.get("checklist_ok")))
            return {"ok": ok, "message": msg}
        if op == "stop":
            if self.stop_cb:
                self.stop_cb("stop requested at the machine-side console")
            return {"ok": True}
        if op == "state":
            return {"state": self.state_cb() if self.state_cb else None}
        return {"error": f"unknown op {op!r}"}

    def _serve(self, conn):
        conn.settimeout(600)
        with conn, conn.makefile("rw", encoding="utf-8", newline="\n") as fh:
            for line in fh:
                try:
                    req = json.loads(line)
                    out = self._reply(req if isinstance(req, dict) else {})
                except (ValueError, TypeError):
                    out = {"error": "bad request"}
                fh.write(json.dumps(out, default=str) + "\n")
                fh.flush()

    def close(self):
        self._closing.set()
        try:
            self._sock.close()
        finally:
            try:
                self.info_path.unlink()
            except OSError:
                pass


# --- the machine-side console (a person in a terminal) --------------------------------------------------------------
class _Client:
    def __init__(self, timeout: float = 5.0):
        info = json.loads((state_dir() / "console.json").read_text())
        self.sock = socket.create_connection((info["host"], info["port"]), timeout=timeout)
        self.fh = self.sock.makefile("rw", encoding="utf-8", newline="\n")

    def ask(self, **req) -> dict:
        self.fh.write(json.dumps(req) + "\n")
        self.fh.flush()
        line = self.fh.readline()
        if not line:
            raise ConnectionError("the kerfkit pilot server went away")
        return json.loads(line)


def _show(summary: dict) -> None:
    print("\n" + "=" * 64)
    print(" JOB WAITING FOR YOUR CONFIRMATION")
    print("=" * 64)
    for k in ("path", "material", "size_mm", "extents_mm", "peak_power_percent", "estimated_minutes", "caps",
              "frame_age_s", "sha256"):
        if summary.get(k) is not None:
            print(f"  {k.replace('_', ' '):<20} {summary[k]}")
    print("-" * 64)


def run_console(wait_minutes: float = 30.0, input_fn=input) -> int:
    """Interactive console a person runs next to the machine. Returns a process exit code."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("kerfkit pilot console must be run by a person in an interactive terminal next to the machine.",
              file=sys.stderr)
        return 2
    try:
        cli = _Client()
    except (OSError, ValueError, KeyError) as exc:
        print(f"No kerfkit-pilot-mcp server with run enabled is running ({exc}).", file=sys.stderr)
        return 2
    deadline = time.monotonic() + wait_minutes * 60
    print(f"Waiting for a job (up to {wait_minutes:g} min). Ctrl-C stops a running job at any time.")
    try:
        while time.monotonic() < deadline:
            if not cli.ask(op="pending").get("pending"):
                time.sleep(1.0)
                continue
            ch = cli.ask(op="challenge")
            if "code" not in ch:
                time.sleep(1.0)
                continue
            _show(ch["summary"])
            print(f"  One-time code (shown only here):   {ch['code']}")
            typed = input_fn("  Type the code to confirm, or press Enter to refuse: ").strip()
            if not typed:
                print("  Refused. Nothing will run.")
                return 1
            print("  Checklist: answer y to each.")
            ok = all(input_fn(f"   - {item} [y/N] ").strip().lower() == "y" for item in ch["checklist"])
            if ch.get("door_cycle_required"):
                print("  Now open the lid and close it again (within 30 s).")
            res = cli.ask(op="answer", code=typed, sha256=ch["sha256"], checklist_ok=ok)
            print("  " + res.get("message", ""))
            if not res.get("ok"):
                continue
            print("  The assistant may now start this job. Ctrl-C here stops it.")
            _watch(cli, deadline)
            return 0
        print("Timed out waiting for a job.")
        return 1
    except KeyboardInterrupt:
        try:
            cli.ask(op="stop")
            print("\nStop sent (feed hold + reset).")
        except Exception as exc:  # pragma: no cover
            print(f"\nCould not reach the server to stop: {exc}. Use the machine's emergency stop.")
        return 130


def _watch(cli: _Client, deadline: float) -> None:
    confirmed_at = time.time()
    while time.monotonic() < deadline:
        st = (cli.ask(op="state").get("state") or {})
        phase = st.get("phase")
        if phase == "running":
            print(f"\r  running: {st.get('sent', 0)}/{st.get('total', 0)} lines   ", end="", flush=True)
        elif phase in ("done", "aborted") and (st.get("started") or 0) >= confirmed_at - 1:
            print(f"\n  Job {phase}. {st.get('reason') or ''}")
            return
        time.sleep(0.5)
