# Blender Computer Use on Fedora

An MCP server that lets Claude (Claude Code, Claude Desktop) and Codex use Blender the way a
person does: look at screenshots, move and drag the mouse, scroll, press key combos and type.
It also has a `run_python` tool that runs code inside the same Blender with full `bpy` access,
so an assistant can build geometry with a script and then check and adjust it by hand.

It works on X11 sessions (developed on Fedora with XFCE). On a Wayland session, Blender is
started as an X11 client through XWayland.

## Modes

| `BCU_MODE` | Where Blender appears | Drawing | Notes |
|---|---|---|---|
| `desktop` (default) | A 1280 × 800 window centred on your own screen | GPU | You can watch and take over. The assistant moves your real mouse pointer, so leave the mouse alone while it works. |
| `virtual` | A hidden Xvfb screen | Software (slow) | Isolated; used by the tests. |

Other settings, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `BCU_PROFILE` | `user` in desktop, `factory` in virtual | `user` loads your add-ons, preferences and startup file. `factory` starts clean. |
| `BCU_THREADS` | `2` | Render threads (`blender -t`). Keeps the laptop cool. |
| `BCU_WINDOW` | `1280x800` / `1200x800` | Window size. |
| `BLENDER_BIN` | `~/.local/opt/blender-5.1.2-linux-x64/blender` | Blender executable. |

## Tools

| Tool | What it does |
|---|---|
| `start_blender(blend_file?)`, `stop_blender()` | Open (optionally on a file) or close Blender. |
| `screenshot(max_size=1280)` | See the window. Coordinates for every other tool refer to the latest screenshot, so a smaller `max_size` stays accurate and costs fewer tokens. |
| `zoom(x0, y0, x1, y1)` | Enlarged view of part of the latest screenshot. |
| `move_pointer`, `click(count, modifiers)` | Hover, click, double- or triple-click, with ctrl/shift/alt held. |
| `mouse_down`, `mouse_up`, `drag(path, button, modifiers)` | Hold buttons; smooth drags for gizmos, box select, sculpt strokes. Middle drag orbits, shift+middle pans. |
| `scroll(x, y, direction, amount)` | Mouse wheel (zoom the view, scroll lists). |
| `press_key("ctrl+shift+a")`, `hold_key`, `type_text` | Key combos, held keys and whole strings (numbers during G/R/S, names, paths). |
| `cursor_position`, `wait` | Where the pointer is; pause while Blender works. |
| `run_python(code)` | Run Python in this Blender. Names persist between calls; `print` output and a `result` variable come back. `with view3d_override(): bpy.ops...` gives operators a 3D viewport. |
| `open_blend(path)`, `save_blend(path?)` | Open or save a `.blend`. |

Each MCP connection controls its own Blender instance. Save before ending a session.

## Connect

Replace `/path/to/blender-computer-use` with where you cloned this repository.

Claude Code (also used by the Code tab of the Claude desktop app):

```bash
claude mcp add --scope user blender-computer-use -- /path/to/blender-computer-use/launch.sh
```

Claude Desktop: add to the `mcpServers` object in its configuration, then restart it.

```json
"blender_computer_use": {
  "command": "/path/to/blender-computer-use/launch.sh"
}
```

Codex: copy `.codex/config.example.toml` to `.codex/config.toml`, set the absolute path to
`launch.sh`, and open this folder as a project.
For the hidden mode, add `"env": {"BCU_MODE": "virtual"}` (JSON) or an `env` table (TOML).

## Setup and tests

Needs Python ≥ 3.11 and `uv`; virtual mode also needs Xvfb, xvfb-run and xauth.

```bash
uv sync --locked
uv run --locked python -m unittest discover -s tests -t . -v
```

The unit tests cover key parsing, coordinate scaling and the Python bridge. The end-to-end test
starts a real Blender on a hidden screen and checks, through `run_python`, that typed keys move
the cube, a middle drag orbits, scrolling zooms, and a saved file reopens. Screenshots land in
`work/`.

## How it works

- `bcu/display.py`: X11 through python-xlib: finds Blender's window by process id, captures its
  pixels and sends XTest mouse and key events. Characters missing from the keyboard layout are
  typed through a temporarily remapped spare keycode.
- `bcu/bridge.py`: loaded into Blender with `--python`; a timer serves a private Unix socket
  (mode 0600) and runs received code on Blender's main thread.
- `bcu/session.py`: the actions, timing and coordinate scaling. `server.py`: the MCP tools.
