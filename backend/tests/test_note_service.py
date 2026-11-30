"""Map-Reduce ders notu güvenliği testleri (LLM taklidi; ağ/Chroma yok)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.core.enums import NoteFocus, NoteFormat
from app.core.errors import UpstreamError
from app.rag.vector_store import VectorRecord
from app.services.note_service import (
    NoteService,
    NoteUnit,
    _clip_text,
    _is_empty_summary,
    _record_sort_key,
)


class _StubLlm:
    """Sırayla yanıt (veya istisna) döndüren sahte LLM."""

    model = "stub-model"

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def chat(self, messages: list[dict[str, str]], *, temperature: float = 0.0) -> str:
        self.calls.append(messages)
        if not self._responses:
            raise AssertionError("Beklenmeyen LLM çağrısı")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class _StubVectorStore:
    def __init__(self, records: list[VectorRecord]) -> None:
        self._records = records

    async def fetch_all(self, *, where: dict[str, Any] | None = None) -> list[VectorRecord]:
        return list(self._records)


def _service(settings, llm: _StubLlm) -> NoteService:
    return NoteService(settings, _StubVectorStore([]), llm)  # type: ignore[arg-type]


def _unit(
    index: int,
    *,
    file_name: str = "A.pdf",
    page: int = 1,
    text: str = "bölüm metni",
) -> NoteUnit:
    return NoteUnit(
        index=index,
        label=f"{file_name} (s. {page})",
        texts=[text],
        pages=[page],
        files=[file_name],
        char_count=len(text),
    )


@pytest.mark.parametrize(
    "text",
    ["İÇERİK YOK", "Icerik yok.", "içerik yok!!!", "  **İçerik yok**"],
)
def test_is_empty_summary_recognizes_turkish_variants(text: str) -> None:
    assert _is_empty_summary(text) is True


def test_is_empty_summary_rejects_real_content() -> None:
    assert _is_empty_summary("Bu bölümde türev kuralları anlatılır.") is False
    # "yoksa" bir koşul bağlacıdır; boş özet işareti değildir.
    assert _is_empty_summary("İçerik yoksa limit tanımına bakın.") is False


def test_record_sort_key_orders_by_document_then_page() -> None:
    records = [
        VectorRecord(
            id="1",
            text="",
            metadata={"doc_id": "d2", "file_name": "B.pdf", "page_number": 1},
        ),
        VectorRecord(
            id="2",
            text="",
            metadata={"doc_id": "d1", "file_name": "a.pdf", "page_number": 9},
        ),
        VectorRecord(
            id="3",
            text="",
            metadata={"doc_id": "d1", "file_name": "A.pdf", "page_number": 2},
        ),
    ]

    assert [record.id for record in sorted(records, key=_record_sort_key)] == ["3", "2", "1"]


def test_clip_text_never_exceeds_budget() -> None:
    clipped = _clip_text("a" * 500, 100)

    assert len(clipped) <= 100
    assert clipped.startswith("a")
    assert clipped.endswith("a")
    assert "…" in clipped
    assert _clip_text("kısa", 100) == "kısa"


def test_merge_to_limit_combines_units_and_page_ranges(settings) -> None:
    service = _service(settings, _StubLlm([]))
    units = [
        _unit(1, page=1),
        _unit(2, page=2),
        _unit(3, page=3),
    ]

    merged = service._merge_to_limit(units, 2)

    assert len(merged) == 2
    assert merged[0].pages == [1, 2]
    assert merged[1].pages == [3]
    assert [unit.index for unit in merged] == [1, 2]


async def test_condense_units_enforces_map_budget(settings) -> None:
    budget = settings.note_map_input_chars
    unit = _unit(1, text="x" * (budget * 2))

    condensed = await _service(settings, _StubLlm(["kısa ön özet"]))._condense_units(
        [unit], on_progress=None, warnings=[]
    )

    assert len(condensed) == 1
    assert condensed[0].texts == ["kısa ön özet"]
    assert len(condensed[0].render()) <= budget
    assert condensed[0].pages == [1]
    assert condensed[0].files == ["A.pdf"]


async def test_condense_units_falls_back_to_clipped_raw_text(settings) -> None:
    budget = settings.note_map_input_chars
    unit = _unit(1, file_name="B.pdf", text="y" * (budget * 2))
    llm = _StubLlm([RuntimeError("model kapalı"), RuntimeError("model kapalı")])
    warnings: list[str] = []

    condensed = await _service(settings, llm)._condense_units(
        [unit], on_progress=None, warnings=warnings
    )

    assert len(condensed) == 1
    assert len(condensed[0].render()) <= budget
    assert "…" in condensed[0].render()
    assert len(llm.calls) == 2  # bir yeniden deneme
    assert warnings and "ham metin" in warnings[0]


async def test_condense_units_skips_short_units_without_calling_llm(settings) -> None:
    llm = _StubLlm([])
    units = [_unit(1, text="kısa"), _unit(2, text="metin")]

    condensed = await _service(settings, llm)._condense_units(
        units, on_progress=None, warnings=[]
    )

    assert condensed == units
    assert llm.calls == []


async def test_map_units_retries_once_then_succeeds(settings) -> None:
    llm = _StubLlm([RuntimeError("geçici hata"), "## Türev\nAnlık hızdır."])
    summaries, warnings = await _service(settings, llm)._map_units(
        [_unit(1)],
        note_format=NoteFormat.DETAILED,
        focus=NoteFocus.CONCEPTS,
        on_progress=None,
    )

    assert len(llm.calls) == 2
    assert warnings == []
    assert summaries == ["## A.pdf (s. 1)\n## Türev\nAnlık hızdır."]


async def test_map_units_skips_permanently_failing_unit(settings) -> None:
    llm = _StubLlm(
        [RuntimeError("kapalı"), RuntimeError("kapalı"), "İkinci bölümün özeti."]
    )
    units = [_unit(1, page=1), _unit(2, page=2)]

    summaries, warnings = await _service(settings, llm)._map_units(
        units,
        note_format=NoteFormat.CORNELL,
        focus=NoteFocus.EXAM,
        on_progress=None,
    )

    assert len(summaries) == 1
    assert "A.pdf (s. 2)" in summaries[0]
    assert warnings and "atlandı" in warnings[0]


async def test_map_units_treats_empty_marker_as_no_summary(settings) -> None:
    llm = _StubLlm(["İÇERİK YOK", "İÇERİK YOK"])

    with pytest.raises(UpstreamError):
        await _service(settings, llm)._map_units(
            [_unit(1), _unit(2, page=2)],
            note_format=NoteFormat.QUICK_SUMMARY,
            focus=NoteFocus.CONCEPTS,
            on_progress=None,
        )


async def test_reduce_all_keeps_raw_notes_when_llm_fails(settings) -> None:
    llm = _StubLlm(
        [
            "Birleşik özet",
            RuntimeError("kapalı"),
            RuntimeError("kapalı"),
        ]
    )
    tuned = settings.model_copy(update={"note_reduce_input_chars": 200})
    summaries = ["a" * 100, "b" * 100, "c" * 100]

    text, warnings = await _service(tuned, llm)._reduce_all(summaries, on_progress=None)

    assert "Birleşik özet" in text
    assert "c" * 100 in text  # başarısız toplu işin ham özeti korunur
    assert warnings and "ham özetler korundu" in warnings[0]


async def test_reduce_all_returns_single_summary_untouched(settings) -> None:
    llm = _StubLlm([])
    service = _service(settings, llm)

    text, warnings = await service._reduce_all(["tek özet"], on_progress=None)

    assert text == "tek özet"
    assert warnings == []
    assert llm.calls == []


class _StreamingStubLlm(_StubLlm):
    """``stream_chat`` ile parça parça yanıt veren sahte LLM (``chat`` çağrılmamalı)."""

    def __init__(
        self,
        chunks: list[str],
        *,
        fail_after: int | None = None,
        fail_first_attempt: bool = False,
    ) -> None:
        super().__init__([])
        self._chunks = list(chunks)
        self._fail_after = fail_after
        self._fail_first_attempt = fail_first_attempt
        self.stream_calls = 0

    async def chat(self, messages: list[dict[str, str]], *, temperature: float = 0.0) -> str:
        raise AssertionError("on_token varken senkron chat kullanılmamalı")

    async def stream_chat(
        self, messages: list[dict[str, str]], *, temperature: float = 0.0
    ) -> AsyncIterator[str]:
        self.stream_calls += 1
        self.calls.append(messages)
        if self._fail_first_attempt and self.stream_calls == 1:
            raise RuntimeError("geçici akış hatası")
        for position, chunk in enumerate(self._chunks):
            if self._fail_after is not None and position >= self._fail_after:
                raise RuntimeError("akış koptu")
            yield chunk


def _records(text: str = "Türev, anlık hızı verir.") -> list[VectorRecord]:
    return [
        VectorRecord(
            id="c1",
            text=text,
            metadata={
                "doc_id": "d1",
                "file_name": "A.pdf",
                "page_number": 1,
                "chunk_index": 0,
            },
        )
    ]


async def test_generate_without_on_token_keeps_single_chat_call(settings) -> None:
    llm = _StubLlm(["Nihai not."])
    service = NoteService(settings, _StubVectorStore(_records()), llm)  # type: ignore[arg-type]

    note = await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.QUICK_SUMMARY,
        focus=NoteFocus.EXAM,
    )

    assert "Nihai not." in note.markdown
    assert len(llm.calls) == 1  # akış geri çağrısı yokken tek senkron çağrı


async def test_generate_streams_final_note_tokens(settings) -> None:
    llm = _StreamingStubLlm(["# Ders Notu\n\n", "Türev ", "anlık hızdır."])
    service = NoteService(settings, _StubVectorStore(_records()), llm)  # type: ignore[arg-type]
    tokens: list[str] = []

    async def collect(text: str) -> None:
        tokens.append(text)

    note = await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.DETAILED,
        focus=NoteFocus.CONCEPTS,
        on_token=collect,
    )

    assert tokens == ["# Ders Notu\n\n", "Türev ", "anlık hızdır."]
    assert "Türev anlık hızdır." in note.markdown
    assert note.markdown.startswith("# Matematik — Ders Notu")
    assert "Ders Notu\n\n" not in note.markdown  # başlık sunucuda yeniden yazıldı
    assert llm.stream_calls == 1


async def test_generate_retries_stream_when_nothing_was_sent(settings) -> None:
    llm = _StreamingStubLlm(["Nihai not."], fail_first_attempt=True)
    service = NoteService(settings, _StubVectorStore(_records()), llm)  # type: ignore[arg-type]
    tokens: list[str] = []

    async def collect(text: str) -> None:
        tokens.append(text)

    note = await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.QUICK_SUMMARY,
        focus=NoteFocus.EXAM,
        on_token=collect,
    )

    assert tokens == ["Nihai not."]
    assert "Nihai not." in note.markdown
    assert llm.stream_calls == 2


async def test_generate_does_not_replay_text_after_partial_stream_failure(settings) -> None:
    llm = _StreamingStubLlm(["kısmi parça", "asla gönderilmez"], fail_after=1)
    service = NoteService(settings, _StubVectorStore(_records()), llm)  # type: ignore[arg-type]
    tokens: list[str] = []

    async def collect(text: str) -> None:
        tokens.append(text)

    with pytest.raises(UpstreamError):
        await service.generate(
            course_id="course-1",
            course_name="Matematik",
            note_format=NoteFormat.DETAILED,
            focus=NoteFocus.CONCEPTS,
            on_token=collect,
        )

    # İlk parça istemciye gitti; yeniden denemek aynı metni iki kez akıtırdı.
    assert tokens == ["kısmi parça"]
    assert llm.stream_calls == 1


async def test_generate_continues_when_one_unit_fails(settings) -> None:
    tuned = settings.model_copy(update={"note_map_input_chars": 500})
    records = [
        VectorRecord(
            id=f"c{page}",
            text="t" * 200,
            metadata={
                "doc_id": "d1",
                "file_name": "A.pdf",
                "page_number": page,
                "chunk_index": 0,
            },
        )
        for page in range(1, 5)
    ]
    llm = _StubLlm(
        [
            RuntimeError("kapalı"),
            RuntimeError("kapalı"),
            "İkinci bölümün özeti.",
            "# Ders Notu\nTürev anlık hızdır.",
        ]
    )
    service = NoteService(tuned, _StubVectorStore(records), llm)  # type: ignore[arg-type]

    note = await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.DETAILED,
        focus=NoteFocus.CONCEPTS,
        on_progress=None,
    )

    assert note.unit_count == 2
    assert "## Kaynaklar" in note.markdown
    assert "**A.pdf**" in note.markdown
    assert any("atlandı" in warning for warning in note.warnings)
    assert note.document_ids == ["d1"]
