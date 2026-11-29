"""SM-2 aralıklı tekrar testleri."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.services.srs import MIN_EASE, SrsState, review

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_first_success_schedules_one_day() -> None:
    result = review(SrsState(), 4, now=NOW)
    assert result.repetitions == 1
    assert result.interval_days == 1
    assert result.due_at == NOW + timedelta(days=1)


def test_second_success_schedules_six_days() -> None:
    result = review(SrsState(interval_days=1, repetitions=1), 4, now=NOW)
    assert result.repetitions == 2
    assert result.interval_days == 6


def test_third_success_multiplies_by_ease() -> None:
    state = SrsState(ease_factor=2.5, interval_days=6, repetitions=2)
    result = review(state, 5, now=NOW)
    assert result.interval_days == round(6 * result.ease_factor)


def test_failure_resets_repetitions() -> None:
    state = SrsState(ease_factor=2.5, interval_days=40, repetitions=6)
    result = review(state, 2, now=NOW)
    assert result.repetitions == 0
    assert result.interval_days == 1


def test_ease_never_drops_below_minimum() -> None:
    state = SrsState(ease_factor=1.4, interval_days=10, repetitions=3)
    for _ in range(4):
        result = review(state, 3, now=NOW)
        assert result.ease_factor >= MIN_EASE
        state = SrsState(result.ease_factor, result.interval_days, result.repetitions)


def test_quality_is_clamped() -> None:
    result = review(SrsState(), 99, now=NOW)
    assert result.quality == 5
