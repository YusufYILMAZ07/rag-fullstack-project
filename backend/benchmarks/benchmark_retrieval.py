"""Adım 4/4 — getirim benchmark'ı: vektör / BM25 / hibrit RRF.

Üç yöntem de **aynı** parçalar, aynı altın sayfalar ve aynı ``top_k`` ile
değerlendirilir. Gecikme, sorgu embedding'i + arama süresini içerir; indeks
kurma süresi ayrı raporlanır.

Kullanım::

    cd backend
    .venv/bin/python -m benchmarks.benchmark_retrieval --mock
    .venv/bin/python -m benchmarks.benchmark_retrieval --live --top-k 5

``--mock`` deterministik hash tabanlı embedding kullanır (Ollama/internet
gerekmez, CI için); ``--live`` gerçek ``bge-m3`` modelini çağırır.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError

from .common import (
    CHUNK_CONFIGS,
    DEFAULT_TOP_K,
    METHODS,
    CorpusIndex,
    PageRecord,
    Question,
    build_eval_chunks,
    corpus_summary,
    evaluate_rankings,
    load_ground_truth,
    load_pdf_pages,
    make_embedder,
    method_label,
    peak_ram_mb,
    ranked_pairs,
    render_table,
    utc_now,
    write_json,
)

RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_OUTPUT = RESULTS_DIR / "retrieval.json"


def default_chunk_configs() -> str:
    """:mod:`argparse` varsayılanı olarak ``300:60,500:100,900:180`` döndürür."""
    return ",".join(f"{size}:{overlap}" for size, overlap in CHUNK_CONFIGS)


def parse_chunk_configs(raw: str) -> list[tuple[int, int]]:
    """``"300:60,900/180"`` metnini doğrulanmış ``(boyut, örtüşme)`` listesine çevirir.

    Ayırıcı olarak ``:`` veya ``/`` kabul edilir; böylece raporlardaki ``300/60``
    gösterimi doğrudan komut satırına yazılabilir.
    """
    configs: list[tuple[int, int]] = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        size_raw, separator, overlap_raw = item.replace("/", ":").partition(":")
        if not separator:
            raise ValueError(
                f"Parçalama ayarı 'boyut:örtüşme' veya 'boyut/örtüşme' olmalı: {item!r}"
            )
        size, overlap = int(size_raw), int(overlap_raw)
        if size < 100:
            raise ValueError(f"Parça boyutu en az 100 olmalı: {size}")
        if overlap < 0 or overlap >= size:
            raise ValueError(f"Örtüşme 0 ≤ x < {size} olmalı: {overlap}")
        if (size, overlap) not in configs:
            configs.append((size, overlap))
    if not configs:
        raise ValueError("En az bir parçalama ayarı gerekli")
    return configs


async def evaluate_config(
    pages: Sequence[PageRecord],
    questions: Sequence[Question],
    *,
    chunk_size: int,
    chunk_overlap: int,
    top_k: int,
    embedder: Any,
) -> dict[str, Any]:
    """Bir parçalama ayarı için üç yöntemi değerlendirip JSON'a hazır sözlük döndürür."""
    chunks = build_eval_chunks(
        pages, chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    if not chunks:
        raise ValueError(f"{chunk_size}/{chunk_overlap}: parça üretilemedi")

    index, build_seconds = await CorpusIndex.build(chunks, embedder=embedder)
    methods: dict[str, dict[str, Any]] = {}
    per_question: dict[str, list[dict[str, Any]]] = {}

    for method in METHODS:
        rankings: list[tuple[list[tuple[str, int]], Any, float]] = []
        details: list[dict[str, Any]] = []
        for question in questions:
            hits, latency_ms = await index.search(
                method, question.question, top_k=top_k
            )
            pairs = ranked_pairs(hits)
            rankings.append((pairs, question.gold, latency_ms))
            details.append(
                {
                    "id": question.id,
                    "question": question.question,
                    "gold": [asdict(page) for page in question.gold],
                    "latency_ms": round(latency_ms, 3),
                    "ranked": [
                        {
                            "file_name": file_name,
                            "page": page,
                            "score": round(hit.score, 4),
                        }
                        for hit, (file_name, page) in zip(hits, pairs, strict=True)
                    ],
                }
            )
        methods[method] = asdict(evaluate_rankings(rankings))
        per_question[method] = details

    return {
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
        "chunk_count": index.chunk_count,
        "index_seconds": round(build_seconds, 4),
        "methods": methods,
        "per_question": per_question,
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    """Benchmark'ı yürütür ve rapor JSON'unu döndürür."""
    settings = Settings(ocr_enabled=False)
    pages = load_pdf_pages()
    all_questions = load_ground_truth()
    questions = [question for question in all_questions if question.answerable]
    if not questions:
        raise ValueError("Altın kümede yanıtlanabilir soru yok")

    embedder = make_embedder(mock=not args.live, settings=settings)
    configs = parse_chunk_configs(args.chunk_configs)
    mode = "live" if args.live else "mock"

    print(
        f"Korpus: {len(corpus_summary(pages))} PDF, {len(pages)} sayfa | "
        f"soru: {len(questions)} yanıtlanabilir, "
        f"{len(all_questions) - len(questions)} yanıtsız | "
        f"embedding: {embedder.model} | mod: {mode}"
    )

    results: list[dict[str, Any]] = []
    for chunk_size, chunk_overlap in configs:
        result = await evaluate_config(
            pages,
            questions,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            top_k=args.top_k,
            embedder=embedder,
        )
        results.append(result)

        print(
            f"\nParçalama {chunk_size}/{chunk_overlap} — "
            f"{result['chunk_count']} parça, indeks {result['index_seconds']:.3f} sn"
        )
        rows = []
        for method in METHODS:
            metrics = result["methods"][method]
            rows.append(
                [
                    method_label(method, mode),
                    f"{metrics['recall_at_1']:.3f}",
                    f"{metrics['recall_at_3']:.3f}",
                    f"{metrics['recall_at_5']:.3f}",
                    f"{metrics['mrr']:.3f}",
                    f"{metrics['ndcg_at_5']:.3f}",
                    f"{metrics['avg_latency_ms']:.2f}",
                ]
            )
        print(
            render_table(
                ["Yöntem", "R@1", "R@3", "R@5", "MRR", "nDCG@5", "Ort. ms"], rows
            )
        )

    best = max(
        results,
        key=lambda item: max(
            metrics["recall_at_5"] for metrics in item["methods"].values()
        ),
    )
    best_method = max(
        METHODS, key=lambda method: best["methods"][method]["recall_at_5"]
    )
    print(
        f"\nEn iyi Recall@5: {method_label(best_method, mode)} "
        f"({best['methods'][best_method]['recall_at_5']:.3f}) — "
        f"parçalama {best['chunk_size']}/{best['chunk_overlap']}"
    )

    return {
        "benchmark": "retrieval",
        "version": 1,
        "generated_at": utc_now(),
        "mode": mode,
        "embedder": embedder.model,
        "top_k": args.top_k,
        "k_values": [1, 3, 5],
        "documents": corpus_summary(pages),
        "page_count": len(pages),
        "questions": {
            "answerable": len(questions),
            "unanswerable": len(all_questions) - len(questions),
            "total": len(all_questions),
        },
        "peak_ram_mb": round(peak_ram_mb(), 1),
        "configs": results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Deterministik sahte embedding kullan (varsayılan; Ollama gerekmez)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Gerçek Ollama embedding modelini kullan (--mock ile birlikte kullanılamaz)",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_TOP_K,
        help=f"Değerlendirilecek ilk sonuç sayısı (varsayılan {DEFAULT_TOP_K})",
    )
    parser.add_argument(
        "--chunk-configs",
        default=default_chunk_configs(),
        help=(
            "Virgülle ayrılmış parçalama ayarları; 'boyut:örtüşme' veya "
            f"'boyut/örtüşme' (varsayılan {default_chunk_configs()})"
        ),
    )
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT, help="JSON çıktı yolu"
    )
    args = parser.parse_args(argv)

    if args.live and args.mock:
        parser.error("--mock ve --live birlikte kullanılamaz")
    if args.top_k < 1:
        parser.error("--top-k en az 1 olmalı")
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
