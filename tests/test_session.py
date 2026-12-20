import unittest
from unittest.mock import patch

from PIL import Image

from bcu.blender import Settings
from bcu.frame import Frame
from bcu.session import Session, UserTookOver


class FakeX11:
    def __init__(self, _display_name):
        self.position = (0, 0)
        self.events = []
        self.key_batches = 0
        self.interrupt_on = None
        self.shift_keycode = 65505

    def pointer(self):
        return self.position

    def move(self, x, y):
        self.position = (x, y)
        self.events.append(("move", x, y))

    def input(self, event):
        self.events.append(event)
        if self.interrupt_on == event:
            self.position = (180, 160)

    def button(self, number, pressed):
        self.input(("button", number, pressed))

    def key(self, code, pressed):
        self.input(("key", code, pressed))

    def key_batch(self, events):
        self.key_batches += 1
        for code, pressed, _delay in events:
            self.key(code, pressed)

    def plan(self, keysym):
        return keysym, False

    def capture(self, *rect):
        return Image.new("RGB", rect[2:])

    def rect(self, _window):
        return (0, 0, 200, 200)


class TakeoverTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("bcu.session.X11", FakeX11))
        self.sleep = self.enterContext(patch("bcu.session.time.sleep"))

    def session(self, **env):
        session = Session(Settings.from_env({"BCU_MODE": "desktop", **env}))
        session.frame = Frame.for_window(200, 200, 1)
        self.enterContext(patch.object(session, "_focus"))
        self.enterContext(patch.object(session, "_require_window"))
        return session

    def test_input_proceeds_at_expected_position_with_small_jitter(self):
        session = self.session()
        session.move(10, 20)
        session.x11.position = (12, 21)
        session.move(30, 40)
        self.assertEqual(session.x11.position, (30, 40))

    def test_user_movement_stops_input_and_screenshot_allows_resume(self):
        session = self.session()
        session.move(10, 20)
        session.x11.position = (80, 90)
        with self.assertRaisesRegex(UserTookOver, "The user moved the mouse"):
            session.move(30, 40)
        with self.assertRaises(UserTookOver):
            session.move(30, 40)
        self.assertEqual(session.x11.events, [("move", 10, 20)])
        session.screenshot(200)
        session.move(30, 40)
        self.assertEqual(session.x11.position, (30, 40))

    def test_drag_releases_button_and_modifier_after_takeover(self):
        session = self.session(BCU_RESTORE_POINTER="1")

        def move_mouse_mid_drag(_seconds):
            if session.x11.events[-1:] == [("move", 22, 32)]:
                session.x11.position = (180, 160)

        self.sleep.side_effect = move_mouse_mid_drag
        with self.assertRaises(UserTookOver):
            session.drag([(10, 20), (106, 116)], "middle", ["shift"])
        self.assertEqual(session.x11.events, [
            ("move", 10, 20), ("key", 65505, True), ("button", 2, True),
            ("move", 22, 32), ("button", 2, False), ("key", 65505, False),
        ])

    def test_separately_held_button_released_after_takeover(self):
        session = self.session()
        session.mouse_button("left", True)
        session.x11.position = (80, 90)
        with self.assertRaises(UserTookOver):
            session.move(30, 40)
        self.assertEqual(session.x11.events, [("button", 1, True), ("button", 1, False)])

    def test_takeover_disabled_in_virtual_mode_or_by_setting(self):
        for env in ({"BCU_MODE": "virtual"}, {"BCU_TAKEOVER": "off"}):
            with self.subTest(env=env):
                session = self.session(**env)
                session.move(10, 20)
                session.x11.position = (80, 90)
                session.move(30, 40)
                self.assertEqual(session.x11.position, (30, 40))

    def test_takeover_during_scroll(self):
        session = self.session()
        session.x11.interrupt_on = ("button", 5, True)
        with self.assertRaises(UserTookOver):
            session.scroll(10, 20, "down", 3, [])
        self.assertEqual(session.x11.events, [
            ("move", 10, 20), ("button", 5, True), ("button", 5, False),
        ])

    def test_takeover_during_typing(self):
        session = self.session()
        session.x11.interrupt_on = ("key", ord("a"), True)
        with self.assertRaises(UserTookOver):
            session.type_text("ab")
        self.assertEqual(session.x11.events, [("key", ord("a"), True), ("key", ord("a"), False)])

    def test_long_typing_checks_takeover_between_complete_batches(self):
        session = self.session()
        session.x11.interrupt_on = ("key", ord("a"), True)
        with self.assertRaises(UserTookOver):
            session.type_text("a" * 40)
        self.assertEqual(session.x11.key_batches, 1)
        self.assertEqual(session.x11.events, [("key", ord("a"), True),
                                              ("key", ord("a"), False)] * 8)

    def test_long_typing_preserves_shift_and_control_order(self):
        session = self.session()
        with patch.object(session.x11, "plan",
                          side_effect=lambda key: (ord("a"), True) if key == ord("A") else (key, False)):
            session.type_text("aAa\naaaaaaa")
        a, shift, enter = ord("a"), session.x11.shift_keycode, 65293
        tap = [("key", a, True), ("key", a, False)]
        self.assertEqual(session.x11.key_batches, 2)
        self.assertEqual(session.x11.events,
                         tap + [("key", shift, True)] + tap + [("key", shift, False)] + tap
                         + [("key", enter, True), ("key", enter, False)] + tap * 7)

    def test_desktop_click_drag_and_scroll_restore_pointer_when_enabled(self):
        session = self.session(BCU_RESTORE_POINTER="1")
        session.move(20, 30)
        self.assertEqual(session.x11.position, (20, 30))
        for action in (
            lambda: session.click(60, 80, "left", 1, []),
            lambda: session.drag([(50, 90), (90, 110)], "middle", ["shift"]),
            lambda: session.scroll(60, 80, "down", 2, []),
        ):
            action()
            self.assertEqual(session.x11.position, (20, 30))
            self.assertEqual(session.x11.events[-1], ("move", 20, 30))
        session.move(100, 120)
        self.assertEqual(session.x11.position, (100, 120))

    def test_desktop_with_no_setting_and_virtual_mode_keep_action_position(self):
        for env in ({}, {"BCU_MODE": "virtual", "BCU_RESTORE_POINTER": "1"}):
            with self.subTest(env=env):
                session = self.session(**env)
                session.click(60, 80, "left", 1, [])
                self.assertEqual(session.x11.position, (60, 80))

    def test_pointer_is_not_restored_after_user_moves_during_settle(self):
        session = self.session(BCU_RESTORE_POINTER="1")
        session.x11.interrupt_on = ("button", 1, False)
        with self.assertRaises(UserTookOver):
            session.click(60, 80, "left", 1, [])
        self.assertEqual(session.x11.position, (180, 160))
        self.assertEqual(session.x11.events, [
            ("move", 60, 80), ("button", 1, True), ("button", 1, False),
        ])

    def test_pointer_stays_in_place_during_explicit_button_hold(self):
        session = self.session(BCU_RESTORE_POINTER="1")
        session.mouse_button("middle", True)
        session.scroll(80, 90, "down", 1, [])
        session.mouse_button("middle", False)
        self.assertEqual(session.x11.position, (80, 90))
