"""End-to-end: real Blender on a hidden Xvfb screen, driven over the MCP wire protocol.

GUI actions are verified through run_python, so the test does not depend on pixel layout.
"""
import ast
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
    async def call(self, name, **arguments):
        result = await self.session.call_tool(name, arguments)
        self.assertFalse(result.isError, f"{name}: {result.content}")
        return result.content

    async def text(self, name, **arguments):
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

        # Keyboard: grab the cube and type the distance, as a person would.
        await self.python("c = bpy.data.objects['Cube']; c.select_set(True); "
                          "bpy.context.view_layer.objects.active = c")
        await self.text("move_pointer", x=cx, y=cy)
        await self.text("press_key", keys="g")
        await self.text("type_text", text="x2")
        await self.text("press_key", keys="Return")
        await self.text("wait", seconds=0.5)
        self.assertEqual(await self.python("result = round(bpy.data.objects['Cube'].location.x, 3)"),
                         "2.0")

        # Middle-drag orbits; scrolling zooms.
        await self.text("drag", path=[[cx, cy], [cx + 150, cy + 60]], button="middle")
        orbited = await self.viewport()
        self.assertNotEqual(orbited["rotation"], view["rotation"])
        await self.text("scroll", x=cx, y=cy, direction="down", amount=4)
        self.assertGreater((await self.viewport())["distance"], orbited["distance"])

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
            self.assertEqual(
                await self.python("result = round(bpy.data.objects['Cube'].location.x, 3)"), "2.0")
            await self.call("screenshot")
            await self.text("press_key", keys="ctrl+a")  # Combo reaches Blender after reload.
            (_, after) = await self.call("screenshot")
            Image.open(BytesIO(base64.b64decode(after.data))).save(ROOT / "work" / "e2e-end.png")

        self.assertIn("stopped", await self.text("stop_blender"))
        self.assertTrue((await self.session.call_tool("screenshot", {})).isError)
