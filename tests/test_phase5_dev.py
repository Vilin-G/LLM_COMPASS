from __future__ import annotations

import json
from pathlib import Path

from llm_compass.eval_schema import (
    dataset_sha256,
    load_governed_dataset,
    validate_governed_questions,
    validate_necessary_facts,
    validate_split_leakage,
)

ROOT = Path(__file__).resolve().parent.parent
PHASE5_DATASET = ROOT / "eval" / "questions_phase5_dev.json"
GOVERNED_DATASET = ROOT / "eval" / "questions_governed.json"
SEARCH_SPACE = ROOT / "eval" / "experiments" / "phase5_gate_search_space.json"
OFFLINE_RESULTS = ROOT / "eval" / "results" / "phase5_gate_offline_simulation.json"


def _load_phase5() -> dict:
    return load_governed_dataset(PHASE5_DATASET)


def test_phase5_dev_dataset_governance():
    dataset = _load_phase5()
    assert dataset["dataset_version"] == "phase5-dev-v1"
    items = dataset["questions"]
    assert len(items) == 30
    counts: dict[str, int] = {}
    for item in items:
        counts[str(item["answerability"])] = counts.get(str(item["answerability"]), 0) + 1
    assert counts == {"answerable": 12, "partial": 10, "unanswerable": 8}

    # 全部 machine_reviewed / split=dev，不得冒充人工审核。
    for item in items:
        assert item["split"] == "dev"
        assert item["review_status"] == "machine_reviewed"
        assert not item.get("reviewed_by")
        assert item.get("review_scope") == "phase5_dev_worker_generated"

    errors = validate_governed_questions(items, ROOT / "notes")
    assert errors == []
    fact_errors = validate_necessary_facts(items, ROOT / "notes")
    assert fact_errors == []


def test_phase5_dev_isolated_from_governed_baselines():
    phase5 = _load_phase5()["questions"]
    governed = load_governed_dataset(GOVERNED_DATASET)["questions"]
    # 基线不被 phase5 触碰：legacy 60 / dev 32 / frozen 32 计数与状态保持。
    by_split: dict[str, list[dict]] = {}
    for item in governed:
        by_split.setdefault(str(item["split"]), []).append(item)
    assert len(by_split["legacy"]) == 60
    assert len(by_split["dev"]) == 32
    assert len(by_split["frozen"]) == 32
    assert all(q["review_status"] == "human_reviewed" for q in by_split["frozen"])
    assert {str(q["id"]) for q in by_split["frozen"]} == {f"c{i:02d}" for i in range(1, 33)}

    combined = list(governed) + list(phase5)
    assert validate_split_leakage(combined) == []
    # 显式 gold 隔离（与 validate_split_leakage 同口径，单独断言防回归）。
    governed_gold = {
        (str(g["file"]), str(g["span"]))
        for q in governed
        for g in q.get("gold", [])
    }
    phase5_gold = {
        (str(g["file"]), str(g["span"]))
        for q in phase5
        for g in q.get("gold", [])
    }
    assert governed_gold.isdisjoint(phase5_gold)
    assert {str(q["id"]) for q in phase5}.isdisjoint({str(q["id"]) for q in governed})


def test_phase5_gate_search_space_preregistered_candidates():
    space = json.loads(SEARCH_SPACE.read_text(encoding="utf-8"))
    assert space["registered_before_run"] is True
    candidate_ids = [str(c["id"]) for c in space["candidates"]]
    assert candidate_ids == [
        "legacy",
        "threshold_0.4",
        "threshold_0.5",
        "threshold_0.6",
        "gap_aware",
    ]
    assert space["dataset"]["dataset_version"] == "phase5-dev-v1"
    assert "不得" in space["real_model"]["independent_acceptance"] or "not_run" in space[
        "real_model"
    ]["independent_acceptance"]


def test_phase5_offline_simulation_selection_and_metrics():
    payload = json.loads(OFFLINE_RESULTS.read_text(encoding="utf-8"))
    assert payload["status"] == "completed"
    assert payload["kind"] == "offline_rule_simulation_retrieval_ground_truth"
    assert payload["selection"]["selected"] == "gap_aware"

    summaries = payload["candidate_summaries"]
    gap = summaries["gap_aware"]
    assert gap["decisive_missing_answered_count"] == 0
    assert gap["unanswerable_violation_count"] == 0
    assert gap["retrieval_expected_accuracy"] == 1.0
    # 固定阈值/二元基线在本次离线分布下的已知损失（预登记规则的对照记录）：
    # 0.5 漏掉 p22 类低覆盖但决定性事实有据的部分回答；0.6 与 legacy 大面积过度拒答。
    assert summaries["threshold_0.5"]["retrieval_expected_accuracy"] < 1.0
    assert summaries["threshold_0.6"]["retrieval_expected_accuracy"] < 1.0
    assert summaries["legacy"]["partial_label"]["partial"] == 0
    for cand_id, summary in summaries.items():
        assert summary["answerable_label"]["no_rule_caused_false_refusal"] == 0, cand_id
        assert summary["unanswerable_violation_count"] == 0, cand_id


def test_phase5_real_smoke_results_recorded():
    smoke_path = ROOT / "eval" / "results" / "phase5_dev_smoke_real_eval.json"
    payload = json.loads(smoke_path.read_text(encoding="utf-8"))
    assert payload["status"] == "completed"
    assert payload["dataset"]["version"] == "phase5-dev-v1"
    assert payload["provider_config"]["evidence_gate_mode"] == "gap_aware"
    assert payload["provider_config"]["api_key_source"] == "process_environment"
    summary = payload["summary"]
    assert summary["system_errors"]["count"] == 0
    # 真实冒烟 5 题：answered 2 / appropriate_partial 1 / correct_refusal 1 / false_refusal 1。
    counts = summary["behavior_counts"]
    assert counts.get("answered") == 2
    assert counts.get("appropriate_partial") == 1
    assert counts.get("correct_refusal") == 1
    assert counts.get("false_refusal") == 1
    rows = {row["id"]: row for row in payload["rows"]}
    # p13 门判定与标注一致且 judge 认 appropriate_partial。
    assert rows["p13"]["grade"] == "partial"
    assert rows["p13"]["evidence_gate"]["evidence_coverage"] == 0.5
    assert rows["p13"]["judge"]["partial_handling"] == "appropriate_partial"
    # p01 误拒归因检索：三条证据均未命中 gold，门判定与证据相符。
    assert rows["p01"]["grade"] == "no"
    assert all(
        not entry["gold_evidence_indices"] for entry in rows["p01"]["retrieved_evidence"]
    )
    # 不泄露密钥形态。
    text = smoke_path.read_text(encoding="utf-8")
    assert "DASHSCOPE_API_KEY=" not in text


def test_phase5_p13_fix_smoke_template_fallback_not_passed_as_appropriate():
    """验收修正复验（dev 单题 p13）：两次泄露被拦截，模板降级诚实计数。"""

    fix_path = ROOT / "eval" / "results" / "phase5_p13_fix_smoke.json"
    payload = json.loads(fix_path.read_text(encoding="utf-8"))
    assert payload["status"] == "completed"
    assert [row["id"] for row in payload["rows"]] == ["p13"]
    row = payload["rows"][0]
    assert row["behavior"] == "partial_template_fallback"
    generation = row["evidence_gate"]["partial_generation"]
    assert generation["mode"] == "template_fallback"
    assert generation["attempts"] == 2
    assert any(
        v.startswith("gap_sentence_contains_number")
        for v in generation["violations"]
    )
    # 模板答案：无依据数值不得出现；judge 对模板的忠实度为 supported。
    assert "1.5" not in row["answer"]
    assert row["judge"]["faithfulness"] == "supported"
    summary = payload["summary"]
    assert summary["partial"]["partial_template_fallback"] == 1
    assert summary["partial"]["appropriate_partial"] == 0
    assert summary["system_errors"]["count"] == 0
    assert summary["usage_and_latency"]["chat"]["total_tokens"] > 0


def test_phase5_review_checklist_exists_with_line_refs():
    review = ROOT / "eval" / "audit" / "PHASE5_DEV_REVIEW.md"
    text = review.read_text(encoding="utf-8")
    assert "非 owner 人工审核" in text
    assert "machine_reviewed" in text
    for qid in ("p01", "p13", "p23", "p30"):
        assert qid in text
    # 逐事实证据须带回原文行号供抽检。
    assert ".md:" in text


def test_governed_dataset_sha_unchanged_by_phase5():
    """phase5 新集是独立文件；既有治理题集 sha 不应被本阶段改变。"""

    governed = load_governed_dataset(GOVERNED_DATASET)
    sha = dataset_sha256(governed["questions"])
    # 与 eval/audit/FREEZE_RECORD.md 记录的 dataset_sha256 全量核对。
    freeze_record = (ROOT / "eval" / "audit" / "FREEZE_RECORD.md").read_text(encoding="utf-8")
    assert sha in freeze_record
