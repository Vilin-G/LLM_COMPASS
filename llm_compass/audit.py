"""题集可复现审计：词面重合、关键实体、来源覆盖与近重复检测。

审计指标只作为人工复核提示，任何阈值都不能自动把一道题判定为“语义题”
或“可回答/不可回答”；最终标签以 owner 人工复核为准。
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

import jieba.posseg as pseg

from .eval_schema import (
    AUDIT_SCHEMA_VERSION,
    dataset_sha256,
    item_evidence,
    locate_span_in_note,
    normalize_governed_item,
    query_similarity,
    validate_dev_frozen_isolation,
    validate_governed_questions,
    validate_split_leakage,
)
from .retrieval import content_tokens

AUDIT_VERSION = "lexical-audit-v1"
NEAR_DUPLICATE_THRESHOLD = 0.60
RELATED_TEMPLATE_THRESHOLD = 0.40
SPLIT_LEAK_THRESHOLD = 0.80

_WORD_RE = re.compile(r"[0-9A-Za-z_\u4e00-\u9fff]")
_ASCII_ENTITY_RE = re.compile(r"[a-z][a-z0-9_.+\-]*|[0-9]+(?:\.[0-9]+)?")

TOKENIZATION_SPEC = {
    "tokenizer": "jieba.lcut(lowercased text)",
    "content_token_filter": (
        "保留含字母/数字/中文的 token，去掉标点空白与 llm_compass.retrieval._STOPWORDS 停用词；"
        "与 retrieval.content_tokens 共用同一口径"
    ),
    "key_entity_rule": (
        "在 content_tokens 基础上：ASCII 技术标识符/数字（正则 [a-z][a-z0-9_.+-]* 或数字）"
        "全部算关键实体；中文仅保留 jieba.posseg 词性以 n/vn/eng 开头的长度>=2 名词性 token"
    ),
    "lexical_overlap_fields": {
        "query_token_coverage": "|query_tokens ∩ gold_tokens| / |query_tokens|（问题词被 gold 覆盖的比例）",
        "gold_token_coverage": "|query_tokens ∩ gold_tokens| / |gold_tokens|",
        "token_jaccard": "|query_tokens ∩ gold_tokens| / |query_tokens ∪ gold_tokens|",
        "char_bigram_jaccard": "归一化文本字符二元组 Jaccard",
        "key_entity_recall": "|query_entities ∩ gold_entities| / |gold_entities|",
        "query_entity_coverage": "|query_entities ∩ gold_entities| / |query_entities|",
    },
    "overlap_buckets": {
        "zero": "query_token_coverage == 0",
        "low": "0 < query_token_coverage < 0.34",
        "medium": "0.34 <= query_token_coverage < 0.67",
        "high": "query_token_coverage >= 0.67",
    },
}


def audit_tokens(text: str) -> list[str]:
    return content_tokens(text)


def extract_key_entities(text: str) -> list[str]:
    """按文档化规则抽关键实体，结果去重排序。"""

    entities: set[str] = set()
    stopwords = _stopwords()
    for word, flag in pseg.lcut(str(text).lower()):
        word = word.strip()
        if not word or not _WORD_RE.search(word):
            continue
        if _ASCII_ENTITY_RE.fullmatch(word):
            if word not in stopwords:
                entities.add(word)
            continue
        if len(word) >= 2 and (flag.startswith("n") or flag == "eng"):
            if word not in stopwords:
                entities.add(word)
    return sorted(entities)


def _stopwords() -> set[str]:
    # 延迟导入避免模块级循环，并复用检索侧停用词表。
    from .retrieval import _STOPWORDS

    return set(_STOPWORDS)


def lexical_metrics(query: str, gold_texts: Sequence[str]) -> dict[str, Any]:
    gold_joined = "\n".join(str(text) for text in gold_texts)
    query_tokens = audit_tokens(query)
    gold_tokens = audit_tokens(gold_joined)
    query_set = set(query_tokens)
    gold_set = set(gold_tokens)
    overlap = sorted(query_set & gold_set)

    def _ratio(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 6) if denominator else 0.0

    query_entities = set(extract_key_entities(query))
    gold_entities = set(extract_key_entities(gold_joined))
    matched_entities = sorted(query_entities & gold_entities)

    query_norm = re.sub(r"[\s\W_]+", "", str(query).lower())
    gold_norm = re.sub(r"[\s\W_]+", "", gold_joined.lower())
    q_bigrams = (
        {query_norm[i : i + 2] for i in range(len(query_norm) - 1)}
        if len(query_norm) >= 2
        else ({query_norm} if query_norm else set())
    )
    g_bigrams = (
        {gold_norm[i : i + 2] for i in range(len(gold_norm) - 1)}
        if len(gold_norm) >= 2
        else ({gold_norm} if gold_norm else set())
    )
    bigram_union = q_bigrams | g_bigrams

    metrics = {
        "query_tokens": query_tokens,
        "gold_tokens": gold_tokens,
        "query_token_count": len(query_tokens),
        "gold_token_count": len(gold_tokens),
        "overlap_tokens": overlap,
        "overlap_token_count": len(overlap),
        "query_token_coverage": _ratio(len(overlap), len(query_set)),
        "gold_token_coverage": _ratio(len(overlap), len(gold_set)),
        "token_jaccard": _ratio(len(overlap), len(query_set | gold_set)),
        "char_bigram_jaccard": _ratio(len(q_bigrams & g_bigrams), len(bigram_union)),
        "query_key_entities": sorted(query_entities),
        "gold_key_entities": sorted(gold_entities),
        "matched_key_entities": matched_entities,
        "matched_key_entity_count": len(matched_entities),
        "key_entity_recall": _ratio(len(matched_entities), len(gold_entities)),
        "query_entity_coverage": _ratio(len(matched_entities), len(query_entities)),
        "has_key_entity_anchor": bool(matched_entities),
    }
    metrics["overlap_bucket"] = overlap_bucket(metrics["query_token_coverage"])
    metrics["lexical_anchor_hint"] = anchor_hint(metrics)
    return metrics


def overlap_bucket(value: float) -> str:
    if value <= 0.0:
        return "zero"
    if value < 0.34:
        return "low"
    if value < 0.67:
        return "medium"
    return "high"


def anchor_hint(metrics: Mapping[str, Any]) -> str:
    """只描述词面锚点强弱，不替代人工对 keyword/semantic 的判断。"""

    if metrics.get("has_key_entity_anchor") or metrics.get("query_token_coverage", 0.0) >= 0.5:
        return "strong_lexical_anchor"
    if metrics.get("overlap_token_count", 0) > 0:
        return "partial_lexical_anchor"
    return "no_lexical_anchor"


def _trace_item(
    item: Mapping[str, Any],
    notes: Mapping[str, str],
) -> list[dict[str, Any]]:
    traces: list[dict[str, Any]] = []
    for evidence in item_evidence(item):
        file_name = evidence["file"]
        span = evidence["span"]
        trace = locate_span_in_note(notes.get(file_name, ""), span)
        entry: dict[str, Any] = {
            "file": file_name,
            "span": span,
            "file_exists": file_name in notes,
            "span_found_in_note": bool(trace),
        }
        if trace:
            entry.update(trace)
        traces.append(entry)
    return traces


def find_near_duplicate_pairs(
    questions: Sequence[Mapping[str, Any]],
    *,
    threshold: float = NEAR_DUPLICATE_THRESHOLD,
) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    items = [normalize_governed_item(item) for item in questions]
    for left_index, left in enumerate(items):
        for right in items[left_index + 1 :]:
            char_similarity = query_similarity(str(left["query"]), str(right["query"]))
            left_tokens = set(audit_tokens(str(left["query"])))
            right_tokens = set(audit_tokens(str(right["query"])))
            token_jaccard = (
                len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
                if left_tokens | right_tokens
                else 0.0
            )
            similarity = max(char_similarity, token_jaccard)
            if similarity >= threshold:
                pairs.append(
                    {
                        "left_id": left["id"],
                        "right_id": right["id"],
                        "left_split": left["split"],
                        "right_split": right["split"],
                        "left_query": left["query"],
                        "right_query": right["query"],
                        "char_bigram_jaccard": round(char_similarity, 6),
                        "token_jaccard": round(token_jaccard, 6),
                        "similarity": round(similarity, 6),
                    }
                )
    pairs.sort(key=lambda pair: (-pair["similarity"], pair["left_id"], pair["right_id"]))
    return pairs


# 词面相似度抓不到、但同主题/同知识点可能构成近重复的人工复核提示。
MANUAL_TOPIC_OVERLAP_NOTES = [
    {
        "ids": ["q03", "q52"],
        "topic": "LangGraph Reducer 定义/合并机制",
        "note": "两题都围绕 Reducer 的定义与 State 合并机制；词面相似度低，但是否近重复需 owner 结合 gold 判断。",
    },
    {
        "ids": ["q18", "q53"],
        "topic": "父子索引重复父块处理",
        "note": "q18 问同属父块的多个子块会出现什么问题，q53 问命中多个子块后如何处理；语义高度相关，需 owner 判断是否保留两题。",
    },
    {
        "ids": ["q01", "q02"],
        "topic": "BM25 参数默认值/范围模板同构",
        "note": "仅参数名不同（k1/b），属于同模板近重复候选。",
    },
    {
        "ids": ["q05", "q19"],
        "topic": "Chroma HNSW 参数作用模板同构",
        "note": "分别问 M 与 search_ef 的作用，属于同模板近重复候选。",
    },
    {
        "ids": ["q20", "q45", "q47"],
        "topic": "Recall@K / Hit@K / Context Recall 区分",
        "note": "q45/q47 词面相似度较高；与 q20 共享 Recall@K 主题，需 owner 确认是否合并或保留。",
    },
]


def _mean(values: Sequence[float]) -> float:
    return round(statistics.fmean(values), 6) if values else 0.0


def _median(values: Sequence[float]) -> float:
    return round(statistics.median(values), 6) if values else 0.0


def summarize_lexical(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    coverages = [row["lexical"]["query_token_coverage"] for row in rows]
    jaccards = [row["lexical"]["token_jaccard"] for row in rows]
    buckets = Counter(row["lexical"]["overlap_bucket"] for row in rows)
    hints = Counter(row["lexical"]["lexical_anchor_hint"] for row in rows)
    entity_anchor = sum(1 for row in rows if row["lexical"]["has_key_entity_anchor"])
    return {
        "count": len(rows),
        "query_token_coverage_mean": _mean(coverages),
        "query_token_coverage_median": _median(coverages),
        "query_token_coverage_min": round(min(coverages), 6) if coverages else 0.0,
        "query_token_coverage_max": round(max(coverages), 6) if coverages else 0.0,
        "token_jaccard_mean": _mean(jaccards),
        "overlap_buckets": {
            bucket: buckets.get(bucket, 0)
            for bucket in ("zero", "low", "medium", "high")
        },
        "anchor_hints": {
            hint: hints.get(hint, 0)
            for hint in (
                "strong_lexical_anchor",
                "partial_lexical_anchor",
                "no_lexical_anchor",
            )
        },
        "key_entity_anchor_count": entity_anchor,
        "key_entity_anchor_rate": round(entity_anchor / len(rows), 6) if rows else 0.0,
    }


def build_audit(
    dataset: Mapping[str, Any],
    notes_dir: Path | str,
    *,
    chunk_size: int = 500,
    chunk_overlap: int = 60,
) -> dict[str, Any]:
    notes_path = Path(notes_dir)
    notes = {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(notes_path.glob("*.md"))
    }
    questions = [normalize_governed_item(item) for item in dataset.get("questions", [])]
    validation_errors = validate_governed_questions(
        questions,
        notes_path,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )
    split_leakage_errors = validate_split_leakage(questions)
    dev_isolation = validate_dev_frozen_isolation(questions)

    rows: list[dict[str, Any]] = []
    for item in questions:
        evidence = item_evidence(item)
        traces = _trace_item(item, notes)
        gold_texts = [entry["span"] for entry in evidence]
        lexical = lexical_metrics(str(item["query"]), gold_texts)
        row = {
            "id": item["id"],
            "split": item["split"],
            "query": item["query"],
            "answerability": item["answerability"],
            "query_type": item["query_type"],
            "legacy_type": item.get("legacy_type"),
            "review_status": item["review_status"],
            "reviewed_by": item.get("reviewed_by"),
            "reviewed_at": item.get("reviewed_at"),
            "review_scope": item.get("review_scope"),
            "review_basis": item.get("review_basis"),
            "gold": evidence,
            "gold_trace": traces,
            "lexical": lexical,
            "answerability_basis": item.get("answerability_basis"),
            "missing_aspects": item.get("missing_aspects", []),
            "reference_answer": item.get("reference_answer"),
            "audit_hint": (
                "lexical metrics are hints only; query_type/answerability require owner review"
            ),
        }
        rows.append(row)

    by_split = Counter(row["split"] for row in rows)
    by_answerability = Counter(row["answerability"] for row in rows)
    by_query_type = Counter(row["query_type"] for row in rows)
    by_legacy_type = Counter(row["legacy_type"] for row in rows if row["legacy_type"])
    by_review_status = Counter(row["review_status"] for row in rows)
    by_source = Counter(
        evidence["file"]
        for row in rows
        for evidence in row["gold"]
        if evidence.get("file")
    )
    frozen_rows = [row for row in rows if row["split"] == "frozen"]
    frozen_review = {
        "count": len(frozen_rows),
        "ids": [row["id"] for row in frozen_rows],
        "review_status_counts": {
            status: sum(1 for row in frozen_rows if row["review_status"] == status)
            for status in sorted({row["review_status"] for row in frozen_rows})
        },
        "reviewed_by": sorted(
            {
                str(row["reviewed_by"])
                for row in frozen_rows
                if str(row.get("reviewed_by") or "").strip()
            }
        ),
        "reviewed_at": sorted(
            {
                str(row["reviewed_at"])
                for row in frozen_rows
                if str(row.get("reviewed_at") or "").strip()
            }
        ),
        "review_scopes": sorted(
            {
                str(row["review_scope"])
                for row in frozen_rows
                if str(row.get("review_scope") or "").strip()
            }
        ),
        "review_bases": sorted(
            {
                str(row["review_basis"])
                for row in frozen_rows
                if str(row.get("review_basis") or "").strip()
            }
        ),
        "answerability_counts": {
            value: sum(1 for row in frozen_rows if row["answerability"] == value)
            for value in ("answerable", "partial", "unanswerable")
        },
        "query_type_counts": {
            value: sum(1 for row in frozen_rows if row["query_type"] == value)
            for value in (
                "keyword",
                "paraphrase",
                "multi_hop",
                "mixed",
                "partial",
                "unanswerable",
            )
        },
    }

    rows_by_legacy_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rows_by_query_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("legacy_type"):
            rows_by_legacy_type[row["legacy_type"]].append(row)
        rows_by_query_type[row["query_type"]].append(row)

    legacy_rows = [row for row in rows if row["split"] == "legacy"]
    # 旧标签为 semantic 但词面锚点强/弱/无的分布：仅作偏差提示，不自动改标签。
    legacy_type_anchor_crosstab: dict[str, dict[str, int]] = {}
    for legacy_type in ("keyword", "semantic", "both"):
        bucket = Counter()
        for row in rows_by_legacy_type.get(legacy_type, []):
            bucket[row["lexical"]["lexical_anchor_hint"]] += 1
        legacy_type_anchor_crosstab[legacy_type] = {
            hint: bucket.get(hint, 0)
            for hint in (
                "strong_lexical_anchor",
                "partial_lexical_anchor",
                "no_lexical_anchor",
            )
        }

    semantic_rows = rows_by_legacy_type.get("semantic", [])
    semantic_strong_anchor = [
        row["id"]
        for row in semantic_rows
        if row["lexical"]["lexical_anchor_hint"] == "strong_lexical_anchor"
    ]
    semantic_no_anchor = [
        row["id"]
        for row in semantic_rows
        if row["lexical"]["lexical_anchor_hint"] == "no_lexical_anchor"
    ]

    exact_duplicates: list[dict[str, Any]] = []
    by_normalized_query: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        key = re.sub(r"[\s\W_]+", "", str(row["query"]).lower())
        by_normalized_query[key].append(row["id"])
    for ids in by_normalized_query.values():
        if len(ids) > 1:
            exact_duplicates.append({"ids": ids, "normalized_query": key})

    near_duplicates = find_near_duplicate_pairs(questions)
    related_template_pairs = [
        pair
        for pair in find_near_duplicate_pairs(
            questions, threshold=RELATED_TEMPLATE_THRESHOLD
        )
        if pair["similarity"] < NEAR_DUPLICATE_THRESHOLD
    ]

    source_coverage = {
        "notes_files_total": len(notes),
        "notes_files_covered": len([name for name in notes if by_source.get(name, 0) > 0]),
        "notes_files_uncovered": sorted(
            name for name in notes if by_source.get(name, 0) == 0
        ),
        "by_gold_file": dict(sorted(by_source.items(), key=lambda pair: (-pair[1], pair[0]))),
        "question_counts_by_file": {
            name: by_source.get(name, 0) for name in sorted(notes)
        },
    }
    legacy_source = Counter(
        evidence["file"]
        for row in legacy_rows
        for evidence in row["gold"]
        if evidence.get("file")
    )
    legacy_source_coverage = {
        "by_gold_file": dict(
            sorted(legacy_source.items(), key=lambda pair: (-pair[1], pair[0]))
        ),
        "question_counts_by_file": {
            name: legacy_source.get(name, 0) for name in sorted(notes)
        },
        "notes_files_covered": len(
            [name for name in notes if legacy_source.get(name, 0) > 0]
        ),
        "notes_files_total": len(notes),
    }
    legacy_answerability = Counter(row["answerability"] for row in legacy_rows)
    legacy_lexical_summary = summarize_lexical(legacy_rows)

    summary = {
        "total_questions": len(rows),
        "by_split": {split: by_split.get(split, 0) for split in ("legacy", "dev", "frozen")},
        "by_answerability": {
            value: by_answerability.get(value, 0)
            for value in ("answerable", "partial", "unanswerable")
        },
        "by_query_type": {
            value: by_query_type.get(value, 0)
            for value in (
                "keyword",
                "paraphrase",
                "multi_hop",
                "mixed",
                "partial",
                "unanswerable",
            )
        },
        "by_legacy_type": {
            value: by_legacy_type.get(value, 0)
            for value in ("keyword", "semantic", "both")
        },
        "by_review_status": {
            value: by_review_status.get(value, 0)
            for value in (
                "legacy_unreviewed",
                "candidate",
                "review_pending",
                "human_reviewed",
                "machine_reviewed",
                "dev_unreviewed",
                "rejected",
            )
        },
        "source_coverage": source_coverage,
        "frozen_review": frozen_review,
        "legacy": {
            "total": len(legacy_rows),
            "by_answerability": {
                value: legacy_answerability.get(value, 0)
                for value in ("answerable", "partial", "unanswerable")
            },
            "source_coverage": legacy_source_coverage,
            "lexical": legacy_lexical_summary,
        },
        "lexical_overall": summarize_lexical(rows),
        "lexical_by_legacy_type": {
            legacy_type: summarize_lexical(rows_by_legacy_type.get(legacy_type, []))
            for legacy_type in ("keyword", "semantic", "both")
        },
        "lexical_by_query_type": {
            query_type: summarize_lexical(rows_by_query_type.get(query_type, []))
            for query_type in (
                "keyword",
                "paraphrase",
                "multi_hop",
                "mixed",
                "partial",
                "unanswerable",
            )
        },
        "legacy_type_anchor_crosstab": legacy_type_anchor_crosstab,
        "legacy_label_flags": {
            "semantic_with_strong_lexical_anchor": sorted(semantic_strong_anchor),
            "semantic_with_no_lexical_anchor": sorted(semantic_no_anchor),
            "note": (
                "词面重合/实体重合只是可复现提示，不能自动把某题认定为语义题；"
                "旧 semantic 标签是否成立需 owner 人工复核。"
            ),
        },
        "exact_duplicate_queries": exact_duplicates,
        "near_duplicate_pairs": near_duplicates,
        "near_duplicate_threshold": NEAR_DUPLICATE_THRESHOLD,
        "related_template_threshold": RELATED_TEMPLATE_THRESHOLD,
        "related_template_pairs": related_template_pairs,
        "manual_topic_overlap_notes": MANUAL_TOPIC_OVERLAP_NOTES,
        "validation_errors": validation_errors,
        "split_leakage_errors": split_leakage_errors,
        "dev_isolation": dev_isolation,
        "legacy_question_count": len(legacy_rows),
    }

    return {
        "schema_version": AUDIT_SCHEMA_VERSION,
        "audit_version": AUDIT_VERSION,
        "dataset_version": dataset.get("dataset_version", "unversioned"),
        "dataset_sha256": dataset_sha256(questions),
        "tokenization": TOKENIZATION_SPEC,
        "summary": summary,
        "questions": rows,
    }


def _escape_cell(value: Any) -> str:
    text = str(value)
    return text.replace("|", "\\|").replace("\n", "<br>")


def _gold_display(row: Mapping[str, Any]) -> str:
    if not row["gold"]:
        return "（无 gold：不可回答）"
    parts: list[str] = []
    for evidence, trace in zip(row["gold"], row["gold_trace"]):
        line = trace.get("line_start")
        line_end = trace.get("line_end")
        location = (
            f"L{line}" if line == line_end else f"L{line}-L{line_end}"
        ) if line else "?"
        parts.append(f"{evidence['file']}:{location} :: {evidence['span']}")
    return "<br>".join(parts)


def render_review_checklist(audit: Mapping[str, Any]) -> str:
    rows = audit["questions"]
    non_legacy_rows = [row for row in rows if row["split"] != "legacy"]
    legacy_rows = [row for row in rows if row["split"] == "legacy"]
    pending_rows = [row for row in rows if row["review_status"] != "human_reviewed"]
    pending_new_rows = [
        row for row in non_legacy_rows if row["review_status"] != "human_reviewed"
    ]
    reviewed_rows = [row for row in rows if row["review_status"] == "human_reviewed"]
    summary = audit["summary"]
    frozen_review = summary.get("frozen_review", {})
    frozen_reviewers = ", ".join(frozen_review.get("reviewed_by", [])) or "—"
    frozen_review_dates = ", ".join(frozen_review.get("reviewed_at", [])) or "—"
    dev_count = summary["by_split"].get("dev", 0)
    lines: list[str] = [
        "# 题集人工复核清单（Owner Review Checklist）",
        "",
        f"- 数据版本：`{audit['dataset_version']}`（dataset_sha256 `{audit['dataset_sha256'][:16]}…`）",
        f"- 题目总数：{summary['total_questions']}；"
        f"legacy {summary['by_split']['legacy']}，dev {summary['by_split']['dev']}，"
        f"frozen {summary['by_split']['frozen']}",
        f"- Owner 已确认（`human_reviewed`）：**{len(reviewed_rows)}** 条"
        f"（frozen {summary['by_split']['frozen']} 条；reviewed_by `{frozen_reviewers}`；"
        f"reviewed_at `{frozen_review_dates}`；确认方式为整体确认，非逐题逐字段重审）",
        f"- 待 owner 人工确认（非 `human_reviewed`）：**{len(pending_rows)}** 条"
        f"（其中新候选 {len(pending_new_rows)} 条；frozen 当前 {summary['by_split']['frozen']} 条；"
        "legacy 60 条保持 `legacy_unreviewed`，本次不重审）",
        "- **重要**：自动 schema/词面/引用校验只是 worker 自动检查，不等于 owner 人工审核。"
        "本次 32 条新候选由 owner 整体确认后冻结；后续任何未经 owner 确认的候选不得标为 "
        "`human_reviewed`，也不得进入最终 frozen 指标。",
        "- gold 溯源格式：`文件名:行号 :: 原文片段`；所有片段均已由脚本检查必须逐字出现在 notes 原文中。",
        "",
        f"## A. 新候选与冻结题（split != legacy；当前 frozen {summary['by_split']['frozen']}、dev {dev_count}）",
        "",
        "| id | query | query_type | answerability | gold / 原文溯源 | 依据（partial/unanswerable 必填） | split | review_status | reviewed_by | reviewed_at | 复核依据 / owner 决定 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in non_legacy_rows:
        basis = str(row.get("answerability_basis") or "").strip()
        if row.get("missing_aspects"):
            missing_text = "；".join(row["missing_aspects"])
            if basis:
                basis = basis.rstrip("。；") + "；缺失部分：" + missing_text
            else:
                basis = "缺失部分：" + missing_text
        review_basis = str(row.get("review_basis") or "").strip()
        if row["review_status"] == "human_reviewed" and review_basis:
            owner_decision = review_basis
        elif row["review_status"] in {"machine_reviewed", "dev_unreviewed"}:
            owner_decision = "仅机器/开发集校验，待 owner 人工复核"
        else:
            owner_decision = "待填写"
        reviewed_by = str(row.get("reviewed_by") or "").strip() or "—"
        reviewed_at = str(row.get("reviewed_at") or "").strip() or "—"
        lines.append(
            "| "
            + " | ".join(
                [
                    _escape_cell(row["id"]),
                    _escape_cell(row["query"]),
                    _escape_cell(row["query_type"]),
                    _escape_cell(row["answerability"]),
                    _escape_cell(_gold_display(row)),
                    _escape_cell(basis or "—"),
                    _escape_cell(row["split"]),
                    _escape_cell(row["review_status"]),
                    _escape_cell(reviewed_by),
                    _escape_cell(reviewed_at),
                    _escape_cell(owner_decision),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
            "## B. Legacy 60 题历史基线（review_status: `legacy_unreviewed`）",
            "",
            "| id | query | 旧标签 legacy_type | 审计词面锚点提示 | 建议类型 query_type | 建议 answerability | 建议 gold / 原文溯源 | review_status |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in legacy_rows:
        lexical = row["lexical"]
        hint = (
            f"{lexical['lexical_anchor_hint']} "
            f"(coverage={lexical['query_token_coverage']:.2f}, "
            f"entity={lexical['matched_key_entity_count']})"
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    _escape_cell(row["id"]),
                    _escape_cell(row["query"]),
                    _escape_cell(row["legacy_type"]),
                    _escape_cell(hint),
                    _escape_cell(row["query_type"]),
                    _escape_cell(row["answerability"]),
                    _escape_cell(_gold_display(row)),
                    _escape_cell(row["review_status"]),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
        "## C. Owner 复核操作约定",
        "",
        "1. 本次 `c01`–`c32` 已由 owner 整体确认并冻结为 `frozen`（`reviewed_by=Vilin-G`、"
        "`reviewed_at=2026-12-30`）；该确认是整体确认，不等于对 legacy 60 的逐题重审。",
        "2. legacy 60 条继续保留 `split=legacy`、`review_status=legacy_unreviewed`；"
        "如未来要将其纳入冻结，仍需 owner 人工复核并修改复核状态。",
        "3. 后续新增候选需复核 query、类型、answerability、gold 原文与依据；"
        "确认后在 `eval/questions_governed.json` 中设置 `review_status=human_reviewed`、"
        "`reviewed_by`、`reviewed_at`、`review_basis`，再把纳入最终验收的条目 `split` 改为 `frozen`。",
        f"4. 参数/检索方案只能在 `dev` 上调整；当前 `dev` 共 {dev_count} 条"
        "（worker 生成/机器校验，非 owner 人工审核），仅用于开发迭代，不得计入 `frozen` 最终验收；"
        "不得直接拿 `frozen` 调参（详见 `eval/FREEZE_RULES.md`）。",
    ]
    )
    return "\n".join(lines) + "\n"


def render_audit_report(audit: Mapping[str, Any]) -> str:
    summary = audit["summary"]
    tokenization = audit["tokenization"]
    frozen_review = summary.get("frozen_review", {})
    frozen_review_bases = "；".join(frozen_review.get("review_bases", [])) or "—"
    lines: list[str] = [
        "# LLM Compass 题集审计报告",
        "",
        f"- 审计版本：`{audit['audit_version']}`",
        f"- 数据版本：`{audit['dataset_version']}`（dataset_sha256 `{audit['dataset_sha256']}`）",
        f"- 题目总数：{summary['total_questions']} "
        f"(legacy {summary['by_split']['legacy']}, dev {summary['by_split']['dev']}, frozen {summary['by_split']['frozen']})",
        f"- 自动 schema/gold 校验错误数：{len(summary['validation_errors'])}",
        f"- split 隔离校验错误数：{len(summary.get('split_leakage_errors', []))}",
        "",
        "## 1. 审计口径（可复现）",
        "",
        f"- 中文分词：`{tokenization['tokenizer']}`；`{tokenization['content_token_filter']}`。",
        f"- 关键实体：{tokenization['key_entity_rule']}。",
        f"- 词面重合定义：`{tokenization['lexical_overlap_fields']}`。",
        f"- 重合分桶：`{tokenization['overlap_buckets']}`。",
        "- 说明：词面/实体重合与近重复相似度只是提示信号，**不能自动宣称某题是语义题**，"
        "也不能替代 owner 人工复核；本报告只提供可复现的审计事实。",
        "",
        "## 2. 分布",
        "",
        "### 2.1 Legacy 60 题基线分布",
        "",
        f"- 总数：{summary['legacy']['total']}；可回答标签：{summary['legacy']['by_answerability']}",
        f"- 旧题型分布：{summary['by_legacy_type']}",
        "",
        "| 来源文件 | legacy gold 出现题数 |",
        "| --- | ---: |",
    ]
    for file_name, count in summary["legacy"]["source_coverage"]["by_gold_file"].items():
        lines.append(f"| {file_name} | {count} |")
    lines.extend(
        [
            "",
            "### 2.2 全量治理题集可回答标签分布",
            "",
            "| answerability | 数量 |",
            "| --- | ---: |",
        ]
    )
    for key, value in summary["by_answerability"].items():
        lines.append(f"| {key} | {value} |")
    lines.extend(
        [
            "",
            "### 2.3 题型/拆分/复核状态分布",
            "",
            "| 维度 | 分布 |",
            "| --- | --- |",
            f"| split | {summary['by_split']} |",
            f"| query_type | {summary['by_query_type']} |",
            f"| legacy_type（原 60 题） | {summary['by_legacy_type']} |",
            f"| review_status | {summary['by_review_status']} |",
            f"| frozen reviewed_by | {frozen_review.get('reviewed_by')} |",
            f"| frozen reviewed_at | {frozen_review.get('reviewed_at')} |",
            f"| frozen 复核口径 | {frozen_review.get('review_scopes')} |",
            "",
            "### 2.4 来源文档覆盖（治理题集全部 gold）",
            "",
            f"- 覆盖笔记文档：{summary['source_coverage']['notes_files_covered']}/"
            f"{summary['source_coverage']['notes_files_total']}；"
            f"未覆盖：{summary['source_coverage']['notes_files_uncovered'] or '无'}",
            "",
            "| 来源文件 | gold 出现题数 |",
            "| --- | ---: |",
        ]
    )
    for file_name, count in summary["source_coverage"]["by_gold_file"].items():
        lines.append(f"| {file_name} | {count} |")

    lines.extend(
        [
            "",
            "## 3. 词面重合与关键实体审计",
            "",
            "### 3.1 按旧标签（legacy_type）分层",
            "",
            "| legacy_type | 题数 | query 词覆盖率均值 | 中位数 | zero/low/medium/high | 强/部分/无锚点 | 实体锚点题数 |",
            "| --- | ---: | ---: | ---: | --- | --- | ---: |",
        ]
    )
    for legacy_type, stats in summary["lexical_by_legacy_type"].items():
        if not stats["count"]:
            continue
        buckets = stats["overlap_buckets"]
        hints = stats["anchor_hints"]
        lines.append(
            f"| {legacy_type} | {stats['count']} | {stats['query_token_coverage_mean']:.3f} | "
            f"{stats['query_token_coverage_median']:.3f} | "
            f"{buckets['zero']}/{buckets['low']}/{buckets['medium']}/{buckets['high']} | "
            f"{hints['strong_lexical_anchor']}/{hints['partial_lexical_anchor']}/{hints['no_lexical_anchor']} | "
            f"{stats['key_entity_anchor_count']} ({stats['key_entity_anchor_rate']:.1%}) |"
        )

    lines.extend(
        [
            "",
            "### 3.2 按治理 query_type 分层",
            "",
            "| query_type | 题数 | query 词覆盖率均值 | zero/low/medium/high | 强/部分/无锚点 | 实体锚点题数 |",
            "| --- | ---: | ---: | --- | --- | ---: |",
        ]
    )
    for query_type, stats in summary["lexical_by_query_type"].items():
        if not stats["count"]:
            continue
        buckets = stats["overlap_buckets"]
        hints = stats["anchor_hints"]
        lines.append(
            f"| {query_type} | {stats['count']} | {stats['query_token_coverage_mean']:.3f} | "
            f"{buckets['zero']}/{buckets['low']}/{buckets['medium']}/{buckets['high']} | "
            f"{hints['strong_lexical_anchor']}/{hints['partial_lexical_anchor']}/{hints['no_lexical_anchor']} | "
            f"{stats['key_entity_anchor_count']} |"
        )

    lines.extend(
        [
            "",
            "### 3.3 Legacy 旧标签 × 词面锚点交叉（仅提示）",
            "",
            "| legacy_type | strong_lexical_anchor | partial_lexical_anchor | no_lexical_anchor |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for legacy_type, hints in summary["legacy_type_anchor_crosstab"].items():
        lines.append(
            f"| {legacy_type} | {hints['strong_lexical_anchor']} | "
            f"{hints['partial_lexical_anchor']} | {hints['no_lexical_anchor']} |"
        )
    flags = summary["legacy_label_flags"]
    lines.extend(
        [
            "",
            f"- 旧 `semantic` 标签中带强词面锚点的题号（提示，不自动改标签）："
            f"{', '.join(flags['semantic_with_strong_lexical_anchor']) or '无'}",
            f"- 旧 `semantic` 标签中无词面锚点的题号："
            f"{', '.join(flags['semantic_with_no_lexical_anchor']) or '无'}",
            "- 结论提示：如果旧 `semantic` 题仍大量共享问题词/实体，旧题集对关键词检索存在锚定偏差；"
            "但是否语义改写仍需人工判断，且当前离线向量后端本身是词特征哈希，不是语义模型。",
            "",
            "## 4. 近重复题审计",
            "",
            f"- 精确重复 query：{summary['exact_duplicate_queries'] or '未发现'}",
            f"- 近重复阈值：query 字符二元组 Jaccard 或 token Jaccard ≥ `{summary['near_duplicate_threshold']}`",
            "",
        ]
    )
    near_pairs = summary["near_duplicate_pairs"]
    if near_pairs:
        lines.extend(
            [
                "| 题号 A | 题号 B | char_bigram_jaccard | token_jaccard | 相似度 |",
                "| --- | --- | ---: | ---: | ---: |",
            ]
        )
        for pair in near_pairs:
            lines.append(
                f"| {pair['left_id']} | {pair['right_id']} | "
                f"{pair['char_bigram_jaccard']:.3f} | {pair['token_jaccard']:.3f} | "
                f"{pair['similarity']:.3f} |"
            )
    else:
        lines.append("- 未发现超过阈值的明显近重复题。")
    related_pairs = summary.get("related_template_pairs", [])
    if related_pairs:
        lines.extend(
            [
                "",
                f"同模板/同主题相似候选（阈值 `{summary.get('related_template_threshold')}`，"
                "低于严格近重复阈值，仅提示 owner 复核）：",
                "",
                "| 题号 A | 题号 B | 相似度 |",
                "| --- | --- | ---: |",
            ]
        )
        for pair in related_pairs:
            lines.append(
                f"| {pair['left_id']} | {pair['right_id']} | {pair['similarity']:.3f} |"
            )
    manual_notes = summary.get("manual_topic_overlap_notes", [])
    if manual_notes:
        lines.extend(["", "人工复核关注的主题重叠（非自动判定）：", ""])
        for note in manual_notes:
            lines.append(
                f"- `{', '.join(note['ids'])}`（{note['topic']}）：{note['note']}"
            )
    lines.extend(
        [
            "- 说明：近重复检测也是算法提示；低相似度的同主题题（例如同一概念的不同问法）"
            "仍需 owner 结合原始 notes 人工判断语义是否重叠。",
            "",
            "## 5. 结论与冻结状态",
            "",
            f"- 原 60 题仍全部保留为 legacy 历史基线（`review_status=legacy_unreviewed`，未重审）；"
            f"其中可回答标签：{summary['legacy']['by_answerability']}。",
            f"- 治理题集全量可回答标签：{summary['by_answerability']}（含冻结的新候选）。",
            f"- frozen 当前 {summary['by_split']['frozen']} 条；review_status："
            f"{frozen_review.get('review_status_counts')}；reviewed_by："
            f"{frozen_review.get('reviewed_by')}；reviewed_at：{frozen_review.get('reviewed_at')}；"
            f"answerability：{frozen_review.get('answerability_counts')}。",
            f"- owner 确认依据：{frozen_review_bases}",
            f"- dev 当前 {summary['by_split']['dev']} 条（review_status："
            f"{summary['by_review_status'].get('machine_reviewed', 0)} machine_reviewed / "
            f"{summary['by_review_status'].get('dev_unreviewed', 0)} dev_unreviewed）；"
            "dev 为 worker 基于 notes 构造并通过自动校验的开发集，**不是 owner 人工审核**，"
            "只用于迭代与调参，不进入 frozen 最终验收。",
            f"- dev/frozen 隔离检查：错误数 {len(summary.get('dev_isolation', {}).get('errors', []))}，"
            f"shared_id={len(summary.get('dev_isolation', {}).get('shared_ids', []))}，"
            f"shared_gold={summary.get('dev_isolation', {}).get('shared_gold_count', 0)}，"
            f"shared_query={len(summary.get('dev_isolation', {}).get('shared_queries', []))}，"
            f"最大跨 split query 相似度 {summary.get('dev_isolation', {}).get('max_query_similarity', 0.0)}。",
            "- 本次整体确认不包含 legacy 60 的逐题重审；legacy 旧 `semantic` 标签是否需重标仍待 owner 决定。",
            "- 逐题机器可读数据见 `eval/audit/per_question.json`；人工复核表格见 "
            "`eval/audit/REVIEW_CHECKLIST.md`；分层检索基线见 `eval/audit/STRATIFIED_BASELINE.md`。",
            "- 冻结后的正式验收基线（离线检索静态规则口径，未运行真实生成模型，不伪造拒答结果）"
            "见 `eval/audit/STRATIFIED_BASELINE.md` / `eval/audit/stratified_baseline.json`；"
            "冻结记录见 `eval/audit/FREEZE_RECORD.md`。",
        ]
    )
    return "\n".join(lines) + "\n"


def render_freeze_record(audit: Mapping[str, Any]) -> str:
    summary = audit["summary"]
    frozen_review = summary.get("frozen_review", {})
    frozen_ids = ", ".join(frozen_review.get("ids", [])) or "无"
    review_bases = "；".join(frozen_review.get("review_bases", [])) or "—"
    lines = [
        "# 题集冻结记录（Freeze Record）",
        "",
        f"- 数据版本：`{audit['dataset_version']}`",
        f"- dataset_sha256：`{audit['dataset_sha256']}`",
        f"- 冻结题数：**{frozen_review.get('count', 0)}**（{frozen_ids}）",
        f"- 可回答标签分布：{frozen_review.get('answerability_counts')}",
        f"- 题型分布：{frozen_review.get('query_type_counts')}",
        f"- review_status 分布：{frozen_review.get('review_status_counts')}",
        f"- reviewed_by：{frozen_review.get('reviewed_by')}",
        f"- reviewed_at：{frozen_review.get('reviewed_at')}",
        f"- review_scope：{frozen_review.get('review_scopes')}",
        f"- 整体确认依据：{review_bases}",
        "- 确认范围：仅 `c01`–`c32` 新候选，属于 owner 整体确认（holistic confirmation），"
        "不等同于逐题逐字段人工重审；不包含 legacy 60 的逐题重审。",
        f"- 自动校验证据：schema/gold 原文/chunk 校验错误数 "
        f"{len(summary['validation_errors'])}，split 隔离校验错误数 "
        f"{len(summary.get('split_leakage_errors', []))}；"
        "自动校验只作冻结前技术前置，不替代 owner 人工确认。",
        f"- legacy 状态：{summary['legacy']['total']} 条全部保持 `split=legacy`、"
        "`review_status=legacy_unreviewed`，未标 `human_reviewed`。",
        f"- dev 状态：当前 {summary['by_split']['dev']} 条（"
        + ", ".join(
            f"{key}={value}"
            for key, value in summary["by_review_status"].items()
            if key in {"machine_reviewed", "dev_unreviewed"} and value
        )
        + "）；dev 为 worker 生成/自动校验，不是 owner 人工审核，"
        "仅用于开发迭代，不进入 frozen 最终验收，不得拿 frozen 调参。",
        f"- dev/frozen 隔离检查：{'通过' if summary.get('dev_isolation', {}).get('isolated') else '失败'}；"
        f"最大跨 split query 相似度 {summary.get('dev_isolation', {}).get('max_query_similarity', 0.0)}"
        f"（阈值 {summary.get('dev_isolation', {}).get('near_duplicate_threshold', SPLIT_LEAK_THRESHOLD)}）。",
        "- 冻结后使用规则：frozen 只用于最终验收；每次验收报告记录 commit、dataset_sha256、"
        "嵌入后端/模型版本与固定参数；不得根据 frozen 结果反复改题或调参。",
        "- 指标口径边界：当前离线基线仅覆盖检索静态规则（`hash-embed-v1`），"
        "不运行 LLM grade/生成；partial/unanswerable 的生成式拒答结果标注“未评测”，不伪造。",
        "- 相关产物：`eval/audit/REVIEW_CHECKLIST.md`、`eval/audit/review_checklist.json`、"
        "`eval/audit/per_question.json`、`eval/audit/STRATIFIED_BASELINE.md`、"
        "`eval/audit/stratified_baseline.json`。",
    ]
    return "\n".join(lines) + "\n"


def build_review_checklist_json(audit: Mapping[str, Any]) -> dict[str, Any]:
    rows = []
    for row in audit["questions"]:
        rows.append(
            {
                "id": row["id"],
                "split": row["split"],
                "query": row["query"],
                "suggested_query_type": row["query_type"],
                "suggested_answerability": row["answerability"],
                "suggested_gold": row["gold"],
                "gold_trace": row["gold_trace"],
                "legacy_type": row.get("legacy_type"),
                "lexical_anchor_hint": row["lexical"]["lexical_anchor_hint"],
                "lexical_overlap": {
                    "query_token_coverage": row["lexical"]["query_token_coverage"],
                    "token_jaccard": row["lexical"]["token_jaccard"],
                    "key_entity_recall": row["lexical"]["key_entity_recall"],
                    "matched_key_entities": row["lexical"]["matched_key_entities"],
                },
                "answerability_basis": row.get("answerability_basis"),
                "missing_aspects": row.get("missing_aspects", []),
                "reference_answer": row.get("reference_answer"),
                "review_status": row["review_status"],
                "reviewed_by": row.get("reviewed_by"),
                "reviewed_at": row.get("reviewed_at"),
                "review_scope": row.get("review_scope"),
                "review_basis": row.get("review_basis"),
            }
        )
    pending = [row for row in rows if row["review_status"] != "human_reviewed"]
    frozen = [row for row in rows if row["split"] == "frozen"]
    return {
        "schema_version": "llm-compass-review-checklist-v1",
        "dataset_version": audit["dataset_version"],
        "dataset_sha256": audit["dataset_sha256"],
        "split_counts": audit["summary"]["by_split"],
        "review_status_counts": audit["summary"]["by_review_status"],
        "frozen_review": audit["summary"].get("frozen_review", {}),
        "frozen_count": len(frozen),
        "frozen_ids": [row["id"] for row in frozen],
        "pending_human_review_count": len(pending),
        "pending_ids": [row["id"] for row in pending],
        "items": rows,
    }
