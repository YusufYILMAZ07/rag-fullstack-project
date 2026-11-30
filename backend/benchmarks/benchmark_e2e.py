"""Adım 4/4 — uçtan uca yanıt, atıf ve kaynak ölçümü.

Her soru için hibrit getirim → SSE akışı → atıf normalizasyonu çalıştırılır ve
şu metrikler üretilir:

* **Atıf doğruluğu** — yanıtlanabilir sorularda en az bir doğru sayfa atfı
* **Atıf kesinliği / geri çağırma** — verilen atıfların ne kadarı altın sayfa
* **Anahtar kelime kapsamı** — referans yanıttaki anahtar kavramların oranı
* **Uydurma oranı** — yanıtsız sorularda reddetmeyip yanıt üretme sıklığı
* **İlk token / toplam gecikme** — akışın ilk parçası ve tam yanıt süresi
* **Tepe RSS** — süreç bellek tüketimi

Kullanım::

    cd backend
    .venv/bin/python -m benchmarks.benchmark_e2e --mock
    .venv/bin/python -m benchmarks.benchmark_e2e --live --limit 10
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError
from app.rag.qa import normalize_citation_markers

from .common import (
    DEFAULT_TOP_K,
    METHODS,
    CorpusIndex,
    Question,
    build_eval_chunks,
    corpus_summary,
    extract_citation_pages,
    is_refusal,
    keyword_coverage,
    load_ground_truth,
    load_pdf_pages,
    make_embedder,
    make_qa_backend,
    peak_ram_mb,
    render_table,
    to_retrieved_chunks,
    utc_now,
    write_json,
)

RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_OUTPUT = RESULTS_DIR / "e2e.json"
DEFAULT_METHOD = "hybrid_rrf"


@dataclass(slots=True)
class AnswerRun:
    """Tek bir sorunun getirim + yanıt + atıf sonucu."""

    id: str
    question: str
    answerable: bool
    answer: str
    refused: bool
    citations: list[tuple[str, int]]
    gold: list[tuple[str, int]]
    citation_precision: float
    citation_recall: float
    cited_correctly: bool
    keyword_coverage: float
    retrieval_ms: float
    first_token_ms: float
    total_ms: float
    top_pages: list[tuple[str, int]]


def citation_scores(
    citations: Sequence[tuple[str, int]], gold: Sequence[tuple[str, int]]
) -> tuple[float, float, bool]:
    """``(kesinlik, geri çağırma, en az bir doğru atıf var mı)`` döndürür."""
    gold_set = {(file_name.strip(), int(page)) for file_name, page in gold}
    cited = {(file_name.strip(), int(page)) for file_name, page in citations}
    if not gold_set:
        return 0.0, 0.0, False
    correct = cited & gold_set
    precision = len(correct) / len(cited) if cited else 0.0
    recall = len(correct) / len(gold_set)
    return precision, recall, bool(correct)


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def summarize(runs: Sequence[AnswerRun]) -> dict[str, float | int | None]:
    """Soru sonuçlarından rapor metriklerini üretir (tanımsız oranlar ``None``)."""
    answerable = [run for run in runs if run.answerable]
    unanswerable = [run for run in runs if not run.answerable]
    answerable_refusals = sum(1 for run in answerable if run.refused)
    unanswerable_refusals = sum(1 for run in unanswerable if run.refused)
    refusal_accuracy = (
        unanswerable_refusals / len(unanswerable) if unanswerable else None
    )
    return {
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "citation_precision": _mean([run.citation_precision for run in answerable]),
        "citation_recall": _mean([run.citation_recall for run in answerable]),
        "citation_accuracy": _mean(
            [1.0 if run.cited_correctly else 0.0 for run in answerable]
        ),
        "keyword_coverage": _mean([run.keyword_coverage for run in answerable]),
        "false_refusal_rate": (
            answerable_refusals / len(answerable) if answerable else None
        ),
        "refusal_accuracy": refusal_accuracy,
        "hallucination_rate": (
            1.0 - refusal_accuracy if refusal_accuracy is not None else None
        ),
        "fabricated_citation_rate": _mean(
            [1.0 if run.citations else 0.0 for run in unanswerable]
        ),
        "avg_retrieval_ms": _mean([run.retrieval_ms for run in runs]),
        "avg_first_token_ms": _mean([run.first_token_ms for run in runs]),
        "median_first_token_ms": _median([run.first_token_ms for run in runs]),
        "avg_total_ms": _mean([run.total_ms for run in runs]),
        "median_total_ms": _median([run.total_ms for run in runs]),
    }


async def stream_answer(
    qa: Any, question: str, hits: Sequence[Any]
) -> tuple[str, float, float]:
    """Yanıtı akıştan toplar; ``(yanıt, ilk token ms, toplam ms)`` döndürür."""
    started = time.perf_counter()
    first_token_ms: float | None = None
    parts: list[str] = []
    async for delta in qa.stream(question, hits):
        if first_token_ms is None and delta.strip():
            first_token_ms = (time.perf_counter() - started) * 1000.0
        parts.append(delta)
    answer = "".join(parts)
    total_ms = (time.perf_counter() - started) * 1000.0
    if first_token_ms is None:
        first_token_ms = total_ms
    return answer, first_token_ms, total_ms


async def evaluate_question(
    *, qa: Any, index: CorpusIndex, question: Question, top_k: int, method: str
) -> AnswerRun:
    """Tek soruyu getirir, akışla yanıtlar ve atıf metriklerini hesaplar."""
    hits, retrieval_ms = await index.search(method, question.question, top_k=top_k)
    answer, first_token_ms, total_ms = await stream_answer(
        qa, question.question, hits
    )
    answer = normalize_citation_markers(answer, to_retrieved_chunks(hits))
    citations = extract_citation_pages(answer)
    gold = [(page.file_name, page.page) for page in question.gold]
    precision, recall, cited_correctly = citation_scores(citations, gold)
    return AnswerRun(
        id=question.id,
        question=question.question,
        answerable=question.answerable,
        answer=answer,
        refused=is_refusal(answer),
        citations=citations,
        gold=gold,
        citation_precision=precision,
        citation_recall=recall,
        cited_correctly=cited_correctly,
        keyword_coverage=keyword_coverage(answer, question.keywords),
        retrieval_ms=retrieval_ms,
        first_token_ms=first_token_ms,
        total_ms=total_ms,
        top_pages=[
            (hit.chunk.file_name, hit.chunk.page_number) for hit in hits
        ],
    )


def _format_pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _format_ms(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def print_summary(
    summary: dict[str, float | int | None], runs: Sequence[AnswerRun]
) -> None:
    """Konsola metrik tablosu ve ıskalanan atıfları yazar."""
    rows = [
        ["Atıf doğruluğu", _format_pct(summary["citation_accuracy"])],
        ["Atıf kesinliği", _format_pct(summary["citation_precision"])],
        ["Atıf geri çağırma", _format_pct(summary["citation_recall"])],
        ["Anahtar kelime kapsamı", _format_pct(summary["keyword_coverage"])],
        ["Yanlış ret oranı", _format_pct(summary["false_refusal_rate"])],
        ["Reddetme doğruluğu (yanıtsız)", _format_pct(summary["refusal_accuracy"])],
        ["Uydurma oranı", _format_pct(summary["hallucination_rate"])],
        [
            "İlk token (ort./med., ms)",
            f"{_format_ms(summary['avg_first_token_ms'])} / "
            f"{_format_ms(summary['median_first_token_ms'])}",
        ],
        [
            "Toplam yanıt (ort./med., ms)",
            f"{_format_ms(summary['avg_total_ms'])} / "
            f"{_format_ms(summary['median_total_ms'])}",
        ],
        ["Getirim (ort., ms)", _format_ms(summary["avg_retrieval_ms"])],
        [
            "Soru (yanıtlanabilir/yanıtsız)",
            f"{summary['answerable']} / {summary['unanswerable']}",
        ],
    ]
    print(render_table(["Metrik", "Değer"], rows))

    misses = [run for run in runs if run.answerable and not run.cited_correctly][:5]
    if misses:
        print("\nAtıfı ıskalayan sorular (ilk 5):")
        for run in misses:
            cited = (
                ", ".join(f"{name} s.{page}" for name, page in run.citations)
                or "atıf yok"
            )
            gold = ", ".join(f"{name} s.{page}" for name, page in run.gold) or "—"
            print(f"  {run.id}: {cited} | altın: {gold}")


async def run(args: argparse.Namespace) -> dict[str, Any]:
    """Uçtan uca değerlendirmeyi yürütür ve rapor JSON'unu döndürür."""
    settings = Settings(ocr_enabled=False)
    pages = load_pdf_pages()
    all_questions = load_ground_truth()
    answerable = [question for question in all_questions if question.answerable]
    unanswerable = [question for question in all_questions if not question.answerable]
    if args.limit > 0:
        answerable = answerable[: args.limit]
        unanswerable = unanswerable[: args.limit]
    if not answerable:
        raise ValueError("Yanıtlanabilir soru seçilmedi")

    chunks = build_eval_chunks(
        pages, chunk_size=args.chunk_size, chunk_overlap=args.chunk_overlap
    )
    if not chunks:
        raise ValueError(f"{args.chunk_size}/{args.chunk_overlap}: parça üretilemedi")

    embedder = make_embedder(mock=not args.live, settings=settings)
    index, index_seconds = await CorpusIndex.build(chunks, embedder=embedder)
    qa = make_qa_backend(mock=not args.live, settings=settings)
    mode = "live" if args.live else "mock"

    print(
        f"Korpus: {len(pages)} sayfa, {index.chunk_count} parça | "
        f"soru: {len(answerable)} yanıtlanabilir + {len(unanswerable)} yanıtsız | "
        f"embedding: {embedder.model} | QA: {qa.model} | mod: {mode}"
    )

    runs: list[AnswerRun] = []
    for question in [*answerable, *unanswerable]:
        result = await evaluate_question(
            qa=qa,
            index=index,
            question=question,
            top_k=args.top_k,
            method=args.method,
        )
        runs.append(result)
        flag = "✓" if result.cited_correctly or not question.answerable else "✗"
        print(
            f"  {flag} {result.id} ({result.total_ms:.0f} ms, "
            f"{len(result.citations)} atıf)"
        )

    summary = summarize(runs)
    print()
    print_summary(summary, runs)

    return {
        "benchmark": "e2e",
        "version": 1,
        "generated_at": utc_now(),
        "mode": mode,
        "embedder": embedder.model,
        "qa_model": qa.model,
        "method": args.method,
        "top_k": args.top_k,
        "chunk_size": args.chunk_size,
        "chunk_overlap": args.chunk_overlap,
        "chunk_count": index.chunk_count,
        "index_seconds": round(index_seconds, 4),
        "documents": corpus_summary(pages),
        "page_count": len(pages),
        "questions": {
            "answerable": len(answerable),
            "unanswerable": len(unanswerable),
        },
        "peak_ram_mb": round(peak_ram_mb(), 1),
        "summary": summary,
        "runs": [asdict(run_item) for run_item in runs],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Deterministik sahte embedding + kural tabanlı QA (varsayılan)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Gerçek bge-m3 + qwen2.5 modellerini kullan (--mock ile kullanılamaz)",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_TOP_K,
        help=f"Bağlama alınacak parça sayısı (varsayılan {DEFAULT_TOP_K})",
    )
    parser.add_argument(
        "--method",
        choices=METHODS,
        default=DEFAULT_METHOD,
        help=f"Getirim yöntemi (varsayılan {DEFAULT_METHOD})",
    )
    parser.add_argument(
        "--chunk-size", type=int, default=900, help="Parça boyutu (varsayılan 900)"
    )
    parser.add_argument(
        "--chunk-overlap", type=int, default=180, help="Parça örtüşmesi (varsayılan 180)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Her gruptan en fazla N soru (0 = tümü; hızlı duman testi için)",
    )
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT, help="JSON çıktı yolu"
    )
    args = parser.parse_args(argv)

    if args.live and args.mock:
        parser.error("--mock ve --live birlikte kullanılamaz")
    if args.top_k < 1:
        parser.error("--top-k en az 1 olmalı")
    if args.limit < 0:
        parser.error("--limit negatif olamaz")
    if args.chunk_size < 100 or not 0 <= args.chunk_overlap < args.chunk_size:
        parser.error("Parçalama ayarları geçersiz (boyut ≥ 100, 0 ≤ örtüşme < boyut)")

    try:
        payload = asyncio.run(run(args))
    except (AppError, ValueError) as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 2

    target = write_json(args.output, payload)
    print(f"\nJSON: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
