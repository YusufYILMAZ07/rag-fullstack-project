"""Kalıcı yerel ChromaDB sarmalayıcısı.

Neden bu sarmalayıcı?
---------------------
* Chroma istemcisi **senkron** çalışır; FastAPI olay döngüsünü bloklamamak için tüm
  çağrılar ``asyncio.to_thread`` ile yürütülür ve tek bir kilit ile sıraya alınır.
* Koleksiyon ``embedding_function=None`` ile oluşturulur. Bu kritik: aksi halde
  Chroma varsayılan olarak indirilmiş ``all-MiniLM-L6-v2`` ONNX modelini arar ve
  %100 offline kurulumda başarısız olur. Vektörler her zaman bizden gelir.
* Vektörler L2 normalize edildiğinden kosinüs uzayı kullanılır (``space=cosine``);
  Chroma farklı sürümlerinde hem ``configuration`` hem ``metadata`` parametresi
  desteklendiği için uyumluluk sırasıyla denenir.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..core.config import Settings
from ..core.errors import UpstreamError
from .chunking import Chunk

logger = logging.getLogger(__name__)

_PAGE_SIZE = 500
_MAX_FETCH = 200_000


@dataclass(slots=True)
class VectorRecord:
    id: str
    text: str
    metadata: dict[str, Any]


@dataclass(slots=True)
class VectorHit(VectorRecord):
    score: float = 0.0
    distance: float = 0.0
    rank: int = 0


def _clean_metadata(metadata: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """Chroma yalnızca ilkel değerleri kabul eder; ``None`` alanlar atılır."""
    clean: dict[str, str | int | float | bool] = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, bool | int | float | str):
            clean[str(key)] = value
        else:
            clean[str(key)] = str(value)
    return clean


def _normalize_where(where: dict[str, Any] | None) -> dict[str, Any] | None:
    """Chroma ``where`` sözlüğünü sürümden bağımsız biçime getirir.

    Birden fazla anahtar içeren sözlük Chroma sürümleri arasında farklı
    yorumlanıyor (bazı sürümlerde sessizce yalnızca ilk koşul uygulanır). Bu
    yüzden iki ve daha fazla koşul açıkça ``$and`` ile birleştirilir; aksi halde
    ``course_id`` filtresi düşüp başka dersin parçaları sonuca sızabilir.
    """
    if not where or len(where) < 2:
        return where
    return {"$and": [{key: value} for key, value in where.items()]}


class VectorStore:
    """Kalıcı ChromaDB koleksiyonu üzerinde async, kilitli erişim."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = asyncio.Lock()
        self._client: Any = None
        self._collection: Any = None

    # ------------------------------------------------------------- sync helpers
    def _sync_get_collection(self, client: Any) -> Any:
        name = self._settings.chroma_collection
        attempts: list[dict[str, Any]] = [
            {"configuration": {"hnsw": {"space": "cosine"}}},
            {"metadata": {"hnsw:space": "cosine"}},
            {},
        ]
        last_error: Exception | None = None
        for extra in attempts:
            try:
                return client.get_or_create_collection(
                    name=name, embedding_function=None, **extra
                )
            except Exception as exc:  # sürüm/parametre uyumsuzluğu
                last_error = exc
                logger.debug("Koleksiyon açılamadı (%s): %s", extra, exc)
        raise UpstreamError(
            "ChromaDB koleksiyonu açılamadı.", details={"error": str(last_error)}
        )

    def _sync_collection(self) -> Any:
        if self._collection is not None:
            return self._collection
        import chromadb

        settings = self._settings
        settings.ensure_dirs()
        client: Any = None
        try:
            from chromadb.config import Settings as ChromaSettings

            client = chromadb.PersistentClient(
                path=str(settings.chroma_dir),
                settings=ChromaSettings(anonymized_telemetry=False),
            )
        except Exception as exc:  # pragma: no cover - eski/yeni sürüm farkı
            logger.debug("Chroma Settings uyumsuz (%s); varsayılanlarla deneniyor", exc)
            client = chromadb.PersistentClient(path=str(settings.chroma_dir))
        collection = self._sync_get_collection(client)
        self._client = client
        self._collection = collection
        logger.info(
            "ChromaDB hazır: %s (koleksiyon=%s)", settings.chroma_dir, settings.chroma_collection
        )
        return collection

    def _sync_upsert(
        self,
        ids: list[str],
        documents: list[str],
        metadatas: list[dict[str, Any]],
        embeddings: list[list[float]],
    ) -> None:
        collection = self._sync_collection()
        collection.upsert(
            ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings
        )

    def _sync_query(
        self, embedding: list[float], where: dict[str, Any] | None, limit: int
    ) -> dict[str, Any]:
        collection = self._sync_collection()
        kwargs: dict[str, Any] = {
            "query_embeddings": [embedding],
            "n_results": max(1, limit),
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = _normalize_where(where)
        return collection.query(**kwargs)

    def _sync_get(
        self,
        *,
        ids: Sequence[str] | None = None,
        where: dict[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        collection = self._sync_collection()
        kwargs: dict[str, Any] = {"include": ["documents", "metadatas"]}
        if ids is not None:
            kwargs["ids"] = list(ids)
        if where:
            kwargs["where"] = _normalize_where(where)
        if limit is not None:
            kwargs["limit"] = limit
        if offset is not None:
            kwargs["offset"] = offset
        return collection.get(**kwargs)

    def _sync_delete_where(self, where: dict[str, Any]) -> int:
        collection = self._sync_collection()
        data = collection.get(where=_normalize_where(where), include=[])
        ids = [str(item) for item in (data.get("ids") or [])]
        for start in range(0, len(ids), _PAGE_SIZE):
            collection.delete(ids=ids[start : start + _PAGE_SIZE])
        return len(ids)

    # ------------------------------------------------------------------ public
    async def upsert(
        self, chunks: Sequence[Chunk], embeddings: Sequence[Sequence[float]]
    ) -> int:
        """Parçaları vektörleriyle birlikte yazar (idempotent: ``upsert``)."""
        if len(chunks) != len(embeddings):
            raise ValueError("Parça ve vektör sayısı eşleşmiyor")
        if not chunks:
            return 0

        ids = [chunk.id for chunk in chunks]
        documents = [chunk.text for chunk in chunks]
        metadatas = [_clean_metadata(chunk.metadata) for chunk in chunks]
        vectors = [[float(value) for value in vector] for vector in embeddings]

        async with self._lock:
            await asyncio.to_thread(self._sync_upsert, ids, documents, metadatas, vectors)
        return len(ids)

    async def search(
        self, embedding: Sequence[float], *, where: dict[str, Any] | None = None, limit: int
    ) -> list[VectorHit]:
        """Kosinüs benzerliğine göre en yakın parçaları döndürür."""
        async with self._lock:
            raw = await asyncio.to_thread(
                self._sync_query, [float(value) for value in embedding], where, limit
            )
        return _hits_from_query(raw)

    async def get_by_ids(self, ids: Sequence[str]) -> dict[str, VectorRecord]:
        """Verilen parça kimliklerinin metin + metadata bilgisini döndürür."""
        if not ids:
            return {}
        async with self._lock:
            raw = await asyncio.to_thread(self._sync_get, ids=ids)
        return {record.id: record for record in _records_from_get(raw)}

    async def fetch_all(self, *, where: dict[str, Any] | None = None) -> list[VectorRecord]:
        """Filtreye uyan tüm parçaları sayfalayarak okur (indeks yeniden kurma)."""
        records: list[VectorRecord] = []
        offset = 0
        while offset < _MAX_FETCH:
            async with self._lock:
                raw = await asyncio.to_thread(
                    self._sync_get, where=where, limit=_PAGE_SIZE, offset=offset
                )
            batch = _records_from_get(raw)
            records.extend(batch)
            if len(batch) < _PAGE_SIZE:
                break
            offset += _PAGE_SIZE
        return records

    async def delete_document(self, doc_id: str) -> int:
        async with self._lock:
            return await asyncio.to_thread(self._sync_delete_where, {"doc_id": doc_id})

    async def delete_documents(self, doc_ids: Sequence[str]) -> int:
        if not doc_ids:
            return 0
        async with self._lock:
            return await asyncio.to_thread(
                self._sync_delete_where, {"doc_id": {"$in": list(doc_ids)}}
            )

    async def delete_course(self, course_id: str) -> int:
        async with self._lock:
            return await asyncio.to_thread(
                self._sync_delete_where, {"course_id": course_id}
            )

    async def count(self, where: dict[str, Any] | None = None) -> int:
        async with self._lock:
            collection = await asyncio.to_thread(self._sync_collection)
            if where is None:
                return int(await asyncio.to_thread(collection.count))
            raw = await asyncio.to_thread(
                lambda: collection.get(where=_normalize_where(where), include=[])
            )
        return len(raw.get("ids") or [])

    async def health(self) -> tuple[bool, str]:
        """Koleksiyona erişilebiliyor mu?"""
        try:
            total = await self.count()
        except Exception as exc:  # pragma: no cover - ortam hatası
            return False, f"ChromaDB erişilemedi: {exc}"
        return True, f"{total} parça indeksli"

    async def aclose(self) -> None:
        """Kapanışta referansları bırakır."""
        self._collection = None
        self._client = None


def _records_from_get(data: dict[str, Any]) -> list[VectorRecord]:
    ids = data.get("ids") or []
    documents = data.get("documents") or []
    metadatas = data.get("metadatas") or []
    records: list[VectorRecord] = []
    for index, item_id in enumerate(ids):
        text = documents[index] if index < len(documents) else ""
        metadata = metadatas[index] if index < len(metadatas) else {}
        records.append(
            VectorRecord(
                id=str(item_id), text=str(text or ""), metadata=dict(metadata or {})
            )
        )
    return records


def _hits_from_query(data: dict[str, Any]) -> list[VectorHit]:
    ids = (data.get("ids") or [[]])[0]
    documents = (data.get("documents") or [[]])[0]
    metadatas = (data.get("metadatas") or [[]])[0]
    distances = (data.get("distances") or [[]])[0]

    hits: list[VectorHit] = []
    for rank, item_id in enumerate(ids):
        distance = distances[rank] if rank < len(distances) else None
        numeric_distance = float(distance) if distance is not None else 1.0
        text = documents[rank] if rank < len(documents) else ""
        metadata = metadatas[rank] if rank < len(metadatas) else {}
        hits.append(
            VectorHit(
                id=str(item_id),
                text=str(text or ""),
                metadata=dict(metadata or {}),
                score=max(0.0, 1.0 - numeric_distance),
                distance=numeric_distance,
                rank=rank + 1,
            )
        )
    return hits
