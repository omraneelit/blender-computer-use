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
| `BCU_TAKEOVER` | enabled on desktop | Set to `off` to keep desktop input running when you move the mouse. |
| `BCU_RESTORE_POINTER` | off | Set to `1` to return the desktop pointer to its starting position after clicks, drags, and scrolling. |
| `BLENDER_BIN` | `~/.local/opt/blender-5.1.2-linux-x64/blender` | Blender executable. |

## Tools

| Tool | What it does |
|---|---|
| `start_blender(blend_file?)`, `stop_blender()` | Open (optionally on a file) or close Blender. |
| `list_windows()`, `select_window(index)` | List visible Blender windows and choose which receives screenshots and input. |
| `screenshot(max_size=1280, state=True)` | See the window with Blender's mode, active object, up to 10 selected objects, active 3D tool, and current frame. Set `state=False` for image and dimensions only. |
| `zoom(x0, y0, x1, y1)` | Enlarged view of part of the latest screenshot. |
| `viewport_info()` | Find 3D View areas and quad-view panes, with rectangles in screenshot pixels and their view orientation and distance. |
| `project_point(x, y, z, area_index=0)` | Map a world-space point to screenshot pixels for clicking. Use the area index from `viewport_info` if more than one editor shows a 3D View. |
| `screen_to_world(sx, sy, depth_from="cursor")` | Map a screenshot pixel to a point at the 3D cursor's depth, or pass `"surface"` to ray-cast against the scene. |
| `move_pointer`, `click(count, modifiers)` | Hover, click, double- or triple-click, with ctrl/shift/alt held. |
| `mouse_down`, `mouse_up`, `drag(path, button, modifiers)` | Hold buttons; smooth drags for gizmos, box select, sculpt strokes. Middle drag orbits, shift+middle pans. |
| `scroll(x, y, direction, amount)` | Mouse wheel (zoom the view, scroll lists). |
| `press_key("ctrl+shift+a")`, `hold_key`, `type_text` | Key combos, held keys and whole strings (numbers during G/R/S, names, paths). |
| `cursor_position`, `wait` | Where the pointer is; pause while Blender works. |
| `run_python(code)` | Run Python in this Blender. Names persist between calls; `print` output and a `result` variable come back. `with view3d_override(): bpy.ops...` gives operators a 3D viewport. |
| `open_blend(path)`, `save_blend(path?)` | Open or save a `.blend`. |
| `checkpoint(name)`, `undo(steps=1)`, `list_undo()` | Name a Blender undo step, undo recent actions, or see the names recorded for this file. Blender manages which steps are still available. |

Each MCP connection controls its own Blender instance. Save before ending a session.
Pass `look=True` to `click`, `drag`, `scroll`, `press_key`, or `type_text` to get a fresh
screenshot with the action result. Use `max_size` to size that image. Coordinate tools
use the most recent screenshot, including one returned by an action.
After changing windows with `select_window`, take a fresh screenshot before using coordinates.
If the selected window closes or is minimized, choose a visible one from `list_windows`.
When two Blender windows have the same dimensions, resize one before using screenshot scene state
or the 3D viewport coordinate tools.
In desktop mode, moving the mouse stops the next input or interrupts a gesture in progress.
Take a fresh screenshot and confirm with the user before resuming input.
When pointer restoration is enabled, use `move_pointer` to deliberately leave the pointer
over an editor for keyboard input.

## Connect

Run the server directly from GitHub with `uvx`. Set `BLENDER_BIN` if Blender needs a custom path.

```bash
uvx --from git+https://github.com/omraneelit/blender-computer-use blender-computer-use
```

To register it with Claude Code without cloning the repository:

```bash
claude mcp add --scope user blender-computer-use -- uvx \
  --from git+https://github.com/omraneelit/blender-computer-use blender-computer-use
```

For the checkout-based examples below, replace `/path/to/blender-computer-use` with the path
to your clone.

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
mkdir -p work
uv run --locked python -m unittest discover -s tests -t . -v
```

The unit tests cover key parsing, coordinate scaling and the Python bridge. The end-to-end test
starts a real Blender on a hidden screen and checks, through `run_python`, that typed keys move
the cube, a middle drag orbits, scrolling zooms, and a saved file reopens. Screenshots land in
`work/`.

GitHub Actions runs the unit tests on pushes and pull requests. To run the Blender test in
GitHub, open **Actions → CI → Run workflow** and enable **Run the Blender end-to-end test on Xvfb**.

To measure coverage across the test runner and the MCP server it starts, run from the checkout root:

```bash
mkdir -p work
COVERAGE_PROCESS_START="$PWD/.coveragerc" \
  uv run --locked coverage run -m unittest discover -s tests -t . -v
uv run --locked coverage combine
uv run --locked coverage report --fail-under=80
```

## How it works

- `bcu/display.py`: X11 through python-xlib: finds Blender's window by process id, captures its
  pixels and sends XTest mouse and key events. Characters missing from the keyboard layout are
  typed through a temporarily remapped spare keycode.
- `bcu/bridge.py`: loaded into Blender with `--python`; a timer serves a private Unix socket
  (mode 0600) and runs received code on Blender's main thread.
- `bcu/session.py` handles actions, timing and coordinate scaling.
- `bcu/server.py` defines the MCP tools. `bcu/cli.py` launches the server in desktop or virtual mode.

## License

This project is released under the [MIT License](LICENSE).
