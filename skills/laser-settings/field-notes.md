# Field notes: where settings go wrong (real posts)

What laser owners report about settings, with the fix that worked when one was posted. Read this when a case does
not fit the happy path in SKILL.md. Links are to the original posts (December 2026 survey of public forums).

## 1. Speed unit: mm/min vs mm/s

- LightBurn's Control Units default to mm/s for CO2 and galvo and to **mm/min for diode (GRBL)** devices.
  LightBurn's own warning: mixing them up "can lead to reduction in power output ... or excessive power output — and
  even fire." https://docs.lightburnsoftware.com/2.1/Reference/DeviceSettings/DimensionsUnits/
- LightBurn 2.1 can relabel control units after an upgrade for people who design in inches (settings show as in/s).
  https://lightburnsoftware.com/blogs/news/psa-unit-settings-changes-in-lightburn-2-1
- "same thing have to go 25 mmpm to cut 3.5 mm plywood at 100% power" — fix suggested: verify the speed units and run a
  focus ramp test. https://forum.lightburnsoftware.com/t/anything-wrong-with-my-settings-low-power/191731
- "Is the speed in thousands mm per min?" (comment under a settings video): the question itself is the trap.
- Some published tables label a column mm/s while the numbers are mm/min (seen in a republished 10/20 W diode table);
  a few maker tables give no unit at all. Our database records the original text in `speed_original`.

Sanity check before any job: a cut speed for 3 mm plywood on a 5-20 W diode in the database is a few mm/s, i.e. a few
hundred mm/min. If the number in the software is 60 times off from that, the unit is wrong, not the laser.

## 2. The laser moves but fires weak or not at all (GRBL diode)

Check in this order; every item is read-only until the person decides to change it in their own software:
1. **Laser mode `$32`**: with `$32=0` (spindle mode) the machine stops at every power change and the beam is not
   switched off between moves, so you get burn lines between shapes and dark dots at corners. `$32=1` is laser mode.
   https://github.com/gnea/grbl/wiki/Grbl-v1.1-Laser-Mode
2. **Power scale `$30` vs the software's S-max**: the software scales power 0..S-max; if the controller's `$30` is
   1000 and the software sends to 255 (or the other way round), 100% in the software is a fraction of real power.
   They must match.
3. **M3 vs M4**: M4 (dynamic power) is what most laser software uses; one Falcon owner's laser followed the shape
   without firing until M4 was changed to M3, then the head firmware was reinstalled.
   https://forum.creality.com/t/falcon-design-space-not-firing-falcon-2-laser/50291
4. Lid, door or safety interlock open, key switch off, emergency stop latched, protective cap left on the module.
5. The speed unit (section 1): a job sent 60 times too fast looks like "weak".
6. Dirty lens or protective window; a module that has lost output over time (compare against the person's own
   saved row for the same material, see section 4).

`kerfkit pilot explain` prints every `$` setting in plain words and `kerfkit pilot doctor` checks `$32` and `$30`
(read-only; it prints the command, the person types it). Never write `$` settings for them.

## 3. Test grids that mislead

- **Cells too small to reach speed**: with no overscan, a short cell is mostly acceleration, so the grid looks
  better (or worse) than the real job at the same numbers. Use cells about the size of the real features, or turn
  overscan on. https://www.reddit.com/r/lasercutting/comments/1y8bkh1/
- **UI trap**: picking a material preset after generating the grid set every cell to the same values in one app.
  Check two cells' settings before running. https://www.reddit.com/r/xToolOfficial/comments/1yc758i/
- **A power cap** in the software ("power is capped at %1") silently limits every cell.
  https://www.reddit.com/r/xToolOfficial/comments/1y57r01/
- **It can catch fire, and stop may not stop**: "I am trying to generate a test grid for solid maple 3mm but seem to
  burning holes" — the pause did not stop the job; power had to be cut.
  https://forum.lightburnsoftware.com/t/material-test-generator-help/191791 . Stay at the machine, know where the
  power switch is, start with the gentlest cells.
- **Too many cells**: "I knew I did NOT want to manually punch-in 50+ grid settings ...or even 25" — start with 3 x 3
  around the published range, then refine. https://community.glowforge.com/t/quickie-calibration-test-grid-metal-cards/141694
- **Wrong stock**: "None of these test grids has turned out a usable setting." Run the grid on the same sheet (or the
  same lot) as the job, at the same focus and air assist. https://www.reddit.com/r/Laserengraving/comments/1tcdd4s/
- **Scanning offset artefacts** show up on every grid at high power/low speed: test scanning offset separately with
  wider line spacing. https://forum.lightburnsoftware.com/t/offset-burn-artifact-at-higher-power-lower-speed/188830

## 4. Drift: new lot, new sheet, older laser

- "Ply from a different lot can burn totally different ... Half came out dark, half came out pale. Same file."
  https://www.reddit.com/r/Laserengraving/comments/1yazkpn/ — fix that worked: run the grid on the actual
  production stock, build inventory from one lot.
- "keep a notebook of settings per sheet" https://www.reddit.com/r/lasercutting/comments/1y96a79/
- "The same parameters will work on one but not the other ... There is no clear direction anywhere on the actual
  correct parameters" (coated tumblers from different batches). https://www.reddit.com/r/xToolOfficial/comments/1ybiten/
- Sticky tar on every MDF cut: try MDF from another supplier. https://www.reddit.com/r/xToolOfficial/comments/1y64muq/
- "The suggested settings on their website do not work, and are not anywhere close to the ones their techs suggest."
  (comment under a settings video): published numbers are a start, not an answer.

**The 3-square re-check (about two minutes per new sheet or lot).** In a corner of the new sheet, cut three 10 mm
squares with the person's saved row for that material: one at the saved speed, one a step faster, one a step slower
(same power, passes, air, focus). Press each out.
- Saved and faster both drop out cleanly: the sheet cuts easier; keep the saved row (or move one step faster for
  less char).
- Only saved and slower drop out: as expected; keep the saved row.
- Only the slower one drops out: this sheet needs the slower row; write it down as a new row for this lot.
- None drop out: stop. Check focus, lens and air first, then run a full small grid on this sheet.
If the same material keeps needing the slower row month after month, it is the machine, not the wood: clean the
lens/window, re-check focus, and compare with the first rows in the notebook.
