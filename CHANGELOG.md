# Changelog

All notable changes to kerfkit. Versions follow [SemVer](https://semver.org/).

## Unreleased

## 0.1.12 - 2026-12-30

- An engrave-only file no longer fails `layers` with "No cut lines found" when it says what it is: `engrave`,
  `engraving`, `etch`, `raster`, `photo-test`, `score-only` or `mark-only` as a word in its name (with no `cut` beside
  it, so `engrave-and-cut.svg` still needs its cut lines), or the comment `kerfkit engrave-only` in the SVG head. Under
  `generic` and `strict` it then passes like `--profile engrave`, with the count of raster images, engrave paths and
  score lines and a note that a piece meant to be cut free has lost its outline (`metrics.engrave_only`,
  `metrics.images`). Found on a generated photo engraving test (16 raster swatches, no cut lines) that failed the gate.
- Shape alone never makes a file engrave-only: fills and raster images with no cut lines and nothing in the name still
  fail, because a cut file that lost its outline looks the same. The message now says so and names `--profile engrave`
  and the name words. A cut profile (`ornament`, `box`, ...) ignores the name, and a file with nothing to laser fails.
- `--profile engrave` also passes files that only hold raster images or score lines (it used to need a vector engrave
  path). `kerfkit.is_engrave_only(path)` is exported.

## 0.1.11 - 2026-12-23

- A slot gauge is recognised by `slot-gauge`, `test-gauge` or `kerf-gauge` as a word anywhere in its name (#29). Packs
  number or prefix their files (`13-slot-gauge-3mm.svg`, `kit_slot_gauge_3mm.dxf`), a re-saved SVG loses the
  `kerfkit gauge` marker comment, and a DXF only has its name, so these gauges used to be checked as `generic` and
  failed `slot-width`. Names that start with the words keep working; `--no-auto-gauge` is still the way out.
- A gauge for another sheet in the same run (a pack's 4, 6 or 6.35 mm gauge checked with `--thickness 3`) no longer
  fails "No slot-like cut-outs": when its notches form a ladder, `slot-width` warns and names the thickness to check it
  at (`metrics.ladder`). A `kerf-test` file with no slots at all still fails.
- `kerfkit gauge` and `kerfkit testsheet` refuse a `.dxf` output name (exit 2) instead of writing SVG text into it.
- Score test grids (#30): a file named `*score-grid*` is a test grid too, and in a test grid an open stroke in a setting
  colour (not the cut red) is a score or line cell, not a broken cut-out. `closed-paths` warns with
  `metrics.test_grid_open_strokes` instead of failing. Open lines in the cut colour still fail; `strict` still fails
  setting colours.

## 0.1.10 - 2026-12-22

- A power/speed test grid is recognised (a file named `*test-grid*`, or an SVG whose head carries the comment
  `kerfkit test grid`): its squares are drawn one colour per setting on purpose, each colour being its own layer in the
  laser app, so `layers` passes with "Test grid: N element(s) in M setting colour(s) …" and reports
  `test_grid_colours` instead of warning that elements in other colours were read by their colour. The same colours in
  any other file still warn; `strict` still fails them. `kerfkit.is_test_grid(path)` is exported.

## 0.1.9 - 2026-12-21

- A slot gauge is no longer tied to the `--kerf` given to `check` (#26). A gauge exists to measure a kerf you do not
  know yet, but `slot-width` used to accept only the five notches `kerfkit gauge` would draw for that exact kerf, so a
  gauge drawn for another kerf, or with another ladder (7 notches for k = 0.00 … 0.30 mm, a 0.1 mm step comb), failed
  2 of 5 or 2 of 7. Now, in `kerf-test`, notches that form an evenly spaced ladder (3 or more widths, step 0.02–0.2 mm)
  pass when the ladder covers `sheet − kerf + clearance` (or, with no kerf given, part of the 0–0.3 mm kerf range). The
  report carries `metrics.ladder` (`notches`, `from_mm`, `to_mm`, `step_mm`). An uneven ladder, or one that misses the
  notch for this sheet, still fails. `params.expected_slot_mm` still pins exact widths.

- CI: actions/checkout 7, actions/setup-python 7, actions/download-artifact 8 (#7, #8, #9).

## 0.1.8 - 2026-12-16

- New `popup-card` profile: an open cut whose two ends both sit on a score (fold) line is a pop-up hinge or step, so
  `closed-paths` passes and reports `fold_hinges`; an open cut that ends anywhere else still fails. In the other
  profiles the `closed-paths` failure says how many of the open cuts run fold to fold and suggests the profile (#23).
  Sample file: `examples/popup-card.svg`.
- A slot gauge is checked as `kerf-test` whatever `--profile` is given, so one profile can cover a whole kit with its
  gauge. A gauge is a file named `slot-gauge*`, `test-gauge*` or `kerf-gauge*`, or one written by `kerfkit gauge` /
  `kerfkit testsheet`; the report carries `profile_note`. `--no-auto-gauge` (API: `check_file(..., auto_gauge=False)`)
  checks it with the given profile (#24).
- `kerfkit.gauge_slot_widths(thickness, kerf=None, clearance=0)`: the slot widths a kerf-test file may be drawn at,
  the same scale `check` uses, for other tools that judge slot gauges.

## 0.1.7 - 2026-12-10

- `kerfkit fix` reads DXF (with the `dxf` extra) through the same loader as `check` and writes a clean mm SVG. DXF
  layer names are the style keys (`--map 'layer:0=engrave'`); a layer named or coloured as cut/score/engrave maps
  itself, and unrecognised layers are the cut unless a cut layer exists. It used to end in an XML ParseError (#11).
- The CLI prints one line and exits 2 for a missing `dxf` extra or an unreadable DXF, instead of a traceback (#11).
- `min-feature` names what failed and the narrowest failing width ("2 strip(s) narrower than 1.2 mm (narrowest
  0.73 mm)"), not the part's widest-looking neck (#14).
- `kerfkit pilot doctor`: ten more read-only checks for the problems owners report most: another program holding
  the port, GRBL older than 1.1, a limit switch stuck pressed, the homing corner and the origin it implies, leftover
  G54-G59/G92 offsets, inches/relative/beam-on parser state, startup lines (`$N`) that fire or move, software
  S-value max against `$30` (`--s-max`), top speed in mm/min and mm/s, and a G-code job read against the machine
  (`--job`: M3/M4, power above `$30`, feeds, travel). `--paste` prints a block for a forum post or ticket.
- `kerfkit pilot wizard`: seven read-only guided fixes (first-cut, no-response, alarm-homing, mirror-offset,
  not-firing, starting-settings, batch-drift). Steps that move or fire are the person's, in their own software.
  MCP: `list_wizards`, `run_wizard` (stateless); `run_doctor` takes `software_s_max` and `job_path`.
- The GRBL simulator reports offsets, units, distance mode and startup lines set by a test.

## 0.1.6 - 2026-12-09

- MCP tools: each of the seven tool descriptions now says what the tool returns, the units of every input and when to
  use it instead of its sibling tools; tools carry titles and read-only / write hints. Names and inputs are unchanged.
- MCP bundle has an icon; `glama.json` names the maintainers for the Glama listing.
- `fit-design` skill updated for MocMakes Fit MCP 0.6.0: hinge_pin and slide joints, shaft holes and exact_sizes,
  `update_project_setup`, `add_text`, `corner_r`, and what `export_project` writes (#19).
- `kerfkit fix` no longer turns a clean circle into an outline that `check` reports as self-intersecting. Rounding
  each half-circle arc's end points and radius separately could leave the radius slightly longer than half the chord,
  so the two arcs overlapped; the radius is now written so each arc is an exact half circle (#20).
- Three new skills. `laser-settings`: starting power, speed, passes and air assist from `settings-db.json`, published
  values with a source URL and confidence for every row (diode 5/10/20 W, CO2 40/60 W; plywood, basswood, MDF,
  cardstock, acrylic, leather, cork; cut, score, engrave), a `lookup.py` filter, and the test-grid workflow
  (kerfkit pilot `generate_test_grid`, `kerfkit testsheet`). `test-cut-coach`: reads a test cut from a description or
  caliper readings and changes one thing at a time. `product-finish`: a 13-step checklist from brief to launch with
  pass criteria. Plugin evals for all three.
- New opt-in `kerfkit pilot` (beta, `pip install "kerfkit[pilot]"`): read-only GRBL 1.1 core for diode lasers.
  Parses status / `$$` / `$I` / `$#` / `$G` / `$N`, explains alarms, errors and every `$` setting in plain words,
  USB serial transport, a GRBL simulator (`--port sim`), a safety gate that only lets the read-only allowlist reach
  the machine, and a JSON-lines log of every byte. Creality Falcon A1 10W profile with sourced facts only. The
  default `kerfkit-mcp` server is unchanged. See [PILOT.md](PILOT.md).
- `kerfkit pilot doctor`: port and driver, firmware, alarm, `$32`, `$30`/`$31`, homing and soft limits, work area
  against `$130`/`$131`, door reporting, then origin/framing, focus, air assist and first-job guidance.
- `kerfkit pilot grid`: power x speed test grid as G-code and SVG, with the slot gauge and kerf square.
- `kerfkit-pilot-mcp`: a separate, read-only MCP server (`list_ports`, `connect`, `status`, `read_settings`,
  `explain_settings`, `run_doctor`, `generate_test_grid`). Its tool reference in PILOT.md is generated from the
  server code and checked in CI.
- Gated job path (off by default): `frame_job` traces a job's outline with the laser off (`--enable-frame`);
  `run_job` exists only with `--enable-run` and refuses unless this exact file was framed recently, a person typed
  the one-time code shown on `kerfkit pilot console`, and power/time are within the caps. A watchdog sends feed hold
  and reset on lost status, lost connection, alarm or door; `stop` is always available; every line is logged.

## 0.1.5 - 2026-12-06

- `check --profile kerf-test --kerf K` now checks a slot gauge made by `kerfkit gauge` against the gauge's own five
  offsets around `thickness - K + clearance`, so a gauge drawn at a kerf that is not a multiple of 0.05 mm no longer
  fails its own check. Without `--kerf` the old ladder is unchanged; an explicit expected slot still wins. Fixes #10,
  thanks to @PandaHUN777 (#12).

## 0.1.4 - 2026-12-05

- New skill `fit-design`: design laser-cut parts yourself with the MocMakes Fit toolkit tools (`create_project`,
  `generate_box`, `add_part`, `add_joint`, `check_project`, `export_project`), with tested recipes (box, divider,
  facade on a base, round tower skeleton, layered papercut). Fit cuts the joints for your sheet and kerf; nothing on
  its side rewrites your design.
- `fit-projects` skill: reading projects; Jig's landmark tools are now a side path used only when asked.
- Documentation moved to [fit.thejunix.com/kerfkit](https://fit.thejunix.com/kerfkit); the GitHub Pages site now
  forwards there. The code, releases and issues stay in this repository.
- README starts with a pointer to the free browser checker for people who do not use a terminal.

## 0.1.3 - 2026-12-04

- Plugin: `/kerfkit:check <file>` checks an SVG or DXF before cutting; `/kerfkit:fix <file>` writes a repaired copy
  next to it (your original is kept) and says what changed and what is left.
- Plugin evals in `evals/` for `claude plugin eval` (check, fix, slot width, and an unrelated prompt the plugin must
  leave alone).
- MCP bundle: `kerfkit-mcp-0.1.3.mcpb` on the release page (one-click install in Claude Desktop and other MCPB hosts;
  the host installs the Python dependencies with uv). Listed in the Official MCP Registry as
  `io.github.junixlabs/kerfkit`.
- Package version aligned with the plugin (the Python package said 0.1.0 until now); the plugin's MCP server is
  pinned to this tag.

## 0.1.2

- Plugin: `/kerfkit:feedback` (prefilled GitHub issue link for kerfkit; nothing is sent automatically) and `/kerfkit:fit-feedback` (MocMakes Fit feedback through the `fit` server's `send_feedback`, sent only after you confirm). The fit-projects skill now covers feedback.

## 0.1.1

- Plugin: optional MocMakes Fit server (`fit`, remote, OAuth) in `.mcp.json`, the `fit-projects` skill and the `/kerfkit:fit-projects` and `/kerfkit:fit-build` commands. kerfkit's local tools are unchanged and need no account.

## [0.1.0] - 2026-12-04

First public release.

### Added
- `kerfkit check`: units, colour to layer mapping, live text, stray paths, zero-length and tiny segments, open paths
  (with slits and holding bridges told apart), loose fragments, self-intersections, double/overlapping cut lines,
  islands, overlapping parts, minimum feature/bridge width, minimum hole, bed fit, slot width against thickness and
  kerf, finger depth. Profiles for common jobs. SVG and DXF input. JSON output and exit codes for scripts.
- `kerfkit fix`: millimetre units, zero-length segments and stray nodes removed, colours mapped to cut/score/engrave
  (with overrides), fill-only shapes to cut outlines, double cuts merged, small gaps closed, optional kerf
  compensation.
- `kerfkit slot`, `kerfkit kerf`: slot, tab and dowel-hole widths; kerf from a square, part, hole, comb or slot gauge.
- `kerfkit refit`: redraw closed rectangular slots for a new thickness and kerf.
- `kerfkit gauge`, `kerfkit testsheet`: slot gauge with key, and a small test sheet with a kerf square.
- `kerfkit-mcp`: a dependency-free stdio MCP server with seven tools.
- Claude Code plugin and skill.

[0.1.0]: https://github.com/junixlabs/kerfkit/releases/tag/v0.1.0
