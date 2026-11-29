"""Hibrit getirim füzyonu testleri (saf RRF matematiği)."""

from __future__ import annotations

from app.rag.retriever import reciprocal_rank_fusion


def test_rrf_rewards_items_in_both_lists() -> None:
    scores = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a"]], k=60)

    assert scores["a"] > scores["c"]
    assert scores["b"] > scores["c"]
    assert scores["a"] == scores["b"]  # simetrik sıralar


def test_rrf_empty_input() -> None:
    assert reciprocal_rank_fusion([], k=60) == {}


def test_rrf_absent_item_gets_no_score() -> None:
    scores = reciprocal_rank_fusion([["a"], ["b"]], k=60)
    assert set(scores) == {"a", "b"}
