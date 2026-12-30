from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from eval.run_eval import (
    ALL_MODES,
    check_legacy_materials,
    render_report,
    run_evaluation,
)
from llm_compass.evaluation import (
    load_questions,
    percentile,
    rank_in,
    rank_metrics,
    summarize_rows,
    validate_questions,
)
from tests.helpers import make_test_settings, write_notes

ROOT = Path(__file__).resolve().parent.parent


def test_repo_questions_are_sixty_and_all_gold_spans_verified():
    questions = load_questions(ROOT / "eval" / "questions.json")
    assert len(questions) == 60
    assert [item["id"] for item in questions] == [f"q{i:02d}" for i in range(1, 61)]
    counts = Counter(item["type"] for item in questions)
    assert counts == {"keyword": 28, "semantic": 19, "both": 13}
    assert validate_questions(questions, ROOT / "notes") == []


def test_validate_questions_detects_bad_or_duplicate_gold_spans(tmp_path: Path):
    notes = write_notes(
        tmp_path / "notes",
        {
            "one.md": "BM25 的 b 参数默认值是 0.75。唯一短语甲。",
            "two.md": "另一个文件也包含唯一短语乙。",
        },
    )
    questions = [
        {
            "id": "x1",
            "question": "q",
            "gold_file": "one.md",
            "gold_span": "不存在的短语",
            "type": "keyword",
        },
        {
            "id": "x2",
            "question": "q",
            "gold_file": "one.md",
            "gold_span": "唯一短语乙",
            "type": "semantic",
        },
        {
            "id": "x3",
            "question": "q",
            "gold_file": "one.md",
            "gold_span": "BM25 的 b 参数默认值是 0.75",
            "type": "bad-type",
        },
        {
            "id": "x4",
            "question": "q",
            "gold_file": "one.md",
            "gold_span": "BM25 的 b 参数默认值是 0.75",
            "type": "keyword",
        },
        {
            "id": "x4",
            "question": "q",
            "gold_file": "one.md",
            "gold_span": "BM25 的 b 参数默认值是 0.75",
            "type": "keyword",
        },
    ]
    errors = validate_questions(questions, notes)
    joined = "\n".join(errors)
    assert "x1" in joined and "不在" in joined
    assert "x2" in joined and "唯一短语乙" in joined
    assert "x3" in joined and "不合法" in joined
    assert "x4" in joined and "重复" in joined


def test_load_questions_rejects_bad_schema(tmp_path: Path):
    bad_type = tmp_path / "bad_type.json"
    bad_type.write_text(
        json.dumps(
            [
                {
                    "id": "q1",
                    "question": "q",
                    "gold_file": "a.md",
                    "gold_span": "x",
                    "type": "unknown",
                }
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_questions(bad_type)

    missing = tmp_path / "missing.json"
    missing.write_text(json.dumps([{"id": "q1"}]), encoding="utf-8")
    with pytest.raises(ValueError):
        load_questions(missing)

    not_list = tmp_path / "not_list.json"
    not_list.write_text(json.dumps({"id": "q1"}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_questions(not_list)


def test_rank_metrics_hit3_hit4_mrr_ndcg():
    first = rank_metrics(1, cutoff=4)
    assert first == {
        "hit_at_3": 1,
        "hit_at_4": 1,
        "reciprocal_rank": 1.0,
        "ndcg": 1.0,
    }
    second = rank_metrics(2, cutoff=4)
    assert second["hit_at_3"] == 1
    assert second["hit_at_4"] == 1
    assert second["reciprocal_rank"] == pytest.approx(0.5)
    assert second["ndcg"] == pytest.approx(1 / 1.584962500721156)
    fourth = rank_metrics(4, cutoff=4)
    assert fourth["hit_at_3"] == 0
    assert fourth["hit_at_4"] == 1
    assert fourth["reciprocal_rank"] == 0.25
    assert fourth["ndcg"] == pytest.approx(1 / 2.321928094887362)
    assert rank_metrics(None, cutoff=4) == {
        "hit_at_3": 0,
        "hit_at_4": 0,
        "reciprocal_rank": 0.0,
        "ndcg": 0.0,
    }
    assert rank_metrics(5, cutoff=4)["reciprocal_rank"] == 0.0


def test_percentile_and_summarize_rows():
    assert percentile([], 95) == 0.0
    assert percentile([5.0], 95) == 5.0
    assert percentile([1, 2, 3, 4, 5], 50) == 3.0
    assert percentile([1, 2, 3, 4, 5], 95) == pytest.approx(4.8)
    rows = [
        {"id": "a", "type": "keyword", "rank": 1, "latency_ms": 10.0},
        {"id": "b", "type": "keyword", "rank": 4, "latency_ms": 20.0},
        {"id": "c", "type": "semantic", "rank": None, "latency_ms": 30.0},
        {"id": "d", "type": "both", "rank": 2, "latency_ms": 40.0},
    ]
    summary = summarize_rows(rows, cutoff=4)
    overall = summary["overall"]
    assert overall["count"] == 4
    assert overall["hit_at_3"] == 2
    assert overall["hit_at_3_rate"] == 0.5
    assert overall["hit_at_4"] == 3
    assert overall["hit_at_4_rate"] == 0.75
    assert overall["failed_ids_hit_at_4"] == ["c"]
    assert overall["latency_mean_ms"] == 25.0
    assert overall["latency_p95_ms"] == pytest.approx(38.5)
    assert summary["by_type"]["keyword"]["hit_at_4"] == 2
    assert summary["by_type"]["semantic"]["hit_at_4"] == 0


def test_rank_in_uses_unified_source_and_span_match():
    from langchain_core.documents import Document

    item = {
        "gold_file": "alpha.md",
        "gold_span": "BM25 的 b 参数默认值是 0.75",
    }
    docs = [
        Document(page_content="无关", metadata={"source": "alpha.md"}),
        Document(
            page_content="BM25 的 b 参数默认值是 0.75",
            metadata={"source": "beta.md"},
        ),
        Document(
            page_content="BM25 的 b 参数默认值是 0.75",
            metadata={"source": "alpha.md"},
        ),
    ]
    assert rank_in(docs, item) == 3
    assert rank_in(docs[:2], item) is None


def test_offline_evaluation_is_reproducible_and_report_marks_limits(tmp_path: Path):
    notes = write_notes(
        tmp_path / "notes",
        {
            "bm25.md": "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。",
            "chroma.md": "Chroma 默认距离函数是 L2，HNSW 的 M 参数控制邻居数量。",
            "rrf.md": "RRF 完全不用分数，只用名次，k=60。",
        },
    )
    settings = make_test_settings(tmp_path, notes_dir=notes)
    questions = [
        {
            "id": "t1",
            "question": "BM25 的 b 参数默认值是多少？",
            "gold_file": "bm25.md",
            "gold_span": "BM25 的 b 参数默认值是 0.75",
            "type": "keyword",
        },
        {
            "id": "t2",
            "question": "Chroma 默认用什么距离函数？",
            "gold_file": "chroma.md",
            "gold_span": "Chroma 默认距离函数是 L2",
            "type": "keyword",
        },
        {
            "id": "t3",
            "question": "RRF 的 k 是多少？",
            "gold_file": "rrf.md",
            "gold_span": "RRF 完全不用分数，只用名次",
            "type": "both",
        },
    ]
    first = run_evaluation(
        settings, questions, modes=list(ALL_MODES), k=4, warmup=False
    )
    second = run_evaluation(
        settings, questions, modes=list(ALL_MODES), k=4, warmup=False
    )
    assert first["evaluation"]["backend"] == "offline"
    assert first["evaluation"]["offline_reproducible"] is True
    assert first["evaluation"]["questions_count"] == 3
    assert set(first["results"]) == set(ALL_MODES)
    for mode in ALL_MODES:
        summary = first["results"][mode]["summary"]
        assert summary["count"] == 3
        for key in (
            "hit_at_3",
            "hit_at_4",
            "mrr_at_k",
            "ndcg_at_k",
            "latency_mean_ms",
            "latency_p95_ms",
        ):
            assert key in summary
        assert summary["latency_mean_ms"] >= 0.0
        assert summary["latency_p95_ms"] >= 0.0
        assert first["results"][mode]["per_question"][0]["retrieved"]
        # 固定数据/嵌入/参数时指标应完全一致（延迟允许波动）
        a = first["results"][mode]["summary"]
        b = second["results"][mode]["summary"]
        for key in ("hit_at_3", "hit_at_4", "mrr_at_k", "ndcg_at_k"):
            assert a[key] == b[key]
    first["evaluation"]["modes"] = list(ALL_MODES)
    report = render_report(first)
    assert "Hit@3" in report and "Hit@4" in report and "MRR@4" in report
    assert "延迟均值 ms" in report and "延迟 p95 ms" in report
    assert "可离线复现：是" in report
    assert "未复现" in report
    assert "旧材料口径核对" in report


def test_legacy_material_check_recomputes_archived_rows_without_tampering():
    legacy = check_legacy_materials()
    archived = legacy["archived_results"]
    assert archived["vector_k3"]["recomputed_total_hit"] == 24
    assert archived["vector_k4"]["recomputed_total_hit"] == 25
    assert archived["hybrid_k3"]["recomputed_total_hit"] == 25
    assert archived["hybrid_k4"]["recomputed_total_hit"] == 27
    for entry in archived.values():
        assert entry["internally_consistent"] is True
        assert entry["recomputed_total"] == 30
    assert legacy["claims"]["resume_hit4"]["historical_vector_hit"] == 25
    assert legacy["claims"]["resume_hit4"]["historical_hybrid_hit"] == 27
    assert legacy["claims"]["lecture_hit3"]["historical_vector_hit"] == 24
    assert legacy["claims"]["lecture_hit3"]["historical_hybrid_hit"] == 25
    for claim in legacy["claims"].values():
        assert claim["reproduced_in_current_run"] is False
        assert "未复现" in claim["status"]
    assert "未复现" in legacy["conclusion"]
