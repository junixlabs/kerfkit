"""Frontend entry point (Rayforge main process only): a "Setup Doctor" action in the Tools menu. Skeleton."""
from rayforge.core.hooks import hookimpl  # provided by Rayforge at runtime

ADDON_NAME = "kerfkit_setup_doctor"


@hookimpl
def register_actions(action_registry):
    from gi.repository import Gio
    from rayforge.ui_gtk.action_registry import MenuPlacement

    action = Gio.SimpleAction.new("kerfkit-setup-doctor", None)
    action.connect("activate", _on_activate)
    action_registry.register(
        action_name="kerfkit-setup-doctor",
        action=action,
        addon_name=ADDON_NAME,
        label="Setup Doctor",
        menu=MenuPlacement(menu_id="tools", priority=60),
    )


def _on_activate(action, param):
    # TODO: run backend.run_doctor_on_active_machine() off the UI thread, then show the report in an Adw dialog
    # (findings grouped fail / warn / todo, each with its next step).
    raise NotImplementedError("Setup Doctor UI is not implemented yet")
