"""MCP server: see and operate a real Blender window, and run Python inside it."""
import json
import time
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP, Image
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from bcu import scene_state, viewport
from bcu.blender import Settings, validate_blend_path
from bcu.session import Session

Coord = Annotated[int, Field(ge=0, le=8000)]
Button = Literal["left", "middle", "right"]
Modifier = Literal["ctrl", "shift", "alt", "super"]
Modifiers = Annotated[list[Modifier], Field(max_length=4)] | None
MaxSize = Annotated[int, Field(ge=200, le=1920)]
WorldCoord = Annotated[float, Field(allow_inf_nan=False)]
ActionResult = Annotated[CallToolResult, str]
DEFAULT_SCREENSHOT_SIZE = 1280

mcp = FastMCP("Blender Computer Use", log_level="WARNING")
session: Session


@mcp.tool()
def start_blender(blend_file: str | None = None) -> str:
    """Open Blender (or reopen it on blend_file). Its window shows on the user's screen in
    desktop mode. Call screenshot before clicking."""
    path = validate_blend_path(blend_file, must_exist=True) if blend_file else None
    return session.start(path)


@mcp.tool()
def stop_blender() -> str:
    """Close Blender. Save first with save_blend; unsaved work is lost."""
    return session.stop()


@mcp.tool()
def list_windows() -> str:
    """List visible Blender windows with their stable session indices, titles and sizes."""
    return json.dumps(session.list_windows(), ensure_ascii=False)


@mcp.tool()
def select_window(index: Annotated[int, Field(ge=0)]) -> str:
    """Select a window from list_windows for subsequent screenshots and input."""
    session.select_window(index)
    return f"Selected Blender window {index}. Take a new screenshot before clicking."


@mcp.tool()
def screenshot(max_size: MaxSize = DEFAULT_SCREENSHOT_SIZE, state: bool = True) -> list:
    """See the Blender window. Coordinates refer to this screenshot, with (0, 0) at its top left.
    A smaller max_size costs fewer tokens. Set state=False to skip reading the scene context."""
    return list(_screenshot(max_size, state))


def _screenshot(max_size: int, state: bool = True) -> tuple[str, Image]:
    data, frame = session.screenshot(max_size)
    note = f"Screenshot {frame.width} × {frame.height}"
    if frame.scale < 1:
        note += f" (window {frame.window_width} × {frame.window_height}, scaled {frame.scale:.2f})"
    note += "."
    if state:
        note += " " + scene_state.describe(session.run_python, frame)
    return note, Image(data=data, format="png")


def _action_result(message: str, look: bool, max_size: int) -> CallToolResult:
    note = message
    pictures = []
    if look:
        try:
            screenshot_note, picture = _screenshot(max_size)
        except (OSError, RuntimeError) as exc:
            note += f" Screenshot unavailable. {exc}"
        else:
            note += " " + screenshot_note
            pictures.append(picture.to_image_content())
    return CallToolResult(
        content=[TextContent(type="text", text=note), *pictures],
        structuredContent={"result": message},
    )


@mcp.tool()
def zoom(x0: Coord, y0: Coord, x1: Coord, y1: Coord, max_size: MaxSize = 1024) -> Image:
    """Look closely at a rectangle of the latest screenshot, enlarged to max_size."""
    return Image(data=session.zoom(x0, y0, x1, y1, max_size), format="png")


@mcp.tool()
def viewport_info() -> str:
    """List 3D Views in the latest screenshot. Rectangles are [left, top, width, height].
    Each area has an index and one or more regions with view type, axis and distance."""
    return json.dumps(viewport.viewport_info(session.run_python, session.viewport_frame()))


@mcp.tool()
def project_point(
    x: WorldCoord, y: WorldCoord, z: WorldCoord, area_index: Annotated[int, Field(ge=0)] = 0,
) -> str:
    """Project a world-space point to latest-screenshot pixels (sx, sy).
    In quad view, returns the first pane that contains the projection. Occlusion isn't tested."""
    pixel = viewport.project_point(session.run_python, session.viewport_frame(), (x, y, z), area_index)
    return json.dumps(pixel) if pixel is not None else "Not visible."


@mcp.tool()
def screen_to_world(sx: Coord, sy: Coord, depth_from: Literal["cursor", "surface"] = "cursor") -> str:
    """Convert a screenshot pixel to world coordinates at the 3D cursor's depth
    or at the first scene surface hit by the viewport ray."""
    point = viewport.screen_to_world(session.run_python, session.viewport_frame(), sx, sy, depth_from)
    return json.dumps({"world": point}) if point is not None else "No surface under this pixel."


@mcp.tool()
def move_pointer(x: Coord, y: Coord) -> str:
    """Move the pointer without clicking. Blender sends keys to the editor under it."""
    session.move(x, y)
    return f"Moved to ({x}, {y})."


@mcp.tool()
def click(
    x: Coord, y: Coord, button: Button = "left",
    count: Annotated[int, Field(ge=1, le=3)] = 1, modifiers: Modifiers = None,
    look: bool = False, max_size: MaxSize = DEFAULT_SCREENSHOT_SIZE,
) -> ActionResult:
    """Click, double-click (count=2) or triple-click, optionally holding ctrl/shift/alt.
    Set look=True to return a fresh screenshot."""
    session.click(x, y, button, count, modifiers or [])
    return _action_result(f"Clicked ({x}, {y}) with {button} ×{count}.", look, max_size)


@mcp.tool()
def mouse_down(button: Button = "left") -> str:
    """Press and hold a mouse button at the current pointer position."""
    session.mouse_button(button, True)
    return f"{button} button down."


@mcp.tool()
def mouse_up(button: Button = "left") -> str:
    """Release a mouse button."""
    session.mouse_button(button, False)
    return f"{button} button up."


@mcp.tool()
def drag(
    path: Annotated[list[tuple[Coord, Coord]], Field(min_length=2, max_length=200)],
    button: Button = "left", modifiers: Modifiers = None,
    look: bool = False, max_size: MaxSize = DEFAULT_SCREENSHOT_SIZE,
) -> ActionResult:
    """Press at the first point, move smoothly through the rest, release at the last.
    Use for gizmos, box select, sliders, sculpt strokes; middle button orbits the view,
    shift+middle pans, ctrl+middle zooms. Set look=True to return a fresh screenshot."""
    session.drag([tuple(p) for p in path], button, modifiers or [])
    return _action_result(f"Dragged through {len(path)} points with {button}.", look, max_size)


@mcp.tool()
def scroll(
    x: Coord, y: Coord, direction: Literal["up", "down", "left", "right"] = "down",
    amount: Annotated[int, Field(ge=1, le=30)] = 3, modifiers: Modifiers = None,
    look: bool = False, max_size: MaxSize = DEFAULT_SCREENSHOT_SIZE,
) -> ActionResult:
    """Scroll the wheel over a point (zooms the 3D view; ctrl/shift scroll pans).
    Set look=True to return a fresh screenshot."""
    session.scroll(x, y, direction, amount, modifiers or [])
    return _action_result(f"Scrolled {direction} ×{amount} at ({x}, {y}).", look, max_size)


@mcp.tool()
def press_key(
    keys: Annotated[str, Field(min_length=1, max_length=60)],
    repeat: Annotated[int, Field(ge=1, le=50)] = 1,
    look: bool = False, max_size: MaxSize = DEFAULT_SCREENSHOT_SIZE,
) -> ActionResult:
    """Press a key or combo: "g", "Return", "esc", "F3", "ctrl+s", "shift+a", "KP_1", "/".
    Set look=True to return a fresh screenshot."""
    session.press(keys, repeat)
    message = f"Pressed {keys}" + (f" ×{repeat}." if repeat > 1 else ".")
    return _action_result(message, look, max_size)


@mcp.tool()
def hold_key(
    keys: Annotated[str, Field(min_length=1, max_length=60)],
    seconds: Annotated[float, Field(gt=0, le=10)] = 1.0,
) -> str:
    """Hold a key or combo down for some seconds, then release it."""
    session.press(keys, 1, hold_seconds=seconds)
    return f"Held {keys} for {seconds:g} s."


@mcp.tool()
def type_text(
    text: Annotated[str, Field(min_length=1, max_length=4000)],
    look: bool = False, max_size: MaxSize = DEFAULT_SCREENSHOT_SIZE,
) -> ActionResult:
    """Type text into the focused field (names, paths, numbers during G/R/S). \\n presses Return.
    Set look=True to return a fresh screenshot."""
    session.type_text(text)
    return _action_result(f"Typed {len(text)} characters.", look, max_size)


@mcp.tool()
def cursor_position() -> str:
    """Where the pointer is, in latest-screenshot coordinates."""
    point = session.cursor_position()
    return "The pointer is outside the Blender window." if point is None else f"Pointer at {point}."


@mcp.tool()
def wait(seconds: Annotated[float, Field(gt=0, le=30)] = 1.0) -> str:
    """Wait for Blender to finish something (rendering, loading, a modal operator)."""
    time.sleep(seconds)
    return f"Waited {seconds:g} s."


@mcp.tool()
def run_python(
    code: Annotated[str, Field(min_length=1, max_length=200_000)],
    timeout: Annotated[float, Field(gt=0, le=600)] = 60,
) -> str:
    """Run Python inside this Blender with full bpy access. Names persist between calls.
    Printed output is returned; assign `result = ...` to return a value. For bpy.ops that
    need a 3D view use `with view3d_override(): bpy.ops...`."""
    reply = session.run_python(code, timeout)
    text = reply["output"]
    if not reply["ok"]:
        raise RuntimeError((text + "\n" if text else "") + reply["error"])
    if reply.get("result") is not None:
        text += ("\n" if text and not text.endswith("\n") else "") + f"result = {reply['result']}"
    return text or "Done (no output)."


def _with_window(call: str) -> str:
    return ("_w = bpy.context.window_manager.windows[0]\n"
            f"with bpy.context.temp_override(window=_w, screen=_w.screen):\n    {call}\n")


@mcp.tool()
def checkpoint(name: Annotated[str, Field(min_length=1, max_length=63)]) -> str:
    """Push a named step into Blender's native undo history for the current file."""
    name = name.strip()
    if not name or "\x00" in name or len(name.encode("utf-8")) > 63:
        raise ValueError("Use a nonempty checkpoint name of up to 63 UTF-8 bytes without NULs.")
    run_python(f"_bcu_push_checkpoint({name!r})")
    return f"Created undo checkpoint {name!r}."


@mcp.tool()
def undo(steps: Annotated[int, Field(ge=1)] = 1) -> str:
    """Undo up to this many Blender steps. Direct bpy data edits may have no undo step."""
    return run_python(f"print(_bcu_undo_steps({steps}))").rstrip()


@mcp.tool()
def list_undo() -> str:
    """List checkpoints recorded by this connection for the current file.
    Blender can discard old steps or clear redo history when new edits branch from an undo."""
    return run_python(
        "import json as _bcu_json\n"
        "print('Recorded checkpoints: ' + _bcu_json.dumps(_bcu_checkpoint_names, ensure_ascii=False)\n"
        "      if _bcu_checkpoint_names else 'No checkpoints recorded for this file.')"
    ).rstrip()


@mcp.tool()
def open_blend(path: str) -> str:
    """Open a .blend file in the running Blender, discarding unsaved changes."""
    target = validate_blend_path(path, must_exist=True)
    run_python(_with_window(f"bpy.ops.wm.open_mainfile(filepath={str(target)!r})"), 120)
    session.frame = None
    return f"Opened {target}. Take a screenshot to see it."


@mcp.tool()
def save_blend(path: str | None = None) -> str:
    """Save the scene, to path if given (a .blend in an existing folder)."""
    if path is None:
        code = ("if not bpy.data.filepath:\n    raise RuntimeError('The scene has never been "
                "saved; give a path.')\n" + _with_window("bpy.ops.wm.save_mainfile()") +
                "result = bpy.data.filepath")
    else:
        target = validate_blend_path(path, must_exist=False)
        code = _with_window(f"bpy.ops.wm.save_as_mainfile(filepath={str(target)!r})") + \
            "result = bpy.data.filepath"
    return "Saved " + run_python(code, 120).removeprefix("result = ").strip("'")


def run(settings: Settings) -> None:
    global session
    session = Session(settings)
    try:
        mcp.run(transport="stdio")
    finally:
        session.close()
