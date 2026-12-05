# Security policy

kerfkit reads files you give it and writes files where you tell it to. It makes no network calls and runs no code
from the files it reads.

## Supported versions

The latest release receives fixes.

## Reporting a vulnerability

Please report privately through GitHub: **Security > Report a vulnerability** on this repository
(https://github.com/junixlabs/kerfkit/security/advisories/new). Include a sample file if one triggers the problem.
You should get a first answer within 7 days. Please do not open a public issue for security problems.

Things we treat as security issues: a crafted SVG/DXF that makes kerfkit read or write files outside the paths given,
run code, or use memory/CPU far beyond the file's size; the MCP server acting on paths or tools it was not asked to.

## kerfkit pilot (machine control, opt-in)

`kerfkit pilot` talks to a laser machine when you install the `pilot` extra and point it at a port. We treat any way to
make it send something it should not as the most serious kind of report:

1. any byte other than the read-only allowlist (`$$ $I $# $G $N`, and `?`, `!`, reset) reaching the controller when
   no job path has been enabled by the owner;
2. any way for an MCP client to start a job, confirm one at the machine, or raise the power/time caps;
3. a job running without a fresh frame, without a confirmation for that exact job, or above the caps;
4. the watchdog failing to send feed hold and reset on a lost connection, an alarm or a door opening;
5. lines sent without being logged.

What it does not promise: kerfkit is not a safety function. The machine's enclosure, interlocks, key switch and
emergency stop are. An agent that also has full shell access can run any program, including its own serial code;
the gate protects the paths kerfkit provides, not the whole computer.

