"""Setup doctor: read the machine (read-only), compare with what a working diode-laser setup needs, and say what to do
next in plain words.

Levels: fail (fix before cutting), warn (probably wrong), ok, info (worth knowing), todo (a step only a person at the
machine can do). The doctor never changes a setting: when a fix is a `$` command, it prints the command for the owner
to type in their laser software's console.
"""
from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass

from .grbl.codes import explain_alarm
from .grbl.settings import explain_setting
from .profiles import Profile, get_profile
from .transport.base import TransportLost
from .transport.serial import list_ports

LEVELS = ("fail", "warn", "ok", "info", "todo")


@dataclass
class Check:
    id: str
    title: str
    level: str
    detail: str
    fix: str = ""
    source: str = ""

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v != ""}


def _num(settings: dict, k):
    try:
        return float(settings[k])
    except (KeyError, TypeError, ValueError):
        return None


# --- 1. ports and drivers --------------------------------------------------------------------------------------------
def check_ports(ports: list[dict], port: str | None) -> list[Check]:
    out: list[Check] = []
    usb = [p for p in ports if p.get("usb")]
    if port == "sim":
        return [Check("port", "Port", "info", "Using the built-in simulator, not a real machine.")]
    if not ports:
        out.append(Check("port", "Serial port", "fail", "No serial ports found.",
                         "Plug in the USB cable, switch the machine on, try another cable (some are charge-only) and "
                         "another USB port. On Windows, open Device Manager > Ports (COM & LPT)."))
        return out
    known = [p for p in usb if p.get("chip")]
    lines = [f"{p['device']} ({p['chip'] or p['description'] or 'unknown'})" for p in ports]
    out.append(Check("ports", "Serial ports", "ok" if usb else "warn", "Found: " + "; ".join(lines),
                     "" if usb else "None of these is a USB device. Is the laser plugged in and switched on?"))
    for p in known:
        out.append(Check(f"driver:{p['device']}", f"Driver for {p['device']}", "info",
                         f"{p['chip']} USB-serial chip (USB id {p['vid']}:{p['pid']}). Driver: {p['driver_hint']}."))
    if port:
        if port not in {p["device"] for p in ports}:
            out.append(Check("port_choice", "Chosen port", "warn", f"{port} is not in the list of ports the system "
                             f"sees.", "Pick one from the list above."))
        elif sys.platform.startswith("linux") and os.path.exists(port) and not os.access(port, os.R_OK | os.W_OK):
            out.append(Check("port_permission", "Permission", "fail", f"You may not open {port}.",
                             "sudo usermod -aG dialout $USER, then log out and back in."))
    elif len(usb) > 1:
        out.append(Check("port_choice", "Which port?", "todo", "More than one USB serial device is connected.",
                         "Unplug the laser, run `kerfkit pilot ports`, plug it back in and see which port appears."))
    return out


def pick_port(ports: list[dict]) -> str | None:
    """The one USB serial port, if there is exactly one."""
    usb = [p for p in ports if p.get("usb")]
    return usb[0]["device"] if len(usb) == 1 else None


# --- 2. firmware and state -------------------------------------------------------------------------------------------
def check_firmware(snap: dict) -> list[Check]:
    bi = snap.get("build_info")
    if not snap.get("banner") and not bi:
        return [Check("firmware", "Controller answer", "fail", "The port opened but no GRBL controller answered.",
                      "Check the machine is on and that this is the laser's port. GRBL talks at 115200 baud by "
                      "default. If the machine runs something other than GRBL (Ruida, Marlin), this tool does not "
                      "support it yet.")]
    if bi and bi.is_grbl_11:
        extra = f" ({bi.user_string})" if bi.user_string else ""
        return [Check("firmware", "Firmware", "ok", f"Grbl {bi.version} built {bi.build_date or '?'}{extra}.")]
    ver = bi.version if bi else snap.get("banner")
    return [Check("firmware", "Firmware", "warn", f"Firmware reports {ver!r}, not GRBL 1.1.",
                  "kerfkit pilot is tested with GRBL 1.1. Reading is fine; jobs stay disabled for other firmware.")]


def check_state(snap: dict, profile: Profile) -> list[Check]:
    st = snap.get("status")
    if st is None:
        return [Check("state", "Machine state", "warn", "No status report came back.",
                      "If this repeats, the controller may be busy or rebooting.")]
    if st.alarm:
        machine = "falcon-a1" if profile.id.startswith("creality-falcon-a1") else None
        code = snap.get("last_alarm")
        if code is not None:
            a = explain_alarm(code, machine)
            detail = f"ALARM:{code} {a['name']}. {a['meaning']}" + (f" {a['machine_note']}" if a.get("machine_note")
                                                                    else "")
            return [Check("state", "Machine state", "fail", detail, a["next_step"])]
        return [Check("state", "Machine state", "fail", "The machine is in Alarm (it often starts this way when "
                      "homing is enabled).", "Home the machine from your laser software, or unlock ($X) if it has "
                      "no homing switches.")]
    if st.door_open:
        return [Check("state", "Machine state", "warn", "The lid or door is open (Door state).",
                      "Close it. Never bypass the interlock.")]
    return [Check("state", "Machine state", "ok", f"{st.state}.")]


# --- 3. settings -----------------------------------------------------------------------------------------------------
def check_settings(settings: dict, profile: Profile) -> list[Check]:
    out: list[Check] = []
    if not settings:
        return [Check("settings", "Settings", "warn", "Could not read $$.", "Try again with the machine Idle.")]

    def from_explainer(n, cid, title):
        if n not in settings:
            out.append(Check(cid, title, "warn", f"${n} was not in the settings list."))
            return
        r = explain_setting(n, settings[n], settings, profile)
        level = {"ok": "ok", "warn": "warn", "fail": "fail"}.get(r["verdict"], "info")
        out.append(Check(cid, title, level, f"${n}={settings[n]} ({r['name']}). {r['advice']}".strip()))

    # $32 laser mode
    lm = _num(settings, 32)
    if lm == 1:
        out.append(Check("laser_mode", "Laser mode ($32)", "ok", "$32=1: the beam is off during rapid moves."))
    else:
        out.append(Check("laser_mode", "Laser mode ($32)", "fail",
                         "$32 is not 1. In spindle mode the head stops at every power change (burn marks) and the "
                         "beam can stay on during rapid moves.",
                         "Type $32=1 in your laser software's console, then read the settings again.",
                         "https://github.com/gnea/grbl/wiki/Grbl-v1.1-Laser-Mode"))
    # $30 / $31 power scale
    smax, smin = _num(settings, 30), _num(settings, 31)
    if smax is None or smax <= 0:
        out.append(Check("power_scale", "Power scale ($30)", "fail", "$30 is missing or 0, so no power value means "
                         "anything."))
    else:
        out.append(Check("power_scale", "Power scale ($30)", "info",
                         f"$30={smax:g}: S{smax:g} means 100 % power.",
                         f"Set 'S-value max' in LightBurn (or the max power setting in your software) to {smax:g}."))
        if smin is not None and smin >= smax:
            out.append(Check("power_min", "Minimum power ($31)", "fail", f"$31={smin:g} is not below $30.",
                             "$31 must be lower than $30."))
    if _num(settings, 13) == 1:
        out.append(Check("units", "Report units ($13)", "warn", "Positions are reported in inches.",
                         "Most laser software expects mm: $13=0."))
    # homing and limits
    homing, soft, hard = _num(settings, 22), _num(settings, 20), _num(settings, 21)
    if homing == 1:
        out.append(Check("homing", "Homing ($22)", "ok", "Homing is enabled: home after every power-up so the "
                         "machine knows where its corner is."))
    else:
        out.append(Check("homing", "Homing ($22)", "info", "Homing is off. The machine's zero is wherever the head "
                         "sits when it is switched on.", "Before switching on, move the head by hand (power off) to "
                         "the corner your software uses as origin, or use 'current position' as job origin."))
    if soft == 1 and homing != 1:
        out.append(Check("soft_limits", "Soft limits ($20)", "fail", "Soft limits are on but homing is off; GRBL "
                         "will not accept this (error 10).", "Turn homing on ($22=1) or soft limits off ($20=0)."))
    elif soft == 1:
        out.append(Check("soft_limits", "Soft limits ($20)", "ok", "Soft limits on: moves outside $130/$131 are "
                         "refused before they happen."))
    elif homing == 1:
        out.append(Check("soft_limits", "Soft limits ($20)", "info", "Soft limits are off although homing is on.",
                         "With homing working, $20=1 makes the controller refuse jobs that do not fit."))
    if hard == 1:
        out.append(Check("hard_limits", "Hard limits ($21)", "info", "Hard limits on: hitting a switch during a job "
                         "stops everything with ALARM:1."))
    # work area against $130/$131
    x, y = _num(settings, 130), _num(settings, 131)
    if profile.work_area_mm and x is not None and y is not None:
        wx, wy = profile.work_area_mm
        if abs(x - wx) <= 1 and abs(y - wy) <= 1:
            out.append(Check("work_area", "Work area ($130/$131)", "ok",
                             f"{x:g} x {y:g} mm matches the {profile.name} ({wx:g} x {wy:g} mm, maker's figure)."))
        else:
            out.append(Check("work_area", "Work area ($130/$131)", "warn",
                             f"Controller says {x:g} x {y:g} mm; the {profile.name} is {wx:g} x {wy:g} mm (maker's "
                             f"figure).", "Do not change it yet: compare with the maker's settings or a fresh $$ "
                             "backup first. Make sure your software's bed size matches the real machine."))
    elif x is not None and y is not None:
        out.append(Check("work_area", "Work area ($130/$131)", "info", f"Controller travel is {x:g} x {y:g} mm.",
                         "Check this matches your machine's real work area and your software's bed size."))
    # direction invert / mirrored output
    d = _num(settings, 3)
    if d:
        from_explainer(3, "direction", "Direction invert ($3)")
    from_explainer(10, "status_mask", "Status report ($10)")
    # profile-known values (only ones read from a real machine)
    for n, want in profile.expected_settings.items():
        got = _num(settings, n)
        if got is not None and abs(got - float(want)) > 1e-6:
            out.append(Check(f"expected:{n}", f"${n}", "warn", f"${n}={got:g}; a {profile.name} was read with "
                             f"${n}={want}."))
    return out


def check_door(snap: dict, profile: Profile) -> list[Check]:
    bi = snap.get("build_info")
    compiled = bi.door_input_compiled if bi else None
    if compiled is True:
        msg = "The firmware has the safety-door input compiled in."
    elif compiled is False:
        msg = "The firmware does not list the safety-door input."
    else:
        msg = "Could not tell whether the firmware has a safety-door input."
    if profile.door_reports_in_status is None:
        return [Check("door", "Lid/door reporting", "todo", msg + " It is not yet known whether opening the lid "
                      "shows up as 'Door' in the status.", "With the laser idle, run `kerfkit pilot read` with the "
                      "lid closed, then open it and run it again: does the state say Door? Report the answer in an "
                      "issue so the profile can be filled in.")]
    return [Check("door", "Lid/door reporting", "info", msg + (" Opening the lid shows up as Door in the status."
                  if profile.door_reports_in_status else " Opening the lid does not show up in the status."))]


# --- 4. guidance only a person can do --------------------------------------------------------------------------------
def guidance(settings: dict, profile: Profile) -> list[Check]:
    homing = _num(settings, 22) == 1 if settings else False
    origin = ("Home the machine first. " if homing else "") + (
        "In your laser software, set the machine's origin corner to the corner the head homes to (or sits in at "
        "power-up when there is no homing). Place a small test shape (two 10 mm squares) and press Frame with the laser OFF: the "
        "head should trace exactly where you expect on the bed. If it traces mirrored, fix the origin setting in "
        "the software, not $3.")
    out = [
        Check("origin", "Origin and framing", "todo", origin,
              source="https://docs.lightburnsoftware.com/Troubleshooting/JobQuality/MirroredOrBackwards/"),
        Check("focus", "Focus", "todo", profile.focus + " Re-check the focus every time the material thickness "
              "changes; a sheet that is not flat goes out of focus in places."),
        Check("air_assist", "Air assist", "todo", profile.air_assist),
        Check("first_job", "Before the first job", "todo",
              "Lid and door closed, never bypassed. Fume extraction running. Fire extinguisher within reach. Stay "
              "with the machine for the whole job: a camera feed does not count as watching. Start with a small "
              "test grid at low power.", source="https://docs.lightburnsoftware.com/2.1/Safety/FireSafety/"),
    ]
    for issue in profile.known_issues:
        out.append(Check("known_issue", "Known issue on this machine", "info", issue["issue"],
                         source=issue["source"]))
    return out


def run_doctor(port: str | None = None, profile: Profile | str | None = None, link=None, ports: list | None = None,
               snap: dict | None = None, software_s_max: float | None = None, job: str | None = None,
               process_names: list | None | bool = False, with_snapshot: bool = False) -> dict:
    """Full read-only check. Pass `link` to reuse an open connection, or `port` to open one for the check.

    software_s_max: the S-value max your laser software uses (compared with $30). job: a G-code file to read against
    this machine. process_names: running program names (tests); False lists them now. with_snapshot: also return
    the raw snapshot (for `format_paste`)."""
    prof = profile if isinstance(profile, Profile) else get_profile(profile)
    ports = list_ports() if ports is None else ports
    if port is None and link is not None:
        port = getattr(link, "port", None)
    checks = check_ports(ports, port)
    if port is None and link is None and snap is None:
        port = pick_port(ports)
        if port:
            checks.append(Check("port_auto", "Port", "info", f"Using {port}, the only USB serial device."))
    opened = None
    if snap is None:
        if link is None and port:
            from .machine import open_link
            try:
                link = opened = open_link(port)
            except TransportLost as exc:
                checks.append(Check("connect", "Connect", "fail", str(exc)))
            except NotImplementedError as exc:
                checks.append(Check("connect", "Connect", "fail", str(exc)))
        if link is not None:
            from .machine import snapshot
            try:
                snap = snapshot(link)
            finally:
                if opened is not None:
                    opened.close()
    if snap is not None:
        checks += check_firmware(snap)
        checks += check_state(snap, prof)
        checks += check_settings(snap.get("settings") or {}, prof)
        checks += check_door(snap, prof)
        settings = snap.get("settings") or {}
    else:
        settings = {}
        if not any(c.level == "fail" for c in checks):
            checks.append(Check("connect", "Connect", "todo", "No machine was read.", "Run the doctor with a port."))
    from .diagnose import run_extra_checks
    if port == "sim" and process_names is False:
        process_names = []  # the simulator holds no port
    connected = None if snap is None and link is None else bool(snap and (snap.get("banner") or
                                                                         snap.get("build_info")))
    checks += run_extra_checks(snap, prof, software_s_max=software_s_max, job=job, process_names=process_names,
                               connected=connected)
    checks += guidance(settings, prof)
    summary = {lv: sum(1 for c in checks if c.level == lv) for lv in LEVELS}
    rep = {"profile": prof.id, "port": port, "summary": summary, "checks": [c.as_dict() for c in checks],
           "note": "Read-only: nothing was written to the machine. Settings fixes are suggestions for you to type."}
    if with_snapshot:
        rep["snapshot"] = snap
    return rep


def _coords(v) -> str:
    if isinstance(v, tuple) and all(isinstance(x, (int, float)) for x in v):
        return ",".join(f"{x:g}" for x in v)
    return str(v)


def format_paste(rep: dict) -> str:
    """A plain-text block to paste into a forum or support ticket: machine, firmware, state, $$, offsets, parser
    state, startup lines and the doctor's findings. Holds no personal data beyond what the controller reports."""
    snap = rep.get("snapshot") or {}
    bi, st = snap.get("build_info"), snap.get("status")
    lines = ["```", f"kerfkit pilot doctor, profile {rep['profile']}"]
    if bi:
        lines.append("Firmware: " + " ".join(x for x in (f"Grbl {bi.version}", bi.build_date, bi.user_string,
                                                       f"[OPT:{bi.options}]") if x))
    elif snap.get("banner"):
        lines.append(f"Banner: {snap['banner']}")
    if st:
        lines.append(f"Status: {st.raw}")
    if snap.get("last_alarm") is not None:
        lines.append(f"Last alarm: ALARM:{snap['last_alarm']}")
    if snap.get("settings"):
        lines.append("$$:")
        lines += [f"${k}={v:g}" if isinstance(v, (int, float)) else f"${k}={v}"
                  for k, v in sorted(snap["settings"].items())]
    if snap.get("params"):
        lines.append("$#: " + " ".join(f"{k}:{_coords(v)}" for k, v in snap["params"].items() if k != "PRB"))
    if snap.get("gcode_state"):
        lines.append("$G: " + " ".join(snap["gcode_state"]))
    if snap.get("startup_lines") is not None:
        lines.append("$N: " + (" ".join(f"$N{n}={v}" for n, v in sorted(snap["startup_lines"].items())) or "(none)"))
    lines.append("Findings:")
    for c in rep["checks"]:
        if c["level"] in ("fail", "warn"):
            lines.append(f"  {c['level'].upper()} {c['title']}: {c['detail']}")
    lines.append("```")
    return "\n".join(lines)


def format_report(rep: dict) -> str:
    mark = {"fail": "FAIL", "warn": "WARN", "ok": " ok ", "info": "info", "todo": "TODO"}
    lines = [f"kerfkit pilot doctor - profile {rep['profile']}, port {rep['port'] or '(none)'}", ""]
    order = {lv: i for i, lv in enumerate(LEVELS)}
    for c in sorted(rep["checks"], key=lambda c: order[c["level"]]):
        lines.append(f"[{mark[c['level']]}] {c['title']}: {c['detail']}")
        if c.get("fix"):
            lines.append(f"       -> {c['fix']}")
    s = rep["summary"]
    lines += ["", f"{s['fail']} to fix, {s['warn']} to look at, {s['ok']} fine, {s['todo']} steps for you at the "
                  f"machine.", rep["note"]]
    return "\n".join(lines)
