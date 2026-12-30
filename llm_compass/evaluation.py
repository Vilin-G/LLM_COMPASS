"""评测集校验、命中定义与指标计算（供 eval/run_eval.py 与测试共用）。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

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
