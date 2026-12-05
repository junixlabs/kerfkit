---
name: laser-settings
description: Pick starting power, speed, passes and air assist for a laser cutter or engraver from published, sourced settings (diode 5/10/20 W, CO2 40/60 W; plywood, basswood, MDF, cardstock, acrylic, leather, cork; cut, score, engrave), then plan a power x speed test grid and read its results. Use when someone asks what settings to use, why a cut does not go through, why the laser fires weak or not at all, how to convert mm/min and mm/s, how to run a material test that does not mislead, or why the same file burns differently on a new sheet.
---

# Laser settings: start from sources, finish with a test grid

There is no correct setting you can look up. Every machine, lens, focus, air assist and sheet differs, and two
sheets of the same plywood can need different power. What you can give is a **sourced starting range** and a
**test grid** that turns it into the person's own number in one short run.

`settings-db.json` next to this file holds published starting values, each with its source URL and a confidence
level (high = the maker's own table for that machine, medium = a sibling model or several users agreeing, low = one
post or a search snippet). `lookup.py` next to it filters the file:

```bash
python3 <this skill folder>/lookup.py --class diode-10w --material wood-ply --thickness 3 --operation cut
python3 <this skill folder>/lookup.py --model "Falcon A1" --material basswood --json
python3 <this skill folder>/lookup.py --list
```

If Python is not available, read `settings-db.json` directly and filter it yourself. `field-notes.md` has the real
cases behind every warning below (unit mix-ups, weak firing, misleading grids, lot drift), with links.

## Workflow

1. **Ask for what decides the answer** if it was not given. Do not guess any of these:
   - machine make and model, laser type (diode, CO2, fiber) and its **optical output** in watts (some diode
     listings quote input power; the module label or manual says which);
   - material, and thickness **measured with calipers** (a "3 mm" sheet is often a little thinner or thicker);
   - what they want: cut through, score a line, or engrave (and photo or text);
   - the laser software and its speed unit (**mm/min or mm/s**), and whether air assist is on.
2. **Look up** with `lookup.py` (or the JSON). Show the person:
   - rows for their exact model first, then the rest of the class;
   - for each value: the range, the source link and the confidence;
   - where the database has a gap, say "no published value" for that cell and go straight to a wider test grid.
   Never fill a gap with a number of your own, and never present one value as "the" setting.
3. **Convert units and sanity-check them** for their software: mm/s × 60 = mm/min. LightBurn defaults to mm/min for
   diode (GRBL) machines and mm/s for CO2. If their number is about 60 times off from the database range, the unit is
   wrong, not the laser ("I have to go 25 mm/min to cut 3.5 mm ply at 100%" is a unit or focus problem). A mm/s value
   typed into a mm/min field runs 60 times slower and can set the sheet on fire.
   **Fires weak or not at all** even at full power? Before any power change, go through field-notes section 2:
   laser mode `$32`, `$30` against the software's S-max, M3 vs M4, lid/interlock/cap, the speed unit, lens. With a
   GRBL machine, `kerfkit pilot explain` reads the `$` values (read-only); the person changes them, never you.
4. **Plan the test grid around the range.** Columns = power, rows = speed (for cuts: passes as a third choice).
   - With kerfkit pilot installed (`pip install "kerfkit[pilot]"`, beta), the MCP tool `generate_test_grid` or
     the `kerfkit pilot grid` command writes the grid as G-code and SVG. Arguments: powers in percent of the
     machine's `$30`, speeds in **mm/min**, `fill` mode for engraving, `outline` mode for cutting, passes, and
     optionally the sheet thickness to add kerfkit's slot gauge and kerf square. It writes files only; the person
     runs them from their own laser software.
   - Without pilot: LightBurn's Material Test (Laser Tools menu) or the maker's own test array does the same.
   - For joints, add `kerfkit testsheet` (or the MCP tool `make_test_sheet`): one cut gives the kerf and the slot
     width too.
   A grid that does not mislead:
   - start with 3 x 3 around the published range, refine with a second small grid; not 10 x 10 on the first try;
   - same sheet (or lot), focus, air assist and line interval as the real job;
   - cells about the size of the real features, or overscan on: tiny cells never reach the set speed;
   - check two cells' values in the software before running (one app resets every cell when a material preset is
     picked afterwards; a power cap silently limits all cells);
   - gentlest cells first, where they can be watched.
5. **Safety, every time:** the person stays at the machine for the whole run, air assist on for cuts, lid closed,
   a way to stop it in reach. A test grid on wood can catch fire. You never start the laser yourself.
6. **Read the results with them** (or hand over to the `test-cut-coach` skill for a full diagnosis):
   - Cut: press each cell gently. Pick the **fastest speed that drops out cleanly at the lowest power**, then take
     one row slower as a margin for batch-to-batch variation. Black, wide edges = too slow or no air; cut through
     only in places = focus, a warped sheet or glue pockets in plywood.
   - Score: the lightest cell that still shows a clear line and does not cut through.
   - Engrave: pick by contrast and depth; banding or a fuzzy edge points to line interval and focus, not power.
7. **Write it down** per material and per batch: machine, lens, material, thickness, power, speed and unit, passes,
   air, focus, date. Next time they start from their own row, not from the database.
8. **New sheet or new lot: the 3-square re-check.** Plywood, MDF and coatings change between lots ("same file, half
   dark, half pale"). Before a job on a new sheet, cut three 10 mm squares in a corner at the saved row: saved speed,
   one step faster, one step slower. Read them with the table in field-notes section 4 and record a new row if the
   sheet needs one. If a material keeps drifting slower month after month, check the machine (lens, focus, output),
   not the wood.

## Rules

- Every number you give comes from `settings-db.json` with its source, or from the person's own test. No other
  numbers.
- Always a range plus "starting point, run the test grid first". Never "use exactly X".
- Diode lasers do not cut clear or transparent acrylic; say so instead of suggesting settings. Fiber lasers are
  for metal marking, not for cutting wood, card or acrylic.
- PVC and vinyl release chlorine gas when lasered: refuse settings for them and say why.
- You never send commands to a laser or start a job. Machine connection, if any, is kerfkit pilot's read-only path.
