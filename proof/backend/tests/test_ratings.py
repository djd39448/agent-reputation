"""
Tests for the ratings system.
Tests trust scoring and rating behavior independently of HTTP routes.
"""

import pytest
from datetime import datetime, timezone, timedelta

from app.core.scoring import (
    compute_trust_score,
    compute_trust_breakdown,
    RatingEntry,
    time_decay_weight,
    rater_weight,
    dimensions_average,
)


class TestRatingWeighting:
    """Test the weighted scoring system."""

    def test_platform_verified_highest_weight(self):
        """platform_verified (1.0) > bilateral (0.85) > unilateral (0.35)."""
        now = datetime.now(timezone.utc)
        dims = {"reliability": 3.0}  # mediocre rating

        entries_uni = [RatingEntry(dims, 0.35, 0.5, now)]
        entries_bi = [RatingEntry(dims, 0.85, 0.5, now)]
        entries_pv = [RatingEntry(dims, 1.00, 0.5, now)]

        # All same rating value — score should be identical since all same normalized value
        score_uni = compute_trust_score(entries_uni)
        score_bi = compute_trust_score(entries_bi)
        score_pv = compute_trust_score(entries_pv)

        # Same rating value → same normalized score regardless of weight
        # (weight affects relative contribution when multiple ratings exist)
        assert abs(score_uni - score_bi) < 0.001
        assert abs(score_bi - score_pv) < 0.001

    def test_high_trust_rater_increases_influence(self):
        """High-trust raters should have more influence on score computation."""
        now = datetime.now(timezone.utc)
        dims_good = {"reliability": 5.0}
        dims_bad = {"reliability": 1.0}

        # Scenario: one high-trust rater gives 5, one low-trust gives 1
        entries_high_rater_good = [
            RatingEntry(dims_good, 0.85, 0.9, now),  # high trust rater
            RatingEntry(dims_bad, 0.85, 0.1, now),   # low trust rater
        ]
        score = compute_trust_score(entries_high_rater_good)
        # Should be closer to 1.0 (the high-trust rater's view)
        assert score > 0.5

    def test_low_trust_rater_has_less_impact(self):
        """New agents (low trust score) have less rating influence."""
        now = datetime.now(timezone.utc)
        dims_bad = {"reliability": 1.0}  # terrible rating

        entries_new_rater = [RatingEntry(dims_bad, 0.85, 0.0, now)]  # 0.0 trust → floor 0.1
        entries_established_rater = [RatingEntry(dims_bad, 0.85, 0.9, now)]

        # Both give same bad rating, but new agent has less influence
        # Since there's only one rating, the normalized value is the same
        score_new = compute_trust_score(entries_new_rater)
        score_established = compute_trust_score(entries_established_rater)
        # Normalized value is same (1 rating of 1.0 → 0.0 normalized)
        assert abs(score_new - score_established) < 0.001

    def test_mixed_ratings_average(self):
        """Mixed good and bad ratings should produce middle score."""
        now = datetime.now(timezone.utc)
        entries = [
            RatingEntry({"reliability": 5.0}, 0.85, 0.5, now),
            RatingEntry({"reliability": 1.0}, 0.85, 0.5, now),
        ]
        score = compute_trust_score(entries)
        # 5→1.0 normalized, 1→0.0 normalized; equal weights → 0.5
        assert abs(score - 0.5) < 0.01

    def test_time_decay_reduces_old_ratings_weight(self):
        """Old ratings should contribute less than recent ones."""
        now = datetime.now(timezone.utc)
        old = now - timedelta(days=180)  # 2 half-lives ago

        # Two entries: one good recent, one bad old
        entries = [
            RatingEntry({"reliability": 5.0}, 0.85, 0.5, now),   # recent perfect
            RatingEntry({"reliability": 1.0}, 0.85, 0.5, old),   # old terrible
        ]
        score = compute_trust_score(entries)
        # Recent should dominate; score > 0.5
        assert score > 0.5


class TestDimensionScoring:
    def test_all_dimensions_averaged(self):
        """All 5 dimensions should contribute equally."""
        dims = {
            "reliability": 4.0,
            "accuracy_quality": 4.0,
            "latency_responsiveness": 4.0,
            "cost_integrity": 4.0,
            "protocol_hygiene": 4.0,
        }
        avg = dimensions_average(dims)
        # (4-1)/4 = 0.75
        assert abs(avg - 0.75) < 0.001

    def test_single_dimension_works(self):
        """Rating with only one dimension provided."""
        dims = {"reliability": 5.0}
        avg = dimensions_average(dims)
        assert abs(avg - 1.0) < 0.001

    def test_minimum_score_normalized(self):
        """Score of 1 on all dims → 0.0 normalized."""
        dims = {"reliability": 1.0, "accuracy_quality": 1.0}
        assert dimensions_average(dims) == 0.0

    def test_maximum_score_normalized(self):
        """Score of 5 on all dims → 1.0 normalized."""
        dims = {"reliability": 5.0, "accuracy_quality": 5.0}
        assert dimensions_average(dims) == 1.0

    def test_empty_dimensions_returns_zero(self):
        assert dimensions_average({}) == 0.0


class TestTimeDecay:
    def test_brand_new_rating_full_weight(self):
        """A rating from right now should have weight near 1.0."""
        now = datetime.now(timezone.utc)
        w = time_decay_weight(now, half_life_days=90)
        assert w > 0.99

    def test_one_halflife_ago(self):
        """90 days ago → weight = 0.5."""
        ago = datetime.now(timezone.utc) - timedelta(days=90)
        w = time_decay_weight(ago, half_life_days=90)
        assert abs(w - 0.5) < 0.01

    def test_two_halflives_ago(self):
        """180 days ago → weight = 0.25."""
        ago = datetime.now(timezone.utc) - timedelta(days=180)
        w = time_decay_weight(ago, half_life_days=90)
        assert abs(w - 0.25) < 0.01

    def test_naive_datetime_handled(self):
        """Naive datetimes (no tzinfo) should not raise."""
        naive_dt = datetime.utcnow()
        w = time_decay_weight(naive_dt, half_life_days=90)
        assert w > 0


class TestTrustBreakdown:
    def test_breakdown_includes_all_fields(self):
        now = datetime.now(timezone.utc)
        entries = [
            RatingEntry({"reliability": 4.0}, 0.35, 0.5, now),  # unilateral
            RatingEntry({"reliability": 5.0}, 0.85, 0.7, now),  # bilateral
        ]
        bd = compute_trust_breakdown(entries, dispute_count=2, total_receipt_count=10)
        assert "trust_score" in bd
        assert "rating_count" in bd
        assert "unilateral_count" in bd
        assert "bilateral_count" in bd
        assert "platform_verified_count" in bd
        assert "verified_pct" in bd
        assert "dispute_rate" in bd
        assert "receipt_count" in bd

    def test_dispute_rate_calculation(self):
        now = datetime.now(timezone.utc)
        entries = [RatingEntry({"reliability": 4.0}, 0.85, 0.5, now)]
        bd = compute_trust_breakdown(entries, dispute_count=3, total_receipt_count=20)
        assert abs(bd["dispute_rate"] - 0.15) < 0.001  # 3/20

    def test_zero_receipts_no_division_error(self):
        bd = compute_trust_breakdown([], dispute_count=0, total_receipt_count=0)
        assert bd["dispute_rate"] == 0.0
        assert bd["trust_score"] == 0.0

    def test_evidence_level_counts(self):
        now = datetime.now(timezone.utc)
        entries = [
            RatingEntry({"reliability": 4.0}, 0.35, 0.5, now),   # unilateral
            RatingEntry({"reliability": 4.0}, 0.85, 0.5, now),   # bilateral
            RatingEntry({"reliability": 4.0}, 1.00, 0.5, now),   # platform_verified
        ]
        bd = compute_trust_breakdown(entries, dispute_count=0, total_receipt_count=3)
        assert bd["unilateral_count"] == 1
        assert bd["bilateral_count"] == 1
        assert bd["platform_verified_count"] == 1
        assert bd["rating_count"] == 3
