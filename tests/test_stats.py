"""Wilson interval tests, including the cases the normal approximation ruins."""

import unittest

from fabcite.stats import wilson


class TestWilson(unittest.TestCase):
    def test_zero_successes_has_a_nonzero_upper_bound(self):
        # The whole reason for Wilson over the normal approximation: 0/40 is
        # not "0% plus or minus nothing".
        p, lo, hi = wilson(0, 40)
        self.assertEqual(p, 0.0)
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 0.05)

    def test_all_successes_has_a_below_one_lower_bound(self):
        p, lo, hi = wilson(40, 40)
        self.assertEqual(p, 1.0)
        self.assertLess(lo, 0.95)
        self.assertEqual(hi, 1.0)

    def test_known_value(self):
        # Textbook check: 10/100 gives roughly 5.5% to 17.4%.
        p, lo, hi = wilson(10, 100)
        self.assertAlmostEqual(p, 0.10)
        self.assertAlmostEqual(lo, 0.0552, places=3)
        self.assertAlmostEqual(hi, 0.1743, places=3)

    def test_bounds_stay_inside_zero_one(self):
        for k, n in ((0, 1), (1, 1), (1, 3), (7, 9), (13, 41)):
            _, lo, hi = wilson(k, n)
            self.assertGreaterEqual(lo, 0.0)
            self.assertLessEqual(hi, 1.0)
            self.assertLessEqual(lo, hi)

    def test_interval_narrows_as_n_grows(self):
        _, lo_small, hi_small = wilson(5, 10)
        _, lo_big, hi_big = wilson(500, 1000)
        self.assertGreater(hi_small - lo_small, hi_big - lo_big)

    def test_empty_sample_is_maximally_uncertain(self):
        self.assertEqual(wilson(0, 0), (0.0, 0.0, 1.0))

    def test_impossible_count_raises(self):
        with self.assertRaises(ValueError):
            wilson(5, 3)


if __name__ == "__main__":
    unittest.main()
