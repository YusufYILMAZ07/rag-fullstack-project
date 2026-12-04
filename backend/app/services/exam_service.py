"""Çıkmış sınav sorularını ders materyaline eşleştiren %100 offline servis.

Neden LLM yok?
--------------
Çıkmış soru analizi "soru hangi sayfadan çıkmış" sorusunu yanıtlar; bunun için
üretici modele ihtiyaç yoktur. Mevcut :class:`HybridRetriever` (``bge-m3`` +
BM25 + RRF) her soruyu indekslenmiş sayfalara karşı arar. Böylece 40 soruluk bir
sınav saniyeler içinde analiz edilir, kota/maliyet oluşmaz ve veri cihazdan
çıkmaz.

Çıktılar
--------
* ``question_matches`` — soru başına en iyi 3 sayfa (tıklanabilir kanıt).
* ``hotspots`` — sınavda en çok çıkan sayfalar ve ağırlık yüzdeleri.
* ``uncovered_questions`` — slaytlarda karşılığı zayıf kalan sorular.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Sequence
from typing import Any

from ..core.config import Settings
from ..core.errors import ValidationAppError
from ..core.utils import utcnow
from ..rag.retriever import HybridRetriever, RetrievedChunk
from ..schemas.exam import (
    ExamAnalysisRead,
    ExamHotspot,
    ExamMatchPage,
    ExamQuestionMatch,
    UncoveredQuestion,
)

logger = logging.getLogger(__name__)

#: Tek analizde işlenecek en fazla soru (uzun PDF'lerde süre sınırlı kalsın).
MAX_QUESTIONS = 40
#: Soru başına döndürülen en iyi eşleşme sayısı.
MATCH_TOP_K = 3
#: Aynı anda çalışan getirim sayısı (8 GB cihazda bellek/CPU dengesi).
MATCH_CONCURRENCY = 4
#: Tek hotspot listesinde gösterilecek en fazla sayfa.
MAX_HOTSPOTS = 12
#: Alıntı (snippet) uzunluğu.
SNIPPET_CHARS = 220
#: RRF füzyon skoru eşikleri: ``score = Σ 1/(k+rank)`` (k=60) olduğundan
#: iki listede 1. sıra ≈ 0.033, tek listede 3. sıra ≈ 0.016'dır.
STRONG_SCORE = 0.020
PARTIAL_SCORE = 0.012

#: ``1.``, ``12)``, ``Soru 7:`` gibi soru başlangıçları (satır başında).
_QUESTION_START_RE = re.compile(
    r"(?im)^[ \t]*(?:soru[ \t]*)?(?P<number>\d{1,3})[ \t]*[\.\)\-–:][ \t]*"
)
#: Numarasız ``Soru`` blokları (nokta olmadan).
_SORU_WORD_RE = re.compile(r"(?im)^[ \t]*soru[ \t]*(?P<number>\d{1,3})?[ \t]*[\.\):\-–]?")
#: Paragraf ayırıcı (numaralandırma yoksa yedek bölütleme).
_PARAGRAPH_RE = re.compile(r"\n\s*\n")
#: Bir metin parçasının soru sayılması için gereken en kısa uzunluk.
MIN_QUESTION_CHARS = 8
#: Çok uzun tek soru metinleri getirim için kırpılır (bağlam şişmesin).
MAX_QUESTION_CHARS = 1200


def _clean(text: str) -> str:
    """Satır sonlarını tek boşluğa indirger (PDF'ten gelen kopuk satırlar)."""
    return " ".join(str(text or "").split())


def _snippet(text: str, *, limit: int = SNIPPET_CHARS) -> str:
    """Parça metnini tek satırlık kısa alıntıya indirger."""
    cleaned = _clean(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _coverage(score: float) -> str:
    """RRF füzyon skorunu kapsama etiketine çevirir (``strong``/``partial``/``weak``)."""
    if score >= STRONG_SCORE:
        return "strong"
    if score >= PARTIAL_SCORE:
        return "partial"
    return "weak"


def split_questions(text: str, *, limit: int = MAX_QUESTIONS) -> tuple[list[str], list[str]]:
    """Sınav metnini bireysel sorulara ayırır (en fazla ``limit`` soru).

    Öncelik sırası: ``1.``/``2)``/``Soru 3:`` gibi numaralı başlangıçlar → çift
    satır sonuyla ayrılmış paragraflar → metnin tamamı tek soru. Dönen ikinci
    değer kullanıcıya gösterilebilecek uyarılardır.
    """
    raw = str(text or "").strip()
    warnings: list[str] = []
    if not raw:
        return [], warnings

    starts = list(_QUESTION_START_RE.finditer(raw))
    if len(starts) < 2:
        # Numara yok: ``Soru`` kelimesiyle başlayan blokları dene.
        starts = [match for match in _SORU_WORD_RE.finditer(raw) if match.group(0).strip()]

    questions: list[str] = []
    if len(starts) >= 2:
        for position, match in enumerate(starts):
            end = starts[position + 1].start() if position + 1 < len(starts) else len(raw)
            body = _clean(raw[match.end() : end])
            if len(body) >= MIN_QUESTION_CHARS:
                questions.append(body[:MAX_QUESTION_CHARS])

    if not questions:
        # Numarasız sınav: paragraflara böl; hiçbiri yoksa metnin tamamı.
        paragraphs = [
            _clean(part) for part in _PARAGRAPH_RE.split(raw) if len(_clean(part)) >= 20
        ]
        questions = [part[:MAX_QUESTION_CHARS] for part in paragraphs] or [
            _clean(raw)[:MAX_QUESTION_CHARS]
        ]
        if len(questions) == 1:
            warnings.append(
                "Sorular numaralandırılmadığı için sınav metni tek soru olarak eşleştirildi. "
                "Daha isabetli analiz için soruları '1.', '2.' gibi ayırın."
            )

    if len(questions) > limit:
        warnings.append(
            f"Sınav {len(questions)} soru içeriyor; ilk {limit} soru analiz edildi."
        )
        questions = questions[:limit]
    return questions, warnings


class ExamService:
    """Çıkmış sınav soruları ↔ ders PDF'leri eşleştiricisi (LLM çağırmaz)."""

    def __init__(self, settings: Settings, retriever: HybridRetriever) -> None:
        self._settings = settings
        self._retriever = retriever

    async def analyze(
        self,
        *,
        course_id: str,
        questions_text: str,
        source: str = "text",
        file_name: str = "",
        document_ids: Sequence[str] | None = None,
        max_questions: int = MAX_QUESTIONS,
    ) -> ExamAnalysisRead:
        """Sınav metnini sorulara ayırır ve her soruyu ders materyaline eşleştirir."""
        started = time.perf_counter()
        questions, warnings = split_questions(questions_text, limit=max_questions)
        if not questions:
            raise ValidationAppError(
                "Sınav metninden soru çıkarılamadı. Metni yapıştırın veya okunabilir bir "
                "sınav PDF'i yükleyin."
            )

        semaphore = asyncio.Semaphore(MATCH_CONCURRENCY)

        async def match(index: int, question: str) -> ExamQuestionMatch:
            async with semaphore:
                chunks = await self._retrieve(question, course_id, document_ids, warnings, index)
            pages = [self._page(chunk) for chunk in chunks]
            top_score = pages[0].score if pages else 0.0
            return ExamQuestionMatch(
                index=index,
                question=question,
                matches=pages,
                top_score=round(top_score, 4),
                coverage=_coverage(top_score),
            )

        matches = list(
            await asyncio.gather(
                *(match(index, question) for index, question in enumerate(questions, start=1))
            )
        )

        return ExamAnalysisRead(
            course_id=course_id,
            source="pdf" if source == "pdf" else "text",
            file_name=file_name,
            question_count=len(matches),
            question_matches=matches,
            hotspots=self._hotspots(matches),
            uncovered_questions=self._uncovered(matches),
            warnings=warnings,
            duration_ms=int((time.perf_counter() - started) * 1000),
            analyzed_at=utcnow(),
        )

    # ----------------------------------------------------------------- internal
    async def _retrieve(
        self,
        question: str,
        course_id: str,
        document_ids: Sequence[str] | None,
        warnings: list[str],
        index: int,
    ) -> list[RetrievedChunk]:
        """Tek soru için hibrit getirim; hata soruyu boş eşleşmeyle sürdürür."""
        try:
            return await self._retriever.retrieve(
                question,
                course_id=course_id,
                document_ids=document_ids,
                top_k=MATCH_TOP_K,
            )
        except Exception as exc:  # tek soru hatası tüm analizi düşürmemeli
            logger.warning("Soru %d eşleştirilemedi: %s", index, exc)
            warnings.append(f"{index}. soru eşleştirilemedi; diğer sorular analiz edildi.")
            return []

    @staticmethod
    def _page(chunk: RetrievedChunk) -> ExamMatchPage:
        """Getirim parçasını tıklanabilir sayfa eşleşmesine çevirir."""
        metadata = chunk.metadata or {}
        return ExamMatchPage(
            doc_id=str(metadata.get("doc_id") or ""),
            file_name=chunk.file_name,
            page_number=chunk.page_number,
            chunk_id=chunk.chunk_id,
            score=round(chunk.fused_score, 4),
            snippet=_snippet(chunk.text),
        )

    @staticmethod
    def _hotspots(matches: Sequence[ExamQuestionMatch]) -> list[ExamHotspot]:
        """Sınavda en çok çıkan sayfaları ağırlık yüzdesiyle sıralar.

        Her soru, eşleşen sayfaları bir kez sayar; ağırlık tüm isabetlerin
        yüzdesidir. Böylece "sınavın %30'u bu sayfadan" bilgisi doğrudan okunur.
        """
        counts: dict[tuple[str, str, int], dict[str, Any]] = {}
        for match in matches:
            for page in match.matches:
                key = (page.doc_id, page.file_name, page.page_number)
                entry = counts.setdefault(
                    key,
                    {
                        "doc_id": page.doc_id,
                        "file_name": page.file_name,
                        "page_number": page.page_number,
                        "hits": 0,
                        "question_indices": [],
                    },
                )
                entry["hits"] += 1
                if match.index not in entry["question_indices"]:
                    entry["question_indices"].append(match.index)

        total = sum(int(entry["hits"]) for entry in counts.values())
        if not total:
            return []
        hotspots = [
            ExamHotspot(
                doc_id=str(entry["doc_id"]),
                file_name=str(entry["file_name"]),
                page_number=int(entry["page_number"]),
                hits=int(entry["hits"]),
                weight_pct=round(100.0 * int(entry["hits"]) / total, 1),
                question_indices=sorted(entry["question_indices"]),
            )
            for entry in counts.values()
        ]
        hotspots.sort(key=lambda item: (-item.weight_pct, item.file_name, item.page_number))
        return hotspots[:MAX_HOTSPOTS]

    @staticmethod
    def _uncovered(matches: Sequence[ExamQuestionMatch]) -> list[UncoveredQuestion]:
        """Slaytlarda karşılığı zayıf kalan (veya hiç bulunmayan) sorular."""
        uncovered: list[UncoveredQuestion] = []
        for match in matches:
            if match.covered:
                continue
            best = match.matches[0] if match.matches else None
            uncovered.append(
                UncoveredQuestion(
                    index=match.index,
                    question=match.question,
                    best_score=match.top_score,
                    best_label=best.label if best is not None else "",
                )
            )
        return uncovered
