"""Guided wizards for the problems new laser owners hit first. Read-only, like the doctor.

A wizard is an ordered list of steps. Each step is one of:

    read   kerfkit reads the machine (only `$$ $I $# $G $N ?`, through the safety gate) or a file
    ask    a question for the person, with fixed answers (or a number)
    do     something the PERSON does in their own laser software or at the machine (home, frame with the laser off,
           run a test). kerfkit never does these steps: it has no way to move the head or fire the beam here.
    info   an explanation

`run_wizard(name, answers, snap)` returns every step, the next unanswered question, and a diagnosis built from the
answers given so far and the machine snapshot. Call it again with more answers; nothing is stored between calls.

    first-cut          from a new machine to a first good cut, in order
    no-response        "connected but nothing happens"
    alarm-homing       alarms at start, homing that fails, switches
    mirror-offset      the job comes out mirrored, rotated, shifted, or the wrong size (two-squares test)
    not-firing         the head moves but the laser does not mark, marks weakly, or races past without cutting
    starting-settings  where to start on a new material, and a small test grid around it
    batch-drift        the same file worked before and does not now (new sheet, new batch, weaker laser)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable

from .diagnose import (CREALITY_M3_THREAD, GNEA_LASER_MODE, LB_ORIGIN, LB_SPEED_UNITS_THREAD, home_corner,
                       scan_job)
from .doctor import Check, _num
from .grbl.codes import explain_alarm

LB_FIRE_SAFETY = "https://docs.lightburnsoftware.com/2.1/Safety/FireSafety/"
LB_MATERIAL_TEST = "https://docs.lightburnsoftware.com/2.1/Reference/MaterialTest/"
GNEA_ALARMS = "https://github.com/gnea/grbl/blob/master/doc/markdown/interface.md"
YES_NO = {"yes": "Yes", "no": "No"}
YES_NO_UNSURE = {"yes": "Yes", "no": "No", "unsure": "Not sure"}


@dataclass
class Step:
    id: str
    kind: str                     # read / ask / do / info
    text: str
    options: dict = field(default_factory=dict)   # ask: value -> label; empty with number=True means a number
    number: bool = False
    optional: bool = False        # ask: may be skipped ("skip")
    when: Callable | None = None  # ask/do/info: shown only when when(answers, snap) is true

    def as_dict(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if k != "when" and v not in ({}, False, None)}
        return d


@dataclass
class Wizard:
    id: str
    title: str
    problem: str
    steps: list
    diagnose: Callable            # (answers, snap) -> list[Check]
    needs_machine: bool = False

    def listing(self) -> dict:
        return {"id": self.id, "title": self.title, "problem": self.problem,
                "questions": [s.id for s in self.steps if s.kind == "ask"], "reads_machine": self.needs_machine}


def _settings(snap):
    return (snap or {}).get("settings") or {}


def _status(snap):
    return (snap or {}).get("status")


def _is(a, k, *vals):
    return a.get(k) in vals


# --- W1 first cut ----------------------------------------------------------------------------------------------------
def _first_cut_diag(a, snap):
    out = []
    if snap is None:
        out.append(Check("w_doctor", "Machine read", "todo", "Connect the machine (or pass --port) so the wizard can "
                         "run the doctor's checks first."))
    else:
        from .doctor import check_settings, check_state
        from .profiles import GENERIC
        bad = [c for c in check_state(snap, GENERIC) + check_settings(_settings(snap), GENERIC)
               if c.level == "fail"]
        out += bad or [Check("w_doctor", "Machine read", "ok", "No blocking problem in the machine's state or "
                             "settings.")]
    sq = a.get("squares")
    if sq == "as_expected":
        out.append(Check("w_squares", "Two-squares test", "ok", "Origin, direction and scale are right."))
    elif sq:
        out.append(Check("w_squares", "Two-squares test", "warn", "The test shapes did not land as expected.",
                         "Run the mirror-offset wizard with that result before anything else."))
    if _is(a, "focus_done", "no"):
        out.append(Check("w_focus", "Focus", "todo", "Set the focus for this sheet before the grid: an unfocused "
                         "grid gives wrong numbers for everything after it."))
    if _is(a, "grid_done", "yes"):
        out.append(Check("w_next", "Next", "todo", "Write down the cell that cut cleanly (power %, speed, passes) "
                         "with the material and its batch, then cut the kerf square and run `kerfkit kerf square "
                         "HOLE SQUARE`. Draw your first part with that kerf."))
    elif _is(a, "grid_done", "no"):
        out.append(Check("w_next", "Next", "todo", "Run the starting-settings wizard to build a small grid, then "
                         "come back here."))
    return out


FIRST_CUT = Wizard(
    "first-cut", "First cut, in order",
    "A new machine and nothing cut yet: the order that avoids most first-day problems.",
    [
        Step("read_machine", "read", "Read the machine and run the doctor's checks (read-only)."),
        Step("close_apps", "do", "Close every other laser program (maker's app, LightBurn, LaserGRBL) except the "
             "one you will cut with; only one program can hold the port."),
        Step("safety", "do", "Lid closed, fume extraction on, a fire extinguisher in reach, a protective sheet or "
             "honeycomb under the material. Stay with the machine for every job.", ),
        Step("home", "do", "In your laser software, home the machine (if it has homing) and set the device origin "
             "to the corner it homes to."),
        Step("focus", "do", "Set the focus on the sheet you will cut, the way the maker's manual describes for "
             "this machine."),
        Step("focus_done", "ask", "Is the focus set on this sheet?", YES_NO),
        Step("frame_squares", "do", "Draw two 10 mm squares, one near the origin corner and one 100 mm away along "
             "X. Press Frame with the laser OFF and watch where the head traces, then engrave them at low power."),
        Step("squares", "ask", "Where did the two squares land?",
             {"as_expected": "Where I put them, right size", "mirrored": "Mirrored or rotated",
              "shifted": "Shifted by the same amount", "scaled": "Wrong size, or the gap between them is wrong"}),
        Step("grid", "info", "Next is a small power x speed grid on the material you will use (see the "
             "starting-settings wizard). There is no universal starting value: the grid is how you find yours."),
        Step("grid_done", "ask", "Have you cut a test grid on this material?", YES_NO),
    ],
    _first_cut_diag, needs_machine=True)


# --- W2 no response --------------------------------------------------------------------------------------------------
def _no_response_diag(a, snap):
    out = []
    if snap is not None and (snap.get("banner") or snap.get("build_info")):
        bi = snap.get("build_info")
        out.append(Check("w_answer", "Controller answers", "ok", "kerfkit can talk to the controller"
                         + (f" (Grbl {bi.version})" if bi else "") + ", so the cable, driver and port are fine.",
                         "If your laser software still does nothing: close kerfkit first (it holds the port), then "
                         "check the software's device profile is GRBL and its connection settings."))
        return out
    if _is(a, "port_listed", "no"):
        out.append(Check("w_port", "Port", "fail", "The computer does not see the laser at all.",
                         "Try the cable that came with the machine (many USB cables only charge), another USB port "
                         "directly on the computer (not a hub), and install the USB driver for the chip `kerfkit "
                         "pilot ports` names (CH340 / CP210x).",
                         "https://forum.creality.com/t/falcon-2-pro-22w-connection-and-starting-problems/49198"))
        return out
    if _is(a, "other_app", "yes", "unsure"):
        out.append(Check("w_other_app", "Port held", "fail", "Another program may be holding the port.",
                         "Close every laser program and serial monitor (look in the system tray too) and try again. "
                         "The doctor's port_busy check lists the ones it can see."))
    if _is(a, "recent_update", "yes"):
        out.append(Check("w_update", "After an update", "warn", "The problem started after a software or firmware "
                         "update.", "Check the update's release notes and the maker's forum for the same version; "
                         "in LightBurn, try switching the connection between Buffered and Synchronous, or go back to "
                         "the last version that worked.",
                         "https://forum.lightburnsoftware.com/t/laser-issues-after-the-new-update-2-2-00/193643"))
    if _is(a, "machine_power", "no"):
        out.append(Check("w_power", "Power", "fail", "The machine is not switched on or its power supply is off.",
                         "Some machines enumerate over USB with their main power off and then never answer."))
    if not out:
        out.append(Check("w_baud", "Baud and firmware", "warn", "The port opens but nothing answers.",
                         "GRBL talks at 115200 baud by default; check the software uses the same. If the machine "
                         "runs other firmware (Ruida, Marlin, a vendor-only protocol), kerfkit cannot read it."))
    return out


NO_RESPONSE = Wizard(
    "no-response", "Connected, but nothing happens",
    "The laser software says connected (or cannot connect), and the machine does not react.",
    [
        Step("read_ports", "read", "List serial ports (`kerfkit pilot ports`) and try to read the controller."),
        Step("machine_power", "ask", "Is the machine switched on (power switch, not only USB)?", YES_NO),
        Step("port_listed", "ask", "Unplug the laser's USB cable and plug it back in: does a port disappear and come "
                                   "back in `kerfkit pilot ports`?", YES_NO_UNSURE),
        Step("other_app", "ask", "Is any other laser program or serial monitor open, even minimised?",
             YES_NO_UNSURE),
        Step("recent_update", "ask", "Did it work before a recent software or firmware update?", YES_NO_UNSURE),
    ],
    _no_response_diag, needs_machine=True)


# --- W3 alarm and homing ---------------------------------------------------------------------------------------------
def _alarm_diag(a, snap):
    out = []
    st, settings = _status(snap), _settings(snap)
    code = (snap or {}).get("last_alarm")
    if st is not None and st.alarm and code is not None:
        e = explain_alarm(code)
        out.append(Check("w_alarm", f"ALARM:{code}", "fail", f"{e['name']}: {e['meaning']}", e["next_step"],
                         GNEA_ALARMS))
    elif st is not None and st.alarm:
        out.append(Check("w_alarm", "Alarm", "warn", "The machine is in Alarm without a code seen since connecting. "
                         "Machines with homing start in Alarm until they are homed.",
                         "Home it from your laser software. Without homing switches, unlock it there ($X)."))
    pins = [p for p in ((st.pins if st else "") or "") if p in "XYZ"]
    if pins:
        out.append(Check("w_pins", "Limit switch", "fail", f"Limit switch {', '.join(pins)} reads as pressed now.",
                         "Move the head off the switch by hand with the power off and check the switch and its "
                         "cable. If every switch reads pressed, $5 (invert limit pins) may be wrong."))
    homing = _num(settings, 22)
    if _is(a, "has_switches", "no") and homing == 1:
        out.append(Check("w_no_switches", "Homing without switches", "fail", "Homing ($22=1) is on but the machine "
                         "has no limit switches, so every homing attempt fails (ALARM:9).",
                         "Ask the maker which value this machine ships with; if it is 0, type $22=0 in your "
                         "software's console after backing up $$."))
    when = a.get("when")
    if when == "power_up" and homing == 1 and not pins:
        out.append(Check("w_power_up", "Alarm at power-up", "info", "With homing on, GRBL starts locked in Alarm "
                         "on purpose: it does not know where the head is.", "Home first, every time."))
    elif when == "homing":
        hc = home_corner(settings) if settings else None
        where = (f" It searches X toward its {hc['x_end']} end and Y toward its {hc['y_end']} end ($23)."
                 if hc else "")
        out.append(Check("w_homing", "Homing fails", "warn", "Homing did not finish." + where,
                         "Watch which way the head moves when homing starts. If it moves away from the switches, "
                         "the homing direction ($23) or motor direction ($3) does not match this machine: compare "
                         "with the maker's settings before changing anything."))
    elif when == "during_job":
        out.append(Check("w_job", "Alarm during a job", "warn", "An alarm in the middle of a job is usually a hard "
                         "limit (ALARM:1, the job ran past the bed) or a soft limit (ALARM:2).",
                         "Check the job fits inside $130 x $131 from your origin; run the doctor with --job FILE to "
                         "read it against the machine."))
    if not out:
        out.append(Check("w_clear", "No alarm now", "ok", "The machine is not in Alarm and no switch reads as "
                         "pressed."))
    return out


ALARM_HOMING = Wizard(
    "alarm-homing", "Alarm and homing",
    "The machine shows ALARM, refuses to move, or homing fails.",
    [
        Step("read_state", "read", "Read the status, the last alarm code, the switch inputs and $22/$23."),
        Step("when", "ask", "When does the alarm happen?",
             {"power_up": "Right after switching on", "homing": "While homing", "during_job": "In the middle of "
              "a job", "jog": "When I move the head by hand in the software"}),
        Step("has_switches", "ask", "Does the machine have limit switches (small switches the head touches at the "
                                    "end of each axis)?", YES_NO_UNSURE),
        Step("note", "info", "kerfkit never unlocks, homes or moves the machine. You do that from your laser "
                             "software once the cause is clear."),
    ],
    _alarm_diag, needs_machine=True)


# --- W4 mirror / offset / scale --------------------------------------------------------------------------------------
def _mirror_diag(a, snap):
    out = []
    settings, params = _settings(snap), (snap or {}).get("params") or {}
    r = a.get("result")
    hc = home_corner(settings) if settings else None
    origin_hint = (f" Homing goes to the {hc['corner_if_y_points_back'].replace('-', ' ')} corner (if Y+ points "
                   "to the back): set the device origin there." if hc else "")
    if r in ("mirrored_x", "mirrored_y", "rotated"):
        if _is(a, "jog_ok", "no"):
            out.append(Check("w_dir", "Axis direction", "fail", "Jogging moves the head the wrong way, so an axis "
                             "direction is inverted.", "Compare $3 with the maker's value for this machine and "
                             "change only the axis that is wrong (back up $$ first).", LB_ORIGIN))
        else:
            out.append(Check("w_origin", "Origin setting", "fail", "Jogging is right but the job comes out "
                             "mirrored or rotated: the origin corner in your laser software does not match the "
                             "machine." + origin_hint,
                             "Fix the origin in the software (LightBurn: Edit > Device Settings > Origin), not $3.",
                             LB_ORIGIN))
    elif r == "shifted":
        shifted = [k for k in ("G92", "G54", "G55", "G56", "G57", "G58", "G59")
                   if isinstance(params.get(k), tuple) and any(abs(x) > 1e-6 for x in params[k][:2])]
        if shifted:
            vals = "; ".join(f"{k} X{params[k][0]:g} Y{params[k][1]:g}" for k in shifted)
            out.append(Check("w_offsets", "Leftover offsets", "fail", f"The controller holds offsets ({vals}): every "
                             "job lands shifted by them.", "Clear them (the doctor's offsets check prints the "
                             "commands), or power-cycle for G92."))
        out.append(Check("w_job_origin", "Job origin", "warn" if not shifted else "info",
                         "A constant shift usually means the job origin mode: Absolute coordinates place the job "
                         "relative to machine zero, Current position relative to where the head is now, User origin "
                         "relative to a point you set.", "Pick one mode in your software and frame (laser off) "
                         "before every job." + origin_hint, LB_ORIGIN))
    elif r == "scaled":
        sx, sy = _num(settings, 100), _num(settings, 101)
        steps = f" Steps per mm are $100={sx:g}, $101={sy:g}." if sx and sy else ""
        out.append(Check("w_scale", "Scale", "warn", "The distance between the squares is wrong, so the size is "
                         "off by a factor." + steps,
                         "Measure the real distance between the squares' left edges with a ruler (it should be "
                         "100 mm). If one axis is off, compare $100/$101 with the maker's values; if both are off "
                         "by the same factor, check the bed size and DPI/scale in your software first."))
    elif r == "correct":
        out.append(Check("w_ok", "Placement", "ok", "The squares landed where expected."))
    else:
        out.append(Check("w_test", "Two-squares test", "todo", "Draw two 10 mm squares, one at the origin corner and "
                         "one 100 mm away along X. Frame with the laser OFF, then engrave at low power, and answer "
                         "the question about where they landed."))
    return out


MIRROR_OFFSET = Wizard(
    "mirror-offset", "Mirrored, shifted or wrong size",
    "The job comes out mirrored, rotated, in the wrong place, or the wrong size.",
    [
        Step("read_machine", "read", "Read $3 (direction invert), $22/$23 (homing corner), $# (offsets) and "
                                     "$100/$101 (steps per mm)."),
        Step("squares", "do", "Draw two 10 mm squares: one at the origin corner, one 100 mm away along X. Frame "
                              "with the laser OFF and watch, then engrave them at low power."),
        Step("result", "ask", "How did they come out?",
             {"correct": "Right place, right size", "mirrored_x": "Mirrored left-right",
              "mirrored_y": "Mirrored top-bottom", "rotated": "Rotated", "shifted": "Right shape, shifted by the "
              "same amount", "scaled": "Wrong size or wrong gap"}),
        Step("jog_ok", "ask", "In your software, does jogging right move the head right and jogging up (back) move "
                              "it away from you?", YES_NO_UNSURE,
             when=lambda a, s: a.get("result") in ("mirrored_x", "mirrored_y", "rotated")),
    ],
    _mirror_diag, needs_machine=True)


# --- W5 not firing / weak --------------------------------------------------------------------------------------------
def _not_firing_diag(a, snap):
    out = []
    settings = _settings(snap)
    lm, smax = _num(settings, 32), _num(settings, 30)
    sym = a.get("symptom")
    if settings and lm != 1:
        out.append(Check("w_laser_mode", "Laser mode ($32)", "fail" if sym == "burn_dots" else "warn",
                         "$32 is not 1: the head stops at every power change (dark dots) and power does not follow "
                         "speed.", "Type $32=1 in your software's console after backing up $$.", GNEA_LASER_MODE))
    soft = a.get("software_s_max")
    if smax and soft is not None:
        try:
            soft = float(soft)
        except (TypeError, ValueError):
            soft = None
    if smax and soft:
        if abs(soft - smax) > 1e-6:
            out.append(Check("w_s_max", "Power scale", "fail",
                             f"Software S-value max {soft:g} vs $30={smax:g}: "
                             + (f"100 % in the software is only {100 * soft / smax:.0f} % at the laser."
                                if soft < smax else f"everything above {100 * smax / soft:.0f} % is already full "
                                                    "power."),
                             f"Set the software's S-value max to {smax:g}.", GNEA_LASER_MODE))
        else:
            out.append(Check("w_s_max", "Power scale", "ok", f"Software and $30 agree ({smax:g})."))
    elif smax:
        out.append(Check("w_s_max", "Power scale", "todo", f"$30={smax:g}: check your software's S-value max is "
                         f"{smax:g}."))
    speed, unit = a.get("speed"), a.get("speed_unit")
    top = min(_num(settings, 110) or 0, _num(settings, 111) or 0) or None
    if speed is not None and unit in ("mm_s", "mm_min"):
        try:
            v = float(speed)
        except (TypeError, ValueError):
            v = None
        if v:
            mm_min = v * 60 if unit == "mm_s" else v
            line = f"{v:g} {'mm/s' if unit == 'mm_s' else 'mm/min'} = {mm_min:g} mm/min = {mm_min / 60:g} mm/s."
            if top and mm_min > top * 1.001:
                out.append(Check("w_speed", "Speed", "warn", line + f" That is above the machine's top speed "
                                 f"{top:g} mm/min, so GRBL runs it at {top:g}.",
                                 "If you meant the other unit, the job is 60 times too fast.", LB_SPEED_UNITS_THREAD))
            elif mm_min < 60 and sym == "fast_no_cut":
                out.append(Check("w_speed", "Speed", "info", line, "That is very slow, not fast: the symptom does "
                                 "not fit the number, so check the unit the software shows.", LB_SPEED_UNITS_THREAD))
            else:
                out.append(Check("w_speed", "Speed", "info", line, "If the cut looked much faster or slower than "
                                 "that, the software's display unit is not the one you typed in."))
    job = a.get("job_file")
    if job:
        try:
            with open(job, encoding="ascii", errors="replace") as fh:
                facts = scan_job(fh.read())
        except OSError as exc:
            out.append(Check("w_job", "Job file", "warn", f"Could not read {job}: {exc}"))
        else:
            if facts["burn_moves"] == 0:
                out.append(Check("w_job", "Job file", "fail", "No move in the job has the beam on.",
                                 "Check the layer outputs, its power is above 0, and the file was re-exported."))
            elif facts["m3_lines"] and not facts["m4_lines"]:
                out.append(Check("w_job", "M3/M4", "warn", "The job uses M3 (constant power).",
                                 "Prefer M4 (dynamic). If the maker's app only fires with M3, owners report the "
                                 "fix was reinstalling the laser-head firmware.", CREALITY_M3_THREAD))
            if smax and facts["max_s"] > smax:
                out.append(Check("w_job_s", "Power in the job", "fail", f"The job asks for S{facts['max_s']:g}, "
                                 f"above $30={smax:g}.", f"Set the software's S-value max to {smax:g}."))
    if sym == "no_mark":
        out.append(Check("w_basics", "No mark at all", "todo",
                         "Check, in this order: the lens cap or protective cover is off; the lid is closed (an open "
                         "lid stops the beam on enclosed machines); the laser module's own switch or key is on; the "
                         "layer's power is above 0; the module cable is seated."))
    elif sym == "weak":
        out.append(Check("w_weak", "Weak marks", "todo",
                         "After the power scale: focus for this sheet's thickness, a clean lens (soot cuts power), "
                         "air assist on for cutting, and a speed that is really in the unit you think. Then a small "
                         "grid on this exact sheet."))
    elif sym == "fast_no_cut":
        out.append(Check("w_fast", "Fast, no cut", "todo", "The usual cause is the speed unit: a value meant as mm/min "
                         "typed while the software shows mm/s runs 60 times faster.", source=LB_SPEED_UNITS_THREAD))
    if _is(a, "frame_only", "yes"):
        out.append(Check("w_frame", "Framing", "info", "Framing runs with the laser off, or at a faint pointer "
                         "power on some machines: no mark during framing is normal."))
    return out


NOT_FIRING = Wizard(
    "not-firing", "Laser does not fire, is weak, or races past",
    "The head moves but the laser does not mark, marks weakly, leaves dark dots, or moves fast without cutting.",
    [
        Step("read_settings", "read", "Read $32 (laser mode), $30/$31 (power scale) and $110/$111 (top speed)."),
        Step("symptom", "ask", "What do you see?",
             {"no_mark": "No mark at all", "weak": "Marks, but weak or does not cut through",
              "fast_no_cut": "Moves very fast and does not cut", "burn_dots": "Dark dots at corners or starts"}),
        Step("frame_only", "ask", "Was this during Frame (outline preview)?", YES_NO),
        Step("software_s_max", "ask", "What is the S-value max in your laser software's device settings? (number)",
             number=True, optional=True),
        Step("speed", "ask", "What speed did you set for this layer? (number)", number=True, optional=True),
        Step("speed_unit", "ask", "Which unit does your software show next to that speed?",
             {"mm_min": "mm/min", "mm_s": "mm/s", "unsure": "Not sure"}, optional=True),
        Step("job_file", "ask", "Path to the exported G-code, if you have it (optional)", optional=True),
    ],
    _not_firing_diag, needs_machine=True)


# --- W6 starting settings --------------------------------------------------------------------------------------------
GRID_FACTORS = (0.75, 1.0, 1.25)


def _starting_diag(a, snap):
    out = []
    settings = _settings(snap)
    p, v, unit = a.get("start_power_percent"), a.get("start_speed"), a.get("speed_unit") or "mm_min"
    try:
        p = float(p) if p is not None else None
        v = float(v) if v is not None else None
    except (TypeError, ValueError):
        p = v = None
    if p is None or v is None:
        out.append(Check("w_source", "Starting point", "todo",
                         "There is no universal starting setting: the same plywood from two batches can need "
                         "different power. Take one starting point from the maker's material chart for this "
                         "machine, or from the laser-settings skill (sourced values), and answer start_power_percent "
                         "and start_speed. The wizard brackets it with a 3 x 3 grid.", source=LB_MATERIAL_TEST))
        return out
    mm_min = v * 60 if unit == "mm_s" else v
    top = min(_num(settings, 110) or 0, _num(settings, 111) or 0) or None
    powers = sorted({round(min(100.0, max(1.0, p * f)), 1) for f in GRID_FACTORS})
    speeds = sorted({round(mm_min * f) for f in GRID_FACTORS})
    if top and max(speeds) > top:
        out.append(Check("w_top", "Top speed", "warn", f"The bracket reaches {max(speeds)} mm/min, above $110/$111 "
                         f"= {top:g} mm/min. Check the unit of the starting speed (mm/s vs mm/min).",
                         source=LB_SPEED_UNITS_THREAD))
    smax = _num(settings, 30)
    mode = "outline" if a.get("goal") in ("cut", "score") else "fill"
    s_txt = f"{smax:g}" if smax else "<your $30>"
    cmd = (f"kerfkit pilot grid --powers {','.join(f'{x:g}' for x in powers)} --speeds "
           f"{','.join(str(x) for x in speeds)} --s-max {s_txt} --mode {mode} -o grid")
    material = " ".join(str(a[k]) for k in ("material", "thickness_mm") if a.get(k))
    out.append(Check("w_grid", "Test grid", "todo",
                     f"Bracket around {p:g} % at {mm_min:g} mm/min{(' for ' + material) if material else ''}: powers "
                     f"{', '.join(f'{x:g}' for x in powers)} %, speeds {', '.join(str(x) for x in speeds)} mm/min. "
                     "Same line size and spacing as the real job, on the exact sheet you will use.",
                     f"{cmd}  (writes files only). Stay at the machine while it runs; test grids can catch fire.",
                     LB_MATERIAL_TEST))
    if a.get("goal") == "cut":
        out.append(Check("w_pass", "Cut check", "todo", "A cut cell counts when the piece drops out without force "
                         "and the back is not charred through the whole sheet. Pick the fastest cell that does that, "
                         "then note material, batch, thickness and date with it."))
    return out


STARTING = Wizard(
    "starting-settings", "Starting settings for a material",
    "Where to start on a new material, and how to find the real setting with a small test grid.",
    [
        Step("read_settings", "read", "Read $30 (power scale) and $110/$111 (top speed)."),
        Step("goal", "ask", "What do you want to do?", {"cut": "Cut through", "engrave": "Engrave",
                                                         "score": "Score a line"}),
        Step("material", "ask", "Material (e.g. basswood plywood)", optional=True),
        Step("thickness_mm", "ask", "Thickness in mm", number=True, optional=True),
        Step("start_power_percent", "ask", "Starting power in % from the maker's chart or the laser-settings skill",
             number=True, optional=True),
        Step("start_speed", "ask", "Starting speed from the same source", number=True, optional=True),
        Step("speed_unit", "ask", "Unit of that speed", {"mm_min": "mm/min", "mm_s": "mm/s"}, optional=True),
    ],
    _starting_diag)


# --- W7 batch drift --------------------------------------------------------------------------------------------------
def settings_diff(old: dict, new: dict) -> list[tuple]:
    """Settings present in both dumps whose values differ (a partial backup only compares what it holds)."""
    keys = sorted(set(old) & set(new))
    out = []
    for k in keys:
        a, b = old.get(k), new.get(k)
        try:
            same = a is not None and b is not None and abs(float(a) - float(b)) < 1e-6
        except (TypeError, ValueError):
            same = a == b
        if not same:
            out.append((k, a, b))
    return out


def _fmt(v) -> str:
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


def _drift_diag(a, snap):
    out = []
    base = a.get("baseline_settings")
    cur = _settings(snap)
    if base and cur:
        from .grbl.protocol import parse_settings
        old = parse_settings(base.splitlines()) if isinstance(base, str) else dict(base)
        diff = settings_diff(old, cur)
        if diff:
            shown = ", ".join(f"${k} {_fmt(x)} -> {_fmt(y)}" for k, x, y in diff[:12])
            out.append(Check("w_settings_changed", "Settings changed", "fail", f"Since the saved backup: {shown}.",
                             "Find out who or what changed them (a software update, a profile import). Restore only "
                             "the ones you are sure about, typing them in your software's console."))
        else:
            out.append(Check("w_settings_changed", "Settings", "ok", "Controller settings match the saved backup."))
    elif not base:
        out.append(Check("w_backup", "Settings backup", "todo", "Keep a copy of $$ from a day the machine cut well "
                         "(`kerfkit pilot read --port PORT --json`); next time, pass it as baseline_settings to "
                         "rule settings changes in or out."))
    others, new_batch = a.get("other_materials"), a.get("new_batch")
    if others == "worse":
        out.append(Check("w_optics", "Every material is weaker", "warn", "When everything cuts worse, the cause is "
                         "the machine, not the sheet.",
                         "In this order: clean the lens or protective window (soot), re-check focus, check air "
                         "assist, re-run the same small test cell you cut on a good day and compare. A diode that "
                         "keeps losing power with a clean lens is a question for the maker."))
    elif new_batch == "yes" and others in ("fine", None):
        out.append(Check("w_batch", "New sheet or batch", "warn", "Only the new sheet or batch behaves differently: "
                         "plywood glue, wood density and MDF binders vary between batches.",
                         "Cut a small 3 x 3 grid around the old setting on the new sheet (starting-settings wizard) "
                         "and write the result down per batch. Check flatness too: a warped sheet is out of focus "
                         "in places."))
    if _is(a, "coupon", "yes"):
        out.append(Check("w_coupon", "Reference coupon", "info", "Compare the new coupon with the one from the good "
                         "day: same depth and colour = the machine is fine, look at the material."))
    elif _is(a, "coupon", "no"):
        out.append(Check("w_coupon", "Reference coupon", "todo", "Make a small reference coupon on a good day (one "
                         "cut line, a kerf square, a short engraved strip) and keep it with its settings. A 30-second "
                         "repeat on each new sheet then tells machine from material."))
    if not out:
        out.append(Check("w_more", "More answers", "todo", "Answer whether other materials also got worse and "
                         "whether this is a new sheet or batch."))
    return out


BATCH_DRIFT = Wizard(
    "batch-drift", "Same file, different result",
    "A file that cut fine before now fails: a new sheet or batch, a weaker laser, or changed settings.",
    [
        Step("read_settings", "read", "Read $$ and compare it with a saved backup, if you give one."),
        Step("baseline_settings", "ask", "A $$ backup from when it cut well (path or pasted text, optional)",
             optional=True),
        Step("new_batch", "ask", "Is this a new sheet, a new batch or a different supplier?", YES_NO_UNSURE),
        Step("other_materials", "ask", "Do other materials also cut worse than before?",
             {"worse": "Yes, everything is weaker", "fine": "No, they are fine", "untested": "Not tried"}),
        Step("coupon", "ask", "Do you have a reference coupon cut on a good day?", YES_NO),
    ],
    _drift_diag, needs_machine=True)


WIZARDS: dict[str, Wizard] = {w.id: w for w in (FIRST_CUT, NO_RESPONSE, ALARM_HOMING, MIRROR_OFFSET, NOT_FIRING,
                                                 STARTING, BATCH_DRIFT)}


def list_wizards() -> list[dict]:
    return [w.listing() for w in WIZARDS.values()]


def _normalise(w: Wizard, answers: dict) -> tuple[dict, list[str]]:
    """Keep known questions only; check fixed-choice answers. Returns (answers, problems)."""
    asks = {s.id: s for s in w.steps if s.kind == "ask"}
    out, problems = {}, []
    for k, v in (answers or {}).items():
        if k not in asks:
            problems.append(f"unknown question {k!r} (this wizard asks: {', '.join(asks)})")
            continue
        s = asks[k]
        if v in (None, "", "skip"):
            continue
        if s.options and v not in s.options:
            problems.append(f"{k}: {v!r} is not one of {', '.join(s.options)}")
            continue
        if s.number:
            try:
                v = float(v)
            except (TypeError, ValueError):
                problems.append(f"{k}: {v!r} is not a number")
                continue
        out[k] = v
    return out, problems


def run_wizard(name: str, answers: dict | None = None, snap: dict | None = None) -> dict:
    if name not in WIZARDS:
        raise KeyError(f"unknown wizard {name!r}; known: {', '.join(WIZARDS)}")
    w = WIZARDS[name]
    a, problems = _normalise(w, answers or {})
    if name == "batch-drift" and isinstance(a.get("baseline_settings"), str) and "\n" not in a["baseline_settings"]:
        import os
        path = os.path.expanduser(a["baseline_settings"])
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                a["baseline_settings"] = fh.read()
    steps, nxt = [], None
    for s in w.steps:
        if s.when is not None and not s.when(a, snap):
            continue
        d = s.as_dict()
        if s.kind == "ask":
            if s.id in a:
                d["answer"] = a[s.id] if s.id != "baseline_settings" else "(given)"
            elif nxt is None and not s.optional:
                nxt = d
        steps.append(d)
    diag = [c.as_dict() for c in w.diagnose(a, snap)]
    return {"wizard": w.id, "title": w.title, "problem": w.problem, "steps": steps, "next_question": nxt,
            "done": nxt is None, "diagnosis": diag, "answer_problems": problems, "machine_read": snap is not None,
            "note": "Read-only: kerfkit read the machine at most. Every 'do' step is yours, in your laser software."}


def format_wizard(rep: dict) -> str:
    mark = {"fail": "FAIL", "warn": "WARN", "ok": " ok ", "info": "info", "todo": "TODO"}
    lines = [f"{rep['title']}: {rep['problem']}", ""]
    for i, s in enumerate(rep["steps"], 1):
        tag = {"read": "kerfkit reads", "ask": "question", "do": "you do", "info": "note"}[s["kind"]]
        ans = f"  -> {s['answer']}" if "answer" in s else ""
        lines.append(f"{i}. [{tag}] {s['text']}{ans}")
    if rep["diagnosis"]:
        lines += ["", "What this points to:"]
        for c in rep["diagnosis"]:
            lines.append(f"[{mark[c['level']]}] {c['title']}: {c['detail']}")
            if c.get("fix"):
                lines.append(f"       -> {c['fix']}")
    for p in rep["answer_problems"]:
        lines.append(f"(ignored: {p})")
    lines += ["", rep["note"]]
    return "\n".join(lines)
