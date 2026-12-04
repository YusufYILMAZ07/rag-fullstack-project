"""Servis örnekleri (uygulama ömrü boyunca tek) ve FastAPI bağımlılıkları.

Adım 2'de eklenecek router'lar bu fonksiyonları ``Depends(...)`` ile kullanacak.
Testlerde ``reset_services()`` çağrılarak örnekler tazelenir.
"""

from __future__ import annotations

from functools import lru_cache

from .core.config import get_settings
from .rag.bm25 import Bm25Store
from .rag.embeddings import OllamaEmbedder
from .rag.qa import QaService
from .rag.retriever import HybridRetriever
from .rag.vector_store import VectorStore
from .services.exam_service import ExamService
from .services.export_service import ExportService
from .services.feynman_service import FeynmanService
from .services.ingest_service import IngestService
from .services.llm_router import LlmRouter
from .services.note_service import NoteService
from .services.progress_hub import ProgressHub
from .services.study_service import StudyService


@lru_cache(maxsize=1)
def get_vector_store() -> VectorStore:
    return VectorStore(get_settings())


@lru_cache(maxsize=1)
def get_embedder() -> OllamaEmbedder:
    return OllamaEmbedder(get_settings())


@lru_cache(maxsize=1)
def get_llm() -> LlmRouter:
    """Hibrit yönlendirici: bulut varsa bulut, hata/çevrimdışı durumda Ollama."""
    return LlmRouter(get_settings())


@lru_cache(maxsize=1)
def get_bm25_store() -> Bm25Store:
    return Bm25Store(get_settings(), get_vector_store())


@lru_cache(maxsize=1)
def get_retriever() -> HybridRetriever:
    return HybridRetriever(
        get_settings(), get_embedder(), get_vector_store(), get_bm25_store()
    )


@lru_cache(maxsize=1)
def get_qa_service() -> QaService:
    return QaService(get_settings(), get_retriever(), get_llm())


@lru_cache(maxsize=1)
def get_note_service() -> NoteService:
    return NoteService(get_settings(), get_vector_store(), get_llm())


@lru_cache(maxsize=1)
def get_study_service() -> StudyService:
    return StudyService(get_settings(), get_llm())


@lru_cache(maxsize=1)
def get_feynman_service() -> FeynmanService:
    """Feynman değerlendirmesi: hibrit getirim + LLM (atıflar deterministik)."""
    return FeynmanService(get_settings(), get_retriever(), get_llm())


@lru_cache(maxsize=1)
def get_exam_service() -> ExamService:
    """Çıkmış soru eşleştirici: yalnızca hibrit getirim (LLM çağrısı yok)."""
    return ExamService(get_settings(), get_retriever())



@lru_cache(maxsize=1)
def get_ingest_service() -> IngestService:
    return IngestService(
        get_settings(), get_vector_store(), get_bm25_store(), get_embedder()
    )


@lru_cache(maxsize=1)
def get_export_service() -> ExportService:
    return ExportService(get_settings())


@lru_cache(maxsize=1)
def get_progress_hub() -> ProgressHub:
    """İndeksleme ilerleme olaylarının süreç içi yayın kanalı (SSE)."""
    return ProgressHub()


_FACTORIES = (
    get_vector_store,
    get_embedder,
    get_llm,
    get_bm25_store,
    get_retriever,
    get_qa_service,
    get_note_service,
    get_study_service,
    get_feynman_service,
    get_exam_service,
    get_ingest_service,
    get_export_service,
    get_progress_hub,
)


def reset_services() -> None:
    """Önbelleklenmiş servis örneklerini temizler."""
    for factory in _FACTORIES:
        factory.cache_clear()


async def shutdown_services() -> None:
    """Kapanışta açık kaynakları bırakır.

    ``LlmRouter`` bulut (httpx) ve yerel istemcileri birlikte kapatır; oluşturulmadıysa
    hiç çağrılmaz, böylece kapanış gereksiz bağlantı açmaz.
    """
    if get_vector_store.cache_info().currsize:
        await get_vector_store().aclose()
    if get_llm.cache_info().currsize:
        await get_llm().aclose()
    reset_services()
