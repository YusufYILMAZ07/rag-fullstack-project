"""Adım 4/4 — akademik RAG benchmark paketi.

Bu paket tamamen yerelde çalışır:

* ``dataset/generate_sample_pdfs.py`` — Türkçe karakterli 3 sentetik ders PDF'i
* ``benchmark_retrieval.py`` — vektör / BM25 / hibrit RRF karşılaştırması
* ``benchmark_e2e.py`` — uçtan uca yanıt, atıf ve kaynak ölçümü
* ``generate_report.py`` — Markdown + LaTeX tabloları

``--mock`` modu deterministik sahte embedding/LLM kullanır (CI, internet ve
Ollama olmadan); ``--live`` modu gerçek ``bge-m3`` + ``qwen2.5`` modellerini
Ollama üzerinden çağırır.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "1.0.0"
