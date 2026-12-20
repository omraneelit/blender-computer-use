"""End-to-end: real Blender on a hidden Xvfb screen, driven over the MCP wire protocol.

GUI actions are verified through run_python, so the test does not depend on pixel layout.
"""
import ast
import asyncio
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "launch.sh"
TOOLS = {
    "start_blender", "stop_blender", "screenshot", "zoom", "move_pointer", "click",
    "mouse_down", "mouse_up", "drag", "scroll", "press_key", "hold_key", "type_text",
    "cursor_position", "wait", "run_python", "open_blend", "save_blend",
    "viewport_info", "project_point", "screen_to_world",
    "checkpoint", "undo", "list_undo",
    "list_windows", "select_window",
}
VIEWPORT = """
import json
w = bpy.context.window_manager.windows[0]
area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
r3d = area.spaces.active.region_3d
result = json.dumps({
    'cx': region.x + region.width // 2, 'cy': w.height - (region.y + region.height // 2),
    'distance': r3d.view_distance, 'rotation': list(r3d.view_rotation),
})
"""


class BlenderComputerUseTest(unittest.IsolatedAsyncioTestCase):
    async def call(self, name, /, **arguments):
        result = await self.session.call_tool(name, arguments)
        self.assertFalse(result.isError, f"{name}: {result.content}")
        return result.content

    async def text(self, name, /, **arguments):
        return (await self.call(name, **arguments))[0].text

    async def python(self, code):
        reply = await self.text("run_python", code=code)
        return reply.rsplit("result = ", 1)[1] if "result = " in reply else reply

    async def viewport(self):
        return json.loads(ast.literal_eval(await self.python(VIEWPORT)))

    async def test_full_session(self):
        env = {**os.environ, "BCU_MODE": "virtual"}
        async with stdio_client(StdioServerParameters(command=str(LAUNCH), env=env)) as (r, w):
            async with ClientSession(r, w) as session:
                self.session = session
                await session.initialize()
                await self.scenario()

    async def scenario(self):
        tools = await self.session.list_tools()
        self.assertEqual({tool.name for tool in tools.tools}, TOOLS)

        for name, arguments in [
            ("screenshot", {}),
            ("click", {"x": -1, "y": 0}),
            ("run_python", {"code": "pass"}),
        ]:
            self.assertTrue((await self.session.call_tool(name, arguments)).isError, name)

        self.assertIn("ready", await self.text("start_blender"))
        self.assertIn("already running", await self.text("start_blender"))

        note, picture = await self.call("screenshot")
        self.assertIn("1200 × 800", note.text)
        image = Image.open(BytesIO(base64.b64decode(picture.data)))
        self.assertEqual(image.size, (1200, 800))
        image.save(ROOT / "work" / "e2e-start.png")
        self.assertIn("scaled 0.50", (await self.call("screenshot", max_size=600))[0].text)
        await self.call("screenshot")

        bad = await self.session.call_tool("press_key", {"keys": "NoSuchKey"})
        self.assertTrue(bad.isError)

        view = await self.viewport()
        cx, cy = view["cx"], view["cy"]
        await self.text("move_pointer", x=cx, y=cy)
        await self.text("press_key", keys="Escape")  # Dismiss the splash screen.
        self.assertIn(f"({cx}, {cy})", await self.text("cursor_position"))

        await self.check_screenshot_actions(cx, cy)
        await self.check_projection()
        view = await self.viewport()
        cx, cy = view["cx"], view["cy"]

        # Keyboard: grab the cube and type the distance, as a person would.
        await self.python("c = bpy.data.objects['Cube']; c.select_set(True); "
                          "bpy.context.view_layer.objects.active = c")
        await self.text("move_pointer", x=cx, y=cy)
        await self.text("press_key", keys="g")
        self.assert_look(await self.call("type_text", text="x2", look=True, max_size=600))
        await self.text("press_key", keys="Return")
        await self.text("wait", seconds=0.5)
        self.assertEqual(await self.python("result = round(bpy.data.objects['Cube'].location.x, 3)"),
                         "2.0")
        await self.check_undo()

        # Middle-drag orbits; scrolling zooms.
        sx, sy = round(cx / 2), round(cy / 2)  # type_text returned a half-size screenshot.
        self.assert_look(await self.call("drag", path=[[sx, sy], [sx + 75, sy + 30]],
                                         button="middle", look=True, max_size=600))
        orbited = await self.viewport()
        self.assertNotEqual(orbited["rotation"], view["rotation"])
        await self.call("screenshot", state=False)
        self.assert_look(await self.call("scroll", x=cx, y=cy, direction="down", amount=4,
                                         look=True, max_size=600))
        self.assertGreater((await self.viewport())["distance"], orbited["distance"])

        await self.call("screenshot", state=False)
        zoomed = await self.call("zoom", x0=cx - 50, y0=cy - 50, x1=cx + 50, y1=cy + 50,
                                 max_size=400)
        self.assertEqual(Image.open(BytesIO(base64.b64decode(zoomed[0].data))).size, (400, 400))

        error = await self.session.call_tool("run_python", {"code": "raise ValueError('nope')"})
        self.assertTrue(error.isError)
        self.assertIn("ValueError: nope", error.content[0].text)

        # Save, change, reopen: the saved state comes back.
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "scene.blend")
            self.assertIn("scene.blend", await self.text("save_blend", path=path))
            await self.python("bpy.data.objects['Cube'].location.x = 9")
            await self.text("open_blend", path=path)
            self.assertEqual(await self.text("list_undo"), "No checkpoints recorded for this file.")
            self.assertEqual(
                await self.python("result = round(bpy.data.objects['Cube'].location.x, 3)"), "2.0")
            await self.call("screenshot")
            await self.text("press_key", keys="ctrl+a")  # Combo reaches Blender after reload.
            (_, after) = await self.call("screenshot")
            Image.open(BytesIO(base64.b64decode(after.data))).save(ROOT / "work" / "e2e-end.png")

        await self.check_window_targeting()
        await self.check_long_typing()
        self.assertIn("stopped", await self.text("stop_blender"))
        self.assertTrue((await self.session.call_tool("screenshot", {})).isError)

    async def check_long_typing(self):
        view = await self.viewport()
        cx, cy = view["cx"], view["cy"]
        await self.python("""
_area = next(a for a in bpy.context.window_manager.windows[0].screen.areas if a.type == 'VIEW_3D')
_area.type = 'TEXT_EDITOR'
_area.spaces.active.text = bpy.data.texts.new('Typing check')
""")
        await self.call("screenshot", state=False)
        await self.text("click", x=cx, y=cy)
        expected = ("aAaAA 0000!? Llama, café /tmp/TestFile.blend\n" * 4) + "Done"
        self.assertIn(f"Typed {len(expected)} characters", await self.text("type_text", text=expected))
        self.assertEqual(ast.literal_eval(await self.python("result = bpy.data.texts['Typing check'].as_string()")),
                         expected)

    async def check_window_targeting(self):
        main, = json.loads(await self.text("list_windows"))
        self.assertTrue(main["selected"])
        await self.python("with view3d_override():\n    bpy.ops.screen.userpref_show()")
        for _ in range(8):
            windows = json.loads(await self.text("list_windows"))
            prefs = next((w for w in windows if "Preferences" in w["title"]), None)
            if prefs:
                break
            await asyncio.sleep(0.25)
        self.assertIsNotNone(prefs, windows)
        self.assertNotEqual(main["index"], prefs["index"])
        await self.text("select_window", index=prefs["index"])
        stale = await self.session.call_tool("click", {"x": 20, "y": 20})
        self.assertTrue(stale.isError)
        self.assertIn("Call screenshot first", stale.content[0].text)
        _, picture = await self.call("screenshot", state=False)
        self.assertEqual(Image.open(BytesIO(base64.b64decode(picture.data))).size,
                         (prefs["width"], prefs["height"]))
        x, y = prefs["width"] // 2, prefs["height"] // 2
        await self.text("move_pointer", x=x, y=y)
        self.assertEqual(await self.text("cursor_position"), f"Pointer at ({x}, {y}).")
        await self.python("""
_prefs = next(w for w in bpy.context.window_manager.windows
              if any(a.type == 'PREFERENCES' for a in w.screen.areas))
with bpy.context.temp_override(window=_prefs):
    bpy.ops.wm.window_close()
""")
        for _ in range(8):
            windows = json.loads(await self.text("list_windows"))
            if len(windows) == 1:
                break
            await asyncio.sleep(0.25)
        self.assertEqual([w["index"] for w in windows], [main["index"]])
        self.assertTrue((await self.session.call_tool("screenshot", {})).isError)
        self.assertTrue((await self.session.call_tool("select_window", {"index": prefs["index"]})).isError)
        await self.text("select_window", index=main["index"])
        self.assertIn("1200 × 800", (await self.call("screenshot", state=False))[0].text)

    def assert_look(self, content):
        self.assertEqual(len(content), 2)
        note, picture = content
        self.assertIn("600 × 400", note.text)
        self.assertEqual(Image.open(BytesIO(base64.b64decode(picture.data))).size, (600, 400))
        return note.text

    async def check_undo(self):
        self.assertEqual(await self.text("list_undo"), "No checkpoints recorded for this file.")
        disabled = await self.session.call_tool("undo", {"steps": 0})
        self.assertTrue(disabled.isError)
        name = "Before 'cube' move"
        self.assertIn(name, await self.text("checkpoint", name=name))
        self.assertIn(name, await self.text("list_undo"))
        move = """
with view3d_override():
    result = bpy.ops.transform.translate('EXEC_DEFAULT', True, value=(1, 0, 0))
"""
        await self.python(move)
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].location.x"), "3.0")
        self.assertIn("Undid 1 step", await self.text("undo"))
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].location.x"), "2.0")
        await self.python(move)
        await self.python(move)
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].location.x"), "4.0")
        self.assertIn("Undid 2 steps", await self.text("undo", steps=2))
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].location.x"), "2.0")

    async def screenshot_with_state(self):
        # The software renderer can block Blender's timer while compiling shaders.
        for _ in range(5):
            note = (await self.call("screenshot"))[0].text
            if "mode=" in note:
                return note
            await asyncio.sleep(0.25)
        self.fail(f"Blender didn't return scene state after redraw: {note}")

    async def check_screenshot_actions(self, cx, cy):
        note = await self.screenshot_with_state()
        self.assertIn("mode=OBJECT", note)
        self.assertIn('selected=["Cube"]', note)
        self.assertIn("tool=builtin.", note)
        self.assertIn("frame=1", note)
        self.assertNotIn("mode=", (await self.call("screenshot", state=False))[0].text)
        await self.text("press_key", keys="Tab")
        self.assertIn("mode=EDIT_MESH", await self.screenshot_with_state())
        await self.text("press_key", keys="Tab")

        menu = await self.call("press_key", keys="shift+a", look=True, max_size=600)
        self.assertIn("Pressed shift+a", self.assert_look(menu))
        self.assertEqual(await self.text("cursor_position"),
                         f"Pointer at ({round(cx / 2)}, {round(cy / 2)}).")
        await self.text("press_key", keys="Escape")
        await self.python("bpy.data.objects['Cube'].select_set(False)")
        target = json.loads(await self.text("project_point", x=0, y=0, z=0))
        clicked = await self.call("click", x=target["sx"], y=target["sy"], look=True, max_size=600)
        self.assertIn("Clicked", self.assert_look(clicked))
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].select_get()"), "True")
        self.assertIn('selected=["Cube"]', await self.screenshot_with_state())

    async def check_projection(self):
        await self.call("screenshot", max_size=600)
        views = json.loads(await self.text("viewport_info"))["areas"]
        self.assertEqual(len(views), 1)
        self.assertFalse(views[0]["quad_view"])
        self.assertGreater(views[0]["regions"][0]["view_distance"], 0)
        self.assertEqual(await self.text("project_point", x=1e6, y=1e6, z=1e6),
                         "Not visible.")
        target = json.loads(await self.text("project_point", x=0, y=0, z=0))
        hit = json.loads(await self.text("screen_to_world", **target, depth_from="surface"))
        self.assertLess(abs(max(abs(value) for value in hit["world"]) - 1), 0.05)
        await self.python("bpy.context.scene.cursor.location = (0, 0, 0)")
        cursor = json.loads(await self.text("screen_to_world", **target))
        self.assertLess(max(abs(value) for value in cursor["world"]), 0.05)
        await self.python("bpy.data.objects['Cube'].select_set(False)")
        await self.text("click", x=target["sx"], y=target["sy"])
        self.assertEqual(await self.python("result = bpy.context.active_object.name"), "'Cube'")
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].select_get()"), "True")
        await self.python("""
with view3d_override():
    bpy.ops.view3d.view_axis(type='TOP')
    bpy.context.space_data.region_3d.view_distance = 15
""")
        await self.text("wait", seconds=0.4)
        await self.call("screenshot", max_size=600)
        views = json.loads(await self.text("viewport_info"))["areas"]
        self.assertEqual(views[0]["regions"][0]["view_axis"], "TOP")
        empty = json.loads(await self.text("project_point", x=3, y=3, z=0))
        await self.text("click", x=empty["sx"], y=empty["sy"])
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].select_get()"), "False")
        self.assertEqual(await self.text("screen_to_world", **empty, depth_from="surface"),
                         "No surface under this pixel.")

        # UI scaling changes Blender's pixel_size without changing the X11 window size.
        await self.python("""
_original_ui_scale = bpy.context.preferences.view.ui_scale
bpy.context.preferences.view.ui_scale = 2.0
""")
        await self.call("screenshot", max_size=600)
        info = json.loads(await self.text("viewport_info"))
        self.assertGreater(info["pixel_size"], 1)
        target = json.loads(await self.text("project_point", x=0, y=0, z=0))
        await self.text("click", x=target["sx"], y=target["sy"])
        self.assertEqual(await self.python("result = bpy.data.objects['Cube'].select_get()"), "True")
        await self.python("""
bpy.context.preferences.view.ui_scale = _original_ui_scale
with view3d_override():
    bpy.ops.screen.region_quadview()
""")
        await self.call("screenshot", max_size=600)
        views = json.loads(await self.text("viewport_info"))["areas"]
        self.assertTrue(views[0]["quad_view"])
        self.assertEqual(len(views[0]["regions"]), 4)
        self.assertEqual(len({tuple(r["rect"]) for r in views[0]["regions"]}), 4)
        target = json.loads(await self.text("project_point", x=0, y=0, z=0))
        hit = json.loads(await self.text("screen_to_world", **target, depth_from="surface"))
        self.assertLess(abs(max(abs(value) for value in hit["world"]) - 1), 0.05)
        await self.python("with view3d_override(): bpy.ops.screen.region_quadview()")
        await self.call("screenshot")
