#!/usr/bin/env bash
# Build dist/kerfkit-mcp-<version>.mcpb (uv server type: the host installs the dependencies from pyproject.toml).
set -euo pipefail
cd "$(dirname "$0")/.."
ver=$(python3 -c "import re;print(re.search(r'^version = \"(.+)\"', open('pyproject.toml').read(), re.M).group(1))")
b=$(mktemp -d)
cp mcpb/manifest.json "$b/"
sed 's/^  "svgpathtools>=1.6",$/  "svgpathtools>=1.6",\n  "ezdxf>=1.1",/' pyproject.toml > "$b/pyproject.toml"
cp README.md LICENSE "$b/"
cp assets/icon.png "$b/icon.png"
mkdir -p "$b/src" && cp -r src/kerfkit "$b/src/" && cp mcpb/server.py "$b/src/server.py"
find "$b" -name __pycache__ -prune -exec rm -rf {} +
mkdir -p dist
npx -y @anthropic-ai/mcpb validate "$b/manifest.json"
npx -y @anthropic-ai/mcpb pack "$b" "dist/kerfkit-mcp-$ver.mcpb"
rm -rf "$b"
sha256sum "dist/kerfkit-mcp-$ver.mcpb"
