"""Adım 4 benchmark paketinin doğrulama testleri.

Kapsam:

* Sentetik korpus + altın küme tutarlılığı (15 sayfa, 25 soru)
* Metrik matematiği (Recall@k, MRR, nDCG@k; aynı sayfanın tekrarı regresyonu)
* Deterministik mock embedding ve üç yöntemli indeks
* ``benchmark_retrieval`` ve ``benchmark_e2e`` CLI'ları (mock mod, uçtan uca)
* ``generate_report`` çıktısı (Markdown + LaTeX, mock etiketi, eksik e2e)
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest


def test_dataset_and_ground_truth_are_consistent() -> None:
    from benchmarks.common import load_ground_truth, load_pdf_pages, normalize

    pages = load_pdf_pages()
    questions = load_ground_truth()

    assert len(pages) == 15
    assert {page.file_name for page in pages} == {
        "Kalkulus.pdf",
        "LineerCebir.pdf",
        "Olasilik.pdf",
    }
    assert len(questions) == 25
    assert sum(1 for question in questions if question.answerable) == 20
    assert len({question.id for question in questions}) == 25

    text_by_page = {(page.file_name, page.page): page.text for page in pages}
    for question in questions:
        if not question.answerable:
            assert question.gold == ()
            continue
        assert question.gold and question.keywords
        for gold in question.gold:
            text = normalize(text_by_page[(gold.file_name, gold.page)])
            for keyword in question.keywords:
                assert normalize(keyword) in text, (question.id, keyword)


def test_metric_math_matches_hand_computation() -> None:
    from benchmarks.common import (
        GoldPage,
        evaluate_rankings,
        ndcg_at_k,
        recall_at_k,
        reciprocal_rank,
    )

    gold = [GoldPage("A.pdf", 1)]
    assert recall_at_k([("A.pdf", 1), ("B.pdf", 2)], gold, 1) == 1.0
    assert recall_at_k([("B.pdf", 2), ("A.pdf", 1)], gold, 1) == 0.0
    assert recall_at_k([("B.pdf", 2), ("A.pdf", 1)], gold, 2) == 1.0
    assert reciprocal_rank([("B.pdf", 2), ("A.pdf", 1)], gold) == pytest.approx(0.5)
    assert reciprocal_rank([("B.pdf", 2)], gold) == 0.0
    assert ndcg_at_k([("A.pdf", 1)], gold, 5) == pytest.approx(1.0)
    assert ndcg_at_k([("B.pdf", 2), ("A.pdf", 1)], gold, 5) == pytest.approx(
        1.0 / math.log2(3)
    )
    # Aynı sayfanın iki parçası nDCG'yi 1'in üstüne çıkarmamalı (regresyon).
    assert ndcg_at_k([("A.pdf", 1), ("A.pdf", 1)], gold, 5) == pytest.approx(1.0)

    multi_gold = [GoldPage("A.pdf", 1), GoldPage("B.pdf", 2)]
    assert recall_at_k([("A.pdf", 1)], multi_gold, 5) == 0.5

    result = evaluate_rankings(
        [
            ([("A.pdf", 1)], gold, 2.0),
            ([("B.pdf", 2)], gold, 4.0),
        ]
    )
    assert result.recall_at_1 == 0.5
    assert result.recall_at_5 == 0.5
    assert result.mrr == 0.5
    assert result.avg_latency_ms == 3.0
    assert result.median_latency_ms == 3.0
    assert result.queries == 2


async def test_mock_embedder_is_deterministic_and_unit_norm() -> None:
    from benchmarks.common import MockEmbedder

    embedder = MockEmbedder(dimension=64)
    first, second = await embedder.embed_documents(["türev limit", "türev limit"])
    assert first == second
    assert len(first) == 64
    assert math.sqrt(sum(value * value for value in first)) == pytest.approx(1.0)

    query = await embedder.embed_query("matris determinant")
    assert query != first


async def test_corpus_index_search_is_deterministic() -> None:
    from benchmarks.common import (
        METHOD_LABELS,
        CorpusIndex,
        MockEmbedder,
        build_eval_chunks,
        load_pdf_pages,
    )

    pages = load_pdf_pages()
    chunks = build_eval_chunks(pages, chunk_size=300, chunk_overlap=60)
    index, build_seconds = await CorpusIndex.build(chunks, embedder=MockEmbedder())

    assert index.chunk_count == len(chunks)
    assert len(chunks) >= len(pages)
    assert build_seconds >= 0.0

    for method in METHOD_LABELS:
        first, latency_ms = await index.search(method, "türev nedir", top_k=3)
        second, _ = await index.search(method, "türev nedir", top_k=3)
        assert len(first) == 3
        assert latency_ms >= 0.0
        assert [hit.chunk.id for hit in first] == [hit.chunk.id for hit in second]

    hybrid, _ = await index.search("hybrid_rrf", "türev nedir", top_k=3)
    assert any(hit.vector_rank and hit.bm25_rank for hit in hybrid)


@pytest.fixture(scope="module")
def retrieval_json(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """İki parçalama ayarıyla getirim CLI'sini mock modda çalıştırır."""
    from benchmarks import benchmark_retrieval

    target = tmp_path_factory.mktemp("bench-retrieval") / "retrieval.json"
    code = benchmark_retrieval.main(
        [
            "--mock",
            "--top-k",
            "5",
            "--chunk-configs",
            "300:60,900:180",
            "--output",
            str(target),
        ]
    )
    assert code == 0
    return target


@pytest.fixture(scope="module")
def e2e_json(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Her gruptan iki soruyla uçtan uca CLI'yi mock modda çalıştırır."""
    from benchmarks import benchmark_e2e

    target = tmp_path_factory.mktemp("bench-e2e") / "e2e.json"
    code = benchmark_e2e.main(
        ["--mock", "--limit", "2", "--top-k", "3", "--output", str(target)]
    )
    assert code == 0
    return target


def test_retrieval_cli_payload(retrieval_json: Path) -> None:
    payload = json.loads(retrieval_json.read_text(encoding="utf-8"))

    assert payload["benchmark"] == "retrieval"
    assert payload["mode"] == "mock"
    assert payload["page_count"] == 15
    assert payload["questions"] == {"answerable": 20, "unanswerable": 5, "total": 25}
    assert [document["file_name"] for document in payload["documents"]] == [
        "Kalkulus.pdf",
        "LineerCebir.pdf",
        "Olasilik.pdf",
    ]
    assert [config["chunk_size"] for config in payload["configs"]] == [300, 900]

    for config in payload["configs"]:
        assert config["chunk_count"] > 0
        assert set(config["methods"]) == {"vector_only", "bm25_only", "hybrid_rrf"}
        for metrics in config["methods"].values():
            for key in ("recall_at_1", "recall_at_3", "recall_at_5", "mrr", "ndcg_at_5"):
                assert 0.0 <= metrics[key] <= 1.0, (key, metrics)
            assert metrics["queries"] == 20
            assert (
                metrics["recall_at_1"]
                <= metrics["recall_at_3"]
                <= metrics["recall_at_5"]
            )


def test_retrieval_cli_validates_chunk_configs(tmp_path: Path) -> None:
    from benchmarks import benchmark_retrieval

    assert benchmark_retrieval.parse_chunk_configs("300:60, 300:60,900:180") == [
        (300, 60),
        (900, 180),
    ]
    assert benchmark_retrieval.parse_chunk_configs("300/60, 900/180") == [
        (300, 60),
        (900, 180),
    ]
    with pytest.raises(ValueError):
        benchmark_retrieval.parse_chunk_configs("900")
    with pytest.raises(ValueError):
        benchmark_retrieval.parse_chunk_configs("100:100")

    code = benchmark_retrieval.main(
        ["--mock", "--chunk-configs", "50:10", "--output", str(tmp_path / "r.json")]
    )
    assert code == 2
    with pytest.raises(SystemExit):
        benchmark_retrieval.main(
            ["--mock", "--live", "--output", str(tmp_path / "both.json")]
        )


def test_e2e_cli_payload(e2e_json: Path) -> None:
    payload = json.loads(e2e_json.read_text(encoding="utf-8"))

    assert payload["benchmark"] == "e2e"
    assert payload["mode"] == "mock"
    assert payload["questions"] == {"answerable": 2, "unanswerable": 2}
    assert len(payload["runs"]) == 4

    summary = payload["summary"]
    assert summary["answerable"] == 2
    assert summary["unanswerable"] == 2
    assert summary["refusal_accuracy"] == 1.0
    assert summary["hallucination_rate"] == 0.0
    assert summary["false_refusal_rate"] == 0.0
    assert 0.0 <= summary["citation_accuracy"] <= 1.0
    assert 0.0 <= summary["keyword_coverage"] <= 1.0
    assert summary["median_first_token_ms"] <= summary["median_total_ms"]

    for run in payload["runs"]:
        assert run["first_token_ms"] <= run["total_ms"] + 1e-6
        if not run["answerable"]:
            assert run["refused"] is True
            assert run["citations"] == []
            continue
        cited = {tuple(item) for item in run["citations"]}
        gold = {tuple(item) for item in run["gold"]}
        assert run["cited_correctly"] is bool(cited & gold)
        assert 0.0 <= run["citation_precision"] <= 1.0
        assert 0.0 <= run["citation_recall"] <= 1.0


async def test_mock_qa_cites_in_domain_and_refuses_out_of_domain() -> None:
    from app.rag.qa import normalize_citation_markers
    from benchmarks.common import (
        CorpusIndex,
        MockEmbedder,
        MockQaBackend,
        build_eval_chunks,
        extract_citation_pages,
        is_refusal,
        load_pdf_pages,
        to_retrieved_chunks,
    )

    pages = load_pdf_pages()
    chunks = build_eval_chunks(pages, chunk_size=900, chunk_overlap=180)
    index, _ = await CorpusIndex.build(chunks, embedder=MockEmbedder())
    qa = MockQaBackend()

    question = "Türevin limit tanımı nedir?"
    hits, _ = await index.search("hybrid_rrf", question, top_k=3)
    raw = await qa.answer(question, hits)
    answer = normalize_citation_markers(raw, to_retrieved_chunks(hits))

    assert not is_refusal(answer)
    assert extract_citation_pages(answer) == [
        (hits[0].chunk.file_name, hits[0].chunk.page_number)
    ]

    refusal = await qa.answer("Fransa'nın başkenti neresidir?", hits)
    assert is_refusal(refusal)


def test_generate_report_outputs_markdown_and_latex(
    retrieval_json: Path, e2e_json: Path, tmp_path: Path
) -> None:
    from benchmarks import generate_report

    markdown_path = tmp_path / "benchmark_report.md"
    latex_path = tmp_path / "benchmark_tables.tex"
    code = generate_report.main(
        [
            "--retrieval",
            str(retrieval_json),
            "--e2e",
            str(e2e_json),
            "--markdown",
            str(markdown_path),
            "--latex",
            str(latex_path),
        ]
    )

    assert code == 0
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "# Adım 4 — RAG benchmark raporu" in markdown
    assert "| 300/60 |" in markdown
    assert "Vektör (mock-hash)" in markdown
    assert "★ En yüksek Recall@5" in markdown
    assert "| Kalkulus.pdf | 6 |" in markdown
    assert "Atıf doğruluğu" in markdown
    assert "Uydurma oranı" in markdown

    latex = latex_path.read_text(encoding="utf-8")
    assert "\\begin{table}[htbp]" in latex
    assert "\\label{tab:retrieval}" in latex
    assert "\\label{tab:e2e}" in latex
    assert "\\toprule" in latex
    assert "\\textbf{" in latex
    assert "\\%" in latex


def test_generate_report_without_e2e(retrieval_json: Path, tmp_path: Path) -> None:
    from benchmarks import generate_report

    markdown_path = tmp_path / "report.md"
    latex_path = tmp_path / "tables.tex"
    code = generate_report.main(
        [
            "--retrieval",
            str(retrieval_json),
            "--e2e",
            str(tmp_path / "missing-e2e.json"),
            "--markdown",
            str(markdown_path),
            "--latex",
            str(latex_path),
        ]
    )

    assert code == 0
    assert "Uçtan uca sonuç bulunamadı" in markdown_path.read_text(encoding="utf-8")
    assert "tab:e2e" not in latex_path.read_text(encoding="utf-8")


def test_generate_report_charts_are_optional(
    retrieval_json: Path, e2e_json: Path, tmp_path: Path
) -> None:
    """`--charts` matplotlib varsa PNG üretir, yoksa raporu yine de yazar."""
    from benchmarks import generate_report

    charts_dir = tmp_path / "charts"
    markdown_path = tmp_path / "report.md"
    code = generate_report.main(
        [
            "--retrieval",
            str(retrieval_json),
            "--e2e",
            str(e2e_json),
            "--markdown",
            str(markdown_path),
            "--latex",
            str(tmp_path / "tables.tex"),
            "--charts",
            "--charts-dir",
            str(charts_dir),
        ]
    )

    assert code == 0
    assert markdown_path.is_file()
    if generate_report._matplotlib_pyplot() is None:
        assert not charts_dir.exists() or not any(charts_dir.iterdir())
    else:
        assert (charts_dir / "retrieval_metrics.png").is_file()
        assert (charts_dir / "retrieval_latency.png").is_file()
        assert (charts_dir / "e2e_quality.png").is_file()


def test_generate_report_requires_retrieval(tmp_path: Path) -> None:
    from benchmarks import generate_report

    code = generate_report.main(
        [
            "--retrieval",
            str(tmp_path / "missing.json"),
            "--markdown",
            str(tmp_path / "report.md"),
            "--latex",
            str(tmp_path / "tables.tex"),
        ]
    )
    assert code == 2
