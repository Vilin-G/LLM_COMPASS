"""可复现检索对照评测。

支持 4 组检索：
    vector         纯向量（离线确定性哈希嵌入 / provider 嵌入）
    bm25           纯 BM25（jieba 分词）
    hybrid         向量 + BM25 + RRF（k=60）
    hybrid+rerank  hybrid 候选 + 本地确定性词面重排（可插拔 rerank 示例）

指标：Hit@3、Hit@4、MRR、nDCG（单相关块二元相关性）与每组延迟（mean/p95）。
命中定义统一为：top-k 中存在 source == gold_file 且包含 gold_span 的 chunk。

默认使用离线确定性哈希嵌入，无需任何 API Key；这组数字用于验证流程与评测口径
可复现，不代表真实 provider 语义嵌入的效果。使用 --backend provider 需要配置
DASHSCOPE_API_KEY / DASHSCOPE_BASE_URL / EMBEDDING_MODEL，并会产生真实网络调用。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings, validate_provider_fields  # noqa: E402
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.evaluation import (  # noqa: E402
    VALID_TYPES,
    load_questions,
    rank_in,
    rank_metrics,
    summarize_rows,
    validate_questions,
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
    match_gold,
)

ALL_MODES = ("vector", "bm25", "hybrid", "hybrid+rerank")
DEFAULT_QUESTIONS = "eval/questions.json"

LEGACY_FILES = {
    "vector_k3": "eval/baseline_30_k3.json",
    "vector_k4": "eval/baseline_30_k4.json",
    "hybrid_k3": "eval/hybrid_30_k3.json",
    "hybrid_k4": "eval/hybrid_30_k4.json",
}


def preview(text: str, limit: int = 60) -> str:
    flat = " ".join(text.split())
    return flat[:limit] + ("…" if len(flat) > limit else "")


def _resolve(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def _questions_sha256(questions: Sequence[dict[str, Any]]) -> str:
    payload = json.dumps(list(questions), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_eval_settings(
    backend: str,
    *,
    notes_dir: str | Path | None = None,
    chroma_dir: str | Path | None = None,
) -> Settings:
    notes = _resolve(notes_dir) if notes_dir else ROOT / "notes"
    chroma = Path(chroma_dir) if chroma_dir else ROOT / ".eval_tmp_chroma"
    if backend == "offline":
        return Settings.offline(notes_dir=notes, chroma_dir=chroma)
    if backend == "provider":
        base = Settings.from_env(require_chat=False)
        settings = replace(
            base,
            embedding_backend="provider",
            notes_dir=notes,
            chroma_dir=chroma,
        )
        validate_provider_fields(settings, need_chat=False, need_embedding=True)
        return settings
    raise ValueError(f"不支持的 backend: {backend}")


def check_legacy_materials() -> dict[str, Any]:
    """重算历史归档结果文件，核对旧材料口径；不修改任何标准答案。"""

    entries: dict[str, Any] = {}
    for key, rel in LEGACY_FILES.items():
        path = ROOT / rel
        if not path.exists():
            entries[key] = {"file": rel, "exists": False}
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("results", [])
        recomputed_by_type = {
            type_name: {
                "hit": sum(
                    1
                    for row in rows
                    if row.get("type") == type_name and row.get("hit")
                ),
                "total": sum(1 for row in rows if row.get("type") == type_name),
            }
            for type_name in VALID_TYPES
        }
        recomputed_hits = sum(1 for row in rows if row.get("hit"))
        reported_by_type = payload.get("by_type", {})
        consistent = (
            recomputed_hits == payload.get("total_hit")
            and len(rows) == payload.get("total")
            and recomputed_by_type == reported_by_type
        )
        entries[key] = {
            "file": rel,
            "exists": True,
            "mode": payload.get("mode"),
            "k": payload.get("k"),
            "reported_total_hit": payload.get("total_hit"),
            "reported_total": payload.get("total"),
            "recomputed_total_hit": recomputed_hits,
            "recomputed_total": len(rows),
            "by_type": recomputed_by_type,
            "internally_consistent": consistent,
        }

    def claim_detail(key: str, vector_key: str, hybrid_key: str, description: str) -> dict[str, Any]:
        vector = entries.get(vector_key, {})
        hybrid = entries.get(hybrid_key, {})
        return {
            "claim": description,
            "vector_file": vector.get("file"),
            "hybrid_file": hybrid.get("file"),
            "historical_vector_hit": vector.get("recomputed_total_hit"),
            "historical_hybrid_hit": hybrid.get("recomputed_total_hit"),
            "historical_total": vector.get("recomputed_total"),
            "historical_consistent": bool(
                vector.get("internally_consistent") and hybrid.get("internally_consistent")
            ),
            "reproduced_in_current_run": False,
            "status": "未复现（历史 provider 运行归档；当前运行不重跑旧 provider 配置）",
        }

    return {
        "archived_results": entries,
        "claims": {
            "resume_hit4": claim_detail(
                "resume_hit4",
                "vector_k4",
                "hybrid_k4",
                "简历：Hit@4 25/30 → 27/30（纯向量 → 混合 RRF，k=4）",
            ),
            "lecture_hit3": claim_detail(
                "lecture_hit3",
                "vector_k3",
                "hybrid_k3",
                "深挖讲义：Hit@3 24/30 → 25/30（纯向量 → 混合 RRF，k=3）",
            ),
        },
        "conclusion": (
            "两条旧口径不是同一 k 下的矛盾：简历写 Hit@4，讲义写 Hit@3；"
            "历史归档文件内部重算一致。当前评测使用当前代码与当前题集/嵌入后端，"
            "旧 provider 数字在当前环境未复现，需真实 provider 凭据与相同配置另行复核；"
            "未倒推或修改 gold_span。"
        ),
    }


def run_evaluation(
    settings: Settings,
    questions: Sequence[dict[str, Any]],
    *,
    modes: Sequence[str] = ALL_MODES,
    k: int = 4,
    warmup: bool = True,
) -> dict[str, Any]:
    if not questions:
        raise ValueError("评测题集为空")
    validation_errors = validate_questions(
        questions,
        settings.notes_dir,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    if validation_errors:
        raise ValueError("评测题集校验失败：\n" + "\n".join(validation_errors))
    unknown_modes = [mode for mode in modes if mode not in ALL_MODES]
    if unknown_modes:
        raise ValueError(f"不支持的检索组: {unknown_modes}，可选 {list(ALL_MODES)}")
    if k < 1:
        raise ValueError("--k 必须 >= 1")
    cutoff = max(int(k), 4)

    split_docs = load_and_split(settings)
    embeddings = build_embeddings(settings)
    vector_store, index_info = IndexManager(settings, embeddings).ensure_index(
        split_docs, rebuild=True
    )
    try:
        bm25 = build_bm25(split_docs)

        results: dict[str, Any] = {}
        for mode in modes:
            retriever = build_retriever(
                mode,
                vector_store=vector_store,
                split_docs=split_docs,
                bm25=bm25,
                candidate_k=settings.candidate_k,
                rrf_k=settings.rrf_k,
            )
            if warmup:
                retriever.retrieve(questions[0]["question"], 1)
            rows: list[dict[str, Any]] = []
            for item in questions:
                started = time.perf_counter()
                docs = retriever.retrieve(item["question"], cutoff)
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                rank = rank_in(docs, item)
                metrics = rank_metrics(rank, cutoff)
                retrieved = [
                    {
                        "rank": index + 1,
                        "source": doc.metadata.get("source"),
                        "hit": match_gold(doc, item),
                        "preview": preview(doc.page_content),
                    }
                    for index, doc in enumerate(docs)
                ]
                rows.append(
                    {
                        "id": item["id"],
                        "type": item["type"],
                        "question": item["question"],
                        "rank": rank,
                        "hit_at_3": metrics["hit_at_3"],
                        "hit_at_4": metrics["hit_at_4"],
                        "reciprocal_rank": metrics["reciprocal_rank"],
                        "ndcg": metrics["ndcg"],
                        "latency_ms": round(elapsed_ms, 4),
                        "retrieved": retrieved,
                    }
                )
            summary = summarize_rows(rows, cutoff)
            results[mode] = {
                "retriever": retriever.name,
                "summary": summary["overall"],
                "by_type": summary["by_type"],
                "per_question": rows,
            }
    finally:
        close_vector_store(vector_store)

    legacy_subset: dict[str, Any] | None = None
    legacy_ids = {f"q{index:02d}" for index in range(1, 31)}
    if legacy_ids.issubset({item["id"] for item in questions}):
        legacy_subset = {
            "note": "仅旧 30 题（q01-q30）子集在当前后端的评测结果，用于口径对照，不是旧 provider 结果复现",
            "results": {
                mode: summarize_rows(
                    [
                        row
                        for row in results[mode]["per_question"]
                        if row["id"] in legacy_ids
                    ],
                    cutoff,
                )["overall"]
                for mode in modes
            },
        }

    payload: dict[str, Any] = {
        "schema_version": "llm-compass-eval-v2",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "evaluation": {
            "backend": settings.embedding_backend,
            "offline_reproducible": settings.embedding_backend == "offline",
            "data_source": "repo notes/*.md",
            "questions_count": len(questions),
            "questions_sha256": _questions_sha256(questions),
            "embedding": {
                "backend": settings.embedding_backend,
                "model": settings.embedding_model,
                "dimension": (
                    settings.offline_embedding_dim
                    if settings.embedding_backend == "offline"
                    else None
                ),
                "note": (
                    "确定性特征哈希嵌入（词 + 字符二元组），不是语义模型；用于离线可复现回归"
                    if settings.embedding_backend == "offline"
                    else "真实 provider 嵌入（结果受模型版本/网络/服务状态影响）"
                ),
            },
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
            },
            "metric_definitions": {
                "hit_at_k": "top-k 中存在 source==gold_file 且包含 gold_span 的 chunk 记 1，否则 0",
                "mrr_at_k": "第一个命中 chunk 名次 r 的倒数 1/r（r<=cutoff），未命中 0",
                "ndcg_at_k": "单相关块二元相关性：命中名次 r 得 1/log2(r+1)，未命中 0",
                "latency": "单题检索耗时（含查询嵌入/相似度检索/融合/重排；不含建索引与预热），mean_ms 与 p95_ms",
            },
        },
        "legacy_materials_check": check_legacy_materials(),
        "legacy_30_subset": legacy_subset,
        "results": results,
    }
    return payload


def _format_metric_row(name: str, summary: dict[str, Any], cutoff: int) -> str:
    total = summary["count"]
    return (
        f"| {name} | {summary['hit_at_3']}/{total} ({summary['hit_at_3_rate']:.1%}) "
        f"| {summary['hit_at_4']}/{total} ({summary['hit_at_4_rate']:.1%}) "
        f"| {summary['mrr_at_k']:.4f} | {summary['ndcg_at_k']:.4f} "
        f"| {summary['latency_mean_ms']:.3f} | {summary['latency_p95_ms']:.3f} |"
    )


def render_report(payload: dict[str, Any]) -> str:
    evaluation = payload["evaluation"]
    results = payload["results"]
    cutoff = evaluation["retrieval_params"]["cutoff"]
    count = evaluation["questions_count"]
    lines: list[str] = [
        "# LLM Compass 检索对照评测报告",
        "",
        f"- 生成时间（UTC）：`{payload['generated_at_utc']}`",
        f"- 数据：`notes/*.md`，共 {count} 题（问题集哈希 `{evaluation['questions_sha256'][:12]}…`）",
        f"- 嵌入后端：`{evaluation['embedding']['backend']}` / `{evaluation['embedding']['model']}`"
        f"（维度 {evaluation['embedding']['dimension']}）",
        f"- 可离线复现：{'是（确定性哈希嵌入，不是真实语义模型）' if evaluation['offline_reproducible'] else '否（真实 provider 调用）'}",
        f"- 固定参数：chunk_size={evaluation['retrieval_params']['chunk_size']}, "
        f"chunk_overlap={evaluation['retrieval_params']['chunk_overlap']}, "
        f"candidate_k={evaluation['retrieval_params']['candidate_k']}, "
        f"rrf_k={evaluation['retrieval_params']['rrf_k']}, "
        f"cutoff={cutoff}, distance={evaluation['retrieval_params']['distance_space']}",
        f"- 索引配置指纹：`{evaluation['index']['config_fingerprint'][:16]}…`",
        f"- 命中定义：{evaluation['metric_definitions']['hit_at_k']}",
        "",
        f"## 结果汇总（{count} 题）",
        "",
        f"| 检索组 | Hit@3 | Hit@4 | MRR@{cutoff} | nDCG@{cutoff} | 延迟均值 ms | 延迟 p95 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode in evaluation.get("modes", list(results)):
        if mode in results:
            lines.append(_format_metric_row(mode, results[mode]["summary"], cutoff))

    lines.extend(
        [
            "",
            "## 分类型 Hit@4",
            "",
            "| 检索组 | keyword | semantic | both |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for mode, mode_result in results.items():
        cells = []
        for type_name in VALID_TYPES:
            bucket = mode_result["by_type"][type_name]
            cells.append(f"{bucket['hit_at_4']}/{bucket['count']}")
        lines.append(f"| {mode} | " + " | ".join(cells) + " |")

    lines.extend(["", "## Hit@4 未命中题号", ""])
    for mode, mode_result in results.items():
        failed = mode_result["summary"]["failed_ids_hit_at_4"]
        lines.append(f"- `{mode}`：{', '.join(failed) if failed else '无'}")

    legacy = payload["legacy_materials_check"]
    lines.extend(
        [
            "",
            "## 旧材料口径核对（简历 vs 深挖讲义）",
            "",
            "历史归档文件逐题重算（仅读取历史结果行，不修改题集/标准答案）：",
            "",
        ]
    )
    for key in ("vector_k3", "vector_k4", "hybrid_k3", "hybrid_k4"):
        entry = legacy["archived_results"].get(key, {})
        if entry.get("exists"):
            lines.append(
                f"- `{entry['file']}`：Hit@{entry['k']} = {entry['recomputed_total_hit']}/{entry['recomputed_total']}，"
                f"与文件汇总一致：{'是' if entry['internally_consistent'] else '否'}"
            )
    current_backend_desc = (
        "本次运行为离线确定性哈希嵌入（未调用真实 provider）"
        if evaluation["offline_reproducible"]
        else "本次运行走了真实 provider 嵌入，但题集已扩展到 60 题且未按旧代码/旧模型配置重跑旧归档"
    )
    lines.extend(
        [
            "",
            "- 简历「Hit@4 25/30 → 27/30」对应：纯向量 k=4 → 混合 RRF k=4。",
            "- 深挖讲义「Hit@3 24/30 → 25/30」对应：纯向量 k=3 → 混合 RRF k=3。",
            f"- 两条口径不是同一 cutoff 下的冲突，历史归档文件内部均可重算一致；但历史数字来自旧 provider 嵌入运行，"
            f"{current_backend_desc}，且题集为 {count} 题，**旧 provider 数字当前未复现**；"
            "未倒推或修改 `gold_span`。",
        ]
    )
    if payload.get("legacy_30_subset"):
        subset = payload["legacy_30_subset"]
        lines.extend(
            [
                "",
                f"当前后端下旧 30 题子集（{subset['note']}）：",
                "",
                f"| 检索组 | Hit@3 | Hit@4 | MRR@{cutoff} | nDCG@{cutoff} |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for mode, summary in subset["results"].items():
            lines.append(
                f"| {mode} | {summary['hit_at_3']}/{summary['count']} | "
                f"{summary['hit_at_4']}/{summary['count']} | {summary['mrr_at_k']:.4f} | "
                f"{summary['ndcg_at_k']:.4f} |"
            )

    lines.extend(
        [
            "",
            "## 未验证边界与复现说明",
            "",
            "- 离线结果仅验证当前代码、切块、索引与检索链路的可复现性；确定性哈希嵌入不是语义模型，不能代表真实 provider 的语义检索强弱。",
            "- 真实 provider 结果需要在具备凭据的环境中运行 `python eval/run_eval.py --backend provider` 复核；本次未验证。",
            "- 延迟是本机单线程、单题查询耗时（不含索引构建与预热）；不同机器/网络/provider 延迟不可直接比较。",
            "- 本评测只评估检索命中与排序指标，不评估生成答案正确性、忠实度、引用准确率或端到端问答质量。",
            "- 复现命令（Windows / Linux 均可，Windows 用 `.venv\\Scripts\\python.exe`，Linux CI 用 `.venv/bin/python`）：",
            "",
            "```bash",
            "python eval/run_eval.py --backend offline --out eval/results/offline_eval.json --report eval/REPORT.md",
            "```",
        ]
    )
    return "\n".join(lines) + "\n"


def default_output_paths(backend: str) -> tuple[Path, Path]:
    if backend == "offline":
        return ROOT / "eval" / "results" / "offline_eval.json", ROOT / "eval" / "REPORT.md"
    return ROOT / "eval" / "results" / "provider_eval.json", ROOT / "eval" / "REPORT_PROVIDER.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Compass 可复现检索对照评测")
    parser.add_argument("--backend", choices=["offline", "provider"], default="offline")
    parser.add_argument("--questions", default=DEFAULT_QUESTIONS)
    parser.add_argument("--modes", default=",".join(ALL_MODES))
    parser.add_argument("--k", type=int, default=4, help="检索截断 cutoff（至少为 4 以同时计算 Hit@3/Hit@4）")
    parser.add_argument("--out", default=None, help="机器可读 JSON 输出路径")
    parser.add_argument("--report", default=None, help="Markdown 报告输出路径")
    parser.add_argument("--notes-dir", default=None)
    parser.add_argument("--chroma-dir", default=None)
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    unknown = [mode for mode in modes if mode not in ALL_MODES]
    if unknown:
        parser.error(f"不支持的 --modes: {unknown}，可选 {list(ALL_MODES)}")

    temp_context: tempfile.TemporaryDirectory[str] | None = None
    chroma_dir = args.chroma_dir
    if not chroma_dir:
        temp_context = tempfile.TemporaryDirectory(
            prefix="llm_compass_eval_", ignore_cleanup_errors=True
        )
        chroma_dir = temp_context.name
    out_path, report_path = default_output_paths(args.backend)
    if args.out:
        out_path = _resolve(args.out)
    if args.report:
        report_path = _resolve(args.report)

    try:
        settings = build_eval_settings(
            args.backend,
            notes_dir=args.notes_dir,
            chroma_dir=chroma_dir,
        )
        questions_path = _resolve(args.questions)
        questions = load_questions(questions_path)
        payload = run_evaluation(
            settings,
            questions,
            modes=modes,
            k=args.k,
            warmup=not args.no_warmup,
        )
        payload["evaluation"]["modes"] = list(modes)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_report(payload), encoding="utf-8")
    except CompassError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"提示: {exc.hint}", file=sys.stderr)
        return exc.exit_code
    except ValueError as exc:
        print(f"评测配置错误: {exc}", file=sys.stderr)
        return 2
    finally:
        if temp_context is not None:
            temp_context.cleanup()

    if args.quiet:
        for mode in modes:
            summary = payload["results"][mode]["summary"]
            print(
                f"{mode}: Hit@3={summary['hit_at_3']}/{summary['count']} "
                f"Hit@4={summary['hit_at_4']}/{summary['count']} "
                f"MRR={summary['mrr_at_k']:.4f} nDCG={summary['ndcg_at_k']:.4f} "
                f"mean={summary['latency_mean_ms']:.3f}ms p95={summary['latency_p95_ms']:.3f}ms"
            )
    else:
        for mode in modes:
            summary = payload["results"][mode]["summary"]
            print(
                f"{mode}: Hit@3={summary['hit_at_3']}/{summary['count']} "
                f"Hit@4={summary['hit_at_4']}/{summary['count']} "
                f"MRR@{payload['evaluation']['retrieval_params']['cutoff']}={summary['mrr_at_k']:.4f} "
                f"nDCG={summary['ndcg_at_k']:.4f} "
                f"latency_mean={summary['latency_mean_ms']:.3f}ms "
                f"p95={summary['latency_p95_ms']:.3f}ms"
            )
    print(f"结果 JSON: {out_path}")
    print(f"报告: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
