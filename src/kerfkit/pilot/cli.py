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


def cmd_doctor(args) -> int:
    from .doctor import format_paste, format_report, run_doctor
    rep = run_doctor(port=args.port, profile=args.profile, software_s_max=args.s_max, job=args.job,
                     with_snapshot=args.paste)
    if args.paste:
        print(format_paste(rep))
    elif args.json:
        _print(rep, True)
    else:
        print(format_report(rep))
    return 1 if rep["summary"]["fail"] else 0


def _ask(step) -> str:
    """One question on the terminal. Empty input skips an optional question."""
    if step.get("options"):
        keys = list(step["options"])
        for i, k in enumerate(keys, 1):
            print(f"   {i}. {step['options'][k]}")
        while True:
            raw = input("   > ").strip()
            if raw.isdigit() and 1 <= int(raw) <= len(keys):
                return keys[int(raw) - 1]
            if raw in keys or (raw == "" and step.get("optional")):
                return raw or "skip"
            print(f"   Type 1-{len(keys)}.")
    return input("   > ").strip() or "skip"


def cmd_wizard(args) -> int:
    from .wizards import WIZARDS, format_wizard, list_wizards, run_wizard
    if not args.name:
        rows = list_wizards()
        if args.json:
            _print(rows, True)
        else:
            for w in rows:
                print(f"{w['id']:<18} {w['problem']}")
            print("\nRun one: kerfkit pilot wizard NAME [--port PORT] [--answer key=value ...]")
        return 0
    if args.name not in WIZARDS:
        print(f"unknown wizard {args.name!r}; known: {', '.join(WIZARDS)}", file=sys.stderr)
        return 2
    answers = {}
    for item in args.answer or []:
        k, sep, v = item.partition("=")
        if not sep:
            print(f"--answer takes key=value, got {item!r}", file=sys.stderr)
            return 2
        answers[k.strip()] = v.strip()
    snap = None
    if args.port:
        from .machine import open_link, snapshot
        link = open_link(args.port)
        try:
            snap = snapshot(link)
        finally:
            link.close()
    rep = run_wizard(args.name, answers, snap)
    interactive = not args.json and not args.no_input and sys.stdin.isatty()
    asked = set()
    while interactive:
        step = rep["next_question"] or _next_optional(rep, asked)
        if step is None:
            break
        asked.add(step["id"])
        print(f"\n{step['text']}")
        answers[step["id"]] = _ask(step)
        rep = run_wizard(args.name, answers, snap)
    if args.json:
        _print(rep, True)
    else:
        print(format_wizard(rep))
    return 0


def _next_optional(rep, asked):
    return next((s for s in rep["steps"] if s["kind"] == "ask" and "answer" not in s and s["id"] not in asked),
                None)


def _floats(text: str) -> list[float]:
    return [float(x) for x in text.replace(";", ",").split(",") if x.strip()]


def cmd_grid(args) -> int:
    from .testgrid import generate_test_grid
    res = generate_test_grid(_floats(args.powers), _floats(args.speeds), s_max=args.s_max, cell_mm=args.cell,
                             gap_mm=args.gap, mode=args.mode, line_interval_mm=args.interval, passes=args.passes,
                             kerf_sheet_thickness_mm=args.kerf_sheet)
    base = args.output
    with open(base + ".gcode", "w", encoding="utf-8") as fh:
        fh.write(res["gcode"])
    with open(base + ".svg", "w", encoding="utf-8") as fh:
        fh.write(res["svg"])
    written = [base + ".gcode", base + ".svg"]
    if "kerf_sheet_svg" in res:
        with open(base + "-kerf.svg", "w", encoding="utf-8") as fh:
            fh.write(res["kerf_sheet_svg"])
        written.append(base + "-kerf.svg")
    s = res["summary"]
    print(f"{s['cells']} cells, {s['size_mm'][0]} x {s['size_mm'][1]} mm. Wrote: {', '.join(written)}")
    print("Nothing was sent to a machine. Stay with the machine while the grid runs.")
    return 0


def cmd_console(args) -> int:
    from .confirm import run_console
    return run_console(wait_minutes=args.wait)


def cmd_mcp(args) -> int:
    from .mcp_server import main as mcp_main
    return mcp_main(args.rest)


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

    p = sub.add_parser("doctor", help="full read-only setup check with next steps")
    p.add_argument("--port", help="serial port or 'sim' (default: the only USB serial port)")
    p.add_argument("--profile", default=None, help="machine profile, e.g. falcon-a1")
    p.add_argument("--s-max", type=float, help="your laser software's S-value max, compared with $30")
    p.add_argument("--job", help="a G-code file to read against this machine (M3/M4, power, speed, travel)")
    p.add_argument("--paste", action="store_true", help="print a plain-text block to paste into a forum or ticket")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("wizard", help="guided fixes for common problems (read-only); no name lists them")
    p.add_argument("name", nargs="?", help="first-cut, no-response, alarm-homing, mirror-offset, not-firing, "
                                           "starting-settings, batch-drift")
    p.add_argument("--port", help="read the machine first (serial port or 'sim')")
    p.add_argument("--answer", action="append", metavar="KEY=VALUE", help="answer a question up front (repeatable)")
    p.add_argument("--no-input", action="store_true", help="do not ask on the terminal; use --answer only")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_wizard)

    p = sub.add_parser("grid", help="write a power x speed test grid (G-code + SVG); sends nothing")
    p.add_argument("--powers", required=True, help="column powers in percent of $30, e.g. 20,30,40")
    p.add_argument("--speeds", required=True, help="row speeds in mm/min, e.g. 1000,2000,3000")
    p.add_argument("--s-max", type=float, required=True, help="the machine's $30")
    p.add_argument("--mode", choices=["fill", "outline"], default="fill")
    p.add_argument("--cell", type=float, default=10.0, help="cell size mm (default 10)")
    p.add_argument("--gap", type=float, default=3.0, help="gap mm (default 3)")
    p.add_argument("--interval", type=float, default=0.2, help="fill line interval mm (default 0.2)")
    p.add_argument("--passes", type=int, default=1)
    p.add_argument("--kerf-sheet", type=float, default=None, help="also write kerfkit's kerf test sheet for this "
                                                                  "thickness (mm)")
    p.add_argument("-o", "--output", default="test-grid", help="output path without extension")
    p.set_defaults(fn=cmd_grid)

    p = sub.add_parser("console", help="machine-side console: confirm a job by typing the one-time code it shows, "
                                       "Ctrl-C stops a running job. Run it yourself, next to the machine")
    p.add_argument("--wait", type=float, default=30.0, help="minutes to wait for a job (default 30)")
    p.set_defaults(fn=cmd_console)

    p = sub.add_parser("mcp", help="run the MCP server on stdio (read-only unless flags say otherwise)",
                       add_help=False)
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_mcp)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except RuntimeError as exc:  # missing pyserial and similar setup problems: one clear line, no traceback
        print(f"kerfkit pilot: {exc}", file=sys.stderr)
        return 2
