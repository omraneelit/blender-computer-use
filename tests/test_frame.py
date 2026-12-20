"""Screenshot scaling and coordinate conversion."""
import unittest

from bcu.frame import Frame, fit_scale


class FitScaleTest(unittest.TestCase):
    def test_small_window_is_not_scaled(self):
        self.assertEqual(fit_scale(1200, 800, 1280), 1.0)

    def test_large_window_is_scaled_by_longest_side(self):
        self.assertAlmostEqual(fit_scale(1920, 1080, 960), 0.5)

    def test_rejects_tiny_max_size(self):
        with self.assertRaises(ValueError):
            fit_scale(100, 100, 10)


class FrameTest(unittest.TestCase):
    def test_from_window_rounds_size(self):
        frame = Frame.for_window(1281, 801, 0.5)
        self.assertEqual((frame.width, frame.height), (640, 400))

    def test_to_window_undoes_scale(self):
        frame = Frame.for_window(1600, 1000, 0.5)
        self.assertEqual(frame.to_window(400, 250), (800, 500))

    def test_to_window_clamps_last_pixel(self):
        frame = Frame.for_window(1600, 1000, 0.5)
        self.assertEqual(frame.to_window(799, 499), (1598, 998))

    def test_out_of_bounds_raises(self):
        frame = Frame.for_window(100, 100, 1.0)
        for point in [(-1, 0), (0, -1), (100, 0), (0, 100)]:
            with self.assertRaisesRegex(ValueError, "outside"):
                frame.to_window(*point)

    def test_from_window_is_inverse(self):
        frame = Frame.for_window(1600, 1000, 0.5)
        self.assertEqual(frame.from_window(800, 500), (400, 250))

    def test_region_converts_and_orders_corners(self):
        frame = Frame.for_window(1600, 1000, 0.5)
        self.assertEqual(frame.region_to_window(100, 50, 10, 20), (20, 40, 180, 60))

    def test_region_must_have_area(self):
        frame = Frame.for_window(100, 100, 1.0)
        with self.assertRaises(ValueError):
            frame.region_to_window(10, 10, 10, 50)
