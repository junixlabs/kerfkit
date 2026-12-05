"""Backend entry point (loaded in Rayforge's main and worker processes). Skeleton.

Hook names and signatures follow https://github.com/barebaric/rayforge/blob/main/website/docs/developer/addon-hooks.md
"""
from rayforge.core.hooks import hookimpl  # provided by Rayforge at runtime

ADDON_NAME = "kerfkit_setup_doctor"
_context = None


@hookimpl
def rayforge_init(context):
    """Keep Rayforge's application context: the frontend needs it to reach the active machine connection."""
    global _context
    _context = context


@hookimpl
def on_unload():
    global _context
    _context = None


def run_doctor_on_active_machine(profile: str | None = None) -> dict:
    """Run kerfkit's read-only doctor over Rayforge's connection. Not wired yet (see README)."""
    from kerfkit.pilot.doctor import run_doctor
    from kerfkit.pilot.link import GrblLink

    from .transport import RayforgeTransport

    link = GrblLink(RayforgeTransport(_context))   # the read-only gate is GrblLink's default
    try:
        return run_doctor(profile=profile, link=link, ports=[])
    finally:
        link.close()
