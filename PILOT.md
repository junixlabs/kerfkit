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
3. **Stopping is always allowed. Starting never happens by itself.** Feed hold and reset pass in every mode, and the
   `stop` tool exists in every mode.
4. **Running a job is off unless the owner turns it on** (`--enable-run` when starting the MCP server), and even
   then every job needs, for that exact file (by hash): a laser-off frame in the last few minutes, peak power and
   estimated time within the caps, and **a one-time code typed by a person on the machine-side console**. The MCP
   client has no tool or argument that can confirm, and never sees the code.
5. **A watchdog** polls the machine while anything moves and sends feed hold + reset on a lost connection, missing
   status, an alarm, or the lid/door opening.
6. **Every line sent and received is logged** to `~/.kerfkit/pilot/logs/`.
7. kerfkit is **not a safety function.** Your machine's enclosure, lid and door interlocks, key switch and emergency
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
kerfkit pilot doctor --port sim --profile falcon-a1    # built-in GRBL simulator
kerfkit pilot explain --port sim                       # every $ setting in plain language
```

## With your machine (read-only)

Close Falcon Design Space, LightBurn, LaserGRBL, Rayforge or any serial monitor first: only one program can hold the
port.

```bash
kerfkit pilot ports                                       # which port is the laser?
kerfkit pilot doctor --profile falcon-a1                  # picks the only USB serial port
kerfkit pilot doctor --port /dev/ttyUSB0 --profile falcon-a1   # or COM3 on Windows
kerfkit pilot explain --settings-file my-backup.txt       # explain a saved $$ dump, no machine needed
```

The doctor checks, in order: port and USB driver, firmware, alarm state, laser mode (`$32`), power scale
(`$30`/`$31`), homing and soft limits, work area against `$130`/`$131`, whether the lid shows up as a Door state,
then lists what only you can do at the machine: origin and framing, focus, air assist, first-job safety. It never
writes a setting.

It also looks for the problems owners report most often on forums:

| Check | What it reads | What it catches |
|---|---|---|
| `port_busy` | running programs on this computer | LightBurn, the maker's app or a serial monitor holding the port ("connected but not responding") |
| `grbl_version` | `$I`, banner | firmware older than GRBL 1.1: no laser mode, no dynamic power |
| `limit_pins` | `?` (Pn:) | a limit switch that reads as pressed while idle (alarm at start, homing fails) |
| `home_corner` | `$22`, `$23` | which corner homing goes to, and the origin to set in your software |
| `offsets` | `$#`, `$G` | leftover G54-G59 or G92 offsets that shift every job |
| `modal` | `$G` | inches, relative mode, or a beam left on (M3/M4 with S > 0) |
| `startup_blocks` | `$N` | startup lines that fire the beam or move the head at every reset |
| `s_max_match` | `$30` and `--s-max` | software S-value max not matching `$30`: the "weak laser" mismatch |
| `speed_units` | `$110`, `$111` | top speed in mm/min and mm/s, for the "very fast, no cut" unit mix-up |
| `job` | `--job FILE` (from disk) | M3 vs M4, power above `$30`, feeds above `$110`/`$111` or under 1 mm/s, travel outside the bed |

```bash
kerfkit pilot doctor --profile falcon-a1 --s-max 1000 --job my-job.gcode
kerfkit pilot doctor --paste        # a plain-text block (firmware, $$, $#, $G, $N, findings) for a forum post
```

## Wizards

Seven guided fixes for the problems new owners hit first. A wizard reads the machine (read-only, when you give a
port), asks a few questions, and says what the answers point to. The steps marked **you do** (home, frame with the
laser off, run a small test) happen in your own laser software: kerfkit has no way to move the head or fire the beam
from a wizard.

| Wizard | For |
|---|---|
| `first-cut` | a new machine, nothing cut yet: doctor, safety, home, focus, two-squares test, test grid, kerf |
| `no-response` | the software says connected (or cannot connect) and nothing happens |
| `alarm-homing` | ALARM at start, homing fails, stuck switches |
| `mirror-offset` | mirrored, rotated, shifted or wrong size (two 10 mm squares, 100 mm apart) |
| `not-firing` | no mark, weak marks, dark dots, or fast without cutting: `$32`, `$30` vs S-value max, M3/M4, mm/s vs mm/min |
| `starting-settings` | a 3 x 3 grid around a starting point you take from the maker's chart or the laser-settings skill |
| `batch-drift` | the same file worked before: settings changed (against a saved `$$`), new batch, or a weaker machine |

```bash
kerfkit pilot wizard                                   # list them
kerfkit pilot wizard not-firing --port sim             # asks on the terminal
kerfkit pilot wizard mirror-offset --answer result=shifted --no-input --json
```

There are no built-in power or speed numbers: `starting-settings` only brackets a value you bring, because the same
material from two batches can need different settings.

## Test grid

```bash
kerfkit pilot grid --powers 20,30,40,50 --speeds 1000,2000,3000 --s-max 1000 -o grid --kerf-sheet 3
```

Writes `grid.gcode`, `grid.svg` (columns = power % of `$30`, rows = speed mm/min, labelled) and `grid-kerf.svg`
(kerfkit's slot gauge and kerf square for 3 mm sheet). Nothing is sent to a machine. There is no universal starting
power or speed; the grid is how you find yours. Watch it the whole time: test grids can catch fire.

## Connect Claude Code

The machine tools are a separate MCP server, `kerfkit-pilot-mcp`, so the default `kerfkit-mcp` file checker never
touches a machine.

```bash
claude mcp add kerfkit-pilot -- uvx --from "kerfkit[pilot] @ git+https://github.com/junixlabs/kerfkit" kerfkit-pilot-mcp
```

or, after `pip install "kerfkit[pilot] @ git+https://github.com/junixlabs/kerfkit"`:

```bash
claude mcp add kerfkit-pilot -- kerfkit-pilot-mcp
```

Then ask: *"My laser is plugged in. Find it, run the doctor and tell me what to fix first."* The server starts
read-only. Any MCP client that runs stdio servers works the same way.

## Running a job (opt-in, person at the machine)

Only the machine owner can turn this on, when starting the server:

```bash
claude mcp add kerfkit-pilot -- kerfkit-pilot-mcp --enable-run            # caps: 60 % power, 10 min
claude mcp add kerfkit-pilot -- kerfkit-pilot-mcp --enable-run --max-power-percent 80 --max-minutes 20
```

The caps are the stricter of these flags and the machine profile. They are deliberately low defaults chosen for
first sessions, not manufacturer values. No MCP tool can change them.

The flow, for every job:

1. The assistant writes or picks a G-code file and calls `frame_job`: the head traces the job's outline with the
   laser **off**. Check that it lands where you expect.
2. The assistant calls `run_job`. The first call is refused and registers the job for confirmation.
3. **You**, in a terminal next to the machine, run `kerfkit pilot console`. It shows the job (file, size, peak power,
   estimated time, caps), a one-time code, and a short safety checklist. Type the code and answer the checklist.
4. The assistant calls `run_job` again within two minutes; the job starts. Stay with the machine. `Ctrl-C` in the
   console, the `stop` tool, or the machine's emergency stop halt it.

`run_job` refuses (and says why) when any of these is not true: a fresh frame of this exact file, your confirmation
of this exact file (used once), power and time within the caps, laser mode on (`$32=1`), M4 only (no M3), no `$`
commands or homing/offset moves in the file, the job fits `$130`/`$131`, GRBL 1.1, the machine Idle with the lid
closed, and the material is not PVC or vinyl.

Honest limits: this keeps an assistant that only has MCP access from starting a job by itself. An assistant that
also has full shell access on the same computer could run its own serial code; do not give one shell access to a
machine-connected computer unless you accept that. The machine's interlocks are the real safety function.

## MCP tools

<!-- pilot-tools:start (generated by scripts/gen_pilot_tool_docs.py) -->

Generated from the server code (kerfkit 0.1.10). Do not edit by hand.

| tool | available | what it does |
|---|---|---|
| `list_ports` | default (read-only) | List the serial ports this computer can see, with the USB chip behind each (CH340, CP210x, ESP32-S3 ...) and the driver it needs. |
| `connect` | default (read-only) | Open the laser's serial port and read its firmware, state and settings. |
| `status` | default (read-only) | Live machine state (Idle, Run, Hold, Alarm, Door ...), position, feed, power and input pins. |
| `read_settings` | default (read-only) | Read every $ setting ($$) and the firmware build info ($I) from the connected machine. |
| `explain_settings` | default (read-only) | Explain each GRBL $ setting in plain language and flag the ones that are wrong for a diode laser (laser mode off, soft limits without homing, work area different from the machine profile ...). |
| `run_doctor` | default (read-only) | Full read-only setup check, in the order a new owner needs it: port and USB driver, other programs holding the port, firmware and GRBL version, alarm state and stuck switches, laser mode ($32), power scale ($30/$31, and against the software's S-value max), homing corner, soft limits, leftover work offsets ($#), parser state ($G), startup lines ($N), top speed in mm/min and mm/s, work area against $130/$131, lid/door reporting, an optional G-code job, then the steps only a person can do (origin and framing, focus, air assist, first-job safety). |
| `list_wizards` | default (read-only) | List the guided wizards for common laser problems: first-cut, no-response, alarm-homing, mirror-offset, not-firing (weak laser, $30/$32, M3/M4, mm/s vs mm/min), starting-settings and batch-drift. |
| `run_wizard` | default (read-only) | Run one wizard: returns its ordered steps (read = kerfkit reads the machine; ask = a question for the person; do = something the PERSON does in their own laser software, such as homing or framing with the laser off; info), the next unanswered question, and a diagnosis from the answers so far plus the connected machine, if any. |
| `generate_test_grid` | default (read-only) | Write a power x speed test grid as G-code and SVG (columns = power % of $30, rows = speed mm/min, labelled), optionally with kerfkit's slot gauge and kerf square as a second SVG. |
| `stop` | default (read-only) | Stop the machine now: feed hold, then soft reset. |
| `frame_job` | --enable-frame | Trace the bounding box of a G-code job with the laser OFF (M5, S0 on every move) so the person can see where it will land. |
| `run_job` | --enable-run | Run a G-code job on the laser. |

### `list_ports`

Available: **default (read-only)**.

List the serial ports this computer can see, with the USB chip behind each (CH340, CP210x, ESP32-S3 ...) and the driver it needs. Use this first to find the laser. Read-only; touches no port.

### `connect`

Available: **default (read-only)**.

Open the laser's serial port and read its firmware, state and settings. Read-only: the safety gate lets only $$, $I, $#, $G, $N and status queries through. Only one program can hold a port, so ask the person to close Falcon Design Space, LightBurn or other laser software first. Port 'sim' is a built-in simulator.

| argument | type | required | description |
|---|---|---|---|
| `port` | string | yes | Serial port (e.g. /dev/ttyUSB0, COM3) or 'sim'. |
| `profile` | string |  | Machine profile: creality-falcon-a1-10w, generic-grbl-diode (aliases: falcon-a1, generic). Default generic. |
| `baud` | integer |  | Baud rate; GRBL default is 115200. |

### `status`

Available: **default (read-only)**.

Live machine state (Idle, Run, Hold, Alarm, Door ...), position, feed, power and input pins. In Alarm, explains the alarm code and the next step.

### `read_settings`

Available: **default (read-only)**.

Read every $ setting ($$) and the firmware build info ($I) from the connected machine. Read-only.

### `explain_settings`

Available: **default (read-only)**.

Explain each GRBL $ setting in plain language and flag the ones that are wrong for a diode laser (laser mode off, soft limits without homing, work area different from the machine profile ...). Reads the connected machine, or explains a pasted $$ dump. Never changes a setting: suggested fixes are commands for the person to type.

| argument | type | required | description |
|---|---|---|---|
| `settings_text` | string |  | A pasted $$ dump (one $n=value per line). If omitted, reads the connected machine. |
| `profile` | string |  | Machine profile: creality-falcon-a1-10w, generic-grbl-diode (aliases: falcon-a1, generic). Default generic. |
| `only` | array of string |  | Only these settings, e.g. ["$32", "$30"]. |

### `run_doctor`

Available: **default (read-only)**.

Full read-only setup check, in the order a new owner needs it: port and USB driver, other programs holding the port, firmware and GRBL version, alarm state and stuck switches, laser mode ($32), power scale ($30/$31, and against the software's S-value max), homing corner, soft limits, leftover work offsets ($#), parser state ($G), startup lines ($N), top speed in mm/min and mm/s, work area against $130/$131, lid/door reporting, an optional G-code job, then the steps only a person can do (origin and framing, focus, air assist, first-job safety). Each finding says what to do next.

| argument | type | required | description |
|---|---|---|---|
| `port` | string |  | Port to check. If omitted, uses the open connection, or the only USB serial port. |
| `profile` | string |  | Machine profile: creality-falcon-a1-10w, generic-grbl-diode (aliases: falcon-a1, generic). Default generic. |
| `software_s_max` | number |  | The S-value max set in the person's laser software; compared with $30 (a mismatch is a common cause of a weak laser). |
| `job_path` | string |  | A G-code file to read against this machine: M3 vs M4, power above $30, feed rates against $110/$111 (mm/s vs mm/min mix-ups), travel against $130/$131. Read only. |

### `list_wizards`

Available: **default (read-only)**.

List the guided wizards for common laser problems: first-cut, no-response, alarm-homing, mirror-offset, not-firing (weak laser, $30/$32, M3/M4, mm/s vs mm/min), starting-settings and batch-drift. Each lists its questions. Read-only.

### `run_wizard`

Available: **default (read-only)**.

Run one wizard: returns its ordered steps (read = kerfkit reads the machine; ask = a question for the person; do = something the PERSON does in their own laser software, such as homing or framing with the laser off; info), the next unanswered question, and a diagnosis from the answers so far plus the connected machine, if any. Stateless: pass every answer each time. Read-only: it never moves the head or fires the beam, and you must not claim it did a 'do' step.

| argument | type | required | description |
|---|---|---|---|
| `name` | string | yes | Wizard id from list_wizards. |
| `answers` | object |  | Answers so far, question id -> value (a choice key from the step's options, a number, or text). 'skip' skips an optional question. |

### `generate_test_grid`

Available: **default (read-only)**.

Write a power x speed test grid as G-code and SVG (columns = power % of $30, rows = speed mm/min, labelled), optionally with kerfkit's slot gauge and kerf square as a second SVG. Writes files only; sends nothing to the machine. Choose powers and speeds with the person; there is no universal starting value.

| argument | type | required | description |
|---|---|---|---|
| `powers_percent` | array of number | yes | Column powers, percent of $30, each in (0, 100]. |
| `speeds_mm_min` | array of number | yes | Row speeds in mm/min (not mm/s). |
| `s_max` | number |  | The machine's $30. Read from the connected machine if omitted. |
| `mode` | string |  | fill (scan lines, for engraving) or outline (for cutting). |
| `cell_mm` | number |  | Cell size, default 10. |
| `gap_mm` | number |  | Gap between cells, default 3. |
| `line_interval_mm` | number |  | Scan line spacing for fill mode, default 0.2. |
| `passes` | integer |  | Passes per cell, default 1. |
| `origin_mm` | array of number |  | Lower-left corner [x, y] in work coordinates, default [0, 0]. |
| `kerf_sheet_thickness_mm` | number |  | Also write kerfkit's slot gauge + kerf square for this sheet thickness. |
| `output_dir` | string |  | Directory for the files (default: the server's working directory). |
| `output_basename` | string |  | File name without extension, default test-grid. |

### `stop`

Available: **default (read-only)**. Moves the machine or controls a job.

Stop the machine now: feed hold, then soft reset. Always available, in every mode, and always safe to call. Use it the moment anything looks wrong.

### `frame_job`

Available: **--enable-frame**. Moves the machine or controls a job.

Trace the bounding box of a G-code job with the laser OFF (M5, S0 on every move) so the person can see where it will land. Refuses unless the machine is Idle with the lid closed and the box fits $130/$131. A framed job hash stays valid for a few minutes; run_job needs it.

| argument | type | required | description |
|---|---|---|---|
| `path` | string | yes | Path to the .gcode / .nc file. |
| `dot_percent` | number |  | Dim positioning dot in percent of $30, at most 1. Only if the owner started the server with --allow-frame-dot; default 0 (laser off). |
| `feed_mm_min` | number |  | Framing speed in mm/min (default set at server start). |

### `run_job`

Available: **--enable-run**. Moves the machine or controls a job.

Run a G-code job on the laser. Only exists when the owner started the server with --enable-run. Refuses unless: this exact file was framed recently, a person confirmed this exact job on the machine-side console (`kerfkit pilot console`, one-time code shown only there), peak power and estimated time are within the caps, laser mode is on, M4 only, it fits the machine, and the machine is Idle with the lid closed. The first call registers the job for confirmation and is refused; call again after the person confirms. You cannot confirm on their behalf.

| argument | type | required | description |
|---|---|---|---|
| `path` | string | yes | Path to the .gcode / .nc file (the same one you framed). |
| `material` | string |  | What is being cut or engraved, e.g. '3 mm birch plywood'. PVC/vinyl are refused. |

<!-- pilot-tools:end -->

## Machine profiles

| profile | facts | `$` values |
|---|---|---|
| `falcon-a1` (Creality Falcon A1 10W) | 381 x 305 mm work area, 10 W 455 nm diode, 600 mm/s, manual focus, Class 1 enclosure: each with its source URL in [`profiles/falcon_a1.py`](src/kerfkit/pilot/profiles/falcon_a1.py) | empty until read from a real A1 |
| `generic` | none | none |

Have a `$$` dump from your machine? Open an issue with it: that is how profiles get real values.
