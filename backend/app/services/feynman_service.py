"""Feynman tekniğiyle aktif öğrenme değerlendirmesi ve kavram yanılgısı tespiti.

Akış: anlatım + konu ile hibrit getirim → bağlam seçimi → katı JSON istemi →
Pydantic doğrulaması → **deterministik** atıflar (sayfa numarası modelden değil,
getirilen parçadan alınır). Bozuk/şemasız JSON'da istem bir kez yeniden denenir;
ikinci deneme de çözümlenemezse ``UpstreamError`` (503) yükseltilir.

Dersin indekslenmiş içeriği yoksa değerlendirme yapılamaz: kaynaksız puanlama
uydurmaya yol açar, bu nedenle ``NotFoundError`` (404) döner.
"""

from __future__ import annotations

import logging
import time

from pydantic import BaseModel, Field, ValidationError, field_validator

from ..core.config import Settings
from ..core.errors import NotFoundError, UpstreamError
from ..core.utils import extract_json_object
from ..rag.prompts import build_feynman_messages, format_context
from ..rag.qa import QaService
from ..rag.retriever import HybridRetriever
from ..schemas.feynman import FeynmanEvaluation, MasteryLevel, Misconception
from .llm_router import LlmRouter, current_route

logger = logging.getLogger(__name__)

#: Modelden istenen eksik nokta / yanılgı üst sınırı (arayüz taşmasın).
_MAX_ITEMS = 5
#: Getirim sorgusuna eklenecek anlatım kırpma sınırı.
_QUERY_EXPLANATION_CHARS = 400


class _MisconceptionPayload(BaseModel):
    """Modelin ürettiği tek yanılgı kaydı (gevşek normalize edilir)."""

    misconception: str = Field(min_length=3)
    correction: str = Field(min_length=3)
    severity: str = "medium"

    @field_validator("severity")
    @classmethod
    def _normalize_severity(cls, value: str) -> str:
        normalized = str(value or "").strip().casefold()
        return normalized if normalized in {"low", "medium", "high"} else "medium"


class _EvaluationPayload(BaseModel):
    """Modelden beklenen katı JSON şeması.

    ``score`` ve ``feedback`` zorunludur: boş bir ``{}`` yanıtı sessizce 0 puan
    olarak kaydedilmesin, istem yeniden denensin.
    """

    score: int = Field(ge=0, le=100)
    feedback: str = Field(min_length=1)
    missing_points: list[str] = Field(default_factory=list)
    misconceptions: list[_MisconceptionPayload] = Field(default_factory=list)
    follow_up_question: str = ""

    @field_validator("score", mode="before")
    @classmethod
    def _coerce_score(cls, value: object) -> object:
        """``"72"`` / ``72.0`` gibi yaygın sapmaları tam sayıya çevirir."""
        if isinstance(value, str):
            text = value.strip().replace("%", "").replace(",", ".")
            try:
                return int(float(text))
            except ValueError:
                return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value


#: Türkçe büyük harfleri `casefold` öncesi eşler; ``İ`` aksi hâlde ``i̇``
#: (i + birleşik nokta) üretir ve ``iç`` ile eşleşmez.
_TR_UPPER = str.maketrans({"İ": "i", "I": "ı"})


def _fold_key(text: str) -> str:
    """Türkçe uyumlu karşılaştırma anahtarı (``İç`` ≡ ``iç``)."""
    return text.translate(_TR_UPPER).casefold()


def _clean_items(values: list[str], limit: int = _MAX_ITEMS) -> list[str]:
    """Boş/tekrarlı maddeleri atar, sırayı korur."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        key = _fold_key(text)
        if not text or key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
        if len(cleaned) >= limit:
            break
    return cleaned


class FeynmanService:
    """Feynman anlatımını bağlama göre puanlayan servis."""

    def __init__(
        self,
        settings: Settings,
        retriever: HybridRetriever,
        llm: LlmRouter,
    ) -> None:
        self._settings = settings
        self._llm = llm
        # Getirim + bağlam bütçesi + deterministik atıf mantığı yeniden kullanılır.
        self._qa = QaService(settings, retriever, llm)

    async def evaluate(
        self,
        *,
        topic: str,
        explanation: str,
        course_id: str,
        course_name: str = "",
        top_k: int | None = None,
    ) -> FeynmanEvaluation:
        """Anlatımı değerlendirir; sonuç kaydedilmemiş bir ``FeynmanEvaluation``'dır."""
        started = time.perf_counter()
        topic = (topic or "").strip()
        explanation = (explanation or "").strip()

        chunks = await self._qa.retrieve(
            self._query(topic, explanation),
            course_id=course_id,
            top_k=top_k or self._settings.retrieval_top_k,
        )
        selected = self._qa.select_context(chunks)
        if not selected:
            raise NotFoundError(
                "Bu derste değerlendirme için indekslenmiş içerik bulunamadı. "
                "Önce bir PDF yükleyip indeksleyin veya ders notu üretin.",
                details={"course_id": course_id},
            )

        messages = build_feynman_messages(
            topic=topic,
            explanation=explanation,
            context=format_context([chunk.as_context() for chunk in selected]),
            course_name=course_name,
        )

        payload = await self._generate(messages)
        if payload is None:
            logger.warning(
                "Feynman değerlendirmesi geçersiz JSON döndürdü; bir kez yeniden deneniyor"
            )
            payload = await self._generate(messages)
        if payload is None:
            raise UpstreamError(
                "Model geçerli bir Feynman değerlendirmesi üretemedi. "
                "Daha kısa bir anlatımla veya farklı bir modelle tekrar deneyin."
            )

        route = current_route()
        return FeynmanEvaluation(
            score=payload.score,
            mastery=MasteryLevel.from_score(payload.score),
            feedback=payload.feedback.strip(),
            missing_points=_clean_items(payload.missing_points),
            misconceptions=[
                Misconception(
                    misconception=item.misconception.strip(),
                    correction=item.correction.strip(),
                    severity=item.severity,  # type: ignore[arg-type]
                )
                for item in payload.misconceptions[:_MAX_ITEMS]
            ],
            follow_up_question=payload.follow_up_question.strip(),
            citations=QaService.build_citations(selected),
            retrieved_chunks=len(selected),
            model=(route.model if route else getattr(self._llm, "model", "")) or "",
            engine=route.engine if route else "",
            provider=route.provider if route else "",
            fallback_used=bool(route.fallback_used) if route else False,
            fallback_reason=(route.fallback_reason if route else "") or "",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    async def _generate(self, messages: list[dict[str, str]]) -> _EvaluationPayload | None:
        """LLM'i çağırır ve yanıtı katı şemaya göre çözümler (başarısızsa ``None``)."""
        raw = await self._llm.chat(messages, temperature=0.2, format="json")
        try:
            return _EvaluationPayload.model_validate(extract_json_object(raw))
        except (ValueError, ValidationError) as exc:
            logger.warning("Feynman yanıtı çözümlenemedi: %s | %s", exc, (raw or "")[:200])
            return None

    @staticmethod
    def _query(topic: str, explanation: str) -> str:
        """Getirim sorgusu: konu + anlatımın ilk bölümü (bağlamı isabetli seçer)."""
        snippet = explanation[:_QUERY_EXPLANATION_CHARS]
        return f"{topic}. {snippet}".strip() if snippet else topic
