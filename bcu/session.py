"""One Blender process with a window selected for screenshots and input."""
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import time

from PIL import Image

from bcu.blender import Blender, Settings
from bcu.display import X11
from bcu.frame import Frame, fit_scale
from bcu.keys import char_keysym, parse_combo
from bcu.takeover import PointerGuard, UserTookOver
from bcu.typing import KEY_SECONDS, TYPE_SECONDS, held_modifiers, press_keysyms

BUTTONS = {"left": 1, "middle": 2, "right": 3}
SCROLL_BUTTONS = {"up": 4, "down": 5, "left": 6, "right": 7}
WINDOW_TIMEOUT_SECONDS = 60
SETTLE_SECONDS = 0.3
MULTI_CLICK_SECONDS = 0.08
DRAG_STEP_PIXELS = 12
DRAG_STEP_SECONDS = 0.01


class Session:
    def __init__(self, settings: Settings, display_name: str | None = None):
        self.settings = settings
        self.x11 = X11(display_name)
        self.blender = Blender(settings)
        self._pointer = PointerGuard(self.x11, settings.mode == "desktop" and settings.takeover)
        self._buttons: set[int] = set()
        self.window = None
        self._window_indices: dict[int, int] = {}
        self.frame: Frame | None = None

    # Lifecycle ----------------------------------------------------------------------
    def start(self, blend_file: Path | None) -> str:
        if self.blender.running() and blend_file is None:
            return "Blender is already running. Call screenshot to see the current scene."
        screen_w, screen_h = self.x11.screen_size()
        if self.settings.mode == "desktop":
            position = (max(0, (screen_w - self.settings.width) // 2),
                        max(0, (screen_h - self.settings.height) // 2))
        else:
            position = (0, 0)
        self.window, self.frame = None, None
        self._window_indices.clear()
        self._release_buttons()
        self._pointer.reset()
        self.blender.start(position, blend_file)
        try:
            self._wait_for_window()
            self.blender.wait_for_bridge()
        except Exception:
            self.blender.stop()
            raise
        self._focus()
        _, _, width, height = self.x11.rect(self.window)
        return (f"Blender is ready in a {width} × {height} window ({self.settings.mode} mode, "
                f"{self.settings.profile} profile). Call screenshot before clicking.")

    def stop(self) -> str:
        self._release_buttons()
        self._pointer.reset()
        self.blender.stop()
        self.window, self.frame = None, None
        self._window_indices.clear()
        return "Blender stopped. Unsaved changes are gone."

    def close(self) -> None:
        try:
            self.stop()
        finally:
            self.x11.close()

    def _wait_for_window(self) -> None:
        deadline = time.monotonic() + WINDOW_TIMEOUT_SECONDS
        while True:
            self.blender.require_running()
            windows = self.x11.windows_for_pid(self.blender.process.pid)
            if windows:
                self.window = windows[0][0]
                if self._capture_window().convert("L").getbbox():
                    self._window_indices[self.window.id] = 0
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Blender never showed a window.\n{self.blender.log_tail()}")
            time.sleep(0.4)

    def _require_window(self):
        self.blender.require_running()
        if self.window is None or not self.x11.is_viewable(self.window):
            self.frame = None
            self._release_buttons()
            raise RuntimeError("The selected Blender window is no longer visible. "
                               "Call list_windows and select_window to choose a window.")
        return self.window

    def _indexed_windows(self):
        self.blender.require_running()
        for window, width, height in self.x11.windows_for_pid(self.blender.process.pid):
            index = self._window_indices.setdefault(window.id, len(self._window_indices))
            yield index, window, width, height

    def list_windows(self) -> list[dict]:
        return [
            {"index": index, "title": self.x11.title(window), "width": width, "height": height,
             "selected": window == self.window}
            for index, window, width, height in sorted(self._indexed_windows())
        ]

    def select_window(self, index: int) -> None:
        for candidate, window, _, _ in self._indexed_windows():
            if candidate == index:
                if window != self.window:
                    self._release_buttons()
                    self.window, self.frame = window, None
                return
        raise ValueError(f"No visible Blender window at index {index}. Call list_windows.")

    def _focus(self) -> None:
        self.x11.activate(self._require_window())

    # Seeing -------------------------------------------------------------------------
    def _capture_window(self) -> Image.Image:
        return self.x11.capture(*self.x11.rect(self.window))

    def screenshot(self, max_size: int) -> tuple[bytes, Frame]:
        self._focus()
        time.sleep(0.05)
        picture = self._capture_window()
        frame = Frame.for_window(*picture.size, fit_scale(*picture.size, max_size))
        if frame.scale < 1:
            picture = picture.resize((frame.width, frame.height), Image.LANCZOS)
        self.frame = frame
        data = _png(picture)
        self._pointer.after_screenshot()
        return data, frame

    def zoom(self, x0: int, y0: int, x1: int, y1: int, max_size: int) -> bytes:
        left, top, width, height = self._require_frame().region_to_window(x0, y0, x1, y1)
        self._focus()
        picture = self._capture_window().crop((left, top, left + width, top + height))
        factor = max_size / max(width, height)
        size = (max(1, round(width * factor)), max(1, round(height * factor)))
        return _png(picture.resize(size, Image.LANCZOS))

    def _require_frame(self) -> Frame:
        if self.frame is None:
            raise RuntimeError("Call screenshot first; coordinates refer to the latest screenshot.")
        return self.frame

    def viewport_frame(self) -> Frame:
        frame = self._require_frame()
        _, _, width, height = self.x11.rect(self._require_window())
        if (width, height) != (frame.window_width, frame.window_height):
            raise RuntimeError("The Blender window was resized. Take a new screenshot.")
        return frame

    def _root_point(self, x: int, y: int) -> tuple[int, int]:
        wx, wy = self._require_frame().to_window(x, y)
        left, top, _, _ = self.x11.rect(self._require_window())
        return left + wx, top + wy

    def cursor_position(self) -> tuple[int, int] | None:
        frame = self._require_frame()
        left, top, width, height = self.x11.rect(self._require_window())
        px, py = self.x11.pointer()
        if not (left <= px < left + width and top <= py < top + height):
            return None
        return frame.from_window(px - left, py - top)

    # Input --------------------------------------------------------------------------
    @contextmanager
    def _input(self, restore: bool = False):
        try:
            self._pointer.check()
            original = None
            if (restore and self.settings.mode == "desktop" and self.settings.restore_pointer
                    and not self._buttons):
                original = self.x11.pointer()
            self._focus()
            yield
            if original is not None:
                self._pointer.move(*original)
        except UserTookOver:
            self._release_buttons()
            raise

    def _set_button(self, number: int, pressed: bool) -> None:
        self.x11.button(number, pressed)
        if pressed:
            self._buttons.add(number)
        else:
            self._buttons.discard(number)

    def _release_buttons(self) -> None:
        for number in tuple(self._buttons):
            self._set_button(number, False)

    @contextmanager
    def _held_button(self, number: int):
        self._pointer.check()
        self._set_button(number, True)
        try:
            yield
        finally:
            self._set_button(number, False)

    def move(self, x: int, y: int) -> None:
        with self._input():
            self._pointer.move(*self._root_point(x, y))

    def click(self, x: int, y: int, button: str, count: int, modifiers: list[str]) -> None:
        with self._input(restore=True):
            self._pointer.move(*self._root_point(x, y))
            with held_modifiers(self.x11, modifiers):
                for index in range(count):
                    if index:
                        time.sleep(MULTI_CLICK_SECONDS)
                    with self._held_button(BUTTONS[button]):
                        pass
            time.sleep(SETTLE_SECONDS)

    def mouse_button(self, button: str, pressed: bool) -> None:
        with self._input():
            self._set_button(BUTTONS[button], pressed)
            time.sleep(0.05 if pressed else SETTLE_SECONDS)

    def drag(self, path: list[tuple[int, int]], button: str, modifiers: list[str]) -> None:
        with self._input(restore=True):
            points = [self._root_point(x, y) for x, y in path]
            self._pointer.move(*points[0])
            time.sleep(0.05)
            with held_modifiers(self.x11, modifiers), self._held_button(BUTTONS[button]):
                time.sleep(0.05)
                for start, end in zip(points, points[1:]):
                    for point in _interpolate(start, end):
                        self._pointer.move(*point)
                        time.sleep(DRAG_STEP_SECONDS)
                self._pointer.pause(0.05)
            time.sleep(SETTLE_SECONDS)

    def scroll(self, x: int, y: int, direction: str, amount: int, modifiers: list[str]) -> None:
        with self._input(restore=True):
            self._pointer.move(*self._root_point(x, y))
            with held_modifiers(self.x11, modifiers):
                for _ in range(amount):
                    with self._held_button(SCROLL_BUTTONS[direction]):
                        pass
                    self._pointer.pause(0.03)
            time.sleep(SETTLE_SECONDS)

    def press(self, combo: str, repeat: int, hold_seconds: float = 0.0) -> None:
        keysyms = parse_combo(combo)
        with self._input():
            for _ in range(repeat):
                press_keysyms(self.x11, keysyms, hold_seconds, KEY_SECONDS, self._pointer.pause)
            time.sleep(SETTLE_SECONDS)

    def type_text(self, text: str) -> None:
        keysyms = [char_keysym(char) for char in text]  # Validate everything first.
        with self._input():
            for keysym in keysyms:
                press_keysyms(self.x11, [keysym], 0.0, TYPE_SECONDS, self._pointer.pause)
            time.sleep(SETTLE_SECONDS)

    # Python -------------------------------------------------------------------------
    def run_python(self, code: str, timeout: float) -> dict:
        return self.blender.run_python(code, timeout)


def _interpolate(start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    steps = max(1, round(max(abs(dx), abs(dy)) / DRAG_STEP_PIXELS))
    for step in range(1, steps + 1):
        yield start[0] + round(dx * step / steps), start[1] + round(dy * step / steps)


def _png(picture: Image.Image) -> bytes:
    buffer = BytesIO()
    picture.save(buffer, format="PNG", optimize=False, compress_level=3)
    return buffer.getvalue()
