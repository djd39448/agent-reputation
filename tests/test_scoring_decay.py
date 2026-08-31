#!/usr/bin/env python3
"""Property tests for the trust-score decay math (app/core/scoring.py).

What is pinned here is the contract the README and module docstring advertise:
exponential decay with a 90-day half-life, rater weight floored at 0.1,
dimensions on a 1-5 scale normalized to 0-1, score inside [0, 1].  Where the
implementation's actual behavior differs from what a reader would expect, the
test documents the ACTUAL behavior and says so - a pinned surprise is the
finding, and ALGORITHM.md (same PR) records it for integrators.
"""

import math
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scoring  # noqa: E402

FROZEN_NOW = datetime(2026, 8, 31, 12, 0, 0, tzinfo=timezone.utc)


def frozen_now(tz=None):
    return FROZEN_NOW


def entry(days_old, dims=None, ev_w=1.0, rater=1.0):
    return scoring.RatingEntry(
        dimensions=dims if dims is not None else {"quality": 5},
        evidence_weight=ev_w,
        rater_trust_score=rater,
        created_at=FROZEN_NOW - timedelta(days=days_old),
    )


class TestTimeDecay(unittest.TestCase):
    def test_half_life_is_exact(self):
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            w = scoring.time_decay_weight(FROZEN_NOW - timedelta(days=90), half_life_days=90)
        self.assertAlmostEqual(w, 0.5, places=9)

    def test_two_half_lives_quarter(self):
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            w = scoring.time_decay_weight(FROZEN_NOW - timedelta(days=180), half_life_days=90)
        self.assertAlmostEqual(w, 0.25, places=9)

    def test_monotonic_in_age(self):
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            weights = [scoring.time_decay_weight(FROZEN_NOW - timedelta(days=d), 90)
                       for d in (0, 1, 30, 90, 365, 3650)]
        self.assertTrue(all(a > b for a, b in zip(weights, weights[1:])))

    def test_fresh_rating_weighs_one(self):
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            self.assertAlmostEqual(scoring.time_decay_weight(FROZEN_NOW, 90), 1.0, places=9)

    def test_future_timestamp_clamps_to_zero_age(self):
        # Clock skew from a submitting agent must not produce weight > 1.
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            self.assertEqual(scoring.time_decay_weight(FROZEN_NOW + timedelta(days=5), 90), 1.0)

    def test_naive_datetime_treated_as_utc(self):
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            naive = (FROZEN_NOW - timedelta(days=90)).replace(tzinfo=None)
            self.assertAlmostEqual(scoring.time_decay_weight(naive, 90), 0.5, places=9)


class TestRaterWeight(unittest.TestCase):
    def test_none_floors_at_point_one(self):
        self.assertEqual(scoring.rater_weight(None), 0.1)

    def test_below_floor_clamped(self):
        self.assertEqual(scoring.rater_weight(0.02), 0.1)

    def test_above_cap_clamped(self):
        self.assertEqual(scoring.rater_weight(1.7), 1.0)


class TestDimensionsAverage(unittest.TestCase):
    def test_scale_endpoints(self):
        self.assertEqual(scoring.dimensions_average({"q": 5}), 1.0)
        self.assertEqual(scoring.dimensions_average({"q": 1}), 0.0)
        self.assertAlmostEqual(scoring.dimensions_average({"q": 3}), 0.5)

    def test_empty_dimensions_score_zero(self):
        self.assertEqual(scoring.dimensions_average({}), 0.0)

    def test_non_numeric_values_are_silently_dropped(self):
        # PINNED SURPRISE (see ALGORITHM.md): a dimension submitted with a
        # string value vanishes instead of erroring - {"q": 5, "speed": "fast"}
        # scores exactly like {"q": 5}.  Integrators must not rely on
        # dimension-count integrity.
        self.assertEqual(scoring.dimensions_average({"q": 5, "speed": "fast"}), 1.0)

    def test_out_of_scale_values_escape_zero_one(self):
        # PINNED SURPRISE (see ALGORITHM.md): no range validation - a 0 or a 7
        # produces a value outside [0, 1] and moves the trust score with it.
        self.assertLess(scoring.dimensions_average({"q": 0}), 0.0)
        self.assertGreater(scoring.dimensions_average({"q": 7}), 1.0)


class TestCompositeScore(unittest.TestCase):
    def test_identical_ratings_score_their_value(self):
        # Any weights at all: if every rating says the same thing, the score is
        # that thing.  Guards the normalization, not the weighting.
        rs = [entry(0, {"q": 5}, 0.35, 0.1), entry(400, {"q": 5}, 1.0, 1.0)]
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            self.assertAlmostEqual(scoring.compute_trust_score(rs), 1.0, places=4)

    def test_no_ratings_is_zero(self):
        self.assertEqual(scoring.compute_trust_score([]), 0.0)

    def test_recency_wins_given_equal_everything_else(self):
        old_low = entry(365, {"q": 2}, 1.0, 1.0)
        new_high = entry(1, {"q": 5}, 1.0, 1.0)
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            s = scoring.compute_trust_score([old_low, new_high])
        # midpoint of the two values is 0.5; the fresh 5 must pull above it
        self.assertGreater(s, 0.5)

    def test_score_is_rounded_to_four_places(self):
        rs = [entry(10, {"q": 4}, 0.85, 0.5), entry(200, {"q": 2}, 0.35, 0.3)]
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            s = scoring.compute_trust_score(rs)
        self.assertEqual(s, round(s, 4))


class TestBreakdownBands(unittest.TestCase):
    def test_canonical_evidence_weights_map_to_bands(self):
        rs = [entry(1, ev_w=0.35), entry(2, ev_w=0.85), entry(3, ev_w=1.0)]
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            b = scoring.compute_trust_breakdown(rs, dispute_count=1, total_receipt_count=10)
        self.assertEqual((b["unilateral_count"], b["bilateral_count"], b["platform_verified_count"]), (1, 1, 1))
        self.assertEqual(b["verified_pct"], round(1 / 3 * 100, 1))

    def test_dispute_rate_zero_denominator_safe(self):
        with mock.patch.object(scoring, "datetime") as dt:
            dt.now.side_effect = frozen_now
            b = scoring.compute_trust_breakdown([], dispute_count=0, total_receipt_count=0)
        self.assertEqual(b["dispute_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
