"""评测题集治理 schema：版本化字段、校验、迁移与 split 隔离检查。

旧的 ``eval/questions.json`` 保持只读的 60 题历史基线格式不变；
新的治理题集（``eval/questions_governed.json``）使用本模块定义的 v3
schema，同时提供从旧格式迁移到 canonical 格式的显式适配函数。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

SCHEMA_VERSION = "llm-compass-question-set-v3"
AUDIT_SCHEMA_VERSION = "llm-compass-audit-v1"

ANSWERABILITY_VALUES = ("answerable", "partial", "unanswerable")
QUERY_TYPES = (
    "keyword",
    "paraphrase",
    "multi_hop",
    "mixed",
    "unanswerable",
    "partial",
)
SPLIT_VALUES = ("legacy", "dev", "frozen")
REVIEW_STATUSES = (
    "legacy_unreviewed",
    "candidate",
    "review_pending",
    "human_reviewed",
    "machine_reviewed",
    "dev_unreviewed",
    "rejected",
)
EXPECTED_BEHAVIORS = ("answer", "partial_answer", "refuse")
LEGACY_TYPES = ("keyword", "semantic", "both")

EXPECTED_BEHAVIOR_BY_ANSWERABILITY = {
    "answerable": "answer",
    "partial": "partial_answer",
    "unanswerable": "refuse",
}

REQUIRED_FIELDS = (
    "id",
    "query",
    "answerability",
    "query_type",
    "gold",
    "split",
    "review_status",
)

# legacy type -> canonical query_type 的显式迁移映射。
# 注意：字段迁移不等于人工确认；legacy 条目仍带 review_status=legacy_unreviewed。
LEGACY_TYPE_MIGRATION = {
    "keyword": "keyword",
    "semantic": "paraphrase",
    "both": "mixed",
}

_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def normalize_query_text(text: str) -> str:
    """用于重复/泄漏检测的归一化：小写、去空白与标点。"""

    return _PUNCT_RE.sub("", str(text).lower())


def _char_bigrams(text: str) -> set[str]:
    normalized = normalize_query_text(text)
    if len(normalized) < 2:
        return {normalized} if normalized else set()
    return {normalized[i : i + 2] for i in range(len(normalized) - 1)}


def query_similarity(left: str, right: str) -> float:
    """归一化后的字符二元组 Jaccard 相似度（0~1），用于近似重复提示/隔离。"""

    a = _char_bigrams(left)
    b = _char_bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def normalize_governed_item(item: Mapping[str, Any]) -> dict[str, Any]:
    """把旧格式/半旧格式条目显式迁移为 canonical v3 字段，保留原字段。"""

    migrated = dict(item)
    if not migrated.get("query") and migrated.get("question"):
        migrated["query"] = migrated["question"]

    if "gold" not in migrated:
        gold_file = migrated.get("gold_file")
        gold_span = migrated.get("gold_span")
        if gold_file and gold_span:
            migrated["gold"] = [{"file": gold_file, "span": gold_span}]
        else:
            migrated["gold"] = []

    normalized_gold: list[dict[str, Any]] = []
    raw_gold = migrated.get("gold", [])
    if isinstance(raw_gold, list):
        for entry in raw_gold:
            if not isinstance(entry, Mapping):
                normalized_gold.append(dict(entry) if isinstance(entry, Mapping) else {"file": "", "span": ""})
                continue
            gold_entry = dict(entry)
            if "file" not in gold_entry and gold_entry.get("gold_file"):
                gold_entry["file"] = gold_entry["gold_file"]
            if "span" not in gold_entry and gold_entry.get("gold_span"):
                gold_entry["span"] = gold_entry["gold_span"]
            normalized_gold.append(gold_entry)
    migrated["gold"] = normalized_gold

    legacy_type = migrated.get("legacy_type") or migrated.get("type")
    if legacy_type is not None:
        migrated["legacy_type"] = legacy_type

    if not migrated.get("answerability"):
        migrated["answerability"] = "answerable"
    if not migrated.get("query_type"):
        migrated["query_type"] = LEGACY_TYPE_MIGRATION.get(
            str(legacy_type or ""), "keyword"
        )
    if not migrated.get("split"):
        migrated["split"] = "legacy"
    if not migrated.get("review_status"):
        migrated["review_status"] = (
            "legacy_unreviewed" if migrated.get("split") == "legacy" else "candidate"
        )
    return migrated


def load_governed_dataset(path: Path | str) -> dict[str, Any]:
    """读取治理题集；兼容纯 JSON 数组（按旧格式迁移）与带 metadata 的对象。"""

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, list):
        meta: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "dataset_version": "unversioned",
            "questions": raw,
        }
    elif isinstance(raw, dict) and isinstance(raw.get("questions"), list):
        meta = dict(raw)
    else:
        raise ValueError("治理题集必须是 JSON 数组，或包含 questions 数组的对象")

    questions = [normalize_governed_item(item) for item in meta["questions"]]
    return {
        "schema_version": meta.get("schema_version", SCHEMA_VERSION),
        "dataset_version": meta.get("dataset_version", "unversioned"),
        "description": meta.get("description", ""),
        "freeze_policy": meta.get("freeze_policy"),
        "metadata": {
            key: value
            for key, value in meta.items()
            if key
            not in {
                "schema_version",
                "dataset_version",
                "description",
                "freeze_policy",
                "questions",
            }
        },
        "questions": questions,
    }


def dataset_sha256(questions_or_dataset: Sequence[Mapping[str, Any]] | Mapping[str, Any]) -> str:
    if isinstance(questions_or_dataset, Mapping):
        payload_obj = questions_or_dataset.get("questions", questions_or_dataset)
    else:
        payload_obj = list(questions_or_dataset)
    payload = json.dumps(payload_obj, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def locate_span_in_note(note_text: str, span: str) -> dict[str, Any]:
    """返回 gold_span 在 note 原文中的字符/行号追溯信息；未找到返回空 dict。"""

    start = note_text.find(span)
    if start < 0:
        return {}
    end = start + len(span)
    line_start = note_text.count("\n", 0, start) + 1
    line_end = note_text.count("\n", 0, max(start, end - 1)) + 1
    return {
        "char_start": start,
        "char_end": end,
        "line_start": line_start,
        "line_end": line_end,
        "occurrences": note_text.count(span),
    }


def _load_note_chunks(
    notes_dir: Path | str,
    *,
    chunk_size: int = 500,
    chunk_overlap: int = 60,
) -> tuple[dict[str, str], dict[str, list[Document]], list[str]]:
    errors: list[str] = []
    notes_path = Path(notes_dir)
    note_files = sorted(notes_path.glob("*.md")) if notes_path.is_dir() else []
    if not note_files:
        return {}, {}, [f"notes 目录为空或不存在: {notes_path}"]
    notes = {path.name: path.read_text(encoding="utf-8") for path in note_files}
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    chunks_by_file: dict[str, list[Document]] = {}
    for name, content in notes.items():
        chunks_by_file[name] = splitter.split_documents(
            [Document(page_content=content, metadata={"source": name})]
        )
    return notes, chunks_by_file, errors


def validate_governed_questions(
    questions: Sequence[Mapping[str, Any]],
    notes_dir: Path | str,
    *,
    chunk_size: int = 500,
    chunk_overlap: int = 60,
    require_known_schema: bool = False,
) -> list[str]:
    """校验 v3 schema、gold 引用/chunk 可命中性、answerability 证据规则与冻结规则。"""

    errors: list[str] = []
    notes, chunks_by_file, load_errors = _load_note_chunks(
        notes_dir, chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    errors.extend(load_errors)
    if load_errors:
        return errors

    seen_ids: set[str] = set()
    seen_gold: dict[tuple[str, str], str] = {}
    for index, raw_item in enumerate(questions):
        item = normalize_governed_item(raw_item)
        qid = str(item.get("id", "")).strip()
        label = qid or f"questions[{index}]"
        missing = [
            field
            for field in REQUIRED_FIELDS
            if field not in item
            or (
                field == "gold"
                and not isinstance(item.get("gold"), list)
            )
            or (
                field != "gold"
                and not str(item.get(field, "")).strip()
            )
        ]
        if missing:
            errors.append(f"{label}: 缺少字段: {', '.join(missing)}")
            continue
        if qid in seen_ids:
            errors.append(f"{label}: id 重复")
        seen_ids.add(qid)

        query = str(item["query"]).strip()
        if len(query) > 2000:
            errors.append(f"{label}: query 超过 2000 字符")

        answerability = str(item["answerability"])
        query_type = str(item["query_type"])
        split = str(item["split"])
        review_status = str(item["review_status"])
        if answerability not in ANSWERABILITY_VALUES:
            errors.append(f"{label}: answerability={answerability!r} 不合法")
        if query_type not in QUERY_TYPES:
            errors.append(f"{label}: query_type={query_type!r} 不合法")
        if split not in SPLIT_VALUES:
            errors.append(f"{label}: split={split!r} 不合法")
        if review_status not in REVIEW_STATUSES:
            errors.append(f"{label}: review_status={review_status!r} 不合法")

        if split == "legacy":
            legacy_type = item.get("legacy_type")
            if legacy_type not in LEGACY_TYPES:
                errors.append(
                    f"{label}: legacy 条目必须保留合法的 legacy_type，实际 {legacy_type!r}"
                )
            if review_status not in {"legacy_unreviewed", "human_reviewed"}:
                errors.append(
                    f"{label}: legacy 条目 review_status 只能是 legacy_unreviewed 或 human_reviewed"
                )

        if review_status == "human_reviewed":
            if not str(item.get("reviewed_by", "")).strip():
                errors.append(f"{label}: human_reviewed 必须填写 reviewed_by")
            reviewed_at = item.get("reviewed_at")
            if reviewed_at is not None and not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}", str(reviewed_at).strip()
            ):
                errors.append(
                    f"{label}: reviewed_at 必须是 YYYY-MM-DD 日期，实际 {reviewed_at!r}"
                )
            if "review_basis" in item and not str(item.get("review_basis", "")).strip():
                errors.append(f"{label}: review_basis 存在但为空")
        if split == "frozen" and review_status != "human_reviewed":
            errors.append(
                f"{label}: frozen 条目必须经过 owner 人工确认（review_status=human_reviewed）"
            )

        expected_behavior = item.get("expected_behavior")
        if expected_behavior is not None:
            if expected_behavior not in EXPECTED_BEHAVIORS:
                errors.append(f"{label}: expected_behavior={expected_behavior!r} 不合法")
            elif EXPECTED_BEHAVIOR_BY_ANSWERABILITY.get(answerability) != expected_behavior:
                errors.append(
                    f"{label}: expected_behavior={expected_behavior!r} 与 answerability={answerability!r} 不一致"
                )

        if "reference_answer" in item and not str(item.get("reference_answer", "")).strip():
            errors.append(f"{label}: reference_answer 存在但为空")

        # 字段间一致性
        if answerability == "unanswerable":
            if query_type != "unanswerable":
                errors.append(f"{label}: unanswerable 条目的 query_type 应为 unanswerable")
        elif answerability == "partial":
            if query_type != "partial":
                errors.append(f"{label}: partial 条目的 query_type 应为 partial")
        else:
            if query_type in {"unanswerable", "partial"}:
                errors.append(
                    f"{label}: answerable 条目的 query_type 不能是 {query_type!r}"
                )
        if query_type == "multi_hop" and answerability == "answerable":
            if len(item["gold"]) < 2:
                errors.append(f"{label}: multi_hop 至少需要 2 个独立 gold 证据片段")

        gold = item["gold"]
        if answerability == "answerable":
            if not gold:
                errors.append(f"{label}: answerable 条目至少需要 1 个 gold 证据片段")
        elif answerability == "partial":
            if not gold:
                errors.append(f"{label}: partial 条目至少需要支持已覆盖部分的 gold 证据片段")
            if not str(item.get("answerability_basis", "")).strip():
                errors.append(f"{label}: partial 条目必须填写 answerability_basis 明确依据")
            missing_aspects = item.get("missing_aspects")
            if (
                not isinstance(missing_aspects, list)
                or not missing_aspects
                or not all(str(aspect).strip() for aspect in missing_aspects)
            ):
                errors.append(f"{label}: partial 条目必须填写非空 missing_aspects")
        elif answerability == "unanswerable":
            if gold:
                errors.append(f"{label}: unanswerable 条目不应有 gold 证据片段")
            if not str(item.get("answerability_basis", "")).strip():
                errors.append(
                    f"{label}: unanswerable 条目必须填写 answerability_basis（不能仅因检索未命中）"
                )
        absence_terms = item.get("absence_terms")
        if absence_terms is not None:
            if (
                not isinstance(absence_terms, list)
                or not absence_terms
                or not all(str(term).strip() for term in absence_terms)
            ):
                errors.append(f"{label}: absence_terms 必须是非空字符串列表")
            else:
                combined_notes = "\n".join(notes.values()).lower()
                present_terms = [
                    str(term)
                    for term in absence_terms
                    if str(term).lower() in combined_notes
                ]
                if present_terms:
                    errors.append(
                        f"{label}: absence_terms 声称缺失但实际出现在 notes 中: {present_terms}"
                    )

        for gold_index, evidence in enumerate(gold):
            if not isinstance(evidence, Mapping):
                errors.append(f"{label}: gold[{gold_index}] 必须是对象")
                continue
            gold_file = str(evidence.get("file", "")).strip()
            gold_span = str(evidence.get("span", "")).strip()
            if not gold_file or not gold_span:
                errors.append(f"{label}: gold[{gold_index}] 缺少 file 或 span")
                continue
            if gold_file not in notes:
                errors.append(f"{label}: gold file={gold_file!r} 不在 notes 目录中")
                continue
            if gold_span not in notes[gold_file]:
                errors.append(
                    f"{label}: gold span {gold_span!r} 不在 {gold_file} 原文中"
                )
                continue
            matching_files = [
                name for name, content in notes.items() if gold_span in content
            ]
            if matching_files != [gold_file]:
                errors.append(
                    f"{label}: gold span {gold_span!r} 应只出现在 {gold_file} 一篇笔记中，"
                    f"实际出现在 {matching_files}"
                )
            occurrences = notes[gold_file].count(gold_span)
            if occurrences != 1:
                errors.append(
                    f"{label}: gold span {gold_span!r} 在 {gold_file} 中出现 {occurrences} 次，需唯一"
                )
            matching_chunks = [
                chunk
                for chunk in chunks_by_file[gold_file]
                if gold_span in chunk.page_content
            ]
            if not matching_chunks:
                errors.append(
                    f"{label}: gold span {gold_span!r} 未落在任何单个 chunk 内（可能跨切块）"
                )
            gold_key = (gold_file, gold_span)
            if gold_key in seen_gold:
                errors.append(
                    f"{label}: gold {gold_file}:{gold_span} 与 {seen_gold[gold_key]} 重复"
                )
            seen_gold[gold_key] = label

        if query_type == "multi_hop":
            spans = [str(entry.get("span", "")) for entry in gold if isinstance(entry, Mapping)]
            if len(spans) >= 2 and len(set(spans)) != len(spans):
                errors.append(f"{label}: multi_hop 的多个 gold 证据片段必须互不相同")

    return errors


def validate_split_leakage(
    questions: Sequence[Mapping[str, Any]],
    *,
    near_duplicate_threshold: float = 0.8,
) -> list[str]:
    """检查 split 不串集：id/query/gold 不重复，frozen 与其它 split 无近重复 query。"""

    errors: list[str] = []
    seen_ids: dict[str, str] = {}
    seen_queries: dict[str, str] = {}
    seen_gold: dict[tuple[str, str], str] = {}
    normalized_items = [normalize_governed_item(item) for item in questions]
    for item in normalized_items:
        qid = str(item["id"])
        split = str(item["split"])
        query_norm = normalize_query_text(str(item["query"]))
        if qid in seen_ids:
            errors.append(f"split 串集: id={qid!r} 同时出现在 {seen_ids[qid]} 与 {split}")
        seen_ids[qid] = split
        if query_norm:
            if query_norm in seen_queries:
                errors.append(
                    f"split 串集: id={qid} 的 query 与 {seen_queries[query_norm]} 完全相同"
                )
            seen_queries[query_norm] = qid
        for evidence in item.get("gold", []):
            if not isinstance(evidence, Mapping):
                continue
            key = (str(evidence.get("file", "")), str(evidence.get("span", "")))
            if key in seen_gold:
                errors.append(
                    f"split 串集: id={qid} 的 gold {key} 与 {seen_gold[key]} 重复"
                )
            seen_gold[key] = qid

    for left_index, left in enumerate(normalized_items):
        for right in normalized_items[left_index + 1 :]:
            if left["split"] == right["split"]:
                continue
            similarity = query_similarity(str(left["query"]), str(right["query"]))
            if similarity >= near_duplicate_threshold:
                errors.append(
                    f"split 串集: 跨 split 近重复 query "
                    f"{left['id']}({left['split']}) 与 {right['id']}({right['split']}) "
                    f"相似度 {similarity:.3f}"
                )
    return errors


def validate_dev_frozen_isolation(
    questions: Sequence[Mapping[str, Any]],
    *,
    near_duplicate_threshold: float = 0.8,
) -> dict[str, Any]:
    """显式核对 dev 与 frozen 的隔离性，并输出可审计的机器可读摘要。

    隔离口径：
    - ``id`` / 归一化 query / gold(file, span) 不得在 dev 与 frozen 间重复；
    - dev 与 frozen 的 query 字符二元组 Jaccard 不得达到近重复阈值；
    - dev 条目不得是 ``human_reviewed``（worker/LLM 生成的 dev 只能是
      ``machine_reviewed`` 或 ``dev_unreviewed``），也不得通过 ``can_enter_frozen``；
    - frozen 条目仍必须满足 owner 人工确认规则。
    """

    normalized = [normalize_governed_item(item) for item in questions]
    dev = [item for item in normalized if item.get("split") == "dev"]
    frozen = [item for item in normalized if item.get("split") == "frozen"]
    errors: list[str] = []

    dev_ids = {str(item["id"]) for item in dev}
    frozen_ids = {str(item["id"]) for item in frozen}
    shared_ids = sorted(dev_ids & frozen_ids)
    if shared_ids:
        errors.append(f"dev/frozen id 重复: {shared_ids}")

    def _norm_query(item: Mapping[str, Any]) -> str:
        return normalize_query_text(str(item.get("query", "")))

    dev_query_map = {_norm_query(item): str(item["id"]) for item in dev}
    frozen_query_map = {_norm_query(item): str(item["id"]) for item in frozen}
    shared_queries = sorted(set(dev_query_map) & set(frozen_query_map))
    if shared_queries:
        errors.append(
            "dev/frozen query 完全相同: "
            + ", ".join(
                f"{dev_query_map[key]}~{frozen_query_map[key]}" for key in shared_queries
            )
        )

    dev_gold = {
        (str(evidence.get("file", "")), str(evidence.get("span", ""))): str(item["id"])
        for item in dev
        for evidence in item.get("gold", [])
        if isinstance(evidence, Mapping)
    }
    frozen_gold = {
        (str(evidence.get("file", "")), str(evidence.get("span", ""))): str(item["id"])
        for item in frozen
        for evidence in item.get("gold", [])
        if isinstance(evidence, Mapping)
    }
    shared_gold = sorted(set(dev_gold) & set(frozen_gold))
    if shared_gold:
        errors.append(
            "dev/frozen gold 重复: "
            + ", ".join(
                f"{dev_gold[key]}~{frozen_gold[key]}:{key[0]}:{key[1][:30]}"
                for key in shared_gold
            )
        )

    max_similarity = 0.0
    max_pair: list[str] | None = None
    near_duplicates: list[dict[str, Any]] = []
    for left in dev:
        for right in frozen:
            similarity = query_similarity(str(left["query"]), str(right["query"]))
            if similarity > max_similarity:
                max_similarity = similarity
                max_pair = [str(left["id"]), str(right["id"])]
            if similarity >= near_duplicate_threshold:
                near_duplicates.append(
                    {
                        "dev_id": str(left["id"]),
                        "frozen_id": str(right["id"]),
                        "similarity": round(similarity, 6),
                    }
                )
    if near_duplicates:
        errors.append(
            f"dev/frozen 近重复 query（阈值 {near_duplicate_threshold}）: "
            + ", ".join(
                f"{pair['dev_id']}~{pair['frozen_id']}({pair['similarity']:.3f})"
                for pair in near_duplicates
            )
        )

    dev_review_status_counts: dict[str, int] = {}
    for item in dev:
        status = str(item.get("review_status"))
        dev_review_status_counts[status] = dev_review_status_counts.get(status, 0) + 1
        if status == "human_reviewed":
            errors.append(
                f"{item.get('id')}: dev 条目不得冒充 owner human_reviewed（需改用 machine_reviewed/dev_unreviewed）"
            )
        if can_enter_frozen(item):
            errors.append(f"{item.get('id')}: dev 条目不得具备 frozen 资格")

    for item in frozen:
        if not can_enter_frozen(item):
            errors.append(
                f"{item.get('id')}: frozen 条目必须 owner 人工确认（human_reviewed + reviewed_by）"
            )

    return {
        "dev_count": len(dev),
        "frozen_count": len(frozen),
        "dev_ids": sorted(dev_ids),
        "frozen_ids": sorted(frozen_ids),
        "shared_ids": shared_ids,
        "shared_queries": shared_queries,
        "shared_gold": [
            {"file": key[0], "span": key[1], "dev_id": dev_gold[key], "frozen_id": frozen_gold[key]}
            for key in shared_gold
        ],
        "shared_gold_count": len(shared_gold),
        "near_duplicate_threshold": near_duplicate_threshold,
        "max_query_similarity": round(max_similarity, 6),
        "max_query_similarity_pair": max_pair,
        "near_duplicates": near_duplicates,
        "dev_review_status_counts": dev_review_status_counts,
        "frozen_only_final_acceptance": True,
        "errors": errors,
        "isolated": not errors,
    }


def project_legacy_questions(
    governed_questions: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """把治理题集中的 legacy 条目还原为旧 60 题格式，用于历史兼容核对。"""

    projected: list[dict[str, Any]] = []
    for raw in governed_questions:
        item = normalize_governed_item(raw)
        if item.get("split") != "legacy":
            continue
        gold = item.get("gold", [])
        if not gold:
            raise ValueError(f"{item.get('id')}: legacy 条目缺少 gold")
        projected.append(
            {
                "id": item["id"],
                "question": item["query"],
                "gold_file": gold[0]["file"],
                "gold_span": gold[0]["span"],
                "type": item.get("legacy_type"),
            }
        )
    return projected


def can_enter_frozen(item: Mapping[str, Any]) -> bool:
    """只有 owner 人工确认过的条目才允许进入 frozen。"""

    normalized = normalize_governed_item(item)
    return (
        normalized.get("split") == "frozen"
        and normalized.get("review_status") == "human_reviewed"
        and bool(str(normalized.get("reviewed_by", "")).strip())
    )


def pending_human_review(questions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """返回尚未经 owner 人工确认、不能进入 frozen 指标的题目的摘要。"""

    pending: list[dict[str, Any]] = []
    for raw in questions:
        item = normalize_governed_item(raw)
        if item.get("review_status") != "human_reviewed":
            pending.append(
                {
                    "id": item["id"],
                    "split": item["split"],
                    "review_status": item["review_status"],
                    "query_type": item["query_type"],
                    "answerability": item["answerability"],
                }
            )
    return pending


FACT_SUPPORT_VALUES = ("supported", "missing")


def validate_necessary_facts(
    questions: Sequence[Mapping[str, Any]],
    notes_dir: Path | str,
) -> list[str]:
    """校验第五阶段 ``necessary_facts`` 逐事实标注（存在该字段才校验）。

    规则：facts 非空列表；每条事实含 id/fact/is_critical/is_decisive/
    support/evidence；support 只能 supported|missing；supported 必须有
    evidence 且每条证据 span 在对应笔记原文中唯一出现；missing 不得有
    evidence；恰好 1 条 decisive；partial 的 decisive 事实必须 supported
    且 missing_aspects 覆盖全部 missing 事实；unanswerable 不得有
    supported 事实；有 necessary_facts 的条目其 gold 必须与 supported
    事实证据一致（顺序一致）。第七阶段题集的事实可另带 ``necessity``
    （core/supporting/background），出现时校验取值合法、decisive 事实
    必须为 core、且 answerable/partial 至少有 1 条 supported core；
    无该字段的历史条目不受影响。gold 的全局唯一/chunk 等规则仍由
    ``validate_governed_questions`` 负责，本函数只管事实层一致性。
    """

    errors: list[str] = []
    notes_path = Path(notes_dir)
    notes = {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(notes_path.glob("*.md"))
    } if notes_path.is_dir() else {}
    for raw_item in questions:
        item = normalize_governed_item(raw_item)
        if "necessary_facts" not in item or item.get("necessary_facts") is None:
            continue
        qid = str(item.get("id", "")).strip() or "?"
        facts = item.get("necessary_facts")
        if not isinstance(facts, list) or not facts:
            errors.append(f"{qid}: necessary_facts 必须是非空列表")
            continue
        decisive_count = 0
        expected_gold: list[dict[str, str]] = []
        missing_texts: list[str] = []
        seen_fact_ids: set[str] = set()
        for index, fact in enumerate(facts):
            label = f"{qid}/facts[{index}]"
            if not isinstance(fact, Mapping):
                errors.append(f"{label}: 事实必须是对象")
                continue
            fact_id = str(fact.get("id", "")).strip()
            if not fact_id:
                errors.append(f"{label}: 缺少 id")
            elif fact_id in seen_fact_ids:
                errors.append(f"{label}: 事实 id 重复 {fact_id!r}")
            seen_fact_ids.add(fact_id)
            if not str(fact.get("fact", "")).strip():
                errors.append(f"{label}: fact 文本为空")
            for flag in ("is_critical", "is_decisive"):
                if not isinstance(fact.get(flag), bool):
                    errors.append(f"{label}: {flag} 必须是布尔值")
            if "necessity" in fact and fact.get("necessity") is not None:
                if fact.get("necessity") not in ("core", "supporting", "background"):
                    errors.append(
                        f"{label}: necessity={fact.get('necessity')!r} 不合法，"
                        "只能是 core/supporting/background"
                    )
                elif fact.get("is_decisive") is True and fact.get("necessity") != "core":
                    errors.append(f"{label}: decisive 事实的 necessity 必须是 core")
            if fact.get("is_decisive") is True:
                decisive_count += 1
            support = str(fact.get("support", ""))
            if support not in FACT_SUPPORT_VALUES:
                errors.append(f"{label}: support={support!r} 不合法，只能是 {FACT_SUPPORT_VALUES}")
            evidence = fact.get("evidence")
            if not isinstance(evidence, list):
                errors.append(f"{label}: evidence 必须是列表")
                evidence = []
            if support == "supported":
                if not evidence:
                    errors.append(f"{label}: supported 事实必须有 evidence")
                for entry in evidence:
                    if not isinstance(entry, Mapping):
                        errors.append(f"{label}: evidence 必须是对象")
                        continue
                    file = str(entry.get("file", "")).strip()
                    span = str(entry.get("span", "")).strip()
                    if not file or not span:
                        errors.append(f"{label}: evidence 缺少 file 或 span")
                        continue
                    if file not in notes:
                        errors.append(f"{label}: evidence file={file!r} 不在 notes 中")
                        continue
                    expected_gold.append({"file": file, "span": span})
                    if notes[file].count(span) != 1:
                        errors.append(
                            f"{label}: span 在 {file} 中出现 {notes[file].count(span)} 次，需唯一"
                        )
            elif support == "missing":
                if evidence:
                    errors.append(f"{label}: missing 事实不应有 evidence")
                missing_texts.append(str(fact.get("fact", "")))
        if decisive_count != 1:
            errors.append(f"{qid}: decisive 事实数应为 1，实际 {decisive_count}")
        answerability = str(item.get("answerability", ""))
        if answerability == "partial":
            decisive_support = [
                str(f.get("support", ""))
                for f in facts
                if isinstance(f, Mapping) and f.get("is_decisive") is True
            ]
            if decisive_support != ["supported"]:
                errors.append(f"{qid}: partial 的 decisive 事实必须 supported（缺口在非决定性事实）")
            aspects = " ".join(str(a) for a in item.get("missing_aspects", []) or [])
            for text in missing_texts:
                if text and text not in aspects:
                    errors.append(f"{qid}: missing_aspects 未覆盖 missing 事实 {text!r}")
        if answerability == "unanswerable" and expected_gold:
            errors.append(f"{qid}: unanswerable 不应有 supported 事实")
        if answerability == "answerable" and missing_texts:
            errors.append(f"{qid}: answerable 不应有 missing 事实")
        if answerability in ("answerable", "partial") and any(
            isinstance(f, Mapping) and "necessity" in f for f in facts
        ):
            has_supported_core = any(
                isinstance(f, Mapping)
                and f.get("necessity") == "core"
                and f.get("support") == "supported"
                for f in facts
            )
            if not has_supported_core:
                errors.append(
                    f"{qid}: 带 necessity 的 {answerability} 条目必须至少有 1 条 supported core"
                )
        if expected_gold != item_evidence(item):
            errors.append(f"{qid}: gold 与 supported facts 证据不一致（顺序/内容）")
    return errors


def item_evidence(item: Mapping[str, Any]) -> list[dict[str, str]]:
    """返回 canonical 的 gold 证据列表（兼容旧 gold_file/gold_span）。"""

    normalized = normalize_governed_item(item)
    evidence: list[dict[str, str]] = []
    for entry in normalized.get("gold", []):
        if isinstance(entry, Mapping):
            evidence.append(
                {
                    "file": str(entry.get("file", "")),
                    "span": str(entry.get("span", "")),
                }
            )
    return evidence
