"""
Composite Trust Score computation.

Formula:
  trust = Σ (rating_value * evidence_weight * rater_weight * time_weight)
        / Σ (evidence_weight * rater_weight * time_weight)

Where:
  - evidence_weight: from receipt.confidence_weight (0.35 / 0.85 / 1.0)
  - rater_weight: rater's current trust_score (0.1–1.0, floor at 0.1 for new agents)
  - time_weight: exponential decay based on age
"""

import math
from datetime import datetime, timezone
from typing import Optional


def time_decay_weight(created_at: datetime, half_life_days: int = 90) -> float:
    """
    Exponential time decay.
    Weight = 0.5 ^ (age_days / half_life_days)
    Recent ratings count more.
    """
    now = datetime.now(timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    age_days = (now - created_at).total_seconds() / 86400.0
    age_days = max(0.0, age_days)
    return math.pow(0.5, age_days / half_life_days)


def rater_weight(rater_trust_score: Optional[float]) -> float:
    """Floor rater influence at 0.1 for new/unknown agents."""
    if rater_trust_score is None:
        return 0.1
    return max(0.1, min(1.0, rater_trust_score))


def dimensions_average(dimensions: dict) -> float:
    """
    Average all numeric dimension values (1–5 scale → normalized 0–1).
    """
    if not dimensions:
        return 0.0
    values = [float(v) for v in dimensions.values() if isinstance(v, (int, float))]
    if not values:
        return 0.0
    raw_avg = sum(values) / len(values)
    # normalize 1–5 → 0–1
    return (raw_avg - 1.0) / 4.0


class RatingEntry:
    """Lightweight DTO for scoring computation."""

    def __init__(
        self,
        dimensions: dict,
        evidence_weight: float,
        rater_trust_score: Optional[float],
        created_at: datetime,
    ):
        self.dimensions = dimensions
        self.evidence_weight = evidence_weight
        self.rater_trust_score = rater_trust_score
        self.created_at = created_at


def compute_trust_score(
    ratings: list[RatingEntry],
    half_life_days: int = 90,
) -> float:
    """
    Compute weighted trust score in [0.0, 1.0].
    Returns 0.0 if no ratings.
    """
    if not ratings:
        return 0.0

    numerator = 0.0
    denominator = 0.0

    for r in ratings:
        ev_w = r.evidence_weight
        rt_w = rater_weight(r.rater_trust_score)
        t_w = time_decay_weight(r.created_at, half_life_days)
        val = dimensions_average(r.dimensions)

        combined_weight = ev_w * rt_w * t_w
        numerator += val * combined_weight
        denominator += combined_weight

    if denominator == 0:
        return 0.0

    return round(numerator / denominator, 4)


def compute_trust_breakdown(
    ratings: list[RatingEntry],
    dispute_count: int,
    total_receipt_count: int,
    half_life_days: int = 90,
) -> dict:
    """
    Return trust score + detailed breakdown metadata.
    """
    score = compute_trust_score(ratings, half_life_days)

    # Count by evidence level (approximate from weight)
    unilateral = sum(1 for r in ratings if r.evidence_weight <= 0.40)
    bilateral = sum(1 for r in ratings if 0.40 < r.evidence_weight <= 0.90)
    platform_verified = sum(1 for r in ratings if r.evidence_weight > 0.90)

    total = len(ratings)
    verified_pct = round(platform_verified / total * 100, 1) if total else 0.0
    dispute_rate = round(dispute_count / max(total_receipt_count, 1), 4)

    return {
        "trust_score": score,
        "rating_count": total,
        "unilateral_count": unilateral,
        "bilateral_count": bilateral,
        "platform_verified_count": platform_verified,
        "verified_pct": verified_pct,
        "dispute_rate": dispute_rate,
        "receipt_count": total_receipt_count,
    }
