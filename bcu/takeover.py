"""Detect unexpected pointer movement while issuing desktop input."""
import time

POINTER_TOLERANCE = 3
CHECK_INTERVAL = 0.05


class UserTookOver(RuntimeError):
    def __init__(self):
        super().__init__("The user moved the mouse; stopped. Take a screenshot and ask before continuing.")


class PointerGuard:
    def __init__(self, x11, enabled):
        self.x11 = x11
        self.enabled = enabled
        self.reset()

    def reset(self):
        self.expected = None
        self.interrupted = False

    def after_screenshot(self):
        if self.interrupted:
            self.expected = self.x11.pointer()
            self.interrupted = False

    def check(self):
        if not self.enabled:
            return
        if self.interrupted:
            raise UserTookOver()
        position = self.x11.pointer()
        if self.expected is None:
            self.expected = position
        elif max(abs(a - b) for a, b in zip(position, self.expected)) > POINTER_TOLERANCE:
            self.expected = None
            self.interrupted = True
            raise UserTookOver()

    def move(self, x, y):
        self.check()
        self.x11.move(x, y)
        if self.enabled:
            self.expected = self.x11.pointer()

    def pause(self, seconds):
        if not self.enabled:
            time.sleep(seconds)
            return
        while seconds > CHECK_INTERVAL:
            time.sleep(CHECK_INTERVAL)
            self.check()
            seconds -= CHECK_INTERVAL
        if seconds:
            time.sleep(seconds)
        self.check()
