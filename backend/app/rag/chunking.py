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

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Settings

#: Türkçe metinlerde cümle/paragraf sınırları; en sonda karakter bazlı bölme.
SEPARATORS: list[str] = ["\n\n", "\n", ". ", "? ", "! ", "; ", ": ", " ", ""]

#: Noktası cümle sonu sayılmayan kısaltmalar (Türkçe akademik metinlerde sık).
_ABBREVIATIONS: tuple[str, ...] = (
    "vb",
    "vs",
    "ör",
    "dr",
    "prof",
    "doç",
    "bkz",
    "yy",
    "krş",
    "bs",
    "no",
    "md",
    "age",
    "s",
    "c",
)
_ABBREVIATION_RE = re.compile(
    r"(?<![0-9A-Za-zÇĞİÖŞÜçğıöşüÂâÎîÛû])("
    + "|".join(sorted(_ABBREVIATIONS, key=len, reverse=True))
    + r")\.",
    re.IGNORECASE,
)
#: Satır başındaki "1. ", "12. " gibi numaralı liste işaretleri.
_NUMBERED_ITEM_RE = re.compile(r"(?m)^(\s*\d{1,3})\.(\s)")
#: Kısaltma/liste noktasının bölünmesini engellemek için geçici işaret.
_DOT_SENTINEL = "\u0001"

_SENTENCE_END_RE = re.compile(r"[.!?…][\"')\]]?\s*$")
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?…](?:\s+|$)")

#: Önceki sayfadan taşınan kısa bağlamın üst sınırı (karakter).
_PAGE_TAIL_LIMIT = 200

_HEADING_MAX_LENGTH = 100
_MARKDOWN_HEADING_RE = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*#*$")
_NUMBERED_HEADING_RE = re.compile(r"^(?P<num>\d{1,3}(?:\.\d{1,3}){1,3})[.)]?\s+(?P<title>\S.*)$")
_KEYWORD_HEADING_RE = re.compile(
    r"^(?P<kw>BÖLÜM|BOLUM|ÜNİTE|UNITE|KONU|CHAPTER|SECTION)\s*(?P<num>\d+)?"
    r"\s*[:.\-–]?\s*(?P<title>.*)$",
    re.IGNORECASE,
)
_UPPER_HEADING_RE = re.compile(r"^[A-ZÇĞİÖŞÜ][A-ZÇĞİÖŞÜ0-9\s.,:;\-–]{2,60}$")


def _protect_abbreviations(text: str) -> str:
    """Kısaltma ve numaralı liste noktalarını geçici işaretle korur."""
    protected = _ABBREVIATION_RE.sub(
        lambda match: match.group(1) + _DOT_SENTINEL, text
    )
    return _NUMBERED_ITEM_RE.sub(
        lambda match: match.group(1) + _DOT_SENTINEL + match.group(2), protected
    )


def _restore_abbreviations(text: str) -> str:
    return text.replace(_DOT_SENTINEL, ".")


def _heading_title(line: str) -> str | None:
    """Bir satır başlık ise başlık metnini döndürür."""
    text = line.strip()
    if not text or len(text) > _HEADING_MAX_LENGTH:
        return None

    match = _MARKDOWN_HEADING_RE.match(text)
    if match:
        return match.group("title").strip() or None

    match = _NUMBERED_HEADING_RE.match(text)
    if match:
        title = match.group("title").strip()
        if title and not title.endswith((".", ";", ",")):
            return f"{match.group('num')} {title}"
        return None

    match = _KEYWORD_HEADING_RE.match(text)
    if match:
        parts = [match.group("kw").upper()]
        if match.group("num"):
            parts.append(match.group("num"))
        if match.group("title"):
            parts.append(match.group("title").strip(" :.-–"))
        return " ".join(parts).strip() or None

    if (
        _UPPER_HEADING_RE.match(text)
        and any(char.isalpha() for char in text)
        and len(text.split()) <= 8
        and not text.endswith((".", ",", ";", ":"))
    ):
        return text
    return None


def _heading_spans(text: str) -> list[tuple[int, str]]:
    """Metindeki başlıkları ``(karakter_ofseti, başlık)`` olarak döndürür."""
    spans: list[tuple[int, str]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        title = _heading_title(line)
        if title:
            spans.append((offset, title))
        offset += len(line)
    return spans


def _page_tail(text: str) -> str:
    """Sayfa ortada/cümle sonunda bitmiyorsa son cümle parçasını döndürür.

    Bir sonraki sayfanın ilk parçasına bu kısa bağlam eklenir; böylece iki sayfa
    arasında bölünen cümleler anlamsızlaşmaz.
    """
    protected = _protect_abbreviations(text)
    stripped = protected.strip()
    if not stripped or _SENTENCE_END_RE.search(stripped):
        return ""

    boundaries = list(_SENTENCE_BOUNDARY_RE.finditer(stripped))
    tail = stripped[boundaries[-1].end() :].strip() if boundaries else stripped
    if not tail:
        return ""

    tail = _restore_abbreviations(tail).strip()
    if len(tail) < 12 or tail.endswith((".", "!", "?", "…")):
        return ""
    if len(tail) > _PAGE_TAIL_LIMIT:
        tail = "…" + tail[-_PAGE_TAIL_LIMIT:]
    return tail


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

    pending_tail = ""
    carried_heading = ""

    for page_number, page_text in pages:
        stats.page_count += 1
        text = (page_text or "").strip()
        if len(text) < settings.pdf_min_page_chars_for_index:
            stats.skipped_pages += 1
            pending_tail = ""
            continue

        headings = _heading_spans(text)
        inherited_heading = carried_heading
        # Kısaltma/liste noktaları korunarak bölünür; böylece "vb." veya "1." gibi
        # ifadeler iki parçaya ayrılmaz. Koruma tek karakterlik olduğundan
        # ``start_index`` değerleri özgün metinle birebir uyumludur.
        documents = splitter.create_documents([_protect_abbreviations(text)])

        for index, document in enumerate(documents):
            body = _restore_abbreviations(document.page_content).strip()
            if not body:
                continue
            start_index = int(document.metadata.get("start_index") or 0)
            heading = inherited_heading
            for offset, title in headings:
                if offset <= start_index:
                    heading = title
                else:
                    break

            continued = bool(pending_tail and index == 0)
            if continued:
                body = f"[önceki sayfadan devam] {pending_tail}\n\n{body}"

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
                        "section_heading": heading or "",
                        "continued_from_previous_page": continued,
                        "page_context": pending_tail if continued else "",
                    },
                )
            )

        if headings:
            carried_heading = headings[-1][1]
        pending_tail = _page_tail(text)

    stats.chunk_count = len(chunks)
    if chunks:
        lengths = [len(chunk.text) for chunk in chunks]
        stats.min_chunk_chars = min(lengths)
        stats.max_chunk_chars = max(lengths)
    return chunks


def chunk_texts(chunks: Sequence[Chunk]) -> list[list[str] | Sequence[str]]:
    """Vektör deposu için gerekli sıralı metin listesi (kısayol)."""
    return [chunk.text for chunk in chunks]
