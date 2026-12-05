"""Turn each GRBL 1.1 `$` setting into plain language and judge it for a diode laser.

Meanings and units: GRBL 1.1 settings table (https://github.com/gnea/grbl/blob/master/doc/csv/setting_codes_en_US.csv)
and https://github.com/gnea/grbl/wiki/Grbl-v1.1-Configuration . "grbl_default" is the value GRBL ships with
(DEFAULTS_GENERIC in https://github.com/gnea/grbl/blob/master/grbl/defaults.h); machine makers usually change many of
them, so a default is a reference point, not a recommendation.

Verdicts are only given where there is a rule that holds for every GRBL diode laser (laser mode on, soft limits need
homing, $31 below $30, ...) or where the machine profile has a sourced value to compare with. Everything else is
explained, not judged.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..profiles import Profile


@dataclass(frozen=True)
class SettingInfo:
    name: str
    unit: str
    kind: str          # "bool", "mask", "number"
    meaning: str       # our own words
    grbl_default: float | int | None


SETTINGS: dict[int, SettingInfo] = {
    0: SettingInfo("Step pulse time", "microseconds", "number",
                   "How long each step pulse to the motor drivers lasts. GRBL needs at least 3.", 10),
    1: SettingInfo("Step idle delay", "milliseconds", "number",
                   "How long the motors stay powered after a move before they relax. 255 keeps them powered "
                   "(holds position, motors get warm).", 25),
    2: SettingInfo("Step pulse invert", "mask", "mask", "Inverts the step signal on the marked axes. Almost never "
                   "changed on a finished machine.", 0),
    3: SettingInfo("Direction invert", "mask", "mask",
                   "Reverses the direction of the marked axes. If a job comes out mirrored or the head moves the "
                   "wrong way, this (or the origin setting in your software) is the usual cause.", 0),
    4: SettingInfo("Invert step enable", "boolean", "bool", "Inverts the motor-driver enable signal. Set by the "
                   "maker; leave it alone.", 0),
    5: SettingInfo("Invert limit pins", "boolean", "bool", "Inverts the limit switch inputs. Wrong value = the "
                   "machine thinks a switch is always pressed (alarm at start).", 0),
    6: SettingInfo("Invert probe pin", "boolean", "bool", "Inverts the probe input. Lasers rarely use a probe.", 0),
    10: SettingInfo("Status report options", "mask", "mask",
                    "What the live status shows: bit 0 = machine position (1) or work position (0), bit 1 = "
                    "buffer state.", 1),
    11: SettingInfo("Junction deviation", "mm", "number",
                    "How fast the head goes through corners. Lower = slower, more careful corners.", 0.01),
    12: SettingInfo("Arc tolerance", "mm", "number", "How finely arcs (G2/G3) are split into straight pieces.",
                    0.002),
    13: SettingInfo("Report in inches", "boolean", "bool",
                    "Positions and speeds in reports are in inches when 1. Most laser software expects mm (0).", 0),
    20: SettingInfo("Soft limits", "boolean", "bool",
                    "Refuse moves outside the machine's travel ($130/$131) before they happen. Needs homing ($22=1).",
                    0),
    21: SettingInfo("Hard limits", "boolean", "bool",
                    "Stop immediately when a limit switch is hit during a job (raises ALARM:1).", 0),
    22: SettingInfo("Homing cycle", "boolean", "bool",
                    "Lets the machine find its corner with limit switches ($H). With homing off, the machine "
                    "treats wherever the head is at power-up as its reference.", 0),
    23: SettingInfo("Homing direction invert", "mask", "mask",
                    "Which corner homing searches for, per axis. Tells you where machine zero is.", 0),
    24: SettingInfo("Homing feed", "mm/min", "number", "Slow speed for the final, precise touch of the switch.", 25),
    25: SettingInfo("Homing seek", "mm/min", "number", "Fast speed for finding the switch.", 500),
    26: SettingInfo("Homing debounce", "milliseconds", "number", "Pause between homing phases so the switch "
                    "settles.", 250),
    27: SettingInfo("Homing pull-off", "mm", "number", "How far the head backs off a switch after homing.", 1.0),
    30: SettingInfo("Maximum spindle speed (laser power scale)", "S value", "number",
                    "The S value that means 100 % laser power. Your laser software's 'S-value max' must be the same "
                    "number, or every power you set will be scaled wrong.", 1000),
    31: SettingInfo("Minimum spindle speed", "S value", "number",
                    "The S value that maps to the lowest output. Must be below $30.", 0),
    32: SettingInfo("Laser mode", "boolean", "bool",
                    "1 = laser mode: power changes without stopping, and the laser is off during G0 rapid moves and "
                    "when stopped with M4. 0 = spindle mode, which pauses at every power change (dark burn marks).",
                    0),
    100: SettingInfo("X steps per mm", "steps/mm", "number", "Motor steps for 1 mm of X travel. Wrong value = "
                     "parts come out the wrong size.", 250),
    101: SettingInfo("Y steps per mm", "steps/mm", "number", "Motor steps for 1 mm of Y travel.", 250),
    102: SettingInfo("Z steps per mm", "steps/mm", "number", "Motor steps for 1 mm of Z travel (if the machine "
                     "has a Z axis).", 250),
    110: SettingInfo("X max rate", "mm/min", "number", "Fastest X speed; also the speed of G0 rapid moves.", 500),
    111: SettingInfo("Y max rate", "mm/min", "number", "Fastest Y speed; also the speed of G0 rapid moves.", 500),
    112: SettingInfo("Z max rate", "mm/min", "number", "Fastest Z speed.", 500),
    120: SettingInfo("X acceleration", "mm/s^2", "number", "How quickly X speeds up and slows down.", 10),
    121: SettingInfo("Y acceleration", "mm/s^2", "number", "How quickly Y speeds up and slows down.", 10),
    122: SettingInfo("Z acceleration", "mm/s^2", "number", "How quickly Z speeds up and slows down.", 10),
    130: SettingInfo("X max travel", "mm", "number", "How far X can travel. Should match the real work area; used "
                     "by soft limits and homing.", 200),
    131: SettingInfo("Y max travel", "mm", "number", "How far Y can travel. Should match the real work area.", 200),
    132: SettingInfo("Z max travel", "mm", "number", "How far Z can travel.", 200),
}

AXES = "XYZ"


def decode_mask(value) -> list[str]:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return []
    return [AXES[i] for i in range(3) if v & (1 << i)]


def _value_meaning(n: int, value, info: SettingInfo) -> str:
    if info.kind == "bool":
        return "on" if str(value) in ("1", "1.0") else "off"
    if n == 10:
        try:
            v = int(value)
        except (TypeError, ValueError):
            return ""
        parts = ["reports machine position (MPos)" if v & 1 else "reports work position (WPos)"]
        if v & 2:
            parts.append("includes buffer state")
        return ", ".join(parts)
    if info.kind == "mask":
        axes = decode_mask(value)
        if n == 23:
            return "searches negative direction on: " + ", ".join(axes) if axes else "searches positive direction on "\
                                                                                     "all axes"
        return "inverted on: " + ", ".join(axes) if axes else "no axis inverted"
    return ""


def _judge(n: int, value, settings: dict, profile: Profile | None) -> tuple[str, str]:
    """(verdict, advice). verdict: ok | warn | fail | info."""
    def num(k):
        try:
            return float(settings.get(k))
        except (TypeError, ValueError):
            return None

    v = num(n) if n in settings else None
    if v is None:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return "info", "Not a number; cannot judge."
    if n == 0 and v < 3:
        return "fail", "GRBL needs at least 3 microseconds here."
    if n == 13 and v == 1:
        return "warn", "Reports are in inches. Most laser software expects mm: $13=0."
    if n == 32:
        if v == 1:
            return "ok", "Laser mode is on."
        return "fail", ("Laser mode is off. The laser pauses at every power change and can fire during rapid moves. "
                        "Type $32=1 in your laser software's console (kerfkit pilot never writes settings).")
    if n == 30:
        if v <= 0:
            return "fail", "$30 must be above 0, or no power value means anything."
        return "info", (f"Set 'S-value max' (or max power scale) in your laser software to {v:g} so 100 % there means "
                        f"100 % here.")
    if n == 31:
        mx = num(30)
        if mx is not None and v >= mx:
            return "fail", "$31 must be below $30."
        return "ok", ""
    if n == 20 and v == 1 and num(22) == 0:
        return "fail", "Soft limits are on but homing is off; GRBL does not allow that (error 10). Turn on homing or " \
                       "turn off soft limits."
    if n == 22:
        if v == 1:
            return "ok", "Homing is on: run homing ($H, or the Home button) after power-up before jobs."
        return "info", ("Homing is off: the machine has no fixed zero, so origin is wherever the head sits at "
                        "power-up. Your software's job origin setting matters more.")
    if n in (130, 131) and profile and profile.work_area_mm:
        want = profile.work_area_mm[n - 130]
        if abs(v - want) > 1.0:
            return "warn", (f"{profile.name} has a {want:g} mm work area on this axis (maker's figure) but $"
                            f"{n}={v:g}. If you changed nothing, compare with the maker's setting before you "
                            f"change it.")
        return "ok", f"Matches the {want:g} mm work area of the {profile.name}."
    if n in (110, 111) and profile and profile.max_speed_mm_min:
        if v > profile.max_speed_mm_min * 1.001:
            return "warn", (f"Above the maker's top speed for the {profile.name} "
                            f"({profile.max_speed_mm_min:g} mm/min).")
        return "ok", ""
    if profile and n in profile.expected_settings:
        want = float(profile.expected_settings[n])
        if abs(v - want) > 1e-6:
            return "warn", f"The {profile.name} was read with ${n}={want:g}."
        return "ok", ""
    return "info", ""


def explain_setting(n, value, settings: dict | None = None, profile: Profile | None = None) -> dict:
    settings = settings or {}
    if not isinstance(n, int):
        return {"setting": f"${n}", "value": value, "name": str(n), "meaning": "Not a GRBL 1.1 numbered setting "
                "(this firmware uses named settings).", "verdict": "info", "advice": ""}
    info = SETTINGS.get(n)
    if info is None:
        return {"setting": f"${n}", "value": value, "name": "Unknown", "meaning": "Not in the GRBL 1.1 table; "
                "probably a vendor extension.", "verdict": "info", "advice": ""}
    verdict, advice = _judge(n, value, settings, profile)
    return {"setting": f"${n}", "value": value, "name": info.name, "unit": info.unit, "meaning": info.meaning,
            "value_meaning": _value_meaning(n, value, info), "grbl_default": info.grbl_default,
            "verdict": verdict, "advice": advice}


def explain_settings(settings: dict, profile: Profile | None = None) -> list[dict]:
    keys = sorted(settings, key=lambda k: (not isinstance(k, int), k if isinstance(k, int) else 0, str(k)))
    return [explain_setting(k, settings[k], settings, profile) for k in keys]
