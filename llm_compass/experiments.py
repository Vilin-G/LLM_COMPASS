"""阶段二检索实验：指标扩展、错例归因、融合参数选择规则与基线对比。

本模块只包含可复现的纯函数，便于 pytest 覆盖：
- ``ndcg_at_cutoff`` / ``summarize_experiment_rows``：以 nDCG@3 / Hit@3 为主，同时保留 @4、MRR 与延迟；
- ``attribute_retrieval_question``：区分候选召回不足、RRF 排名退化、rerank 误排、数据/gold 问题；
- ``select_fusion_config``：按预先登记的有限搜索空间与固定选择规则挑选开发集最佳配置；
- ``diff_mode_rows``：列出融合/重排相对单路改善与损害的样本。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .evaluation import percentile

HIT_CUTOFF = 4
PRIMARY_CUTOFF = 3
ATTRIBUTION_CATEGORIES = (
    "hit",
    "not_applicable",
    "data_or_gold_issue",
    "candidate_recall_shortage",
    "rrf_ranking_degradation",
    "rerank_misranking",
    "ranking_shortfall",
    "system_error",
)


def ndcg_at_cutoff(rank: int | None, cutoff: int) -> float:
    if rank is None or rank > cutoff:
        return 0.0
    return 1.0 / math.log2(rank + 1)


def reciprocal_rank_at_cutoff(rank: int | None, cutoff: int) -> float:
    if rank is None or rank > cutoff:
        return 0.0
    return 1.0 / float(rank)


def rank_metrics_extended(rank: int | None, *, cutoff: int = HIT_CUTOFF) -> dict[str, Any]:
    """在原有 Hit@3/Hit@4/MRR@4/nDCG@4 上补充以 @3 为主口径的指标。"""

    return {
        "rank": rank,
        "hit_at_3": 1 if rank is not None and rank <= 3 else 0,
        "hit_at_4": 1 if rank is not None and rank <= cutoff else 0,
        "hit_at_k": 1 if rank is not None and rank <= cutoff else 0,
        "mrr_at_3": reciprocal_rank_at_cutoff(rank, 3),
        "mrr_at_4": reciprocal_rank_at_cutoff(rank, cutoff),
        "mrr_at_k": reciprocal_rank_at_cutoff(rank, cutoff),
        "ndcg_at_3": ndcg_at_cutoff(rank, 3),
        "ndcg_at_4": ndcg_at_cutoff(rank, cutoff),
        "ndcg_at_k": ndcg_at_cutoff(rank, cutoff),
    }


def _summarize_metric_rows(
    rows: Sequence[Mapping[str, Any]], *, cutoff: int = HIT_CUTOFF
) -> dict[str, Any]:
    count = len(rows)
    if count == 0:
        return {
            "count": 0,
            "hit_at_3": 0,
            "hit_at_3_rate": 0.0,
            "hit_at_4": 0,
            "hit_at_4_rate": 0.0,
            "mrr_at_3": 0.0,
            "mrr_at_4": 0.0,
            "ndcg_at_3": 0.0,
            "ndcg_at_4": 0.0,
            "evidence_recall_at_3": 0.0,
            "evidence_recall_at_4": 0.0,
            "latency_mean_ms": 0.0,
            "latency_p95_ms": 0.0,
            "failed_ids_hit_at_3": [],
            "failed_ids_hit_at_4": [],
        }
    metrics = [rank_metrics_extended(row.get("rank"), cutoff=cutoff) for row in rows]
    latencies = [float(row.get("latency_ms", 0.0)) for row in rows]
    return {
        "count": count,
        "hit_at_3": sum(m["hit_at_3"] for m in metrics),
        "hit_at_3_rate": sum(m["hit_at_3"] for m in metrics) / count,
        "hit_at_4": sum(m["hit_at_4"] for m in metrics),
        "hit_at_4_rate": sum(m["hit_at_4"] for m in metrics) / count,
        "mrr_at_3": sum(m["mrr_at_3"] for m in metrics) / count,
        "mrr_at_4": sum(m["mrr_at_4"] for m in metrics) / count,
        "ndcg_at_3": sum(m["ndcg_at_3"] for m in metrics) / count,
        "ndcg_at_4": sum(m["ndcg_at_4"] for m in metrics) / count,
        "evidence_recall_at_3": sum(
            float(row.get("evidence_recall_at_3", 0.0)) for row in rows
        )
        / count,
        "evidence_recall_at_4": sum(
            float(row.get("evidence_recall_at_4", 0.0)) for row in rows
        )
        / count,
        "latency_mean_ms": sum(latencies) / count,
        "latency_p95_ms": percentile(latencies, 95),
        "failed_ids_hit_at_3": [
            str(row["id"]) for row, m in zip(rows, metrics) if not m["hit_at_3"]
        ],
        "failed_ids_hit_at_4": [
            str(row["id"]) for row, m in zip(rows, metrics) if not m["hit_at_4"]
        ],
    }


def summarize_experiment_rows(
    rows: Sequence[Mapping[str, Any]], *, cutoff: int = HIT_CUTOFF
) -> dict[str, Any]:
    """按 answerability / query_type 分层汇总实验行（answerable 才进入 Hit/MRR/nDCG 分母）。"""

    normalized = [dict(row) for row in rows]
    answerable = [
        row
        for row in normalized
        if row.get("answerability") == "answerable" and not row.get("system_error")
    ]
    partial = [
        row
        for row in normalized
        if row.get("answerability") == "partial" and not row.get("system_error")
    ]
    unanswerable = [
        row for row in normalized if row.get("answerability") == "unanswerable"
    ]
    by_query_type: dict[str, Any] = {}
    for query_type in ("keyword", "paraphrase", "multi_hop", "partial", "unanswerable", "mixed"):
        subset = [row for row in answerable if row.get("query_type") == query_type]
        if subset or query_type in {"keyword", "paraphrase", "multi_hop"}:
            by_query_type[query_type] = _summarize_metric_rows(subset, cutoff=cutoff)
    partial_support_rows = [
        row
        for row in partial
        if row.get("rank") is not None and int(row["rank"]) <= cutoff
    ]
    partial_summary = {
        "count": len(partial),
        "supporting_evidence_hit_at_4": (
            len(partial_support_rows) / len(partial) if partial else 0.0
        ),
        "supporting_evidence_recall_at_4": (
            sum(float(row.get("evidence_recall_at_4", 0.0)) for row in partial)
            / len(partial)
            if partial
            else 0.0
        ),
        "note": "partial 不进入 Hit@k；这里只统计已覆盖部分 gold 的支持证据检索",
    }
    system_error_rows = [row for row in normalized if row.get("system_error")]
    return {
        "cutoff": cutoff,
        "answerable": _summarize_metric_rows(answerable, cutoff=cutoff),
        "by_query_type": by_query_type,
        "partial": partial_summary,
        "unanswerable": {
            "count": len(unanswerable),
            "generative_outcomes_evaluated": False,
            "refusal_metrics_note": "未运行真实生成模型，生成式拒答/部分回答未评测，不伪造",
        },
        "system_errors": {
            "count": len(system_error_rows),
            "ids": [str(row["id"]) for row in system_error_rows],
            "by_code": {
                code: sum(
                    1 for row in system_error_rows if row.get("error_code") == code
                )
                for code in sorted(
                    {
                        str(row.get("error_code"))
                        for row in system_error_rows
                        if row.get("error_code")
                    }
                )
            },
        },
    }


def detect_data_gold_issue(item: Mapping[str, Any]) -> str | None:
    """在评测数据层检查明显的数据/gold 问题（正常校验通过时为 None）。"""

    answerability = str(item.get("answerability", ""))
    gold = item.get("gold") or []
    if answerability == "answerable" and not gold:
        return "answerable 缺少 gold 证据"
    if answerability == "unanswerable" and gold:
        return "unanswerable 不应带 gold"
    if answerability == "partial":
        if not gold:
            return "partial 缺少支持证据"
        if not item.get("answerability_basis"):
            return "partial 缺少 answerability_basis"
        if not item.get("missing_aspects"):
            return "partial 缺少 missing_aspects"
    if answerability == "unanswerable" and not item.get("answerability_basis"):
        return "unanswerable 缺少 answerability_basis"
    if item.get("query_type") == "multi_hop":
        spans = [str(entry.get("span", "")) for entry in gold if isinstance(entry, Mapping)]
        if len(spans) < 2 or len(set(spans)) != len(spans):
            return "multi_hop gold 证据不足或重复"
    return None


def attribute_retrieval_question(
    *,
    answerability: str,
    mode: str,
    final_evidence_ranks: Sequence[int | None],
    vector_evidence_ranks: Sequence[int | None] = (),
    bm25_evidence_ranks: Sequence[int | None] = (),
    pre_rerank_evidence_ranks: Sequence[int | None] = (),
    cutoff: int = HIT_CUTOFF,
    candidate_k: int = 20,
    data_issue: str | None = None,
    system_error: bool = False,
) -> dict[str, Any]:
    """对一题的单路/融合/重排结果做结构化归因。

    - ``*_evidence_ranks`` 是该证据在对应候选池/结果中的名次（1 起始；None=未出现）；
    - 只有 answerable 题参与 Hit@k 成败归因；partial/unanswerable 标为 not_applicable；
    - ``candidate_k`` 是单路候选池深度，用于区分“候选召回不足”和“池内排名靠后”。
    """

    if system_error:
        return {
            "category": "system_error",
            "defects": [],
            "note": "检索发生系统错误，未混入语义结果归因",
        }
    if answerability != "answerable":
        return {
            "category": "not_applicable",
            "defects": [],
            "note": f"answerability={answerability}，不进入 answerable Hit@k 归因",
        }
    if data_issue:
        return {
            "category": "data_or_gold_issue",
            "defects": [{"category": "data_or_gold_issue", "detail": data_issue}],
            "note": "数据/gold 校验或标注问题优先于检索算法归因",
        }
    if not final_evidence_ranks:
        return {
            "category": "data_or_gold_issue",
            "defects": [{"category": "data_or_gold_issue", "detail": "缺少 gold 证据"}],
            "note": "没有可归因的 gold 证据",
        }
    final_ranks = list(final_evidence_ranks)

    def _rank(values: Sequence[int | None], index: int) -> int | None:
        if index >= len(values):
            return None
        value = values[index]
        return int(value) if value is not None else None

    def _in_pool(rank: int | None) -> bool:
        return rank is not None and rank <= candidate_k

    if all(rank is not None and rank <= cutoff for rank in final_ranks):
        return {
            "category": "hit",
            "defects": [],
            "note": "所有 gold 证据均进入最终 top-k",
        }

    defects: list[dict[str, Any]] = []
    for index, final_rank in enumerate(final_ranks):
        if final_rank is not None and final_rank <= cutoff:
            continue
        vector_rank = _rank(vector_evidence_ranks, index)
        bm25_rank = _rank(bm25_evidence_ranks, index)
        pre_rerank_rank = _rank(pre_rerank_evidence_ranks, index)
        evidence_defects: list[dict[str, Any]] = []
        if mode in {"vector", "bm25"}:
            own_rank = vector_rank if mode == "vector" else bm25_rank
            if own_rank is None or own_rank > candidate_k:
                evidence_defects.append(
                    {
                        "category": "candidate_recall_shortage",
                        "detail": (
                            f"证据 {index} 不在 {mode} 候选池 top-{candidate_k} "
                            f"(rank={own_rank})"
                        ),
                    }
                )
            else:
                evidence_defects.append(
                    {
                        "category": "ranking_shortfall",
                        "detail": (
                            f"证据 {index} 在 {mode} 候选池 top-{candidate_k} 内但排名 "
                            f"{own_rank} 超出 top-{cutoff}"
                        ),
                    }
                )
        elif mode == "hybrid":
            in_vector = _in_pool(vector_rank)
            in_bm25 = _in_pool(bm25_rank)
            if not in_vector and not in_bm25:
                evidence_defects.append(
                    {
                        "category": "candidate_recall_shortage",
                        "detail": (
                            f"证据 {index} 不在 vector(top-{candidate_k}) 也不在 "
                            f"BM25(top-{candidate_k}) 候选池中"
                        ),
                    }
                )
            elif (vector_rank is not None and vector_rank <= cutoff) or (
                bm25_rank is not None and bm25_rank <= cutoff
            ):
                evidence_defects.append(
                    {
                        "category": "rrf_ranking_degradation",
                        "detail": (
                            f"证据 {index} 在单路 top-{cutoff} "
                            f"(vector={vector_rank}, bm25={bm25_rank})，"
                            f"但融合后名次为 {final_rank}"
                        ),
                    }
                )
            else:
                evidence_defects.append(
                    {
                        "category": "ranking_shortfall",
                        "detail": (
                            f"证据 {index} 在候选池内 (vector={vector_rank}, "
                            f"bm25={bm25_rank}) 但各路均未进 top-{cutoff}，"
                            f"融合后名次 {final_rank}"
                        ),
                    }
                )
        elif mode == "hybrid+rerank":
            in_vector = _in_pool(vector_rank)
            in_bm25 = _in_pool(bm25_rank)
            if pre_rerank_rank is not None and pre_rerank_rank <= cutoff:
                evidence_defects.append(
                    {
                        "category": "rerank_misranking",
                        "detail": (
                            f"证据 {index} 重排前第 {pre_rerank_rank} 名进入 top-{cutoff}，"
                            f"重排后变为 {final_rank}"
                        ),
                    }
                )
            elif (vector_rank is not None and vector_rank <= cutoff) or (
                bm25_rank is not None and bm25_rank <= cutoff
            ):
                evidence_defects.append(
                    {
                        "category": "rrf_ranking_degradation",
                        "detail": (
                            f"证据 {index} 单路进 top-{cutoff} "
                            f"(vector={vector_rank}, bm25={bm25_rank})，"
                            f"但融合后名次 {pre_rerank_rank} 已掉出 top-{cutoff}，"
                            f"重排后 {final_rank}"
                        ),
                    }
                )
            elif not in_vector and not in_bm25:
                evidence_defects.append(
                    {
                        "category": "candidate_recall_shortage",
                        "detail": (
                            f"证据 {index} 不在 vector/BM25 候选池 top-{candidate_k} 中"
                        ),
                    }
                )
            else:
                evidence_defects.append(
                    {
                        "category": "ranking_shortfall",
                        "detail": (
                            f"证据 {index} 在候选池内但融合与重排后名次仍为 {final_rank}"
                        ),
                    }
                )
        else:
            evidence_defects.append(
                {
                    "category": "ranking_shortfall",
                    "detail": f"未知 mode={mode}，名次 {final_rank}",
                }
            )
        defects.extend(evidence_defects)

    priority = [
        "data_or_gold_issue",
        "rerank_misranking",
        "rrf_ranking_degradation",
        "candidate_recall_shortage",
        "ranking_shortfall",
    ]
    categories = {entry["category"] for entry in defects}
    category = next((name for name in priority if name in categories), "ranking_shortfall")
    return {
        "category": category,
        "defects": defects,
        "note": "；".join(entry["detail"] for entry in defects),
    }


def select_fusion_config(
    records: Sequence[Mapping[str, Any]],
    *,
    bm25_summary: Mapping[str, Any],
    keyword_hit3_tolerance: float = 0.0,
    keyword_ndcg3_tolerance: float = 0.02,
) -> dict[str, Any]:
    """按预先登记的规则从有限融合搜索空间中选择配置。

    规则：
    1. 硬约束：keyword 类 Hit@3 >= BM25 keyword Hit@3，且
       keyword nDCG@3 >= BM25 keyword nDCG@3 - ``keyword_ndcg3_tolerance``；
    2. 在满足约束的配置中，按 answerable nDCG@3 降序、Hit@3 降序、MRR@3 降序、
       latency_mean_ms 升序、config_id 升序选择；
    3. 若没有配置满足硬约束，selected=None，建议保留 BM25（负结果）；
    4. 若 selected 未优于 BM25，也如实标记为不采用复杂方案。
    """

    bm25_keyword = (bm25_summary.get("by_query_type") or {}).get("keyword") or {}
    bm25_answerable = bm25_summary.get("answerable") or {}
    keyword_floor_hit3 = int(bm25_keyword.get("hit_at_3", 0)) - float(
        keyword_hit3_tolerance
    )
    keyword_floor_ndcg3 = float(bm25_keyword.get("ndcg_at_3", 0.0)) - float(
        keyword_ndcg3_tolerance
    )

    evaluated: list[dict[str, Any]] = []
    for raw in records:
        record = dict(raw)
        summary = record["summary"]
        answerable = summary["answerable"]
        keyword = (summary.get("by_query_type") or {}).get("keyword") or {}
        constraint_reasons: list[str] = []
        keyword_hit3 = int(keyword.get("hit_at_3", 0))
        keyword_ndcg3 = float(keyword.get("ndcg_at_3", 0.0))
        if keyword_hit3 < keyword_floor_hit3:
            constraint_reasons.append(
                f"keyword Hit@3 {keyword_hit3} < 下限 {keyword_floor_hit3:g} "
                f"(BM25={bm25_keyword.get('hit_at_3', 0)})"
            )
        if keyword_ndcg3 < keyword_floor_ndcg3:
            constraint_reasons.append(
                f"keyword nDCG@3 {keyword_ndcg3:.4f} < 下限 {keyword_floor_ndcg3:.4f} "
                f"(BM25={bm25_keyword.get('ndcg_at_3', 0.0):.4f})"
            )
        evaluated.append(
            {
                "config_id": record["config_id"],
                "backend": record.get("backend"),
                "mode": record.get("mode"),
                "params": record.get("params", {}),
                "keyword_constraint_satisfied": not constraint_reasons,
                "constraint_failures": constraint_reasons,
                "answerable_metrics": {
                    key: answerable.get(key)
                    for key in (
                        "count",
                        "hit_at_3",
                        "hit_at_4",
                        "mrr_at_3",
                        "ndcg_at_3",
                        "ndcg_at_4",
                        "latency_mean_ms",
                    )
                },
                "keyword_metrics": {
                    key: keyword.get(key)
                    for key in ("count", "hit_at_3", "ndcg_at_3", "mrr_at_3")
                },
            }
        )

    passing = [item for item in evaluated if item["keyword_constraint_satisfied"]]
    passing.sort(
        key=lambda item: (
            -float(item["answerable_metrics"].get("ndcg_at_3", 0.0)),
            -int(item["answerable_metrics"].get("hit_at_3", 0)),
            -float(item["answerable_metrics"].get("mrr_at_3", 0.0)),
            float(item["answerable_metrics"].get("latency_mean_ms", 0.0)),
            str(item["config_id"]),
        )
    )
    selected = passing[0] if passing else None

    def _beats_bm25(metrics: Mapping[str, Any]) -> bool:
        candidate_ndcg = float(metrics.get("ndcg_at_3", 0.0))
        bm25_ndcg = float(bm25_answerable.get("ndcg_at_3", 0.0))
        if candidate_ndcg > bm25_ndcg:
            return True
        if candidate_ndcg == bm25_ndcg:
            return int(metrics.get("hit_at_3", 0)) > int(
                bm25_answerable.get("hit_at_3", 0)
            )
        return False

    beats_bm25 = bool(selected and _beats_bm25(selected["answerable_metrics"]))
    if selected is None:
        recommendation = "keep_bm25_no_config_satisfied_keyword_constraint"
    elif beats_bm25:
        recommendation = "adopt_selected_config"
    else:
        recommendation = "keep_bm25_selected_config_not_better"
    return {
        "constraint": {
            "keyword_hit3_floor": keyword_floor_hit3,
            "keyword_ndcg3_floor": keyword_ndcg3,
            "keyword_hit3_tolerance": keyword_hit3_tolerance,
            "keyword_ndcg3_tolerance": keyword_ndcg3_tolerance,
            "bm25_keyword": {
                "hit_at_3": bm25_keyword.get("hit_at_3", 0),
                "ndcg_at_3": bm25_keyword.get("ndcg_at_3", 0.0),
            },
        },
        "primary_metric": "answerable nDCG@3",
        "tie_breakers": ["answerable Hit@3", "answerable MRR@3", "latency_mean_ms", "config_id"],
        "evaluated": evaluated,
        "passing_config_ids": [item["config_id"] for item in passing],
        "selected": selected,
        "selected_config": (
            {
                "config_id": selected["config_id"],
                "backend": selected["backend"],
                "mode": selected["mode"],
                "params": selected["params"],
            }
            if selected
            else None
        ),
        "bm25_answerable_metrics": {
            key: bm25_answerable.get(key)
            for key in (
                "count",
                "hit_at_3",
                "hit_at_4",
                "mrr_at_3",
                "ndcg_at_3",
                "ndcg_at_4",
                "latency_mean_ms",
            )
        },
        "beats_bm25": beats_bm25,
        "recommendation": recommendation,
    }


def diff_mode_rows(
    reference_rows: Sequence[Mapping[str, Any]],
    candidate_rows: Sequence[Mapping[str, Any]],
    *,
    cutoff: int = HIT_CUTOFF,
) -> dict[str, Any]:
    """比较两个检索模式逐题命中/名次变化（用于列出 hybrid 改善/损害样本）。"""

    reference = {str(row["id"]): row for row in reference_rows}
    candidate = {str(row["id"]): row for row in candidate_rows}
    common = sorted(set(reference) & set(candidate))
    improved: list[dict[str, Any]] = []
    harmed: list[dict[str, Any]] = []
    rank_improved: list[dict[str, Any]] = []
    rank_harmed: list[dict[str, Any]] = []

    def _hit(rank: Any) -> bool:
        return rank is not None and int(rank) <= cutoff

    for qid in common:
        ref = reference[qid]
        cand = candidate[qid]
        ref_rank = ref.get("rank")
        cand_rank = cand.get("rank")
        ref_hit = _hit(ref_rank)
        cand_hit = _hit(cand_rank)
        entry = {
            "id": qid,
            "query_type": ref.get("query_type"),
            "reference_rank": ref_rank,
            "candidate_rank": cand_rank,
            "reference_hit_at_4": int(ref_hit),
            "candidate_hit_at_4": int(cand_hit),
            "reference_ndcg_at_3": ndcg_at_cutoff(
                int(ref_rank) if ref_rank is not None else None, 3
            ),
            "candidate_ndcg_at_3": ndcg_at_cutoff(
                int(cand_rank) if cand_rank is not None else None, 3
            ),
            "reference_ndcg_at_4": ndcg_at_cutoff(
                int(ref_rank) if ref_rank is not None else None, cutoff
            ),
            "candidate_ndcg_at_4": ndcg_at_cutoff(
                int(cand_rank) if cand_rank is not None else None, cutoff
            ),
        }
        if cand_hit and not ref_hit:
            improved.append(entry)
        elif ref_hit and not cand_hit:
            harmed.append(entry)
        elif ref_hit and cand_hit and ref_rank is not None and cand_rank is not None:
            if int(cand_rank) < int(ref_rank):
                rank_improved.append(entry)
            elif int(cand_rank) > int(ref_rank):
                rank_harmed.append(entry)
    return {
        "reference_count": len(reference),
        "candidate_count": len(candidate),
        "improved_hit_at_4": improved,
        "harmed_hit_at_4": harmed,
        "rank_improved": rank_improved,
        "rank_harmed": rank_harmed,
        "net_hit_at_4_delta": len(improved) - len(harmed),
    }
