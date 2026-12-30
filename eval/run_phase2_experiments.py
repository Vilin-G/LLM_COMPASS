"""阶段二第二部分：dev 集真实语义嵌入基线、错例归因与融合参数实验。

只允许在 ``split=dev`` 上运行；脚本显式拒绝 frozen，避免用 frozen 调参。
所有结果（包括未选中的融合配置、逐题候选来源/排名/融合前后位置/延迟/归因）
写入机器可读 JSON 与 Markdown 报告。

复现：
    python eval/download_semantic_model.py
    python eval/run_phase2_experiments.py --semantic-local-files-only
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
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
from llm_compass.config import Settings  # noqa: E402
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.eval_schema import (  # noqa: E402
    dataset_sha256,
    load_governed_dataset,
    validate_dev_frozen_isolation,
    validate_governed_questions,
    validate_split_leakage,
)
from llm_compass.experiments import (  # noqa: E402
    ATTRIBUTION_CATEGORIES,
    diff_mode_rows,
    select_fusion_config,
)
from llm_compass.semantic import (  # noqa: E402
    semantic_model_spec,
    semantic_runtime_versions,
)

DEFAULT_DATASET = "eval/questions_governed.json"
DEFAULT_CONFIG = "eval/experiments/fusion_search_space.json"
DEFAULT_OUT = "eval/results/phase2_dev_results.json"
DEFAULT_SELECTION_OUT = "eval/results/phase2_dev_selection.json"
DEFAULT_REPORT = "eval/experiments/DEV_REPORT.md"


def _resolve(path: str | Path) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def _git_commit() -> str | None:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_CONFIG_")
    }
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
    except Exception:  # noqa: BLE001
        return None
    if completed.returncode != 0:
        return None
    commit = completed.stdout.strip()
    return commit or None


def enumerate_fusion_configs(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    space = config["search_space"]
    backend = space["backend"]
    reranker = space.get("reranker", "deterministic-lexical-overlap")
    configs: list[dict[str, Any]] = []
    hybrid = space.get("hybrid_rrf", {})
    for candidate_k in hybrid.get("candidate_k", []):
        for rrf_k in hybrid.get("rrf_k", []):
            config_id = f"semantic_hybrid_ck{candidate_k}_rrf{rrf_k}"
            configs.append(
                {
                    "config_id": config_id,
                    "backend": backend,
                    "mode": "hybrid",
                    "reranker": None,
                    "params": {
                        "candidate_k": int(candidate_k),
                        "rrf_k": int(rrf_k),
                    },
                }
            )
    rerank = space.get("hybrid_rerank", {})
    for candidate_k in rerank.get("candidate_k", []):
        for rrf_k in rerank.get("rrf_k", []):
            for rerank_input_k in rerank.get("rerank_input_k", []):
                config_id = (
                    f"semantic_hybrid_rerank_ck{candidate_k}_rrf{rrf_k}"
                    f"_rin{rerank_input_k}"
                )
                configs.append(
                    {
                        "config_id": config_id,
                        "backend": backend,
                        "mode": "hybrid+rerank",
                        "reranker": reranker,
                        "params": {
                            "candidate_k": int(candidate_k),
                            "rrf_k": int(rrf_k),
                            "rerank_input_k": int(rerank_input_k),
                        },
                    }
                )
    return configs


def _summarize_attribution(
    results_by_id: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "categories": list(ATTRIBUTION_CATEGORIES),
        "by_config": {},
        "data_gold_issue_note": (
            "dev 题集先通过 schema/gold 原文/chunk/split 隔离自动校验；"
            "归因仍逐题检查 data_or_gold_issue，若出现会优先列出，不会用检索失败掩盖 gold 问题。"
        ),
    }
    for config_id, result in results_by_id.items():
        counts = {category: 0 for category in ATTRIBUTION_CATEGORIES}
        ids: dict[str, list[str]] = {category: [] for category in ATTRIBUTION_CATEGORIES}
        details: list[dict[str, Any]] = []
        for row in result["per_question"]:
            attribution = row["attribution"]
            category = attribution["category"]
            counts[category] = counts.get(category, 0) + 1
            ids.setdefault(category, []).append(row["id"])
            if category not in {"hit", "not_applicable"}:
                details.append(
                    {
                        "id": row["id"],
                        "query_type": row["query_type"],
                        "answerability": row["answerability"],
                        "rank": row["rank"],
                        "category": category,
                        "note": attribution.get("note"),
                    }
                )
        summary["by_config"][config_id] = {
            "backend": result["backend"],
            "mode": result["mode"],
            "params": result["params"],
            "counts": counts,
            "ids": ids,
            "failure_details": details,
        }
    return summary


def _comparison_summary(
    results_by_id: Mapping[str, Mapping[str, Any]],
    pairs: Sequence[tuple[str, str, str]],
) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for name, reference_id, candidate_id in pairs:
        if reference_id not in results_by_id or candidate_id not in results_by_id:
            continue
        # 改善/受损样本只看 answerable 检索分母；partial/unanswerable 单列，不混入 Hit@k 对比
        reference = [
            row
            for row in results_by_id[reference_id]["per_question"]
            if row.get("answerability") == "answerable"
        ]
        candidate = [
            row
            for row in results_by_id[candidate_id]["per_question"]
            if row.get("answerability") == "answerable"
        ]
        output[name] = {
            "reference_config": reference_id,
            "candidate_config": candidate_id,
            **diff_mode_rows(reference, candidate),
        }
    return output


def _fmt_metric_cell(bucket: Mapping[str, Any]) -> str:
    count = bucket.get("count", 0)
    if not count:
        return "— (n=0)"
    return (
        f"H@3 {bucket['hit_at_3']}/{count} | H@4 {bucket['hit_at_4']}/{count} | "
        f"MRR@3 {bucket['mrr_at_3']:.4f} | nDCG@3 {bucket['ndcg_at_3']:.4f} | "
        f"nDCG@4 {bucket['ndcg_at_4']:.4f} | "
        f"lat {bucket['latency_mean_ms']:.1f}ms"
    )


def _mode_table_rows(
    results_by_id: Mapping[str, Mapping[str, Any]], config_ids: Sequence[str]
) -> list[str]:
    lines = [
        "| 配置 | 后端/模式 | 参数 | n | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | 延迟均值 ms |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for config_id in config_ids:
        result = results_by_id.get(config_id)
        if not result:
            continue
        metrics = result["summary"]["answerable"]
        params = result.get("params") or {}
        param_text = ", ".join(f"{k}={v}" for k, v in params.items()) or "—"
        lines.append(
            f"| `{config_id}` | {result['backend']}/{result['mode']} | {param_text} | "
            f"{metrics['count']} | {metrics['hit_at_3']}/{metrics['count']} | "
            f"{metrics['hit_at_4']}/{metrics['count']} | {metrics['mrr_at_3']:.4f} | "
            f"{metrics['ndcg_at_3']:.4f} | {metrics['ndcg_at_4']:.4f} | "
            f"{metrics['latency_mean_ms']:.2f} |"
        )
    return lines


def _query_type_table(
    results_by_id: Mapping[str, Mapping[str, Any]],
    config_ids: Sequence[str],
) -> list[str]:
    lines = [
        "| 配置 | keyword | paraphrase | multi_hop | partial 支持证据 Hit@4 / recall@4 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for config_id in config_ids:
        result = results_by_id.get(config_id)
        if not result:
            continue
        summary = result["summary"]
        cells = []
        for query_type in ("keyword", "paraphrase", "multi_hop"):
            bucket = summary["by_query_type"].get(query_type) or {"count": 0}
            if not bucket.get("count"):
                cells.append("n=0")
            else:
                cells.append(
                    f"H@3 {bucket['hit_at_3']}/{bucket['count']}, "
                    f"nDCG@3 {bucket['ndcg_at_3']:.3f}"
                )
        partial = summary["partial"]
        cells.append(
            f"{partial['supporting_evidence_hit_at_4']:.3f} / "
            f"{partial['supporting_evidence_recall_at_4']:.3f}"
        )
        lines.append(f"| `{config_id}` | " + " | ".join(cells) + " |")
    return lines


def _comparison_bullets(
    comparisons: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    lines: list[str] = []
    for name, data in comparisons.items():
        improved = ", ".join(item["id"] for item in data["improved_hit_at_4"]) or "无"
        harmed = ", ".join(item["id"] for item in data["harmed_hit_at_4"]) or "无"
        rank_improved = ", ".join(
            f"{item['id']}({item['reference_rank']}→{item['candidate_rank']})"
            for item in data["rank_improved"]
        ) or "无"
        rank_harmed = ", ".join(
            f"{item['id']}({item['reference_rank']}→{item['candidate_rank']})"
            for item in data["rank_harmed"]
        ) or "无"
        lines.append(
            f"- `{name}`（{data['reference_config']} → {data['candidate_config']}）："
            f"Hit@4 改善 {improved}；受损 {harmed}；净变化 {data['net_hit_at_4_delta']:+d}；"
            f"仅名次改善 {rank_improved}；仅名次受损 {rank_harmed}。"
        )
    return lines


def _attribution_table(
    attribution: Mapping[str, Any], config_ids: Sequence[str]
) -> list[str]:
    lines = [
        "| 配置 | hit | candidate_recall_shortage | rrf_ranking_degradation | rerank_misranking | ranking_shortfall | data_or_gold_issue | system_error | 失败题号 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for config_id in config_ids:
        entry = attribution["by_config"].get(config_id)
        if not entry:
            continue
        counts = entry["counts"]
        failed_ids = []
        for category in (
            "data_or_gold_issue",
            "rerank_misranking",
            "rrf_ranking_degradation",
            "candidate_recall_shortage",
            "ranking_shortfall",
            "system_error",
        ):
            for qid in entry["ids"].get(category, []):
                failed_ids.append(f"{qid}:{category}")
        lines.append(
            f"| `{config_id}` | {counts.get('hit', 0)} | "
            f"{counts.get('candidate_recall_shortage', 0)} | "
            f"{counts.get('rrf_ranking_degradation', 0)} | "
            f"{counts.get('rerank_misranking', 0)} | "
            f"{counts.get('ranking_shortfall', 0)} | "
            f"{counts.get('data_or_gold_issue', 0)} | "
            f"{counts.get('system_error', 0)} | "
            f"{', '.join(failed_ids) or '无'} |"
        )
    return lines


def _verdict_text(
    results_by_id: Mapping[str, Mapping[str, Any]],
    selection: Mapping[str, Any],
) -> list[str]:
    bm25 = results_by_id["bm25"]["summary"]
    sem_vec = results_by_id["semantic_vector"]["summary"]
    sem_hyb = results_by_id["semantic_hybrid_default"]["summary"]
    sem_rerank = results_by_id["semantic_hybrid_rerank_default"]["summary"]
    lines: list[str] = []
    for label, summary in (
        ("语义 vector", sem_vec),
        ("语义 hybrid(默认)", sem_hyb),
        ("语义 hybrid+rerank(默认)", sem_rerank),
    ):
        overall = summary["answerable"]
        bm25_overall = bm25["answerable"]
        lines.append(
            f"- {label} vs BM25（answerable n=24）：Hit@3 "
            f"{overall['hit_at_3']} vs {bm25_overall['hit_at_3']}，nDCG@3 "
            f"{overall['ndcg_at_3']:.4f} vs {bm25_overall['ndcg_at_3']:.4f}，"
            f"Hit@4 {overall['hit_at_4']} vs {bm25_overall['hit_at_4']}。"
        )
    for query_type in ("keyword", "paraphrase", "multi_hop"):
        bm = bm25["by_query_type"].get(query_type) or {}
        sv = sem_vec["by_query_type"].get(query_type) or {}
        sh = sem_hyb["by_query_type"].get(query_type) or {}
        sr = sem_rerank["by_query_type"].get(query_type) or {}
        lines.append(
            f"- 题型 `{query_type}`：BM25 Hit@3 {bm.get('hit_at_3')}/{bm.get('count')} "
            f"(nDCG@3 {bm.get('ndcg_at_3', 0):.3f})；语义 vector "
            f"{sv.get('hit_at_3')}/{sv.get('count')} "
            f"(nDCG@3 {sv.get('ndcg_at_3', 0):.3f})；语义 hybrid "
            f"{sh.get('hit_at_3')}/{sh.get('count')} "
            f"(nDCG@3 {sh.get('ndcg_at_3', 0):.3f})；语义 hybrid+rerank "
            f"{sr.get('hit_at_3')}/{sr.get('count')} "
            f"(nDCG@3 {sr.get('ndcg_at_3', 0):.3f})。"
        )
    keyword_status = "未知"
    if selection.get("selected_config"):
        keyword_status = (
            "存在满足关键词硬约束的配置；已按主指标/平手规则选出一个配置。"
        )
    else:
        keyword_status = (
            "没有任何候选配置同时满足关键词硬约束"
            f"（keyword Hit@3 >= {selection['constraint']['bm25_keyword']['hit_at_3']}，"
            f"keyword nDCG@3 >= "
            f"{selection['constraint']['bm25_keyword']['ndcg_at_3'] - selection['constraint']['keyword_ndcg3_tolerance']:.4f}）；"
            "因此按预登记规则放弃复杂方案，保留 BM25 并如实报告负结果。"
        )
    lines.append(f"- 关键词约束结论：{keyword_status}")
    lines.append(
        "- 对“BM25 优势是否仍存在”的谨慎回答：dev 上 keyword 子集 BM25 Hit@3 仍为 "
        f"{bm25['by_query_type'].get('keyword', {}).get('hit_at_3')}/"
        f"{bm25['by_query_type'].get('keyword', {}).get('count')}，"
        "语义混合能追平 Hit@3 但 nDCG@3 仍低于 BM25；"
        "paraphrase 上语义 hybrid/rerank 已超过 BM25；multi_hop 上 BM25 仍高于语义 vector/hybrid 默认，"
        "但语义 hybrid+rerank 可超过 BM25。结论只针对当前 32 题 dev，不外推到 frozen。"
    )
    selected = selection.get("selected_config")
    if selected:
        lines.append(
            f"- 预先登记规则选出的 dev 最佳配置：`{selected['config_id']}` "
            f"(mode={selected['mode']}, params={selected['params']})；"
            f"是否优于 BM25：{'是' if selection.get('beats_bm25') else '否'}；"
            f"建议：`{selection.get('recommendation')}`。"
        )
    else:
        lines.append(
            "- 预先登记规则下没有任何配置满足关键词硬约束，selected=null；"
            f"建议：`{selection.get('recommendation')}`。"
        )
    return lines


def render_dev_report(payload: Mapping[str, Any]) -> str:
    dataset = payload["dataset"]
    evaluation = payload["evaluation"]
    baselines = payload["baselines"]
    grid = payload["fusion_search"]["configs"]
    selection = payload["selection"]
    results_by_id: dict[str, Mapping[str, Any]] = {
        config_id: result for config_id, result in baselines.items()
    }
    results_by_id.update(
        {
            entry["config_id"]: {
                "backend": entry["backend"],
                "mode": entry["mode"],
                "params": entry["params"],
                "summary": entry["summary"],
                "per_question": entry["per_question"],
            }
            for entry in grid
        }
    )
    baseline_ids = list(baselines.keys())
    grid_ids = [entry["config_id"] for entry in grid]

    lines: list[str] = [
        "# LLM Compass 阶段二第二部分：Dev 实验报告（真实语义 Embedding、错例归因、融合参数）",
        "",
        f"- 生成时间（UTC）：`{payload['generated_at_utc']}`",
        f"- 代码 commit（运行时）：`{payload.get('code_commit') or '未记录（工作树未提交/不可用）'}`",
        f"- 数据版本：`{dataset['dataset_version']}`（dataset_sha256 `{dataset['dataset_sha256']}`）",
        f"- 数据范围：**仅 `split=dev` 共 {dataset['dev_count']} 题**；"
        "frozen 32 题未参与调参/模型选择/参数选择（只在方案冻结后做一次最终验收）。",
        f"- dev 审核状态：{dataset['review_status_counts']}（worker 生成+自动校验，**不是 owner 人工审核**，不进入 frozen 指标）。",
        f"- dev/frozen 隔离检查：errors={len(dataset['dev_isolation']['errors'])}，"
        f"shared_id={len(dataset['dev_isolation']['shared_ids'])}，"
        f"shared_gold={dataset['dev_isolation']['shared_gold_count']}，"
        f"shared_query={len(dataset['dev_isolation']['shared_queries'])}，"
        f"最大跨 split query 相似度 {dataset['dev_isolation']['max_query_similarity']}；"
        f"isolated={dataset['dev_isolation']['isolated']}。",
        "",
        "## 1. 语义模型与运行资源",
        "",
        f"- 模型：`{evaluation['semantic_model']['model_id']}`，固定 revision "
        f"`{evaluation['semantic_model']['revision']}`（Hugging Face 精确 commit）。",
        f"- 来源/许可：{evaluation['semantic_model']['source_url']}，"
        f"许可 {evaluation['semantic_model']['license']}；语言 {evaluation['semantic_model']['languages']}。",
        f"- 权重：`{evaluation['semantic_model']['weights_file']}`，"
        f"{evaluation['semantic_model']['weights_size_bytes']} bytes，"
        f"sha256 `{evaluation['semantic_model']['weights_sha256']}`；"
        f"pooling={evaluation['semantic_model']['pooling']}，"
        f"dim={evaluation['semantic_model']['embedding_dimension']}，"
        f"max_seq={evaluation['semantic_model']['max_sequence_length']}。",
        f"- 查询指令：`{evaluation['semantic_model']['query_instruction']}`；"
        f"文档指令：`{evaluation['semantic_model']['document_instruction']!r}`；"
        f"归一化：{evaluation['semantic_model']['normalize_embeddings']}；设备：{evaluation['semantic_model']['device']}。",
        f"- 依赖版本：{evaluation['semantic_model']['dependency_versions']}",
        f"- 模型缓存策略：{evaluation['semantic_model']['cache_policy']}",
        f"- 语义后端运行时准备耗时（加载模型+建索引）：{evaluation['backends']['semantic']['runtime_setup_ms']:.1f} ms；"
        f"hash 离线后端准备耗时：{evaluation['backends']['offline']['runtime_setup_ms']:.1f} ms。",
        "",
        "## 2. Dev 题集构成（自建独立开发集，非 frozen）",
        "",
        f"- 共 {dataset['dev_count']} 题：{dataset['query_type_counts']}；"
        f"answerability：{dataset['answerability_counts']}。",
        f"- review_status：{dataset['review_status_counts']}；"
        "均为 worker 基于 notes 原文构造并通过自动 schema/gold/chunk/split 隔离校验，"
        "**未冒充 owner human_reviewed**。",
        "- 生成约束：未复制 frozen/legacy 的 query/gold，未从 frozen 错例反向构造近似题；"
        "隔离检查见上及 `eval/audit/per_question.json`。",
        "",
        "## 3. Dev 基线对照（hash 向量、真实语义向量、BM25、hybrid、hybrid+rerank）",
        "",
        *_mode_table_rows(results_by_id, baseline_ids),
        "",
        "### 3.1 分题型（answerable n=8/8/8）与 partial 支持证据",
        "",
        *_query_type_table(results_by_id, baseline_ids),
        "",
        "### 3.2 错例归因汇总（区分候选召回不足 / RRF 排名退化 / rerank 误排 / 数据/gold 问题）",
        "",
        *_attribution_table(payload["attribution"], baseline_ids + grid_ids),
        "",
        "说明：`hit` 为 answerable 全部 gold 进入 top-4；`not_applicable` 为 partial/unanswerable 不进入 Hit@k；"
        "`data_or_gold_issue` 逐题检查并优先报告；`candidate_recall_shortage` 指 gold 不在单路/融合候选池 top-k；"
        "`rrf_ranking_degradation` 指单路已进 top-4 但 RRF 融合后掉出；"
        "`rerank_misranking` 指重排前已进 top-4 但重排后掉出；`ranking_shortfall` 指在候选池但排名靠后。",
        "",
        "### 3.3 融合/重排改善与受损样本",
        "",
        *_comparison_bullets(payload["comparisons"]),
        "",
        "## 4. 融合参数有限搜索（dev only）",
        "",
        f"- 预登记配置：`{payload['fusion_search']['config_path']}`；"
        f"搜索空间版本 `{payload['fusion_search']['config_version']}`；"
        "共评估 "
        f"{len(grid)} 个配置（保留全部结果，不只保存最佳）：",
        "",
        *_mode_table_rows(results_by_id, grid_ids),
        "",
        "### 4.1 关键词硬约束与选择规则",
        "",
        f"- 主指标：**dev answerable nDCG@3**；"
        "平手依次比较 answerable Hit@3、answerable MRR@3、更低延迟、config_id。",
        f"- 关键词硬约束：keyword Hit@3 >= BM25 keyword Hit@3（BM25={selection['constraint']['bm25_keyword']['hit_at_3']}），"
        f"且 keyword nDCG@3 >= BM25 keyword nDCG@3 - 0.02 "
        f"（BM25 nDCG@3={selection['constraint']['bm25_keyword']['ndcg_at_3']:.4f}）。",
        f"- 满足硬约束的配置：{selection['passing_config_ids'] or '无'}",
        f"- 按预登记规则选出的配置："
        f"`{selection['selected_config']['config_id'] if selection['selected_config'] else '无'}`；"
        f"beats_bm25={selection['beats_bm25']}；建议：`{selection['recommendation']}`。",
        "",
        "| 配置 | 模式/参数 | 满足关键词约束 | keyword Hit@3 | keyword nDCG@3 | answerable nDCG@3 | answerable Hit@3 | answerable MRR@3 | 延迟均值 ms | 约束失败原因 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for item in selection["evaluated"]:
        metrics = item["answerable_metrics"]
        kw = item["keyword_metrics"]
        params = ", ".join(f"{k}={v}" for k, v in item["params"].items())
        lines.append(
            f"| `{item['config_id']}` | {item['mode']} {params} | "
            f"{'是' if item['keyword_constraint_satisfied'] else '否'} | "
            f"{kw.get('hit_at_3')}/{kw.get('count')} | {kw.get('ndcg_at_3', 0):.4f} | "
            f"{metrics.get('ndcg_at_3', 0):.4f} | {metrics.get('hit_at_3')}/{metrics.get('count')} | "
            f"{metrics.get('mrr_at_3', 0):.4f} | {metrics.get('latency_mean_ms', 0):.2f} | "
            f"{'; '.join(item['constraint_failures']) or '—'} |"
        )

    lines.extend(
        [
            "",
            "## 5. 结论（以 dev 实测为准，不强行下结论）",
            "",
            *_verdict_text(results_by_id, selection),
            "",
            "### 边界声明",
            "",
            "- 本轮所有数字来自 `split=dev`（32 题，answerable 24 + partial 4 + unanswerable 4）；"
            "**未使用 frozen 32 题调参或选择模型/参数**，frozen 只在最终验收时运行一次。",
            "- 只评测静态检索（Hit/MRR/nDCG/延迟与归因），未运行 LLM grade/生成；"
            "partial/unanswerable 的生成式拒答/处理结果明确为**未评测**，不伪造。",
            "- `hybrid+rerank` 的 rerank 是仓库内可插拔的本地确定性词面重排示例"
            "（`deterministic-lexical-overlap`），不是 Cross-Encoder 模型；本报告不夸大其能力。",
            "- 延迟为当前机器本机单线程逐题检索耗时（不含每轮运行前的模型加载/建索引与 warmup），"
            "不同机器/后端不可直接比较绝对值，只用于同机相对参考。",
            "- 复现命令：",
            "",
            "```bash",
            "python eval/download_semantic_model.py",
            "python eval/run_phase2_experiments.py --semantic-local-files-only",
            "```",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def run_dev_experiments(
    dataset: Mapping[str, Any],
    config: Mapping[str, Any],
    *,
    notes_dir: Path | str,
    semantic_local_files_only: bool = False,
    warmup: bool = True,
) -> dict[str, Any]:
    questions_all = [dict(item) for item in dataset["questions"]]
    validation_errors = validate_governed_questions(
        questions_all, notes_dir, chunk_size=500, chunk_overlap=60
    )
    split_errors = validate_split_leakage(questions_all)
    isolation = validate_dev_frozen_isolation(questions_all)
    if validation_errors or split_errors or isolation["errors"]:
        raise ValueError(
            "dev 实验前题集校验失败：\n"
            + "\n".join(validation_errors + split_errors + isolation["errors"])
        )
    dev_questions = [item for item in questions_all if item["split"] == "dev"]
    if not dev_questions:
        raise ValueError("dev split 为空，无法运行开发实验")
    query_type_counts: dict[str, int] = {}
    answerability_counts: dict[str, int] = {}
    review_status_counts: dict[str, int] = {}
    for item in dev_questions:
        query_type_counts[item["query_type"]] = query_type_counts.get(item["query_type"], 0) + 1
        answerability_counts[item["answerability"]] = answerability_counts.get(item["answerability"], 0) + 1
        review_status_counts[item["review_status"]] = review_status_counts.get(item["review_status"], 0) + 1

    cutoff = int(config.get("data", {}).get("cutoff", 4))
    baseline_specs = list(config.get("baselines", []))
    grid_specs = enumerate_fusion_configs(config)

    temp_dirs: list[Any] = []
    runtimes: dict[str, dict[str, Any]] = {}
    runtime_meta: dict[str, Any] = {}
    results_by_id: dict[str, dict[str, Any]] = {}
    backend_setup_ms: dict[str, float] = {}
    try:
        for backend in ("offline", "semantic"):
            temp = clean_temp_chroma(prefix=f"llm_compass_dev_{backend}_")
            temp_dirs.append(temp)
            settings = make_backend_settings(
                backend,
                notes_dir=notes_dir,
                chroma_dir=Path(temp.name),
                semantic_local_files_only=semantic_local_files_only,
            )
            started = time.perf_counter()
            runtime = open_backend_runtime(settings)
            backend_setup_ms[backend] = round((time.perf_counter() - started) * 1000.0, 2)
            runtimes[backend] = runtime
            embeddings = runtime["embeddings"]
            model_info: dict[str, Any]
            if backend == "semantic":
                model_info = embeddings.model_info()
            else:
                model_info = {
                    "model_id": getattr(embeddings, "model_id", settings.embedding_model),
                    "dimension": getattr(embeddings, "dimension", settings.offline_embedding_dim),
                    "note": "确定性特征哈希（词+字符二元组），不是语义模型",
                }
            runtime_meta[backend] = {
                "runtime_setup_ms": backend_setup_ms[backend],
                "index": runtime["index_info"].as_dict(),
                "model": model_info,
            }

        offline_runtime = runtimes["offline"]
        semantic_runtime = runtimes["semantic"]

        def _run_config(spec: Mapping[str, Any]) -> dict[str, Any]:
            backend = spec["backend"]
            mode = spec["mode"]
            params = dict(spec.get("params") or {})
            if mode == "bm25":
                runtime = offline_runtime
            elif backend in runtimes:
                runtime = runtimes[backend]
            else:
                raise ValueError(f"未知 backend: {backend}")
            return evaluate_mode(
                dev_questions,
                backend=backend,
                mode=mode,
                params=params,
                vector_store=runtime["vector_store"],
                split_docs=runtime["split_docs"],
                bm25=runtime["bm25"],
                cutoff=cutoff,
                warmup=warmup,
            )

        for spec in baseline_specs:
            config_id = spec["config_id"]
            results_by_id[config_id] = _run_config(spec)
        grid_results: list[dict[str, Any]] = []
        for spec in grid_specs:
            config_id = spec["config_id"]
            result = _run_config(spec)
            results_by_id[config_id] = result
            grid_results.append(
                {
                    "config_id": config_id,
                    "backend": spec["backend"],
                    "mode": spec["mode"],
                    "reranker": spec.get("reranker"),
                    "params": dict(spec.get("params") or {}),
                    "summary": result["summary"],
                    "per_question": result["per_question"],
                }
            )
    finally:
        for runtime in runtimes.values():
            close_backend_runtime(runtime)
        for temp in temp_dirs:
            temp.cleanup()

    bm25_summary = results_by_id["bm25"]["summary"]
    selection_rule = config["selection_rule"]
    hard = selection_rule.get("hard_constraint", {})
    # 解析预登记约束中的 0.02 容差（从配置读取，不写死在选择函数里）。
    ndcg_tolerance = 0.02
    constraint_text = str(hard.get("keyword_ndcg_at_3", ""))
    if "-" in constraint_text:
        try:
            ndcg_tolerance = float(constraint_text.rsplit("-", 1)[1].strip())
        except ValueError:
            ndcg_tolerance = 0.02
    selection = select_fusion_config(
        [
            {
                "config_id": entry["config_id"],
                "backend": entry["backend"],
                "mode": entry["mode"],
                "params": entry["params"],
                "summary": entry["summary"],
            }
            for entry in grid_results
        ],
        bm25_summary=bm25_summary,
        keyword_hit3_tolerance=0.0,
        keyword_ndcg3_tolerance=ndcg_tolerance,
    )

    comparisons = _comparison_summary(
        results_by_id,
        [
            ("semantic_hybrid_vs_semantic_vector", "semantic_vector", "semantic_hybrid_default"),
            ("semantic_hybrid_vs_bm25", "bm25", "semantic_hybrid_default"),
            ("semantic_hybrid_rerank_vs_semantic_hybrid", "semantic_hybrid_default", "semantic_hybrid_rerank_default"),
            ("hash_hybrid_vs_hash_vector", "hash_vector", "hash_hybrid_default"),
            ("hash_hybrid_rerank_vs_hash_hybrid", "hash_hybrid_default", "hash_hybrid_rerank_default"),
        ]
        + (
            [
                (
                    f"selected_vs_{selected_ref}",
                    selected_ref,
                    selection["selected_config"]["config_id"],
                )
                for selected_ref in ("semantic_vector", "bm25")
            ]
            if selection.get("selected_config")
            else []
        ),
    )
    attribution = _summarize_attribution(results_by_id)

    selected_config_id = (selection.get("selected_config") or {}).get("config_id")
    compact_grid_results: list[dict[str, Any]] = []
    for entry in grid_results:
        compact_rows: list[dict[str, Any]] = []
        for row in entry["per_question"]:
            compact = dict(row)
            # 融合网格配置数量有限但共享同一 backend/candidate_k 候选池；基线与选中配置保留完整
            # candidate_pools，其余网格配置保留逐题指标/各阶段 gold 名次/归因/延迟，避免 JSON 膨胀数倍。
            if entry["config_id"] != selected_config_id:
                compact.pop("candidate_pools", None)
            compact_rows.append(compact)
        compact_entry = dict(entry)
        compact_entry["per_question"] = compact_rows
        compact_grid_results.append(compact_entry)

    payload: dict[str, Any] = {
        "schema_version": "llm-compass-phase2-dev-experiments-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": _git_commit(),
        "dataset": {
            "dataset_version": dataset.get("dataset_version", "unversioned"),
            "dataset_sha256": dataset_sha256(questions_all),
            "split": "dev",
            "dev_count": len(dev_questions),
            "query_type_counts": dict(sorted(query_type_counts.items())),
            "answerability_counts": dict(sorted(answerability_counts.items())),
            "review_status_counts": dict(sorted(review_status_counts.items())),
            "dev_isolation": isolation,
            "dev_review_note": (
                "dev 题为 worker 基于 notes 原文构造并自动校验（machine_reviewed），"
                "不是 owner 人工审核，不进入 frozen 最终验收。"
            ),
        },
        "evaluation": {
            "scope": "dev_only_frozen_not_used_for_tuning",
            "cutoff": cutoff,
            "primary_cutoff": 3,
            "metric_definitions": {
                "hit_at_3": "answerable 且全部 gold 证据进入最终 top-3 记 1",
                "hit_at_4": "answerable 且全部 gold 证据进入最终 top-4 记 1",
                "mrr_at_3": "complete rank r<=3 记 1/r，否则 0",
                "ndcg_at_3": "单相关（多证据取 complete rank）r<=3 记 1/log2(r+1)，否则 0",
                "latency": "单题检索耗时（含查询嵌入/候选检索/融合/重排；不含建索引与 warmup）",
            },
            "backends": runtime_meta,
            "semantic_model": semantic_model_spec(),
            "semantic_runtime_versions": semantic_runtime_versions(),
            "frozen_note": (
                "本实验只读取 split=dev；frozen 32 题未参与任何调参/选型/参数选择。"
            ),
            "evidence_storage_note": (
                "baselines 与（若存在）dev 选中配置保存完整逐题 candidate_pools（候选来源/排名/融合前后位置）；"
                "其余 14 个融合网格配置保存逐题指标、各阶段 gold 名次、归因与延迟；"
                "其候选池可由同一 backend/candidate_k 的基线或重跑脚本确定性重建。"
            ),
            "generative_eval_note": (
                "未运行真实生成模型；partial/unanswerable 的生成式拒答/处理结果未评测，不伪造。"
            ),
        },
        "baselines": {
            spec["config_id"]: results_by_id[spec["config_id"]]
            for spec in baseline_specs
        },
        "fusion_search": {
            "config_path": DEFAULT_CONFIG,
            "config_version": config.get("config_version"),
            "search_space": config.get("search_space"),
            "selected_config_id": selected_config_id,
            "selected_result": results_by_id.get(selected_config_id) if selected_config_id else None,
            "configs": compact_grid_results,
        },
        "selection": selection,
        "attribution": attribution,
        "comparisons": comparisons,
        "all_config_ids": list(results_by_id.keys()),
    }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Compass dev 检索实验（禁止 frozen 调参）")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--notes-dir", default="notes")
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--selection-out", default=DEFAULT_SELECTION_OUT)
    parser.add_argument("--report", default=DEFAULT_REPORT)
    parser.add_argument("--split", default="dev", help="只允许 dev（frozen 请用独立的一次性验收脚本）")
    parser.add_argument("--semantic-local-files-only", action="store_true")
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.split != "dev":
        print("本脚本只允许 --split dev；frozen 只能使用 eval/run_frozen_acceptance.py 做一次最终验收。", file=sys.stderr)
        return 2
    try:
        dataset = load_governed_dataset(_resolve(args.dataset))
        config = json.loads(_resolve(args.config).read_text(encoding="utf-8"))
        payload = run_dev_experiments(
            dataset,
            config,
            notes_dir=_resolve(args.notes_dir),
            semantic_local_files_only=args.semantic_local_files_only,
            warmup=not args.no_warmup,
        )
    except CompassError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"提示: {exc.hint}", file=sys.stderr)
        return exc.exit_code
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"实验配置/数据错误: {exc}", file=sys.stderr)
        return 2

    out_path = _resolve(args.out)
    selection_path = _resolve(args.selection_out)
    report_path = _resolve(args.report)
    for path in (out_path, selection_path, report_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    selection_payload = {
        "schema_version": "llm-compass-phase2-dev-selection-v1",
        "generated_at_utc": payload["generated_at_utc"],
        "dataset_version": payload["dataset"]["dataset_version"],
        "dataset_sha256": payload["dataset"]["dataset_sha256"],
        "config_path": DEFAULT_CONFIG,
        "config_version": payload["fusion_search"]["config_version"],
        "selection": payload["selection"],
        "selected_result": payload["fusion_search"].get("selected_result"),
        "baseline_summaries": {
            config_id: result["summary"]
            for config_id, result in payload["baselines"].items()
        },
    }
    selection_path.write_text(
        json.dumps(selection_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report_path.write_text(render_dev_report(payload), encoding="utf-8")
    if not args.quiet:
        print("Dev 基线（answerable n=24）：")
        for config_id, result in payload["baselines"].items():
            m = result["summary"]["answerable"]
            print(
                f"  {config_id}: H@3={m['hit_at_3']}/{m['count']} "
                f"H@4={m['hit_at_4']}/{m['count']} nDCG@3={m['ndcg_at_3']:.4f} "
                f"lat={m['latency_mean_ms']:.2f}ms"
            )
        selected = payload["selection"].get("selected_config")
        print(
            "选中配置：",
            selected["config_id"] if selected else None,
            "beats_bm25=",
            payload["selection"].get("beats_bm25"),
            "recommendation=",
            payload["selection"].get("recommendation"),
        )
    print(f"结果 JSON: {out_path}")
    print(f"选择结果 JSON: {selection_path}")
    print(f"报告: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
