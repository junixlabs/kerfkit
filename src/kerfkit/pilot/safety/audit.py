"""Append-only JSON-lines log of everything sent to and received from the controller, plus refusals, confirmations
and stops. One file per session. The log is for the owner: it records what happened, it does not prevent anything."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path


def default_log_dir() -> Path:
    base = os.environ.get("KERFKIT_PILOT_HOME") or os.path.join(os.path.expanduser("~"), ".kerfkit", "pilot")
    return Path(base) / "logs"


class AuditLog:
    def __init__(self, path: str | os.PathLike | None = None):
        if path is None:
            d = default_log_dir()
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"session-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.jsonl"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fh = open(self.path, "a", encoding="utf-8")

    def write(self, kind: str, **fields) -> None:
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "mono": round(time.monotonic(), 4),
               "kind": kind, **fields}
        line = json.dumps(rec, default=str)
        with self._lock:
            if self._fh.closed:
                return
            self._fh.write(line + "\n")
            self._fh.flush()

    def tx(self, data: bytes) -> None:
        self.write("tx", data=data.decode("ascii", "backslashreplace"))

    def rx(self, line: str) -> None:
        self.write("rx", data=line)

    def records(self) -> list[dict]:
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()


class NullAudit(AuditLog):
    """For pure parsing helpers and tests that do not care. Keeps records in memory."""

    def __init__(self):  # noqa: D401 - no file
        self._lock = threading.Lock()
        self._mem: list[dict] = []
        self.path = None

    def write(self, kind: str, **fields) -> None:
        with self._lock:
            self._mem.append({"kind": kind, **fields})

    def records(self) -> list[dict]:
        with self._lock:
            return list(self._mem)

    def close(self) -> None:
        pass
