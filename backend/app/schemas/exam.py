"""Çıkmış soru eşleştirici şemaları ("exam-weighted study").

Akış **%100 offline** çalışır: sorular LLM'e gönderilmez, mevcut hibrit getirim
(``bge-m3`` + BM25) ile ders PDF'lerine eşleştirilir. Bu yüzden yanıt saniyeler
içinde döner ve hiçbir veri cihazdan çıkmaz.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, computed_field

from .common import ApiModel

#: Sorunun slaytlardaki karşılığının gücü (eşleşme skorundan türetilir).
Coverage = Literal["strong", "partial", "weak"]


class ExamMatchPage(ApiModel):
    """Tek bir eşleşen sayfa (tıklanınca PDF önizlemesi açılır)."""

    doc_id: str = ""
    file_name: str = "belge.pdf"
    page_number: int = 0
    chunk_id: str = ""
    score: float = 0.0
    snippet: str = ""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def label(self) -> str:
        """``Dosya.pdf, s. 42`` biçiminde kısa etiket."""
        if self.page_number:
            return f"{self.file_name}, s. {self.page_number}"
        return self.file_name

    @computed_field  # type: ignore[prop-decorator]
    @property
    def can_preview(self) -> bool:
        """Sayfa görüntüsü açılabilir mi (belge kimliği + sayfa bilgisi var mı)?"""
        return bool(self.doc_id) and self.page_number > 0


class ExamQuestionMatch(ApiModel):
    """Tek sınav sorusunun ders materyalindeki en iyi eşleşmeleri."""

    index: int = Field(ge=1)
    question: str
    matches: list[ExamMatchPage] = Field(default_factory=list)
    top_score: float = 0.0
    coverage: Coverage = "weak"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def covered(self) -> bool:
        """Soru slaytlarda en azından kısmen karşılanıyor mu?"""
        return self.coverage != "weak"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def coverage_label(self) -> str:
        return {"strong": "Güçlü", "partial": "Kısmi", "weak": "Zayıf"}[self.coverage]


class ExamHotspot(ApiModel):
    """Sınavda en çok çıkan sayfa (ağırlık yüzdesiyle)."""

    doc_id: str = ""
    file_name: str = "belge.pdf"
    page_number: int = 0
    hits: int = 0
    weight_pct: float = 0.0
    question_indices: list[int] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def label(self) -> str:
        """``Dosya.pdf, s. 42`` biçiminde kısa etiket."""
        if self.page_number:
            return f"{self.file_name}, s. {self.page_number}"
        return self.file_name

    @computed_field  # type: ignore[prop-decorator]
    @property
    def can_preview(self) -> bool:
        return bool(self.doc_id) and self.page_number > 0


class UncoveredQuestion(ApiModel):
    """Slaytlarda karşılığı zayıf kalan soru (çalışma boşluğu)."""

    index: int = Field(ge=1)
    question: str
    best_score: float = 0.0
    best_label: str = ""


class ExamAnalysisRead(ApiModel):
    """``POST /courses/{id}/exam-analyze`` yanıtı."""

    course_id: str
    source: Literal["pdf", "text"] = "text"
    file_name: str = ""
    question_count: int = 0
    question_matches: list[ExamQuestionMatch] = Field(default_factory=list)
    hotspots: list[ExamHotspot] = Field(default_factory=list)
    uncovered_questions: list[UncoveredQuestion] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duration_ms: int = 0
    analyzed_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def covered_count(self) -> int:
        """Slaytlarda karşılığı bulunan soru sayısı."""
        return sum(1 for match in self.question_matches if match.covered)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def coverage_pct(self) -> float:
        """Kapsama oranı (0-100). Soru yoksa ``0.0``."""
        if not self.question_count:
            return 0.0
        return round(100.0 * self.covered_count / self.question_count, 1)
