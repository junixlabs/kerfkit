#!/usr/bin/env python3
"""Fail when the plugin's skills or commands mention a kerfkit subcommand, an option or an MCP tool that the
installed kerfkit does not have. Run in CI after `pip install -e .`; the CLI's --help and the MCP server's
tools/list are the source of truth."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = sorted((ROOT / "skills").rglob("SKILL.md")) + sorted((ROOT / "commands").glob("*.md"))
# tools of the remote MocMakes Fit server (checked by that server's own freshness check, not here)
FIT_TOOLS = {"list_projects", "get_project", "get_files", "get_preview", "check_svg", "start_project", "check_build_status",
             "apply_edit", "build_project", "send_feedback", "get_feedback_status", "create_project", "generate_box", "add_part",
             "update_part", "remove_part", "add_joint", "remove_joint", "list_parts", "check_project", "export_project",
             "delete_project", "get_usage", "update_project_setup", "add_text"}


def run(*args, stdin=None):
    return subprocess.run(args, capture_output=True, text=True, input=stdin, timeout=60).stdout


def main():
    top = run("kerfkit", "--help")
    subs = set(re.findall(r"^\s{4}(\w[\w-]*)\s", top, re.M)) | set(re.findall(r"\{([\w,-]+)\}", top)[0].split(",") if "{" in top else [])
    opts = {s: set(re.findall(r"(--[a-z][a-z-]*)", run("kerfkit", s, "--help"))) for s in subs}
    out = run("kerfkit-mcp", stdin=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n")
    tools = set()
    for line in out.splitlines():
        try:
            tools |= {t["name"] for t in json.loads(line)["result"]["tools"]}
        except (ValueError, KeyError, TypeError):
            pass
    bad = []
    for doc in DOCS:
        text = doc.read_text()
        for m in re.finditer(r"\bkerfkit ([a-z][\w-]*)([^\n`]*)", text):
            sub, rest = m.group(1), m.group(2)
            if sub in ("check", "fix", "slot", "kerf", "refit", "gauge", "testsheet", "test-sheet") or sub in subs:
                if sub not in subs:
                    bad.append(f"{doc.relative_to(ROOT)}: `kerfkit {sub}` is not a subcommand")
                    continue
                for o in re.findall(r"(--[a-z][a-z-]*)", rest):
                    if o not in opts[sub] and o not in ("--help", "--version"):
                        bad.append(f"{doc.relative_to(ROOT)}: `kerfkit {sub} {o}` is not an option")
        for t in set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", text)):
            if t in tools or t in FIT_TOOLS:
                continue
            if re.match(r"(check|fix|make|slot|kerf|refit)_", t):
                bad.append(f"{doc.relative_to(ROOT)}: `{t}` looks like a tool but kerfkit-mcp does not list it")
    if not tools:
        bad.append("kerfkit-mcp listed no tools")
    for b in bad:
        print("FAIL", b)
    if not bad:
        print(f"OK: {len(DOCS)} docs match kerfkit ({len(subs)} subcommands, {len(tools)} MCP tools)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
