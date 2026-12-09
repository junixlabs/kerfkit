"""kerfkit: check, fix and fit laser cutting files.

    from kerfkit import check_file, fix_svg, refit_slots, slot_width, slot_gauge, test_sheet
"""
from .check import JOBS as PROFILES
from .check import run as _run
from .fix import fix_svg
from .gauge import slot_gauge, test_sheet
from .kerf import (hole_diameter, kerf_from_comb, kerf_from_gauge, kerf_from_hole, kerf_from_part, kerf_from_square,
                   slot_verdict, slot_width, tab_width)
from .model import load
from .refit import find_slots, refit_slots

__version__ = "0.1.6"

__all__ = ["PROFILES", "check_file", "fix_svg", "refit_slots", "find_slots", "slot_gauge", "test_sheet", "slot_width",
           "tab_width", "hole_diameter", "slot_verdict", "kerf_from_part", "kerf_from_hole", "kerf_from_comb",
           "kerf_from_gauge", "kerf_from_square", "load", "__version__"]


def check_file(path, **params) -> dict:
    """Check a cut file (SVG or DXF). params: profile (generic, strict, box, ...), thickness_mm, kerf_mm, clearance_mm,
    min_bridge_mm, min_hole_mm, bed_mm=[w, h], expected_size_mm=[w, h], ... Returns a JSON-ready report."""
    if "profile" in params:
        params["job"] = params.pop("profile")
    rep = _run(load(path), params)
    rep["file"] = str(path)
    rep["profile"] = rep.pop("job")
    return rep
