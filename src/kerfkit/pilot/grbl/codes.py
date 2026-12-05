"""GRBL 1.1 alarm and error codes, and $I build-option letters, explained in plain words.

The meanings follow the GRBL 1.1 code tables (https://github.com/gnea/grbl/tree/master/doc/csv, files
alarm_codes_en_US.csv, error_codes_en_US.csv and build_option_codes_en_US.csv). The wording here is our own and adds
what a laser owner usually does next; it is not a copy of those tables.
"""
from __future__ import annotations

# code: (short name, what happened, what to do next)
ALARMS: dict[int, tuple[str, str, str]] = {
    1: ("Hard limit", "A limit switch was hit while moving, so the controller stopped at once. It no longer trusts "
        "its position.", "Find out why the head ran into the end (wrong origin, job bigger than the bed, mirrored "
        "axis). Unlock ($X) and home again before the next job."),
    2: ("Soft limit", "A move asked for a point outside the machine's travel ($130/$131). Nothing moved, and the "
        "position is still known.", "Check the job's placement and size against the work area. It is safe to "
        "unlock ($X)."),
    3: ("Reset while moving", "The controller was reset (or rebooted) in the middle of a move, so its position is "
        "probably lost.", "Unlock and home again. If this happens as soon as a move starts and nobody pressed "
        "stop, suspect the controller or its power/USB rather than the software (see the Falcon A1 note)."),
    4: ("Probe fail", "The probe was already in the triggered state before a probe move started.",
        "Check the probe wiring. Laser setups rarely use probing."),
    5: ("Probe fail", "The probe never touched within the requested travel.", "Check the probe and the travel."),
    6: ("Homing fail", "The homing cycle was interrupted by a reset.", "Run homing again without interrupting it."),
    7: ("Homing fail", "The safety door was opened during homing.", "Close the lid or door and home again."),
    8: ("Homing fail", "After touching a limit switch the head could not back off far enough to release it "
        "($27 pull-off).", "Check the switch and its wiring; a slightly larger pull-off can help."),
    9: ("Homing fail", "The head never found a limit switch within the search distance.",
        "Check that the switches work and that $130/$131 match the machine; check wiring."),
    10: ("Homing fail", "On a dual-motor axis the second switch did not trigger after the first.",
         "Check the second switch and its wiring."),
}

ERRORS: dict[int, tuple[str, str]] = {
    1: ("Expected command letter", "A G-code word had a number but no letter in front of it."),
    2: ("Bad number format", "A value was missing or is not a valid number."),
    3: ("Invalid statement", "The '$' command is not one this controller knows."),
    4: ("Negative value", "A value that must be positive was negative."),
    5: ("Homing not enabled", "Homing was requested but $22 is 0."),
    6: ("Step pulse too short", "$0 must be at least 3 microseconds."),
    7: ("EEPROM read failed", "Stored settings could not be read and were restored to defaults: re-check every "
        "setting."),
    8: ("Not idle", "'$' commands only work while the machine is Idle."),
    9: ("Locked", "G-code is refused while the machine is in Alarm or jogging. Clear the alarm first."),
    10: ("Soft limits need homing", "$20 (soft limits) cannot be on while $22 (homing) is off."),
    11: ("Line too long", "The line had too many characters and was not run."),
    12: ("Step rate too high", "That setting would make the motors step faster than the controller can."),
    13: ("Check door", "The safety door input is open."),
    14: ("Line too long to store", "A startup or build-info line exceeded the storage limit."),
    15: ("Travel exceeded", "A jog asked to go outside the machine's travel and was ignored."),
    16: ("Invalid jog command", "The jog command was malformed or contained a forbidden G-code."),
    17: ("Laser mode needs PWM", "Laser mode ($32) needs a variable (PWM) spindle output."),
    20: ("Unsupported command", "The block contains a G-code this controller does not support."),
    21: ("Modal group violation", "Two commands from the same group are on one line."),
    22: ("Undefined feed rate", "A G1/G2/G3 move came before any F (feed rate) was set."),
    23: ("Integer required", "A command needs a whole-number value."),
    24: ("Two axis commands", "Two commands that both use axis words are on one line."),
    25: ("Repeated word", "The same G-code word appears twice on one line."),
    26: ("No axis words", "The command needs X/Y/Z values and has none."),
    27: ("Invalid line number", "The N line number is not valid."),
    28: ("Missing value", "The command is missing a value it needs."),
    29: ("G59.x not supported", "Work coordinate systems G59.1-G59.3 are not supported."),
    30: ("G53 needs G0/G1", "G53 only works with G0 or G1."),
    31: ("Unused axis words", "Axis values are on a line that does not use them."),
    32: ("Arc needs an axis word", "G2/G3 arcs need at least one axis in the plane."),
    33: ("Invalid motion target", "The move's target is not valid."),
    34: ("Invalid arc radius", "The arc's radius is not valid."),
    35: ("Arc needs an offset", "G2/G3 arcs need at least one I/J/K offset in the plane."),
    36: ("Unused value words", "There are value words nothing on the line uses."),
    37: ("Tool length offset axis", "G43.1 offset is not on the configured tool length axis."),
    38: ("Tool number too large", "The tool number is above the supported maximum."),
}

# $I [OPT:...] letters (GRBL 1.1)
BUILD_OPTIONS: dict[str, str] = {
    "V": "variable spindle (PWM power) enabled",
    "N": "line numbers enabled",
    "M": "mist coolant M7 enabled",
    "C": "CoreXY kinematics",
    "P": "parking motion enabled",
    "Z": "homing forces origin to zero",
    "H": "single-axis homing commands",
    "T": "two limit switches on an axis",
    "A": "feed overrides allowed in probe cycles",
    "D": "spindle direction pin used as enable",
    "0": "spindle off when speed is zero",
    "S": "software limit pin debouncing",
    "R": "parking override control",
    "+": "safety door input pin enabled",
    "*": "restore-all-EEPROM command disabled",
    "$": "restore-settings command disabled",
    "#": "restore-parameters command disabled",
    "I": "build-info user string command disabled",
    "E": "force sync on EEPROM write disabled",
    "W": "force sync on work offset change disabled",
    "L": "homing auto-lock at power-up disabled",
    "2": "dual-axis motors",
}

# Machine-specific notes, keyed by alarm code. Only known, sourced cases.
FALCON_A1_ALARM_NOTES: dict[int, str] = {
    # https://github.com/barebaric/rayforge/issues/685 : a Falcon A1 user saw ALARM:3 followed by a controller
    # reboot as soon as motion started on Linux; the maintainer reproduced it with picocom and no Rayforge at all,
    # so it is a machine-firmware problem, not the control software.
    3: "Falcon A1: ALARM:3 followed by a controller reboot as motion starts has been reported on Linux and was "
       "reproduced without any laser software (rayforge issue #685). Treat it as a machine firmware/power issue, "
       "not a settings problem.",
}


def explain_alarm(code: int, machine: str | None = None) -> dict:
    name, what, todo = ALARMS.get(code, ("Unknown alarm", "This alarm code is not in the GRBL 1.1 table.",
                                         "Check your controller's documentation."))
    out = {"code": code, "name": name, "meaning": what, "next_step": todo}
    if machine == "falcon-a1" and code in FALCON_A1_ALARM_NOTES:
        out["machine_note"] = FALCON_A1_ALARM_NOTES[code]
    return out


def explain_error(code: int) -> dict:
    name, what = ERRORS.get(code, ("Unknown error", "This error code is not in the GRBL 1.1 table."))
    return {"code": code, "name": name, "meaning": what}


def explain_options(options: str) -> list[dict]:
    return [{"letter": c, "meaning": BUILD_OPTIONS.get(c, "unknown option")} for c in options]
