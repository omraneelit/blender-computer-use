#!/usr/bin/env bash
# Start the Blender Computer Use MCP server.
#   BCU_MODE=desktop (default): Blender opens on your own X11 screen with the GPU.
#   BCU_MODE=virtual: Blender runs hidden on a private Xvfb screen (software rendering).
set -eu
cd -- "$(dirname -- "$0")"
if [[ ! -x .venv/bin/python ]]; then
  echo "Run 'uv sync --locked' in the Blender Computer Use project first." >&2
  exit 1
fi
exec .venv/bin/python -m bcu.cli
