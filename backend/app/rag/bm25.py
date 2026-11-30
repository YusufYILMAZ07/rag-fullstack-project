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
import threading
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.config import Settings
from .vector_store import VectorStore

#: Türkçe alfabenin tamamı + şapkalı (düzeltme işaretli) harfler.
_TURKISH_LETTERS = "ÇĞİÖŞÜçğıöşüÂâÎîÛû"

#: Harf/rakam dizileri; Türkçe karakterler eksiksiz korunur, noktalama atılır.
_TOKEN_RE = re.compile(rf"[0-9A-Za-z{_TURKISH_LETTERS}]+")

#: Kısaltma sayılan en uzun tamamı büyük ASCII token (AI, API, HTTP, SQL, PDF...).
_ASCII_ABBREVIATION_MAX_LEN = 5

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

#: Türkçe isim/çekim ekleri (en uzundan kısaya). Tek harfli ekler bilinçli
#: olarak dışarıda: "bilgi" → "bilg" gibi yanlış kökler üretmesin.
_SUFFIXES: tuple[str, ...] = tuple(
    sorted(
        {
            "larından",
            "lerinden",
            "larında",
            "lerinde",
            "larının",
            "lerinin",
            "lardan",
            "lerden",
            "ların",
            "lerin",
            "ları",
            "leri",
            "lar",
            "ler",
            "sında",
            "sinde",
            "sunda",
            "sünde",
            "ının",
            "inin",
            "unun",
            "ünün",
            "ından",
            "inden",
            "undan",
            "ünden",
            "ımız",
            "imiz",
            "umuz",
            "ümüz",
            "dan",
            "den",
            "tan",
            "ten",
            "da",
            "de",
            "ta",
            "te",
            "ın",
            "in",
            "un",
            "ün",
        },
        key=len,
        reverse=True,
    )
)

#: Kökün korunması gereken en kısa uzunluk (aşırı kırpma güvenlik valfi).
_MIN_STEM_LENGTH = 4
#: Kısa kelimelerde ek kırpma riskli olduğu için en az bu uzunlukta token işlenir.
_MIN_TOKEN_LENGTH_FOR_STEM = 6


def _normalize_word(word: str) -> str:
    """Tek bir sözcüğü Türkçe kurallara göre küçültür.

    Tamamı büyük ASCII teknik kısaltmalar (``AI``, ``API``, ``HTTP``, ``SQL``,
    ``IN``, ``IS`` ...) İngilizce kabul edilip ``lower()`` ile küçültülür; böylece
    ``API`` → ``api`` olur. Türkçe sözcüklerde ``İ→i`` ve ``I→ı`` kuralı korunur.
    """
    if (
        len(word) <= _ASCII_ABBREVIATION_MAX_LEN
        and word.isascii()
        and word.isupper()
        and any(char.isalpha() for char in word)
    ):
        return word.lower()
    return (
        word.replace("İ", "i")
        .replace("I", "ı")
        .replace("Â", "a")
        .replace("Î", "i")
        .replace("Û", "u")
        .replace("â", "a")
        .replace("î", "i")
        .replace("û", "u")
        .casefold()
    )


def normalize(text: str) -> str:
    """Türkçe büyük/küçük harf ve şapkalı harf tuzaklarını düzeltir.

    ``Ââ→a``, ``Îî→i``, ``Ûû→u`` dönüşümleri yapılır; tamamı büyük ASCII
    teknik kısaltmalar İngilizce gibi küçültülür (``API`` → ``api``), Türkçe
    sözcüklerde ise ``İ→i`` / ``I→ı`` kuralı uygulanır.
    """
    if not text:
        return ""
    prepared = unicodedata.normalize("NFC", text)
    return _TOKEN_RE.sub(lambda match: _normalize_word(match.group(0)), prepared)


def stem(token: str) -> str:
    """Hafif (bağımlılıksız) Türkçe ek kırpıcı; kök değişmiyorsa ``""`` döner."""
    if len(token) < _MIN_TOKEN_LENGTH_FOR_STEM:
        return ""
    current = token
    for _ in range(2):  # "denklemlerin" → "denklemler" → "denklem"
        for suffix in _SUFFIXES:
            if not current.endswith(suffix):
                continue
            root = current[: len(current) - len(suffix)]
            if len(root) < _MIN_STEM_LENGTH:
                continue
            current = root
            break
        else:
            break
    return current if current != token else ""


def tokenize(text: str, *, include_stems: bool = True) -> list[str]:
    """Metni BM25 için anlamlı terimlere ayırır.

    ``include_stems`` açıkken her sözcüğün hafifçe kırpılmış kökü de indekslenir
    (``türevinin`` → hem ``türevinin`` hem ``türev``); bu Türkçe eklemeli yapıda
    Recall@K'yı belirgin biçimde artırır ve tamamen yerelde/çevrimdışı çalışır.
    """
    tokens = [
        token
        for token in _TOKEN_RE.findall(normalize(text))
        if len(token) > 1 and token not in STOPWORDS
    ]
    if not include_stems:
        return tokens

    expanded: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if token not in seen:
            expanded.append(token)
            seen.add(token)
        root = stem(token)
        if root and root not in seen and root not in STOPWORDS and len(root) > 1:
            expanded.append(root)
            seen.add(root)
    return expanded


@dataclass(slots=True)
class Bm25Hit:
    chunk_id: str
    score: float
    rank: int


class BM25Index:
    """Okapi BM25 (k1=1.5, b=0.75) — bellek içi, hızlı, serileştirilebilir."""

    def __init__(
        self,
        token_map: Mapping[str, Sequence[str]],
        *,
        k1: float = 1.5,
        b: float = 0.75,
        doc_ids: Mapping[str, str] | None = None,
    ) -> None:
        self._k1 = k1
        self._b = b
        self._ids: list[str] = list(token_map.keys())
        self._joined: list[str] = [" ".join(tokens) for tokens in token_map.values()]
        lengths = [len(tokens) for tokens in token_map.values()]

        doc_map = doc_ids or {}
        self._doc_ids: list[str] = [str(doc_map.get(chunk_id, "")) for chunk_id in self._ids]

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
    def from_texts(
        cls,
        texts: Mapping[str, str],
        *,
        doc_ids: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> BM25Index:
        return cls(
            {chunk_id: tokenize(text) for chunk_id, text in texts.items()},
            doc_ids=doc_ids,
            **kwargs,
        )

    def __len__(self) -> int:
        return self._n

    @property
    def document_ids(self) -> list[str]:
        return list(self._ids)

    def doc_id_for(self, chunk_id: str) -> str:
        try:
            return self._doc_ids[self._ids.index(chunk_id)]
        except ValueError:
            return ""

    # ------------------------------------------------------------------ arama
    def search(
        self,
        query: str,
        limit: int = 20,
        *,
        allowed_doc_ids: Collection[str] | None = None,
    ) -> list[Bm25Hit]:
        """Sorguya en yakın parçaları döndürür.

        ``allowed_doc_ids`` verilirse belge filtresi **skorlama ve seçim
        aşamasında** uygulanır: IDF/ortalama uzunluk yalnızca izin verilen
        belgeler üzerinden hesaplanır, filtrelenen belgeler sıralamayı kirletmez.
        """
        terms = tokenize(query)
        if not terms or not self._n:
            return []

        allowed: set[int] | None = None
        corpus_size = self._n
        average_length = self._avgdl
        if allowed_doc_ids is not None:
            wanted = {str(item) for item in allowed_doc_ids}
            allowed = {
                index for index, doc_id in enumerate(self._doc_ids) if doc_id in wanted
            }
            if not allowed:
                return []
            corpus_size = len(allowed)
            average_length = sum(self._lengths[index] for index in allowed) / corpus_size

        scores: dict[int, float] = defaultdict(float)
        for term in set(terms):
            postings = self._postings.get(term)
            if not postings:
                continue
            if allowed is not None:
                postings = [(index, tf) for index, tf in postings if index in allowed]
                if not postings:
                    continue
            document_frequency = len(postings)
            idf = math.log(
                1 + (corpus_size - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            for index, term_frequency in postings:
                length = self._lengths[index]
                denominator = term_frequency + self._k1 * (
                    1 - self._b + self._b * length / (average_length or 1.0)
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
            "version": 2,
            "k1": self._k1,
            "b": self._b,
            "chunks": [
                [chunk_id, tokens, doc_id]
                for chunk_id, tokens, doc_id in zip(
                    self._ids, self._joined, self._doc_ids, strict=True
                )
            ],
        }

    @classmethod
    def load(cls, payload: Mapping[str, Any]) -> BM25Index:
        if int(payload.get("version", 2)) != 2:
            raise ValueError("Desteklenmeyen BM25 indeks sürümü")
        token_map: dict[str, list[str]] = {}
        doc_map: dict[str, str] = {}
        for item in payload.get("chunks") or []:
            chunk_id = str(item[0])
            tokens = item[1] if len(item) > 1 else ""
            doc_id = item[2] if len(item) > 2 else ""
            token_map[chunk_id] = str(tokens).split() if tokens else []
            doc_map[chunk_id] = str(doc_id or "")
        return cls(
            token_map,
            k1=float(payload.get("k1", 1.5)),
            b=float(payload.get("b", 0.75)),
            doc_ids=doc_map,
        )


logger = logging.getLogger(__name__)


class Bm25Store:
    """Ders bazında BM25 indekslerini diskte tutar, bellekte önbellekler.

    İndeks dosyası yoksa (ilk yükleme, elle silme) ChromaDB'deki parça
    metinlerinden yeniden kurulur; böylece iki depolar arasında tutarlılık
    tek kaynaktan (Chroma) sağlanır.

    Eşzamanlılık: yükleme (``invalidate``), sorgu (``get``) ve yeniden kurma
    (``rebuild``) aynı ders için **ders bazlı** bir ``threading.Lock`` ile
    serileştirilir. Böylece yükleme sonrası geçersiz kılma ile eşzamanlı bir
    arama, silinmiş bir belgenin parçalarını döndüremez; farklı dersler ise
    birbirini beklemez.
    """

    def __init__(self, settings: Settings, vector_store: VectorStore) -> None:
        self._settings = settings
        self._vector_store = vector_store
        self._cache: dict[str, BM25Index] = {}
        self._course_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def path_for(self, course_id: str) -> Path:
        return self._settings.bm25_dir / f"{course_id}.json"

    def _course_lock(self, course_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._course_locks.get(course_id)
            if lock is None:
                lock = threading.Lock()
                self._course_locks[course_id] = lock
            return lock

    @asynccontextmanager
    async def _course_guard(self, course_id: str):
        lock = self._course_lock(course_id)
        await asyncio.to_thread(lock.acquire)
        try:
            yield
        finally:
            lock.release()

    async def get(self, course_id: str) -> BM25Index:
        async with self._course_guard(course_id):
            cached = self._cache.get(course_id)
            if cached is not None:
                return cached

            index = await asyncio.to_thread(self._load, course_id)
            if index is None:
                return await self._rebuild_locked(course_id)

            self._cache[course_id] = index
            return index

    async def rebuild(self, course_id: str) -> BM25Index:
        """ChromaDB'deki tüm parçalardan indeksi sıfırdan kurar ve diske yazar."""
        async with self._course_guard(course_id):
            return await self._rebuild_locked(course_id)

    async def _rebuild_locked(self, course_id: str) -> BM25Index:
        records = await self._vector_store.fetch_all(where={"course_id": course_id})
        doc_ids = {
            record.id: str((record.metadata or {}).get("doc_id") or "") for record in records
        }
        index = await asyncio.to_thread(
            BM25Index.from_texts,
            {record.id: record.text for record in records},
            doc_ids=doc_ids,
        )
        await asyncio.to_thread(self._save, course_id, index)
        self._cache[course_id] = index
        logger.info("BM25 indeksi kuruldu: %s (%d parça)", course_id, len(index))
        return index

    async def invalidate(self, course_id: str) -> None:
        """Bellek ve disk önbelleğini geçersiz kılar (yükleme/silme sonrası)."""
        async with self._course_guard(course_id):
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
