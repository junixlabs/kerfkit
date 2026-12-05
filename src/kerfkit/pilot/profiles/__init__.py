"""Machine profiles: what we know about a machine, where each fact comes from, and the run caps for it.

A profile never invents a controller setting. Facts carry a source URL; anything not yet read from a real machine is
None and the doctor says "not verified yet" instead of guessing.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class Caps:
    """Run limits enforced by the safety gate. Raising them is the machine owner's decision, made where the server is
    started (command-line flags), never through an MCP tool."""
    max_power_percent: float      # of $30 (S value that means 100 %)
    max_minutes: float            # estimated job time
    frame_freshness_minutes: float = 10.0   # a frame older than this does not count
    confirm_valid_seconds: float = 120.0    # a confirmation at the machine expires after this
    source: str = ""


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    laser_type: str                                   # "diode", "co2", "fiber", "unknown"
    work_area_mm: tuple[float, float] | None          # usable X x Y
    max_speed_mm_min: float | None
    wavelength_nm: float | None
    caps: Caps
    facts: dict = field(default_factory=dict)         # name -> {"value": ..., "source": url}
    expected_settings: dict = field(default_factory=dict)  # $n -> value, only values read from a real machine
    door_reports_in_status: bool | None = None        # does opening the lid show up as Door / Pn:D? None = unknown
    focus: str = ""                                   # how focus is set on this machine
    air_assist: str = ""                              # what we know about air assist
    usb_hint: str = ""
    known_issues: tuple = ()

    def as_dict(self) -> dict:
        return asdict(self)


from .falcon_a1 import FALCON_A1  # noqa: E402
from .generic import GENERIC  # noqa: E402

PROFILES: dict[str, Profile] = {p.id: p for p in (FALCON_A1, GENERIC)}
ALIASES = {"falcon-a1": FALCON_A1.id, "a1": FALCON_A1.id, "generic": GENERIC.id}


def get_profile(name: str | None) -> Profile:
    if not name:
        return GENERIC
    key = ALIASES.get(name.lower(), name.lower())
    if key not in PROFILES:
        raise KeyError(f"unknown profile {name!r}; known: {', '.join(sorted(PROFILES))}")
    return PROFILES[key]
