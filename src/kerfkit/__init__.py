"""kerfkit: check, fix and fit laser cutting files.

    from kerfkit import check_file, fix_svg, refit_slots, slot_width, slot_gauge, test_sheet
"""
import pathlib
import re

from .check import JOBS as PROFILES
from .check import run as _run
from .fix import fix_svg
from .gauge import slot_gauge, test_sheet
from .kerf import (gauge_slot_widths, hole_diameter, kerf_from_comb, kerf_from_gauge, kerf_from_hole, kerf_from_part,
                   kerf_from_square, slot_verdict, slot_width, tab_width)
from .model import load
from .refit import find_slots, refit_slots

__version__ = "0.1.12"

__all__ = ["PROFILES", "check_file", "is_slot_gauge", "fix_svg", "refit_slots", "find_slots", "slot_gauge", "test_sheet", "slot_width",
           "tab_width", "hole_diameter", "slot_verdict", "kerf_from_part", "kerf_from_hole", "kerf_from_comb",
           "kerf_from_gauge", "kerf_from_square", "gauge_slot_widths", "is_test_grid", "is_engrave_only", "load",
           "__version__"]


GAUGE_NAME = re.compile(r"^(slot|test|kerf)[-_ ]?gauge", re.I)
# the same words anywhere in the stem, as a word: packs number or prefix their files (13-slot-gauge-3mm, kit_slot_gauge)
GAUGE_WORD = re.compile(r"(^|[-_ ])(slot|test|kerf)[-_ ]?gauge(?=[-_ .]|\d|$)", re.I)
GAUGE_MARK = ("kerfkit slot gauge", "kerfkit test sheet")


def is_slot_gauge(path) -> bool:
    """A slot gauge or test sheet: named slot-gauge / test-gauge / kerf-gauge, or written by `kerfkit gauge` /
    `kerfkit testsheet` (their SVG carries a marker comment). The words also count inside a longer name
    (13-slot-gauge-3mm, kit_slot_gauge_3mm), since a re-saved SVG loses the marker and a DXF only has its name.
    Its slots differ on purpose, so it is checked as kerf-test."""
    p = pathlib.Path(path)
    if GAUGE_NAME.match(p.name) or GAUGE_WORD.search(p.stem):
        return True
    if p.suffix.lower() != ".svg":
        return False
    try:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            head = fh.read(4096)
    except OSError:
        return False
    return any(m in head for m in GAUGE_MARK)


GRID_NAME = re.compile(r"(^|[-_ ])(test|score)[-_ ]?grid([-_ .]|$)", re.I)
GRID_MARK = ("kerfkit test grid", "laser test grid: one colour per setting")


def is_test_grid(path) -> bool:
    """A power/speed test grid: a file named *test-grid* / *score-grid*, or an SVG carrying a test-grid marker comment.
    Its squares are drawn one colour per setting on purpose (each colour is a layer in the laser app), so the layers
    check reads those colours as settings instead of warning about them."""
    p = pathlib.Path(path)
    if GRID_NAME.search(p.stem):
        return True
    if p.suffix.lower() != ".svg":
        return False
    try:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            head = fh.read(4096)
    except OSError:
        return False
    return any(m in head for m in GRID_MARK)


# engrave-only by name: engrave / engraving / etch / raster / photo-test / score-only / mark-only as a word in the stem.
# A stem that also says "cut" (engrave-and-cut) is a cut file, so the cut lines stay required.
ENGRAVE_WORD = re.compile(r"(^|[-_ .])(engrav(e|ed|ing)?|etch(ed|ing)?|raster|photo[-_ ]?test|score[-_ ]?only|mark[-_ ]?only)"
                          r"(?=[-_ .]|\d|$)", re.I)
CUT_WORD = re.compile(r"(^|[-_ .])cut(s|ting)?(?=[-_ .]|\d|$)", re.I)
ENGRAVE_MARK = ("kerfkit engrave-only",)


def is_engrave_only(path) -> bool:
    """A file meant to be engraved or scored only, with nothing to cut out: its name says so (photo-test.svg,
    name-engrave.svg, lid_etch.dxf, fold-score-only.svg) or the SVG head carries the comment `kerfkit engrave-only`.
    The layers check then passes it without cut lines when it has something to engrave or score. Fills or raster
    images alone do not count: a cut file that lost its cut outline looks the same, and must still fail."""
    p = pathlib.Path(path)
    if ENGRAVE_WORD.search(p.stem) and not CUT_WORD.search(p.stem):
        return True
    if p.suffix.lower() != ".svg":
        return False
    try:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            head = fh.read(4096)
    except OSError:
        return False
    return any(m in head for m in ENGRAVE_MARK)


def check_file(path, auto_gauge=True, **params) -> dict:
    """Check a cut file (SVG or DXF). params: profile (generic, strict, box, ...), thickness_mm, kerf_mm, clearance_mm,
    min_bridge_mm, min_hole_mm, bed_mm=[w, h], expected_size_mm=[w, h], ... Returns a JSON-ready report.

    A slot gauge (see is_slot_gauge) is checked with the kerf-test profile whatever profile is given, so one profile
    can be passed for a whole kit that includes its gauge; auto_gauge=False checks it with the given profile."""
    if "profile" in params:
        params["job"] = params.pop("profile")
    asked = params.get("job") or "generic"
    params["job"] = asked
    auto = auto_gauge and asked != "kerf-test" and is_slot_gauge(path)
    if params.get("test_grid") is None and is_test_grid(path):
        params["test_grid"] = True
    if params.get("engrave_intent") is None and is_engrave_only(path):
        params["engrave_intent"] = True
    if auto:
        params["job"] = "kerf-test"
    rep = _run(load(path), params)
    rep["file"] = str(path)
    rep["profile"] = rep.pop("job")
    if auto:
        rep["profile_note"] = f"slot gauge: checked as kerf-test instead of {asked} (its slots differ on purpose)"
    return rep
