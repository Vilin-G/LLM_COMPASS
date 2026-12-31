from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from langchain_core.documents import Document

from eval.audit_questions import main as audit_main
from eval.run_governance_eval import ALL_MODES, render_stratified_report, run_governance_evaluation
from llm_compass.audit import (
    build_audit,
    build_review_checklist_json,
    extract_key_entities,
    find_near_duplicate_pairs,
    lexical_metrics,
    overlap_bucket,
)
from llm_compass.eval_schema import (
    LEGACY_TYPE_MIGRATION,
    can_enter_frozen,
    load_governed_dataset,
    pending_human_review,
    project_legacy_questions,
    validate_dev_frozen_isolation,
    validate_governed_questions,
    validate_split_leakage,
)
from llm_compass.evaluation import (
    classify_evaluation_outcome,
    rank_governed_item,
    rank_metrics,
    summarize_governed_rows,
)
from tests.helpers import write_notes

ROOT = Path(__file__).resolve().parent.parent
GOVERNED = ROOT / "eval" / "questions_governed.json"
LEGACY = ROOT / "eval" / "questions.json"
AUDIT_DIR = ROOT / "eval" / "audit"


def _normalize_newlines(data: bytes) -> str:
    """把文本按逻辑行规范化：decode utf-8 后 splitlines + 以 ``\\n`` join。

    规则稳定且与 checkout 的换行配置（仓库无 ``.gitattributes``/``eol``
    配置，blob 为 LF，Windows checkout 可能转为 CRLF）无关：``CRLF``、
    ``LF``、``CR`` 都成为 ``LF``。``splitlines()`` 会丢弃末尾换行，
    故原文末尾有行终止符时补回一个 ``\\n``，保留「末尾有无换行」这一
    逻辑差异；内容、空行与行序的变化仍会改变结果。
    """
    text = data.decode("utf-8")
    normalized = "\n".join(text.splitlines())
    if text.endswith(("\r", "\n")):
        normalized += "\n"
    return normalized


def _legacy_source_sha256(data: bytes) -> str:
    """计算与 governed metadata 中 ``legacy_source_sha256`` 可比的 sha256。

    已核实（commit 37fbcfb）：git blob 中 ``eval/questions.json`` 为 LF，
    而 metadata 存储值等于该文本以 CRLF 渲染的字节 hash（Windows
    ``core.autocrlf=true`` checkout 下恰好与原始字节 hash 一致，Ubuntu
    checkout 为 LF 时不一致——这正是 Actions run 52902620580 的失败）。
    因此先对逻辑文本做换行规范化，再以存储时的 CRLF 形态渲染后 hash；
    只规范化换行、不改任何内容。metadata、题库与
    ``llm_compass.eval_schema.dataset_sha256`` 的 canonical hash 语义均不变。
    """
    stored_form = _normalize_newlines(data).replace("\n", "\r\n")
    return hashlib.sha256(stored_form.encode("utf-8")).hexdigest()


def _question(**overrides):
    base = {
        "id": "t1",
        "query": "BM25 的 b 参数默认值是多少？",
        "answerability": "answerable",
        "query_type": "keyword",
        "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
        "split": "dev",
        "review_status": "review_pending",
        "expected_behavior": "answer",
    }
    base.update(overrides)
    return base


def _notes(tmp_path: Path):
    return write_notes(
        tmp_path / "notes",
        {
            "alpha.md": "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。唯一片段甲。",
            "beta.md": "Chroma 默认距离函数是 L2。唯一片段乙。",
        },
    )


def test_repo_governed_dataset_schema_and_distribution():
    dataset = load_governed_dataset(GOVERNED)
    assert dataset["schema_version"] == "llm-compass-question-set-v3"
    questions = dataset["questions"]
    assert len(questions) == 124
    assert validate_governed_questions(questions, ROOT / "notes") == []
    assert validate_split_leakage(questions) == []

    splits = {}
    statuses = {}
    answerability = {}
    for item in questions:
        splits[item["split"]] = splits.get(item["split"], 0) + 1
        statuses[item["review_status"]] = statuses.get(item["review_status"], 0) + 1
        answerability[item["answerability"]] = answerability.get(item["answerability"], 0) + 1
    assert splits == {"legacy": 60, "dev": 32, "frozen": 32}
    assert statuses == {
        "legacy_unreviewed": 60,
        "human_reviewed": 32,
        "machine_reviewed": 32,
    }
    assert answerability == {"answerable": 100, "partial": 12, "unanswerable": 12}
    candidates = [item for item in questions if item["id"].startswith("c")]
    legacy = [item for item in questions if item["id"].startswith("q")]
    dev_items = [item for item in questions if item["id"].startswith("d")]
    assert len(candidates) == 32
    assert all(item["split"] == "frozen" for item in candidates)
    assert all(item["review_status"] == "human_reviewed" for item in candidates)
    assert all(item.get("reviewed_by") == "Vilin-G" for item in candidates)
    assert all(item.get("reviewed_at") == "2026-12-30" for item in candidates)
    assert all(item.get("review_scope") == "holistic_32_candidates" for item in candidates)
    assert all("整体确认" in item.get("review_basis", "") for item in candidates)
    assert all(item["split"] == "legacy" for item in legacy)
    assert all(item["review_status"] == "legacy_unreviewed" for item in legacy)
    assert not any(item["review_status"] == "human_reviewed" for item in legacy)
    assert len(dev_items) == 32
    assert all(item["split"] == "dev" for item in dev_items)
    assert all(item["review_status"] == "machine_reviewed" for item in dev_items)
    assert all(not item.get("reviewed_by") for item in dev_items)
    assert all(not can_enter_frozen(item) for item in dev_items)
    assert dataset["metadata"]["dev_policy"]["dev_is_human_reviewed"] is False
    dev_iso = validate_dev_frozen_isolation(questions)
    assert dev_iso["isolated"] is True
    assert dev_iso["dev_count"] == 32
    assert dev_iso["frozen_count"] == 32
    assert dev_iso["shared_gold_count"] == 0
    assert dev_iso["dev_review_status_counts"] == {"machine_reviewed": 32}


def test_legacy_60_unchanged_and_governed_projection_matches():
    legacy = json.loads(LEGACY.read_text(encoding="utf-8"))
    dataset = load_governed_dataset(GOVERNED)
    assert len(legacy) == 60
    # 语义投影必须与 legacy 文件完全相同（不是仅换行层面的宽松比较）。
    assert project_legacy_questions(dataset["questions"]) == legacy
    # 存储 hash 以 CRLF 形态记录；对逻辑文本规范化换行后再 hash，
    # 因此 LF/CRLF checkout 都能与未改动的 metadata 比对（见 helper 文档）。
    assert dataset["metadata"]["legacy_source_sha256"] == _legacy_source_sha256(
        LEGACY.read_bytes()
    )
    assert dataset["metadata"]["legacy_source_count"] == 60
    counts = {}
    for item in legacy:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    assert counts == {"keyword": 28, "semantic": 19, "both": 13}
    # legacy 字段迁移只是显式映射，原题 gold 未被改写
    for old, new in zip(legacy, dataset["questions"][:60]):
        assert new["query"] == old["question"]
        assert new["gold"] == [{"file": old["gold_file"], "span": old["gold_span"]}]
        assert new["legacy_type"] == old["type"]
        assert new["query_type"] == LEGACY_TYPE_MIGRATION[old["type"]]
        assert new["split"] == "legacy"
        assert new["review_status"] == "legacy_unreviewed"


def test_legacy_sha256_newline_normalization_equates_crlf_lf_but_not_content_changes():
    # 纯 bytes 回归：不依赖本机 checkout 换行或 core.autocrlf 配置。
    lf = b'{\n  "id": "q1",\n  "question": "BM25?"\n}\n'
    crlf = lf.replace(b"\n", b"\r\n")
    cr = lf.replace(b"\n", b"\r")

    # 原始字节 hash 确实不同，证明等价结论来自显式规范化而非平台配置。
    assert hashlib.sha256(lf).hexdigest() != hashlib.sha256(crlf).hexdigest()
    assert _legacy_source_sha256(lf) == _legacy_source_sha256(crlf) == _legacy_source_sha256(cr)

    # 内容变化（哪怕只改一个字符）必须产生不同 hash，不得放宽一致性。
    changed = lf.replace(b"q1", b"qX")
    assert _legacy_source_sha256(changed) != _legacy_source_sha256(lf)
    # 末尾换行有无仍是逻辑差异。
    assert _legacy_source_sha256(lf.rstrip(b"\n")) != _legacy_source_sha256(lf)


def test_governed_schema_rejects_invalid_answerability_and_review_rules(tmp_path: Path):
    notes = _notes(tmp_path)
    errors = validate_governed_questions([_question()], notes)
    assert errors == []

    # 缺字段/非法枚举
    bad = _question()
    bad.pop("query")
    assert any("缺少字段" in e and "query" in e for e in validate_governed_questions([bad], notes))
    assert any(
        "answerability" in e
        for e in validate_governed_questions([_question(answerability="maybe")], notes)
    )
    assert any(
        "query_type" in e
        for e in validate_governed_questions([_question(query_type="unknown")], notes)
    )

    # unanswerable 不能有 gold，且必须有依据；不能仅靠检索未命中
    assert any(
        "不应有 gold" in e
        for e in validate_governed_questions(
            [
                _question(
                    answerability="unanswerable",
                    query_type="unanswerable",
                    gold=[{"file": "alpha.md", "span": "唯一片段甲"}],
                    answerability_basis="notes 没写",
                    expected_behavior="refuse",
                )
            ],
            notes,
        )
    )
    no_basis = _question(
        answerability="unanswerable",
        query_type="unanswerable",
        gold=[],
        expected_behavior="refuse",
    )
    assert any(
        "answerability_basis" in e
        for e in validate_governed_questions([no_basis], notes)
    )
    # absence_terms 必须真的不在 notes 中
    present_term = _question(
        answerability="unanswerable",
        query_type="unanswerable",
        gold=[],
        answerability_basis="notes 未提及",
        absence_terms=["Chroma"],
        expected_behavior="refuse",
    )
    assert any(
        "absence_terms" in e and "Chroma" in e
        for e in validate_governed_questions([present_term], notes)
    )

    # partial 必须有支持 gold、missing_aspects、basis
    partial = _question(
        answerability="partial",
        query_type="partial",
        expected_behavior="partial_answer",
        answerability_basis="notes 只覆盖部分",
        missing_aspects=["Elasticsearch 配置项"],
    )
    assert validate_governed_questions([partial], notes) == []
    partial_no_missing = dict(partial)
    partial_no_missing.pop("missing_aspects")
    assert any(
        "missing_aspects" in e
        for e in validate_governed_questions([partial_no_missing], notes)
    )

    # multi_hop 至少 2 个不同证据
    multi = _question(
        query_type="multi_hop",
        gold=[{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
    )
    assert any(
        "multi_hop" in e
        for e in validate_governed_questions([multi], notes)
    )

    # frozen / human_reviewed 规则
    frozen_unreviewed = _question(
        split="frozen", review_status="review_pending"
    )
    assert any(
        "frozen" in e and "human_reviewed" in e
        for e in validate_governed_questions([frozen_unreviewed], notes)
    )
    human_no_reviewer = _question(split="frozen", review_status="human_reviewed")
    assert any(
        "reviewed_by" in e
        for e in validate_governed_questions([human_no_reviewer], notes)
    )
    human_ok = _question(
        split="frozen", review_status="human_reviewed", reviewed_by="owner"
    )
    assert validate_governed_questions([human_ok], notes) == []
    assert can_enter_frozen(human_ok) is True
    assert can_enter_frozen(_question()) is False
    assert can_enter_frozen(human_no_reviewer) is False


def test_governed_schema_verifies_gold_original_and_single_chunk(tmp_path: Path):
    notes = _notes(tmp_path)
    missing_span = _question(gold=[{"file": "alpha.md", "span": "不存在的片段"}])
    assert any("不在" in e for e in validate_governed_questions([missing_span], notes))

    wrong_file = _question(gold=[{"file": "beta.md", "span": "BM25 的 b 参数默认值是 0.75"}])
    assert any("不在" in e for e in validate_governed_questions([wrong_file], notes))

    duplicate_span = _question(
        gold=[
            {"file": "alpha.md", "span": "唯一片段甲"},
            {"file": "beta.md", "span": "唯一片段乙"},
        ],
        query_type="multi_hop",
    )
    duplicate_second = _question(
        id="t2",
        gold=[{"file": "beta.md", "span": "唯一片段乙"}],
        query_type="keyword",
    )
    assert any(
        "重复" in e
        for e in validate_governed_questions([duplicate_span, duplicate_second], notes)
    )


def test_split_leakage_detection(tmp_path: Path):
    notes = _notes(tmp_path)
    questions = [
        _question(id="l1", split="legacy", review_status="legacy_unreviewed", legacy_type="keyword"),
        _question(
            id="d1",
            split="dev",
            review_status="review_pending",
            query="Chroma 默认距离函数是什么？",
            gold=[{"file": "beta.md", "span": "唯一片段乙"}],
        ),
    ]
    assert validate_split_leakage(questions) == []
    assert validate_governed_questions(questions, notes) == []

    # 同 id 跨 split
    same_id = copy.deepcopy(questions)
    same_id[1]["id"] = "l1"
    assert any(
        "split 串集" in e and "id" in e
        for e in validate_split_leakage(same_id)
    )

    # 同 query 跨 split
    same_query = copy.deepcopy(questions)
    same_query[1]["query"] = questions[0]["query"]
    assert any(
        "完全相同" in e for e in validate_split_leakage(same_query)
    )

    # 同 gold 跨 split
    same_gold = copy.deepcopy(questions)
    same_gold[1]["gold"] = [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}]
    assert any("重复" in e for e in validate_split_leakage(same_gold))

    # frozen 与 dev 近重复 query 也不允许串集
    near_dup = [
        _question(
            id="d1",
            split="dev",
            review_status="review_pending",
                query="BM25 的 b 参数默认值是多少呢？",
            gold=[{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
        ),
        _question(
            id="f1",
            split="frozen",
            review_status="human_reviewed",
            reviewed_by="owner",
                query="BM25 的 b 参数默认值是多少？",
            gold=[{"file": "beta.md", "span": "唯一片段乙"}],
        ),
    ]
    assert any(
        "近重复" in e
        for e in validate_split_leakage(near_dup, near_duplicate_threshold=0.8)
    )


def test_answerability_metric_denominators_and_partial_support():
    rows = [
        {
            "id": "a1",
            "answerability": "answerable",
            "rank": 1,
            "latency_ms": 10.0,
            "evidence_recall_at_3": 1.0,
            "evidence_recall_at_4": 1.0,
            "outcome": "answered",
            "code": "OK",
        },
        {
            "id": "a2",
            "answerability": "answerable",
            "rank": None,
            "latency_ms": 20.0,
            "evidence_recall_at_3": 0.0,
            "evidence_recall_at_4": 0.0,
            "outcome": "no_answer",
            "code": "INSUFFICIENT_EVIDENCE",
        },
        {
            "id": "a3",
            "answerability": "answerable",
            "rank": 2,
            "latency_ms": 30.0,
            "evidence_recall_at_3": 1.0,
            "evidence_recall_at_4": 1.0,
            "outcome": "system_error",
            "error_code": "MODEL_TIMEOUT",
        },
        {
            "id": "p1",
            "answerability": "partial",
            "rank": 2,
            "latency_ms": 40.0,
            "evidence_recall_at_3": 1.0,
            "evidence_recall_at_4": 1.0,
            "outcome": "partial_answer",
            "code": "OK",
        },
        {
            "id": "p2",
            "answerability": "partial",
            "rank": None,
            "latency_ms": 50.0,
            "evidence_recall_at_3": 0.0,
            "evidence_recall_at_4": 0.0,
            "outcome": "no_answer",
            "code": "INSUFFICIENT_EVIDENCE",
        },
        {
            "id": "u1",
            "answerability": "unanswerable",
            "rank": 1,
            "latency_ms": 60.0,
            "outcome": "no_answer",
            "code": "NO_RETRIEVAL_RESULT",
        },
        {
            "id": "u2",
            "answerability": "unanswerable",
            "rank": None,
            "latency_ms": 70.0,
            "outcome": "answered",
            "code": "OK",
        },
        {
            "id": "u3",
            "answerability": "unanswerable",
            "rank": None,
            "latency_ms": 80.0,
            "outcome": "system_error",
            "error_code": "INDEX_READ_FAILED",
        },
    ]
    summary = summarize_governed_rows(rows, cutoff=4)
    assert summary["denominators"] == {
        "answerable_total": 3,
        "retrieval_hit_k_mrr_ndcg": 2,
        "answerable_excluded_system_errors": 1,
        "partial_total": 2,
        "unanswerable_total": 3,
        "unanswerable_semantic_denominator": 2,
        "partial_semantic_denominator": 2,
    }
    retrieval = summary["answerable_retrieval"]
    # 分母只有 answerable 且无系统故障的 a1,a2；partial/unanswerable 的 rank 不进入
    assert retrieval["count"] == 2
    assert retrieval["hit_at_3"] == 1
    assert retrieval["hit_at_4"] == 1
    assert retrieval["mrr_at_k"] == pytest.approx(0.5)
    assert retrieval["ndcg_at_k"] == pytest.approx(0.5)
    assert summary["answerable_outcomes"]["false_refusal"] == 1
    assert summary["answerable_outcomes"]["answered"] == 1
    assert summary["answerable_outcomes"]["false_refusal_rate"] == pytest.approx(0.5)
    assert summary["answerable_outcomes"]["semantic_denominator"] == 2

    partial = summary["partial"]
    assert partial["retrieval_support"]["count"] == 2
    assert partial["retrieval_support"]["evaluated_support_count"] == 2
    assert partial["retrieval_support"]["supporting_evidence_hit_at_4"] == pytest.approx(0.5)
    assert partial["retrieval_support"]["supporting_evidence_recall_at_4"] == pytest.approx(0.5)
    assert partial["outcomes"]["partial_answer"] == 1
    assert partial["outcomes"]["over_refusal"] == 1
    assert partial["outcomes"]["appropriate_handling"] == 1
    assert partial["outcomes"]["appropriate_handling_rate"] == pytest.approx(0.5)
    assert partial["outcomes"]["semantic_denominator"] == 2

    unanswerable = summary["unanswerable"]["outcomes"]
    assert unanswerable["correct_refusal"] == 1
    assert unanswerable["incorrect_answer"] == 1
    assert unanswerable["system_error"] == 1
    assert unanswerable["semantic_denominator"] == 2
    assert unanswerable["correct_refusal_rate"] == pytest.approx(0.5)
    assert summary["system_errors"]["count"] == 2
    assert summary["system_errors"]["by_code"] == {
        "MODEL_TIMEOUT": 1,
        "INDEX_READ_FAILED": 1,
    }
    assert summary["system_errors"]["excluded_from_semantic_denominators"] is True


def test_classify_outcome_separates_semantic_refusal_and_system_error():
    assert classify_evaluation_outcome(
        {"outcome": "no_answer", "code": "INSUFFICIENT_EVIDENCE"}
    )["category"] == "semantic_refusal"
    assert classify_evaluation_outcome(
        {"outcome": "no_answer", "code": "EMPTY_KNOWLEDGE_BASE"}
    )["category"] == "semantic_refusal"
    assert classify_evaluation_outcome(
        {"outcome": "no_answer", "code": "NO_RETRIEVAL_RESULT"}
    )["category"] == "semantic_refusal"
    assert classify_evaluation_outcome(
        {"outcome": "system_error", "error_code": "MODEL_TIMEOUT"}
    ) == {"category": "system_error", "code": "MODEL_TIMEOUT"}
    assert classify_evaluation_outcome(
        {"outcome": "no_answer", "code": "MODEL_TIMEOUT"}
    )["category"] == "system_error"
    assert classify_evaluation_outcome(
        {"code": "INDEX_READ_FAILED"}
    )["category"] == "system_error"
    assert classify_evaluation_outcome(
        {"outcome": "answered", "code": "OK"}
    )["category"] == "answered"
    assert classify_evaluation_outcome(
        {"outcome": "partial_answer", "code": "OK"}
    )["category"] == "partial_answer"
    assert classify_evaluation_outcome({"code": "WEIRD"})["category"] == "system_error"


def test_multi_hop_rank_requires_all_evidence():
    item = {
        "id": "m1",
        "query": "combine",
        "answerability": "answerable",
        "query_type": "multi_hop",
        "gold": [
            {"file": "alpha.md", "span": "span A"},
            {"file": "beta.md", "span": "span B"},
        ],
        "split": "dev",
        "review_status": "review_pending",
    }
    docs = [
        Document(page_content="has span A", metadata={"source": "alpha.md"}),
        Document(page_content="unrelated", metadata={"source": "alpha.md"}),
        Document(page_content="has span B", metadata={"source": "beta.md"}),
    ]
    result = rank_governed_item(docs, item, cutoff=4)
    assert result["rank"] == 3
    assert result["evidence_ranks"] == [1, 3]
    assert result["evidence_recall_at_3"] == 1.0
    assert result["evidence_recall_at_4"] == 1.0
    partial_docs = docs[:2]
    partial_result = rank_governed_item(partial_docs, item, cutoff=4)
    assert partial_result["rank"] is None
    assert partial_result["evidence_ranks"] == [1, None]
    assert partial_result["evidence_recall_at_3"] == 0.5

    # 单证据题与旧 rank_in 语义等价
    single = _question(gold=[{"file": "alpha.md", "span": "span A"}])
    assert rank_governed_item(docs, single, cutoff=4)["rank"] == 1
    assert rank_metrics(rank_governed_item(docs, single, cutoff=4)["rank"])["hit_at_3"] == 1


def test_audit_outputs_are_reproducible_and_include_per_question_data():
    assert audit_main(["--check"]) == 0
    audit = json.loads((AUDIT_DIR / "per_question.json").read_text(encoding="utf-8"))
    assert len(audit["questions"]) == 124
    assert audit["summary"]["total_questions"] == 124
    assert audit["summary"]["by_split"] == {"legacy": 60, "dev": 32, "frozen": 32}
    assert audit["summary"]["by_answerability"] == {
        "answerable": 100,
        "partial": 12,
        "unanswerable": 12,
    }
    assert audit["summary"]["source_coverage"]["notes_files_covered"] == 5
    assert audit["summary"]["source_coverage"]["notes_files_total"] == 5
    assert audit["summary"]["validation_errors"] == []
    assert audit["summary"]["split_leakage_errors"] == []
    frozen_review = audit["summary"]["frozen_review"]
    assert frozen_review["count"] == 32
    assert frozen_review["reviewed_by"] == ["Vilin-G"]
    assert frozen_review["reviewed_at"] == ["2026-12-30"]
    assert frozen_review["review_scopes"] == ["holistic_32_candidates"]
    assert frozen_review["review_status_counts"] == {"human_reviewed": 32}
    assert frozen_review["answerability_counts"] == {
        "answerable": 16,
        "partial": 8,
        "unanswerable": 8,
    }

    notes = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "notes").glob("*.md")}
    for row in audit["questions"]:
        assert row["lexical"]["query_tokens"] is not None
        assert row["lexical"]["gold_tokens"] is not None
        assert row["lexical"]["overlap_bucket"] in {"zero", "low", "medium", "high"}
        assert row["lexical"]["lexical_anchor_hint"] in {
            "strong_lexical_anchor",
            "partial_lexical_anchor",
            "no_lexical_anchor",
        }
        for trace in row["gold_trace"]:
            assert trace["span_found_in_note"] is True
            text = notes[trace["file"]]
            assert text[trace["char_start"] : trace["char_end"]] == trace["span"]
            assert trace["occurrences"] == 1
            assert trace["line_start"] >= 1

    # 旧 semantic 标签未被自动改成“已验证语义”，近重复有提示
    assert audit["summary"]["legacy_type_anchor_crosstab"]["semantic"]["strong_lexical_anchor"] >= 1
    assert any("不能自动" in note or "仅" in note for note in [audit["summary"]["legacy_label_flags"]["note"]])
    ids = {(pair["left_id"], pair["right_id"]) for pair in audit["summary"]["near_duplicate_pairs"]}
    assert ("q45", "47") not in ids and ("q45", "q47") in ids
    checklist = json.loads((AUDIT_DIR / "review_checklist.json").read_text(encoding="utf-8"))
    assert checklist["pending_human_review_count"] == 92
    assert len(checklist["items"]) == 124
    assert sum(1 for item in checklist["items"] if item["split"] == "frozen") == 32
    assert sum(1 for item in checklist["items"] if item["split"] == "dev") == 32
    assert checklist["frozen_count"] == 32
    assert all(
        item_id.startswith("q") or item_id.startswith("d")
        for item_id in checklist["pending_ids"]
    )
    assert all(
        item["review_status"] == "machine_reviewed"
        and not item.get("reviewed_by")
        for item in checklist["items"]
        if item["split"] == "dev"
    )
    assert all(
        item["review_status"] == "human_reviewed"
        for item in checklist["items"]
        if item["split"] == "frozen"
    )
    assert all(
        item["reviewed_by"] == "Vilin-G"
        and item["reviewed_at"] == "2026-12-30"
        and "整体确认" in item["review_basis"]
        for item in checklist["items"]
        if item["split"] == "frozen"
    )
    freeze_record = (AUDIT_DIR / "FREEZE_RECORD.md").read_text(encoding="utf-8")
    assert "冻结题数：**32**" in freeze_record
    assert "Vilin-G" in freeze_record and "2026-12-30" in freeze_record
    assert "整体确认" in freeze_record
    assert "legacy_unreviewed" in freeze_record
    assert "dev 状态：当前 32 条" in freeze_record
    assert "machine_reviewed=32" in freeze_record
    assert audit["summary"]["dev_isolation"]["isolated"] is True


def test_audit_lexical_and_entity_rules_and_near_duplicates(tmp_path: Path):
    dataset = load_governed_dataset(GOVERNED)
    questions = dataset["questions"]
    # 旧 semantic 题不应被算法自动判为语义：审计结果只给出 anchor hint
    q10 = next(item for item in questions if item["id"] == "q10")
    q10_metrics = lexical_metrics(q10["query"], [entry["span"] for entry in q10["gold"]])
    assert q10_metrics["lexical_anchor_hint"] in {
        "strong_lexical_anchor",
        "partial_lexical_anchor",
        "no_lexical_anchor",
    }
    assert "semantic" not in json.dumps(q10_metrics, ensure_ascii=False)

    low = lexical_metrics("完全没有重合的表述", ["Unique completely different English span"])
    assert low["query_token_coverage"] == 0.0
    assert overlap_bucket(low["query_token_coverage"]) == "zero"
    assert low["lexical_anchor_hint"] == "no_lexical_anchor"

    entities = extract_key_entities("BM25 的 k1 参数与 Chroma 的 HNSW 索引")
    assert "bm25" in entities and "k1" in entities and "chroma" in entities

    near = find_near_duplicate_pairs(
        [
            {"id": "x1", "query": "BM25 的 b 参数默认值是多少", "split": "legacy"},
            {"id": "x2", "query": "BM25 的 b 参数默认值是多少？", "split": "legacy"},
        ]
    )
    assert near and near[0]["similarity"] == 1.0

    audit = build_audit(dataset, ROOT / "notes")
    assert audit["summary"]["manual_topic_overlap_notes"]
    checklist_json = build_review_checklist_json(audit)
    assert checklist_json["pending_human_review_count"] == 92


def test_pending_review_and_freeze_state_is_honest():
    dataset = load_governed_dataset(GOVERNED)
    pending = pending_human_review(dataset["questions"])
    assert len(pending) == 92
    assert sum(1 for item in pending if item["split"] == "legacy") == 60
    assert sum(1 for item in pending if item["split"] == "dev") == 32
    assert all(
        item["review_status"] == "legacy_unreviewed"
        for item in pending
        if item["split"] == "legacy"
    )
    assert all(
        item["review_status"] == "machine_reviewed"
        for item in pending
        if item["split"] == "dev"
    )
    candidates = [item for item in dataset["questions"] if item["id"].startswith("c")]
    legacy = [item for item in dataset["questions"] if item["id"].startswith("q")]
    dev_items = [item for item in dataset["questions"] if item["id"].startswith("d")]
    assert len(candidates) == 32
    assert all(can_enter_frozen(item) for item in candidates)
    assert all(not can_enter_frozen(item) for item in legacy)
    assert len(dev_items) == 32
    assert all(not can_enter_frozen(item) for item in dev_items)
    assert not any(item["review_status"] == "review_pending" for item in dataset["questions"])


def test_frozen_owner_metadata_and_candidate_content_preserved():
    dataset = load_governed_dataset(GOVERNED)
    questions = dataset["questions"]
    candidates = [item for item in questions if item["id"].startswith("c")]
    legacy = [item for item in questions if item["id"].startswith("q")]
    assert [item["id"] for item in candidates] == [f"c{i:02d}" for i in range(1, 33)]
    assert dataset["dataset_version"] == "phase2-frozen-v1-dev1"
    assert dataset["freeze_policy"]["frozen_status"] == "frozen"
    assert dataset["freeze_policy"]["owner_review"]["reviewer"] == "Vilin-G"

    # 32 道候选题全部冻结且保留原 query/query_type/answerability/gold（抽查关键边界题）
    by_id = {item["id"]: item for item in candidates}
    assert by_id["c01"]["query"].startswith("把控制重复次数收益的系数调低以后")
    assert by_id["c01"]["gold"] == [
        {
            "file": "检索算法.md",
            "span": "饱和越快，出现两三次之后再加次数几乎不涨分",
        }
    ]
    assert by_id["c01"]["query_type"] == "paraphrase"
    assert by_id["c09"]["query_type"] == "multi_hop"
    assert len(by_id["c09"]["gold"]) == 2
    assert by_id["c17"]["answerability"] == "unanswerable"
    assert by_id["c17"]["gold"] == []
    assert by_id["c25"]["answerability"] == "partial"
    assert len(by_id["c25"]["gold"]) == 1
    assert by_id["c32"]["answerability"] == "partial"

    # 分类统计
    category_counts = {}
    for item in candidates:
        key = (item["query_type"], item["answerability"])
        category_counts[key] = category_counts.get(key, 0) + 1
    assert category_counts == {
        ("paraphrase", "answerable"): 8,
        ("multi_hop", "answerable"): 8,
        ("partial", "partial"): 8,
        ("unanswerable", "unanswerable"): 8,
    }

    # legacy 60 保持历史基线，绝不被标为 human_reviewed/frozen
    assert len(legacy) == 60
    assert all(item["review_status"] == "legacy_unreviewed" for item in legacy)
    assert all(item["split"] == "legacy" for item in legacy)
    assert all(item.get("reviewed_by") is None for item in legacy)
    assert not any(item["review_status"] == "human_reviewed" for item in legacy)

    # 所有 32 道冻结题均通过 schema/gold/split 自动校验
    assert validate_governed_questions(questions, ROOT / "notes") == []
    assert validate_split_leakage(questions) == []


def test_repo_stratified_baseline_legacy_compatibility_and_denominators():
    payload = json.loads((AUDIT_DIR / "stratified_baseline.json").read_text(encoding="utf-8"))
    assert payload["split_counts"] == {"legacy": 60, "dev": 32, "frozen": 32}
    assert payload["legacy_compatibility"]["all_legacy_modes_match_stored"] is True
    assert payload["legacy_compatibility"]["governed_legacy_projection_matches_legacy_file"] is True
    assert payload["frozen"]["count"] == 32
    assert payload["frozen"]["status"] == "frozen_formal_baseline"
    assert payload["frozen"]["all_human_reviewed"] is True
    assert payload["frozen"]["reviewed_by"] == ["Vilin-G"]
    assert payload["frozen"]["reviewed_at"] == ["2026-12-30"]
    assert payload["frozen"]["metric_scope"] == "offline_retrieval_static_rule_only"
    assert payload["frozen"]["generative_model_evaluated"] is False
    assert payload["evaluation"]["generative_model_evaluated"] is False
    expected_hit3 = {"vector": 38, "bm25": 54, "hybrid": 48, "hybrid+rerank": 50}
    expected_hit4 = {"vector": 40, "bm25": 56, "hybrid": 49, "hybrid+rerank": 51}
    frozen_hit3 = {"vector": 5, "bm25": 10, "hybrid": 7, "hybrid+rerank": 8}
    frozen_hit4 = {"vector": 7, "bm25": 11, "hybrid": 9, "hybrid+rerank": 11}
    for mode in ALL_MODES:
        legacy_summary = payload["splits"]["legacy"]["modes"][mode]["summary"]
        assert legacy_summary["denominators"]["retrieval_hit_k_mrr_ndcg"] == 60
        assert legacy_summary["answerable_retrieval"]["hit_at_3"] == expected_hit3[mode]
        assert legacy_summary["answerable_retrieval"]["hit_at_4"] == expected_hit4[mode]
        frozen_summary = payload["splits"]["frozen"]["modes"][mode]["summary"]
        assert frozen_summary["denominators"]["retrieval_hit_k_mrr_ndcg"] == 16
        assert frozen_summary["denominators"]["partial_total"] == 8
        assert frozen_summary["denominators"]["unanswerable_total"] == 8
        assert frozen_summary["answerable_retrieval"]["count"] == 16
        assert frozen_summary["answerable_retrieval"]["hit_at_3"] == frozen_hit3[mode]
        assert frozen_summary["answerable_retrieval"]["hit_at_4"] == frozen_hit4[mode]
        assert frozen_summary["system_errors"]["count"] == 0
        assert frozen_summary["partial"]["outcomes"]["outcomes_evaluated"] is False
        assert frozen_summary["unanswerable"]["outcomes"]["outcomes_evaluated"] is False
        assert frozen_summary["partial"]["retrieval_support"]["count"] == 8
        dev_summary = payload["splits"]["dev"]["modes"][mode]["summary"]
        assert dev_summary["denominators"]["answerable_total"] == 24
        assert dev_summary["denominators"]["retrieval_hit_k_mrr_ndcg"] == 24
        assert dev_summary["denominators"]["partial_total"] == 4
        assert dev_summary["denominators"]["unanswerable_total"] == 4
        assert dev_summary["answerable_retrieval"]["count"] == 24
        # partial/unanswerable 不进入 Hit@k 分母
        assert frozen_summary["answerable_retrieval"]["count"] != 32
    report = (AUDIT_DIR / "STRATIFIED_BASELINE.md").read_text(encoding="utf-8")
    assert "Frozen 正式验收基线" in report
    assert "frozen` 当前 32 条" in report
    assert "Dev 集（开发迭代，不用于最终验收）" in report
    assert "只用于开发迭代与调参" in report
    assert "machine_reviewed" in report
    assert "review_pending" not in report
    assert "均值" in report
    assert "不能据此断言" in report
    assert "未评测" in report
    assert "system_error" in report


def test_governance_eval_runner_uses_answerability_denominators(tmp_path: Path):
    notes = _notes(tmp_path)
    dataset = {
        "dataset_version": "test",
        "questions": [
            _question(id="t1", query="BM25 的 b 参数默认值是多少？"),
            _question(
                id="t2",
                query="Chroma 默认距离和 Elasticsearch 配置？",
                answerability="partial",
                query_type="partial",
                gold=[{"file": "beta.md", "span": "Chroma 默认距离函数是 L2"}],
                expected_behavior="partial_answer",
                answerability_basis="notes 只写了 Chroma 默认 L2",
                missing_aspects=["Elasticsearch 配置"],
            ),
            _question(
                id="t3",
                query="LangGraph checkpoint 支持哪些存储后端？",
                answerability="unanswerable",
                query_type="unanswerable",
                gold=[],
                expected_behavior="refuse",
                answerability_basis="notes 未提及 checkpoint 存储后端",
            ),
        ],
    }
    payload = run_governance_evaluation(
        dataset,
        notes_dir=notes,
        modes=ALL_MODES,
        k=4,
        warmup=False,
    )
    assert payload["split_counts"] == {"legacy": 0, "dev": 3, "frozen": 0}
    for mode in ALL_MODES:
        dev_summary = payload["splits"]["dev"]["modes"][mode]["summary"]
        assert dev_summary["denominators"]["answerable_total"] == 1
        assert dev_summary["denominators"]["retrieval_hit_k_mrr_ndcg"] == 1
        assert dev_summary["denominators"]["partial_total"] == 1
        assert dev_summary["denominators"]["unanswerable_total"] == 1
        assert dev_summary["answerable_retrieval"]["count"] == 1
        # 不运行 LLM grade/生成，不伪造正确拒答率
        assert dev_summary["unanswerable"]["outcomes"]["outcomes_evaluated"] is False
        assert dev_summary["unanswerable"]["outcomes"]["correct_refusal_rate"] == 0.0
    assert payload["frozen"]["count"] == 0
    report = render_stratified_report(payload)
    assert "未评测" in report
    assert "review_pending" in report


def _frozen_metric_signature(payload):
    signature = {}
    for mode in ALL_MODES:
        result = payload["splits"]["frozen"]["modes"][mode]
        summary = result["summary"]
        retrieval = summary["answerable_retrieval"]
        signature[mode] = {
            "denominators": summary["denominators"],
            "answerable_retrieval": {
                key: retrieval[key]
                for key in (
                    "count",
                    "hit_at_3",
                    "hit_at_4",
                    "hit_at_3_rate",
                    "hit_at_4_rate",
                    "mrr_at_k",
                    "ndcg_at_k",
                    "evidence_recall_at_3",
                    "evidence_recall_at_4",
                    "failed_ids_hit_at_4",
                )
            },
            "partial_support": summary["partial"]["retrieval_support"],
            "partial_outcomes": summary["partial"]["outcomes"],
            "unanswerable_outcomes": summary["unanswerable"]["outcomes"],
            "system_errors": summary["system_errors"],
        }
    return signature


def test_frozen_baseline_is_reproducible_and_separates_refusal_and_system_errors():
    dataset = load_governed_dataset(GOVERNED)
    first = run_governance_evaluation(
        dataset,
        notes_dir=ROOT / "notes",
        modes=ALL_MODES,
        k=4,
        warmup=False,
    )
    second = run_governance_evaluation(
        dataset,
        notes_dir=ROOT / "notes",
        modes=ALL_MODES,
        k=4,
        warmup=False,
    )
    stored = json.loads(
        (AUDIT_DIR / "stratified_baseline.json").read_text(encoding="utf-8")
    )
    first_sig = _frozen_metric_signature(first)
    assert first_sig == _frozen_metric_signature(second)
    assert first_sig == _frozen_metric_signature(stored)
    assert first["split_counts"] == {"legacy": 60, "dev": 32, "frozen": 32}
    assert first["frozen"]["all_human_reviewed"] is True
    assert first["frozen"]["status"] == "frozen_formal_baseline"
    assert first["frozen"]["reviewed_by"] == ["Vilin-G"]
    assert first["frozen"]["reviewed_at"] == ["2026-12-30"]
    assert first["evaluation"]["metric_scope"] == "offline_retrieval_static_rule_only"
    assert first["evaluation"]["generative_model_evaluated"] is False

    for mode in ALL_MODES:
        summary = first["splits"]["frozen"]["modes"][mode]["summary"]
        # partial/unanswerable 不进入 answerable 检索分母
        assert summary["denominators"]["answerable_total"] == 16
        assert summary["denominators"]["retrieval_hit_k_mrr_ndcg"] == 16
        assert summary["denominators"]["partial_total"] == 8
        assert summary["denominators"]["unanswerable_total"] == 8
        assert summary["answerable_retrieval"]["count"] == 16
        # 未运行生成/grade：不伪造拒答结果，outcomes_evaluated=False
        assert summary["partial"]["outcomes"]["outcomes_evaluated"] is False
        assert summary["unanswerable"]["outcomes"]["outcomes_evaluated"] is False
        assert summary["unanswerable"]["outcomes"]["correct_refusal_rate"] == 0.0
        # 系统错误单独计数字段，且不混入语义拒答分母
        assert summary["system_errors"]["excluded_from_semantic_denominators"] is True
        assert summary["system_errors"]["count"] == 0
        assert summary["system_errors"]["by_code"] == {}

    report = render_stratified_report(first)
    assert "Frozen 正式验收基线" in report
    assert "不运行 LLM grade/生成" in report
    assert "未评测" in report
    assert "system_error" in report
    assert "只用于开发迭代与调参" in report
    assert "review_pending" not in report


def test_frozen_runner_rejects_unreviewed_frozen_items(tmp_path: Path):
    notes = _notes(tmp_path)
    dataset = {
        "dataset_version": "test",
        "questions": [
            _question(
                id="f1",
                split="frozen",
                review_status="review_pending",
            )
        ],
    }
    with pytest.raises(ValueError, match="frozen"):
        run_governance_evaluation(
            dataset, notes_dir=notes, modes=("bm25",), k=4, warmup=False
        )
