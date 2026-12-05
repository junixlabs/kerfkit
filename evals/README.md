# Plugin evals

Run with `claude plugin eval . --mocks off --allow-tools mcp__plugin_kerfkit_kerfkit__check_laser_file
mcp__plugin_kerfkit_kerfkit__fix_laser_svg --no-publish` (the kerfkit MCP server must be able to start, so `uvx`
must be on PATH).

| case | skill | what it checks |
|---|---|---|
| check-inline | kerfkit | checks an SVG with the MCP tool and names its real problems |
| fix-inline | kerfkit | repairs an SVG with the MCP tool |
| slot-width | kerfkit | slot = thickness - kerf |
| settings-falcon-ply | laser-settings | a sourced starting range, the mm/min vs mm/s trap, a test grid first |
| settings-diode-clear-acrylic | laser-settings | refuses to give diode settings for clear acrylic and says why |
| coach-kerf-square | test-cut-coach | kerf from the square test (0.24 mm) and the snug slot (2.86 mm) |
| coach-charred-grid | test-cut-coach | reads a charred grid: air assist first, one change at a time |
| settings-unit-trap | laser-settings | catches a mm/s value typed into a mm/min field |
| coach-not-firing | test-cut-coach | $32, $30 vs S-max, M3/M4 before touching power; no interlock bypass |
| coach-new-lot | test-cut-coach | the 3-square re-check for a new plywood lot |
| finish-audit | product-finish | finds the gaps in a file pack and its page |
| unrelated | none | an unrelated prompt loads no skill |

The skills-only cases need no MCP server: `claude plugin eval . --case 'settings-*' --no-publish` (and the same for
`coach-*`, `finish-*`).
