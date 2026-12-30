"""Frozen 32 题一次性最终验收（只在 dev 方案/代码冻结后运行一次）。

关键约束：
- 只运行 ``split=frozen`` 的 32 题；不读取/使用 dev 结果调参（只读取 dev 预先选出的方案配置）；
- 同一 frozen dataset（dataset_sha256 相同）的验收记录一旦 ``status=completed``，
  脚本拒绝再次运行；若确有新数据集版本，需显式 --allow-new-dataset-version；
- 只评测静态检索；partial/unanswerable 的生成式拒答/处理结果明确标注“未评测”，不伪造；
- 记录 commit、dataset_sha256、模型精确 revision/config、全部参数与逐题证据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.retrieval_harness import (  # noqa: E402
    clean_temp_chroma,
    close_backend_runtime,
    evaluate_mode,
    make_backend_settings,
    open_backend_runtime,
)
from eval.run_phase2_experiments import _git_commit, _summarize_attribution  # noqa: E402
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.eval_schema import (  # noqa: E402
    dataset_sha256,
    load_governed_dataset,
    validate_dev_frozen_isolation,
    validate_governed_questions,
    validate_split_leakage,
)
from llm_compass.experiments import diff_mode_rows  # noqa: E402
from llm_compass.semantic import semantic_model_spec  # noqa: E402

DEFAULT_DATASET = "eval/questions_governed.json"
DEFAULT_CONFIG = "eval/experiments/fusion_search_space.json"
DEFAULT_SELECTION = "eval/results/phase2_dev_selection.json"
DEFAULT_OUT = "eval/results/phase2_frozen_acceptance.json"
DEFAULT_REPORT = "eval/FROZEN_ACCEPTANCE.md"


class FrozenAcceptanceAlreadyCompleted(RuntimeError):
    """frozen 已完成一次最终验收，拒绝再次运行。"""


def _resolve(path: str | Path) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def frozen_subset_sha256(questions: Sequence[Mapping[str, Any]]) -> str:
    frozen = [dict(item) for item in questions if item.get("split") == "frozen"]
    payload = json.dumps(frozen, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def check_one_time_guard(
    record_path: Path,
    *,
    dataset_sha256_value: str,
    allow_new_dataset_version: bool = False,
) -> dict[str, Any] | None:
    """检查已有验收记录；同一 dataset 已完成则拒绝，返回旧记录（如存在未完成记录）。"""

    if not record_path.exists():
        return None
    try:
        existing = json.loads(record_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise FrozenAcceptanceAlreadyCompleted(
            f"已有验收记录 {record_path} 无法解析（{type(exc).__name__}）；"
            "请人工核对后再决定，不会自动覆盖。"
        ) from exc
    if not isinstance(existing, dict):
        raise FrozenAcceptanceAlreadyCompleted(
            f"已有验收记录 {record_path} 不是对象；请人工核对后再决定。"
        )
    status = existing.get("status")
    existing_sha = existing.get("dataset_sha256")
    if status == "completed":
        if existing_sha == dataset_sha256_value or not allow_new_dataset_version:
            raise FrozenAcceptanceAlreadyCompleted(
                f"frozen 最终验收已完成一次（record={record_path}, "
                f"dataset_sha256={existing_sha}）；frozen 只允许一次最终验收，"
                "不得根据 frozen 结果反复调参/重跑；若确有新数据集版本，"
                "需另建 dev 流程并显式 --allow-new-dataset-version。"
            )
    return existing


def build_acceptance_configs(
    config: Mapping[str, Any], selection_payload: Mapping[str, Any]
) -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in config.get("baselines", []):
        configs.append(
            {
                "config_id": spec["config_id"],
                "backend": spec["backend"],
                "mode": spec["mode"],
                "params": dict(spec.get("params") or {}),
                "source": "baseline",
            }
        )
        seen.add(spec["config_id"])
    selected = (selection_payload.get("selection") or {}).get("selected_config")
    if selected:
        selected_spec = {
            "config_id": "selected_dev_plan",
            "backend": selected["backend"],
            "mode": selected["mode"],
            "params": dict(selected.get("params") or {}),
            "source": "dev_selection",
            "dev_selected_config_id": selected["config_id"],
        }
    else:
        selected_spec = {
            "config_id": "selected_dev_plan",
            "backend": "none",
            "mode": "bm25",
            "params": {"candidate_k": 20},
            "source": "dev_selection_fallback_bm25",
            "dev_selected_config_id": None,
        }
    if selected_spec["config_id"] not in seen:
        configs.append(selected_spec)
        seen.add(selected_spec["config_id"])
    return configs


def run_frozen_acceptance(
    dataset: Mapping[str, Any],
    selection_payload: Mapping[str, Any],
    config: Mapping[str, Any],
    *,
    notes_dir: Path | str,
    record_path: Path,
    report_path: Path | None = None,
    semantic_local_files_only: bool = False,
    warmup: bool = True,
    allow_new_dataset_version: bool = False,
    configurations: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    questions_all = [dict(item) for item in dataset["questions"]]
    validation_errors = validate_governed_questions(
        questions_all, notes_dir, chunk_size=500, chunk_overlap=60
    )
    split_errors = validate_split_leakage(questions_all)
    isolation = validate_dev_frozen_isolation(questions_all)
    if validation_errors or split_errors or isolation["errors"]:
        raise ValueError(
            "frozen 验收前题集校验失败：\n"
            + "\n".join(validation_errors + split_errors + isolation["errors"])
        )
    frozen_questions = [item for item in questions_all if item["split"] == "frozen"]
    if not frozen_questions:
        raise ValueError("frozen split 为空，无法验收")
    if not all(item.get("review_status") == "human_reviewed" for item in frozen_questions):
        raise ValueError("frozen 验收要求全部题目 review_status=human_reviewed")
    dataset_digest = dataset_sha256(questions_all)
    frozen_digest = frozen_subset_sha256(questions_all)

    existing = check_one_time_guard(
        record_path,
        dataset_sha256_value=dataset_digest,
        allow_new_dataset_version=allow_new_dataset_version,
    )
    del existing

    acceptance_configs = [
        dict(spec) for spec in (configurations or build_acceptance_configs(config, selection_payload))
    ]
    cutoff = int(config.get("data", {}).get("cutoff", 4))
    started_wall = time.perf_counter()

    running_record: dict[str, Any] = {
        "schema_version": "llm-compass-frozen-acceptance-v1",
        "status": "running",
        "acceptance_run_number": 1,
        "frozen_only_final_acceptance": True,
        "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": _git_commit(),
        "dataset_version": dataset.get("dataset_version", "unversioned"),
        "dataset_sha256": dataset_digest,
        "frozen_subset_sha256": frozen_digest,
        "frozen_count": len(frozen_questions),
        "selection_source": "eval/results/phase2_dev_selection.json",
        "selected_dev_config": (selection_payload.get("selection") or {}).get("selected_config"),
        "tuning_policy": "方案/参数已在 dev 预先固定；frozen 只做这一次最终验收，不根据 frozen 结果回调。",
    }
    record_path.parent.mkdir(parents=True, exist_ok=True)
    record_path.write_text(
        json.dumps(running_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    temp_dirs: list[Any] = []
    runtimes: dict[str, dict[str, Any]] = {}
    runtime_meta: dict[str, Any] = {}
    results_by_id: dict[str, dict[str, Any]] = {}
    try:
        temp = clean_temp_chroma(prefix="llm_compass_frozen_offline_")
        temp_dirs.append(temp)
        offline_settings = make_backend_settings(
            "offline", notes_dir=notes_dir, chroma_dir=Path(temp.name)
        )
        t0 = time.perf_counter()
        offline_runtime = open_backend_runtime(offline_settings)
        offline_setup_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        runtimes["offline"] = offline_runtime
        runtime_meta["offline"] = {
            "runtime_setup_ms": offline_setup_ms,
            "index": offline_runtime["index_info"].as_dict(),
            "model": {
                "model_id": getattr(
                    offline_runtime["embeddings"], "model_id", offline_settings.embedding_model
                ),
                "dimension": getattr(
                    offline_runtime["embeddings"],
                    "dimension",
                    offline_settings.offline_embedding_dim,
                ),
                "note": "hash-embed-v1（非语义模型）",
            },
        }
        if any(spec["backend"] == "semantic" for spec in acceptance_configs):
            temp2 = clean_temp_chroma(prefix="llm_compass_frozen_semantic_")
            temp_dirs.append(temp2)
            semantic_settings = make_backend_settings(
                "semantic",
                notes_dir=notes_dir,
                chroma_dir=Path(temp2.name),
                semantic_local_files_only=semantic_local_files_only,
            )
            t1 = time.perf_counter()
            semantic_runtime = open_backend_runtime(semantic_settings)
            semantic_setup_ms = round((time.perf_counter() - t1) * 1000.0, 2)
            runtimes["semantic"] = semantic_runtime
            runtime_meta["semantic"] = {
                "runtime_setup_ms": semantic_setup_ms,
                "index": semantic_runtime["index_info"].as_dict(),
                "model": semantic_runtime["embeddings"].model_info(),
            }

        for spec in acceptance_configs:
            backend = spec["backend"]
            mode = spec["mode"]
            params = dict(spec.get("params") or {})
            runtime = offline_runtime if mode == "bm25" or backend == "offline" else runtimes[backend]
            results_by_id[spec["config_id"]] = evaluate_mode(
                frozen_questions,
                backend=backend,
                mode=mode,
                params=params,
                vector_store=runtime["vector_store"],
                split_docs=runtime["split_docs"],
                bm25=runtime["bm25"],
                cutoff=cutoff,
                warmup=warmup,
            )
            results_by_id[spec["config_id"]]["config_source"] = spec.get("source")
            if spec.get("dev_selected_config_id") is not None:
                results_by_id[spec["config_id"]]["dev_selected_config_id"] = spec[
                    "dev_selected_config_id"
                ]
    except Exception as exc:  # noqa: BLE001
        for runtime in runtimes.values():
            close_backend_runtime(runtime)
        for temp_item in temp_dirs:
            temp_item.cleanup()
        failed_record = dict(running_record)
        failed_record.update(
            {
                "status": "failed",
                "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "error_type": type(exc).__name__,
                "error": str(exc)[:500],
                "note": "验收未完成；修正技术问题后可重跑（仅 status=completed 禁止重跑）",
            }
        )
        record_path.write_text(
            json.dumps(failed_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        raise

    for runtime in runtimes.values():
        close_backend_runtime(runtime)
    for temp_item in temp_dirs:
        temp_item.cleanup()

    attribution = _summarize_attribution(results_by_id)
    selected_id = "selected_dev_plan"
    comparisons: dict[str, Any] = {}
    if "bm25" in results_by_id and selected_id in results_by_id:
        comparisons["selected_dev_plan_vs_bm25"] = {
            "reference_config": "bm25",
            "candidate_config": selected_id,
            **diff_mode_rows(
                results_by_id["bm25"]["per_question"],
                results_by_id[selected_id]["per_question"],
            ),
        }
    if "semantic_vector" in results_by_id and selected_id in results_by_id:
        comparisons["selected_dev_plan_vs_semantic_vector"] = {
            "reference_config": "semantic_vector",
            "candidate_config": selected_id,
            **diff_mode_rows(
                results_by_id["semantic_vector"]["per_question"],
                results_by_id[selected_id]["per_question"],
            ),
        }
    if "semantic_hybrid_default" in results_by_id and selected_id in results_by_id:
        comparisons["selected_dev_plan_vs_semantic_hybrid_default"] = {
            "reference_config": "semantic_hybrid_default",
            "candidate_config": selected_id,
            **diff_mode_rows(
                results_by_id["semantic_hybrid_default"]["per_question"],
                results_by_id[selected_id]["per_question"],
            ),
        }

    payload: dict[str, Any] = {
        **running_record,
        "status": "completed",
        "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_seconds": round(time.perf_counter() - started_wall, 2),
        "dataset_sha256": dataset_digest,
        "frozen_subset_sha256": frozen_digest,
        "dataset": {
            "dataset_version": dataset.get("dataset_version", "unversioned"),
            "dataset_sha256": dataset_digest,
            "frozen_subset_sha256": frozen_digest,
            "frozen_count": len(frozen_questions),
            "answerability_counts": {
                value: sum(
                    1 for item in frozen_questions if item["answerability"] == value
                )
                for value in ("answerable", "partial", "unanswerable")
            },
            "query_type_counts": {
                value: sum(1 for item in frozen_questions if item["query_type"] == value)
                for value in sorted({item["query_type"] for item in frozen_questions})
            },
            "review_status_counts": {
                value: sum(1 for item in frozen_questions if item["review_status"] == value)
                for value in sorted({item["review_status"] for item in frozen_questions})
            },
            "dev_isolation": isolation,
        },
        "evaluation": {
            "scope": "frozen_final_acceptance_static_retrieval_only",
            "frozen_only_once": True,
            "acceptance_run_number": 1,
            "cutoff": cutoff,
            "primary_cutoff": 3,
            "backends": runtime_meta,
            "semantic_model": semantic_model_spec(),
            "frozen_policy": (
                "frozen 只用于最终验收；本记录在 dev 方案/代码冻结后生成一次，"
                "未根据 frozen 结果调参；后续若需修改必须递增 dataset_version 并另建 dev。"
            ),
            "generative_eval_note": (
                "未运行真实 LLM grade/生成模型；partial/unanswerable 的生成式拒答/处理结果"
                "明确标注“未评测”，不伪造；仅评测静态检索与检索支持证据。"
            ),
            "configurations": acceptance_configs,
        },
        "results": results_by_id,
        "attribution": attribution,
        "comparisons": comparisons,
    }
    record_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_acceptance_report(payload), encoding="utf-8")
    return payload


def _fmt_answerable_row(config_id: str, result: Mapping[str, Any]) -> str:
    m = result["summary"]["answerable"]
    return (
        f"| `{config_id}` / {result['backend']}/{result['mode']} | "
        f"{m['hit_at_3']}/{m['count']} | {m['hit_at_4']}/{m['count']} | "
        f"{m['mrr_at_3']:.4f} | {m['ndcg_at_3']:.4f} | {m['ndcg_at_4']:.4f} | "
        f"{m['latency_mean_ms']:.2f} |"
    )


def render_acceptance_report(payload: Mapping[str, Any]) -> str:
    dataset = payload["dataset"]
    results = payload["results"]
    configs = payload["evaluation"]["configurations"]
    lines: list[str] = [
        "# LLM Compass 阶段二第二部分：Frozen 32 题一次性最终验收",
        "",
        f"- 验收状态：`{payload['status']}`；验收次数标记：`acceptance_run_number={payload['acceptance_run_number']}`（frozen 只允许一次最终验收）",
        f"- 完成时间（UTC）：`{payload['finished_at_utc']}`；耗时 {payload['duration_seconds']} 秒",
        f"- 代码 commit：`{payload.get('code_commit') or '未记录'}`",
        f"- 数据版本：`{dataset['dataset_version']}`（dataset_sha256 `{dataset['dataset_sha256']}`）",
        f"- frozen 子集 sha256：`{dataset['frozen_subset_sha256']}`（{dataset['frozen_count']} 题）",
        f"- frozen 审核状态：{dataset['review_status_counts']}；answerability：{dataset['answerability_counts']}；"
        f"query_type：{dataset['query_type_counts']}",
        f"- dev/frozen 隔离检查：isolated={dataset['dev_isolation']['isolated']}，"
        f"shared_gold={dataset['dev_isolation']['shared_gold_count']}，"
        f"最大跨 split query 相似度={dataset['dev_isolation']['max_query_similarity']}",
        "",
        "## 1. 验收口径与边界",
        "",
        "- 本次是 frozen 32 题的**一次性静态检索最终验收**；方案/参数来自冻结前的 dev 结果"
        "（`eval/results/phase2_dev_selection.json`），未用 frozen 调参。",
        f"- dev 选出的方案：`{(payload.get('selected_dev_config') or {}).get('config_id', '无（回退 BM25）')}`；"
        f"参数：`{(payload.get('selected_dev_config') or {}).get('params')}`。",
        "- 只评测检索（Hit@3/4、MRR、nDCG、支持证据 recall、延迟）；"
        "**不运行 LLM grade/生成，partial/unanswerable 的生成式拒答/处理结果未评测，不伪造。**",
        "- `hybrid+rerank` 使用本地确定性词面重排示例，不是 Cross-Encoder 语义重排模型。",
        "",
        "## 2. 语义模型配置（精确版本）",
        "",
        f"- 模型：`{payload['evaluation']['semantic_model']['model_id']}` @ "
        f"`{payload['evaluation']['semantic_model']['revision']}`",
        f"- 来源/许可：{payload['evaluation']['semantic_model']['source_url']} / "
        f"{payload['evaluation']['semantic_model']['license']}",
        f"- 权重：{payload['evaluation']['semantic_model']['weights_file']} "
        f"({payload['evaluation']['semantic_model']['weights_size_bytes']} bytes, "
        f"sha256 `{payload['evaluation']['semantic_model']['weights_sha256']}`)",
        f"- 查询/文档指令：`{payload['evaluation']['semantic_model']['query_instruction']}` / "
        f"`{payload['evaluation']['semantic_model']['document_instruction']!r}`；"
        f"归一化={payload['evaluation']['semantic_model']['normalize_embeddings']}",
        f"- 依赖：{payload['evaluation']['semantic_model']['dependency_versions']}",
        "",
        "## 3. Frozen answerable 16 题检索结果（分母仅 answerable，系统错误单独排除）",
        "",
        "| 配置 | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | 延迟均值 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for spec in configs:
        result = results.get(spec["config_id"])
        if result:
            lines.append(_fmt_answerable_row(spec["config_id"], result))
    lines.extend(
        [
            "",
            "## 4. Frozen 按题型分层（answerable：paraphrase 8、multi_hop 8）",
            "",
            "| 配置 | paraphrase Hit@3 / nDCG@3 | multi_hop Hit@3 / nDCG@3 | partial 支持证据 Hit@4 / recall@4 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for spec in configs:
        result = results.get(spec["config_id"])
        if not result:
            continue
        summary = result["summary"]
        para = summary["by_query_type"].get("paraphrase") or {"count": 0}
        mh = summary["by_query_type"].get("multi_hop") or {"count": 0}
        partial = summary["partial"]
        lines.append(
            f"| `{spec['config_id']}` | "
            f"{para.get('hit_at_3')}/{para.get('count')}, {para.get('ndcg_at_3', 0):.3f} | "
            f"{mh.get('hit_at_3')}/{mh.get('count')}, {mh.get('ndcg_at_3', 0):.3f} | "
            f"{partial['supporting_evidence_hit_at_4']:.3f} / "
            f"{partial['supporting_evidence_recall_at_4']:.3f} |"
        )
    lines.extend(
        [
            "",
            "## 5. Partial / Unanswerable 与系统错误",
            "",
            "- Partial 8 题：只报告已覆盖部分的 gold 支持证据检索（Hit@4 / recall@4，**不是 Hit@k**）；"
            "未运行生成模型，部分回答质量未评测。",
            "- Unanswerable 8 题：不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成，本次**未评测**，不伪造。",
        ]
    )
    for spec in configs:
        result = results.get(spec["config_id"])
        if not result:
            continue
        summary = result["summary"]
        lines.append(
            f"- `{spec['config_id']}`：partial 支持 Hit@4={summary['partial']['supporting_evidence_hit_at_4']:.3f}，"
            f"unanswerable 生成式拒答=未评测（{summary['unanswerable']['count']} 题），"
            f"system_errors={summary['system_errors']['count']}"
            + (f" {summary['system_errors']['by_code']}" if summary["system_errors"]["by_code"] else "")
        )
    lines.extend(
        [
            "",
            "## 6. 错例归因（frozen 失败样本）",
            "",
            "| 配置 | hit | candidate_recall_shortage | rrf_ranking_degradation | rerank_misranking | ranking_shortfall | data_or_gold_issue | system_error |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for spec in configs:
        entry = payload["attribution"]["by_config"].get(spec["config_id"])
        if not entry:
            continue
        counts = entry["counts"]
        lines.append(
            f"| `{spec['config_id']}` | {counts.get('hit', 0)} | "
            f"{counts.get('candidate_recall_shortage', 0)} | "
            f"{counts.get('rrf_ranking_degradation', 0)} | "
            f"{counts.get('rerank_misranking', 0)} | "
            f"{counts.get('ranking_shortfall', 0)} | "
            f"{counts.get('data_or_gold_issue', 0)} | "
            f"{counts.get('system_error', 0)} |"
        )
    for spec in configs:
        entry = payload["attribution"]["by_config"].get(spec["config_id"])
        if not entry or not entry["failure_details"]:
            continue
        lines.append("")
        lines.append(f"- `{spec['config_id']}` 失败明细：")
        for detail in entry["failure_details"]:
            lines.append(
                f"  - {detail['id']}（{detail['query_type']}, rank={detail['rank']}, "
                f"{detail['category']}）：{detail['note']}"
            )

    lines.extend(
        [
            "",
            "## 7. 逐题证据（compact；完整候选来源/融合前后位置/延迟见 JSON）",
            "",
            "- 机器可读逐题证据：`eval/results/phase2_frozen_acceptance.json` 的"
            " `results.<config>.per_question[*].candidate_pools` 与 `attribution`；",
            "- 下列为各配置的 complete rank（`–` = 未在 top-4 完整命中）；"
            "`partial` 题 rank 为支持证据 complete rank，unanswerable 无 gold。",
            "",
        ]
    )
    config_ids = [spec["config_id"] for spec in configs]
    lines.append("| id | type | answerability | " + " | ".join(f"`{cid}`" for cid in config_ids) + " |")
    lines.append("| --- | --- | --- | " + " | ".join("---:" for _ in config_ids) + " |")
    all_rows_by_config = {
        cid: {row["id"]: row for row in results[cid]["per_question"]}
        for cid in config_ids
    }
    first_config_rows = results[config_ids[0]]["per_question"] if config_ids else []
    for row0 in first_config_rows:
        qid = row0["id"]
        cells = []
        for cid in config_ids:
            rank = all_rows_by_config[cid][qid]["rank"]
            cells.append(str(rank) if rank is not None else "–")
        lines.append(
            f"| {qid} | {row0['query_type']} | {row0['answerability']} | "
            + " | ".join(cells)
            + " |"
        )

    lines.extend(
        [
            "",
            "## 8. 结论（如实报告，包括负结果）",
            "",
        ]
    )
    selected_result = results.get("selected_dev_plan")
    bm25_result = results.get("bm25")
    if selected_result and bm25_result:
        sel = selected_result["summary"]["answerable"]
        bm = bm25_result["summary"]["answerable"]
        lines.append(
            f"- Dev 选定方案在 frozen answerable（n={sel['count']}）上：Hit@3 "
            f"{sel['hit_at_3']}/{sel['count']}、Hit@4 {sel['hit_at_4']}/{sel['count']}、"
            f"nDCG@3 {sel['ndcg_at_3']:.4f}、MRR@3 {sel['mrr_at_3']:.4f}；"
            f"BM25：Hit@3 {bm['hit_at_3']}/{bm['count']}、Hit@4 {bm['hit_at_4']}/{bm['count']}、"
            f"nDCG@3 {bm['ndcg_at_3']:.4f}、MRR@3 {bm['mrr_at_3']:.4f}。"
        )
        semantic_best = []
        for spec in configs:
            if spec["backend"] != "semantic":
                continue
            res = results.get(spec["config_id"])
            if res:
                m = res["summary"]["answerable"]
                semantic_best.append((spec["config_id"], m))
        if semantic_best:
            best_id, best_m = max(
                semantic_best, key=lambda pair: (pair[1]["ndcg_at_3"], pair[1]["hit_at_3"])
            )
            lines.append(
                f"- 全部语义配置在 frozen 上 answerable nDCG@3 最佳：`{best_id}` "
                f"({best_m['ndcg_at_3']:.4f}, Hit@3 {best_m['hit_at_3']}/{best_m['count']})；"
                f"BM25 为 nDCG@3 {bm['ndcg_at_3']:.4f}、Hit@3 {bm['hit_at_3']}/{bm['count']}；"
                "该比较仅用于如实报告验收结果，**不得据此回到 dev/frozen 调参**。"
            )
        beats = (
            sel["ndcg_at_3"] > bm["ndcg_at_3"]
            or (
                sel["ndcg_at_3"] == bm["ndcg_at_3"]
                and sel["hit_at_3"] > bm["hit_at_3"]
            )
        )
        lines.append(
            f"- 结论：dev 选定方案是否优于 BM25：**{'是' if beats else '否'}**；"
            "无论结果好坏均已如实记录，后续若需调整必须递增 dataset_version 并另建 dev。"
        )
    else:
        lines.append("- 本次验收配置中缺少 selected_dev_plan 或 bm25，无法给出对比结论。")

    lines.extend(
        [
            "",
            "- 说明：本报告只记录一次 frozen 最终验收；未根据 frozen 结果修改题目、gold、模型或参数。",
            "- 生成式拒答/部分回答质量：**未评测**（未运行真实生成模型）。",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Frozen 32 题一次性最终验收")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--notes-dir", default="notes")
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--selection", default=DEFAULT_SELECTION)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--report", default=DEFAULT_REPORT)
    parser.add_argument("--semantic-local-files-only", action="store_true")
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument("--allow-new-dataset-version", action="store_true")
    args = parser.parse_args(argv)
    record_path = _resolve(args.out)
    report_path = _resolve(args.report)
    selection_path = _resolve(args.selection)
    try:
        dataset = load_governed_dataset(_resolve(args.dataset))
        config = json.loads(_resolve(args.config).read_text(encoding="utf-8"))
        if not selection_path.exists():
            print(
                f"缺少 dev 方案选择结果 {selection_path}；请先运行 "
                "`python eval/run_phase2_experiments.py --semantic-local-files-only` 并冻结方案。",
                file=sys.stderr,
            )
            return 2
        selection_payload = json.loads(selection_path.read_text(encoding="utf-8"))
        payload = run_frozen_acceptance(
            dataset,
            selection_payload,
            config,
            notes_dir=_resolve(args.notes_dir),
            record_path=record_path,
            report_path=report_path,
            semantic_local_files_only=args.semantic_local_files_only,
            warmup=not args.no_warmup,
            allow_new_dataset_version=args.allow_new_dataset_version,
        )
    except FrozenAcceptanceAlreadyCompleted as exc:
        print(f"拒绝重复验收: {exc}", file=sys.stderr)
        return 3
    except CompassError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"提示: {exc.hint}", file=sys.stderr)
        return exc.exit_code
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"验收配置/数据错误: {exc}", file=sys.stderr)
        return 2

    print("Frozen 最终验收完成（一次性）：")
    for spec in payload["evaluation"]["configurations"]:
        result = payload["results"].get(spec["config_id"])
        if not result:
            continue
        m = result["summary"]["answerable"]
        print(
            f"  {spec['config_id']} ({result['backend']}/{result['mode']}): "
            f"Hit@3={m['hit_at_3']}/{m['count']} Hit@4={m['hit_at_4']}/{m['count']} "
            f"nDCG@3={m['ndcg_at_3']:.4f}"
        )
    print(f"验收记录 JSON: {record_path}")
    print(f"验收报告: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
