import unittest
from unittest.mock import Mock, patch

from bcu import server
from bcu.frame import Frame
from bcu.server import click, screenshot


class ScreenshotTest(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.screenshot.return_value = (b"png data", Frame.for_window(800, 600, 0.5))
        self.session.run_python.return_value = {
            "ok": True,
            "result": repr({
                "mode": "EDIT_MESH", "active": "Cube", "selected": ["Cube"],
                "tool": "builtin.select_box", "frame": 7,
            }),
        }
        self.enterContext(patch.object(server, "session", self.session, create=True))

    def test_screenshot_includes_state_by_default(self):
        note, _ = screenshot(max_size=400)
        for label in ("mode=EDIT_MESH", 'active="Cube"', 'selected=["Cube"]',
                      "tool=builtin.select_box", "frame=7"):
            self.assertIn(label, note)
        self.session.run_python.assert_called_once()

    def test_state_false_skips_bridge(self):
        note, _ = screenshot(max_size=400, state=False)
        self.assertNotIn("mode=", note)
        self.session.run_python.assert_not_called()

    def test_busy_bridge_still_returns_image(self):
        self.session.run_python.side_effect = RuntimeError("Blender did not answer")
        note, image = screenshot(max_size=400)
        self.assertIn("Scene state unavailable", note)
        self.assertEqual(image.to_image_content().mimeType, "image/png")

    def test_action_default_still_returns_original_text_content(self):
        result = click(20, 30)
        self.assertEqual(result.content[0].text, "Clicked (20, 30) with left ×1.")
        self.assertEqual(result.structuredContent, {"result": "Clicked (20, 30) with left ×1."})
        self.session.screenshot.assert_not_called()

    def test_action_with_look_returns_one_note_and_one_image(self):
        result = click(20, 30, look=True, max_size=400)
        self.session.click.assert_called_once_with(20, 30, "left", 1, [])
        self.session.screenshot.assert_called_once_with(400)
        note, image = result.content
        self.assertIn("Clicked (20, 30)", note.text)
        self.assertIn("400 × 300", note.text)
        self.assertEqual(image.mimeType, "image/png")

    def test_action_reports_success_if_follow_up_capture_fails(self):
        self.session.screenshot.side_effect = RuntimeError("Window is off screen.")
        result = click(20, 30, look=True, max_size=400)
        self.session.click.assert_called_once_with(20, 30, "left", 1, [])
        self.assertEqual(len(result.content), 1)
        self.assertIn("Clicked (20, 30)", result.content[0].text)
        self.assertIn("Window is off screen.", result.content[0].text)
