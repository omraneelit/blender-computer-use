import unittest

from bcu.frame import Frame
from bcu.viewport import Region, screenshot_to_blender


class RegionTest(unittest.TestCase):
    def test_region_coordinates_flip_y_and_include_offset(self):
        frame = Frame.for_window(1200, 800, 1)
        region = Region(40, 100, 700, 500)
        self.assertEqual(region.project(frame, 60, 150), (100, 550))
        self.assertEqual(screenshot_to_blender(frame, 100, 550), (100, 250))
        self.assertEqual(region.rectangle(frame), (40, 200, 700, 500))

    def test_scaled_frame_round_trip_and_rectangle(self):
        frame = Frame.for_window(1200, 800, 0.5)
        region = Region(40, 100, 700, 500)
        self.assertEqual(region.project(frame, 60, 150), (50, 275))
        self.assertEqual(screenshot_to_blender(frame, 50, 275), (100, 250))
        self.assertEqual(region.rectangle(frame), (20, 100, 350, 250))

    def test_projection_rejects_points_outside_region(self):
        frame = Frame.for_window(1200, 800, 1)
        region = Region(40, 100, 700, 500)
        for x, y in [(-1, 200), (700, 200), (10, -1), (10, 500)]:
            self.assertIsNone(region.project(frame, x, y))

    def test_projection_stays_inside_scaled_screenshot(self):
        frame = Frame.for_window(1200, 800, 0.5)
        region = Region(0, 0, 1200, 800)
        self.assertEqual(region.project(frame, 1199, 0), (599, 399))
