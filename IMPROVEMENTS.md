# Improvements backlog

Planned work for Blender Computer Use, in priority order. Each item says why it matters, how
to build it, which files it touches, and what "done" means. Items 1 and 2 come first.

## Current state (2026-12-20)

- MCP tools in `bcu/server.py`: start/stop, screenshot, zoom, move_pointer, click, mouse_down/up,
  drag, scroll, press_key, hold_key, type_text, cursor_position, wait, run_python, open_blend,
  save_blend, viewport_info, project_point, screen_to_world, checkpoint, undo, list_undo.
- `bcu/display.py` (X11 + XTest via python-xlib), `bcu/session.py` (actions, timing, coordinate
  scaling), `bcu/bridge.py` (Unix-socket Python bridge loaded with `--python`, runs on a timer
  in Blender's main thread), `bcu/blender.py` (process, settings from `BCU_*` env), `bcu/frame.py`,
  `bcu/keys.py`.
- Desktop mode (real X11 screen, GPU, user profile) is the default; virtual mode (Xvfb) is used by
  `tests/test_blender.py`.
- Run tests with `uv run --locked python -m unittest discover -s tests -t . -v`.
- Registered in Claude Code user config (`~/.claude.json` → `mcpServers.blender-computer-use`).
- Dev machine limits: 4 cores, 7 GB RAM, runs hot. One Blender at a time, `BCU_THREADS=2`.

Conventions: write tests first, keep files under ~400 lines, verify GUI effects through
`run_python` rather than pixel comparisons, run end-to-end tests in virtual mode so the real
mouse is never touched.

---

## 1. World-to-screen helpers (`project_point`, `viewport_info`)

**Status.** Implemented and verified in Blender on Xvfb with scaled screenshots, quad view,
and increased UI scaling.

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

**Status.** Implemented. Unit tests and an isolated X11 run in desktop mode verified abort,
button and modifier release, and recovery after a screenshot. The physical mouse check is pending.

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

**Status.** Implemented and verified for Object Mode and Edit Mode on Xvfb. Idle bridge probes
took 4–6 ms. Software redraws can exceed 30 ms, so the screenshot still returns when the
one-second scene-state timeout expires. Recent Blender reports are visible in the image when
Blender displays them.

**Why.** Many mistakes come from not knowing the mode (Object vs Edit vs Sculpt), the active
tool, or that an operator failed.

**Build.** Before returning a screenshot, run one short bridge call that returns: mode, active
object, selected object names (cap at 10), active tool id, current frame, and the last report
message (`window_manager` reports or the status bar text if reachable). Add it to the
screenshot's text line. Make it skippable (`state=False`) and keep it fast (< 30 ms).

**Done when.** End-to-end test: after entering Edit Mode with Tab, the screenshot text says
`mode=EDIT_MESH`; after selecting the cube it lists `Cube`.

## 4. Optional screenshot after actions

**Status.** Implemented for all five actions. The Blender test uses a scaled screenshot from
`press_key` to target the next click, and verifies that clicking selects the cube.

**Why.** Every action is currently followed by a separate screenshot call: two round trips.

**Build.** Add `look: bool = False` and `max_size` to click, drag, scroll, press_key, type_text;
when true, wait the settle time and return `[text, Image]`. Update the frame like `screenshot`.

**Done when.** End-to-end: `press_key("shift+a", look=True)` returns an image; coordinates from
it work for the next click.

## 5. Undo checkpoints

**Status.** Implemented. In Blender, one-step and two-step undo returned the cube to its
checkpoint location. `list_undo` shows the recorded checkpoint names, which reset when
Blender opens a file. Blender manages the actual undo stack and can discard recorded steps.

**Why.** Booleans, remeshes and sculpt passes can wreck a model; quick rollback makes
experimenting safe.

**Build.** `checkpoint(name)` → `bpy.ops.ed.undo_push(message=name)` with a window override;
`undo(steps=1)` → `bpy.ops.ed.undo()` repeated. Also `list_undo()` from
`bpy.context.window_manager` if the undo history is reachable; otherwise keep our own list of
checkpoint names. Alternative for big steps: save a numbered `.blend` copy in a temp folder.

**Done when.** End-to-end: move cube, checkpoint, move again, `undo` → previous location.

## 6. Put the user's pointer back

**Status.** Implemented for click, drag, and scroll when `BCU_RESTORE_POINTER=1` in desktop
mode. Unit tests and a desktop-mode run on an isolated X11 display verified restoration,
yielding to external movement, and recovery after a screenshot.

**Why.** After each action in desktop mode the pointer is left wherever the action ended.

**Build.** Optional (`BCU_RESTORE_POINTER=1`): remember the pointer before an action and move it
back after. Must not fight item 2: update the expected position after restoring. Not for
`move_pointer` itself (hovering must stay so Blender sends keys to the right editor).

## 7. License

**Status.** Implemented with an MIT `LICENSE` and `license = "MIT"` in `pyproject.toml`.

## 8. CI on GitHub Actions

**Status.** The workflow runs unit tests on pushes and pull requests using `uv sync --locked`.
An optional manual job installs Xvfb, caches and verifies the Blender 5.1.2 archive, and runs
`tests.test_blender` in virtual mode with `BLENDER_BIN` set.

## 9. Measure coverage of the server process

**Status.** The CLI starts subprocess coverage when `COVERAGE_PROCESS_START` names the coverage
configuration. The README shows how to combine the test runner and MCP server data and check the
80% target.

## 10. Easy install

**Status.** The package exposes a `blender-computer-use` command for `uvx`. Both it and
`launch.sh` use the same CLI for desktop mode and virtual mode under `xvfb-run`.

## 11. Several Blender windows

**Status.** `list_windows` reports visible windows with their titles, sizes and stable session
indices. `select_window` directs screenshots and input to one window. Switching invalidates
the previous screenshot coordinates. If a selected window closes, choose another explicitly.

## 12. Faster typing

**Status.** Longer text sends up to eight mapped characters per X11 sync, with a mouse
takeover check before and after each batch. Return, Tab and characters that need a temporary
key mapping are sent individually. An Xvfb test entered the same 184-character sample in
1.59 seconds, down from 5.29 seconds.

## Later

- **Native GNOME Wayland:** screenshots via `org.freedesktop.portal.Screenshot` (needs a one-time
  user approval) or the ScreenCast portal + PipeWire; input via `ydotool` (uinput, needs a udev
  rule). Only needed for apps that are not X11 clients; Blender already works through XWayland.
- **Sculpt pressure:** XTest cannot send pen pressure. A virtual tablet through
  `python-evdev`/uinput with `ABS_PRESSURE` would allow pressure-sensitive strokes.
