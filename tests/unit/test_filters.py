"""Faz 1: filters.py unit tests (moved from Faz 0's tests/unit/test_mouse_logic.py)."""
import unittest

from mousekontrol.filters import OneEuroFilter


class TestOneEuroFilter(unittest.TestCase):
    def test_first_call_passes_through(self):
        f = OneEuroFilter(freq=30, mincutoff=0.015, beta=0.05)
        self.assertEqual(f(5.0), 5.0)

    def test_smooths_toward_new_value_without_overshoot(self):
        f = OneEuroFilter(freq=30, mincutoff=0.015, beta=0.05)
        f(0.0)
        result = f(100.0)
        self.assertGreater(result, 0.0)
        self.assertLess(result, 100.0)

    def test_reset_clears_state(self):
        f = OneEuroFilter(freq=30, mincutoff=0.015, beta=0.05)
        f(10.0)
        f.reset()
        self.assertEqual(f(50.0), 50.0)


if __name__ == "__main__":
    unittest.main()
