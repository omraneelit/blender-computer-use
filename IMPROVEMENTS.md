# Improvements backlog

Planned work for Blender Computer Use, in priority order. Each item says why it matters, how
to build it, which files it touches, and what "done" means. Items 1 and 2 come first.

## Current state (2026-12-20)

- 18 MCP tools in `server.py`: start/stop, screenshot, zoom, move_pointer, click, mouse_down/up,
  drag, scroll, press_key, hold_key, type_text, cursor_position, wait, run_python, open_blend,
  save_blend.
- `bcu/display.py` (X11 + XTest via python-xlib), `bcu/session.py` (actions, timing, coordinate
  scaling), `bcu/bridge.py` (Unix-socket Python bridge loaded with `--python`, runs on a timer
  in Blender's main thread), `bcu/blender.py` (process, settings from `BCU_*` env), `bcu/frame.py`,
  `bcu/keys.py`.
- Desktop mode (real X11 screen, GPU, user profile) is the default; virtual mode (Xvfb) is used by
  `tests/test_blender.py`.
- 38 tests pass: `uv run --locked python -m unittest discover -s tests -t . -v`.
- Registered in Claude Code user config (`~/.claude.json` → `mcpServers.blender-computer-use`).
- Dev machine limits: 4 cores, 7 GB RAM, runs hot. One Blender at a time, `BCU_THREADS=2`.

Conventions: write tests first, keep files under ~400 lines, verify GUI effects through
`run_python` rather than pixel comparisons, run end-to-end tests in virtual mode so the real
mouse is never touched.

---

## 1. World-to-screen helpers (`project_point`, `viewport_info`)

**Why.** Clicking a vertex, an object or a gizmo handle by guessing from pixels is the biggest
source of misses. Blender can compute exactly where any world point lands on screen.

**Build.**
- New tool `viewport_info()` → for each 3D View area: its rectangle in latest-screenshot
  coordinates, view type (perspective/ortho, view axis), view distance, and whether quad view is on.
- New tool `project_point(x, y, z, area_index=0)` → screenshot pixel `(sx, sy)` or "not visible"
  (behind the camera or outside the region).
- New tool `screen_to_world(sx, sy, depth_from="cursor"|"surface")` → world coordinates under a
  screenshot pixel; `surface` uses `scene.ray_cast` on the view ray.
- Inside Blender use `bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, co)` and
  `region_2d_to_origin_3d` / `region_2d_to_vector_3d`.
- Convert region coordinates (origin bottom-left, window pixels) to screenshot coordinates:
  `window_y = window.height - (region.y + ry)`, `window_x = region.x + rx`, then
  `Frame.from_window`. Put this pure conversion in a new `bcu/viewport.py` so it can be
  unit-tested without Blender; the bpy part is a code string sent through the bridge.
- HiDPI: if `preferences.system.pixel_size != 1`, check region pixels still equal window pixels.

**Files.** `bcu/viewport.py` (new), `server.py`, `tests/test_viewport.py` (new),
`tests/test_blender.py`.

**Done when.**
- Unit tests cover the region→screenshot conversion including scaled screenshots (`max_size`
  smaller than the window) and the bottom-left origin flip.
- End-to-end: `project_point(0, 0, 0)` on the default scene, then `click` there selects the
  cube (checked with `run_python`: `bpy.context.active_object.name == "Cube"`); clicking an
  empty area away from it deselects.
- `screen_to_world` on the cube's projected centre with `surface` returns a point on its surface
  (within 0.05 of a face).

## 2. Stop when the user touches the mouse

**Why.** In desktop mode the server moves the real pointer. If the user grabs the mouse, the
server currently keeps going and fights them.

**Build.**
- In `Session`, remember the root pointer position after every action we cause
  (`self._expected_pointer`).
- Before each new action, read `X11.pointer()`. If it differs from the expected position by more
  than a few pixels, raise `UserTookOver` ("The user moved the mouse; stopped. Take a screenshot
  and ask before continuing.") and clear the expectation so the next action, after a screenshot,
  goes ahead.
- Also check between steps of long actions (`drag` interpolation, `type_text`, `scroll`
  repeats): abort mid-action, and release any held buttons/modifiers in `finally`.
- Only in desktop mode; virtual mode has no user.
- Optional setting `BCU_TAKEOVER=off` to disable.
- Keep the check in a small helper so `session.py` stays under ~300 lines; move the keyboard
  code into `bcu/typing.py` if needed.

**Files.** `bcu/session.py`, `server.py` (error text), `tests/test_session.py` (new, with a fake
`X11` object that records calls and lets the test move the "pointer").

**Done when.**
- Unit tests with the fake X11: an action proceeds when the pointer is where we left it; raises
  when it moved; a drag aborted midway sends a button release and modifier releases; after a
  screenshot the next action proceeds.
- Manual check on the desktop: start a long drag, nudge the mouse, the tool returns the
  take-over error and Blender has no stuck button.

## 3. Scene state with every screenshot

**Why.** Many mistakes come from not knowing the mode (Object vs Edit vs Sculpt), the active
tool, or that an operator failed.

**Build.** Before returning a screenshot, run one short bridge call that returns: mode, active
object, selected object names (cap at 10), active tool id, current frame, and the last report
message (`window_manager` reports or the status bar text if reachable). Add it to the
screenshot's text line. Make it skippable (`state=False`) and keep it fast (< 30 ms).

**Done when.** End-to-end test: after entering Edit Mode with Tab, the screenshot text says
`mode=EDIT_MESH`; after selecting the cube it lists `Cube`.

## 4. Optional screenshot after actions

**Why.** Every action is currently followed by a separate screenshot call: two round trips.

**Build.** Add `look: bool = False` and `max_size` to click, drag, scroll, press_key, type_text;
when true, wait the settle time and return `[text, Image]`. Update the frame like `screenshot`.

**Done when.** End-to-end: `press_key("shift+a", look=True)` returns an image; coordinates from
it work for the next click.

## 5. Undo checkpoints

**Why.** Booleans, remeshes and sculpt passes can wreck a model; quick rollback makes
experimenting safe.

**Build.** `checkpoint(name)` → `bpy.ops.ed.undo_push(message=name)` with a window override;
`undo(steps=1)` → `bpy.ops.ed.undo()` repeated. Also `list_undo()` from
`bpy.context.window_manager` if the undo history is reachable; otherwise keep our own list of
checkpoint names. Alternative for big steps: save a numbered `.blend` copy in a temp folder.

**Done when.** End-to-end: move cube, checkpoint, move again, `undo` → previous location.

## 6. Put the user's pointer back

**Why.** After each action in desktop mode the pointer is left wherever the action ended.

**Build.** Optional (`BCU_RESTORE_POINTER=1`): remember the pointer before an action and move it
back after. Must not fight item 2: update the expected position after restoring. Not for
`move_pointer` itself (hovering must stay so Blender sends keys to the right editor).

## 7. License

The repository is public with no license, so nobody may legally reuse it. Choose one (MIT is the
usual choice) and add `LICENSE` plus `license = "MIT"` in `pyproject.toml`.

## 8. CI on GitHub Actions

- Job 1: `uv sync --locked`, unit tests (`tests.test_keys`, `tests.test_frame`,
  `tests.test_bridge`, later `test_viewport`, `test_session`).
- Job 2 (optional, slower): install Xvfb/xauth, download Blender 5.1.x Linux tarball (cache it),
  run `tests.test_blender` in virtual mode with `BLENDER_BIN` set.

## 9. Measure coverage of the server process

`bcu/session.py`, `display.py`, `blender.py` show 0% because they run in the server subprocess.
Add a `.coveragerc` with `[run] parallel = true` and start the server with
`COVERAGE_PROCESS_START` (via a `sitecustomize.py` or `coverage run` in `launch.sh` when an env
var is set), then `coverage combine`. Target 80%.

## 10. Easy install

Add `[project.scripts] blender-computer-use = "bcu.cli:main"` (move `server.py`'s main into
`bcu/cli.py`, handle virtual mode by re-executing under `xvfb-run`), so users can run
`uvx --from git+https://github.com/omraneelit/blender-computer-use blender-computer-use`.

## Later

- **Native GNOME Wayland:** screenshots via `org.freedesktop.portal.Screenshot` (needs a one-time
  user approval) or the ScreenCast portal + PipeWire; input via `ydotool` (uinput, needs a udev
  rule). Only needed for apps that are not X11 clients; Blender already works through XWayland.
- **Several Blender windows:** list them (main, Preferences, render) and let tools target one by
  index instead of always the largest.
- **Sculpt pressure:** XTest cannot send pen pressure. A virtual tablet through
  `python-evdev`/uinput with `ABS_PRESSURE` would allow pressure-sensitive strokes.
- **Faster typing:** batch key events without per-character sync for long strings.
