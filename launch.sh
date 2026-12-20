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
export BCU_MODE="${BCU_MODE:-desktop}"
if [[ "$BCU_MODE" == "desktop" ]]; then
  export DISPLAY="${DISPLAY:-:0}"
  if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
    # Run Blender as an X11 client so XTest input and capture reach it.
    unset WAYLAND_DISPLAY WAYLAND_SOCKET
  fi
  exec .venv/bin/python server.py
fi
unset WAYLAND_DISPLAY WAYLAND_SOCKET SESSION_MANAGER DISPLAY
# Fedora's xvfb-run combines stderr and stdout. Reserve stdout for MCP.
exec 3>&1
exec /usr/bin/xvfb-run -a -s "-screen 0 ${BCU_WINDOW:-1200x800}x24 -nolisten tcp" \
  /bin/bash -c 'exec .venv/bin/python server.py >&3 3>&-' >&2
