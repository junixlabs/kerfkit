# Product-finish checklist: pass criteria

Score each step pass / partial / fail / n/a. "Blocks" = a fail means the product is not ready to sell.

## F1 Brief and IP (blocks)
- Pass: a written brief with subject, finished size, part budget, material and thickness, bed, buyer and one target
  search phrase; the art is original or public domain, with its source written down; no trademarks, characters,
  logos, likenesses, or tracing of someone else's work, even "for style".
- Partial: brief exists but the art source or target phrase is missing.

## F2 File hygiene (blocks)
- Pass: every SVG and DXF passes `kerfkit check` with 0 fails; units mm at 1:1; cut, score and engrave separated by
  colour or layer; part labels on their own layer that can be switched off.
- Partial: warnings only, each explained in the README.

## F3 Kerf and slots (slotted designs)
- Pass: one slot value per set, drawn as thickness - kerf + clearance and stated in the README; a slot gauge in the
  pack that passes `kerfkit check --profile kerf-test`.
- n/a: designs without joints (panels, flat ornaments).

## F4 Versions
- Pass: at least two variants ready to cut: thickness or material (for example 3 mm and 4 mm ply, or card, 1.5 mm and
  3 mm for papercuts), or bed size (for example 300 x 200 and 400 x 300 mm). The README says which exist.
- Partial: one variant plus a written offer to make another.

## F5 Settings sheet (blocks)
- Pass: a PDF or table in the pack with starting power, speed (mm/s and mm/min), passes and air assist for each laser
  class it supports (for example diode 5, 10, 20 W and CO2 40, 60 W) and each material, for cut, score and engrave
  as used; every value is a range with its source; gaps say "no published value, run the test grid"; the sheet says
  these are starting points and explains the test grid.
- Fail: no settings, or values without sources.

## F6 Test-cut pieces (blocks)
- Pass: a test folder with the design's own joint or finest detail at true size, in every format shipped, checked
  like the main files; the README says to cut it first.

## F7 Assembly guide
- Pass (kits): a PDF with contents, tools, the test cut, sheet maps with part numbers, and steps (about one per ten
  parts) whose part numbers match the labels on the sheets.
- Pass (panels): one page on cutting order, hanging, framing or backlighting.

## F8 README and licence (blocks)
- Pass: finished size in mm and inches, part count equal to the files, sheets and bed, materials, colour legend,
  folders, slot value, light (if any), how to get help; a licence file in plain words.

## F9 Honest pictures (blocks)
- Pass: renders are described as renders or "made from the cut files" in alt text or captions; photos only of real
  cuts; no sentence implies a physical test that has not happened.

## F10 Product page
- Pass: sizes in mm and inches; every sheet size and the smallest bed; material and thickness; formats; what is in the
  zip; licence summary; refund or fix policy; FAQ; a "Settings to start" table (at least one diode and one CO2 row)
  linking to the full sheet and the test grid.

## F11 Checkout and download (blocks)
- Pass: the buy link opens checkout; the file delivered is the current build (same size or checksum); a test
  download opens and unzips.

## F12 Search
- Pass: the target phrase in the title, the main heading, the URL and the description; Product structured data with
  the price; FAQ structured data; at least two internal links to or from guides or collections; a video embed when a
  video exists.
- Partial: target phrase present, structured data or links missing.

## F13 Launch
- Pass: within a week, at least one pin or social post and one short video planned or posted; the post recorded; a
  review date and a stop rule written down (for example: no checkout in 21 days, try one price change, then stop).
