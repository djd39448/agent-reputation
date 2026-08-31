# Trust score algorithm (as implemented, app/core/scoring.py)

Formula (weighted mean over ratings):

  trust = sum(value * evidence_weight * rater_weight * time_weight)
        / sum(       evidence_weight * rater_weight * time_weight)

- value: mean of numeric dimension values on the 1-5 scale, normalized (avg - 1) / 4.
- evidence_weight: receipt confidence tier (0.35 unilateral / 0.85 bilateral / 1.0 platform-verified).
- rater_weight: the rater's own current trust score, clamped to [0.1, 1.0] (new agents floor at 0.1).
- time_weight: 0.5 ^ (age_days / half_life_days), half-life default 90 days. A rating
  exactly one half-life old weighs exactly 0.5; future-dated ratings clamp to age 0 (weight 1.0).
- Empty rating set scores 0.0. Final score rounds to 4 decimal places.

Properties pinned by tests/test_scoring_decay.py: exact half-life points, monotonicity
in age, naive datetimes treated as UTC, identical ratings score their own value,
recency wins under equal weights, band mapping for the three canonical evidence tiers.

## Behavior integrators should know (pinned, not necessarily intended)

1. Non-numeric dimension values are silently dropped. {"q": 5, "speed": "fast"} scores
   exactly like {"q": 5}. Dimension-count integrity is not enforced; validate at the edge.
2. Out-of-scale dimension values escape [0, 1]. {"q": 0} scores below 0, {"q": 7} above 1,
   and the composite follows them. There is no range check between submitted dimensions
   and the 1-5 contract.
3. time_weight reads the wall clock at call time, so a score is a function of WHEN you
   ask. Two identical reads a day apart differ by ~0.8% per 90-day half-life in relative
   weight. That is correct for a decaying score - but it means scores are not replayable
   without freezing time, which is why the test suite mocks datetime.now.
