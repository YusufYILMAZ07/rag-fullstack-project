"""Türkçe'ye duyarlı, bağımlılıksız BM25 indeksi.

Neden hibrit?
-------------
Yoğun vektör araması anlamı yakalar ama nadir terimleri (ör. "Lagrange çarpanı",
"özyineleme", formül sembolleri) kaçırabilir. BM25 sözcüksel eşleşmede güçlüdür.
İki listeyi Reciprocal Rank Fusion (RRF) ile birleştirmek, tek başına her iki
yöntemden daha dengeli sonuç verir ve tamamen yerelde çalışır.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.config import Settings
from .vector_store import VectorStore

#: Harf/rakam dizileri; Türkçe karakterler korunur, noktalama atılır.
_TOKEN_RE = re.compile(r"[0-9A-Za-zÇĞİÖŞÜçğıöşü]+")

#: Küçük ama etkili Türkçe + İngilizce durak sözcük listesi.
_STOPWORDS_TEXT = """
ve bir bu şu o da de ki ile için gibi daha çok az en mi mı mu mü muydu
ama fakat veya ya hem ancak çünkü ise eğer olarak olan olduğu olur
her hiç bazı tüm bütün şey şeyler üzere göre kadar sonra önce
ben sen biz siz onlar bunlar şunlar
the and of to in a an is are was were be been being on for at as by or
this that these those with from it its not no
"""
STOPWORDS: frozenset[str] = frozenset(_STOPWORDS_TEXT.split())


def normalize(text: str) -> str:
    """Türkçe büyük/küçük harf tuzaklarını düzeltir (İ→i, I→ı)."""
    if not text:
        return ""
    prepared = unicodedata.normalize("NFC", text)
    prepared = (
        prepared.replace("İ", "i")
        .replace("I", "ı")
        .replace("Â", "a")
        .replace("Î", "i")
        .replace("Û", "u")
    )
    return prepared.casefold()


def tokenize(text: str) -> list[str]:
    """Metni BM25 için anlamlı terimlere ayırır."""
    tokens = _TOKEN_RE.findall(normalize(text))
    return [token for token in tokens if len(token) > 1 and token not in STOPWORDS]


@dataclass(slots=True)
class Bm25Hit:
    chunk_id: str
    score: float
    rank: int


class BM25Index:
    """Okapi BM25 (k1=1.5, b=0.75) — bellek içi, hızlı, serileştirilebilir."""

    def __init__(
        self, token_map: Mapping[str, Sequence[str]], *, k1: float = 1.5, b: float = 0.75
    ) -> None:
        self._k1 = k1
        self._b = b
        self._ids: list[str] = list(token_map.keys())
        self._joined: list[str] = [" ".join(tokens) for tokens in token_map.values()]
        lengths = [len(tokens) for tokens in token_map.values()]

        postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for index, tokens in enumerate(token_map.values()):
            for token, count in Counter(tokens).items():
                postings[token].append((index, count))

        self._postings: dict[str, list[tuple[int, int]]] = dict(postings)
        self._lengths = lengths
        self._n = len(self._ids)
        self._avgdl = (sum(lengths) / self._n) if self._n else 0.0

    # ------------------------------------------------------------------ üretim
    @classmethod
    def from_texts(cls, texts: Mapping[str, str], **kwargs: Any) -> BM25Index:
        return cls({chunk_id: tokenize(text) for chunk_id, text in texts.items()}, **kwargs)

    def __len__(self) -> int:
        return self._n

    @property
    def document_ids(self) -> list[str]:
        return list(self._ids)

    # ------------------------------------------------------------------ arama
    def search(self, query: str, limit: int = 20) -> list[Bm25Hit]:
        terms = tokenize(query)
        if not terms or not self._n:
            return []

        scores: dict[int, float] = defaultdict(float)
        for term in set(terms):
            postings = self._postings.get(term)
            if not postings:
                continue
            document_frequency = len(postings)
            idf = math.log(1 + (self._n - document_frequency + 0.5) / (document_frequency + 0.5))
            for index, term_frequency in postings:
                length = self._lengths[index]
                denominator = term_frequency + self._k1 * (
                    1 - self._b + self._b * length / (self._avgdl or 1.0)
                )
                scores[index] += idf * (term_frequency * (self._k1 + 1)) / denominator

        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:limit]
        return [
            Bm25Hit(chunk_id=self._ids[index], score=round(score, 6), rank=position + 1)
            for position, (index, score) in enumerate(ranked)
        ]

    # ------------------------------------------------------------ serileştirme
    def dump(self) -> dict[str, Any]:
        return {
            "version": 1,
            "k1": self._k1,
            "b": self._b,
            "chunks": [
                [chunk_id, tokens] for chunk_id, tokens in zip(self._ids, self._joined, strict=True)
            ],
        }

    @classmethod
    def load(cls, payload: Mapping[str, Any]) -> BM25Index:
        if int(payload.get("version", 1)) != 1:
            raise ValueError("Desteklenmeyen BM25 indeks sürümü")
        token_map: dict[str, list[str]] = {}
        for chunk_id, tokens in payload.get("chunks") or []:
            token_map[str(chunk_id)] = str(tokens).split() if tokens else []
        return cls(
            token_map,
            k1=float(payload.get("k1", 1.5)),
            b=float(payload.get("b", 0.75)),
        )


logger = logging.getLogger(__name__)


class Bm25Store:
    """Ders bazında BM25 indekslerini diskte tutar, bellekte önbellekler.

    İndeks dosyası yoksa (ilk yükleme, elle silme) ChromaDB'deki parça
    metinlerinden yeniden kurulur; böylece iki depolar arasında tutarlılık
    tek kaynaktan (Chroma) sağlanır.
    """

    def __init__(self, settings: Settings, vector_store: VectorStore) -> None:
        self._settings = settings
        self._vector_store = vector_store
        self._cache: dict[str, BM25Index] = {}
        self._lock = asyncio.Lock()

    def path_for(self, course_id: str) -> Path:
        return self._settings.bm25_dir / f"{course_id}.json"

    async def get(self, course_id: str) -> BM25Index:
        async with self._lock:
            cached = self._cache.get(course_id)
        if cached is not None:
            return cached

        index = await asyncio.to_thread(self._load, course_id)
        if index is None:
            return await self.rebuild(course_id)

        async with self._lock:
            self._cache[course_id] = index
        return index

    async def rebuild(self, course_id: str) -> BM25Index:
        """ChromaDB'deki tüm parçalardan indeksi sıfırdan kurar ve diske yazar."""
        records = await self._vector_store.fetch_all(where={"course_id": course_id})
        index = await asyncio.to_thread(
            BM25Index.from_texts, {record.id: record.text for record in records}
        )
        await asyncio.to_thread(self._save, course_id, index)
        async with self._lock:
            self._cache[course_id] = index
        logger.info("BM25 indeksi kuruldu: %s (%d parça)", course_id, len(index))
        return index

    async def invalidate(self, course_id: str) -> None:
        """Bellek ve disk önbelleğini geçersiz kılar (yükleme/silme sonrası)."""
        async with self._lock:
            self._cache.pop(course_id, None)
        await asyncio.to_thread(self._unlink, course_id)

    # ----------------------------------------------------------------- internal
    def _load(self, course_id: str) -> BM25Index | None:
        path = self.path_for(course_id)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return BM25Index.load(payload)
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("BM25 indeksi okunamadı (%s): %s", path, exc)
            return None

    def _save(self, course_id: str, index: BM25Index) -> None:
        path = self.path_for(course_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(index.dump(), ensure_ascii=False), encoding="utf-8"
        )
        temporary.replace(path)

    def _unlink(self, course_id: str) -> None:
        try:
            self.path_for(course_id).unlink(missing_ok=True)
        except OSError as exc:  # pragma: no cover - dosya sistemi hatası
            logger.warning("BM25 indeks dosyası silinemedi: %s", exc)
