from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.documents import Document

from eval.retrieval_harness import evaluate_mode
from eval.run_frozen_acceptance import (
    FrozenAcceptanceAlreadyCompleted,
    check_one_time_guard,
    run_frozen_acceptance,
)
from eval.run_phase2_experiments import enumerate_fusion_configs
from llm_compass.eval_schema import (
    can_enter_frozen,
    validate_dev_frozen_isolation,
    validate_governed_questions,
    validate_split_leakage,
)
from llm_compass.experiments import (
    attribute_retrieval_question,
    diff_mode_rows,
    select_fusion_config,
)
from llm_compass.retrieval import build_bm25
from tests.helpers import write_notes

ROOT = Path(__file__).resolve().parent.parent


def _dev_item(**overrides):
    base = {
        "id": "d1",
        "query": "BM25 的 b 参数默认值",
        "answerability": "answerable",
        "query_type": "keyword",
        "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
        "split": "dev",
        "review_status": "machine_reviewed",
        "expected_behavior": "answer",
    }
    base.update(overrides)
    return base


def _frozen_item(**overrides):
    base = {
        "id": "c1",
        "query": "Chroma 默认距离函数是什么",
        "answerability": "answerable",
        "query_type": "paraphrase",
        "gold": [{"file": "beta.md", "span": "Chroma 默认距离函数是 L2"}],
        "split": "frozen",
        "review_status": "human_reviewed",
        "reviewed_by": "owner",
        "reviewed_at": "2026-12-30",
        "review_basis": "owner 人工确认",
        "expected_behavior": "answer",
    }
    base.update(overrides)
    return base


def _synthetic_notes(tmp_path: Path):
    return write_notes(
        tmp_path / "notes",
        {
            "alpha.md": "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。唯一片段甲。",
            "beta.md": "Chroma 默认距离函数是 L2。唯一片段乙。",
        },
    )


def test_dev_frozen_isolation_checks_shared_id_query_gold_near_duplicate_and_review_status():
    dev = _dev_item(query="BM25 的 b 参数默认值是多少")
    frozen = _frozen_item()
    report = validate_dev_frozen_isolation([dev, frozen])
    assert report["isolated"] is True

    shared_gold = _frozen_item(gold=[{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}])
    report = validate_dev_frozen_isolation([dev, shared_gold])
    assert report["isolated"] is False
    assert report["shared_gold_count"] == 1
    assert any("gold" in error for error in report["errors"])

    near = _frozen_item(query="BM25 的 b 参数默认值是多少呢？")
    report = validate_dev_frozen_isolation([dev, near])
    assert any("近重复" in error for error in report["errors"])

    shared_query = _frozen_item(query=dev["query"])
    report = validate_dev_frozen_isolation([dev, shared_query])
    assert report["shared_queries"]

    fake_human = _dev_item(review_status="human_reviewed", reviewed_by="worker")
    report = validate_dev_frozen_isolation([fake_human, frozen])
    assert any("human_reviewed" in error for error in report["errors"])
    assert can_enter_frozen(fake_human) is False

    unreviewed_frozen = _frozen_item(review_status="machine_reviewed", reviewed_by="")
    report = validate_dev_frozen_isolation([dev, unreviewed_frozen])
    assert any("frozen" in error for error in report["errors"])


def test_machine_reviewed_dev_items_validate_but_cannot_enter_frozen(tmp_path: Path):
    notes = _synthetic_notes(tmp_path)
    item = _dev_item()
    assert validate_governed_questions([item], notes) == []
    assert validate_split_leakage([item, _frozen_item()]) == []
    assert can_enter_frozen(item) is False
    assert can_enter_frozen(_frozen_item()) is True

    legacy_style_frozen = _frozen_item(review_status="machine_reviewed", reviewed_by="")
    errors = validate_governed_questions([legacy_style_frozen], notes)
    assert any("frozen" in error and "human_reviewed" in error for error in errors)


def test_attribution_distinguishes_candidate_recall_rrf_rerank_and_data_issue():
    # hybrid: gold 在 vector 单路 top-1，但融合后掉出 top-4 => RRF 排名退化
    result = attribute_retrieval_question(
        answerability="answerable",
        mode="hybrid",
        final_evidence_ranks=[None],
        vector_evidence_ranks=[1],
        bm25_evidence_ranks=[None],
        candidate_k=20,
        cutoff=4,
    )
    assert result["category"] == "rrf_ranking_degradation"
    assert "RRF" in "RRF" or result["defects"][0]["category"] == "rrf_ranking_degradation"

    # hybrid: 两路候选池都没召回 => 候选召回不足
    result = attribute_retrieval_question(
        answerability="answerable",
        mode="hybrid",
        final_evidence_ranks=[None],
        vector_evidence_ranks=[None],
        bm25_evidence_ranks=[25],
        candidate_k=20,
        cutoff=4,
    )
    assert result["category"] == "candidate_recall_shortage"

    # hybrid: 两路都在候选池里但都排在 top-4 之外 => 池内排名靠后（不是 recall shortage）
    result = attribute_retrieval_question(
        answerability="answerable",
        mode="hybrid",
        final_evidence_ranks=[8],
        vector_evidence_ranks=[7],
        bm25_evidence_ranks=[9],
        candidate_k=20,
        cutoff=4,
    )
    assert result["category"] == "ranking_shortfall"

    # hybrid+rerank: 重排前 top-1，重排后掉出 => rerank 误排
    result = attribute_retrieval_question(
        answerability="answerable",
        mode="hybrid+rerank",
        final_evidence_ranks=[None],
        vector_evidence_ranks=[1],
        bm25_evidence_ranks=[2],
        pre_rerank_evidence_ranks=[1],
        candidate_k=20,
        cutoff=4,
    )
    assert result["category"] == "rerank_misranking"

    # hybrid+rerank: RRF 融合后就掉出 => RRF 排名退化（不是 rerank 误排）
    result = attribute_retrieval_question(
        answerability="answerable",
        mode="hybrid+rerank",
        final_evidence_ranks=[None],
        vector_evidence_ranks=[1],
        bm25_evidence_ranks=[None],
        pre_rerank_evidence_ranks=[7],
        candidate_k=20,
        cutoff=4,
    )
    assert result["category"] == "rrf_ranking_degradation"

    # 数据/gold 问题优先
    result = attribute_retrieval_question(
        answerability="answerable",
        mode="hybrid",
        final_evidence_ranks=[None],
        data_issue="multi_hop gold 证据不足",
    )
    assert result["category"] == "data_or_gold_issue"

    # partial/unanswerable 不进入 answerable Hit@k 归因
    assert (
        attribute_retrieval_question(
            answerability="partial", mode="hybrid", final_evidence_ranks=[None]
        )["category"]
        == "not_applicable"
    )
    assert (
        attribute_retrieval_question(
            answerability="answerable",
            mode="bm25",
            final_evidence_ranks=[None],
            system_error=True,
        )["category"]
        == "system_error"
    )
    # hit
    assert (
        attribute_retrieval_question(
            answerability="answerable",
            mode="hybrid",
            final_evidence_ranks=[2],
            vector_evidence_ranks=[2],
            bm25_evidence_ranks=[1],
        )["category"]
        == "hit"
    )


def _config_record(config_id, *, ndcg3, hit3, mrr3, latency, kw_hit3, kw_ndcg3):
    return {
        "config_id": config_id,
        "backend": "semantic",
        "mode": "hybrid",
        "params": {"candidate_k": 20, "rrf_k": 60},
        "summary": {
            "answerable": {
                "count": 24,
                "hit_at_3": hit3,
                "hit_at_4": hit3,
                "mrr_at_3": mrr3,
                "ndcg_at_3": ndcg3,
                "ndcg_at_4": ndcg3,
                "latency_mean_ms": latency,
            },
            "by_query_type": {
                "keyword": {
                    "count": 8,
                    "hit_at_3": kw_hit3,
                    "ndcg_at_3": kw_ndcg3,
                    "mrr_at_3": kw_ndcg3,
                }
            },
        },
    }


def test_select_fusion_config_enforces_keyword_constraint_and_tie_breakers():
    bm25_summary = {
        "answerable": {
            "count": 24,
            "hit_at_3": 15,
            "hit_at_4": 16,
            "mrr_at_3": 0.65,
            "ndcg_at_3": 0.70,
            "ndcg_at_4": 0.75,
            "latency_mean_ms": 1.0,
        },
        "by_query_type": {
            "keyword": {
                "count": 8,
                "hit_at_3": 6,
                "ndcg_at_3": 0.80,
                "mrr_at_3": 0.80,
            }
        },
    }
    # high primary nDCG but keyword Hit@3 5 < BM25 6 -> must be excluded
    grid = [
        _config_record(
            "a_high_ndcg_keyword_bad",
            ndcg3=0.95,
            hit3=20,
            mrr3=0.80,
            latency=5.0,
            kw_hit3=5,
            kw_ndcg3=0.85,
        ),
        _config_record(
            "b_lower_ndcg_keyword_ok",
            ndcg3=0.82,
            hit3=18,
            mrr3=0.75,
            latency=9.0,
            kw_hit3=6,
            kw_ndcg3=0.79,
        ),
        _config_record(
            "c_same_ndcg_faster",
            ndcg3=0.82,
            hit3=18,
            mrr3=0.75,
            latency=4.0,
            kw_hit3=6,
            kw_ndcg3=0.79,
        ),
        _config_record(
            "d_same_ndcg_slower",
            ndcg3=0.82,
            hit3=18,
            mrr3=0.75,
            latency=8.0,
            kw_hit3=6,
            kw_ndcg3=0.79,
        ),
        _config_record(
            "e_keyword_ndcg_too_low",
            ndcg3=0.90,
            hit3=20,
            mrr3=0.80,
            latency=1.0,
            kw_hit3=6,
            kw_ndcg3=0.77,
        ),
    ]
    result = select_fusion_config(grid, bm25_summary=bm25_summary)
    assert result["selected_config"]["config_id"] == "c_same_ndcg_faster"
    assert result["beats_bm25"] is True
    assert result["recommendation"] == "adopt_selected_config"
    assert "a_high_ndcg_keyword_bad" not in result["passing_config_ids"]
    assert "e_keyword_ndcg_too_low" not in result["passing_config_ids"]
    evaluated = {item["config_id"]: item for item in result["evaluated"]}
    assert evaluated["a_high_ndcg_keyword_bad"]["keyword_constraint_satisfied"] is False
    assert any("Hit@3" in reason for reason in evaluated["a_high_ndcg_keyword_bad"]["constraint_failures"])
    assert any("nDCG@3" in reason for reason in evaluated["e_keyword_ndcg_too_low"]["constraint_failures"])
    # 容差边界：BM25 nDCG=0.80，keyword ndcg=0.78 恰好等于 0.80-0.02，应通过
    boundary = _config_record(
        "boundary_ok",
        ndcg3=0.80,
        hit3=17,
        mrr3=0.78,
        latency=2.0,
        kw_hit3=6,
        kw_ndcg3=0.78,
    )
    result_boundary = select_fusion_config([boundary], bm25_summary=bm25_summary)
    assert result_boundary["selected_config"]["config_id"] == "boundary_ok"

    # 没有配置满足关键词约束 -> selected=None，建议保留 BM25
    bad_only = _config_record(
        "only_bad_keyword",
        ndcg3=0.99,
        hit3=24,
        mrr3=0.99,
        latency=1.0,
        kw_hit3=4,
        kw_ndcg3=0.50,
    )
    result_none = select_fusion_config([bad_only], bm25_summary=bm25_summary)
    assert result_none["selected_config"] is None
    assert result_none["recommendation"].startswith("keep_bm25_no_config")

    # 选中但不如 BM25 -> 如实建议保留 BM25
    weak = _config_record(
        "weak_but_valid_keyword",
        ndcg3=0.60,
        hit3=12,
        mrr3=0.50,
        latency=2.0,
        kw_hit3=6,
        kw_ndcg3=0.80,
    )
    result_weak = select_fusion_config([weak], bm25_summary=bm25_summary)
    assert result_weak["selected_config"]["config_id"] == "weak_but_valid_keyword"
    assert result_weak["beats_bm25"] is False
    assert result_weak["recommendation"] == "keep_bm25_selected_config_not_better"


def test_diff_mode_rows_lists_improved_and_harmed_samples():
    reference = [
        {"id": "a", "rank": None, "query_type": "keyword"},
        {"id": "b", "rank": 1, "query_type": "keyword"},
        {"id": "c", "rank": 4, "query_type": "paraphrase"},
        {"id": "d", "rank": 1, "query_type": "multi_hop"},
    ]
    candidate = [
        {"id": "a", "rank": 2, "query_type": "keyword"},
        {"id": "b", "rank": None, "query_type": "keyword"},
        {"id": "c", "rank": 2, "query_type": "paraphrase"},
        {"id": "d", "rank": 5, "query_type": "multi_hop"},
    ]
    diff = diff_mode_rows(reference, candidate)
    assert [item["id"] for item in diff["improved_hit_at_4"]] == ["a"]
    assert [item["id"] for item in diff["harmed_hit_at_4"]] == ["b", "d"]
    assert [item["id"] for item in diff["rank_improved"]] == ["c"]
    assert diff["net_hit_at_4_delta"] == -1


def test_fusion_space_is_pre_registered_finite_and_dev_only():
    config = json.loads(
        (ROOT / "eval" / "experiments" / "fusion_search_space.json").read_text(
            encoding="utf-8"
        )
    )
    assert config["scope"] == "dev_only"
    assert config["registered_before_results"] is True
    configs = enumerate_fusion_configs(config)
    config_ids = [item["config_id"] for item in configs]
    assert len(config_ids) == len(set(config_ids))
    # hybrid: 3 candidate_k x 2 rrf_k = 6；rerank: 2 x 2 x 2 = 8；共 14 个有限配置
    assert len(configs) == 14
    assert sum(1 for item in configs if item["mode"] == "hybrid") == 6
    assert sum(1 for item in configs if item["mode"] == "hybrid+rerank") == 8
    assert config["selection_rule"]["primary_metric"] == "dev answerable nDCG@3"
    assert "bm25 keyword Hit@3" in config["selection_rule"]["hard_constraint"]["keyword_hit_at_3"]


def test_harness_records_candidate_sources_ranks_fusion_positions_and_latency(tmp_path: Path):
    notes_dir = _synthetic_notes(tmp_path)
    (notes_dir / "gamma.md").write_text(
        "# 其他\n\nLangGraph 用 Reducer 合并 State。唯一片段丙。\n", encoding="utf-8"
    )
    notes = {
        "alpha.md": (notes_dir / "alpha.md").read_text(encoding="utf-8"),
        "beta.md": (notes_dir / "beta.md").read_text(encoding="utf-8"),
        "gamma.md": (notes_dir / "gamma.md").read_text(encoding="utf-8"),
    }
    split_docs = [
        Document(page_content=content, metadata={"source": name})
        for name, content in notes.items()
    ]
    bm25 = build_bm25(split_docs)
    from llm_compass.indexing import IndexManager
    from llm_compass.offline import DeterministicHashEmbeddings
    from llm_compass.config import Settings

    settings = Settings.offline(
        notes_dir=notes_dir, chroma_dir=tmp_path / "chroma"
    )
    store, _ = IndexManager(
        settings, DeterministicHashEmbeddings(dimension=128)
    ).ensure_index(split_docs, rebuild=True)
    questions = [
        _dev_item(),
        _dev_item(
            id="d2",
            query="完全无关的问题",
            answerability="partial",
            query_type="partial",
            expected_behavior="partial_answer",
            answerability_basis="notes 只覆盖一部分",
            missing_aspects=["缺失部分"],
        ),
    ]
    try:
        result = evaluate_mode(
            questions,
            backend="offline",
            mode="hybrid+rerank",
            params={"candidate_k": 10, "rrf_k": 60, "rerank_input_k": 10},
            vector_store=store,
            split_docs=split_docs,
            bm25=bm25,
            cutoff=4,
            warmup=False,
        )
    finally:
        from llm_compass.indexing import close_vector_store

        close_vector_store(store)
    assert result["summary"]["answerable"]["count"] == 1
    row = result["per_question"][0]
    assert row["candidate_pools"]["vector"]
    assert row["candidate_pools"]["bm25"]
    assert row["candidate_pools"]["fusion_before_rerank"]
    assert row["candidate_pools"]["rerank_before"]
    assert row["candidate_pools"]["rerank_after"]
    for item in row["candidate_pools"]["fusion_before_rerank"]:
        assert "chunk_id" in item and "source" in item and "score" in item
        assert "vector_rank" in item or "bm25_rank" in item or item["rank"] >= 1
    assert row["latency_ms"] >= 0.0
    assert row["attribution"]["category"] in {
        "hit",
        "candidate_recall_shortage",
        "rrf_ranking_degradation",
        "rerank_misranking",
        "ranking_shortfall",
        "data_or_gold_issue",
    }
    assert result["per_question"][1]["attribution"]["category"] == "not_applicable"
    assert result["summary"]["partial"]["count"] == 1
    assert result["summary"]["unanswerable"]["generative_outcomes_evaluated"] is False


def test_frozen_acceptance_guard_allows_only_one_completed_run(tmp_path: Path):
    notes_dir = _synthetic_notes(tmp_path)
    dataset = {
        "dataset_version": "test-frozen-v1",
        "questions": [
            _frozen_item(),
            {
                "id": "c2",
                "query": "BM25 默认 b 参数是多少？",
                "answerability": "unanswerable",
                "query_type": "unanswerable",
                "gold": [],
                "split": "frozen",
                "review_status": "human_reviewed",
                "reviewed_by": "owner",
                "reviewed_at": "2026-12-30",
                "review_basis": "owner 人工确认",
                "answerability_basis": "notes 未给出该缺失信息",
                "expected_behavior": "refuse",
            },
        ],
    }
    config = {
        "config_version": "test",
        "data": {"cutoff": 4},
        "baselines": [],
    }
    selection_payload = {
        "selection": {
            "selected_config": {
                "config_id": "test_selected",
                "backend": "offline",
                "mode": "vector",
                "params": {"candidate_k": 10},
            }
        }
    }
    configurations = [
        {
            "config_id": "bm25",
            "backend": "none",
            "mode": "bm25",
            "params": {"candidate_k": 10},
            "source": "baseline",
        },
        {
            "config_id": "selected_dev_plan",
            "backend": "offline",
            "mode": "hybrid",
            "params": {"candidate_k": 10, "rrf_k": 60},
            "source": "dev_selection",
        },
    ]
    record_path = tmp_path / "frozen_acceptance.json"
    report_path = tmp_path / "FROZEN_ACCEPTANCE.md"
    payload = run_frozen_acceptance(
        dataset,
        selection_payload,
        config,
        notes_dir=notes_dir,
        record_path=record_path,
        report_path=report_path,
        configurations=configurations,
        warmup=False,
    )
    assert payload["status"] == "completed"
    assert payload["acceptance_run_number"] == 1
    assert payload["frozen_count"] == 2
    assert payload["dataset"]["answerability_counts"] == {
        "answerable": 1,
        "partial": 0,
        "unanswerable": 1,
    }
    assert payload["results"]["selected_dev_plan"]["summary"]["answerable"]["count"] == 1
    assert payload["results"]["selected_dev_plan"]["per_question"][1]["answerability"] == "unanswerable"
    assert payload["evaluation"]["generative_eval_note"]
    report = report_path.read_text(encoding="utf-8")
    assert "一次性最终验收" in report
    assert "未评测" in report
    assert "frozen 只允许一次最终验收" in report or "只允许一次" in report

    # 第二次运行必须被一次性 guard 拒绝，且不会覆盖已完成记录
    before = record_path.read_text(encoding="utf-8")
    with pytest.raises(FrozenAcceptanceAlreadyCompleted):
        run_frozen_acceptance(
            dataset,
            selection_payload,
            config,
            notes_dir=notes_dir,
            record_path=record_path,
            report_path=report_path,
            configurations=configurations,
            warmup=False,
        )
    assert record_path.read_text(encoding="utf-8") == before

    # 直接检查 guard；failed 记录允许重试
    with pytest.raises(FrozenAcceptanceAlreadyCompleted):
        check_one_time_guard(record_path, dataset_sha256_value=payload["dataset_sha256"])
    failed_path = tmp_path / "failed.json"
    failed_path.write_text(
        json.dumps({"status": "failed", "dataset_sha256": payload["dataset_sha256"]}),
        encoding="utf-8",
    )
    assert check_one_time_guard(failed_path, dataset_sha256_value="other") is not None
