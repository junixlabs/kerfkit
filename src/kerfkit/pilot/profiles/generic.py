"""Generic GRBL 1.1 diode laser: nothing machine-specific is assumed."""
from __future__ import annotations

from . import Caps, Profile

GENERIC = Profile(
    id="generic-grbl-diode",
    name="Generic GRBL 1.1 diode laser",
    laser_type="diode",
    wavelength_nm=None,
    work_area_mm=None,
    max_speed_mm_min=None,
    caps=Caps(max_power_percent=60.0, max_minutes=10.0,
              source="MocMakes default for first sessions (not a manufacturer value)"),
    focus="Follow your machine's manual: most diode lasers use a fixed-height focus gauge or a sliding focus ring.",
    air_assist="If your machine has air assist, switch it on for cutting.",
)
