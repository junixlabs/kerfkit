# Contributing to kerfkit

Thanks for helping. The most useful contributions are:

1. **A file that kerfkit gets wrong** (a false fail, a missed problem, a bad fix). Open an issue with the file
   attached (remove anything private), the command you ran and what you expected.
2. **A fix with a test.** Every check and fix has a small test that builds its own SVG in a few lines; add one that
   fails before your change.

## Setup

```bash
git clone https://github.com/junixlabs/kerfkit && cd kerfkit
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

Tests run in a couple of seconds, on CPU, with no browser and no network. Please keep it that way.

## Ground rules

- Millimetres everywhere, origin top-left, y down.
- `fix` only changes what has one right answer (units, zero-length segments, exact double lines, unambiguous gaps).
  Anything that is a design decision belongs in `check` as a finding with a location.
- Messages say what the problem does to the cut and where it is, in plain words.
- New thresholds are parameters with a sensible default, not constants buried in code.
- Run `python docs/make_assets.py` if you change the example files or CLI output shown in the README.

## kerfkit pilot (machine control)

The pilot package moves real machines with real lasers, so:

- Anything that can make a controller move or fire goes through `pilot/safety/gate.py`, and every new path comes
  with a test showing it is refused when it should be. Tests use the GRBL simulator (`pilot/transport/fake.py`):
  no hardware, no network.
- Never add an MCP tool, argument or environment variable that confirms a job, unlocks run mode or raises the caps.
  Those belong to the person at the machine.
- Machine profile values need a source URL in a comment, or a `$$` dump from a real machine. No guessed numbers.
- Never write code or docs that bypass or disable a machine's interlock.
- The default `kerfkit-mcp` server stays file-only: machine tools live in the separate `kerfkit-pilot-mcp`.

## Pull requests

Small, focused PRs are easiest to review. CI (tests on Python 3.10 and 3.13, CodeQL) must pass. By contributing you
agree that your contribution is licensed under the MIT licence of this project.
