"""kerfkit pilot command line. Every command here is read-only unless its help says otherwise."""
from __future__ import annotations

import argparse
import json
import sys

from .. import __version__
from .grbl import protocol as P
from .grbl.codes import explain_alarm
from .grbl.settings import explain_settings
from .profiles import get_profile
from .transport.serial import list_ports


def _print(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=1, default=lambda o: o.as_dict() if hasattr(o, "as_dict") else str(o)))


def cmd_ports(args) -> int:
    ports = list_ports()
    if args.json:
        _print(ports, True)
        return 0
    if not ports:
        print("No serial ports found. Plug in the USB cable and switch the machine on.")
        return 1
    for p in ports:
        chip = f"  [{p['chip']}]" if p["chip"] else ""
        print(f"{p['device']}  {p['description'] or ''}{chip}")
    return 0


def _settings_report(settings: dict, profile) -> list[dict]:
    return explain_settings(settings, profile)


def _print_settings(rows) -> None:
    mark = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL", "info": "    "}
    for r in rows:
        vm = f" ({r['value_meaning']})" if r.get("value_meaning") else ""
        print(f"{mark.get(r['verdict'], '    ')} {r['setting']:>5} = {r['value']!s:<10} {r['name']}{vm}")
        if r.get("advice"):
            print(f"      {r['advice']}")


def cmd_explain(args) -> int:
    profile = get_profile(args.profile)
    if args.settings_file:
        with open(args.settings_file, encoding="utf-8") as fh:
            settings = P.parse_settings(fh.read().splitlines())
    else:
        from .machine import open_link
        link = open_link(args.port)
        try:
            settings = link.settings()
        finally:
            link.close()
    if not settings:
        print("No $ settings found.", file=sys.stderr)
        return 1
    rows = _settings_report(settings, profile)
    if args.json:
        _print(rows, True)
    else:
        _print_settings(rows)
    return 0


def cmd_read(args) -> int:
    from .machine import open_link, snapshot
    link = open_link(args.port)
    try:
        snap = snapshot(link)
    finally:
        link.close()
    if args.json:
        _print(snap, True)
        return 0
    st, bi = snap["status"], snap["build_info"]
    print(f"Port: {snap['port']}   banner: {snap['banner'] or '(none seen)'}")
    if bi:
        print(f"Firmware: Grbl {bi.version} {bi.build_date} {bi.user_string}".rstrip())
    if st:
        print(f"State: {st.state}" + (f"   position {st.mpos}" if st.mpos else ""))
        if st.alarm and snap["last_alarm"]:
            a = explain_alarm(snap["last_alarm"])
            print(f"ALARM:{a['code']} {a['name']}: {a['meaning']}")
    for k, v in snap["errors"].items():
        print(f"could not read {k}: {v}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="kerfkit pilot", description=__doc__)
    ap.add_argument("--version", action="version", version=f"kerfkit pilot {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ports", help="list serial ports and the USB chip behind each")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_ports)

    p = sub.add_parser("read", help="connect and read status, firmware and settings (read-only)")
    p.add_argument("--port", required=True, help="serial port, or 'sim' for the built-in simulator")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_read)

    p = sub.add_parser("explain", help="explain every $ setting in plain language")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--port", help="read $$ from this port ('sim' for the simulator)")
    src.add_argument("--settings-file", help="a saved $$ dump (text, one $n=value per line)")
    p.add_argument("--profile", default=None, help="machine profile, e.g. falcon-a1")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_explain)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except RuntimeError as exc:  # missing pyserial and similar setup problems: one clear line, no traceback
        print(f"kerfkit pilot: {exc}", file=sys.stderr)
        return 2
