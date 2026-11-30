"""Benchmark'ların ortak altyapısı: korpus, embedding, indeks ve metrikler.

Tasarım ilkeleri
----------------
* **Tek kaynak:** parçalama ve BM25 uygulamanın kendi modüllerinden gelir
  (``app.rag.chunking``, ``app.rag.bm25``, ``app.rag.retriever``); benchmark
  üretimden kopuk bir oyuncak değildir.
* **Tamamen offline:** ``--mock`` modunda deterministik hash tabanlı embedding
  ve kural tabanlı yanıt üreticisi kullanılır. Aynı girdi her zaman aynı
  vektörü/yanıtı verir; CI'da Ollama gerekmez.
* **Adil karşılaştırma:** üç yöntem de aynı parçalar, aynı altın sayfalar ve
  aynı top-k ile değerlendirilir. Gecikme, sorgu embedding'i + arama dahil
  ölçülür; indeks kurma süresi ayrı raporlanır.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import statistics
import time
from collections.abc import AsyncIterator, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings
from app.rag.bm25 import BM25Index, tokenize
from app.rag.chunking import Chunk, build_chunks
from app.rag.retriever import reciprocal_rank_fusion

from .dataset.corpus import DOCUMENTS, GROUND_TRUTH_PATH, PDF_DIR

METHODS = ("vector_only", "bm25_only", "hybrid_rrf")
METHOD_LABELS = {
    "vector_only": "Vektör (bge-m3)",
    "bm25_only": "BM25",
    "hybrid_rrf": "Hibrit (RRF)",
}
CHUNK_CONFIGS: tuple[tuple[int, int], ...] = ((300, 60), (500, 100), (900, 180))
DEFAULT_TOP_K = 5


def method_label(method: str, mode: str) -> str:
    """Yöntem etiketini moda göre döndürür (mock'ta ``bge-m3`` yazmamak için)."""
    if method not in METHOD_LABELS:
        raise ValueError(f"Bilinmeyen yöntem: {method}")
    if method == "vector_only" and mode != "live":
        return "Vektör (mock-hash)"
    return METHOD_LABELS[method]


QUESTION_STOPWORDS = frozenset(
    {
        "nedir",
        "nasıl",
        "hangi",
        "nelerdir",
        "nerede",
        "niçin",
        "neden",
        "midir",
        "mıdır",
        "neler",
        "arasında",
    }
)


# --------------------------------------------------------------------------- veri
@dataclass(frozen=True, slots=True)
class GoldPage:
    file_name: str
    page: int


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    question: str
    answerable: bool
    gold: tuple[GoldPage, ...]
    keywords: tuple[str, ...]
    reference_answer: str = ""


@dataclass(frozen=True, slots=True)
class PageRecord:
    doc_id: str
    file_name: str
    page: int
    text: str


@dataclass(slots=True)
class SearchHit:
    chunk: Chunk
    score: float = 0.0
    vector_score: float | None = None
    bm25_score: float | None = None
    vector_rank: int | None = None
    bm25_rank: int | None = None

    @property
    def page_key(self) -> tuple[str, int]:
        return self.chunk.file_name, self.chunk.page_number


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    mrr: float
    ndcg_at_5: float
    avg_latency_ms: float
    median_latency_ms: float
    queries: int


@dataclass(slots=True)
class ConfigResult:
    chunk_size: int
    chunk_overlap: int
    chunk_count: int
    index_seconds: float
    methods: dict[str, EvaluationResult] = field(default_factory=dict)
    per_question: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def load_ground_truth(path: Path | str = GROUND_TRUTH_PATH) -> list[Question]:
    """Altın kümeyi doğrular ve ``Question`` listesine çevirir."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    questions: list[Question] = []
    for item in payload.get("questions") or []:
        gold = tuple(
            GoldPage(file_name=str(entry["file_name"]), page=int(entry["page"]))
            for entry in item.get("gold") or []
        )
        question = Question(
            id=str(item["id"]),
            question=str(item["question"]),
            answerable=bool(item.get("answerable", bool(gold))),
            gold=gold,
            keywords=tuple(str(value) for value in item.get("keywords") or []),
            reference_answer=str(item.get("reference_answer") or ""),
        )
        if question.answerable and not gold:
            raise ValueError(f"{question.id}: yanıtlanabilir soru için altın sayfa yok")
        if not question.answerable and gold:
            raise ValueError(f"{question.id}: yanıtsız soru altın sayfa içeriyor")
        questions.append(question)
    if not questions:
        raise ValueError("Altın küme boş")
    return questions


def ensure_dataset_pdfs(pdf_dir: Path | str = PDF_DIR, *, force: bool = False) -> list[Path]:
    """Sentetik PDF'leri (yoksa) üretir."""
    from .dataset.generate_sample_pdfs import generate_pdfs

    return generate_pdfs(pdf_dir, force=force)


def load_pdf_pages(
    pdf_dir: Path | str = PDF_DIR, *, force: bool = False
) -> list[PageRecord]:
    """PDF'leri PyMuPDF ile okur; sayfa metinleri üretim hattıyla normalleştirilir."""
    from app.services.pdf_service import extract_pdf

    paths = ensure_dataset_pdfs(pdf_dir, force=force)
    by_name = {document.file_name: document for document in DOCUMENTS}
    settings = Settings(ocr_enabled=False)
    records: list[PageRecord] = []
    for path in paths:
        document = by_name[path.name]
        extraction = extract_pdf(path, settings)
        if not extraction.pages:
            raise ValueError(f"{path.name}: sayfa çıkarılamadı")
        for page in extraction.pages:
            records.append(
                PageRecord(
                    doc_id=document.doc_id,
                    file_name=document.file_name,
                    page=page.number,
                    text=page.text,
                )
            )
    return records


def build_eval_chunks(
    pages: Sequence[PageRecord], *, chunk_size: int, chunk_overlap: int
) -> list[Chunk]:
    """Aynı sayfalardan verilen parçalama ayarıyla üretim parçaları oluşturur."""
    settings = Settings(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap, ocr_enabled=False
    )
    chunks: list[Chunk] = []
    by_doc: dict[str, list[PageRecord]] = {}
    for page in pages:
        by_doc.setdefault(page.doc_id, []).append(page)
    for doc_id, doc_pages in by_doc.items():
        chunks.extend(
            build_chunks(
                course_id="benchmark",
                doc_id=doc_id,
                file_name=doc_pages[0].file_name,
                file_hash=hashlib.sha1(doc_id.encode()).hexdigest(),
                pages=[(page.page, page.text) for page in doc_pages],
                settings=settings,
            )
        )
    return chunks




# ----------------------------------------------------------------------- embedding
@dataclass(frozen=True, slots=True)
class _Concept:
    canonical: str
    members: tuple[str, ...]


_CONCEPTS: tuple[_Concept, ...] = (
    _Concept("turev", ("türev", "türevi", "türevlenebilir", "değişim", "eğim")),
    _Concept("integral", ("integral", "integrali", "riemann", "alan", "ilkel")),
    _Concept("limit", ("limit", "limiti", "yaklaşır", "süreklilik", "sürekli")),
    _Concept("matris", ("matris", "matrisi", "devrik", "satır", "sütun")),
    _Concept("determinant", ("determinant", "ters", "tersinir", "tersi")),
    _Concept("olasilik", ("olasılık", "olasılığı", "ihtimal", "bayes")),
    _Concept("varyans", ("varyans", "sapma", "beklenen", "ortalama")),
    _Concept("normal", ("normal", "dağılım", "ampirik", "standart")),
)


class EmbeddingBackend(Protocol):
    model: str

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


def _mock_features(text: str) -> dict[str, float]:
    """Sözcük + karakter n-gram + küçük kavram sözlüğü tabanlı özellikler."""
    tokens = tokenize(text)
    features: dict[str, float] = {}
    for token in tokens:
        features[f"w:{token}"] = features.get(f"w:{token}", 0.0) + 1.0
        padded = f"_{token}_"
        for size in (3, 4):
            for start in range(max(0, len(padded) - size + 1)):
                gram = padded[start : start + size]
                features[f"g:{gram}"] = features.get(f"g:{gram}", 0.0) + 0.22
    for concept in _CONCEPTS:
        if any(
            token.startswith(member[:5])
            for token in tokens
            for member in concept.members
        ):
            features[f"c:{concept.canonical}"] = 1.6
    return features


class MockEmbedder:
    """Deterministik, hash tabanlı sahte embedding (internet/Ollama gerektirmez)."""

    def __init__(self, dimension: int = 256) -> None:
        self.dimension = dimension
        self.model = f"mock-hash-{dimension}d"

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for feature, weight in _mock_features(text).items():
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * weight
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return vector
        return [value / norm for value in vector]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class OllamaEmbeddingBackend:
    """Üretimdeki ``bge-m3`` istemcisini benchmark arayüzüne uyarlar."""

    def __init__(self, settings: Settings) -> None:
        from app.rag.embeddings import OllamaEmbedder

        self._embedder = OllamaEmbedder(settings)
        self.model = self._embedder.model

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return await self._embedder.embed_documents(texts)

    async def embed_query(self, text: str) -> list[float]:
        return await self._embedder.embed_query(text)


def make_embedder(*, mock: bool, settings: Settings) -> EmbeddingBackend:
    return MockEmbedder() if mock else OllamaEmbeddingBackend(settings)


# -------------------------------------------------------------------------- indeks
def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=False))


class InMemoryVectorIndex:
    """Küçük korpus için saf Python kosinüs indeksi (vektörler L2 normalize)."""

    def __init__(self, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("Parça ve vektör sayısı eşleşmiyor")
        self._ids = [chunk.id for chunk in chunks]
        self._vectors = [list(vector) for vector in vectors]

    def search(self, query: Sequence[float], limit: int) -> list[tuple[str, float]]:
        scored = [
            (chunk_id, _dot(query, vector))
            for chunk_id, vector in zip(self._ids, self._vectors, strict=True)
        ]
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[: max(1, limit)]


class CorpusIndex:
    """Parçalar + vektör indeksi + BM25; üç getirim yöntemini aynı veriyle sunar."""

    def __init__(
        self,
        chunks: Sequence[Chunk],
        *,
        embedder: EmbeddingBackend,
        vectors: Sequence[Sequence[float]],
    ) -> None:
        self.chunks = {chunk.id: chunk for chunk in chunks}
        self.embedder = embedder
        self.vector_index = InMemoryVectorIndex(chunks, vectors)
        self.bm25 = BM25Index.from_texts({chunk.id: chunk.text for chunk in chunks})
        self.last_timings: dict[str, float] = {}

    @classmethod
    async def build(
        cls, chunks: Sequence[Chunk], *, embedder: EmbeddingBackend
    ) -> tuple[CorpusIndex, float]:
        started = time.perf_counter()
        vectors = await embedder.embed_documents([chunk.text for chunk in chunks])
        index = cls(chunks, embedder=embedder, vectors=vectors)
        return index, time.perf_counter() - started

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)

    async def search(
        self, method: str, query: str, *, top_k: int = DEFAULT_TOP_K
    ) -> tuple[list[SearchHit], float]:
        """Yönteme göre sıralı sonuçları ve toplam gecikmeyi (ms) döndürür."""
        if method not in METHODS:
            raise ValueError(f"Bilinmeyen yöntem: {method}")
        started = time.perf_counter()
        candidate_k = max(top_k, 24)
        vector_hits: list[tuple[str, float]] = []
        lexical_hits = []

        if method in {"vector_only", "hybrid_rrf"}:
            query_vector = await self.embedder.embed_query(query)
            vector_hits = self.vector_index.search(query_vector, candidate_k)
        if method in {"bm25_only", "hybrid_rrf"}:
            lexical_hits = await asyncio.to_thread(self.bm25.search, query, candidate_k)

        hits: dict[str, SearchHit] = {}
        if method == "vector_only":
            for rank, (chunk_id, score) in enumerate(vector_hits[:top_k], start=1):
                hits[chunk_id] = SearchHit(
                    chunk=self.chunks[chunk_id],
                    score=score,
                    vector_score=score,
                    vector_rank=rank,
                )
        elif method == "bm25_only":
            for hit in lexical_hits[:top_k]:
                hits[hit.chunk_id] = SearchHit(
                    chunk=self.chunks[hit.chunk_id],
                    score=hit.score,
                    bm25_score=hit.score,
                    bm25_rank=hit.rank,
                )
        else:
            vector_scores = dict(vector_hits)
            vector_ranks = {
                chunk_id: rank
                for rank, (chunk_id, _) in enumerate(vector_hits, start=1)
            }
            lexical_ids = [hit.chunk_id for hit in lexical_hits]
            lexical_scores = {hit.chunk_id: hit.score for hit in lexical_hits}
            lexical_ranks = {hit.chunk_id: hit.rank for hit in lexical_hits}
            fused = reciprocal_rank_fusion(
                [[chunk_id for chunk_id, _ in vector_hits], lexical_ids], k=60
            )
            ranked_ids = sorted(
                fused,
                key=lambda chunk_id: (fused[chunk_id], vector_scores.get(chunk_id, 0.0)),
                reverse=True,
            )[:top_k]
            for chunk_id in ranked_ids:
                hits[chunk_id] = SearchHit(
                    chunk=self.chunks[chunk_id],
                    score=fused[chunk_id],
                    vector_score=vector_scores.get(chunk_id),
                    bm25_score=lexical_scores.get(chunk_id),
                    vector_rank=vector_ranks.get(chunk_id),
                    bm25_rank=lexical_ranks.get(chunk_id),
                )

        ordered = sorted(
            hits.values(),
            key=lambda hit: (hit.score, hit.vector_score or 0.0),
            reverse=True,
        )[:top_k]
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self.last_timings[method] = elapsed_ms
        return ordered, elapsed_ms



# ------------------------------------------------------------------------- metrikler
def _page_key(file_name: str, page: int) -> tuple[str, int]:
    return file_name.strip(), int(page)


def ranked_pairs(hits: Sequence[SearchHit]) -> list[tuple[str, int]]:
    return [hit.page_key for hit in hits]


def recall_at_k(
    ranked: Sequence[tuple[str, int]], gold: Sequence[GoldPage], k: int
) -> float:
    """|ilgili ∩ top-k| / |ilgili| (tek altın sayfada hit@k'ya eşittir)."""
    if not gold:
        return 0.0
    relevant = {_page_key(item.file_name, item.page) for item in gold}
    retrieved = {_page_key(file_name, page) for file_name, page in ranked[:k]}
    return len(relevant & retrieved) / len(relevant)


def reciprocal_rank(
    ranked: Sequence[tuple[str, int]], gold: Sequence[GoldPage]
) -> float:
    if not gold:
        return 0.0
    relevant = {_page_key(item.file_name, item.page) for item in gold}
    for rank, (file_name, page) in enumerate(ranked, start=1):
        if _page_key(file_name, page) in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(
    ranked: Sequence[tuple[str, int]], gold: Sequence[GoldPage], k: int
) -> float:
    """İkili kazançlı nDCG@k (aynı sayfanın tekrarı bir kez sayılır)."""
    if not gold:
        return 0.0
    relevant = {_page_key(item.file_name, item.page) for item in gold}
    gains: list[float] = []
    seen: set[tuple[str, int]] = set()
    for file_name, page in ranked[:k]:
        key = _page_key(file_name, page)
        if key in relevant and key not in seen:
            seen.add(key)
            gains.append(1.0)
        else:
            gains.append(0.0)
    dcg = sum(gain / math.log2(rank + 1) for rank, gain in enumerate(gains, start=1))
    ideal = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal + 1))
    return dcg / idcg if idcg else 0.0


def evaluate_rankings(
    rankings: Sequence[tuple[Sequence[tuple[str, int]], Sequence[GoldPage], float]],
) -> EvaluationResult:
    """``(sıralama, altın, gecikme_ms)`` listesinden ortalama metrikleri üretir."""
    if not rankings:
        raise ValueError("Değerlendirilecek sorgu yok")
    count = len(rankings)
    latencies = [latency for _, _, latency in rankings]
    return EvaluationResult(
        recall_at_1=sum(recall_at_k(r, g, 1) for r, g, _ in rankings) / count,
        recall_at_3=sum(recall_at_k(r, g, 3) for r, g, _ in rankings) / count,
        recall_at_5=sum(recall_at_k(r, g, 5) for r, g, _ in rankings) / count,
        mrr=sum(reciprocal_rank(r, g) for r, g, _ in rankings) / count,
        ndcg_at_5=sum(ndcg_at_k(r, g, 5) for r, g, _ in rankings) / count,
        avg_latency_ms=statistics.fmean(latencies),
        median_latency_ms=statistics.median(latencies),
        queries=count,
    )


# --------------------------------------------------------------------------- yardım
def peak_ram_mb() -> float:
    """Süreç tepe RSS değeri (Linux KB, macOS bayt)."""
    import resource
    import sys

    value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return value / (1024 * 1024) if sys.platform == "darwin" else value / 1024


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def write_json(path: Path | str, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return target


def render_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Başlık ve satırlardan hizalı, ek dışı bağımlılık gerektirmeyen tablo üretir."""
    if not headers:
        return ""
    columns = len(headers)
    widths = [len(str(header)) for header in headers]
    for row in rows:
        if len(row) != columns:
            raise ValueError("Tablo satırı başlık sayısıyla eşleşmiyor")
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))
    lines = [
        "  ".join(str(header).ljust(widths[index]) for index, header in enumerate(headers)),
        "  ".join("-" * width for width in widths),
    ]
    lines.extend(
        "  ".join(str(cell).ljust(widths[index]) for index, cell in enumerate(row))
        for row in rows
    )
    return "\n".join(lines)


def corpus_summary(pages: Sequence[PageRecord]) -> list[dict[str, Any]]:
    """Sayfa kayıtlarından belge bazlı sayfa sayısı özeti üretir."""
    counts: dict[str, int] = {}
    for page in pages:
        counts[page.file_name] = counts.get(page.file_name, 0) + 1
    return [
        {"file_name": file_name, "page_count": count}
        for file_name, count in sorted(counts.items())
    ]


def normalize(text: str) -> str:
    """Türkçe büyük/küçük harf tuzaklarını düzeltir (İ→i, I→ı) ve boşlukları sadeleştirir."""
    lowered = (
        text.replace("İ", "i")
        .replace("I", "ı")
        .replace("Â", "a")
        .replace("Î", "i")
        .replace("Û", "u")
        .casefold()
    )
    return re.sub(r"\s+", " ", lowered).strip()


def keyword_coverage(answer: str, keywords: Iterable[str]) -> float:
    """Yanıtın altın anahtar sözcükleri içerme oranı (0–1)."""
    values = list(keywords)
    if not values:
        return 1.0
    haystack = normalize(answer)
    return sum(1 for keyword in values if normalize(keyword) in haystack) / len(values)


def question_tokens(text: str) -> list[str]:
    return [token for token in tokenize(text) if token not in QUESTION_STOPWORDS]


def split_sentences(text: str) -> list[str]:
    parts = [segment.strip() for segment in re.split(r"(?<=[.!?])\s+", text) if segment.strip()]
    return parts or [text.strip()]


# ------------------------------------------------------------------------ üretim
CITATION_RE = re.compile(
    r"\[\s*([^\[\]]+?\.pdf)\s*,\s*s\.\s*(\d+)\s*\]", re.IGNORECASE
)
REFUSAL_TEXT = "Bu bilgi yüklediğin materyallerde bulunamadı."


def to_retrieved_chunks(hits: Sequence[SearchHit]):
    """Arama sonuçlarını üretimdeki ``RetrievedChunk`` tipine çevirir."""
    from app.rag.retriever import RetrievedChunk

    return [
        RetrievedChunk(
            chunk_id=hit.chunk.id,
            text=hit.chunk.text,
            metadata=dict(hit.chunk.metadata),
            fused_score=hit.score,
            vector_score=hit.vector_score,
            bm25_score=hit.bm25_score,
            vector_rank=hit.vector_rank,
            bm25_rank=hit.bm25_rank,
        )
        for hit in hits
    ]


def extract_citation_pages(answer: str) -> list[tuple[str, int]]:
    """Yanıttaki ``[Dosya.pdf, s. N]`` atıflarını (dosya, sayfa) olarak döndürür."""
    return [
        (match.group(1).strip(), int(match.group(2)))
        for match in CITATION_RE.finditer(answer or "")
    ]


def is_refusal(answer: str) -> bool:
    return REFUSAL_TEXT.casefold() in (answer or "").casefold()


class QaBackend(Protocol):
    model: str

    async def answer(self, question: str, hits: Sequence[SearchHit]) -> str: ...

    def stream(self, question: str, hits: Sequence[SearchHit]) -> AsyncIterator[str]: ...


class MockQaBackend:
    """Kural tabanlı, deterministik yanıt üreticisi (``--mock``).

    Getirilen en iyi parçayı olduğu gibi aktarır ve ``[1]`` atıfı ekler; üretim
    hattındaki ``normalize_citation_markers`` bu işareti gerçek dosya/sayfaya
    çevirir. Soruyla hiçbir içerik sözcüğü örtüşmüyorsa üretim istemindeki
    reddetme cümlesi döndürülür.
    """

    model = "mock-extractive-qa"

    @staticmethod
    def _overlap(question: str, hits: Sequence[SearchHit]) -> bool:
        asked = set(question_tokens(question))
        return any(asked & set(tokenize(hit.chunk.text)) for hit in hits[:3])

    async def answer(self, question: str, hits: Sequence[SearchHit]) -> str:
        if not hits or not self._overlap(question, hits):
            return (
                f"{REFUSAL_TEXT} Bağlamdaki sayfalarda bu soruyla ilgili bir ifade yok."
            )
        return f"{hits[0].chunk.text.strip()} [1]"

    async def stream(self, question: str, hits: Sequence[SearchHit]) -> AsyncIterator[str]:
        answer = await self.answer(question, hits)
        words = answer.split(" ")
        for index, word in enumerate(words):
            await asyncio.sleep(0.002)
            yield word if index == 0 else f" {word}"


class LiveQaBackend:
    """Ollama ``qwen2.5`` üzerinden gerçek üretim (``--live``)."""

    def __init__(self, settings: Settings) -> None:
        from app.services.llm_service import OllamaLlm

        self._settings = settings
        self._llm = OllamaLlm(settings)
        self.model = settings.llm_model

    def _messages(self, question: str, hits: Sequence[SearchHit]):
        from app.rag.prompts import build_qa_messages, format_context

        chunks = to_retrieved_chunks(hits)
        return build_qa_messages(
            question, format_context([chunk.as_context() for chunk in chunks])
        )

    async def answer(self, question: str, hits: Sequence[SearchHit]) -> str:
        from app.rag.qa import normalize_citation_markers

        raw = await self._llm.chat(
            self._messages(question, hits),
            temperature=self._settings.llm_temperature,
        )
        return normalize_citation_markers(raw, to_retrieved_chunks(hits))

    async def stream(self, question: str, hits: Sequence[SearchHit]) -> AsyncIterator[str]:
        async for delta in self._llm.stream_chat(
            self._messages(question, hits),
            temperature=self._settings.llm_temperature,
        ):
            yield delta


def make_qa_backend(*, mock: bool, settings: Settings) -> QaBackend:
    return MockQaBackend() if mock else LiveQaBackend(settings)


