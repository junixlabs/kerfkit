# kerfkit Setup Doctor for Rayforge (skeleton)

A [Rayforge](https://github.com/barebaric/rayforge) add-on that runs `kerfkit pilot`'s read-only setup doctor
inside Rayforge: a "Setup Doctor" entry in the Tools menu reads the connected GRBL machine through the connection
Rayforge already holds, then shows each finding (laser mode, power scale, homing, work area, alarms) with the next
step in plain words.

**Status: skeleton. It does not run yet.** What is missing:

1. `transport.RayforgeTransport`: send the read-only queries (`$$`, `$I`, `?`) through Rayforge's driver instead of
   opening the serial port a second time (only one program can hold a port). The kerfkit safety gate stays in
   front of it, so the add-on can only ever send the read-only allowlist.
2. A GTK dialog for the report (the frontend action currently only has the hook wiring).
3. Packaging kerfkit as a dependency the way Rayforge add-ons install them.

Design rules:

- Read-only. The add-on never sends motion, laser or settings commands; changes are shown as commands for the person
  to type, or as Rayforge settings to change. Framing and running jobs stay with Rayforge's own buttons.
- No AI calls of its own. If it later explains findings with Rayforge's AI provider, that stays optional.
- Proposed to the Rayforge maintainers in a Discussion before any change to Rayforge itself.

Hooks used (from Rayforge's add-on docs): `rayforge_init`, `on_unload` (backend), `register_actions` (frontend).
