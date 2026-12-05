# kerfkit pilot: machine setup (beta)

**Plug in your GRBL diode laser, find out what is wrong with its setup, and let an AI assistant help, without ever
letting it fire the laser on its own.**

New laser owners lose hours to the same few problems: the port will not open, laser mode is off, the power scale
does not match the software, the job comes out mirrored or in the wrong corner, the focus is off. Most of these can
be read straight from the controller. `kerfkit pilot` reads them, explains them in plain words and tells you the next
step.

First target machine: **Creality Falcon A1 10W** (GRBL 1.1 on an ESP32-S3). Any GRBL 1.1 diode laser should work in
read-only mode.

> Beta. Tested against a GRBL simulator; the first session on a real Falcon A1 is still to come. Machine profile
> values come from cited sources or from real machines, never from guesses.

## Safety model, first

1. **Read-only by default, enforced in code, not in a prompt.** An allowlist in
   [`pilot/safety/gate.py`](src/kerfkit/pilot/safety/gate.py) lets only `$$`, `$I`, `$#`, `$G`, `$N` and the
   real-time bytes `?` (status), `!` (feed hold) and reset reach the controller. Everything else (laser on, motion,
   homing, unlock, jogging, settings writes) is refused before a single byte is written, and the refusal is logged.
2. **Settings are never written.** When a setting is wrong, kerfkit prints the command and you type it in your laser
   software's console, after backing up `$$`.
3. **Stopping is always allowed. Starting never happens by itself.** Feed hold and reset pass in every mode.
4. **Every line sent and received is logged** to `~/.kerfkit/pilot/logs/`.
5. kerfkit is **not a safety function.** Your machine's enclosure, lid and door interlocks, key switch and emergency
   stop are. Never bypass them. Stay with the machine for the whole job; a camera feed does not count. An AI agent
   that also has full shell access on your computer can run any program, including its own serial code: the gate
   protects the paths kerfkit provides, not the whole computer.

## Install

```bash
pip install "kerfkit[pilot] @ git+https://github.com/junixlabs/kerfkit"
```

The `pilot` extra adds pyserial. Nothing in the default kerfkit install or the default `kerfkit-mcp` server talks to
a machine.

## Try it without a machine

```bash
kerfkit pilot read --port sim                          # built-in GRBL simulator
kerfkit pilot explain --port sim --profile falcon-a1   # every $ setting in plain language
```

## With your machine (read-only)

Close Falcon Design Space, LightBurn, LaserGRBL, Rayforge or any serial monitor first: only one program can hold the
port.

```bash
kerfkit pilot ports                                       # which port is the laser?
kerfkit pilot read --port /dev/ttyUSB0                    # or COM3 on Windows
kerfkit pilot explain --port /dev/ttyUSB0 --profile falcon-a1
kerfkit pilot explain --settings-file my-backup.txt       # explain a saved $$ dump, no machine needed
```

## Machine profiles

| profile | facts | `$` values |
|---|---|---|
| `falcon-a1` (Creality Falcon A1 10W) | 381 x 305 mm work area, 10 W 455 nm diode, 600 mm/s, manual focus, Class 1 enclosure: each with its source URL in [`profiles/falcon_a1.py`](src/kerfkit/pilot/profiles/falcon_a1.py) | empty until read from a real A1 |
| `generic` | none | none |

Have a `$$` dump from your machine? Open an issue with it: that is how profiles get real values.
