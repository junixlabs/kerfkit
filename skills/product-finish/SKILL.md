---
name: product-finish
description: Walk a laser-cut product (a kit, a panel, a box, a file pack for sale) from design to a finished, sellable state with a 13-step checklist - brief and IP, file hygiene, kerf and slots, material and bed versions, settings sheet, test-cut pieces, assembly guide, README and licence, honest pictures, product page, checkout and download test, SEO, launch - and score where it stands. Use when someone asks whether a laser file product is ready to sell or publish, what is missing, or to audit a listing or a download zip.
---

# Product finish: from design to a product people can cut

A laser product is finished when a stranger can buy it, cut it on their machine and material, put it together and
get the result in the pictures, without writing to you. Walk the 13 steps in order, check each one with a tool where
a tool exists, and give a score. Read `checklist.md` in this folder for the pass criteria in full.

## How to run it

1. **Find the product's parts**: the brief or description, the zip or folder of cut files, the guide, the product
   page (URL or text), the checkout. Ask for what is missing; do not assume it exists.
2. **Go step by step** (F1 to F13 below). For each: what you checked, the evidence, and **pass / partial / fail /
   n/a**. Use the tools; where a person has to judge (IP, a real photo), say so and mark it "needs a person".
3. **Score** = passes + half the partials, over the steps that apply: `n/13`. List the fails first, each with the
   smallest fix and the tool that makes it. A fail on F1, F2, F5, F6, F8, F9 or F11 means "not ready to sell".
4. Do not fix files silently. Fixes to cut files go back to the design or generator; `kerfkit fix` writes a new
   file and you say what it changed.

## The steps and the tools

| # | Step | Check with |
|---|---|---|
| F1 | Brief and IP: subject, size, part count, material, bed, buyer, target search phrase; subject is public domain or original; no trademarks, characters, logos, likenesses or traced art | read the brief; ask where the art came from |
| F2 | File hygiene: mm units, separate cut / score / engrave colours or layers, closed cut paths, no double cuts, no slivers | `check_laser_file` / `kerfkit check` on every SVG and DXF; `fix_laser_svg` / `kerfkit fix` for what is safe to repair |
| F3 | Kerf and slots: slot = thickness - kerf + clearance, one stated value, a slot gauge in the pack | `slot_width` / `kerfkit slot`; `make_slot_gauge` / `kerfkit gauge`; `kerfkit check --profile kerf-test` on the gauge |
| F4 | Versions: at least two thicknesses or materials, or two bed sizes, ready to cut without editing | list the folders; `refit_slots` / `kerfkit refit` makes another thickness from closed slots |
| F5 | Settings sheet: starting power / speed / passes per laser class and material, every value with a source, wording "starting point, run the test grid" | the `laser-settings` skill and its sourced database; never invent a value |
| F6 | Test-cut pieces in the pack, true size, checked | `make_test_sheet` / `kerfkit testsheet`; kerfkit pilot `generate_test_grid` for a power x speed grid (beta) |
| F7 | Assembly guide: what is in the pack, what you need, test cut first, sheet maps with part numbers, steps (about one per 10 parts) | open the PDF; match part labels on the sheets to the guide |
| F8 | README and licence: finished size in mm and inches, part count, sheets, materials, colour legend, folders, slot value, help; a licence file that says what buyers may sell | read them; the part count must match the files |
| F9 | Pictures are honest: renders are called renders or "made from the cut files"; a photo is only a photo of a real cut; no claim of a test cut that did not happen | image alt text and captions |
| F10 | Product page: sizes in mm and inches, sheet sizes and the smallest bed, material and thickness, formats, what is in the zip, licence in plain words, refund or fix policy, FAQ, a "Settings to start" table | read the page |
| F11 | Checkout and download: the buy button reaches checkout, the delivered file is the current build, a test download opens | follow the link; compare file size or checksum with the build |
| F12 | Search: one target phrase in the title, heading, URL and description; Product and FAQ structured data; links to and from a guide; a video if one exists | page source |
| F13 | Launch: a pin or post, a short video, the post recorded, a date to read the numbers and a rule for when to stop | the shop's own log |

For products designed in MocMakes Fit, `check_project` covers collisions, loose parts and thin necks, and
`export_project` writes the cut files; then run F2 on the export like any other file.

## Rules

- Evidence or it did not happen: every pass names the file, the line or the tool result behind it.
- kerfkit checks geometry against cut rules; it is not a test cut. Say so once, and point to F6.
- Never invent settings, sizes, counts or reviews. Missing data is a fail or "needs a person", not a guess.
- Keep the person's originals; every fix goes to a new file.
