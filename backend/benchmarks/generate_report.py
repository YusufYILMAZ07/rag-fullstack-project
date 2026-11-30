"""Adım 4/4 — benchmark JSON'larından Markdown raporu ve LaTeX tabloları üretir.

Girdi dosyaları ``benchmarks/benchmark_retrieval.py`` ve
``benchmarks/benchmark_e2e.py`` tarafından yazılır. Çıktılar:

* ``docs/benchmark_report.md`` — tez metnine taşınabilir Türkçe rapor
* ``docs/benchmark_tables.tex`` — ``booktabs`` tabloları (LaTeX)
* ``docs/charts/*.png`` — ``--charts`` verilirse karşılaştırma grafikleri
  (``matplotlib`` kurulu değilse uyarı verilir, rapor üretimi sürer)

Kullanım::

    cd backend
    .venv/bin/python -m benchmarks.benchmark_retrieval --mock
    .venv/bin/python -m benchmarks.benchmark_e2e --mock
    .venv/bin/python -m benchmarks.generate_report            # rapor + LaTeX
    .venv/bin/python -m benchmarks.generate_report --charts   # + PNG grafikler
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .common import METHODS, method_label

RESULTS_DIR = Path(__file__).resolve().parent / "results"
REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = REPO_ROOT / "docs"
DEFAULT_RETRIEVAL = RESULTS_DIR / "retrieval.json"
DEFAULT_E2E = RESULTS_DIR / "e2e.json"
DEFAULT_MARKDOWN = DOCS_DIR / "benchmark_report.md"
DEFAULT_LATEX = DOCS_DIR / "benchmark_tables.tex"
DEFAULT_CHARTS_DIR = DOCS_DIR / "charts"


def load_results(path: Path | str, *, label: str) -> dict[str, Any] | None:
    """JSON sonucunu okur; dosya yoksa ``None`` döndürür (isteğe bağlı girdi)."""
    target = Path(path)
    if not target.is_file():
        print(f"UYARI: {label} sonucu bulunamadı: {target}", file=sys.stderr)
        return None
    payload = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{target}: JSON nesnesi bekleniyordu")
    return payload


def pct(value: float | int | None) -> str:
    """0–1 aralığındaki oranı yüzde metnine çevirir (tanımsız → ``—``)."""
    if value is None:
        return "—"
    return f"{float(value) * 100:.1f}%"


def num(value: float | int | None, digits: int = 1) -> str:
    """Gecikme/bellek değerini sabit ondalıkla biçimler."""
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def latex_pct(value: float | int | None) -> str:
    text = pct(value)
    return text.replace("%", r"\%")


def _mode_text(mode: str | None) -> str:
    if mode == "live":
        return "canlı (bge-m3 + qwen2.5)"
    return "mock (deterministik hash embedding + kural tabanlı QA)"


def _best_cell(retrieval: dict[str, Any]) -> tuple[int, str, float]:
    """Tüm yapılandırma/yöntemler içinde en yüksek R@5'u bulur."""
    best = (-1, "", -1.0)
    for config_index, config in enumerate(retrieval.get("configs") or []):
        for method in METHODS:
            metrics = (config.get("methods") or {}).get(method) or {}
            score = float(metrics.get("recall_at_5") or 0.0)
            if score > best[2]:
                best = (config_index, method, score)
    return best


def _e2e_rows(e2e: dict[str, Any]) -> list[tuple[str, str]]:
    """Uçtan uca metrikleri (etiket, biçimlenmiş değer) çiftleri olarak döndürür."""
    summary = e2e.get("summary") or {}
    return [
        ("Atıf doğruluğu", pct(summary.get("citation_accuracy"))),
        ("Atıf kesinliği", pct(summary.get("citation_precision"))),
        ("Atıf geri çağırma", pct(summary.get("citation_recall"))),
        ("Anahtar kelime kapsamı", pct(summary.get("keyword_coverage"))),
        ("Yanlış ret oranı", pct(summary.get("false_refusal_rate"))),
        ("Reddetme doğruluğu (yanıtsız)", pct(summary.get("refusal_accuracy"))),
        ("Uydurma oranı (1 - reddetme)", pct(summary.get("hallucination_rate"))),
        (
            "İlk token (ort./med.)",
            f"{num(summary.get('avg_first_token_ms'))} / "
            f"{num(summary.get('median_first_token_ms'))} ms",
        ),
        (
            "Toplam yanıt (ort./med.)",
            f"{num(summary.get('avg_total_ms'))} / "
            f"{num(summary.get('median_total_ms'))} ms",
        ),
        ("Getirim gecikmesi (ort.)", f"{num(summary.get('avg_retrieval_ms'))} ms"),
    ]


def render_markdown(
    retrieval: dict[str, Any], e2e: dict[str, Any] | None
) -> str:
    """Benchmark JSON'larından Türkçe Markdown raporu üretir."""
    best_index, best_method, best_score = _best_cell(retrieval)
    mode = retrieval.get("mode") or "mock"
    questions = retrieval.get("questions") or {}
    lines: list[str] = [
        "# Adım 4 — RAG benchmark raporu",
        "",
        "> Bu dosya `backend/benchmarks/generate_report.py` tarafından üretilir; "
        "elle düzenlemeyin.",
        "",
        f"- Üretim zamanı: **{retrieval.get('generated_at', '—')}**",
        f"- Mod: **{_mode_text(retrieval.get('mode'))}**",
        f"- Embedding modeli: `{retrieval.get('embedder', '—')}`",
        f"- Değerlendirme: top-k = {retrieval.get('top_k')} | "
        f"{questions.get('answerable', 0)} yanıtlanabilir + "
        f"{questions.get('unanswerable', 0)} yanıtsız soru",
        "",
        "## 1. Veri kümesi",
        "",
        "| Belge | Sayfa |",
        "|---|---:|",
    ]
    for document in retrieval.get("documents") or []:
        lines.append(f"| {document['file_name']} | {document['page_count']} |")
    lines.extend(
        [
            "",
            f"Toplam **{retrieval.get('page_count', 0)} sayfa**, 3 sentetik Türkçe "
            "akademik PDF (kalkülüs, lineer cebir, olasılık). Altın sayfa etiketleri "
            "elle yazılmış 25 soruluk kümeyle (`qa_ground_truth.json`) eşleşir; "
            "20 soru yanıtlanabilir, 5 soru bağlam dışıdır ve reddetme ölçümünde "
            "kullanılır.",
            "",
            "## 2. Yöntem",
            "",
            "- **Parçalama:** üretimdeki `build_chunks` (sayfa farkındalıklı, cümle "
            "sınırlarına saygılı) üç farklı boyut/örtüşme ayarıyla çalıştırılır.",
            "- **Getirim:** yalnızca vektör (kosinüs), yalnızca BM25 ve hibrit "
            "RRF (`k=60`) aynı parçalar ve aynı altın sayfalar üzerinde karşılaştırılır.",
            "- **Metrikler:** Recall@k (sayfa düzeyi), MRR, nDCG@5 ve sorgu başına "
            "getirim gecikmesi. Gecikme, sorgu embedding'i + aramayı içerir; indeks "
            "kurma süresi ayrı verilir.",
            "",
            "## 3. Getirim sonuçları",
            "",
            "| Parçalama | Yöntem | R@1 | R@3 | R@5 | MRR | nDCG@5 | Ort. ms |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    configs = retrieval.get("configs") or []
    for config_index, config in enumerate(configs):
        label = f"{config.get('chunk_size')}/{config.get('chunk_overlap')}"
        for method in METHODS:
            metrics = (config.get("methods") or {}).get(method) or {}
            marker = (
                " ★" if config_index == best_index and method == best_method else ""
            )
            lines.append(
                f"| {label} | {method_label(method, mode)}{marker} | "
                f"{num(metrics.get('recall_at_1'), 3)} | "
                f"{num(metrics.get('recall_at_3'), 3)} | "
                f"{num(metrics.get('recall_at_5'), 3)} | "
                f"{num(metrics.get('mrr'), 3)} | "
                f"{num(metrics.get('ndcg_at_5'), 3)} | "
                f"{num(metrics.get('avg_latency_ms'), 2)} |"
            )

    best_label = "—"
    if 0 <= best_index < len(configs):
        best_config = configs[best_index]
        best_label = (
            f"{best_config.get('chunk_size')}/{best_config.get('chunk_overlap')}, "
            f"{best_config.get('chunk_count')} parça"
        )
    lines.extend(
        [
            "",
            f"★ En yüksek Recall@5: **{method_label(best_method, mode)}** "
            f"= {num(best_score, 3)} (parçalama {best_label}).",
            "",
            "Parça sayıları: "
            + ", ".join(
                f"{config.get('chunk_size')}/{config.get('chunk_overlap')} → "
                f"{config.get('chunk_count')} parça"
                for config in configs
            )
            + ".",
            "",
        ]
    )

    if e2e:
        lines.extend(
            [
                "## 4. Uçtan uca yanıt ve atıf",
                "",
                f"- Getirim yöntemi: `{e2e.get('method')}` | top-k = {e2e.get('top_k')} | "
                f"parçalama {e2e.get('chunk_size')}/{e2e.get('chunk_overlap')}",
                f"- QA modeli: `{e2e.get('qa_model')}` | mod: "
                f"**{_mode_text(e2e.get('mode'))}**",
                "",
                "| Metrik | Değer |",
                "|---|---:|",
            ]
        )
        for label, value in _e2e_rows(e2e):
            lines.append(f"| {label} | {value} |")
        summary = e2e.get("summary") or {}
        lines.extend(
            [
                "",
                f"Soru sayısı: {summary.get('answerable', 0)} yanıtlanabilir + "
                f"{summary.get('unanswerable', 0)} yanıtsız. Atıf doğruluğu, yanıtı "
                "en az bir **doğru** sayfa atfı içeren soruların oranıdır; uydurma "
                "oranı, yanıtsız sorularda reddetme cümlesinin üretilmediği durumların "
                "oranıdır.",
                "",
            ]
        )
        misses = [
            run
            for run in e2e.get("runs") or []
            if run.get("answerable") and not run.get("cited_correctly")
        ][:10]
        if misses:
            lines.extend(
                [
                    "### Atıfı ıskalayan sorular",
                    "",
                    "| Soru | Verilen atıf | Altın sayfa |",
                    "|---|---|---|",
                ]
            )
            for run in misses:
                cited = (
                    ", ".join(
                        f"{name} s.{page}"
                        for name, page in run.get("citations") or []
                    )
                    or "atıf yok"
                )
                gold = (
                    ", ".join(
                        f"{name} s.{page}" for name, page in run.get("gold") or []
                    )
                    or "—"
                )
                lines.append(f"| {run.get('id')} | {cited} | {gold} |")
            lines.append("")
    else:
        lines.extend(
            [
                "## 4. Uçtan uca yanıt ve atıf",
                "",
                "Uçtan uca sonuç bulunamadı. Üretmek için:",
                "",
                "```bash",
                ".venv/bin/python -m benchmarks.benchmark_e2e --mock",
                "```",
                "",
            ]
        )

    lines.extend(
        [
            "## 5. Kaynak tüketimi",
            "",
            "| Ölçüm | Değer |",
            "|---|---:|",
            f"| Getirim süreci tepe RSS | {num(retrieval.get('peak_ram_mb'))} MB |",
        ]
    )
    for config in configs:
        lines.append(
            f"| İndeks kurma ({config.get('chunk_size')}/"
            f"{config.get('chunk_overlap')}) | "
            f"{num(config.get('index_seconds'), 3)} sn |"
        )
    if e2e:
        lines.append(
            f"| Uçtan uca süreç tepe RSS | {num(e2e.get('peak_ram_mb'))} MB |"
        )
    lines.extend(
        [
            "",
            "## 6. Sınırlar",
            "",
            "- **Mock modu** anlamsal bir model değildir: deterministik hash tabanlı "
            "embedding yalnızca ölçüm hattının uçtan uca çalıştığını doğrular. "
            "Tablodaki mutlak değerler `bge-m3` performansı olarak yorumlanmamalıdır; "
            "karşılaştırma, aynı koşullarda üç yöntemin göreli davranışını gösterir.",
            "- Korpus 15 sayfa ve 25 soru ile küçüktür; sonuçlar istatistiksel olarak "
            "genellenemez. Gerçek ders PDF'leriyle `--live` modu hedeflenir.",
            "- Gecikmeler bu makinenin (Codespaces/Linux) CPU'sunda ölçülür; 8 GB M1 "
            "Air'deki gerçek gecikmeler için aynı komutlar `--live` ile tekrarlanmalıdır.",
            "- Uydurma ölçümü yalnızca sabit reddetme cümlesini arar; modelin yanlış "
            "ama kendinden emin yanıtları ayrıca incelenmelidir.",
            "",
            "## 7. Yeniden üretme",
            "",
            "```bash",
            "cd backend",
            ".venv/bin/python -m benchmarks.dataset.generate_sample_pdfs   # PDF'ler",
            ".venv/bin/python -m benchmarks.benchmark_retrieval --mock",
            ".venv/bin/python -m benchmarks.benchmark_e2e --mock",
            ".venv/bin/python -m benchmarks.generate_report",
            ".venv/bin/python -m benchmarks.generate_report --charts  # PNG grafikler",
            "",
            "# Gerçek modeller (Ollama: bge-m3 + qwen2.5:3b):",
            ".venv/bin/python -m benchmarks.benchmark_retrieval --live",
            ".venv/bin/python -m benchmarks.benchmark_e2e --live --limit 10",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _latex_escape(text: str) -> str:
    """LaTeX özel karakterlerini kaçırır (tablo hücreleri için)."""
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "_": r"\_",
        "#": r"\#",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text


def render_latex(
    retrieval: dict[str, Any], e2e: dict[str, Any] | None
) -> str:
    """``booktabs`` ile derlenebilir iki LaTeX tablosu üretir."""
    best_index, best_method, _ = _best_cell(retrieval)
    mode = retrieval.get("mode") or "mock"
    configs = retrieval.get("configs") or []
    lines: list[str] = [
        "% Otomatik üretildi: backend/benchmarks/generate_report.py",
        "% Gerekli paket: \\usepackage{booktabs}",
        "% Mod: " + _latex_escape(_mode_text(retrieval.get("mode"))),
        "",
        "\\begin{table}[htbp]",
        "  \\centering",
        "  \\caption{Getirim yöntemlerinin karşılaştırması — "
        f"{_latex_escape(_mode_text(retrieval.get('mode')))}}}",
        "  \\label{tab:retrieval}",
        "  \\begin{tabular}{llrrrrrr}",
        "    \\toprule",
        "    Parçalama & Yöntem & R@1 & R@3 & R@5 & MRR & nDCG@5 & "
        "Ort. (ms) \\\\",
        "    \\midrule",
    ]
    for config_index, config in enumerate(configs):
        label = f"{config.get('chunk_size')}/{config.get('chunk_overlap')}"
        for method in METHODS:
            metrics = (config.get("methods") or {}).get(method) or {}
            name = _latex_escape(method_label(method, mode))
            if config_index == best_index and method == best_method:
                name = f"\\textbf{{{name}}}"
            lines.append(
                f"    {label} & {name} & "
                f"{num(metrics.get('recall_at_1'), 3)} & "
                f"{num(metrics.get('recall_at_3'), 3)} & "
                f"{num(metrics.get('recall_at_5'), 3)} & "
                f"{num(metrics.get('mrr'), 3)} & "
                f"{num(metrics.get('ndcg_at_5'), 3)} & "
                f"{num(metrics.get('avg_latency_ms'), 2)} \\\\"
            )
    lines.extend(
        [
            "    \\bottomrule",
            "  \\end{tabular}",
            "\\end{table}",
            "",
        ]
    )

    if e2e:
        lines.extend(
            [
                "\\begin{table}[htbp]",
                "  \\centering",
                "  \\caption{Uçtan uca yanıt ve atıf metrikleri — "
                f"{_latex_escape(_mode_text(e2e.get('mode')))}}}",
                "  \\label{tab:e2e}",
                "  \\begin{tabular}{lr}",
                "    \\toprule",
                "    Metrik & Değer \\\\",
                "    \\midrule",
            ]
        )
        for label, value in _e2e_rows(e2e):
            escaped_value = _latex_escape(value)
            lines.append(
                f"    {_latex_escape(label)} & {escaped_value} \\\\"
            )
        summary = e2e.get("summary") or {}
        lines.extend(
            [
                "    \\midrule",
                f"    Soru (yanıtlanabilir/yanıtsız) & "
                f"{summary.get('answerable', 0)} / "
                f"{summary.get('unanswerable', 0)} \\\\",
                f"    Tepe RSS & {num(e2e.get('peak_ram_mb'))} MB \\\\",
                "    \\bottomrule",
                "  \\end{tabular}",
                "\\end{table}",
                "",
            ]
        )
    else:
        lines.append("% Uçtan uca sonuç bulunamadı (benchmark_e2e.py çalıştırılmadı).")
        lines.append("")
    return "\n".join(lines)


def _matplotlib_pyplot() -> Any | None:
    """``matplotlib`` varsa (Agg arka ucuyla) pyplot modülünü döndürür."""
    try:
        import matplotlib
    except ImportError:
        return None

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def _grouped_bars(
    axis: Any,
    configs: Sequence[dict[str, Any]],
    mode: str,
    *,
    value_of: Any,
) -> None:
    """Yöntem × parçalama ayarı için gruplanmış çubuk çizer."""
    width = 0.8 / max(len(METHODS), 1)
    for index, method in enumerate(METHODS):
        values = [value_of(config, method) for config in configs]
        positions = [position + index * width for position in range(len(configs))]
        axis.bar(positions, values, width=width, label=method_label(method, mode))
    axis.set_xticks(
        [
            position + width * (len(METHODS) - 1) / 2
            for position in range(len(configs))
        ]
    )
    axis.set_xticklabels(
        [f"{config.get('chunk_size')}/{config.get('chunk_overlap')}" for config in configs]
    )


def render_charts(
    retrieval: dict[str, Any],
    e2e: dict[str, Any] | None,
    out_dir: Path | str = DEFAULT_CHARTS_DIR,
) -> list[Path]:
    """Getirim ve uçtan uca metrikleri PNG grafiklere çevirir.

    ``matplotlib`` kurulu değilse yalnızca uyarı yazıp boş liste döndürür;
    Markdown/LaTeX üretimi bundan etkilenmez.
    """
    plt = _matplotlib_pyplot()
    if plt is None:
        print(
            "UYARI: matplotlib kurulu değil; --charts atlandı "
            "(kurulum: .venv/bin/pip install matplotlib).",
            file=sys.stderr,
        )
        return []

    configs = retrieval.get("configs") or []
    if not configs:
        print("UYARI: Grafik için getirim yapılandırması yok.", file=sys.stderr)
        return []

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    mode = retrieval.get("mode") or "mock"
    charts: list[Path] = []

    def metric_of(config: dict[str, Any], method: str, key: str) -> float:
        metrics = (config.get("methods") or {}).get(method) or {}
        return float(metrics.get(key) or 0.0)

    figure, axes = plt.subplots(1, 3, figsize=(13, 4.4))
    for axis, (key, title) in zip(
        axes,
        (("recall_at_5", "Recall@5"), ("mrr", "MRR"), ("ndcg_at_5", "nDCG@5")),
        strict=False,
    ):
        _grouped_bars(
            axis,
            configs,
            mode,
            value_of=lambda config, method, k=key: metric_of(config, method, k),
        )
        axis.set_title(title)
        axis.set_ylim(0.0, 1.0)
    axes[0].set_ylabel("skor")
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="lower center", ncol=len(METHODS))
    figure.suptitle(f"Getirim metrikleri — {_mode_text(mode)}")
    figure.tight_layout(rect=(0.0, 0.07, 1.0, 0.94))
    metrics_chart = target_dir / "retrieval_metrics.png"
    figure.savefig(metrics_chart, dpi=150)
    plt.close(figure)
    charts.append(metrics_chart)

    figure, axis = plt.subplots(figsize=(8, 4.4))
    _grouped_bars(
        axis,
        configs,
        mode,
        value_of=lambda config, method: metric_of(config, method, "avg_latency_ms"),
    )
    axis.set_ylabel("ortalama gecikme (ms)")
    axis.set_title(f"Getirim gecikmesi — {_mode_text(mode)}")
    axis.legend()
    figure.tight_layout()
    latency_chart = target_dir / "retrieval_latency.png"
    figure.savefig(latency_chart, dpi=150)
    plt.close(figure)
    charts.append(latency_chart)

    if e2e:
        summary = e2e.get("summary") or {}
        rows = [
            ("citation_accuracy", "Atıf doğruluğu"),
            ("citation_precision", "Atıf kesinliği"),
            ("citation_recall", "Atıf geri çağırma"),
            ("keyword_coverage", "Anahtar kelime"),
            ("refusal_accuracy", "Reddetme"),
            ("hallucination_rate", "Uydurma"),
        ]
        values = [float(summary.get(key) or 0.0) for key, _ in rows]
        figure, axis = plt.subplots(figsize=(9, 4.4))
        axis.bar([label for _, label in rows], values, color="#4c72b0")
        for position, value in enumerate(values):
            axis.text(
                position,
                value + 0.02,
                f"{value * 100:.0f}%",
                ha="center",
                fontsize=8,
            )
        axis.set_ylim(0.0, 1.1)
        axis.set_ylabel("oran")
        axis.set_title(f"Uçtan uca yanıt/atıf kalitesi — {_mode_text(e2e.get('mode'))}")
        figure.tight_layout()
        quality_chart = target_dir / "e2e_quality.png"
        figure.savefig(quality_chart, dpi=150)
        plt.close(figure)
        charts.append(quality_chart)

    return charts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--retrieval", type=Path, default=DEFAULT_RETRIEVAL, help="Getirim JSON'u"
    )
    parser.add_argument(
        "--e2e", type=Path, default=DEFAULT_E2E, help="Uçtan uca JSON'u (isteğe bağlı)"
    )
    parser.add_argument(
        "--markdown", type=Path, default=DEFAULT_MARKDOWN, help="Markdown çıktısı"
    )
    parser.add_argument(
        "--latex", type=Path, default=DEFAULT_LATEX, help="LaTeX tablo çıktısı"
    )
    parser.add_argument(
        "--charts",
        action="store_true",
        help="matplotlib kuruluysa PNG karşılaştırma grafikleri üret (yoksa uyarır)",
    )
    parser.add_argument(
        "--charts-dir",
        type=Path,
        default=DEFAULT_CHARTS_DIR,
        help="Grafik çıktı klasörü (varsayılan: docs/charts)",
    )
    args = parser.parse_args(argv)

    retrieval = load_results(args.retrieval, label="getirim")
    if retrieval is None or not retrieval.get("configs"):
        print(
            "HATA: Getirim sonucu bulunamadı veya boş. Önce "
            "`python -m benchmarks.benchmark_retrieval --mock` çalıştırın.",
            file=sys.stderr,
        )
        return 2
    e2e = load_results(args.e2e, label="uçtan uca")

    for path, text, label in (
        (args.markdown, render_markdown(retrieval, e2e), "Markdown"),
        (args.latex, render_latex(retrieval, e2e), "LaTeX"),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        print(f"{label}: {path}")
    if args.charts:
        for chart in render_charts(retrieval, e2e, args.charts_dir):
            print(f"Grafik: {chart}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
