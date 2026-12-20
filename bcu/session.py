"""One Blender window you can see, click, type into and script."""
from io import BytesIO
from pathlib import Path
import time

from PIL import Image

from bcu.blender import Blender, Settings
from bcu.display import X11
from bcu.frame import Frame, fit_scale
from bcu.keys import char_keysym, parse_combo

BUTTONS = {"left": 1, "middle": 2, "right": 3}
SCROLL_BUTTONS = {"up": 4, "down": 5, "left": 6, "right": 7}
WINDOW_TIMEOUT_SECONDS = 60
SETTLE_SECONDS = 0.3
KEY_SECONDS = 0.03
TYPE_SECONDS = 0.012
MULTI_CLICK_SECONDS = 0.08
DRAG_STEP_PIXELS = 12
DRAG_STEP_SECONDS = 0.01


class Session:
    def __init__(self, settings: Settings, display_name: str | None = None):
        self.settings = settings
        self.x11 = X11(display_name)
        self.blender = Blender(settings)
        self.window = None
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
        self.blender.stop()
        self.window, self.frame = None, None
        return "Blender stopped. Unsaved changes are gone."

    def close(self) -> None:
        try:
            self.blender.stop()
        finally:
            self.x11.close()

    def _wait_for_window(self) -> None:
        deadline = time.monotonic() + WINDOW_TIMEOUT_SECONDS
        while True:
            self.blender.require_running()
            self.window = self.x11.find_window(self.blender.process.pid)
            if self.window is not None and self._capture_window().convert("L").getbbox():
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Blender never showed a window.\n{self.blender.log_tail()}")
            time.sleep(0.4)

    def _require_window(self):
        self.blender.require_running()
        if self.window is None or self.x11.find_window(self.blender.process.pid) is None:
            self.window = self.x11.find_window(self.blender.process.pid)
        if self.window is None:
            raise RuntimeError("Blender's window is not visible (minimised or closed?).")
        return self.window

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
        return _png(picture), frame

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

    # Pointer ------------------------------------------------------------------------
    def move(self, x: int, y: int) -> None:
        self._focus()
        self.x11.move(*self._root_point(x, y))

    def click(self, x: int, y: int, button: str, count: int, modifiers: list[str]) -> None:
        self.move(x, y)
        with self._held(modifiers):
            for index in range(count):
                if index:
                    time.sleep(MULTI_CLICK_SECONDS)
                self.x11.button(BUTTONS[button], True)
                self.x11.button(BUTTONS[button], False)
        time.sleep(SETTLE_SECONDS)

    def mouse_button(self, button: str, pressed: bool) -> None:
        self._focus()
        self.x11.button(BUTTONS[button], pressed)
        time.sleep(SETTLE_SECONDS if not pressed else 0.05)

    def drag(self, path: list[tuple[int, int]], button: str, modifiers: list[str]) -> None:
        points = [self._root_point(x, y) for x, y in path]
        self._focus()
        self.x11.move(*points[0])
        time.sleep(0.05)
        with self._held(modifiers):
            self.x11.button(BUTTONS[button], True)
            time.sleep(0.05)
            for start, end in zip(points, points[1:]):
                for point in _interpolate(start, end):
                    self.x11.move(*point)
                    time.sleep(DRAG_STEP_SECONDS)
            time.sleep(0.05)
            self.x11.button(BUTTONS[button], False)
        time.sleep(SETTLE_SECONDS)

    def scroll(self, x: int, y: int, direction: str, amount: int, modifiers: list[str]) -> None:
        self.move(x, y)
        with self._held(modifiers):
            for _ in range(amount):
                self.x11.button(SCROLL_BUTTONS[direction], True)
                self.x11.button(SCROLL_BUTTONS[direction], False)
                time.sleep(0.03)
        time.sleep(SETTLE_SECONDS)

    # Keyboard -----------------------------------------------------------------------
    def press(self, combo: str, repeat: int, hold_seconds: float = 0.0) -> None:
        keysyms = parse_combo(combo)
        self._focus()
        for _ in range(repeat):
            self._press_keysyms(keysyms, hold_seconds)
        time.sleep(SETTLE_SECONDS)

    def type_text(self, text: str) -> None:
        keysyms = [char_keysym(char) for char in text]  # Validate everything first.
        self._focus()
        for keysym in keysyms:
            self._press_keysyms([keysym], 0.0, pause=TYPE_SECONDS)
        time.sleep(SETTLE_SECONDS)

    def _press_keysyms(self, keysyms: list[int], hold: float, pause: float = KEY_SECONDS) -> None:
        unmapped = [k for k in keysyms if self.x11.plan(k) is None]
        if len(unmapped) > 1:
            raise ValueError("At most one key in a combo can be missing from the keyboard layout.")
        if unmapped:
            with self.x11.temporary_keysym(unmapped[0]) as spare:
                codes = [spare if k == unmapped[0] else self.x11.plan(k)[0] for k in keysyms]
                needs_shift = any(self.x11.plan(k)[1] for k in keysyms if k != unmapped[0])
                self._tap(codes, needs_shift, hold, pause)
            return
        plans = [self.x11.plan(k) for k in keysyms]
        self._tap([code for code, _ in plans], any(shift for _, shift in plans), hold, pause)

    def _tap(self, codes: list[int], needs_shift: bool, hold: float, pause: float) -> None:
        if needs_shift and self.x11.shift_keycode not in codes:
            codes = [self.x11.shift_keycode, *codes]
        for code in codes:
            self.x11.key(code, True)
        time.sleep(max(pause, hold))
        for code in reversed(codes):
            self.x11.key(code, False)
        time.sleep(pause)

    def _held(self, modifiers: list[str]):
        return _Held(self, modifiers)

    # Python -------------------------------------------------------------------------
    def run_python(self, code: str, timeout: float) -> dict:
        return self.blender.run_python(code, timeout)


class _Held:
    """Hold modifier keys (ctrl, shift, alt) around a pointer action."""

    def __init__(self, session: Session, modifiers: list[str]):
        self.x11 = session.x11
        keysyms = [k for name in dict.fromkeys(modifiers) for k in parse_combo(name)]
        self.codes = [self.x11.plan(k)[0] for k in keysyms]

    def __enter__(self):
        for code in self.codes:
            self.x11.key(code, True)
        if self.codes:
            time.sleep(KEY_SECONDS)

    def __exit__(self, *exc):
        for code in reversed(self.codes):
            self.x11.key(code, False)


def _interpolate(start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    steps = max(1, round(max(abs(dx), abs(dy)) / DRAG_STEP_PIXELS))
    for step in range(1, steps + 1):
        yield start[0] + round(dx * step / steps), start[1] + round(dy * step / steps)


def _png(picture: Image.Image) -> bytes:
    buffer = BytesIO()
    picture.save(buffer, format="PNG", optimize=False, compress_level=3)
    return buffer.getvalue()
