"""Feynman aktif öğrenme ve kavram yanılgısı tespiti şemaları.

Öğrenci bir konuyu kendi cümleleriyle anlatır; servis bu anlatımı ders
materyaline göre puanlar. ``score`` 0-100 arasındadır ve ``mastery`` rozetine
eşlenir; arayüz bu eşlemeyi yeniden hesaplamak zorunda kalmaz.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, computed_field

from .chat import Citation
from .common import ApiModel

#: Kavram yanılgısı şiddeti (arayüzde rozet rengi olarak kullanılır).
Severity = Literal["low", "medium", "high"]


class MasteryLevel(StrEnum):
    """Puanın sözel karşılığı (Feynman rozetleri)."""

    BEGINNER = "beginner"
    DEVELOPING = "developing"
    PROFICIENT = "proficient"
    MASTERED = "mastered"

    @classmethod
    def from_score(cls, score: int) -> MasteryLevel:
        """0-100 puanı ustalık seviyesine çevirir (sınırlar dahil)."""
        if score >= 85:
            return cls.MASTERED
        if score >= 65:
            return cls.PROFICIENT
        if score >= 40:
            return cls.DEVELOPING
        return cls.BEGINNER

    @property
    def label(self) -> str:
        """Kullanıcıya gösterilen Türkçe etiket."""
        return _MASTERY_LABELS[self]


_MASTERY_LABELS: dict[MasteryLevel, str] = {
    MasteryLevel.BEGINNER: "Başlangıç",
    MasteryLevel.DEVELOPING: "Gelişiyor",
    MasteryLevel.PROFICIENT: "İyi",
    MasteryLevel.MASTERED: "Ustalaştı",
}


class FeynmanEvaluateRequest(ApiModel):
    """Anlatımı değerlendirme isteği."""

    topic: str = Field(
        min_length=2, max_length=200, description="Anlatılan konu (örn. Zincir kuralı)."
    )
    explanation: str = Field(
        min_length=20,
        max_length=6000,
        description="Öğrencinin konuyu kendi cümleleriyle anlatımı.",
    )
    top_k: int | None = Field(
        default=None, ge=1, le=20, description="Getirilecek bağlam parçası sayısı."
    )


class Misconception(ApiModel):
    """Bağlamla çelişen tek bir yanlış anlama ve doğrusu."""

    misconception: str = Field(min_length=1, max_length=600)
    correction: str = Field(min_length=1, max_length=1500)
    severity: Severity = "medium"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def severity_label(self) -> str:
        return {"low": "Düşük", "medium": "Orta", "high": "Yüksek"}[self.severity]


class FeynmanEvaluation(ApiModel):
    """Tek bir Feynman değerlendirmesinin sonucu (kayıt öncesi/sonrası)."""

    score: int = Field(ge=0, le=100)
    mastery: MasteryLevel
    feedback: str = ""
    missing_points: list[str] = Field(default_factory=list)
    misconceptions: list[Misconception] = Field(default_factory=list)
    follow_up_question: str = ""
    citations: list[Citation] = Field(default_factory=list)
    retrieved_chunks: int = 0
    model: str = ""
    engine: str = ""
    provider: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""
    latency_ms: int = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def mastery_label(self) -> str:
        return self.mastery.label

    @computed_field  # type: ignore[prop-decorator]
    @property
    def misconception_count(self) -> int:
        return len(self.misconceptions)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def passed(self) -> bool:
        """Ustalık eşiği: ``iyi`` ve üzeri (>= 65) geçmiş sayılır."""
        return self.score >= 65


class FeynmanSessionRead(FeynmanEvaluation):
    """SQLite'a kaydedilmiş değerlendirme (geçmiş listesi)."""

    id: str
    course_id: str
    topic: str
    explanation: str
    created_at: datetime
