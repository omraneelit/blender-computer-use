"""Translate between Blender's bottom-left viewport and the latest X11 screenshot."""
from ast import literal_eval
from dataclasses import dataclass
from textwrap import indent

from bcu.frame import Frame


def screenshot_to_blender(frame: Frame, sx: int, sy: int) -> tuple[int, int]:
    wx, wy = frame.to_window(sx, sy)
    return wx, frame.window_height - wy


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    width: int
    height: int

    def contains(self, x: float, y: float) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def rectangle(self, frame: Frame) -> tuple[int, int, int, int]:
        left, top = frame.from_window(self.x, frame.window_height - self.y - self.height)
        right, bottom = frame.from_window(self.x + self.width, frame.window_height - self.y)
        return left, top, right - left, bottom - top

    def project(self, frame: Frame, x: float, y: float) -> tuple[int, int] | None:
        if not self.contains(x, y):
            return None
        sx, sy = frame.from_window(self.x + x, frame.window_height - (self.y + y))
        return min(sx, frame.width - 1), min(sy, frame.height - 1)


# Executed on Blender's main thread. Get region_data from each region's
# context, because quad-view panes each have their own view matrix.
_SCENE_QUERY = """
from mathutils import Vector
from bpy_extras.view3d_utils import (
    location_3d_to_region_2d, region_2d_to_location_3d,
    region_2d_to_origin_3d, region_2d_to_vector_3d,
)

windows = [w for w in bpy.context.window_manager.windows if (w.width, w.height) == size]
if not windows:
    raise RuntimeError("Blender's window size differs from the screenshot. Take a new screenshot.")
if len(windows) != 1:
    raise RuntimeError("Multiple Blender windows have the screenshot's size. "
                       "Resize the selected window and take a new screenshot.")
window = windows[0]

areas = [area for area in window.screen.areas if area.type == 'VIEW_3D']
if operation == 'project':
    area_index, point = argument
    if not 0 <= area_index < len(areas):
        raise ValueError(f"No 3D View area at index {area_index}. Call viewport_info.")
    areas = [areas[area_index]]

result = []
axis_names = (('RIGHT', 'LEFT'), ('BACK', 'FRONT'), ('TOP', 'BOTTOM'))
for index, area in enumerate(areas):
    regions = []
    for region in area.regions:
        if region.type != 'WINDOW' or region.width <= 1 or region.height <= 1:
            continue
        bounds = (region.x, region.y, region.width, region.height)
        with bpy.context.temp_override(window=window, area=area, region=region):
            rv3d = bpy.context.region_data
            if rv3d is None:
                continue
            if operation == 'info':
                axis = None
                if rv3d.view_perspective == 'ORTHO':
                    normal = rv3d.view_rotation @ Vector((0, 0, 1))
                    for component, names in zip(normal, axis_names):
                        if abs(component) > 0.999999:
                            axis = names[component < 0]
                            break
                regions.append({
                    'bounds': bounds, 'view_type': rv3d.view_perspective,
                    'view_axis': axis, 'view_distance': rv3d.view_distance,
                })
            elif operation == 'project':
                pixel = location_3d_to_region_2d(region, rv3d, Vector(point))
                if pixel is not None:
                    result.append((bounds, tuple(pixel)))
            else:
                wx, wy, depth_from = argument
                x, y = wx - region.x, wy - region.y
                if not (0 <= x < region.width and 0 <= y < region.height):
                    continue
                scene = bpy.context.scene
                if depth_from == 'cursor':
                    return ('hit', tuple(region_2d_to_location_3d(
                        region, rv3d, (x, y), scene.cursor.location)))
                origin = region_2d_to_origin_3d(region, rv3d, (x, y))
                direction = region_2d_to_vector_3d(region, rv3d, (x, y))
                hit, location, *_ = scene.ray_cast(
                    bpy.context.evaluated_depsgraph_get(), origin, direction)
                return ('hit', tuple(location)) if hit else ('miss', None)
    if operation == 'info':
        result.append({
            'area_index': index, 'bounds': (area.x, area.y, area.width, area.height),
            'quad_view': bool(area.spaces.active.region_quadviews), 'regions': regions,
        })
if operation == 'info':
    return {'pixel_size': bpy.context.preferences.system.pixel_size, 'areas': result}
return result
"""


def query(run_python, frame: Frame, operation: str, argument=None):
    size = (frame.window_width, frame.window_height)
    code = ("def _bcu_viewport_query(size, operation, argument):\n"
            + indent(_SCENE_QUERY, "    ")
            + f"\nresult = _bcu_viewport_query({size!r}, {operation!r}, {argument!r})")
    reply = run_python(code, 5)
    if not reply["ok"]:
        raise RuntimeError(reply["error"].strip().splitlines()[-1])
    return literal_eval(reply["result"])


def viewport_info(run_python, frame: Frame) -> dict:
    info = query(run_python, frame, "info")
    for area in info["areas"]:
        area["rect"] = Region(*area.pop("bounds")).rectangle(frame)
        for region in area["regions"]:
            region["rect"] = Region(*region.pop("bounds")).rectangle(frame)
    return info


def project_point(run_python, frame: Frame, point, area_index: int) -> dict | None:
    for bounds, position in query(run_python, frame, "project", (area_index, point)):
        pixel = Region(*bounds).project(frame, *position)
        if pixel is not None:
            return {"sx": pixel[0], "sy": pixel[1]}
    return None


def screen_to_world(run_python, frame: Frame, sx: int, sy: int, depth_from: str):
    wx, wy = screenshot_to_blender(frame, sx, sy)
    result = query(run_python, frame, "unproject", (wx, wy, depth_from))
    if not result:
        raise ValueError("This pixel is outside the 3D viewport.")
    _, point = result
    return point
