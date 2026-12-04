"""Map-Reduce ders notu güvenliği testleri (LLM taklidi; ağ/Chroma yok)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.core.enums import NoteFocus, NoteFormat
from app.core.errors import NotFoundError, UpstreamError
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
        self.num_predicts: list[int | None] = []

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        num_predict: int | None = None,
    ) -> str:
        self.calls.append(messages)
        self.num_predicts.append(num_predict)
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
    llm = _StubLlm(["kısa ön özet"])

    condensed = await _service(settings, llm)._condense_units(
        [unit], on_progress=None, warnings=[]
    )

    assert len(condensed) == 1
    assert condensed[0].texts == ["kısa ön özet"]
    assert len(condensed[0].render()) <= budget
    assert condensed[0].pages == [1]
    assert condensed[0].files == ["A.pdf"]
    # Ön sıkıştırma da token tavanıyla çağrılır (sonsuz tekrar döngüsü olmaz).
    assert llm.num_predicts == [900]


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


# ------------------------------------------------- sayfa aralığı ve offline valf


def _paged_records(pages: int = 5, chars: int = 200) -> list[VectorRecord]:
    return [
        VectorRecord(
            id=f"c{page}",
            text=f"{page}. sayfa içeriği " + "x" * chars,
            metadata={
                "doc_id": "d1",
                "file_name": "A.pdf",
                "page_number": page,
                "chunk_index": 0,
            },
        )
        for page in range(1, pages + 1)
    ]


def test_filter_pages_keeps_only_requested_range() -> None:
    records = _paged_records(pages=5)

    kept = NoteService._filter_pages(records, page_start=2, page_end=4)

    assert [record.metadata["page_number"] for record in kept] == [2, 3, 4]
    assert NoteService._filter_pages(records, page_start=None, page_end=None) == records
    assert len(NoteService._filter_pages(records, page_start=4, page_end=None)) == 2
    assert len(NoteService._filter_pages(records, page_start=None, page_end=2)) == 2


def test_filter_pages_drops_records_without_page_metadata() -> None:
    records = [
        VectorRecord(id="c1", text="sayfasız", metadata={"doc_id": "d1"}),
        *_paged_records(pages=2),
    ]

    kept = NoteService._filter_pages(records, page_start=1, page_end=2)

    assert [record.id for record in kept] == ["c1", "c2"]
    assert len(NoteService._filter_pages(records, page_start=None, page_end=None)) == 3


async def test_generate_only_sends_selected_pages_to_model(settings) -> None:
    llm = _StubLlm(["Nihai not."])
    service = NoteService(settings, _StubVectorStore(_paged_records()), llm)  # type: ignore[arg-type]

    await service.generate(
        course_id="course-1",
        course_name="Analiz",
        note_format=NoteFormat.QUICK_SUMMARY,
        focus=NoteFocus.EXAM,
        page_start=3,
        page_end=4,
    )

    source = "\n\n".join(message["content"] for message in llm.calls[0])
    assert "3. sayfa içeriği" in source
    assert "4. sayfa içeriği" in source
    assert "1. sayfa içeriği" not in source
    assert "5. sayfa içeriği" not in source


async def test_generate_reports_empty_page_range(settings) -> None:
    llm = _StubLlm([])
    service = NoteService(settings, _StubVectorStore(_paged_records()), llm)  # type: ignore[arg-type]

    with pytest.raises(NotFoundError) as excinfo:
        await service.generate(
            course_id="course-1",
            course_name="Analiz",
            note_format=NoteFormat.DETAILED,
            focus=NoteFocus.CONCEPTS,
            page_start=90,
            page_end=99,
        )

    assert "sayfa aralığında" in excinfo.value.message
    assert llm.calls == []


async def test_offline_mode_caps_map_units_and_warns(settings) -> None:
    """420 sayfalık kitap: çevrimdışı modda çağrı sayısı sabit valfe iner."""
    tuned = settings.model_copy(
        update={
            "llm_mode": "offline",
            "cloud_api_key": "",
            "offline_note_max_map_units": 2,
            "note_max_map_units": 80,
        }
    )
    records = _paged_records(pages=6, chars=2000)
    llm = _StubLlm(["Bölüm özeti bir.", "Bölüm özeti iki.", "Nihai not."])
    service = NoteService(tuned, _StubVectorStore(records), llm)  # type: ignore[arg-type]

    note = await service.generate(
        course_id="course-1",
        course_name="Analiz",
        note_format=NoteFormat.DETAILED,
        focus=NoteFocus.CONCEPTS,
    )

    assert note.unit_count == 2
    # 2 map + 1 final: ön sıkıştırma LLM çağrısı yapılmadı (deterministik kırpma).
    assert len(llm.calls) == 3
    assert any("en fazla 2 bölüm" in warning for warning in note.warnings)
    assert any("sayfa aralığı" in warning for warning in note.warnings)
    for call in llm.calls[:2]:
        user_text = next(
            message["content"] for message in call if "sayfa içeriği" in message["content"]
        )
        # İstem başlığı (~300 karakter) + bütçeye kırpılmış metin; ham 6 sayfa
        # (12.000 karakter) modele hiç gitmez.
        assert len(user_text) <= tuned.note_map_input_chars + 400
        assert len(user_text) < 6000


def test_cloud_mode_keeps_wide_map_unit_budget(settings) -> None:
    tuned = settings.model_copy(
        update={
            "llm_mode": "auto",
            "cloud_provider": "gemini",
            "cloud_api_key": "sk-test-123456",
        }
    )

    service = NoteService(tuned, _StubVectorStore([]), _StubLlm([]))  # type: ignore[arg-type]

    assert service._map_unit_limit == tuned.note_max_map_units
    assert tuned.offline_note_max_map_units < tuned.note_max_map_units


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

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        num_predict: int | None = None,
    ) -> str:
        raise AssertionError("on_token varken senkron chat kullanılmamalı")

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        num_predict: int | None = None,
    ) -> AsyncIterator[str]:
        self.stream_calls += 1
        self.calls.append(messages)
        self.num_predicts.append(num_predict)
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
    # İki bölüm oluşacak kadar uzun (tek geçiş bütçesi 1.000'in üzerinde) içerik.
    tuned = settings.model_copy(
        update={"note_map_input_chars": 600, "note_single_pass_chars": 1000}
    )
    records = [
        VectorRecord(
            id=f"c{page}",
            text="t" * 550,
            metadata={
                "doc_id": "d1",
                "file_name": "A.pdf",
                "page_number": page,
                "chunk_index": 0,
            },
        )
        for page in range(1, 3)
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


def _page_records(texts: list[str], *, file_name: str = "A.pdf") -> list[VectorRecord]:
    """Her metni ayrı sayfaya yerleştiren kayıtlar (sıralama deterministik)."""
    return [
        VectorRecord(
            id=f"c{page}",
            text=text,
            metadata={
                "doc_id": "d1",
                "file_name": file_name,
                "page_number": page,
                "chunk_index": 0,
            },
        )
        for page, text in enumerate(texts, start=1)
    ]


async def test_generate_single_pass_covers_multi_unit_document(settings) -> None:
    """Tek geçiş bütçesine sığan çok bölümlü PDF map/reduce hattına **girmez**.

    Regresyon: koşul ``len(units) == 1`` iken 2+ bölümlü ama bütçeye sığan
    belgeler gereksiz map/reduce turuna düşüyor, %5'te uzun süre bekliyordu.
    """
    tuned = settings.model_copy(
        update={"note_map_input_chars": 500, "note_single_pass_chars": 1000}
    )
    first, second = "1" + "x" * 399, "2" + "y" * 399
    llm = _StubLlm(["# Ders Notu\nTek geçiş yanıtı."])
    service = NoteService(tuned, _StubVectorStore(_page_records([first, second])), llm)
    updates: list[dict[str, Any]] = []

    async def collect(update: dict[str, Any]) -> None:
        updates.append(update)

    note = await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.DETAILED,
        focus=NoteFocus.CONCEPTS,
        on_progress=collect,
    )

    assert note.unit_count == 2  # planlama iki bölüm gördü
    assert len(llm.calls) == 1  # map/reduce çağrısı yapılmadı
    prompt = llm.calls[0][-1]["content"]
    assert first in prompt and second in prompt
    assert prompt.index(first) < prompt.index(second)  # sıra korunur
    assert "Tek geçiş yanıtı" in note.markdown
    assert any("tek geçişte" in str(item.get("message", "")) for item in updates)


async def test_map_reduce_and_final_calls_carry_num_predict(settings) -> None:
    """Yerel modelde map=650, reduce=900, nihai not=2048 token tavanı uygulanır."""
    tuned = settings.model_copy(
        update={
            "note_map_input_chars": 500,
            "note_single_pass_chars": 1000,
            "note_reduce_input_chars": 1000,
        }
    )
    llm = _StubLlm(
        ["ö" * 400] * 4 + ["ü" * 400] * 2 + ["# Ders Notu\nTürev anlık hızdır."]
    )
    service = NoteService(
        tuned, _StubVectorStore(_page_records(["t" * 300 for _ in range(4)])), llm
    )

    note = await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.DETAILED,
        focus=NoteFocus.CONCEPTS,
    )

    assert note.unit_count == 4
    assert len(llm.calls) == 7  # 4 map + 2 reduce + 1 nihai not
    assert llm.num_predicts == [650, 650, 650, 650, 900, 900, 2048]


async def test_streaming_final_note_uses_larger_cap_for_cloud(settings) -> None:
    """Bulut tercih edilirken nihai not tavanı 4.096'ya çıkar."""

    class _CloudStreamingStubLlm(_StreamingStubLlm):
        prefer_cloud = True

    llm = _CloudStreamingStubLlm(["# Ders Notu\nTürev anlık hızdır."])
    service = NoteService(settings, _StubVectorStore(_records()), llm)  # type: ignore[arg-type]
    tokens: list[str] = []

    async def collect(text: str) -> None:
        tokens.append(text)

    await service.generate(
        course_id="course-1",
        course_name="Matematik",
        note_format=NoteFormat.QUICK_SUMMARY,
        focus=NoteFocus.EXAM,
        on_token=collect,
    )

    assert tokens == ["# Ders Notu\nTürev anlık hızdır."]
    assert llm.num_predicts == [4096]
