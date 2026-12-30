import unittest

import numpy as np

from omnivision.presentation import black_margins, pause_plan


class PresentationTests(unittest.TestCase):
    def test_four_pauses(self):
        gaps = [(5.29, 8.36), (15.95, 20.36), (24.89, 30.36), (37.19, 45.03)]
        r = pause_plan(45, [dict(start=a, end=b) for a, b in gaps])
        self.assertAlmostEqual(r["long_pauses_s"], 20.76)
        self.assertEqual(r["candidate_cuts_s"][-1], [38.19, 45])
        self.assertEqual(len(r["candidate_cuts_s"]), 4)
        self.assertAlmostEqual(r["preview_duration_s"], 26.8)

    def test_keep_intentional_breaths(self):
        self.assertIsNone(pause_plan(10, [dict(start=1, end=1.41), dict(start=9, end=10)]))
        self.assertIsNone(pause_plan(90, [dict(start=5, end=9)]))
        self.assertIsNone(pause_plan(10, [dict(start=0, end=10)]))
        self.assertIsNone(pause_plan(0, []))

    def test_clamp_and_merge(self):
        r = pause_plan(20, [dict(start=17, end=23), dict(start=15, end=18)])
        self.assertEqual(r["candidate_cuts_s"], [[16, 20]])

    def test_vertical_frame(self):
        frame = np.zeros((192, 108), dtype=np.uint8)
        frame[65:127, :] = 54
        self.assertAlmostEqual(black_margins(frame), 130 / 192)
        self.assertEqual(black_margins(frame.T), 0)
        frame[0:110] = 140
        self.assertEqual(black_margins(frame), 0)

    def test_full_and_empty(self):
        for color in (0, 65, 255):
            self.assertEqual(black_margins(np.full((192, 108), color)), 0)


if __name__ == "__main__":
    unittest.main()
