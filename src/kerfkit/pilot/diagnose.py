"""Ten more read-only doctor checks, each aimed at a problem new laser owners report again and again.

    port_busy       another laser program holds the serial port (the usual cause of "connected but not responding")
    grbl_version    firmware older than GRBL 1.1 has no laser mode ($32) and no dynamic power
    limit_pins      a limit switch reads as pressed while the machine is idle (alarm at start, homing fails)
    home_corner     which corner homing goes to ($22/$23), and the origin setting it implies in your software
    offsets         leftover work offsets (G54-G59, G92) that shift every job by the same amount
    modal           parser state ($G) that changes what a job means: inches, relative moves, beam left on
    startup_blocks  $N lines run at every reset; one that fires or moves the head is dangerous
    s_max_match     your software's power scale (S-value max) against $30: the "weak laser" mismatch
    speed_units     $110/$111 in mm/min and mm/s, for the "very fast, no cut" unit mix-up
    job             a G-code job read against this machine: M3/M4, power above $30, feeds, travel, units

All of them only read: the snapshot comes from `$$ $I $# $G $N ?`, and the job file is read from disk. Nothing here
writes to the machine. Every finding is a `Check` with the same levels as the rest of the doctor.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

from .doctor import Check, _num

GNEA_LASER_MODE = "https://github.com/gnea/grbl/wiki/Grbl-v1.1-Laser-Mode"
GNEA_INTERFACE = "https://github.com/gnea/grbl/blob/master/doc/markdown/interface.md"
GNEA_SETTINGS = "https://github.com/gnea/grbl/blob/master/doc/markdown/settings.md"
LB_ORIGIN = "https://docs.lightburnsoftware.com/Troubleshooting/JobQuality/MirroredOrBackwards/"
LB_SPEED_UNITS_THREAD = "https://forum.lightburnsoftware.com/t/anything-wrong-with-my-settings-low-power/191731"
CREALITY_M3_THREAD = "https://forum.creality.com/t/falcon-design-space-not-firing-falcon-2-laser/50291"

# Programs that open the laser's serial port and keep it. Matched against process names, lower case.
LASER_APPS = {
    "lightburn": "LightBurn", "lasergrbl": "LaserGRBL", "falcon design space": "Falcon Design Space",
    "falcondesignspace": "Falcon Design Space", "creality print": "Creality Print", "xtool creative space":
    "xTool Creative Space", "xcs": "xTool Creative Space", "rayforge": "Rayforge", "ugs": "Universal Gcode Sender",
    "universal gcode sender": "Universal Gcode Sender", "candle": "Candle", "cncjs": "CNCjs", "bcnc": "bCNC",
    "laserweb": "LaserWeb", "arduino": "Arduino IDE (serial monitor)", "putty": "PuTTY", "screen": "screen",
    "minicom": "minicom", "picocom": "picocom",
}
PIN_NAMES = {"X": "X limit switch", "Y": "Y limit switch", "Z": "Z limit switch", "P": "probe input",
             "H": "feed-hold button", "R": "reset button", "S": "cycle-start button"}


# --- 1. port held by another program ---------------------------------------------------------------------------------
def _process_names() -> list[str] | None:
    """Names of running programs, lower case; None when they cannot be listed. Reads only."""
    try:
        if sys.platform.startswith("linux") and os.path.isdir("/proc"):
            names = []
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    with open(f"/proc/{pid}/cmdline", "rb") as fh:
                        cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
                except OSError:
                    continue
                if cmd:
                    names.append(cmd.lower())
            return names
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=5).stdout
            return [line.split('","')[0].strip('"').lower() for line in out.splitlines() if line]
        out = subprocess.run(["ps", "-axo", "comm"], capture_output=True, text=True, timeout=5).stdout
        return [line.strip().lower() for line in out.splitlines()[1:] if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return None


def find_port_holders(names: list[str] | None) -> list[str]:
    found = []
    for n in names or []:
        first = os.path.basename(n.split(" ")[0])
        stem = first.rsplit(".", 1)[0] if first.endswith((".exe", ".appimage", ".app")) else first
        for key, label in LASER_APPS.items():
            if " " in key:
                hit = os.path.basename(n).startswith(key)          # Windows image names keep their spaces
            elif len(key) <= 6:
                hit = stem == key                                 # short names: exact program name only
            else:
                hit = key in stem
            if hit and label not in found:
                found.append(label)
    return found


def check_port_busy(names: list[str] | None, connected: bool | None) -> list[Check]:
    holders = find_port_holders(names)
    if names is None:
        return [Check("port_busy", "Other laser programs", "info", "Could not list running programs on this "
                      "computer.", "Only one program can hold the port: close Falcon Design Space, LightBurn, "
                      "LaserGRBL, Rayforge and any serial monitor before connecting.")]
    if not holders:
        return [Check("port_busy", "Other laser programs", "ok", "No other laser program seems to be running.")]
    level = "fail" if connected is False else "warn"
    return [Check("port_busy", "Other laser programs", level, "Running now: " + ", ".join(holders) + ". Only one "
                  "program can hold a serial port; while one has it, others see the port but get no answer.",
                  "Close " + " and ".join(holders) + " (check the system tray too), then connect again.",
                  "https://forum.creality.com/t/falcon-2-pro-22w-connection-and-starting-problems/49198")]


# --- 2. firmware age -------------------------------------------------------------------------------------------------
def _version_tuple(v: str) -> tuple[int, int] | None:
    m = re.match(r"(\d+)\.(\d+)", v or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def check_grbl_version(snap: dict) -> list[Check]:
    bi = snap.get("build_info")
    ver = (bi.version if bi and bi.version else None) or (re.search(r"Grbl\s+(\S+)", snap.get("banner") or "") or
                                                           [None, None])[1]
    vt = _version_tuple(ver or "")
    if vt is None:
        return []
    if vt < (1, 1):
        return [Check("grbl_version", "GRBL version", "fail",
                      f"GRBL {ver} has no laser mode ($32) and no dynamic power (M4): the beam stays on at the same "
                      "power while the head slows into corners, and lines in between shapes can burn.",
                      "Update the controller to the maker's current GRBL 1.1 firmware (only from the maker's own "
                      "download page), then run the doctor again.", GNEA_LASER_MODE)]
    note = f" Vendor build: {bi.user_string}." if bi and bi.user_string else ""
    return [Check("grbl_version", "GRBL version", "ok", f"GRBL {ver}: laser mode and dynamic power are "
                  f"available.{note}")]


# --- 3. input pins ---------------------------------------------------------------------------------------------------
def check_limit_pins(snap: dict) -> list[Check]:
    st = snap.get("status")
    if st is None:
        return []
    pins = [p for p in (st.pins or "") if p in PIN_NAMES]
    if not pins:
        return [Check("limit_pins", "Switch inputs", "ok", "No limit switch or button reads as pressed.")]
    names = ", ".join(PIN_NAMES[p] for p in pins)
    limits = [p for p in pins if p in "XYZ"]
    if limits and st.state in ("Idle", "Alarm"):
        inv = _num(snap.get("settings") or {}, 5)
        hint = (f" $5 (invert limit pins) is {inv:g}: if every switch reads pressed, that setting may be the "
                f"cause." if inv is not None and len(limits) >= 2 else "")
        return [Check("limit_pins", "Switch inputs", "fail",
                      f"{names} read{'s' if len(pins) == 1 else ''} as pressed while the machine is {st.state}. "
                      "With a switch stuck closed, homing fails and the machine may raise ALARM:1 at start." + hint,
                      "With the machine switched off, move the head away from that switch by hand and look for "
                      "debris or a bent lever; check the switch cable is plugged in. Read the status again: the "
                      "letter should be gone from Pn.", GNEA_INTERFACE)]
    return [Check("limit_pins", "Switch inputs", "info", f"{names} read{'s' if len(pins) == 1 else ''} as active "
                  f"(Pn:{st.pins}).")]


# --- 4. home corner --------------------------------------------------------------------------------------------------
def home_corner(settings: dict) -> dict | None:
    """Which end of each axis homing searches for. GRBL homes toward + unless the axis bit of $23 is set."""
    if _num(settings, 22) != 1:
        return None
    mask = int(_num(settings, 23) or 0)
    x = "min" if mask & 1 else "max"
    y = "min" if mask & 2 else "max"
    # Y+ conventionally points away from the operator (to the back of the bed).
    corner = f"{'back' if y == 'max' else 'front'}-{'right' if x == 'max' else 'left'}"
    return {"x_end": x, "y_end": y, "corner_if_y_points_back": corner}


def check_home_corner(settings: dict) -> list[Check]:
    if not settings:
        return []
    hc = home_corner(settings)
    if hc is None:
        return [Check("home_corner", "Home corner", "todo", "Homing is off, so the machine's zero is wherever the "
                      "head sat at power-up.", "In your laser software use 'Current position' or 'User origin' as "
                      "the job origin, or always park the head in the same corner (power off) before switching on.",
                      LB_ORIGIN)]
    c = hc["corner_if_y_points_back"].replace("-", " ")
    return [Check("home_corner", "Home corner", "todo",
                  f"$23={int(_num(settings, 23) or 0)}: homing searches X toward its {hc['x_end']} end and Y toward "
                  f"its {hc['y_end']} end. With Y+ pointing to the back of the bed, that is the {c} corner.",
                  f"Watch the head the next time you home it from your laser software: if it goes to the {c} "
                  f"corner, set the device origin in your software to {c.title()} (LightBurn: Edit > Device "
                  "Settings > Origin). If it goes elsewhere, set the origin to where it really goes. Change the "
                  "origin in the software, not $3, unless jogging moves the wrong way.", LB_ORIGIN)]


# --- 5. work offsets -------------------------------------------------------------------------------------------------
def _nonzero(v) -> bool:
    return isinstance(v, tuple) and any(abs(x) > 1e-6 for x in v[:2])


def check_offsets(snap: dict) -> list[Check]:
    params = snap.get("params") or {}
    if not params:
        return []
    gstate = snap.get("gcode_state") or []
    active = next((w for w in gstate if w in ("G54", "G55", "G56", "G57", "G58", "G59")), "G54")
    out = []
    if _nonzero(params.get("G92")):
        x, y = params["G92"][:2]
        out.append(Check("offsets", "Work offsets", "warn", f"A G92 offset of X{x:g} Y{y:g} mm is active: every job "
                         "lands shifted by that amount.", "Power-cycle the machine (G92 does not survive a reset "
                         "on most boards), or clear it from your software's console with G92.1.", GNEA_INTERFACE))
    if _nonzero(params.get(active)):
        x, y = params[active][:2]
        out.append(Check("offsets_wcs", "Work offsets", "warn", f"The active coordinate system {active} is offset "
                         f"by X{x:g} Y{y:g} mm from machine zero. If your software uses absolute coordinates, jobs "
                         "land shifted by that amount.", "If you did not set this on purpose, clear it from your "
                         f"software's console ({'G10 L2 P' + str(int(active[1:]) - 53) + ' X0 Y0'}), after noting "
                         "the old values.", GNEA_INTERFACE))
    others = [w for w in ("G54", "G55", "G56", "G57", "G58", "G59") if w != active and _nonzero(params.get(w))]
    if others:
        out.append(Check("offsets_other", "Other offsets", "info", f"{', '.join(others)} hold offsets; they only "
                         f"matter if a job selects them."))
    if not out:
        out.append(Check("offsets", "Work offsets", "ok", f"No leftover offsets ({active} and G92 are zero)."))
    return out


# --- 6. parser state -------------------------------------------------------------------------------------------------
def check_modal(snap: dict) -> list[Check]:
    g = snap.get("gcode_state") or []
    if not g:
        return []
    out = []
    if "G20" in g:
        out.append(Check("modal_units", "Units", "warn", "The controller is in inches (G20). A job without its own "
                         "G21 would come out 25.4 times bigger.", "Make sure your software starts every job with "
                         "G21 (millimetres). Power-cycling the machine restores the default."))
    if "G91" in g:
        out.append(Check("modal_distance", "Distance mode", "warn", "The controller is in relative mode (G91): a job "
                         "that assumes absolute coordinates would wander off.", "Your software should send G90 at "
                         "the start of every job; a reset restores the default."))
    beam = next((w for w in g if w in ("M3", "M4")), None)
    s = next((float(w[1:]) for w in g if w.startswith("S") and re.fullmatch(r"S[\d.]+", w)), 0.0)
    if beam and s > 0:
        out.append(Check("modal_beam", "Beam state", "warn", f"{beam} S{s:g} is still active from the last job: the "
                         "next move command fires at that power.", "Send M5 from your software's console, or reset "
                         "the controller, before moving the head by commands."))
    if not out:
        out.append(Check("modal", "Parser state ($G)", "ok", "Millimetres, absolute coordinates, beam off."))
    return out


# --- 7. startup lines ------------------------------------------------------------------------------------------------
_FIRE = re.compile(r"\bM0*[34]\b")
_MOVE = re.compile(r"\bG0*[0123]\b.*[XY]|[XY][-+]?\d")


def check_startup_blocks(snap: dict) -> list[Check]:
    lines = snap.get("startup_lines")
    if lines is None:
        return []
    used = {n: v for n, v in lines.items() if v.strip()}
    if not used:
        return [Check("startup_blocks", "Startup lines ($N)", "ok", "No startup lines run at reset.")]
    bad = {n: v for n, v in used.items() if _FIRE.search(v.upper()) or _MOVE.search(v.upper())}
    shown = "; ".join(f"$N{n}={v}" for n, v in used.items())
    if bad:
        return [Check("startup_blocks", "Startup lines ($N)", "fail",
                      f"{shown}. A startup line that turns the beam on or moves the head runs by itself every time "
                      "the controller resets or powers up.",
                      "Clear it from your software's console (" + ", ".join(f"$N{n}=" for n in bad) + "), after "
                      "noting the old value.", GNEA_SETTINGS)]
    return [Check("startup_blocks", "Startup lines ($N)", "info", f"{shown} (run at every reset).")]


# --- 8. software power scale -----------------------------------------------------------------------------------------
def check_s_max_match(settings: dict, software_s_max: float | None) -> list[Check]:
    smax = _num(settings, 30)
    if smax is None or smax <= 0:
        return []
    if software_s_max is None:
        return [Check("s_max_match", "Software power scale", "todo",
                      f"$30={smax:g}. Your laser software must use the same number as its S-value max, or 100 % in "
                      "the software is not 100 % at the laser.",
                      f"LightBurn: Edit > Device Settings > S-value max = {smax:g}. Run the doctor with "
                      "--s-max <your software's value> to compare.", GNEA_LASER_MODE)]
    if abs(software_s_max - smax) < 1e-6:
        return [Check("s_max_match", "Software power scale", "ok", f"Software S-value max {software_s_max:g} "
                      f"matches $30={smax:g}.")]
    if software_s_max < smax:
        eff = 100.0 * software_s_max / smax
        return [Check("s_max_match", "Software power scale", "fail",
                      f"Software S-value max is {software_s_max:g} but $30={smax:g}: 100 % in the software reaches "
                      f"only {eff:.0f} % at the laser. This is a common cause of a 'weak' laser.",
                      f"Set the software's S-value max to {smax:g}. Do not raise $30 instead.", GNEA_LASER_MODE)]
    sat = 100.0 * smax / software_s_max
    return [Check("s_max_match", "Software power scale", "fail",
                  f"Software S-value max is {software_s_max:g} but $30={smax:g}: every setting above {sat:.0f} % in "
                  "the software is already full power, so a power test grid shows no difference in its top "
                  "columns.", f"Set the software's S-value max to {smax:g}.", GNEA_LASER_MODE)]


def _s(mm_min: float) -> str:
    """mm/min as mm/s, one decimal at most."""
    return f"{round(mm_min / 60.0, 1):g}"


# --- 9. speed units --------------------------------------------------------------------------------------------------
def check_speed_units(settings: dict, profile) -> list[Check]:
    x, y = _num(settings, 110), _num(settings, 111)
    if x is None or y is None:
        return []
    top = min(x, y)
    maker = getattr(profile, "max_speed_mm_min", None)
    maker_txt = (f" The maker states {maker:g} mm/min ({_s(maker)} mm/s) for the {profile.name}."
                 if maker else "")
    return [Check("speed_units", "Speed units", "info",
                  f"Top speed $110/$111 = {x:g}/{y:g} mm/min, which is {_s(x)}/{_s(y)} mm/s. GRBL always "
                  f"works in mm/min; laser software may show mm/s.{maker_txt}",
                  f"Check which unit your software shows (LightBurn: Edit > Settings > Display units). A speed of "
                  f"'{_s(top)}' means full speed in mm/s but a crawl in mm/min. If a cut that should take minutes "
                  "flies past without cutting, or crawls and burns, the unit is the first thing to check.",
                  LB_SPEED_UNITS_THREAD)]


# --- 10. a job, read against this machine ----------------------------------------------------------------------------
_WORDS = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")
_PAREN = re.compile(r"\([^)]*\)")


def scan_job(text: str) -> dict:
    """Facts a laser owner needs from a G-code file, without judging them against the run gate's stricter rules."""
    m3 = m4 = 0
    units = set()
    burn_feeds = []
    max_s = 0.0
    s, f, beam, motion = 0.0, None, "M5", None
    for raw in text.splitlines():
        body = _PAREN.sub("", raw.split(";", 1)[0]).upper()
        words = _WORDS.findall(body)
        moved = False
        for L, v in words:
            val = float(v)
            if L == "M" and val in (3, 4, 5):
                beam = f"M{int(val)}"
                m3 += val == 3
                m4 += val == 4
            elif L == "G" and val in (20, 21):
                units.add(f"G{int(val)}")
            elif L == "G" and val in (0, 1, 2, 3):
                motion = int(val)
            elif L == "S":
                s = val
                max_s = max(max_s, val)
            elif L == "F":
                f = val
            elif L in "XY":
                moved = True
        if moved and motion in (1, 2, 3) and beam in ("M3", "M4") and s > 0 and f:
            burn_feeds.append(f)
    return {"m3_lines": m3, "m4_lines": m4, "units": sorted(units), "max_s": max_s,
            "burn_feed_min": min(burn_feeds) if burn_feeds else None,
            "burn_feed_max": max(burn_feeds) if burn_feeds else None, "burn_moves": len(burn_feeds)}


def check_job(path: str, settings: dict) -> list[Check]:
    from .job.gcode import JobError, load_program
    try:
        with open(path, encoding="ascii", errors="replace") as fh:
            text = fh.read()
        prog = load_program(path)
    except (OSError, JobError) as exc:
        return [Check("job", "Job file", "fail", f"Could not read {path}: {exc}")]
    facts = scan_job(text)
    out: list[Check] = []
    name = os.path.basename(path)
    if facts["burn_moves"] == 0:
        out.append(Check("job_fires", f"Job {name}: beam", "warn",
                         "No move in this file has the beam on (M3 or M4 with S above 0), so nothing will burn.",
                         "Check the layer is set to output, its power is above 0, and the file was saved after the "
                         "change."))
    if facts["m3_lines"] and not facts["m4_lines"]:
        out.append(Check("job_m3", f"Job {name}: M3/M4", "warn",
                         "The job uses M3 (constant power): the beam keeps full power while the head slows into "
                         "corners, so corners and ends burn darker. M4 (dynamic power) scales power with speed and "
                         "is what laser mode is for.",
                         "Use M4 for cutting and engraving. One exception reported by owners: some maker apps only "
                         "fire with M3 after a firmware mismatch; the fix there was reinstalling the laser-head "
                         "firmware, not keeping M3.", CREALITY_M3_THREAD))
    elif facts["m4_lines"]:
        out.append(Check("job_m3", f"Job {name}: M3/M4", "ok", "Dynamic power (M4)."
                         + (" Some lines use M3." if facts["m3_lines"] else "")))
    if "G20" in facts["units"]:
        out.append(Check("job_units", f"Job {name}: units", "fail", "The job is in inches (G20).",
                         "Export in millimetres (G21)."))
    smax = _num(settings, 30)
    if smax and facts["max_s"] > smax + 1e-9:
        out.append(Check("job_power", f"Job {name}: power", "fail",
                         f"The job asks for S{facts['max_s']:g} but $30={smax:g}: everything above S{smax:g} is "
                         "clipped to full power, so power settings in that range do nothing.",
                         f"Set your software's S-value max to {smax:g} and export again.", GNEA_LASER_MODE))
    elif smax and 0 < facts["max_s"] <= smax * 0.1 and facts["burn_moves"]:
        out.append(Check("job_power", f"Job {name}: power", "warn",
                         f"The highest power in the job is S{facts['max_s']:g}, {100 * facts['max_s'] / smax:.1f} % "
                         f"of $30={smax:g}.", "If the software showed a much higher percentage, its S-value max does "
                         f"not match $30 (set it to {smax:g})."))
    top = min(_num(settings, 110) or 0, _num(settings, 111) or 0)
    if facts["burn_feed_max"] and top and facts["burn_feed_max"] > top * 1.001:
        out.append(Check("job_speed", f"Job {name}: speed", "warn",
                         f"Burn moves ask for up to F{facts['burn_feed_max']:g} mm/min, above the machine's top speed "
                         f"{top:g} mm/min ($110/$111): GRBL runs them at {top:g}.",
                         "If you typed the speed in mm/s while the software expected mm/min (or the reverse), the "
                         "file is 60 times off.", LB_SPEED_UNITS_THREAD))
    if facts["burn_feed_min"] is not None and facts["burn_feed_min"] < 60:
        out.append(Check("job_speed_low", f"Job {name}: speed", "warn",
                         f"Some burn moves run at F{facts['burn_feed_min']:g} mm/min, under 1 mm/s.",
                         "That slow is rare even for cutting; check the software's speed unit (mm/s vs mm/min). "
                         "Slow moves also raise the fire risk.", LB_SPEED_UNITS_THREAD))
    if prog.extents is not None:
        x0, y0, x1, y1 = prog.extents
        tx, ty = _num(settings, 130), _num(settings, 131)
        if tx is not None and ty is not None and (x1 > tx + 1e-6 or y1 > ty + 1e-6):
            out.append(Check("job_travel", f"Job {name}: travel", "fail",
                             f"The job reaches X{x1:.1f} Y{y1:.1f} mm, outside the machine travel {tx:g} x {ty:g} mm "
                             "($130/$131): it stops with a soft-limit alarm, or crashes into the frame without one.",
                             "Move or scale the design inside the bed, and check the bed size in your software."))
        elif x0 < -1e-6 or y0 < -1e-6:
            out.append(Check("job_travel", f"Job {name}: travel", "warn",
                             f"The job reaches negative coordinates (X{x0:.1f} Y{y0:.1f}).",
                             "Fine with 'current position' or 'user origin' placement; with absolute coordinates "
                             "it runs into the frame."))
        else:
            out.append(Check("job_travel", f"Job {name}: travel", "ok",
                             f"Fits the machine: X{x0:.1f}..{x1:.1f}, Y{y0:.1f}..{y1:.1f} mm."))
    return out


def run_extra_checks(snap: dict | None, profile, *, software_s_max: float | None = None, job: str | None = None,
                     process_names: list[str] | None | bool = False, connected: bool | None = None) -> list[Check]:
    """process_names: list to use, None for 'could not list', False (default) to list them now."""
    names = _process_names() if process_names is False else process_names
    out = check_port_busy(names, connected)
    settings = (snap or {}).get("settings") or {}
    if snap is not None:
        out += check_grbl_version(snap)
        out += check_limit_pins(snap)
        out += check_home_corner(settings)
        out += check_offsets(snap)
        out += check_modal(snap)
        out += check_startup_blocks(snap)
        out += check_s_max_match(settings, software_s_max)
        out += check_speed_units(settings, profile)
    if job:
        out += check_job(job, settings)
    return out
