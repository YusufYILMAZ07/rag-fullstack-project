"""Sayfa farkındalıklı, cümle/formül dostu metin parçalama.

Neden özel ayarlar?
-------------------
* Eski prototip 1000 karakterlik, örtüşmesiz kör dilimler kullanıyordu; cümleler
  ve formüller ikiye bölünüyordu. Burada ``RecursiveCharacterTextSplitter``
  Türkçe cümle sonları ve paragraf sınırlarına saygı duyacak şekilde yapılandırılır.
* Parçalar **sayfa bazında** üretilir; böylece her parça tek bir ``page_number``
  taşır ve kaynak atıfları (`[Ders.pdf, s. 12]`) hiçbir zaman yanlış sayfayı
  göstermez. Uzun sayfalar kendi içinde örtüşmeli olarak bölünür.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Settings

#: Türkçe metinlerde cümle/paragraf sınırları; en sonda karakter bazlı bölme.
SEPARATORS: list[str] = ["\n\n", "\n", ". ", "? ", "! ", "; ", ": ", " ", ""]


@dataclass(slots=True)
class Chunk:
    """Vektör deposuna yazılacak tek bir metin parçası."""

    id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def page_number(self) -> int:
        return int(self.metadata.get("page_number") or 0)

    @property
    def file_name(self) -> str:
        return str(self.metadata.get("file_name") or "")


@dataclass(slots=True)
class ChunkingStats:
    page_count: int = 0
    chunk_count: int = 0
    skipped_pages: int = 0
    min_chunk_chars: int = 0
    max_chunk_chars: int = 0


def _make_splitter(settings: Settings) -> Any:
    """LangChain splitter'ı tembel oluşturur (import maliyeti düşük tutulur)."""
    try:
        from langchain_text_splitters import RecursiveCharacterTextSplitter
    except ImportError as exc:  # pragma: no cover - kurulum hatası
        raise RuntimeError(
            "langchain-text-splitters kurulu değil. `pip install -r requirements.txt`"
        ) from exc

    return RecursiveCharacterTextSplitter(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        separators=SEPARATORS,
        keep_separator=True,
        strip_whitespace=True,
        length_function=len,
        add_start_index=True,
    )


def build_chunks(
    *,
    course_id: str,
    doc_id: str,
    file_name: str,
    file_hash: str,
    pages: Iterable[tuple[int, str]],
    settings: Settings,
    stats: ChunkingStats | None = None,
) -> list[Chunk]:
    """``(sayfa_no, sayfa_metni)`` çiftlerinden parçalar üretir."""
    splitter = _make_splitter(settings)
    chunks: list[Chunk] = []
    if stats is None:
        stats = ChunkingStats()

    for page_number, page_text in pages:
        stats.page_count += 1
        text = (page_text or "").strip()
        if len(text) < settings.pdf_min_page_chars_for_index:
            stats.skipped_pages += 1
            continue

        documents = splitter.create_documents([text])
        for index, document in enumerate(documents):
            body = document.page_content.strip()
            if not body:
                continue
            start_index = int(document.metadata.get("start_index") or 0)
            chunks.append(
                Chunk(
                    id=f"{doc_id}:p{page_number}:c{index}",
                    text=body,
                    metadata={
                        "course_id": course_id,
                        "doc_id": doc_id,
                        "file_name": file_name,
                        "file_hash": file_hash,
                        "page_number": page_number,
                        "chunk_index": index,
                        "char_start": start_index,
                        "char_count": len(body),
                    },
                )
            )

    stats.chunk_count = len(chunks)
    if chunks:
        lengths = [len(chunk.text) for chunk in chunks]
        stats.min_chunk_chars = min(lengths)
        stats.max_chunk_chars = max(lengths)
    return chunks


def chunk_texts(chunks: Sequence[Chunk]) -> list[list[str] | Sequence[str]]:
    """Vektör deposu için gerekli sıralı metin listesi (kısayol)."""
    return [chunk.text for chunk in chunks]
