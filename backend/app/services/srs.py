"""SM-2 (SuperMemo 2) aralıklı tekrar algoritması.

Kalite puanı (``quality``): 0-2 tekrar gerekli, 3 zor, 4 iyi, 5 kolay.
Kartın ``ease_factor`` değeri 1.3'ün altına inmez; yanlış cevapta seri sıfırlanır.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

MIN_EASE = 1.3
DEFAULT_EASE = 2.5


@dataclass(slots=True)
class SrsState:
    ease_factor: float = DEFAULT_EASE
    interval_days: int = 0
    repetitions: int = 0


@dataclass(slots=True)
class SrsResult:
    ease_factor: float
    interval_days: int
    repetitions: int
    due_at: datetime
    quality: int


def review(state: SrsState, quality: int, *, now: datetime | None = None) -> SrsResult:
    """Bir tekrarı işler ve kartın yeni durumunu döndürür."""
    score = max(0, min(5, int(quality)))
    moment = now or datetime.now(UTC)

    ease = max(MIN_EASE, float(state.ease_factor or DEFAULT_EASE))
    repetitions = max(0, int(state.repetitions or 0))
    interval = max(0, int(state.interval_days or 0))

    if score < 3:
        repetitions = 0
        interval = 1
    else:
        ease = ease + (0.1 - (5 - score) * (0.08 + (5 - score) * 0.02))
        ease = max(MIN_EASE, round(ease, 4))
        if repetitions == 0:
            interval = 1
        elif repetitions == 1:
            interval = 6
        else:
            interval = max(1, round(interval * ease))
        repetitions += 1

    return SrsResult(
        ease_factor=round(ease, 4),
        interval_days=interval,
        repetitions=repetitions,
        due_at=moment + timedelta(days=interval),
        quality=score,
    )
