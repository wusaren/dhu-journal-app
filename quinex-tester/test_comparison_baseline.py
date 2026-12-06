"""Offline baseline of the arithmetic layer, after two comparable claims were paired."""
import unittest

from claim_compare import _classify_pair


class ComparisonBaseline(unittest.TestCase):
    def test_synthetic_pairs(self):
        # Only verified scalar durations can be compared across different units.
        cases = [
            (120, 'ms', 120, 'ms', 'exact_match', 0),
            (120, 'ms', 155, 'ms', 'numeric_mismatch', 35),
            (0.921, 'F1', 0.922, 'F1', 'near_mismatch', 0.001),
            (120, 'ms', 0.12, 's', 'exact_match', 0),
            (3, '%', 3, '百分点', 'ambiguous_match', None),
            (10, '', 10, '', 'ambiguous_match', None),
        ]
        for a, unit_a, b, unit_b, status, delta in cases:
            with self.subTest(a=a, unit_a=unit_a, b=b, unit_b=unit_b):
                result = _classify_pair({'value': a, 'unit': unit_a}, {'value': b, 'unit': unit_b},
                                        abs_tolerance=.02, relative_tolerance=.002, strict_units=True)
                self.assertEqual((result[0], result[3]), (status, delta))
