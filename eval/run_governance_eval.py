"""阶段二分层评测基线：answerability 分母、分层指标与 BM25 关键词偏差审计。

不修改 ``eval/questions.json`` 历史 60 题，也不改变 RRF / 检索参数；
在同一离线检索栈（确定性哈希嵌入）上重跑 vector / bm25 / hybrid / hybrid+rerank，
按 split、旧标签/新题型、来源文档、词面重合桶与实体锚点分层输出。

重要边界：
- 离线嵌入是确定性特征哈希，不是语义模型；因此不能据此宣称真实语义效果。
- 32 道新候选经 owner 整体确认后冻结为 frozen（reviewed_by=Vilin-G，reviewed_at=2026-12-30）；
  frozen 只用于最终验收，当前 dev 为空，后续调参需另建开发集。
- 仅 answerable 且检索未发生系统故障的题进入 Hit@k / MRR / nDCG 分母；
  partial 只单独报告支持证据检索；unanswerable 不进入 Hit@k。
- 本脚本不调用 LLM grade/generate，因此不伪造“正确拒答率”；只明确标记
  outcome 未评测，留下可复用指标函数供端到端评估使用。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.audit import (  # noqa: E402
    lexical_metrics,
    overlap_bucket,
)
from llm_compass.config import Settings  # noqa: E402
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.eval_schema import (  # noqa: E402
    can_enter_frozen,
    dataset_sha256,
    item_evidence,
    load_governed_dataset,
    project_legacy_questions,
    validate_governed_questions,
    validate_split_leakage,
)
from llm_compass.evaluation import (  # noqa: E402
    rank_governed_item,
    rank_metrics,
    summarize_governed_rows,
)
from llm_compass.indexing import (  # noqa: E402
    IndexManager,
    close_vector_store,
    load_and_split,
)
from llm_compass.providers import build_embeddings  # noqa: E402
from llm_compass.retrieval import (  # noqa: E402
    build_bm25,
    build_retriever,
)

ALL_MODES = ("vector", "bm25", "hybrid", "hybrid+rerank")
DEFAULT_DATASET = "eval/questions_governed.json"
LEGACY_FILE = "eval/questions.json"
STORED_LEGACY_RESULT = "eval/results/offline_eval.json"


def _resolve(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def _settings(notes_dir: Path, chroma_dir: Path) -> Settings:
    return Settings.offline(notes_dir=notes_dir, chroma_dir=chroma_dir)


def _item_lexical(item: Mapping[str, Any]) -> dict[str, Any]:
    evidence = item_evidence(item)
    return lexical_metrics(str(item["query"]), [entry["span"] for entry in evidence])


def _gold_files(item: Mapping[str, Any]) -> list[str]:
    return sorted({entry["file"] for entry in item_evidence(item) if entry.get("file")})


def _source_group(item: Mapping[str, Any]) -> str:
    files = _gold_files(item)
    if not files:
        return "无 gold（不可回答）"
    if len(files) == 1:
        return files[0]
    return " + ".join(files)


def _bucket_metric(rows: Sequence[Mapping[str, Any]], cutoff: int) -> dict[str, Any]:
    """只返回分组评测的紧凑指标（answerable 检索分母 + 独立 partial/unanswerable）。"""
    summary = summarize_governed_rows(rows, cutoff=cutoff)
    retrieval = summary["answerable_retrieval"]
    compact_retrieval = {
        key: retrieval.get(key)
        for key in (
            "count",
            "hit_at_3",
            "hit_at_3_rate",
            "hit_at_4",
            "hit_at_4_rate",
            "mrr_at_k",
            "ndcg_at_k",
            "evidence_recall_at_3",
            "evidence_recall_at_4",
            "failed_ids_hit_at_4",
        )
    }
    return {
        "denominators": summary["denominators"],
        "answerable_retrieval": compact_retrieval,
        "partial_support": summary["partial"]["retrieval_support"],
        "unanswerable_outcomes": summary["unanswerable"]["outcomes"],
        "system_errors": summary["system_errors"],
    }


def _group_rows(
    rows: Sequence[Mapping[str, Any]],
    key_fn,
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        key = key_fn(row)
        if key is None:
            continue
        grouped[str(key)].append(row)
    return grouped


def _stratify(rows: Sequence[Mapping[str, Any]], cutoff: int) -> dict[str, Any]:
    def by_legacy_type(row):
        return row.get("legacy_type") or "（新题型无 legacy_type）"

    def by_query_type(row):
        return row.get("query_type")

    def by_source(row):
        return row.get("source_group")

    def by_overlap(row):
        return row.get("lexical", {}).get("overlap_bucket")

    def by_entity(row):
        return "entity_anchor" if row.get("lexical", {}).get("has_key_entity_anchor") else "no_entity_anchor"

    def by_legacy_overlap(row):
        legacy_type = row.get("legacy_type")
        if not legacy_type:
            return None
        bucket = row.get("lexical", {}).get("overlap_bucket")
        return f"{legacy_type} x {bucket}"

    definitions = {
        "by_legacy_type": by_legacy_type,
        "by_query_type": by_query_type,
        "by_source": by_source,
        "by_overlap_bucket": by_overlap,
        "by_entity_anchor": by_entity,
        "by_legacy_type_x_overlap_bucket": by_legacy_overlap,
    }
    result: dict[str, Any] = {}
    for name, fn in definitions.items():
        groups = _group_rows(rows, fn)
        result[name] = {
            key: _bucket_metric(group_rows, cutoff)
            for key, group_rows in sorted(groups.items())
        }
    return result


def _evaluate_mode(
    mode: str,
    questions: Sequence[dict[str, Any]],
    *,
    vector_store: Any,
    split_docs: Sequence[Any],
    bm25: Any,
    settings: Settings,
    cutoff: int,
    warmup: bool,
) -> list[dict[str, Any]]:
    retriever = build_retriever(
        mode,
        vector_store=vector_store,
        split_docs=split_docs,
        bm25=bm25,
        candidate_k=settings.candidate_k,
        rrf_k=settings.rrf_k,
    )
    if warmup and questions:
        try:
            retriever.retrieve(questions[0]["query"], 1)
        except Exception:  # noqa: BLE001 - warmup 失败不影响逐题系统错误记录
            pass
    rows: list[dict[str, Any]] = []
    for item in questions:
        lexical = _item_lexical(item)
        base = {
            "id": item["id"],
            "split": item["split"],
            "query": item["query"],
            "answerability": item["answerability"],
            "query_type": item["query_type"],
            "legacy_type": item.get("legacy_type"),
            "review_status": item["review_status"],
            "gold_files": _gold_files(item),
            "source_group": _source_group(item),
            "lexical": {
                "query_token_coverage": lexical["query_token_coverage"],
                "token_jaccard": lexical["token_jaccard"],
                "key_entity_recall": lexical["key_entity_recall"],
                "matched_key_entities": lexical["matched_key_entities"],
                "overlap_bucket": overlap_bucket(lexical["query_token_coverage"]),
                "has_key_entity_anchor": lexical["has_key_entity_anchor"],
                "lexical_anchor_hint": lexical["lexical_anchor_hint"],
            },
        }
        started = time.perf_counter()
        try:
            docs = retriever.retrieve(item["query"], cutoff)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            rank_info = rank_governed_item(docs, item, cutoff=cutoff)
            metrics = rank_metrics(rank_info["rank"], cutoff)
            retrieved_sources = [
                doc.metadata.get("source") for doc in docs
            ]
            rows.append(
                {
                    **base,
                    "rank": rank_info["rank"],
                    "evidence_ranks": rank_info["evidence_ranks"],
                    "hit_at_3": metrics["hit_at_3"],
                    "hit_at_4": metrics["hit_at_4"],
                    "reciprocal_rank": metrics["reciprocal_rank"],
                    "ndcg": metrics["ndcg"],
                    "evidence_recall_at_3": rank_info["evidence_recall_at_3"],
                    "evidence_recall_at_4": rank_info["evidence_recall_at_4"],
                    "latency_ms": round(elapsed_ms, 4),
                    "retrieved_sources": retrieved_sources,
                    "outcome_evaluated": False,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 系统故障单独记录，不混入语义拒答
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            code = exc.code if isinstance(exc, CompassError) else "UNEXPECTED_SYSTEM_ERROR"
            rows.append(
                {
                    **base,
                    "rank": None,
                    "evidence_ranks": [],
                    "hit_at_3": 0,
                    "hit_at_4": 0,
                    "reciprocal_rank": 0.0,
                    "ndcg": 0.0,
                    "evidence_recall_at_3": 0.0,
                    "evidence_recall_at_4": 0.0,
                    "latency_ms": round(elapsed_ms, 4),
                    "retrieved_sources": [],
                    "outcome_evaluated": False,
                    "outcome": "system_error",
                    "error_code": code,
                    "error_message": str(exc)[:300],
                }
            )
    return rows


def run_governance_evaluation(
    dataset: Mapping[str, Any],
    *,
    notes_dir: Path | str,
    modes: Sequence[str] = ALL_MODES,
    k: int = 4,
    warmup: bool = True,
    chroma_dir: Path | str | None = None,
) -> dict[str, Any]:
    questions = [dict(item) for item in dataset["questions"]]
    validation_errors = validate_governed_questions(
        questions, notes_dir, chunk_size=500, chunk_overlap=60
    )
    split_leakage_errors = validate_split_leakage(questions)
    if validation_errors or split_leakage_errors:
        raise ValueError(
            "治理题集校验失败：\n" + "\n".join(validation_errors + split_leakage_errors)
        )
    ineligible_frozen = [
        str(item["id"])
        for item in questions
        if item["split"] == "frozen" and not can_enter_frozen(item)
    ]
    if ineligible_frozen:
        raise ValueError(
            "frozen 题集包含未经 owner 确认的条目: " + ", ".join(ineligible_frozen)
        )
    unknown_modes = [mode for mode in modes if mode not in ALL_MODES]
    if unknown_modes:
        raise ValueError(f"不支持的检索组: {unknown_modes}")
    if k < 1:
        raise ValueError("--k 必须 >= 1")
    cutoff = max(int(k), 4)

    temp_context: tempfile.TemporaryDirectory[str] | None = None
    if chroma_dir is None:
        temp_context = tempfile.TemporaryDirectory(
            prefix="llm_compass_gov_eval_", ignore_cleanup_errors=True
        )
        chroma_path = Path(temp_context.name)
    else:
        chroma_path = Path(chroma_dir)
    settings = _settings(Path(notes_dir), chroma_path)

    vector_store = None
    try:
        split_docs = load_and_split(settings)
        embeddings = build_embeddings(settings)
        vector_store, index_info = IndexManager(settings, embeddings).ensure_index(
            split_docs, rebuild=True
        )
        bm25 = build_bm25(split_docs)
        mode_rows: dict[str, list[dict[str, Any]]] = {}
        for mode in modes:
            mode_rows[mode] = _evaluate_mode(
                mode,
                questions,
                vector_store=vector_store,
                split_docs=split_docs,
                bm25=bm25,
                settings=settings,
                cutoff=cutoff,
                warmup=warmup,
            )
    finally:
        if vector_store is not None:
            close_vector_store(vector_store)
        if temp_context is not None:
            temp_context.cleanup()

    splits = {
        split: [row for row in mode_rows[modes[0]] if row["split"] == split]
        for split in ("legacy", "dev", "frozen")
    }
    split_counts = {split: len(rows) for split, rows in splits.items()}
    evaluated_splits: dict[str, Any] = {}
    for split in ("legacy", "dev", "frozen"):
        split_ids = {row["id"] for row in splits[split]}
        per_mode: dict[str, Any] = {}
        for mode in modes:
            rows = [row for row in mode_rows[mode] if row["id"] in split_ids]
            full_summary = summarize_governed_rows(rows, cutoff=cutoff)
            per_mode[mode] = {
                "summary": full_summary,
                "stratifications": _stratify(rows, cutoff),
                "per_question": rows,
            }
        answerability_counts: dict[str, int] = defaultdict(int)
        query_type_counts: dict[str, int] = defaultdict(int)
        for row in splits[split]:
            answerability_counts[row["answerability"]] += 1
            query_type_counts[row["query_type"]] += 1
        evaluated_splits[split] = {
            "count": split_counts[split],
            "answerability_counts": {
                key: answerability_counts.get(key, 0)
                for key in ("answerable", "partial", "unanswerable")
            },
            "query_type_counts": dict(sorted(query_type_counts.items())),
            "review_status_counts": {
                status: sum(1 for row in splits[split] if row["review_status"] == status)
                for status in sorted({row["review_status"] for row in splits[split]})
            },
            "modes": per_mode,
        }

    frozen_items = [item for item in questions if item["split"] == "frozen"]
    frozen_reviewers = sorted(
        {
            str(item.get("reviewed_by"))
            for item in frozen_items
            if str(item.get("reviewed_by") or "").strip()
        }
    )
    frozen_review_dates = sorted(
        {
            str(item.get("reviewed_at"))
            for item in frozen_items
            if str(item.get("reviewed_at") or "").strip()
        }
    )
    frozen_review_scopes = sorted(
        {
            str(item.get("review_scope"))
            for item in frozen_items
            if str(item.get("review_scope") or "").strip()
        }
    )
    frozen_review_bases = sorted(
        {
            str(item.get("review_basis"))
            for item in frozen_items
            if str(item.get("review_basis") or "").strip()
        }
    )
    frozen_count = split_counts["frozen"]
    if frozen_count:
        frozen_note = (
            f"frozen 共 {frozen_count} 条，均 review_status=human_reviewed"
            f"（reviewed_by={frozen_reviewers}, reviewed_at={frozen_review_dates}）；"
            "本基线仅覆盖离线检索静态规则口径，不运行 LLM grade/生成，不伪造拒答结果"
        )
    else:
        frozen_note = (
            "未经 owner 人工复核（review_status=human_reviewed）的题不得进入 frozen；"
            "当前无冻结题，frozen 指标待 owner 确认后生成。"
        )

    # 历史兼容：legacy 60 题投影与 eval/questions.json 一致，且离线指标与归档一致。
    legacy_questions_path = ROOT / LEGACY_FILE
    legacy_source = json.loads(legacy_questions_path.read_text(encoding="utf-8"))
    projected = project_legacy_questions(questions)
    legacy_projection_matches = projected == legacy_source
    stored_path = ROOT / STORED_LEGACY_RESULT
    compatibility: dict[str, Any] = {
        "legacy_file": LEGACY_FILE,
        "legacy_questions_file_sha256": dataset_sha256(legacy_source),
        "governed_legacy_projection_matches_legacy_file": legacy_projection_matches,
        "stored_legacy_result_file": STORED_LEGACY_RESULT,
        "metric_definitions": {
            "answerable_only_denominator": (
                "Hit@k/MRR/nDCG 只统计 answerability=answerable 且检索未发生系统故障的题；"
                "partial/unanswerable 不进入分母"
            ),
            "multi_hop": (
                "多跳题要求所有 gold 证据都在 top-k 内；complete rank 取各证据首次命中名次的最大值，"
                "同时单独报告 evidence_recall@k"
            ),
            "system_errors": "检索异常记为 system_error，单独统计并排除出检索/语义拒答分母",
            "refusal_outcomes": (
                "离线检索基线不运行 LLM grade/generate，不伪造正确拒答率；"
                "partial/unanswerable 仅报告分母计数与可用的支持证据检索，"
                "outcome 指标函数已由 tests 覆盖并在未来端到端评测中使用"
            ),
        },
    }
    if stored_path.exists():
        stored = json.loads(stored_path.read_text(encoding="utf-8"))
        matches: dict[str, Any] = {}
        for mode in modes:
            stored_summary = stored.get("results", {}).get(mode, {}).get("summary")
            legacy_summary = (
                evaluated_splits["legacy"]["modes"][mode]["summary"][
                    "answerable_retrieval"
                ]
            )
            if not stored_summary:
                matches[mode] = {"stored_exists": False}
                continue
            keys = ("hit_at_3", "hit_at_4", "mrr_at_k", "ndcg_at_k")
            differences = {
                key: {
                    "stored": stored_summary.get(key),
                    "current": legacy_summary.get(key),
                }
                for key in keys
                if stored_summary.get(key) != legacy_summary.get(key)
            }
            matches[mode] = {
                "stored_exists": True,
                "matches_stored_metrics": not differences,
                "differences": differences,
            }
        compatibility["stored_legacy_result_check"] = matches
        compatibility["all_legacy_modes_match_stored"] = all(
            item.get("matches_stored_metrics") for item in matches.values()
        )
    else:
        compatibility["stored_legacy_result_check"] = {
            "stored_exists": False,
            "note": f"未找到归档结果 {STORED_LEGACY_RESULT}",
        }
        compatibility["all_legacy_modes_match_stored"] = False

    return {
        "schema_version": "llm-compass-governance-eval-v1",
        "dataset_version": dataset.get("dataset_version", "unversioned"),
        "dataset_sha256": dataset_sha256(questions),
        "evaluation": {
            "backend": settings.embedding_backend,
            "offline_reproducible": settings.embedding_backend == "offline",
            "embedding_model": settings.embedding_model,
            "embedding_dimension": (
                settings.offline_embedding_dim
                if settings.embedding_backend == "offline"
                else None
            ),
            "backend_note": (
                "确定性特征哈希嵌入（词 + 字符二元组），不是语义模型；不能代表真实 provider 语义效果"
                if settings.embedding_backend == "offline"
                else "真实 provider 嵌入"
            ),
            "data_source": "repo notes/*.md",
            "index": index_info.as_dict(),
            "retrieval_params": {
                "cutoff": cutoff,
                "candidate_k": settings.candidate_k,
                "rrf_k": settings.rrf_k,
                "chunk_size": settings.chunk_size,
                "chunk_overlap": settings.chunk_overlap,
                "distance_space": settings.distance_space,
                "reranker": "deterministic-lexical-overlap"
                if "hybrid+rerank" in modes
                else None,
                "modes": list(modes),
            },
            "frozen_note": (
                frozen_note
            ),
            "metric_scope": "offline_retrieval_static_rule_only",
            "generative_model_evaluated": False,
            "refusal_metrics_note": (
                "partial/unanswerable 的生成式拒答/处理结果未评测，不伪造；"
                "系统故障单独统计，不混入语义拒答分母"
            ),
        },
        "legacy_compatibility": compatibility,
        "split_counts": split_counts,
        "splits": evaluated_splits,
        "frozen": {
            "count": frozen_count,
            "all_human_reviewed": bool(frozen_items)
            and all(can_enter_frozen(item) for item in frozen_items),
            "ids": [str(item["id"]) for item in frozen_items],
            "configured_answerability_counts": evaluated_splits["frozen"][
                "answerability_counts"
            ],
            "configured_query_type_counts": evaluated_splits["frozen"][
                "query_type_counts"
            ],
            "configured_review_status_counts": evaluated_splits["frozen"][
                "review_status_counts"
            ],
            "reviewed_by": frozen_reviewers,
            "reviewed_at": frozen_review_dates,
            "review_scopes": frozen_review_scopes,
            "review_bases": frozen_review_bases,
            "status": "frozen_formal_baseline" if frozen_count else "pending_owner_review",
            "metric_scope": "offline_retrieval_static_rule_only",
            "generative_model_evaluated": False,
            "outcomes_evaluated": False,
            "note": frozen_note,
        },
    }


def _fmt_retrieval_cells(summary: Mapping[str, Any]) -> str:
    retrieval = summary["answerable_retrieval"]
    count = retrieval["count"]
    if not count:
        return "— (n=0)"
    return (
        f"n={count} | H@3 {retrieval['hit_at_3']}/{count} | "
        f"H@4 {retrieval['hit_at_4']}/{count} | "
        f"MRR {retrieval['mrr_at_k']:.4f} | nDCG {retrieval['ndcg_at_k']:.4f} | "
        f"evRec@4 {retrieval['evidence_recall_at_4']:.3f}"
    )


def _mode_metric_row(mode: str, summary: Mapping[str, Any]) -> str:
    retrieval = summary["answerable_retrieval"]
    count = retrieval["count"]
    den = summary["denominators"]
    return (
        f"| {mode} | {retrieval['hit_at_3']}/{count} ({retrieval['hit_at_3_rate']:.1%}) | "
        f"{retrieval['hit_at_4']}/{count} ({retrieval['hit_at_4_rate']:.1%}) | "
        f"{retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} | "
        f"{retrieval['evidence_recall_at_4']:.3f} | "
        f"{den['answerable_total']} / {den['retrieval_hit_k_mrr_ndcg']} |"
    )


def render_stratified_report(payload: Mapping[str, Any]) -> str:
    evaluation = payload["evaluation"]
    compat = payload["legacy_compatibility"]
    legacy = payload["splits"]["legacy"]
    dev = payload["splits"]["dev"]
    frozen = payload["splits"]["frozen"]
    frozen_block = payload["frozen"]
    frozen_count = frozen_block["count"]
    dev_count = dev["count"]
    cutoff = evaluation["retrieval_params"]["cutoff"]
    lines: list[str] = [
        "# LLM Compass 阶段二分层检索基线（含 frozen 正式验收基线）",
        "",
        f"- 数据版本：`{payload['dataset_version']}`（dataset_sha256 `{payload['dataset_sha256']}`）",
        f"- 嵌入后端：`{evaluation['backend']}` / `{evaluation['embedding_model']}`（维度 {evaluation['embedding_dimension']}）",
        f"- 后端说明：{evaluation['backend_note']}",
        f"- 口径边界：`{evaluation.get('metric_scope', 'offline_retrieval_static_rule_only')}`；"
        f"是否运行生成模型：{'是' if evaluation.get('generative_model_evaluated') else '否'}；"
        "partial/unanswerable 的生成式拒答结果未评测，不伪造。",
        f"- 固定参数：chunk_size={evaluation['retrieval_params']['chunk_size']}, "
        f"chunk_overlap={evaluation['retrieval_params']['chunk_overlap']}, "
        f"candidate_k={evaluation['retrieval_params']['candidate_k']}, "
        f"rrf_k={evaluation['retrieval_params']['rrf_k']}, cutoff={cutoff}；未调 RRF、未换 Embedding",
        f"- 历史 60 题文件：`{compat['legacy_file']}`；"
        f"治理 legacy 投影与历史题集一致：{'是' if compat['governed_legacy_projection_matches_legacy_file'] else '否'}",
        f"- 与归档离线结果指标一致：{'是' if compat.get('all_legacy_modes_match_stored') else '否'}",
        "",
        "## 1. 分母与口径",
        "",
        "- **Hit@k / MRR / nDCG 只统计 `answerability=answerable` 且检索未发生系统故障的题；**",
        "  `partial` 与 `unanswerable` 不进入 Hit@k 分母。",
        "- 多跳题要求所有 gold 证据均出现在 top-k；complete rank 取各证据首次命中名次的最大值，"
        "同时单独报告 evidence recall@k。",
        "- 语义拒答（证据不足/无检索结果/空库）与系统故障（索引/模型/嵌入/配置错误等）分开统计；"
        "系统故障不进入检索分母，也不进入语义拒答分母。",
        "- 本脚本只跑检索，不运行 LLM grade/生成；因此不声明 unanswerable 的“正确拒答率”，"
        "outcome 指标函数已在 `llm_compass/evaluation.py` 实现并由测试覆盖。",
        f"- `frozen` 当前 {frozen_count} 条；`dev` 当前 {dev_count} 条。"
        + (
            f" 冻结题全部为 owner 确认（reviewed_by={frozen_block['reviewed_by']}，"
            f"reviewed_at={frozen_block['reviewed_at']}），frozen 只用于最终验收。"
            if frozen_count
            else " 未经 owner 人工确认的题不得进入 frozen。"
        ),
        "- 当前 `dev` 为空，是因为 32 道新候选已全部冻结为 `frozen`；后续调参必须另建开发集，"
        "不得直接拿 `frozen` 调参。"
        if dev_count == 0
        else "- 开发集 `dev` 只用于阶段二开发审计，不进入最终冻结验收。",
        "",
        "## 2. Legacy 60 题历史基线复核（answerable 分母：60）",
        "",
        "| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, result in legacy["modes"].items():
        lines.append(_mode_metric_row(mode, result["summary"]))
    lines.extend(
        [
            f"- Legacy 可回答标签计数：{legacy['answerability_counts']}；"
            f"题型计数：{legacy['query_type_counts']}；"
            f"审核状态：{legacy['review_status_counts']}",
            "",
            "### 2.1 按旧标签 legacy_type 分层（Hit@3 / Hit@4 / MRR / nDCG）",
            "",
            "| 检索组 | 分层 | n | Hit@3 | Hit@4 | MRR | nDCG |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for mode, result in legacy["modes"].items():
        strat = result["stratifications"]["by_legacy_type"]
        for group, bucket in strat.items():
            retrieval = bucket["answerable_retrieval"]
            n = retrieval["count"]
            if not n:
                continue
            lines.append(
                f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
            )

    lines.extend(
        [
            "",
            "### 2.2 按词面重合桶（query_token_coverage）与实体锚点分层",
            "",
            "分桶定义见 `eval/audit/AUDIT_REPORT.md`：zero / low / medium / high；"
            "实体锚点 = query 与 gold 至少共享一个关键实体。",
            "",
            "| 检索组 | 重合桶 | n | Hit@3 | Hit@4 | MRR | nDCG |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for mode, result in legacy["modes"].items():
        strat = result["stratifications"]["by_overlap_bucket"]
        for group in ("zero", "low", "medium", "high"):
            bucket = strat.get(group)
            if not bucket:
                continue
            retrieval = bucket["answerable_retrieval"]
            n = retrieval["count"]
            if not n:
                continue
            lines.append(
                f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
            )

    lines.extend(
        [
            "",
            "| 检索组 | 实体锚点 | n | Hit@3 | Hit@4 | MRR | nDCG |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for mode, result in legacy["modes"].items():
        strat = result["stratifications"]["by_entity_anchor"]
        for group in ("entity_anchor", "no_entity_anchor"):
            bucket = strat.get(group)
            if not bucket:
                continue
            retrieval = bucket["answerable_retrieval"]
            n = retrieval["count"]
            if not n:
                continue
            lines.append(
                f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
            )

    lines.extend(
        [
            "",
            "### 2.3 按来源文档分层（legacy）",
            "",
            "| 检索组 | 来源文件 | n | Hit@3 | Hit@4 | MRR | nDCG |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for mode, result in legacy["modes"].items():
        strat = result["stratifications"]["by_source"]
        for group, bucket in strat.items():
            retrieval = bucket["answerable_retrieval"]
            n = retrieval["count"]
            if not n or group.startswith("无 gold"):
                continue
            lines.append(
                f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
            )

    lines.extend(
        [
            "",
            "## 3. Frozen 正式验收基线（owner 已确认，只用于最终验收）",
            "",
            f"- 数量：{frozen['count']}；可回答标签：{frozen['answerability_counts']}；"
            f"题型：{frozen['query_type_counts']}；审核状态：{frozen['review_status_counts']}",
            f"- reviewed_by：{frozen_block['reviewed_by']}；"
            f"reviewed_at：{frozen_block['reviewed_at']}；"
            f"review_scope：{frozen_block['review_scopes']}",
            f"- 确认依据：{'；'.join(frozen_block['review_bases']) or '—'}",
            "- 指标口径：仅离线检索静态规则（hash-embed-v1），不运行 LLM grade/生成；"
            "partial/unanswerable 的生成式拒答结果标为“未评测”，不伪造；system_error 单独统计。",
            "- frozen 只用于最终验收，不得根据 frozen 结果反复改题或调参；"
            "若需修改题目必须新增 dataset_version 并从 dev 重新复核。",
            "",
        ]
    )
    if frozen_count:
        lines.extend(
            [
                "### 3.1 Answerable 检索题 Hit@3/4、MRR、nDCG（分母仅 answerable 且无系统故障）",
                "",
                "| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in frozen["modes"].items():
            lines.append(_mode_metric_row(mode, result["summary"]))

        lines.extend(
            [
                "",
                "### 3.2 Frozen 按题型分层",
                "",
                "| 检索组 | query_type | n | Hit@3 | Hit@4 | MRR | nDCG |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in frozen["modes"].items():
            for group, bucket in result["stratifications"]["by_query_type"].items():
                retrieval = bucket["answerable_retrieval"]
                n = retrieval["count"]
                if not n:
                    continue
                lines.append(
                    f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                    f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
                )

        lines.extend(
            [
                "",
                "### 3.3 Frozen Partial / Unanswerable / 系统错误（分开统计，均不进入 Hit@k）",
                "",
                "| 检索组 | partial 数 | 支持证据 Hit@4 | 支持证据 recall@4 | partial 处理结果 | unanswerable 数 | unanswerable 正确拒答率 | system_errors |",
                "| --- | ---: | ---: | ---: | --- | ---: | --- | ---: |",
            ]
        )
        for mode, result in frozen["modes"].items():
            summary = result["summary"]
            partial_support = summary["partial"]["retrieval_support"]
            partial_outcomes = summary["partial"]["outcomes"]
            unanswerable = summary["unanswerable"]["outcomes"]
            refusal = (
                f"{unanswerable['correct_refusal_rate']:.1%}"
                if unanswerable["outcomes_evaluated"]
                else "未评测（静态检索无 grade/生成）"
            )
            partial_result = (
                f"appropriate_handling_rate={partial_outcomes['appropriate_handling_rate']:.1%}"
                if partial_outcomes["outcomes_evaluated"]
                else "未评测（静态检索无生成）"
            )
            system_errors = summary["system_errors"]
            system_error_text = str(system_errors["count"])
            if system_errors["by_code"]:
                system_error_text += " " + str(system_errors["by_code"])
            lines.append(
                f"| {mode} | {partial_support['count']} | "
                f"{partial_support['supporting_evidence_hit_at_4']:.3f} | "
                f"{partial_support['supporting_evidence_recall_at_4']:.3f} | {partial_result} | "
                f"{summary['denominators']['unanswerable_total']} | {refusal} | {system_error_text} |"
            )
        lines.extend(
            [
                "- Partial 的“支持证据 Hit@4”只是已覆盖部分 gold 的检索统计，**不是 Hit@k**；"
                "它不能替代对 partial 完整回答质量的评估。",
                "- Unanswerable 不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成评测。"
                "当前离线基线不伪造生成式拒答结果；系统错误（system_error）单独统计，"
                "不混入语义拒答分母或检索分母。",
            ]
        )
    else:
        lines.append("- frozen 当前 0 条，无 frozen 指标；未经 owner 人工确认不得进入 frozen。")

    lines.extend(
        [
            "",
            "## 4. Dev 集（开发迭代，不用于最终验收）"
            if dev_count
            else "## 4. Dev 集状态（当前为空）",
            "",
            f"- 数量：{dev['count']}；可回答标签：{dev['answerability_counts']}；"
            f"题型：{dev['query_type_counts']}；审核状态：{dev['review_status_counts']}",
            (
                "- dev 只用于开发迭代，不进入最终验收；未经 owner 人工确认不得进入 frozen。"
                if dev_count
                else "- dev 当前为空：32 道新候选已全部冻结为 frozen；后续调参需另建开发集，"
                "不得直接拿 frozen 调参。"
            ),
            "",
        ]
    )
    if not dev_count:
        lines.extend(
            [
                "（本节无 dev 题可展示；frozen 正式验收基线见第 3 节。）",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "### 4.1 Answerable 检索题（paraphrase + multi_hop）Hit@k（分母仅 answerable）",
                "",
                "| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in dev["modes"].items():
            lines.append(_mode_metric_row(mode, result["summary"]))

    if dev_count:
        lines.extend(
            [
                "",
                "### 4.2 Dev 按题型分层",
                "",
                "| 检索组 | query_type | n | Hit@3 | Hit@4 | MRR | nDCG |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in dev["modes"].items():
            for group, bucket in result["stratifications"]["by_query_type"].items():
                retrieval = bucket["answerable_retrieval"]
                n = retrieval["count"]
                if not n:
                    continue
                lines.append(
                    f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                    f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
                )

        lines.extend(
            [
                "",
                "### 4.3 Dev 按词面重合桶与实体锚点分层",
                "",
                "| 检索组 | 重合桶 | n | Hit@3 | Hit@4 | MRR | nDCG |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in dev["modes"].items():
            for group in ("zero", "low", "medium", "high"):
                bucket = result["stratifications"]["by_overlap_bucket"].get(group)
                if not bucket:
                    continue
                retrieval = bucket["answerable_retrieval"]
                n = retrieval["count"]
                if not n:
                    continue
                lines.append(
                    f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                    f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
                )
        lines.extend(
            [
                "",
                "| 检索组 | 实体锚点 | n | Hit@3 | Hit@4 | MRR | nDCG |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in dev["modes"].items():
            for group in ("entity_anchor", "no_entity_anchor"):
                bucket = result["stratifications"]["by_entity_anchor"].get(group)
                if not bucket:
                    continue
                retrieval = bucket["answerable_retrieval"]
                n = retrieval["count"]
                if not n:
                    continue
                lines.append(
                    f"| {mode} | {group} | {n} | {retrieval['hit_at_3']} | "
                    f"{retrieval['hit_at_4']} | {retrieval['mrr_at_k']:.4f} | {retrieval['ndcg_at_k']:.4f} |"
                )

        lines.extend(
            [
                "",
                "### 4.4 Partial / Unanswerable 单列（不进入 Hit@k）",
                "",
                "| 检索组 | partial 数 | 支持证据 Hit@4 | 支持证据 recall@4 | unanswerable 数 | 正确拒答率 |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, result in dev["modes"].items():
            summary = result["summary"]
            partial_support = summary["partial"]["retrieval_support"]
            unanswerable = summary["unanswerable"]["outcomes"]
            refusal = (
                f"{unanswerable['correct_refusal_rate']:.1%}"
                if unanswerable["outcomes_evaluated"]
                else "未评测（离线检索无 grade/生成）"
            )
            lines.append(
                f"| {mode} | {partial_support['count']} | "
                f"{partial_support['supporting_evidence_hit_at_4']:.3f} | "
                f"{partial_support['supporting_evidence_recall_at_4']:.3f} | "
                f"{summary['denominators']['unanswerable_total']} | {refusal} |"
            )
        lines.extend(
            [
                "- Partial 的“支持证据 Hit@4”只是已覆盖部分 gold 的检索统计，**不是 Hit@k**；"
                "它也不能替代对 partial 完整回答质量的评估。",
                "- Unanswerable 题全部不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成评测。"
                "当前离线基线只确认了分母与标签，未伪造拒答结果。",
            ]
        )
    lines.extend(
        [
            "",
            "## 5. BM25 关键词偏差审计结论（以数据为准）",
            "",
        ]
    )
    # 动态计算结论所需数据，不写死未经核对的数字。
    legacy_rows = {
        item["id"]: item for item in legacy["modes"][ALL_MODES[0]]["per_question"]
    }
    anchor_counts: dict[str, int] = {"strong": 0, "partial": 0, "none": 0}
    coverage_values = []
    for row in legacy_rows.values():
        hint = row["lexical"]["lexical_anchor_hint"]
        if hint == "strong_lexical_anchor":
            anchor_counts["strong"] += 1
        elif hint == "partial_lexical_anchor":
            anchor_counts["partial"] += 1
        else:
            anchor_counts["none"] += 1
        coverage_values.append(row["lexical"]["query_token_coverage"])
    mean_coverage = sum(coverage_values) / len(coverage_values) if coverage_values else 0.0

    def _mode_summary(split: Mapping[str, Any], mode: str) -> Mapping[str, Any]:
        return split["modes"][mode]["summary"]["answerable_retrieval"]

    legacy_bm25 = _mode_summary(legacy, "bm25")
    legacy_vector = _mode_summary(legacy, "vector")
    legacy_hybrid = _mode_summary(legacy, "hybrid")
    lines.extend(
        [
            f"- Legacy 60 题词面/实体锚点分布：strong={anchor_counts['strong']}，"
            f"partial={anchor_counts['partial']}，none={anchor_counts['none']}；"
            f"query_token_coverage 均值 {mean_coverage:.3f}。",
            f"- Legacy 60 题 Hit@3：vector {legacy_vector['hit_at_3']}/{legacy_vector['count']}，"
            f"BM25 {legacy_bm25['hit_at_3']}/{legacy_bm25['count']}，"
            f"hybrid {legacy_hybrid['hit_at_3']}/{legacy_hybrid['count']}；"
            "BM25 在这份旧题集上占优。",
        ]
    )
    # 比较低锚点/旧 semantic 分层中的差距
    semantic_strat = legacy["modes"]["bm25"]["stratifications"]["by_legacy_type"].get("semantic", {})
    semantic_vec = legacy["modes"]["vector"]["stratifications"]["by_legacy_type"].get("semantic", {})
    no_anchor_b = legacy["modes"]["bm25"]["stratifications"]["by_entity_anchor"].get("no_entity_anchor", {})
    no_anchor_v = legacy["modes"]["vector"]["stratifications"]["by_entity_anchor"].get("no_entity_anchor", {})
    low_b = legacy["modes"]["bm25"]["stratifications"]["by_overlap_bucket"].get("low", {})
    low_v = legacy["modes"]["vector"]["stratifications"]["by_overlap_bucket"].get("low", {})
    zero_b = legacy["modes"]["bm25"]["stratifications"]["by_overlap_bucket"].get("zero", {})
    zero_v = legacy["modes"]["vector"]["stratifications"]["by_overlap_bucket"].get("zero", {})
    focus = frozen if frozen_count else dev
    focus_label = "Frozen" if frozen_count else "Dev"
    focus_paraphrase_b = focus["modes"]["bm25"]["stratifications"]["by_query_type"].get(
        "paraphrase", {}
    )
    focus_paraphrase_v = focus["modes"]["vector"]["stratifications"]["by_query_type"].get(
        "paraphrase", {}
    )
    focus_paraphrase_h = focus["modes"]["hybrid"]["stratifications"]["by_query_type"].get(
        "paraphrase", {}
    )

    def _h3(bucket: Mapping[str, Any]) -> str:
        retrieval = bucket.get("answerable_retrieval", {})
        if not retrieval.get("count"):
            return "n=0"
        return f"{retrieval['hit_at_3']}/{retrieval['count']}"

    lines.extend(
        [
            f"- 旧 `semantic` 子集 Hit@3：vector {_h3(semantic_vec)}，BM25 {_h3(semantic_strat)}；"
            "旧标签名为 semantic 并不等于低词面重合。",
            f"- 无关键实体锚点子集 Hit@3：vector {_h3(no_anchor_v)}，BM25 {_h3(no_anchor_b)}；"
            f"low 重合桶 Hit@3：vector {_h3(low_v)}，BM25 {_h3(low_b)}；"
            f"zero 重合桶 Hit@3：vector {_h3(zero_v)}，BM25 {_h3(zero_b)}。",
            f"- {focus_label} paraphrase 子集 Hit@3："
            f"vector {_h3(focus_paraphrase_v)}，BM25 {_h3(focus_paraphrase_b)}，"
            f"hybrid {_h3(focus_paraphrase_h)}。",
            "- 词面审计事实：旧题集平均仍有明显问题词/实体重合，且 BM25 在旧 semantic 子集同样领先；"
            "这支持“仅靠旧题集难以区分语义能力，keyword 锚定可能放大 BM25 优势”的怀疑，"
            "但**不能据此断言 BM25 优势完全来自关键词偏差**。",
            "- 需要注意：这里的 0/low 重合是 query 与 gold_span 的重合，不是与整个相关 chunk/来源文件的重合；"
            "即使 gold_span 很短不含问题词，目标 chunk 或同篇笔记仍可能包含查询词，BM25 依然有词面信号。"
            "这也解释了为何 zero/low 分层下 BM25 仍可能领先。",
            "- 反方向证据/限制：本评测向量后端是确定性特征哈希（词 + 字符二元组），不是真实语义模型；"
            "旧 semantic 题也有部分标注意义接近但词面不完全重合的题；"
            f"{focus_label} paraphrase 上 BM25 仍领先；"
            "但离线向量非语义模型，因此上述分层不能单独证明/否定真实语义检索效果。",
            (
                "- Frozen 32 题已由 owner 整体确认（reviewed_by=Vilin-G，reviewed_at=2026-12-30），"
                "其结果见第 3 节；该结果只覆盖离线检索静态规则口径，未运行生成模型。"
                if frozen_count
                else "- Dev 新候选见第 4 节；未经 owner 人工确认的题不得进入最终 frozen 验收。"
            ),
            "",
            "## 6. 状态与边界",
            "",
            (
                f"- Frozen {frozen_count} 条已完成 owner 整体确认并生成正式静态检索基线；"
                "该确认不包含 legacy 60 的逐题重审，也不等于逐题逐字段重审。"
                if frozen_count
                else "- 当前无 frozen 题；未经 owner 人工确认的题不得进入 frozen。"
            ),
            (
                f"- Dev 当前 {dev_count} 条（worker 生成/自动校验，非 owner 人工审核），"
                "只用于开发迭代与调参；不得直接拿 frozen 调参。"
                if dev_count
                else "- Dev 当前 0 条；后续参数/策略调参需另建开发集，不得直接拿 frozen 调参。"
            ),
            "- Legacy 60 保持 `legacy_unreviewed` 历史基线；若未来冻结需 owner 逐题确认。",
            "- 本阶段未更换 embedding、未调 RRF，也未运行真实生成模型；"
            "partial/unanswerable 的生成式拒答/处理结果未评测，不伪造；system_error 单独统计。",
            "- 是否需要真实 provider embedding 重跑与生成式端到端评估，需在具备真实凭据后另行开展。",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Compass 阶段二分层检索基线")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--notes-dir", default="notes")
    parser.add_argument("--modes", default=",".join(ALL_MODES))
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument("--out", default="eval/audit/stratified_baseline.json")
    parser.add_argument("--report", default="eval/audit/STRATIFIED_BASELINE.md")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    if any(mode not in ALL_MODES for mode in modes):
        parser.error(f"不支持的 --modes: {modes}，可选 {list(ALL_MODES)}")
    try:
        dataset = load_governed_dataset(_resolve(args.dataset))
        payload = run_governance_evaluation(
            dataset,
            notes_dir=_resolve(args.notes_dir),
            modes=modes,
            k=args.k,
            warmup=not args.no_warmup,
        )
    except ValueError as exc:
        print(f"评测配置错误: {exc}", file=sys.stderr)
        return 2
    out_path = _resolve(args.out)
    report_path = _resolve(args.report)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_path.write_text(render_stratified_report(payload), encoding="utf-8")
    if not args.quiet:
        print("Legacy 60:")
        for mode in modes:
            retrieval = payload["splits"]["legacy"]["modes"][mode]["summary"][
                "answerable_retrieval"
            ]
            print(
                f"  {mode}: Hit@3={retrieval['hit_at_3']}/{retrieval['count']} "
                f"Hit@4={retrieval['hit_at_4']}/{retrieval['count']} "
                f"MRR={retrieval['mrr_at_k']:.4f} nDCG={retrieval['ndcg_at_k']:.4f}"
            )
        if payload["splits"]["frozen"]["count"]:
            print("Frozen (owner confirmed, formal retrieval-only baseline):")
            for mode in modes:
                retrieval = payload["splits"]["frozen"]["modes"][mode]["summary"][
                    "answerable_retrieval"
                ]
                print(
                    f"  {mode}: Hit@3={retrieval['hit_at_3']}/{retrieval['count']} "
                    f"Hit@4={retrieval['hit_at_4']}/{retrieval['count']} "
                    f"MRR={retrieval['mrr_at_k']:.4f} nDCG={retrieval['ndcg_at_k']:.4f}"
                )
        if payload["splits"]["dev"]["count"]:
            print("Dev (development only, not final acceptance):")
            for mode in modes:
                retrieval = payload["splits"]["dev"]["modes"][mode]["summary"][
                    "answerable_retrieval"
                ]
                print(
                    f"  {mode}: Hit@3={retrieval['hit_at_3']}/{retrieval['count']} "
                    f"Hit@4={retrieval['hit_at_4']}/{retrieval['count']} "
                    f"MRR={retrieval['mrr_at_k']:.4f} nDCG={retrieval['ndcg_at_k']:.4f}"
                )
    print(f"结果 JSON: {out_path}")
    print(f"报告: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
