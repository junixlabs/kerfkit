"""Frame program: trace a job's bounding box with the laser off, so a person can see where it will land.

The beam stays off: M5, and S0 on every move. When the owner started the server with --allow-frame-dot, a dim
positioning dot of at most 1 % of $30 may be used instead (some machines have no red pointer). Never on CO2.
"""
from __future__ import annotations

from .gcode import _num

MAX_DOT_PERCENT = 1.0


def frame_lines(extents, feed_mm_min: float, dot_s: float = 0.0) -> list[str]:
    if extents is None:
        raise ValueError("the job has no XY moves to frame")
    if feed_mm_min <= 0:
        raise ValueError("frame feed must be > 0")
    x0, y0, x1, y1 = extents
    s = _num(dot_s)
    lines = ["G21", "G90", "M5 S0", f"G0 X{_num(x0)} Y{_num(y0)}"]
    if dot_s > 0:
        lines.append(f"M4 S{s}")
    lines += [f"G1 X{_num(x1)} Y{_num(y0)} F{_num(feed_mm_min)} S{s}",
              f"G1 X{_num(x1)} Y{_num(y1)}",
              f"G1 X{_num(x0)} Y{_num(y1)}",
              f"G1 X{_num(x0)} Y{_num(y0)}",
              "M5 S0"]
    return lines
