"""Read a G-code job: normalise it, hash it, find its extents and peak power, estimate its time, and list every
reason it may not run.

Supported on purpose (what laser software emits for GRBL in millimetres): G0 G1 G2 G3 (I/J arcs) G17 G21 G90 G91 G94,
M4 M5 M2 M30, M7 M8 M9 (air assist), F S X Y I J, comments ( ... ) and ; ... , N line numbers.
Refused: M3 (constant power: use M4), G20 inches, G28/G30/G53/G92 (homing moves and offset changes), G4 dwell, R
arcs, Z moves, `$` commands, real-time characters. Refusing is cheap; a surprise on a laser is not.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field

_COMMENT_PAREN = re.compile(r"\([^)]*\)")
_WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")
ALLOWED_G = {0, 1, 2, 3, 17, 21, 90, 91, 94}
ALLOWED_M = {2, 4, 5, 7, 8, 9, 30}
WHY_G = {20: "inch units (G20) are not supported: export in millimetres",
         28: "G28 (go to home) moves outside the job", 30: "G30 moves outside the job",
         53: "G53 machine-coordinate moves are not supported", 92: "G92 changes coordinate offsets mid-job",
         4: "G4 dwell is not supported (the head would stop in one place)"}
MAX_BYTES = 20 * 1024 * 1024
END_LINE = "M5 S0"


class JobError(ValueError):
    pass


@dataclass
class Program:
    lines: list[str]
    sha256: str
    path: str | None = None
    problems: list[str] = field(default_factory=list)
    extents: tuple | None = None          # (min_x, min_y, max_x, max_y) of every XY target
    burn_extents: tuple | None = None     # same, for moves with the beam on
    max_s: float = 0.0
    segments: list = field(default_factory=list)   # (length_mm, feed_mm_min or None for G0, beam_on)
    uses_m3: bool = False

    def summary(self) -> dict:
        return {"sha256": self.sha256, "path": self.path, "lines": len(self.lines), "max_s": self.max_s,
                "extents_mm": self.extents, "burn_extents_mm": self.burn_extents,
                "path_mm": round(sum(s[0] for s in self.segments), 1), "problems": self.problems}


def _ext(e, x, y):
    if e is None:
        return (x, y, x, y)
    return (min(e[0], x), min(e[1], y), max(e[2], x), max(e[3], y))


def _arc_points(x0, y0, x1, y1, i, j, clockwise, n_per_mm=2.0):
    cx, cy = x0 + i, y0 + j
    r = math.hypot(i, j)
    a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
    sweep = a1 - a0
    if clockwise and sweep >= 0:
        sweep -= 2 * math.pi
    elif not clockwise and sweep <= 0:
        sweep += 2 * math.pi
    length = abs(sweep) * r
    n = max(2, int(length * n_per_mm))
    return [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n)) for k in range(1, n + 1)], \
        length


def parse_program(text: str, path: str | None = None) -> Program:
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise JobError("file is larger than 20 MB")
    lines: list[str] = []
    problems: list[str] = []
    x = y = 0.0
    absolute, motion, beam_mode, s, f = True, None, "M5", 0.0, None
    extents = burn = None
    max_s = 0.0
    segments = []
    uses_m3 = False

    def problem(n, msg):
        if len(problems) < 50:
            problems.append(f"line {n}: {msg}")

    for n, raw in enumerate(text.splitlines(), 1):
        if any(ord(c) > 126 or (ord(c) < 32 and c != "\t") for c in raw):
            problem(n, "contains control or non-ASCII characters")
            continue
        body = _COMMENT_PAREN.sub("", raw.split(";", 1)[0]).strip().upper()
        if not body or body == "%":
            continue
        if body.startswith("$"):
            problem(n, f"'{body}' is a GRBL system command; jobs may not contain them")
            continue
        if any(c in body for c in "?!~"):
            problem(n, "contains a real-time character (? ! ~)")
            continue
        rest = _WORD.sub("", body).replace(" ", "").replace("\t", "")
        if rest:
            problem(n, f"cannot parse {rest!r}")
            continue
        words = [(L, float(v)) for L, v in _WORD.findall(body) if L != "N"]
        if not words:
            continue
        tx, ty, ii, jj = None, None, 0.0, 0.0
        bad = False
        for L, v in words:
            if L == "G":
                g = int(v) if v.is_integer() else v
                if g not in ALLOWED_G:
                    problem(n, WHY_G.get(g, f"G{g:g} is not supported"))
                    bad = True
                elif g in (0, 1, 2, 3):
                    motion = g
                elif g == 90:
                    absolute = True
                elif g == 91:
                    absolute = False
            elif L == "M":
                if v == 3:
                    uses_m3 = True
                    problem(n, "M3 (constant power) fires even when the head slows or stops; use M4 (dynamic)")
                    bad = True
                elif v not in ALLOWED_M:
                    problem(n, f"M{v:g} is not supported")
                    bad = True
                elif v in (4, 5):
                    beam_mode = f"M{int(v)}"
                elif v in (2, 30):
                    beam_mode = "M5"
            elif L == "S":
                s = v
                max_s = max(max_s, v)
            elif L == "F":
                if v <= 0:
                    problem(n, "feed must be > 0")
                    bad = True
                f = v
            elif L == "X":
                tx = v
            elif L == "Y":
                ty = v
            elif L == "I":
                ii = v
            elif L == "J":
                jj = v
            elif L == "Z":
                problem(n, "Z moves are not supported")
                bad = True
            elif L == "R":
                problem(n, "R-format arcs are not supported; export arcs with I/J or as lines")
                bad = True
            else:
                problem(n, f"word {L} is not supported")
                bad = True
        if bad:
            continue
        lines.append(" ".join(f"{L}{v:g}" if L in "GM" else f"{L}{_num(v)}" for L, v in words))
        if tx is None and ty is None:
            continue
        nx = (tx if absolute else x + tx) if tx is not None else x
        ny = (ty if absolute else y + ty) if ty is not None else y
        if motion is None:
            problem(n, "coordinates without a motion mode (G0/G1/G2/G3)")
            continue
        beam_on = motion in (1, 2, 3) and beam_mode == "M4" and s > 0
        if motion in (1, 2, 3) and f is None:
            problem(n, "feed rate not set before the first G1/G2/G3")
        if motion in (2, 3):
            pts, length = _arc_points(x, y, nx, ny, ii, jj, motion == 2)
        else:
            pts, length = [(nx, ny)], math.hypot(nx - x, ny - y)
        if beam_on:
            burn = _ext(burn, x, y)
        for px, py in pts:
            extents = _ext(extents, px, py)
            if beam_on:
                burn = _ext(burn, px, py)
        segments.append((length, f if motion != 0 else None, beam_on))
        x, y = nx, ny
    lines.append(END_LINE)
    sha = hashlib.sha256("\n".join(lines).encode("ascii")).hexdigest()
    return Program(lines=lines, sha256=sha, path=path, problems=problems, extents=extents, burn_extents=burn,
                   max_s=max_s, segments=segments, uses_m3=uses_m3)


def _num(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def load_program(path: str) -> Program:
    import os
    p = os.path.expanduser(path)
    if not os.path.isfile(p):
        raise JobError(f"no such file: {path}")
    if os.path.getsize(p) > MAX_BYTES:
        raise JobError("file is larger than 20 MB")
    with open(p, encoding="ascii", errors="replace") as fh:
        return parse_program(fh.read(), os.path.abspath(p))


def estimate_seconds(program: Program, settings: dict) -> float:
    """Conservative time estimate: every segment starts and ends at rest (trapezoid profile with the slower axis'
    acceleration), so real jobs with smooth corners finish sooner. Rapids use the slower axis' max rate."""
    try:
        rapid = min(float(settings[110]), float(settings[111])) / 60.0
        acc = min(float(settings[120]), float(settings[121]))
    except (KeyError, TypeError, ValueError) as exc:
        raise JobError("need $110/$111/$120/$121 to estimate the job time") from exc
    if rapid <= 0 or acc <= 0:
        raise JobError("$110/$111/$120/$121 must be > 0")
    t = 0.0
    for length, feed, _ in program.segments:
        if length <= 0:
            continue
        v = rapid if feed is None else min(feed / 60.0, rapid)
        if length >= v * v / acc:
            t += length / v + v / acc
        else:
            t += 2.0 * math.sqrt(length / acc)
    return t


FORBIDDEN_MATERIALS = re.compile(r"pvc|vinyl|chlor|pleather|leatherette|faux.?leather", re.I)


def preflight(program: Program, settings: dict, build_info, caps, material: str | None = None) -> tuple[list, dict]:
    """(reasons it may not run, facts). Empty reasons = the program itself is fine to run on this machine."""
    reasons = list(program.problems)
    facts: dict = {}
    if build_info is None or not getattr(build_info, "is_grbl_11", False):
        reasons.append("firmware is not GRBL 1.1 (jobs are only enabled on firmware this has been tested with)")
    try:
        lm = float(settings.get(32))
    except (TypeError, ValueError):
        lm = None
    if lm != 1:
        reasons.append("laser mode is off ($32 is not 1): with it off the beam can stay on during rapid moves")
    try:
        s_max = float(settings[30])
    except (KeyError, TypeError, ValueError):
        s_max = 0.0
    if s_max <= 0:
        reasons.append("$30 (power scale) is missing or 0")
    else:
        cap_s = s_max * caps.max_power_percent / 100.0
        facts.update(s_max=s_max, cap_s=cap_s, max_power_percent=round(100.0 * program.max_s / s_max, 2))
        if program.max_s > cap_s + 1e-9:
            reasons.append(f"peak power S{program.max_s:g} is {100 * program.max_s / s_max:.1f} % of $30; the cap is "
                           f"{caps.max_power_percent:g} % (S{cap_s:g})")
    try:
        secs = estimate_seconds(program, settings)
        facts["estimated_minutes"] = round(secs / 60.0, 2)
        if secs > caps.max_minutes * 60.0:
            reasons.append(f"estimated time {secs / 60:.1f} min is above the {caps.max_minutes:g} min cap")
    except JobError as exc:
        reasons.append(str(exc))
    if program.extents is None:
        reasons.append("the job has no XY moves")
    else:
        x0, y0, x1, y1 = program.extents
        try:
            tx, ty = float(settings[130]), float(settings[131])
        except (KeyError, TypeError, ValueError):
            tx = ty = None
        if x0 < -1e-6 or y0 < -1e-6:
            reasons.append(f"the job reaches negative coordinates ({x0:.1f}, {y0:.1f}); place it in the positive "
                           f"quadrant from your origin")
        if tx is not None and (x1 > tx + 1e-6 or y1 > ty + 1e-6):
            reasons.append(f"the job reaches ({x1:.1f}, {y1:.1f}) mm, outside the machine travel {tx:g} x {ty:g} mm "
                           f"($130/$131)")
    if material and FORBIDDEN_MATERIALS.search(material):
        reasons.append(f"'{material}': PVC/vinyl and similar materials release chlorine gas when lasered; never cut "
                       f"them")
    return reasons, facts
