"""Low-level X11 access: find windows, capture pixels and send XTest input."""
from contextlib import contextmanager
import time

from PIL import Image
from Xlib import X, Xatom, display, error
from Xlib.ext import xtest
from Xlib.protocol import event

from bcu.keys import MODIFIER_KEYSYMS

ALL_PLANES = 0xFFFFFFFF
SHIFT_INDEX = 1


class X11:
    def __init__(self, name: str | None = None):
        self.display = display.Display(name)
        if not self.display.has_extension("XTEST"):
            raise RuntimeError("The X server has no XTEST extension, so input cannot be sent.")
        self.root = self.display.screen().root
        self._pid_atom = self.display.intern_atom("_NET_WM_PID")
        self._title_atom = self.display.intern_atom("_NET_WM_NAME")
        self._utf8_atom = self.display.intern_atom("UTF8_STRING")
        self._active_atom = self.display.intern_atom("_NET_ACTIVE_WINDOW")
        self._shift = self.keycode(self._keysym("Shift_L"))

    @staticmethod
    def _keysym(name: str) -> int:
        from Xlib import XK
        return XK.string_to_keysym(name)

    # Screen and windows -------------------------------------------------------------
    def screen_size(self) -> tuple[int, int]:
        screen = self.display.screen()
        return screen.width_in_pixels, screen.height_in_pixels

    def _pid(self, window) -> int | None:
        prop = window.get_full_property(self._pid_atom, Xatom.CARDINAL)
        return int(prop.value[0]) if prop and len(prop.value) else None

    def windows_for_pid(self, pid: int) -> list:
        """Viewable top-level client windows owned by pid, largest first."""
        matches = []
        pending = list(self.root.query_tree().children)
        while pending:
            window = pending.pop()
            try:
                if self._pid(window) == pid:
                    if window.get_attributes().map_state == X.IsViewable:
                        geometry = window.get_geometry()
                        matches.append((window, geometry.width, geometry.height))
                else:
                    pending.extend(window.query_tree().children)
            except error.XError:
                continue  # A transient window may vanish during enumeration.
        return sorted(matches, key=lambda item: (-item[1] * item[2], item[0].id))

    def is_viewable(self, window) -> bool:
        try:
            return window.get_attributes().map_state == X.IsViewable
        except error.BadWindow:
            return False

    def title(self, window) -> str:
        try:
            return (window.get_full_text_property(self._title_atom, self._utf8_atom)
                    or window.get_wm_name() or "")
        except error.BadWindow:
            return ""

    def rect(self, window) -> tuple[int, int, int, int]:
        """Absolute (x, y, width, height) of a window's client area."""
        geometry = window.get_geometry()
        origin = self.root.translate_coords(window, 0, 0)
        return origin.x, origin.y, geometry.width, geometry.height

    def activate(self, window) -> None:
        """Raise and focus a window, asking the window manager when there is one."""
        message = event.ClientMessage(
            window=window,
            client_type=self._active_atom,
            data=(32, [2, X.CurrentTime, 0, 0, 0]),
        )
        mask = X.SubstructureRedirectMask | X.SubstructureNotifyMask
        self.root.send_event(message, event_mask=mask)
        window.raise_window()
        window.set_input_focus(X.RevertToParent, X.CurrentTime)
        self.display.sync()

    def capture(self, x: int, y: int, width: int, height: int) -> Image.Image:
        """Pixels of a screen rectangle as they appear on screen."""
        screen_width, screen_height = self.screen_size()
        left, top = max(0, x), max(0, y)
        right, bottom = min(screen_width, x + width), min(screen_height, y + height)
        if right <= left or bottom <= top:
            raise RuntimeError("The Blender window is off screen.")
        raw = self.root.get_image(left, top, right - left, bottom - top, X.ZPixmap, ALL_PLANES)
        picture = Image.frombytes("RGB", (right - left, bottom - top), raw.data, "raw", "BGRX")
        if (left, top, right, bottom) == (x, y, x + width, y + height):
            return picture
        canvas = Image.new("RGB", (width, height))
        canvas.paste(picture, (left - x, top - y))
        return canvas

    # Input --------------------------------------------------------------------------
    def pointer(self) -> tuple[int, int]:
        reply = self.root.query_pointer()
        return reply.root_x, reply.root_y

    def move(self, x: int, y: int) -> None:
        xtest.fake_input(self.display, X.MotionNotify, x=x, y=y)
        self.display.sync()

    def button(self, number: int, pressed: bool) -> None:
        xtest.fake_input(self.display, X.ButtonPress if pressed else X.ButtonRelease, number)
        self.display.sync()

    def key(self, keycode: int, pressed: bool) -> None:
        self._queue_key(keycode, pressed, 0)
        self.display.sync()

    def key_batch(self, events: list[tuple[int, bool, int]]) -> None:
        """Submit a sequence of (keycode, pressed, delay in milliseconds) events."""
        for keycode, pressed, delay in events:
            self._queue_key(keycode, pressed, delay)
        self.display.sync()

    def _queue_key(self, keycode: int, pressed: bool, delay: int) -> None:
        xtest.fake_input(self.display, X.KeyPress if pressed else X.KeyRelease, keycode, time=delay)

    def keycode(self, keysym: int) -> int:
        return self.display.keysym_to_keycode(keysym)

    def plan(self, keysym: int) -> tuple[int, bool] | None:
        """(keycode, needs_shift) for a keysym on the current keyboard, or None."""
        options = list(self.display.keysym_to_keycodes(keysym))
        for code, index in options:
            if index == 0:
                return code, False
        for code, index in options:
            if index == SHIFT_INDEX and keysym not in MODIFIER_KEYSYMS:
                return code, True
        return None

    @contextmanager
    def temporary_keysym(self, keysym: int):
        """Bind a keysym to an unused keycode for the duration of the block."""
        info = self.display.display.info
        first, last = info.min_keycode, info.max_keycode
        mapping = self.display.get_keyboard_mapping(first, last - first + 1)
        spare = next(
            (first + i for i in range(len(mapping) - 1, -1, -1) if not any(mapping[i])), None
        )
        if spare is None:
            raise RuntimeError("No free keycode to type this character.")
        width = len(mapping[spare - first])
        self.display.change_keyboard_mapping(spare, [(keysym,) * width])
        self.display.sync()
        time.sleep(0.05)
        try:
            yield spare
        finally:
            self.display.change_keyboard_mapping(spare, [(0,) * width])
            self.display.sync()

    @property
    def shift_keycode(self) -> int:
        return self._shift

    def close(self) -> None:
        self.display.close()
