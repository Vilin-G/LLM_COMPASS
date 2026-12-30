"""评测集校验、命中定义与指标计算（供 eval/run_eval.py 与测试共用）。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .errors import ERROR_SPECS
from .eval_schema import item_evidence, normalize_governed_item
from .retrieval import match_gold

VALID_TYPES = ("keyword", "semantic", "both")
REQUIRED_FIELDS = ("id", "question", "gold_file", "gold_span", "type")


def load_questions(path: Path | str) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("questions 文件必须是 JSON 数组")
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError(f"questions[{index}] 必须是对象")
        missing = [field for field in REQUIRED_FIELDS if not str(item.get(field, "")).strip()]
        if missing:
            raise ValueError(f"questions[{index}] 缺少字段: {', '.join(missing)}")
        if item["type"] not in VALID_TYPES:
            raise ValueError(
                f"questions[{index}] type={item['type']!r} 不合法，只能是 {VALID_TYPES}"
            )
        cleaned.append({field: item[field] for field in REQUIRED_FIELDS})
    return cleaned


def validate_questions(
    questions: Sequence[dict[str, Any]],
    notes_dir: Path | str,
    *,
    chunk_size: int = 500,
    chunk_overlap: int = 60,
) -> list[str]:
    """返回问题列表中的错误；空列表表示全部通过。"""

    errors: list[str] = []
    notes_path = Path(notes_dir)
    note_files = sorted(notes_path.glob("*.md")) if notes_path.is_dir() else []
    if not note_files:
        return [f"notes 目录为空或不存在: {notes_path}"]
    notes = {path.name: path.read_text(encoding="utf-8") for path in note_files}
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    chunks: list[Document] = []
    for name, content in notes.items():
        chunks.extend(
            splitter.split_documents(
                [Document(page_content=content, metadata={"source": name})]
            )
        )

    seen_ids: set[str] = set()
    seen_spans: dict[str, str] = {}
    for index, item in enumerate(questions):
        missing = [field for field in REQUIRED_FIELDS if not str(item.get(field, "")).strip()]
        if missing:
            errors.append(f"questions[{index}] 缺少字段: {', '.join(missing)}")
            continue
        qid = str(item["id"])
        if qid in seen_ids:
            errors.append(f"{qid}: id 重复")
        seen_ids.add(qid)
        if item["type"] not in VALID_TYPES:
            errors.append(f"{qid}: type={item['type']!r} 不合法")
        gold_file = str(item["gold_file"])
        gold_span = str(item["gold_span"])
        if gold_file not in notes:
            errors.append(f"{qid}: gold_file={gold_file!r} 不在 notes 目录中")
            continue
        if gold_span not in notes[gold_file]:
            errors.append(f"{qid}: gold_span {gold_span!r} 不在 {gold_file} 中")
        matching_files = [
            name for name, content in notes.items() if gold_span in content
        ]
        if len(matching_files) != 1:
            errors.append(
                f"{qid}: gold_span {gold_span!r} 应只出现在 1 篇笔记中，"
                f"实际出现在 {matching_files}"
            )
        matching_chunks = [
            index
            for index, chunk in enumerate(chunks)
            if gold_span in chunk.page_content
        ]
        if not matching_chunks:
            errors.append(
                f"{qid}: gold_span {gold_span!r} 未落在任何单个 chunk 内（可能跨切块）"
            )
        else:
            wrong_sources = sorted(
                {
                    str(chunks[index].metadata.get("source"))
                    for index in matching_chunks
                    if chunks[index].metadata.get("source") != gold_file
                }
            )
            if wrong_sources:
                errors.append(
                    f"{qid}: gold_span {gold_span!r} 命中 chunk 的来源与 gold_file 不一致: "
                    f"{wrong_sources}"
                )
        if gold_span in seen_spans:
            errors.append(
                f"{qid}: gold_span {gold_span!r} 与 {seen_spans[gold_span]} 重复"
            )
        seen_spans[gold_span] = qid
    return errors


def rank_in(docs: Sequence[Document], item: dict[str, Any]) -> int | None:
    """gold 片段第一次出现的位置（1 起始）；未命中返回 None。"""

    for index, doc in enumerate(docs, start=1):
        if match_gold(doc, item):
            return index
    return None


def rank_metrics(rank: int | None, cutoff: int = 4) -> dict[str, Any]:
    """单题指标：Hit@3、Hit@4、MRR@cutoff、nDCG@cutoff（单相关块二元相关性）。"""

    in_cutoff = rank is not None and rank <= cutoff
    return {
        "hit_at_3": 1 if rank is not None and rank <= 3 else 0,
        "hit_at_4": 1 if rank is not None and rank <= 4 else 0,
        "reciprocal_rank": (1.0 / rank) if in_cutoff else 0.0,
        "ndcg": (1.0 / math.log2(rank + 1)) if in_cutoff else 0.0,
    }


def percentile(values: Iterable[float], p: float) -> float:
    data = sorted(float(value) for value in values)
    if not data:
        return 0.0
    if len(data) == 1:
        return data[0]
    position = (len(data) - 1) * (p / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return data[lower]
    weight = position - lower
    return data[lower] * (1.0 - weight) + data[upper] * weight


def summarize_rows(rows: Sequence[dict[str, Any]], cutoff: int = 4) -> dict[str, Any]:
    def summarize(subset: Sequence[dict[str, Any]]) -> dict[str, Any]:
        count = len(subset)
        if count == 0:
            return {
                "count": 0,
                "hit_at_3": 0,
                "hit_at_3_rate": 0.0,
                "hit_at_4": 0,
                "hit_at_4_rate": 0.0,
                "mrr_at_k": 0.0,
                "ndcg_at_k": 0.0,
                "latency_mean_ms": 0.0,
                "latency_p95_ms": 0.0,
                "failed_ids_hit_at_4": [],
            }
        metrics = [rank_metrics(row.get("rank"), cutoff) for row in subset]
        hit3 = sum(int(metric["hit_at_3"]) for metric in metrics)
        hit4 = sum(int(metric["hit_at_4"]) for metric in metrics)
        latencies = [float(row.get("latency_ms", 0.0)) for row in subset]
        failed = [
            row["id"]
            for row, metric in zip(subset, metrics)
            if not metric["hit_at_4"]
        ]
        return {
            "count": count,
            "hit_at_3": hit3,
            "hit_at_3_rate": hit3 / count,
            "hit_at_4": hit4,
            "hit_at_4_rate": hit4 / count,
            "mrr_at_k": sum(float(metric["reciprocal_rank"]) for metric in metrics) / count,
            "ndcg_at_k": sum(float(metric["ndcg"]) for metric in metrics) / count,
            "latency_mean_ms": sum(latencies) / count,
            "latency_p95_ms": percentile(latencies, 95),
            "failed_ids_hit_at_4": failed,
        }

    by_type = {
        type_name: summarize([row for row in rows if row.get("type") == type_name])
        for type_name in VALID_TYPES
    }
    return {
        "cutoff": cutoff,
        "overall": summarize(rows),
        "by_type": by_type,
    }


# ---------------------------------------------------------------------------
# 第二阶段：answerability 分母与拒答/系统错误分离
# ---------------------------------------------------------------------------

SEMANTIC_REFUSAL_CODES = frozenset(
    {"EMPTY_KNOWLEDGE_BASE", "NO_RETRIEVAL_RESULT", "INSUFFICIENT_EVIDENCE"}
)
SYSTEM_ERROR_CODES = frozenset(
    code for code in ERROR_SPECS if code != "OK" and code not in SEMANTIC_REFUSAL_CODES
)


def classify_evaluation_outcome(row: Mapping[str, Any]) -> dict[str, str]:
    """把一次评测结果分为 answered / semantic_refusal / system_error。

    系统故障（索引/配置/模型/嵌入错误、超时、限流等）与语义拒答
    （证据不足、无检索结果、空知识库）严格分开；系统故障不进入语义拒答分母。
    """

    error_code = str(row.get("error_code") or row.get("system_error_code") or "").strip()
    outcome = str(row.get("outcome") or row.get("status") or "").strip().lower()
    code = str(row.get("code") or row.get("refusal_code") or "").strip()

    if error_code:
        return {"category": "system_error", "code": error_code}
    if outcome in {"system_error", "error", "failed", "failure"}:
        return {
            "category": "system_error",
            "code": code if code and code != "OK" else "UNKNOWN_SYSTEM_ERROR",
        }
    if code in SYSTEM_ERROR_CODES or outcome == "system_error":
        return {"category": "system_error", "code": code or "UNKNOWN_SYSTEM_ERROR"}
    if outcome in {"partial_answer", "partially_answered"}:
        return {"category": "partial_answer", "code": code or "OK"}
    if outcome in {"no_answer", "refused", "refusal", "rejected"} or code in SEMANTIC_REFUSAL_CODES:
        return {
            "category": "semantic_refusal",
            "code": code if code in SEMANTIC_REFUSAL_CODES else "INSUFFICIENT_EVIDENCE",
        }
    if outcome in {"answered", "answer", "chat"} or code in {"", "OK"}:
        return {"category": "answered", "code": code or "OK"}
    # 未知非 OK code 归为系统故障，宁可显式暴露也不混入语义拒答。
    return {"category": "system_error", "code": code or "UNKNOWN_SYSTEM_ERROR"}


def match_evidence(doc: Document, evidence: Mapping[str, Any]) -> bool:
    return (
        doc.metadata.get("source") == evidence["file"]
        and evidence["span"] in doc.page_content
    )


def rank_governed_item(
    docs: Sequence[Document],
    item: Mapping[str, Any],
    cutoff: int = 4,
) -> dict[str, Any]:
    """按题目的全部 gold 证据计算名次。

    单证据题与旧 ``rank_in`` 完全等价；多跳/多证据题要求所有 gold 证据
    都出现在返回文档中，``rank`` 取全部证据首次被覆盖的最晚名次，
    同时返回每条证据的召回情况与 evidence recall@k。
    """

    normalized = normalize_governed_item(item)
    evidence = item_evidence(normalized)
    if not evidence:
        return {
            "rank": None,
            "evidence_ranks": [],
            "evidence_recall_at_3": 0.0,
            "evidence_recall_at_4": 0.0,
        }
    evidence_ranks: list[int | None] = []
    for entry in evidence:
        rank = next(
            (
                index
                for index, doc in enumerate(docs, start=1)
                if match_evidence(doc, entry)
            ),
            None,
        )
        evidence_ranks.append(rank)
    complete_rank = (
        max(rank for rank in evidence_ranks if rank is not None)
        if all(rank is not None for rank in evidence_ranks)
        else None
    )
    recalled_at_3 = sum(1 for rank in evidence_ranks if rank is not None and rank <= 3)
    recalled_at_4 = sum(1 for rank in evidence_ranks if rank is not None and rank <= 4)
    return {
        "rank": complete_rank,
        "evidence_ranks": evidence_ranks,
        "evidence_recall_at_3": recalled_at_3 / len(evidence),
        "evidence_recall_at_4": recalled_at_4 / len(evidence),
    }


def _status_for_row(row: Mapping[str, Any]) -> dict[str, str]:
    return classify_evaluation_outcome(row)


def _has_outcome_fields(row: Mapping[str, Any]) -> bool:
    return any(
        key in row
        for key in ("outcome", "status", "code", "refusal_code", "error_code")
    )


def _outcome_counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not rows or not any(_has_outcome_fields(row) for row in rows):
        return {
            "outcomes_evaluated": False,
            "answered": 0,
            "partial_answer": 0,
            "semantic_refusal": 0,
            "system_error": 0,
            "by_code": {},
            "ids": {
                "answered": [],
                "partial_answer": [],
                "semantic_refusal": [],
                "system_error": [],
            },
        }
    counts = {
        "answered": 0,
        "partial_answer": 0,
        "semantic_refusal": 0,
        "system_error": 0,
    }
    by_code: dict[str, int] = {}
    ids: dict[str, list[str]] = {key: [] for key in counts}
    for row in rows:
        status = _status_for_row(row)
        category = status["category"]
        counts[category] += 1
        by_code[status["code"]] = by_code.get(status["code"], 0) + 1
        ids[category].append(str(row.get("id", "")))
    return {
        "outcomes_evaluated": True,
        **counts,
        "by_code": by_code,
        "ids": ids,
    }


def _mean_metric(rows: Sequence[Mapping[str, Any]], key: str) -> float:
    if not rows:
        return 0.0
    return sum(float(row.get(key, 0.0)) for row in rows) / len(rows)


def summarize_governed_rows(
    rows: Sequence[Mapping[str, Any]],
    cutoff: int = 4,
) -> dict[str, Any]:
    """按 answerability 重新整理分母的评测汇总。

    - answerable：只有非系统故障的 answerable 题参与 Hit@k / MRR / nDCG；
    - partial：不进入 Hit@k，单独报告支持证据检索与处理结果；
    - unanswerable：不进入 Hit@k，单独报告正确拒答/错误作答/系统故障；
    - 系统故障始终单独计数，不混入语义拒答分母或检索分母。
    """

    normalized_rows: list[dict[str, Any]] = []
    for raw_row in rows:
        row = dict(raw_row)
        row.setdefault("answerability", "answerable")
        normalized_rows.append(row)

    answerable_rows = [row for row in normalized_rows if row["answerability"] == "answerable"]
    partial_rows = [row for row in normalized_rows if row["answerability"] == "partial"]
    unanswerable_rows = [
        row for row in normalized_rows if row["answerability"] == "unanswerable"
    ]

    answerable_statuses = {
        id(row): _status_for_row(row) for row in answerable_rows if _has_outcome_fields(row)
    }
    answerable_system_error_ids = {
        str(row.get("id", ""))
        for row in answerable_rows
        if id(row) in answerable_statuses
        and answerable_statuses[id(row)]["category"] == "system_error"
    }
    answerable_retrieval_rows = [
        row
        for row in answerable_rows
        if str(row.get("id", "")) not in answerable_system_error_ids
    ]
    retrieval_summary = summarize_rows(answerable_retrieval_rows, cutoff)["overall"]
    retrieval_summary["evidence_recall_at_3"] = _mean_metric(
        answerable_retrieval_rows, "evidence_recall_at_3"
    )
    retrieval_summary["evidence_recall_at_4"] = _mean_metric(
        answerable_retrieval_rows, "evidence_recall_at_4"
    )

    answerable_outcomes = _outcome_counts(answerable_rows)
    if answerable_outcomes["outcomes_evaluated"]:
        semantic_denominator = (
            answerable_outcomes["answered"] + answerable_outcomes["semantic_refusal"]
        )
        answerable_outcomes["false_refusal"] = answerable_outcomes["semantic_refusal"]
        answerable_outcomes["false_refusal_rate"] = (
            answerable_outcomes["semantic_refusal"] / semantic_denominator
            if semantic_denominator
            else 0.0
        )
        answerable_outcomes["semantic_denominator"] = semantic_denominator
    else:
        answerable_outcomes["false_refusal"] = 0
        answerable_outcomes["false_refusal_rate"] = 0.0
        answerable_outcomes["semantic_denominator"] = 0

    partial_retrieval_rows = [
        row
        for row in partial_rows
        if _status_for_row(row)["category"] != "system_error"
    ]
    partial_support = {
        "count": len(partial_rows),
        "evaluated_support_count": len(partial_retrieval_rows),
        "supporting_evidence_hit_at_3": (
            sum(
                1
                for row in partial_retrieval_rows
                if row.get("rank") is not None and int(row["rank"]) <= 3
            )
            / len(partial_retrieval_rows)
            if partial_retrieval_rows
            else 0.0
        ),
        "supporting_evidence_hit_at_4": (
            sum(
                1
                for row in partial_retrieval_rows
                if row.get("rank") is not None and int(row["rank"]) <= cutoff
            )
            / len(partial_retrieval_rows)
            if partial_retrieval_rows
            else 0.0
        ),
        "supporting_evidence_recall_at_4": _mean_metric(
            partial_retrieval_rows, "evidence_recall_at_4"
        ),
        "note": "partial 不进入 Hit@k；这里只统计已覆盖部分的 gold 证据检索，不是 Hit@k",
    }
    partial_outcomes = _outcome_counts(partial_rows)
    if partial_outcomes["outcomes_evaluated"]:
        partial_outcomes["over_refusal"] = partial_outcomes["semantic_refusal"]
        partial_outcomes["appropriate_handling"] = partial_outcomes["partial_answer"]
        partial_denominator = (
            partial_outcomes["partial_answer"]
            + partial_outcomes["answered"]
            + partial_outcomes["semantic_refusal"]
        )
        partial_outcomes["semantic_denominator"] = partial_denominator
        partial_outcomes["appropriate_handling_rate"] = (
            partial_outcomes["partial_answer"] / partial_denominator
            if partial_denominator
            else 0.0
        )
    else:
        partial_outcomes["over_refusal"] = 0
        partial_outcomes["appropriate_handling"] = 0
        partial_outcomes["semantic_denominator"] = 0
        partial_outcomes["appropriate_handling_rate"] = 0.0

    unanswerable_outcomes = _outcome_counts(unanswerable_rows)
    if unanswerable_outcomes["outcomes_evaluated"]:
        unanswerable_outcomes["correct_refusal"] = unanswerable_outcomes["semantic_refusal"]
        unanswerable_outcomes["incorrect_answer"] = (
            unanswerable_outcomes["answered"] + unanswerable_outcomes["partial_answer"]
        )
        unanswerable_denominator = (
            unanswerable_outcomes["correct_refusal"]
            + unanswerable_outcomes["incorrect_answer"]
        )
        unanswerable_outcomes["correct_refusal_rate"] = (
            unanswerable_outcomes["correct_refusal"] / unanswerable_denominator
            if unanswerable_denominator
            else 0.0
        )
        unanswerable_outcomes["semantic_denominator"] = unanswerable_denominator
        unanswerable_outcomes["system_error_rate_of_total"] = (
            unanswerable_outcomes["system_error"] / len(unanswerable_rows)
            if unanswerable_rows
            else 0.0
        )
    else:
        unanswerable_outcomes["correct_refusal"] = 0
        unanswerable_outcomes["incorrect_answer"] = 0
        unanswerable_outcomes["correct_refusal_rate"] = 0.0
        unanswerable_outcomes["semantic_denominator"] = 0
        unanswerable_outcomes["system_error_rate_of_total"] = 0.0

    system_error_ids: list[str] = []
    system_error_codes: dict[str, int] = {}
    for row in normalized_rows:
        if not _has_outcome_fields(row):
            continue
        status = _status_for_row(row)
        if status["category"] == "system_error":
            system_error_ids.append(str(row.get("id", "")))
            code = status["code"]
            system_error_codes[code] = system_error_codes.get(code, 0) + 1

    return {
        "cutoff": cutoff,
        "denominators": {
            "answerable_total": len(answerable_rows),
            "retrieval_hit_k_mrr_ndcg": len(answerable_retrieval_rows),
            "answerable_excluded_system_errors": len(answerable_system_error_ids),
            "partial_total": len(partial_rows),
            "unanswerable_total": len(unanswerable_rows),
            "unanswerable_semantic_denominator": unanswerable_outcomes["semantic_denominator"],
            "partial_semantic_denominator": partial_outcomes["semantic_denominator"],
        },
        "answerable_retrieval": retrieval_summary,
        "answerable_outcomes": answerable_outcomes,
        "partial": {"retrieval_support": partial_support, "outcomes": partial_outcomes},
        "unanswerable": {
            "retrieval_excluded": True,
            "outcomes": unanswerable_outcomes,
            "note": "unanswerable 不参与 Hit@k/MRR/nDCG，单独统计正确拒答/错误作答/系统故障",
        },
        "system_errors": {
            "count": len(system_error_ids),
            "ids": system_error_ids,
            "by_code": system_error_codes,
            "excluded_from_semantic_denominators": True,
        },
    }
