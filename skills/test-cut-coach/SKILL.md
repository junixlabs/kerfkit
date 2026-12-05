---
name: test-cut-coach
description: Read the result of a laser test cut from a photo description or from caliper measurements, and say what to change next (power, speed, passes, focus, air assist, kerf, slot width). Use when someone has cut a test grid, a kerf square, a slot gauge or a first part and says it did not cut through, is charred, fits too tight or too loose, came out the wrong size, engraved unevenly, fires weak or not at all, or a known setting stopped working on a new sheet.
---

# Test-cut coach

A test cut answers one question at a time. Your job is to read it with the person, name the most likely cause, and
change **one thing** for the next test. kerfkit gives you the exact numbers for kerf and slots; for power and speed
the answer is always a cell of their own grid, never a number from memory.

## 1. Get the facts

Ask for what is missing (do not assume):
- what was cut: a power x speed grid, kerfkit's test sheet (slot gauge + kerf square), or a real part;
- machine, material and **measured** thickness, and the settings of each cell (power, speed and its unit, passes,
  air assist, focus);
- for fit: caliper readings in mm. For a photo, ask them to describe it cell by cell, or read the image if they
  shared one, and say what you can and cannot see.

## 2. Numbers first: kerf and slots

| They measured | Compute | Tool |
|---|---|---|
| the 20 mm square hole and the square that fell out | kerf = (hole - square) / 2 | `kerf_from_test` or `kerfkit kerf square HOLE SQUARE` |
| a part drawn at size D, measured M | kerf = D - M | `kerf_from_test` or `kerfkit kerf part D M` |
| a hole drawn at D, measured M | kerf = M - D | `kerf_from_test` or `kerfkit kerf hole D M` |
| which gauge notch holds the key snugly | the kerf printed on that notch | read the gauge |

Then the slot to draw = thickness - kerf + clearance (`slot_width` or `kerfkit slot`). Clearance: -0.05 press,
0 snug, +0.05 easy, +0.10 loose. To change an existing design: `refit_slots` or `kerfkit refit`. Show the arithmetic.

## 3. Read the cut

| What they see | Most likely cause | Change one thing |
|---|---|---|
| No cell cut through | wrong speed unit, power scale, or power too low for the speeds tried | check mm/min vs mm/s first; then `$30` vs the software's S-max and `$32` (laser-settings field notes §2); then a slower grid or one more pass |
| Laser moves, does not fire or barely marks | `$32` off, `$30` ≠ S-max, M3/M4 mode, interlock/lid/cap, unit | the order in laser-settings field notes §2; `kerfkit pilot explain` reads `$` values; the person changes them |
| Grid looked fine, real job does not cut | grid cells too small to reach speed (no overscan), different sheet or focus, a preset overwrote the cells | re-run 3 x 3 on the job's own sheet with real-size cells and overscan on; check two cells' values first |
| Saved setting worked last month, not on this sheet | new lot of plywood/MDF/coating | 3-square re-check (saved, one step faster, one slower); new row for this lot |
| Same material needs slower and slower settings over weeks | lens or window dirty, focus drift, module output dropping | clean optics, re-focus, compare with the first rows in their notebook |
| Cut through only in some areas of the same cell or sheet | focus height off, sheet warped, or plywood glue pockets | flatten and pin the sheet, re-focus at the material surface, test a different sheet; more power only last |
| Through, but edges black and wide, flare-ups | too slow or too many passes for that power, weak air assist | air assist on, the next faster row; more passes at higher speed instead of one slow pass |
| V-shaped or very wide kerf | focus not at the right height | redo focus (the machine's focus gauge or a focus test) before changing power |
| Engrave too light / too dark | power or speed | move one cell along the grid |
| Engrave banded or fuzzy | line interval and focus | finer interval or check focus; bidirectional scans that do not line up need the software's scanning offset |
| Part sizes all off by the same ratio (a 100 mm square measures 98 mm) | steps per mm or scale, not kerf | measure a large square; with a GRBL machine `kerfkit pilot explain` shows `$100`/`$101` |
| Mirrored or in the wrong corner | job origin vs machine home | `kerfkit pilot doctor` (read-only) and the software's origin setting |
| Joints too tight | slot narrower than the measured sheet + clearance | step 2 with their measured kerf; one gauge notch looser |
| Joints too loose | kerf larger than assumed, or thickness measured high | step 2; one notch tighter, or a smaller clearance |

## 4. Close the loop

- Say which cell or value to keep, and what the next test is (one change, the same material and sheet).
- When it works, have them note it: machine, lens, material, thickness, power, speed and unit, passes, air, focus,
  kerf, slot. That row is worth more than any table.
- If several causes fit, list the order to test them; do not change three things at once.
- Safety stays the same as for the first test: they stay with the machine, air on, nothing unattended. You never
  start the laser.
- If the published starting values were the problem, the `laser-settings` skill has them with sources.
