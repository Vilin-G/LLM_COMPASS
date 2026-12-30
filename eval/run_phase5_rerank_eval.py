"""第五阶段：真实 Cross-Encoder 重排专项验证（预登记、只在新 dev 上选择）。

主数据集：``eval/questions_phase5_rerank_dev.json``（phase5-rerank-dev-v1，
machine_reviewed，构建与登记见 eval/build_phase5_rerank_dev.py 与
eval/experiments/phase5_rerank_search_space.json）。脚本拒绝 frozen/legacy，
拒绝把 phase2 dev 用于选择（``--include-phase2-dev-secondary`` 只做次级复现）。

固定比较（融合参数不搜索，见预登记）：BM25、语义 vector、语义 hybrid（无重排）、
语义 hybrid+lexical rerank、语义 hybrid+CrossEncoder(k20，主候选)、
语义 hybrid+CrossEncoder(k10，敏感性对照)。选择守门同样在预登记中声明：
主候选相对无重排 hybrid 的 nDCG@3 严格提升、Hit@3 不降、且 keyword 不退于
BM25 约定；新坏例逐题审查。未通过则保留负结果并默认不启用。

复现：
    python eval/download_semantic_model.py
    python eval/download_rerank_model.py  # 或 --rerank-cache-dir 指向已有缓存
    python eval/run_phase5_rerank_eval.py --semantic-local-files-only \
        --rerank-local-files-only --include-phase2-dev-secondary
"""

from __future__ import annotations

import argparse
import json
import os
import platform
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
from llm_compass.cross_encoder import (  # noqa: E402
    CrossEncoderReranker,
    rerank_model_spec,
)
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.evaluation import percentile  # noqa: E402
from llm_compass.eval_schema import (  # noqa: E402
    dataset_sha256,
    load_governed_dataset,
    normalize_query_text,
    query_similarity,
    validate_governed_questions,
)
from llm_compass.retrieval import LexicalOverlapReranker  # noqa: E402
from llm_compass.semantic import semantic_model_spec  # noqa: E402

DEFAULT_DATASET = "eval/questions_phase5_rerank_dev.json"
DEFAULT_GOVERNED = "eval/questions_governed.json"
DEFAULT_CONFIG = "eval/experiments/phase5_rerank_search_space.json"
DEFAULT_OUT = "eval/results/phase5_rerank_dev_results.json"
DEFAULT_REPORT = "eval/PHASE5_RERANK_REPORT.md"
EXPECTED_DATASET_VERSION = "phase5-rerank-dev-v1"
PRIMARY_CANDIDATE = "semantic_hybrid_cross_rerank_k20"
REFERENCE_CONFIG = "semantic_hybrid_no_rerank"
KEYWORD_NDCG_TOLERANCE = 0.02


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
    return completed.stdout.strip() or None


def _rss_bytes() -> int | None:
    """进程 RSS（粗测）：优先 psutil，其次 Windows GetProcessMemoryInfo，不可得返回 None。"""

    try:
        import psutil  # type: ignore

        return int(psutil.Process().memory_info().rss)
    except Exception:  # noqa: BLE001
        pass
    if os.name != "nt":
        return None
    try:
        import ctypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        # GetCurrentProcess 在 kernel32，GetProcessMemoryInfo 在 psapi。
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        handle = kernel32.GetCurrentProcess()
        get_memory_info = ctypes.windll.psapi.GetProcessMemoryInfo  # type: ignore[attr-defined]
        get_memory_info.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            ctypes.c_ulong,
        ]
        get_memory_info.restype = ctypes.c_int
        ok = get_memory_info(
            ctypes.c_void_p(handle), ctypes.byref(counters), ctypes.sizeof(counters)
        )
        if ok:
            return int(counters.WorkingSetSize)
    except Exception:  # noqa: BLE001
        return None
    return None


def _latency_stats(values: Sequence[float]) -> dict[str, Any]:
    vals = [float(v) for v in values]
    if not vals:
        return {"count": 0, "mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0}
    return {
        "count": len(vals),
        "mean_ms": round(sum(vals) / len(vals), 4),
        "p50_ms": round(percentile(vals, 50), 4),
        "p95_ms": round(percentile(vals, 95), 4),
    }


def _answerable_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in result["per_question"]
        if row.get("answerability") == "answerable" and not row.get("system_error")
    ]


def _hit_diff(
    reference_rows: Sequence[Mapping[str, Any]],
    candidate_rows: Sequence[Mapping[str, Any]],
    *,
    cutoff: int,
) -> list[dict[str, Any]]:
    """相对参考配置在指定 cutoff 下新增命中/新增受损的逐题清单（含名次变化）。"""

    reference = {str(row["id"]): row for row in reference_rows}
    out: list[dict[str, Any]] = []
    for cand in candidate_rows:
        qid = str(cand["id"])
        ref = reference.get(qid)
        if ref is None:
            continue
        ref_rank = ref.get("rank")
        cand_rank = cand.get("rank")
        ref_hit = ref_rank is not None and int(ref_rank) <= cutoff
        cand_hit = cand_rank is not None and int(cand_rank) <= cutoff
        if ref_hit == cand_hit and ref_rank == cand_rank:
            continue
        if ref_hit == cand_hit and ref_rank is not None and cand_rank is not None and int(cand_rank) == int(ref_rank):
            continue
        out.append(
            {
                "id": qid,
                "query_type": cand.get("query_type"),
                "cutoff": cutoff,
                "reference_rank": ref_rank,
                "candidate_rank": cand_rank,
                "reference_hit": int(ref_hit),
                "candidate_hit": int(cand_hit),
                "kind": (
                    "improved"
                    if cand_hit and not ref_hit
                    else "harmed"
                    if ref_hit and not cand_hit
                    else "rank_improved"
                    if cand_hit and int(cand_rank) < int(ref_rank)  # type: ignore[arg-type]
                    else "rank_harmed"
                ),
            }
        )
    return out


def _comparison(
    results_by_id: Mapping[str, Mapping[str, Any]],
    reference_id: str,
    candidate_id: str,
) -> dict[str, Any]:
    ref_rows = _answerable_rows(results_by_id[reference_id])
    cand_rows = _answerable_rows(results_by_id[candidate_id])
    ref_by_id = {str(r["id"]): r for r in ref_rows}
    diffs3 = _hit_diff(ref_rows, cand_rows, cutoff=3)
    diffs4 = _hit_diff(ref_rows, cand_rows, cutoff=4)
    cand_by_id = {str(r["id"]): r for r in cand_rows}
    harmed_details: list[dict[str, Any]] = []
    for entry in diffs4:
        if entry["kind"] != "harmed":
            continue
        qid = entry["id"]
        cand_row = cand_by_id.get(qid, {})
        ref_row = ref_by_id.get(qid, {})
        harmed_details.append(
            {
                **entry,
                "query": cand_row.get("query"),
                "candidate_pre_rerank_evidence_ranks": cand_row.get(
                    "pre_rerank_evidence_ranks"
                ),
                "reference_evidence_ranks": ref_row.get("evidence_ranks"),
                "candidate_evidence_ranks": cand_row.get("evidence_ranks"),
                "candidate_vector_evidence_ranks": cand_row.get(
                    "vector_evidence_ranks"
                ),
                "candidate_bm25_evidence_ranks": cand_row.get("bm25_evidence_ranks"),
                "candidate_attribution": cand_row.get("attribution"),
            }
        )
    return {
        "reference_config": reference_id,
        "candidate_config": candidate_id,
        "improved_hit_at_3": [e for e in diffs3 if e["kind"] == "improved"],
        "harmed_hit_at_3": [e for e in diffs3 if e["kind"] == "harmed"],
        "improved_hit_at_4": [e for e in diffs4 if e["kind"] == "improved"],
        "harmed_hit_at_4": [e for e in diffs4 if e["kind"] == "harmed"],
        "rank_improved_at_4": [e for e in diffs4 if e["kind"] == "rank_improved"],
        "rank_harmed_at_4": [e for e in diffs4 if e["kind"] == "rank_harmed"],
        "harmed_cases_review": harmed_details,
        "net_hit_at_3_delta": sum(1 for e in diffs3 if e["kind"] == "improved")
        - sum(1 for e in diffs3 if e["kind"] == "harmed"),
        "net_hit_at_4_delta": sum(1 for e in diffs4 if e["kind"] == "improved")
        - sum(1 for e in diffs4 if e["kind"] == "harmed"),
    }


def _evaluate_selection(
    results_by_id: Mapping[str, Mapping[str, Any]],
    comparisons: Mapping[str, Any],
) -> dict[str, Any]:
    bm25 = results_by_id["bm25"]["summary"]
    reference = results_by_id[REFERENCE_CONFIG]["summary"]
    primary = results_by_id[PRIMARY_CANDIDATE]["summary"]
    ref_ans = reference["answerable"]
    prim_ans = primary["answerable"]
    bm25_kw = (bm25.get("by_query_type") or {}).get("keyword") or {}
    prim_kw = (primary.get("by_query_type") or {}).get("keyword") or {}
    keyword_hit_ok = int(prim_kw.get("hit_at_3", 0)) >= int(bm25_kw.get("hit_at_3", 0))
    keyword_ndcg_ok = float(prim_kw.get("ndcg_at_3", 0.0)) >= (
        float(bm25_kw.get("ndcg_at_3", 0.0)) - KEYWORD_NDCG_TOLERANCE
    )
    ndcg_improved = float(prim_ans.get("ndcg_at_3", 0.0)) > float(
        ref_ans.get("ndcg_at_3", 0.0)
    )
    hit_not_lower = int(prim_ans.get("hit_at_3", 0)) >= int(ref_ans.get("hit_at_3", 0))
    harmed = comparisons["cross_k20_vs_hybrid_no_rerank"]["harmed_hit_at_4"]
    gate_passed = bool(ndcg_improved and hit_not_lower and keyword_hit_ok and keyword_ndcg_ok)
    reasons: list[str] = []
    if not ndcg_improved:
        reasons.append(
            f"nDCG@3 未严格提升（{prim_ans.get('ndcg_at_3')} vs 无重排 {ref_ans.get('ndcg_at_3')}）"
        )
    if not hit_not_lower:
        reasons.append(
            f"Hit@3 下降（{prim_ans.get('hit_at_3')} vs 无重排 {ref_ans.get('hit_at_3')}）"
        )
    if not keyword_hit_ok:
        reasons.append(
            f"keyword Hit@3 {prim_kw.get('hit_at_3')} < BM25 {bm25_kw.get('hit_at_3')}"
        )
    if not keyword_ndcg_ok:
        reasons.append(
            f"keyword nDCG@3 {prim_kw.get('ndcg_at_3'):.4f} < BM25 "
            f"{bm25_kw.get('ndcg_at_3', 0.0):.4f} - {KEYWORD_NDCG_TOLERANCE}"
        )
    return {
        "primary_candidate": PRIMARY_CANDIDATE,
        "reference": REFERENCE_CONFIG,
        "gate": {
            "ndcg_at_3_strictly_improved": ndcg_improved,
            "hit_at_3_not_lower": hit_not_lower,
            "keyword_hit_at_3_protected": keyword_hit_ok,
            "keyword_ndcg_at_3_protected": keyword_ndcg_ok,
            "keyword_ndcg_tolerance": KEYWORD_NDCG_TOLERANCE,
            "passed": gate_passed,
            "failure_reasons": reasons,
        },
        "primary_answerable": {
            key: prim_ans.get(key)
            for key in ("count", "hit_at_3", "hit_at_4", "mrr_at_3", "ndcg_at_3", "ndcg_at_4")
        },
        "reference_answerable": {
            key: ref_ans.get(key)
            for key in ("count", "hit_at_3", "hit_at_4", "mrr_at_3", "ndcg_at_3", "ndcg_at_4")
        },
        "primary_keyword": {
            key: prim_kw.get(key) for key in ("count", "hit_at_3", "ndcg_at_3", "mrr_at_3")
        },
        "bm25_keyword": {
            key: bm25_kw.get(key) for key in ("count", "hit_at_3", "ndcg_at_3", "mrr_at_3")
        },
        "harmed_hit_at_4_ids": [entry["id"] for entry in harmed],
        "recommendation": (
            "enable_cross_encoder_k20_by_default"
            if gate_passed
            else "keep_disabled_default_none"
        ),
        "recommendation_note": (
            "主候选通过全部守门（见 failure_reasons 为空）；新增受损题见 harmed_cases_review，"
            "须在报告中逐题审查后再作最终启用决定。"
            if gate_passed
            else "主候选未通过预登记守门，保留负结果并默认不启用 Cross-Encoder；"
            "lexical 保持可选现状不变。k10 仅作敏感性对照，不据此启用。"
        ),
    }


def _run_configs(
    questions: Sequence[Mapping[str, Any]],
    specs: Sequence[Mapping[str, Any]],
    *,
    runtime: Mapping[str, Any],
    cross_reranker: CrossEncoderReranker,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for spec in specs:
        config_id = str(spec["config_id"])
        mode = str(spec["mode"])
        backend = str(spec.get("backend") or "semantic")
        reranker_name = spec.get("reranker")
        reranker = None
        if isinstance(reranker_name, str) and reranker_name.startswith("cross-encoder"):
            reranker = cross_reranker
        elif reranker_name == "deterministic-lexical-overlap":
            reranker = LexicalOverlapReranker()
        result = evaluate_mode(
            questions,
            backend="semantic" if backend == "none" else backend,
            mode=mode,
            params=dict(spec.get("params") or {}),
            vector_store=runtime["vector_store"],
            split_docs=runtime["split_docs"],
            bm25=runtime["bm25"],
            cutoff=4,
            warmup=True,
            reranker=reranker,
        )
        result["results_recorded_backend"] = backend
        result["latency_all_rows"] = _latency_stats(
            [row.get("latency_ms", 0.0) for row in result["per_question"]]
        )
        result["latency_answerable_rows"] = _latency_stats(
            [
                row.get("latency_ms", 0.0)
                for row in result["per_question"]
                if row.get("answerability") == "answerable"
            ]
        )
        results[config_id] = result
    return results


def _fmt_ids(entries: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(str(e["id"]) for e in entries) or "无"


def render_report(payload: Mapping[str, Any]) -> str:
    selection = payload["selection"]
    gate = selection["gate"]
    results: Mapping[str, Any] = payload["results"]
    comparisons: Mapping[str, Any] = payload["comparisons"]
    perf = payload["performance"]
    cross_spec = payload["evaluation"]["cross_encoder_model"]
    lines: list[str] = [
        "# 第五阶段：真实 Cross-Encoder 重排专项验证报告（phase5-rerank-dev）",
        "",
        f"- 生成时间（UTC）：`{payload['generated_at_utc']}`",
        f"- 代码 commit（运行时）：`{payload.get('code_commit') or '未记录（工作树未提交/不可用）'}`",
        f"- 数据版本：`{payload['dataset']['dataset_version']}`（dataset_sha256 `{payload['dataset']['dataset_sha256']}`，题数 {payload['dataset']['count']}：answerable {payload['dataset']['answerability_counts'].get('answerable', 0)}（分母）/ partial {payload['dataset']['answerability_counts'].get('partial', 0)} / unanswerable {payload['dataset']['answerability_counts'].get('unanswerable', 0)}）",
        f"- 本机环境：{payload['evaluation']['environment']}；CPU 线程数（逻辑核）：{payload['evaluation']['cpu_count']}",
        "",
        "## 1. 结论先行",
        "",
        f"- 选型守门（预登记，主候选 `{selection['primary_candidate']}` 相对 `{selection['reference']}`）：nDCG@3 严格提升={gate['ndcg_at_3_strictly_improved']}，Hit@3 不降={gate['hit_at_3_not_lower']}，keyword Hit@3 保护={gate['keyword_hit_at_3_protected']}，keyword nDCG@3 保护={gate['keyword_ndcg_at_3_protected']}，**总通过={gate['passed']}**。",
    ]
    if gate["failure_reasons"]:
        lines.append(f"- 未通过原因：{'; '.join(gate['failure_reasons'])}。")
    else:
        lines.append("- 未通过原因：无（四项守门全过）；新增受损题见第 6 节审查表，启用决定须结合该表。")
    lines.append(f"- 建议：`{selection['recommendation']}`。{selection['recommendation_note']}")
    prim = selection["primary_answerable"]
    ref = selection["reference_answerable"]
    lines.append(
        f"- 主指标（answerable n={prim['count']}）：主候选 Hit@3 {prim['hit_at_3']}、nDCG@3 {prim['ndcg_at_3']:.4f}；"
        f"无重排 hybrid Hit@3 {ref['hit_at_3']}、nDCG@3 {ref['ndcg_at_3']:.4f}。"
    )
    rss_suffix = (
        f"加载前后 RSS 差约 {perf['rss_delta_cross_load_bytes'] / 1048576:.0f} MiB（粗测，见第 3 节）。"
        if perf["rss_delta_cross_load_bytes"] is not None
        else "加载前后 RSS 未测得（见第 3 节）。"
    )
    lines.append(
        f"- 质量×延迟：Cross-Encoder 加载 {perf['cross_load_ms']:.1f} ms（一次性，已缓存时不含下载）；"
        f"纯重排（{perf['rerank_only']['pairs_per_query']} 句对/题）mean {perf['rerank_only']['mean_ms']:.1f} ms / p50 {perf['rerank_only']['p50_ms']:.1f} ms / p95 {perf['rerank_only']['p95_ms']:.1f} ms；"
        + rss_suffix
    )
    lines.append(
        "- 生产默认仍为 `RERANK_BACKEND=none`（除非上面守门通过且终审决定启用，见 README 的最终建议）；"
        "无论结论如何，`lexical` 与无重排路径保持不变，Cross-Encoder 只经显式 opt-in 生效。"
    )
    lines.append("")
    lines.append("## 2. 数据治理与预登记（为什么新建 dev）")
    lines.append("")
    gov = payload["dataset"]["isolation_vs_existing"]
    lines.append(
        f"- 主 dev：`phase5-rerank-dev-v1`，{payload['dataset']['count']} 题，全部 `split=dev`、`review_status=machine_reviewed`（worker 构造+自动校验，**非 owner 人工审核**，不得冒充 human_reviewed 或进入 frozen；逐题对照见 `eval/audit/PHASE5_RERANK_DEV_REVIEW.md`）。"
    )
    lines.append(
        f"- 与既有治理题集（legacy/dev/frozen 124 题）+ phase5 证据门 dev（30 题）隔离：最大 query 相似度 {gov['max_query_similarity']}（对 {gov['max_query_similarity_pair']}），阈值 0.8；id/query/gold 无重复、无子串重叠 gold（构建脚本校验，复现见 `eval/build_phase5_rerank_dev.py`）。"
    )
    lines.append(
        "- 为什么不直接复用 phase2 dev（d01–d32）作选择集：它已用于第二阶段融合参数搜索与选型，关键词约束数值与 lexical rerank 改善题号（d20/d22）均已观测；再用它在 lexical 与 Cross-Encoder 间做选择会复用已观测结果（方法污染）。故新建从未评测过任何 reranker 的 dev 作主选择集，phase2 dev 只作次级复现（第 8 节，不参与选择）。"
    )
    lines.append(
        "- 预登记：`eval/experiments/phase5_rerank_search_space.json`（`registered_before_results=true`，在本报告任何数字产生之前登记）。候选仅 6 个固定配置（见第 4 节）；融合参数固定生产默认 candidate_k=20/rrf_k=60 不搜索；Cross-Encoder 仅声明 rerank_input_k 20（主）与 10（敏感性）。"
    )
    lines.append(
        "- 未触碰 frozen：脚本拒绝非 `phase5-rerank-dev-v1` 数据与任何 frozen 题；frozen 一次性验收记录与治理题集 sha 未改动。"
    )
    lines.append("")
    lines.append("## 3. 真实 Cross-Encoder 模型、依赖与运行资源")
    lines.append("")
    lines.append(
        f"- 模型：`{cross_spec['model_id']}@{cross_spec['revision']}`（{cross_spec['source_url']}），许可 {cross_spec['license']}，语言 {cross_spec['languages']}，架构 {cross_spec['architecture']}；权重 `{cross_spec['weights_file']}` {cross_spec['weights_size_bytes']} bytes，sha256 `{cross_spec['weights_sha256']}`（下载脚本全量校验，运行期另查大小）。"
    )
    lines.append(
        "- 选择理由（仅元数据，未看 dev 指标）：中英兼容、MIT、278M 参数/1.11GB 权重，CPU 可行；对照候选 `BAAI/bge-reranker-v2-m3`（568M 参数、2.27GB、Apache-2.0、多语种）体积与延迟约翻倍，本阶段中文笔记语料用 base 已覆盖，未采用。"
    )
    lines.append(
        f"- 推理口径：device=cpu，batch_size={cross_spec['batch_size']}，max_length={cross_spec['max_length']}，无指令前缀，(query, passage) 句对；激活：{cross_spec['score_activation']}。语义嵌入仍为 `{payload['evaluation']['semantic_model']['model_id']}@{payload['evaluation']['semantic_model']['revision']}`（512 维、查询指令、L2 归一化、CPU）。"
    )
    lines.append(f"- 依赖版本：{cross_spec['dependency_versions']}")
    lines.append(
        f"- 加载耗时：{perf['cross_load_ms']:.1f} ms（本机、权重已缓存、从快照加载到可 predict；不含下载）。纯重排延迟：{perf['rerank_only']['count']} 次调用（前 {perf['rerank_only']['question_count']} 题 × {perf['rerank_only']['rounds']} 轮，每次 {perf['rerank_only']['pairs_per_query']} 句对），mean {perf['rerank_only']['mean_ms']:.1f} / p50 {perf['rerank_only']['p50_ms']:.1f} / p95 {perf['rerank_only']['p95_ms']:.1f} ms。"
    )
    if perf["rss_delta_cross_load_bytes"] is None:
        lines.append("- 内存（粗测）：本机未能读取进程 RSS，标记为**未测**（不编造）。")
    else:
        lines.append(
            f"- 内存（粗测，进程 RSS）：加载前 {perf['rss_before_cross_load_bytes']} bytes → 加载后 {perf['rss_after_cross_load_bytes']} bytes，差值 {perf['rss_delta_cross_load_bytes']} bytes（约 {perf['rss_delta_cross_load_bytes'] / 1048576:.0f} MiB；含模型权重映射与运行时开销，语义模型已在此之前加载）。"
            if perf.get("rss_after_cross_load_bytes") is not None
            else f"- 内存（粗测）：加载前 RSS {perf['rss_before_cross_load_bytes']} bytes；加载后未测得，标记为未测。"
        )
    lines.append(
        "- 缓存策略：权重只存用户缓存（默认 Hugging Face 缓存或 `RERANK_CACHE_DIR` 指定的本机目录），snapshot 只保留 config/safetensors/tokenizer 等必需文件（不下 onnx/pytorch_model.bin 重复权重）；权重不进 git。"
    )
    lines.append(
        "- 不可用即 fail-clear：配置 `cross_encoder` 但依赖缺失/下载失败/加载失败/输出无效/超时，分别以 `RERANK_DEPENDENCY_MISSING`/`RERANK_MODEL_DOWNLOAD_FAILED`/`RERANK_MODEL_LOAD_FAILED`/`RERANK_MODEL_INCOMPATIBLE`/`RERANK_INFERENCE_FAILED`/`RERANK_INFERENCE_TIMEOUT` 结构化报错，**不静默回退 lexical/hash**（有回归测试锁定）。"
    )
    lines.append("")
    lines.append("## 4. 预登记候选与守门规则")
    lines.append("")
    lines.append("| 配置 | 模式 | reranker | 参数 | 角色 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for spec in payload["preregistered_specs"]:
        lines.append(
            f"| `{spec['config_id']}` | {spec['mode']} | {spec.get('reranker') or '—'} | {spec.get('params')} | {spec.get('role') or spec.get('kind')} |"
        )
    lines.append("")
    lines.append(
        "- 守门（运行前在预登记中声明）：主候选 k20 相对无重排 hybrid，answerable nDCG@3 严格提升且 Hit@3 不降；keyword Hit@3 ≥ BM25 且 keyword nDCG@3 ≥ BM25 − 0.02（沿用 phase2 约定）；相对无重排新增 Hit@4 受损题必须逐题审查（第 6 节）。k10 只作敏感性对照，不据此启用。"
    )
    lines.append("")
    lines.append("## 5. 质量结果（主 dev；分母严格分离，禁止混成 all-32）")
    lines.append("")
    lines.append("| 配置 | n(answerable) | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | gold recall@3 | gold recall@4 | 延迟 mean ms | p50 ms | p95 ms |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for spec in payload["preregistered_specs"]:
        cid = spec["config_id"]
        result = results[cid]
        ans = result["summary"]["answerable"]
        lat = result["latency_all_rows"]
        lines.append(
            f"| `{cid}` | {ans['count']} | {ans['hit_at_3']} | {ans['hit_at_4']} | {ans['mrr_at_3']:.4f} | {ans['ndcg_at_3']:.4f} | {ans['ndcg_at_4']:.4f} | {ans['evidence_recall_at_3']:.4f} | {ans['evidence_recall_at_4']:.4f} | {lat['mean_ms']:.1f} | {lat['p50_ms']:.1f} | {lat['p95_ms']:.1f} |"
        )
    lines.append("")
    lines.append("| 配置 | keyword Hit@3/nDCG@3 (n=8) | paraphrase Hit@3/nDCG@3 (n=8) | multi_hop Hit@3/nDCG@3 (n=8) | partial 支持证据 Hit@4 (n=4) | partial recall@4 |")
    lines.append("| --- | --- | --- | --- | ---: | ---: |")
    for spec in payload["preregistered_specs"]:
        cid = spec["config_id"]
        summary = results[cid]["summary"]
        cells = []
        for qt in ("keyword", "paraphrase", "multi_hop"):
            bucket = (summary.get("by_query_type") or {}).get(qt) or {}
            cells.append(f"{bucket.get('hit_at_3', '—')}/{bucket.get('ndcg_at_3', 0):.3f}" if bucket.get("count") else "n=0")
        partial = summary.get("partial") or {}
        lines.append(
            f"| `{cid}` | {cells[0]} | {cells[1]} | {cells[2]} | {partial.get('supporting_evidence_hit_at_4', 0):.3f} | {partial.get('supporting_evidence_recall_at_4', 0):.3f} |"
        )
    partial_summary = results[PRIMARY_CANDIDATE]["summary"]["partial"]
    lines.append("")
    lines.append(
        f"- partial（n=4）只报支持证据检索，不进入 Hit@k；unanswerable（n=4）不进入任何检索分母。本报告未运行 LLM grade/生成，partial/unanswerable 的生成式拒答/部分回答指标明确**未评测**。system_errors："
        + ", ".join(
            f"{cid}={results[cid]['summary']['system_errors']['count']}"
            for cid in results
        )
        + "。"
    )
    lines.append("")
    lines.append("## 6. 改善 / 受损与新坏例审查")
    lines.append("")
    for name, data in comparisons.items():
        lines.append(
            f"- `{name}`（{data['reference_config']} → {data['candidate_config']}）："
            f"Hit@3 改善 {_fmt_ids(data['improved_hit_at_3'])}、受损 {_fmt_ids(data['harmed_hit_at_3'])}（净 {data['net_hit_at_3_delta']:+d}）；"
            f"Hit@4 改善 {_fmt_ids(data['improved_hit_at_4'])}、受损 {_fmt_ids(data['harmed_hit_at_4'])}（净 {data['net_hit_at_4_delta']:+d}）；"
            f"仅名次改善 Hit@4 {_fmt_ids(data['rank_improved_at_4'])}；仅名次受损 {_fmt_ids(data['rank_harmed_at_4'])}。"
        )
    lines.append("")
    harmed = comparisons["cross_k20_vs_hybrid_no_rerank"]["harmed_cases_review"]
    if harmed:
        lines.append("主候选相对无重排 hybrid 新增 Hit@4 受损题逐题审查（重排前名次/单路名次/归因）：")
        lines.append("")
        lines.append("| 题号 | 题型 | 无重排 rank | 主候选 rank | 主候选重排前证据名次 | 主候选归因 | 问题 |")
        lines.append("| --- | --- | ---: | ---: | --- | --- | --- |")
        for case in harmed:
            attribution = case.get("candidate_attribution") or {}
            lines.append(
                f"| {case['id']} | {case['query_type']} | {case['reference_rank']} | {case['candidate_rank']} | {case.get('candidate_pre_rerank_evidence_ranks')} | {attribution.get('category')} | {str(case.get('query') or '')[:60]} |"
            )
        lines.append("")
        lines.append(
            "- 审查口径：若受损题的重排前证据已在 top-4 而重排后掉出（`rerank_misranking`），说明 Cross-Encoder 对该题的细粒度排序判断失误；"
            "若重排前已掉出 top-4，则主因在融合/召回而非重排本身。最终启用建议必须结合上表逐题结论（见第 1 节建议与 README）。"
        )
    else:
        lines.append("主候选相对无重排 hybrid 没有新增 Hit@4 受损题（`harmed_hit_at_4` 为空）；改善/名次变化见上表。")
    harmed_vs_lexical = comparisons["cross_k20_vs_lexical_rerank"]["harmed_cases_review"]
    if harmed_vs_lexical:
        lines.append("主候选相对 lexical 重排新增 Hit@4 受损题逐题审查（词面重排能救回、Cross-Encoder 未救回的题）：")
        lines.append("")
        lines.append("| 题号 | 题型 | lexical rank | 主候选 rank | 主候选重排前证据名次 | 主候选归因 | 问题 |")
        lines.append("| --- | --- | ---: | ---: | --- | --- | --- |")
        for case in harmed_vs_lexical:
            attribution = case.get("candidate_attribution") or {}
            lines.append(
                f"| {case['id']} | {case['query_type']} | {case['reference_rank']} | {case['candidate_rank']} | {case.get('candidate_pre_rerank_evidence_ranks')} | {attribution.get('category')} | {str(case.get('query') or '')[:60]} |"
            )
        lines.append("")
        lines.append(
            "- 审查口径：这类题的证据已在融合候选池内（重排前名次见表），lexical 靠词面覆盖把全部 gold 证据提进 top-k，"
            "Cross-Encoder 未能对该题的细粒度相关性给出同样排序；若归因为 `rerank_misranking` 则是重排本身的误排，"
            "若重排前已掉出 top-4 则还叠加融合排名问题。启用与否必须结合这类题判断，不能只看平均 nDCG。"
        )
    lines.append("")
    lines.append("## 7. 质量 × 延迟成本（本机单线程口径）")
    lines.append("")
    lines.append(
        f"- 一次性加载：{perf['cross_load_ms']:.1f} ms（不含下载；服务启动急切加载时计入启动耗时）。"
        f"逐题总检索延迟见第 5 节表（含向量+BM25+融合+重排）；纯重排（20 句对）见第 3 节。Lexical 重排为纯函数词面计算（无模型加载），无重排 hybrid 无此项开销——启用 Cross-Encoder 的边际成本主要是逐题重排延迟与常驻内存，须与第 5 节质量增益一并权衡，不得只看质量。"
    )
    lines.append("")
    lines.append("## 8. 次级复现集：phase2 dev（d01–d32，只报告不选择）")
    lines.append("")
    secondary = payload.get("secondary_phase2_dev")
    if not secondary:
        lines.append("- 本次运行未包含次级复现（未传 `--include-phase2-dev-secondary`）。")
    else:
        lines.append(
            f"- answerable 分母 {secondary['answerable_count']}（keyword/paraphrase/multi_hop 各 {secondary['query_type_counts']}）；下表与主 dev 同配置同口径，仅作稳健性对照，**不参与第 1 节守门/选择**。"
        )
        lines.append("")
        lines.append("| 配置 | Hit@3 | Hit@4 | nDCG@3 | nDCG@4 | answerable 延迟 mean ms |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        for cid, summary in secondary["summaries"].items():
            ans = summary["answerable"]
            lines.append(
                f"| `{cid}` | {ans['hit_at_3']}/{ans['count']} | {ans['hit_at_4']}/{ans['count']} | {ans['ndcg_at_3']:.4f} | {ans['ndcg_at_4']:.4f} | {ans['latency_mean_ms']:.1f} |"
            )
        comp = secondary["comparisons"]["cross_k20_vs_hybrid_no_rerank"]
        lines.append("")
        lines.append(
            f"- 次级集上主候选 vs 无重排 hybrid：Hit@4 改善 {_fmt_ids(comp['improved_hit_at_4'])}、受损 {_fmt_ids(comp['harmed_hit_at_4'])}（净 {comp['net_hit_at_4_delta']:+d}）。"
        )
    lines.append("")
    lines.append("## 9. 边界与复现")
    lines.append("")
    lines.append("- 本报告只评静态检索（Hit/MRR/nDCG/evidence recall/归因/延迟），未运行真实生成问答；未做 1–2 题真实 provider smoke（端到端链路由注入式 CrossEncoder 替身的回归测试覆盖：`tests/test_cross_encoder.py`），不构造人工冻结集，不复用旧 frozen 再评。")
    lines.append("- 索引指纹：rerank_* 不进入 `index_config()`（有回归测试锁定），切换重排策略不重建向量索引；离线建索引分数/名次与融合结果（重排前）不受重排模型影响。")
    lines.append("- 复现命令（本机已缓存权重时）：")
    lines.append("")
    lines.append("```bash")
    lines.append("python eval/download_semantic_model.py    # BAAI/bge-small-zh-v1.5 固定 revision 到用户缓存")
    lines.append("python eval/download_rerank_model.py      # BAAI/bge-reranker-base 固定 revision 到用户缓存")
    lines.append("python eval/run_phase5_rerank_eval.py --semantic-local-files-only --rerank-local-files-only --include-phase2-dev-secondary")
    lines.append("```")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("注：逐题候选/融合前后/重排前后名次、归因与延迟见同名结果 JSON（`per_question` 与 `comparisons`）。延迟随机器/负载波动，质量指标固定可复现（脚本连跑两次应完全一致，见任务验收记录）。")
    lines.append("")
    return "\n".join(lines)


def _isolation_summary(
    primary_questions: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    governed = load_governed_dataset(_resolve(DEFAULT_GOVERNED))["questions"]
    phase5_path = _resolve("eval/questions_phase5_dev.json")
    phase5_questions: list[dict[str, Any]] = []
    if phase5_path.is_file():
        phase5_questions = load_governed_dataset(phase5_path)["questions"]
    existing = governed + phase5_questions
    existing_ids = {str(q["id"]) for q in existing}
    existing_queries = {normalize_query_text(str(q.get("query", ""))) for q in existing}
    max_sim = 0.0
    max_pair: list[str] | None = None
    shared_ids: list[str] = []
    shared_queries = 0
    for item in primary_questions:
        if str(item["id"]) in existing_ids:
            shared_ids.append(str(item["id"]))
        if normalize_query_text(str(item["query"])) in existing_queries:
            shared_queries += 1
        for other in existing:
            sim = query_similarity(str(item["query"]), str(other.get("query", "")))
            if sim > max_sim:
                max_sim = sim
                max_pair = [str(item["id"]), str(other.get("id", ""))]
    return {
        "existing_count": len(existing),
        "shared_ids": shared_ids,
        "shared_queries_count": shared_queries,
        "max_query_similarity": round(max_sim, 6),
        "max_query_similarity_pair": max_pair,
        "near_duplicate_threshold": 0.8,
    }


def run_rerank_eval(
    *,
    dataset_path: Path,
    config_path: Path,
    notes_dir: Path,
    semantic_local_files_only: bool,
    rerank_cache_dir: str,
    rerank_local_files_only: bool,
    include_phase2_secondary: bool,
) -> dict[str, Any]:
    dataset = load_governed_dataset(dataset_path)
    if dataset.get("dataset_version") != EXPECTED_DATASET_VERSION:
        raise ValueError(
            f"拒绝在非 {EXPECTED_DATASET_VERSION} 数据集上运行主评测："
            f"dataset_version={dataset.get('dataset_version')!r}"
        )
    questions = [dict(q) for q in dataset["questions"]]
    for q in questions:
        if q.get("split") != "dev" or q.get("review_status") != "machine_reviewed":
            raise ValueError(
                f"样本 {q.get('id')} 不是 machine_reviewed dev，拒绝运行（禁止用 frozen/legacy 选择）"
            )
    validation_errors = validate_governed_questions(questions, notes_dir)
    if validation_errors:
        raise ValueError("新 dev 题集校验失败：\n" + "\n".join(validation_errors))

    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not config.get("registered_before_results"):
        raise ValueError("预登记文件必须声明 registered_before_results=true")
    specs: list[dict[str, Any]] = []
    for spec in config.get("baselines", []):
        specs.append({**dict(spec), "kind": "baseline"})
    for spec in config.get("candidates", []):
        specs.append({**dict(spec), "kind": "candidate"})
    config_ids = [str(s["config_id"]) for s in specs]
    if PRIMARY_CANDIDATE not in config_ids or REFERENCE_CONFIG not in config_ids:
        raise ValueError("预登记缺少主候选或参考配置")

    rerank_cfg = config.get("rerank_model") or {}
    cross = CrossEncoderReranker(
        model_id=str(rerank_cfg.get("model_id") or "BAAI/bge-reranker-base"),
        revision=str(
            rerank_cfg.get("revision") or "2cfc18c9415c912f9d8155881c133215df768a70"
        ),
        device=str(rerank_cfg.get("device") or "cpu"),
        batch_size=int(rerank_cfg.get("batch_size") or 32),
        max_length=int(rerank_cfg.get("max_length") or 512),
        timeout=float(rerank_cfg.get("timeout_seconds") or 30),
        cache_dir=rerank_cache_dir,
        local_files_only=rerank_local_files_only,
    )

    # Cross-Encoder 加载单独计时（在语义运行时之前量 RSS 差更干净，但为与生产
    # 启动顺序一致（语义索引先行），此处先建语义运行时，再量加载前后 RSS）。
    temp_dirs: list[Any] = []
    runtimes: dict[str, dict[str, Any]] = {}
    try:
        temp = clean_temp_chroma(prefix="llm_compass_rerank_semantic_")
        temp_dirs.append(temp)
        settings = make_backend_settings(
            "semantic",
            notes_dir=notes_dir,
            chroma_dir=Path(temp.name),
            semantic_local_files_only=semantic_local_files_only,
        )
        started = time.perf_counter()
        runtime = open_backend_runtime(settings)
        semantic_setup_ms = round((time.perf_counter() - started) * 1000.0, 2)
        runtimes["semantic"] = runtime

        rss_before = _rss_bytes()
        load_started = time.perf_counter()
        cross.load()
        cross_load_ms = round((time.perf_counter() - load_started) * 1000.0, 2)
        rss_after = _rss_bytes()
        rss_delta = (
            rss_after - rss_before
            if rss_before is not None and rss_after is not None
            else None
        )

        results = _run_configs(
            questions, specs, runtime=runtime, cross_reranker=cross
        )

        # 纯重排延迟：前 16 题的 hybrid top-20 候选池，3 轮逐题计时。
        from llm_compass.retrieval import BM25Retriever, HybridRRFRetriever, VectorRetriever

        hybrid = HybridRRFRetriever(
            VectorRetriever(runtime["vector_store"]),
            BM25Retriever(runtime["split_docs"], bm25=runtime["bm25"]),
            rrf_k=60,
            candidate_k=20,
        )
        rerank_latencies: list[float] = []
        judged_questions = questions[:16]
        pools = [hybrid.retrieve(str(q["query"]), 20) for q in judged_questions]
        for _round in range(3):
            for q, pool in zip(judged_questions, pools):
                t0 = time.perf_counter()
                cross.rerank(str(q["query"]), pool, 4)
                rerank_latencies.append((time.perf_counter() - t0) * 1000.0)
        rerank_only = {
            **_latency_stats(rerank_latencies),
            "question_count": len(judged_questions),
            "rounds": 3,
            "pairs_per_query": 20,
        }

        secondary_payload: dict[str, Any] | None = None
        if include_phase2_secondary:
            governed = load_governed_dataset(_resolve(DEFAULT_GOVERNED))
            dev_questions = [
                dict(q) for q in governed["questions"] if q.get("split") == "dev"
            ]
            if not dev_questions:
                raise ValueError("phase2 dev 为空，无法做次级复现")
            secondary_results = _run_configs(
                dev_questions, specs, runtime=runtime, cross_reranker=cross
            )
            secondary_comparison = _comparison(
                secondary_results, REFERENCE_CONFIG, PRIMARY_CANDIDATE
            )
            secondary_payload = {
                "dataset_version": governed.get("dataset_version", "unversioned"),
                "answerable_count": secondary_results[PRIMARY_CANDIDATE]["summary"][
                    "answerable"
                ]["count"],
                "query_type_counts": {
                    qt: (
                        secondary_results[PRIMARY_CANDIDATE]["summary"]
                        .get("by_query_type", {})
                        .get(qt, {})
                        .get("count", 0)
                    )
                    for qt in ("keyword", "paraphrase", "multi_hop")
                },
                "summaries": {
                    cid: res["summary"] for cid, res in secondary_results.items()
                },
                "comparisons": {
                    "cross_k20_vs_hybrid_no_rerank": secondary_comparison
                },
                "note": "phase2 dev 已被第二阶段用于融合选型；此处只作同口径次级复现，不参与主选择/守门。",
            }
    finally:
        for runtime in runtimes.values():
            close_backend_runtime(runtime)
        for temp in temp_dirs:
            temp.cleanup()

    comparisons = {
        "cross_k20_vs_hybrid_no_rerank": _comparison(
            results, REFERENCE_CONFIG, PRIMARY_CANDIDATE
        ),
        "cross_k20_vs_lexical_rerank": _comparison(
            results, "semantic_hybrid_lexical_rerank", PRIMARY_CANDIDATE
        ),
        "cross_k10_vs_hybrid_no_rerank": _comparison(
            results, REFERENCE_CONFIG, "semantic_hybrid_cross_rerank_k10"
        ),
        "lexical_rerank_vs_hybrid_no_rerank": _comparison(
            results, REFERENCE_CONFIG, "semantic_hybrid_lexical_rerank"
        ),
    }
    selection = _evaluate_selection(results, comparisons)

    answerability_counts: dict[str, int] = {}
    query_type_counts: dict[str, int] = {}
    for q in questions:
        answerability_counts[str(q["answerability"])] = (
            answerability_counts.get(str(q["answerability"]), 0) + 1
        )
        query_type_counts[str(q["query_type"])] = (
            query_type_counts.get(str(q["query_type"]), 0) + 1
        )

    cross_info = cross.model_info()
    cross_info.pop("model_path", None)  # 本机绝对路径不进仓库结果
    payload: dict[str, Any] = {
        "schema_version": "llm-compass-phase5-rerank-eval-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": _git_commit(),
        "dataset": {
            "dataset_version": dataset.get("dataset_version", "unversioned"),
            "dataset_sha256": dataset_sha256(questions),
            "count": len(questions),
            "answerability_counts": dict(sorted(answerability_counts.items())),
            "query_type_counts": dict(sorted(query_type_counts.items())),
            "isolation_vs_existing": _isolation_summary(questions),
            "review_note": (
                "machine_reviewed（worker 构造+自动校验），不是 owner 人工审核；"
                "不进入 frozen，不冒充独立验收集。"
            ),
        },
        "evaluation": {
            "scope": "phase5_rerank_dev_only_primary_selection",
            "cutoff": 4,
            "primary_cutoff": 3,
            "config_path": str(config_path.relative_to(ROOT)) if config_path.is_relative_to(ROOT) else DEFAULT_CONFIG,
            "config_version": config.get("config_version"),
            "environment": f"{platform.system()} {platform.release()} ({platform.machine()}), Python {platform.python_version()}",
            "cpu_count": os.cpu_count(),
            "semantic_model": semantic_model_spec(),
            "cross_encoder_model": {
                **rerank_model_spec(),
                "device": cross.device,
                "batch_size": cross.batch_size,
                "max_length": cross.max_length,
                "timeout_seconds": cross.timeout,
                "loaded_max_length": cross.loaded_max_length,
                "dependency_versions": cross_info.get("dependency_versions"),
            },
            "semantic_setup_ms": semantic_setup_ms,
            "frozen_note": "本评测只读取新 dev（主选择）与（可选）phase2 dev 次级复现；frozen 零触碰。",
            "generative_eval_note": "未运行真实生成模型；partial/unanswerable 生成式指标未评测，不伪造。",
        },
        "preregistered_specs": specs,
        "results": results,
        "comparisons": comparisons,
        "selection": selection,
        "performance": {
            "cross_load_ms": cross_load_ms,
            "rss_before_cross_load_bytes": rss_before,
            "rss_after_cross_load_bytes": rss_after,
            "rss_delta_cross_load_bytes": rss_delta,
            "rerank_only": rerank_only,
            "note": "延迟为本机单线程逐题耗时（不含建索引/warmup）；RSS 为进程 WorkingSet 粗测。",
        },
        "secondary_phase2_dev": secondary_payload,
    }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="第五阶段真实 Cross-Encoder 重排专项验证（预登记；拒绝 frozen 选择）"
    )
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--notes-dir", default="notes")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--report", default=DEFAULT_REPORT)
    parser.add_argument("--semantic-local-files-only", action="store_true")
    parser.add_argument("--rerank-cache-dir", default=os.environ.get("RERANK_CACHE_DIR", ""))
    parser.add_argument("--rerank-local-files-only", action="store_true")
    parser.add_argument("--include-phase2-dev-secondary", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        payload = run_rerank_eval(
            dataset_path=_resolve(args.dataset),
            config_path=_resolve(args.config),
            notes_dir=_resolve(args.notes_dir),
            semantic_local_files_only=args.semantic_local_files_only,
            rerank_cache_dir=args.rerank_cache_dir,
            rerank_local_files_only=args.rerank_local_files_only,
            include_phase2_secondary=args.include_phase2_dev_secondary,
        )
    except CompassError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"提示: {exc.hint}", file=sys.stderr)
        return exc.exit_code
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"数据/配置错误: {exc}", file=sys.stderr)
        return 2

    out_path = _resolve(args.out)
    report_path = _resolve(args.report)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_path.write_text(render_report(payload), encoding="utf-8")
    if not args.quiet:
        print("主 dev（answerable 分母）配置概览：")
        for spec in payload["preregistered_specs"]:
            cid = spec["config_id"]
            m = payload["results"][cid]["summary"]["answerable"]
            print(
                f"  {cid}: H@3={m['hit_at_3']}/{m['count']} H@4={m['hit_at_4']}/{m['count']} "
                f"nDCG@3={m['ndcg_at_3']:.4f} lat_mean={payload['results'][cid]['latency_all_rows']['mean_ms']:.1f}ms"
            )
        sel = payload["selection"]
        print(
            f"守门通过={sel['gate']['passed']} 建议={sel['recommendation']} "
            f"失败原因={sel['gate']['failure_reasons']}"
        )
        print(
            f"CrossEncoder 加载={payload['performance']['cross_load_ms']:.1f}ms "
            f"纯重排 mean={payload['performance']['rerank_only']['mean_ms']:.1f}ms "
            f"RSS差={payload['performance']['rss_delta_cross_load_bytes']}"
        )
    print(f"结果 JSON: {out_path}")
    print(f"报告: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
