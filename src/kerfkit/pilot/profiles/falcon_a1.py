"""Creality Falcon A1 10W.

Every value below carries its source. Controller `$` settings are deliberately empty: they are filled in only after
`$$` has been read from a real A1 (first supervised session planned for 12 December 2026), never guessed.
"""
from __future__ import annotations

from . import Caps, Profile

PRODUCT_PAGE = "https://www.creality.com/products/creality-falcon-a1-laser-engraver"
FAQ = "https://store.creality.com/uk/blogs/tutorial/creality-falcon-a1-faqs"
REVIEW = "https://www.creativebloq.com/creative-inspiration/digital-crafting/creality-a1-falcon-review"
RAYFORGE_685 = "https://github.com/barebaric/rayforge/issues/685"
RAYFORGE_619 = "https://github.com/barebaric/rayforge/issues/619"
RAYFORGE_631 = "https://github.com/barebaric/rayforge/pull/631"
RAYFORGE_648 = "https://github.com/barebaric/rayforge/issues/648"
CREALITY_FORUM = "https://forum.creality.com/t/falcon-a1-10w-creality-design-space/51546"

FALCON_A1 = Profile(
    id="creality-falcon-a1-10w",
    name="Creality Falcon A1 10W",
    # Diode, 10 W, 455 nm: product page (PRODUCT_PAGE).
    laser_type="diode",
    wavelength_nm=455,
    # Working area 381 x 305 mm: product page (PRODUCT_PAGE).
    work_area_mm=(381.0, 305.0),
    # "CoreXY 600 mm/s" maximum speed: product page (PRODUCT_PAGE). 600 mm/s = 36000 mm/min.
    max_speed_mm_min=600.0 * 60,
    caps=Caps(
        # NOT a Creality number. Conservative defaults chosen by MocMakes for first sessions with a new owner:
        # at most 60 % of $30 and a 10-minute job until the owner raises them where the server is started.
        max_power_percent=60.0,
        max_minutes=10.0,
        source="MocMakes default for first sessions (not a manufacturer value)",
    ),
    facts={
        "optical_power_w": {"value": 10, "source": PRODUCT_PAGE},
        "beam": {"value": "two diodes combined, spot 0.06 x 0.08 mm", "source": PRODUCT_PAGE},
        "laser_class": {"value": "Class 1 (FDA), fully enclosed", "source": PRODUCT_PAGE},
        # Seen in one user's log on rayforge issue #685; other units may run other firmware.
        "controller": {"value": "ESP32-S3", "source": RAYFORGE_685},
        "firmware_seen": {"value": "CV40-MASTER V1.0.6 (20250306)", "source": RAYFORGE_685},
        "grbl_version_seen": {"value": "Grbl 1.1f.20220810", "source": RAYFORGE_685},
        # USB for live control, TF card for offline jobs; no WiFi found on the A1 (the A1 Pro has it).
        "connections": {"value": "USB (live), TF card (offline); WiFi not found on the A1", "source": FAQ},
        "needs_computer": {"value": "a laptop on a USB cable is needed; the tablet app could not connect",
                           "source": REVIEW},
        "safety_hardware": {"value": "enclosure with lid interlock and front door with buzzer, key lock, emergency "
                                     "stop button, fume extraction with filter, MEMS tilt sensor; no flame sensor "
                                     "found on the A1 (the A1 Pro and A1C have one)", "source": FAQ},
        "camera": {"value": "pre-calibrated HD camera in the lid; owners report re-calibrating it to keep "
                            "alignment", "source": REVIEW},
    },
    expected_settings={},  # filled from a real `$$` read only
    # Unknown: whether opening the lid shows up in GRBL status as Door / Pn:D. To be checked on a real A1.
    door_reports_in_status=None,
    # Manual focus with the stepped focus block that ships with the machine; no autofocus on the A1 (the Pro has a
    # rangefinder): product page (PRODUCT_PAGE).
    focus="Manual: set the height with the stepped focus block that comes with the machine. The A1 has no "
          "autofocus.",
    air_assist="Not confirmed for the A1 in our sources. If your unit has air assist, switch it on for cutting.",
    usb_hint="USB cable to a computer. Close Falcon Design Space, LightBurn or any other laser app first: only one "
             "program can hold the port.",
    known_issues=(
        {"issue": "error:15 'travel exceeded' while jogging; two A1 variants may have inverted axes. Fixed in "
                  "Rayforge by PR 631 (coordinate space, park after homing).", "source": RAYFORGE_619,
         "fix_source": RAYFORGE_631},
        {"issue": "ALARM:3 then controller reboot as motion starts, on Linux; reproduced without Rayforge, so it is "
                  "machine firmware.", "source": RAYFORGE_685},
        {"issue": "Camera calibration did not save in Rayforge (explained and fixed).", "source": RAYFORGE_648},
        {"issue": "Falcon Design Space does not list the A1 10W (adding it by hand only offers the A1 Pro).",
         "source": CREALITY_FORUM},
    ),
)
