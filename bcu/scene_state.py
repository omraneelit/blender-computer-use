"""Short, best-effort Blender context for a screenshot."""
from ast import literal_eval
import json

from bcu.frame import Frame

# The query itself is short, but Blender's main thread can be busy redrawing.
STATE_TIMEOUT_SECONDS = 1.0

_SNAPSHOT = """
def _bcu_scene_snapshot(size):
    from itertools import islice

    context = bpy.context
    windows = [w for w in context.window_manager.windows if (w.width, w.height) == size]
    if len(windows) != 1:
        return None
    window = windows[0]
    area = next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    with context.temp_override(window=window, area=area, region=None):
        mode = context.mode
        active = context.view_layer.objects.active
        objects = getattr(context, 'selected_objects', None)
        if objects is None:
            objects = (obj for obj in context.view_layer.objects if obj.select_get())
        selected = [obj.name for obj in islice(objects, 11)]
        tool = (window.workspace.tools.from_space_view3d_mode(mode, create=False)
                if area else None)
        return {
            'mode': mode,
            'active': active.name if active else None,
            'selected': selected[:10],
            'more_selected': len(selected) > 10,
            'tool': tool.idname if tool else None,
            'frame': context.scene.frame_current,
        }
"""


def describe(run_python, frame: Frame) -> str:
    size = (frame.window_width, frame.window_height)
    try:
        reply = run_python(f"{_SNAPSHOT}\nresult = _bcu_scene_snapshot({size!r})",
                           STATE_TIMEOUT_SECONDS)
        state = literal_eval(reply["result"]) if reply["ok"] and reply["result"] else None
    except (OSError, RuntimeError, ValueError, SyntaxError):
        state = None
    if state is None:
        return "Scene state unavailable."

    active = json.dumps(state["active"], ensure_ascii=False)
    selected = json.dumps(state["selected"], ensure_ascii=False)
    suffix = " (first 10)" if state.get("more_selected") else ""
    tool = state["tool"] or "none"
    return (f"mode={state['mode']} · active={active} · selected={selected}{suffix}"
            f" · tool={tool} · frame={state['frame']}")
