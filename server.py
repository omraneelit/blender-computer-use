"""MCP server: see and operate a real Blender window, and run Python inside it."""
import os
import time
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP, Image
from pydantic import Field

from bcu.blender import Settings, validate_blend_path
from bcu.session import Session

Coord = Annotated[int, Field(ge=0, le=8000)]
Button = Literal["left", "middle", "right"]
Modifier = Literal["ctrl", "shift", "alt", "super"]
Modifiers = Annotated[list[Modifier], Field(max_length=4)] | None
MaxSize = Annotated[int, Field(ge=200, le=1920)]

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
def screenshot(max_size: MaxSize = 1280) -> list:
    """See the Blender window. All later coordinates refer to this screenshot, with (0, 0)
    at its top left. A smaller max_size costs fewer tokens."""
    data, frame = session.screenshot(max_size)
    note = f"Screenshot {frame.width} × {frame.height}"
    if frame.scale < 1:
        note += f" (window {frame.window_width} × {frame.window_height}, scaled {frame.scale:.2f})"
    return [note + ".", Image(data=data, format="png")]


@mcp.tool()
def zoom(x0: Coord, y0: Coord, x1: Coord, y1: Coord, max_size: MaxSize = 1024) -> Image:
    """Look closely at a rectangle of the latest screenshot, enlarged to max_size."""
    return Image(data=session.zoom(x0, y0, x1, y1, max_size), format="png")


@mcp.tool()
def move_pointer(x: Coord, y: Coord) -> str:
    """Move the pointer without clicking. Blender sends keys to the editor under it."""
    session.move(x, y)
    return f"Moved to ({x}, {y})."


@mcp.tool()
def click(
    x: Coord, y: Coord, button: Button = "left",
    count: Annotated[int, Field(ge=1, le=3)] = 1, modifiers: Modifiers = None,
) -> str:
    """Click, double-click (count=2) or triple-click, optionally holding ctrl/shift/alt."""
    session.click(x, y, button, count, modifiers or [])
    return f"Clicked ({x}, {y}) with {button} ×{count}."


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
) -> str:
    """Press at the first point, move smoothly through the rest, release at the last.
    Use for gizmos, box select, sliders, sculpt strokes; middle button orbits the view,
    shift+middle pans, ctrl+middle zooms."""
    session.drag([tuple(p) for p in path], button, modifiers or [])
    return f"Dragged through {len(path)} points with {button}."


@mcp.tool()
def scroll(
    x: Coord, y: Coord, direction: Literal["up", "down", "left", "right"] = "down",
    amount: Annotated[int, Field(ge=1, le=30)] = 3, modifiers: Modifiers = None,
) -> str:
    """Scroll the wheel over a point (zooms the 3D view; ctrl/shift scroll pans)."""
    session.scroll(x, y, direction, amount, modifiers or [])
    return f"Scrolled {direction} ×{amount} at ({x}, {y})."


@mcp.tool()
def press_key(
    keys: Annotated[str, Field(min_length=1, max_length=60)],
    repeat: Annotated[int, Field(ge=1, le=50)] = 1,
) -> str:
    """Press a key or combo: "g", "Return", "esc", "F3", "ctrl+s", "shift+a", "KP_1", "/"."""
    session.press(keys, repeat)
    return f"Pressed {keys}" + (f" ×{repeat}." if repeat > 1 else ".")


@mcp.tool()
def hold_key(
    keys: Annotated[str, Field(min_length=1, max_length=60)],
    seconds: Annotated[float, Field(gt=0, le=10)] = 1.0,
) -> str:
    """Hold a key or combo down for some seconds, then release it."""
    session.press(keys, 1, hold_seconds=seconds)
    return f"Held {keys} for {seconds:g} s."


@mcp.tool()
def type_text(text: Annotated[str, Field(min_length=1, max_length=4000)]) -> str:
    """Type text into the focused field (names, paths, numbers during G/R/S). \\n presses Return."""
    session.type_text(text)
    return f"Typed {len(text)} characters."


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


if __name__ == "__main__":
    settings = Settings.from_env(dict(os.environ))
    session = Session(settings)
    try:
        mcp.run(transport="stdio")
    finally:
        session.close()
