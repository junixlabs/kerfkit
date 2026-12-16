"""Kerf and slot arithmetic.

Conventions (all mm):
    thickness   the real sheet thickness, measured with calipers (plywood sold as "3 mm" is often 2.7-3.2)
    kerf        the width of material the beam removes (the full cut width, not half of it)
    clearance   extra play you want in a joint: 0 = press fit, 0.05-0.1 = slides in, negative = tighter

A slot is drawn on its centre line and the beam eats kerf/2 on each side, so a slot drawn w wide cuts w + kerf wide.
To cut a slot exactly (thickness + clearance) wide, draw it (thickness + clearance - kerf) wide.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

GAUGE_OFFSETS = (-0.10, -0.05, 0.0, 0.05, 0.10)

TIGHT = -0.03  # mm: a cut slot narrower than the sheet by more than this will not take the sheet
LOOSE = 0.15   # mm: a cut slot wider than the sheet by more than this is a loose joint


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def slot_width(thickness: float, kerf: float = 0.0, clearance: float = 0.0) -> float:
    """Width to DRAW a slot so it cuts (thickness + clearance) wide."""
    if thickness <= 0:
        raise ValueError("thickness must be > 0")
    if kerf < 0:
        raise ValueError("kerf must be >= 0")
    w = thickness + clearance - kerf
    if w <= 0:
        raise ValueError("kerf and clearance leave no slot")
    return _r(w)


def tab_width(width: float, kerf: float = 0.0) -> float:
    """Width to draw an outside feature (tab, part) so it cuts `width` wide: it grows by the kerf."""
    return _r(width + kerf)


def hole_diameter(diameter: float, kerf: float = 0.0, clearance: float = 0.0) -> float:
    """Diameter to draw a round hole so it cuts (diameter + clearance), e.g. for a dowel or a magnet."""
    return _r(diameter + clearance - kerf)


@dataclass
class Verdict:
    state: str          # tight / ok / loose
    drawn_mm: float
    cuts_at_mm: float
    thickness_mm: float
    play_mm: float      # cut width - thickness (negative = interference)
    message: str
    redraw_at_mm: float | None = None

    def as_dict(self):
        return asdict(self)


def slot_verdict(drawn: float, thickness: float, kerf: float = 0.0, clearance: float = 0.0) -> Verdict:
    """What happens if a slot drawn `drawn` wide is cut with this kerf in this sheet."""
    cut = drawn + kerf
    play = cut - thickness
    target = slot_width(thickness, kerf, clearance)
    if play < TIGHT:
        state, msg = "tight", f"Cuts at {cut:.2f} mm in a {thickness:.2f} mm sheet: {-play:.2f} mm too tight, the tab will not go in."
    elif play > LOOSE:
        state, msg = "loose", f"Cuts at {cut:.2f} mm in a {thickness:.2f} mm sheet: {play:.2f} mm of play, the joint will be loose."
    else:
        state, msg = "ok", f"Cuts at {cut:.2f} mm in a {thickness:.2f} mm sheet: {play:+.2f} mm, a usable fit."
    if state != "ok" or abs(target - drawn) > 0.02:
        msg += f" Draw it {target:.2f} mm wide for a {'press' if clearance <= 0 else f'{clearance:.2f} mm'} fit."
    return Verdict(state, _r(drawn), _r(cut), _r(thickness), _r(play), msg, target)


def kerf_from_part(drawn: float, measured: float) -> float:
    """Kerf from an outside part: a square drawn `drawn` wide comes out `measured` wide (smaller by one kerf)."""
    k = drawn - measured
    if k < 0:
        raise ValueError("the part measured bigger than drawn: check the measurement or the file's units")
    return _r(k)


def kerf_from_hole(drawn: float, measured: float) -> float:
    """Kerf from a hole: a hole drawn `drawn` wide comes out `measured` wide (bigger by one kerf)."""
    k = measured - drawn
    if k < 0:
        raise ValueError("the hole measured smaller than drawn: check the measurement or the file's units")
    return _r(k)


def kerf_from_comb(drawn_total: float, measured_total: float, cuts: int) -> float:
    """Kerf from a comb test: cut a strip of total length `drawn_total` into pieces with `cuts` cuts, push the pieces
    together and measure the row. Each cut removes one kerf, so the error is spread over many cuts."""
    if cuts < 1:
        raise ValueError("cuts must be >= 1")
    k = (drawn_total - measured_total) / cuts
    if k < 0:
        raise ValueError("the row measured longer than drawn")
    return _r(k)


def kerf_from_gauge(drawn_kerf: float, snug_offset: float) -> float:
    """Kerf to use, read from a slot gauge drawn for `drawn_kerf`: the notch drawn (t - drawn_kerf + offset) holds the
    key snugly, so the real kerf is drawn_kerf - offset."""
    return _r(max(0.0, drawn_kerf - snug_offset))


def gauge_rows(thickness: float, kerf: float, offsets=GAUGE_OFFSETS) -> list[dict]:
    """The notches of a slot gauge: what each is drawn at, and the kerf to set if it is the snug one."""
    return [{"offset_mm": _r(d), "drawn_mm": _r(thickness - kerf + d), "kerf_if_snug_mm": kerf_from_gauge(kerf, d)}
            for d in offsets]


KERF_STEPS = (0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3)  # a kerf strip without a stated kerf: one slot per kerf step


def gauge_slot_widths(thickness: float, kerf: float | None = None, clearance: float = 0.0) -> list[float]:
    """The slot widths a kerf-test file may be drawn at: the five notches of `kerfkit gauge` drawn for `kerf`
    (thickness - kerf + clearance + offset), or, with no kerf given, the kerf-step strip
    (thickness + clearance - step for steps 0 ... 0.3). The one scale every checker of slot gauges should read."""
    if kerf is not None:
        return sorted({_r(thickness - kerf + clearance + d) for d in GAUGE_OFFSETS})
    return sorted({_r(thickness + clearance - k) for k in KERF_STEPS})


def compensate_offset(kerf: float) -> float:
    """How far to offset closed cut outlines so parts come out at the drawn size: kerf/2 (outlines out, holes in)."""
    return _r(kerf / 2)


def kerf_from_square(hole: float, square: float) -> float:
    """Kerf from one cut: a square hole and the square that drops out of it. The hole is drawn size + kerf, the square
    drawn size - kerf, so kerf = (hole - square) / 2 whatever the drawn size."""
    k = (hole - square) / 2
    if k < 0:
        raise ValueError("the hole measured smaller than the square: swap the two numbers")
    return _r(k)
