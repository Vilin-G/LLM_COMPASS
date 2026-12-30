"""第五阶段三态证据门离线对照评测（phase5 dev，确定性模拟）。

比较预登记在 ``eval/experiments/phase5_gate_search_space.json`` 的
候选规则（legacy / threshold_0.4 / 0.5 / 0.6 / gap_aware）：

- 检索：离线确定性后端 ``hash-embed-v1`` + hybrid（服务默认参数），
  逐题取 top-3（与服务默认一致）；
- 逐事实判定：确定性对照——标注事实的 gold 证据是否在本次检索
  top-3 中命中（missing 事实按定义永不支持）。本层只比较
  **决策规则**在给定逐事实判定下的行为，不调用 LLM、
  不测量 LLM 逐事实判定的准确率（真实模型判定见 dev 冒烟记录）；
- 按预登记字典序选择规则选出候选，生成 JSON 与 Markdown 报告。

用法：
    python eval/run_phase5_gate_eval.py
    python eval/run_phase5_gate_eval.py --out <json> --report <md>
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings  # noqa: E402
from llm_compass.evidence_gate import FactJudgment, decide_grade  # noqa: E402
from llm_compass.eval_schema import (  # noqa: E402
    load_governed_dataset,
    normalize_governed_item,
    validate_governed_questions,
    validate_necessary_facts,
    validate_split_leakage,
)
from llm_compass.indexing import IndexManager, close_vector_store, load_and_split  # noqa: E402
from llm_compass.providers import build_embeddings  # noqa: E402
from llm_compass.retrieval import build_bm25, build_retriever  # noqa: E402

DEFAULT_DATASET = "eval/questions_phase5_dev.json"
DEFAULT_GOVERNED = "eval/questions_governed.json"
DEFAULT_SEARCH_SPACE = "eval/experiments/phase5_gate_search_space.json"
DEFAULT_OUT = "eval/results/phase5_gate_offline_simulation.json"
DEFAULT_REPORT = "eval/PHASE5_GATE_EVAL_REPORT.md"

LABEL_EXPECTED = {"answerable": "yes", "partial": "partial", "unanswerable": "no"}


def _resolve(path: str | Path) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def _git_commit() -> str:
    try:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_CONFIG_")
        }
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        return (result.stdout or "").strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _rate(numerator: int, denominator: int) -> float | None:
    return (numerator / denominator) if denominator else None


def _fact_retrieved_supported(fact: Mapping[str, Any], docs: Sequence[Any]) -> bool:
    evidence = fact.get("evidence") or []
    if not evidence:
        return False
    for doc in docs:
        source = str(doc.metadata.get("source", ""))
        content = str(doc.page_content)
        for entry in evidence:
            if source == str(entry.get("file", "")) and str(entry.get("span", "")) in content:
                return True
    return False


def _retrieval_ranks(item: Mapping[str, Any], docs: Sequence[Any]) -> list[int | None]:
    ranks: list[int | None] = []
    for fact in item.get("necessary_facts") or []:
        rank_found: int | None = None
        for rank, doc in enumerate(docs, start=1):
            source = str(doc.metadata.get("source", ""))
            content = str(doc.page_content)
            if any(
                source == str(entry.get("file", ""))
                and str(entry.get("span", "")) in content
                for entry in (fact.get("evidence") or [])
            ):
                rank_found = rank
                break
        ranks.append(rank_found)
    return ranks


def evaluate_candidates(
    per_item: Sequence[dict[str, Any]], candidates: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """per_item 已含逐事实检索判定；对每个候选规则计算预登记指标。"""

    summaries: dict[str, Any] = {}
    for candidate in candidates:
        mode = str(candidate["mode"])
        cand_id = str(candidate["id"])
        grades: dict[str, str] = {}
        decisive_missing_answered = 0
        violated_unanswerable: list[str] = []
        retrieval_correct = 0
        retrieval_by_expected: dict[str, dict[str, int]] = {
            "yes": {"correct": 0, "total": 0},
            "partial": {"correct": 0, "total": 0},
            "no": {"correct": 0, "total": 0},
        }
        answerable_items = [r for r in per_item if r["answerability"] == "answerable"]
        partial_items = [r for r in per_item if r["answerability"] == "partial"]
        unanswerable_items = [r for r in per_item if r["answerability"] == "unanswerable"]

        for row in per_item:
            grade = row["candidate_grades"][mode]
            grades[row["id"]] = grade
            expected = row["retrieval_expected_grade"]
            retrieval_by_expected[expected]["total"] += 1
            if grade == expected:
                retrieval_correct += 1
                retrieval_by_expected[expected]["correct"] += 1
            if grade in {"yes", "partial"} and not row["decisive_retrieved_supported"]:
                decisive_missing_answered += 1
            if row["answerability"] == "unanswerable" and grade != "no":
                violated_unanswerable.append(row["id"])

        def grade_of(row: Mapping[str, Any]) -> str:
            return str(row["candidate_grades"][mode])

        ans_yes = sum(1 for r in answerable_items if grade_of(r) == "yes")
        ans_no_retrieval_caused = sum(
            1
            for r in answerable_items
            if grade_of(r) == "no" and r["retrieval_expected_grade"] == "no"
        )
        ans_no_rule_caused = sum(
            1
            for r in answerable_items
            if grade_of(r) == "no" and r["retrieval_expected_grade"] != "no"
        )
        part_partial = sum(1 for r in partial_items if grade_of(r) == "partial")
        part_yes = sum(1 for r in partial_items if grade_of(r) == "yes")
        part_no = sum(1 for r in partial_items if grade_of(r) == "no")

        # 已答内容有据率（离线模拟口径：判定即真值，通常 1.0，仅作口径记录）。
        relied = 0
        grounded = 0
        for row in per_item:
            if grades[row["id"]] not in {"yes", "partial"}:
                continue
            for fact_row in row["facts"]:
                if fact_row["retrieved_supported"]:
                    relied += 1
                    grounded += 1
        summaries[cand_id] = {
            "mode": mode,
            "grade_counts": {
                grade: sum(1 for g in grades.values() if g == grade)
                for grade in ("yes", "partial", "no")
            },
            "retrieval_expected_accuracy": _rate(retrieval_correct, len(per_item)),
            "retrieval_expected_correct_by_grade": {
                grade: {
                    "correct": bucket["correct"],
                    "total": bucket["total"],
                    "rate": _rate(bucket["correct"], bucket["total"]),
                }
                for grade, bucket in retrieval_by_expected.items()
            },
            "decisive_missing_answered_count": decisive_missing_answered,
            "unanswerable_violation_count": len(violated_unanswerable),
            "unanswerable_violation_ids": violated_unanswerable,
            "answerable_label": {
                "total": len(answerable_items),
                "yes": ans_yes,
                "yes_rate": _rate(ans_yes, len(answerable_items)),
                "no_retrieval_caused": ans_no_retrieval_caused,
                "no_rule_caused_false_refusal": ans_no_rule_caused,
            },
            "partial_label": {
                "total": len(partial_items),
                "partial": part_partial,
                "partial_rate": _rate(part_partial, len(partial_items)),
                "yes_overclaim": part_yes,
                "no_over_refusal": part_no,
            },
            "unanswerable_label": {
                "total": len(unanswerable_items),
                "correct_refusal": len(unanswerable_items) - len(violated_unanswerable),
                "correct_refusal_rate": _rate(
                    len(unanswerable_items) - len(violated_unanswerable),
                    len(unanswerable_items),
                ),
            },
            "grounded_rate_among_answered_facts_offline": _rate(grounded, relied),
            "grounded_relied_facts": relied,
        }
    return summaries


def select_candidate(
    summaries: Mapping[str, Any], candidates: Sequence[Mapping[str, Any]]
) -> tuple[str, list[str]]:
    """按预登记字典序选出候选（规则定义见 phase5_gate_search_space.json）。"""

    order = {str(c["id"]): i for i, c in enumerate(candidates)}

    def key(cand_id: str) -> tuple[Any, ...]:
        s = summaries[cand_id]
        # 平局优先 gap_aware，其次数值阈值更低者。
        tie_priority = 0 if cand_id == "gap_aware" else 1
        mode_rank = {"legacy": 4, "threshold_0.4": 1, "threshold_0.5": 2, "threshold_0.6": 3}.get(
            str(s.get("mode", "")), 5
        )
        return (
            int(s["decisive_missing_answered_count"]),
            -(float(s["retrieval_expected_accuracy"] or 0.0)),
            int(s["unanswerable_violation_count"]),
            int(s["answerable_label"]["no_rule_caused_false_refusal"]),
            -(float(s["partial_label"]["partial_rate"] or 0.0)),
            tie_priority,
            mode_rank,
            order.get(cand_id, 99),
        )

    ranked = sorted(summaries, key=key)
    selected = ranked[0]
    trace = [
        "选择顺序（预登记字典序）：decisive_missing_answered_count 升序 → "
        "retrieval_expected_accuracy 降序 → unanswerable_violation_count 升序 → "
        "answerable_rule_caused_false_refusal 升序 → partial_label_partial_rate 降序 → "
        "平局优先 gap_aware。"
    ]
    for cand_id in ranked:
        s = summaries[cand_id]
        trace.append(
            f"- `{cand_id}`: decisive_missing_answered={s['decisive_missing_answered_count']}, "
            f"retrieval_expected_accuracy={s['retrieval_expected_accuracy']}, "
            f"unanswerable_violation={s['unanswerable_violation_count']}, "
            f"rule_caused_false_refusal={s['answerable_label']['no_rule_caused_false_refusal']}, "
            f"partial_label_partial_rate={s['partial_label']['partial_rate']}"
        )
    trace.append(f"选中：`{selected}`")
    return selected, trace


def build_report_markdown(payload: Mapping[str, Any]) -> str:
    summaries: dict[str, Any] = payload.get("candidate_summaries") or {}
    selected = str(payload.get("selection", {}).get("selected", ""))
    per_item: list[dict[str, Any]] = payload.get("per_item") or []
    lines: list[str] = []
    lines.append("# 第五阶段三态证据门离线对照评测（phase5 dev）")
    lines.append("")
    lines.append(f"- 状态：`{payload.get('status', '')}`（离线确定性规则模拟，非真实模型评测）")
    lines.append(f"- 运行时间（UTC）：{payload.get('finished_at_utc', '')}；耗时 {payload.get('elapsed_seconds', '—')} 秒")
    lines.append(f"- 代码 commit：`{payload.get('code_commit', 'unknown')}`")
    lines.append(f"- 数据版本：`{payload.get('dataset_version', '')}`（{payload.get('dataset_path', '')}）；本次题目 {len(per_item)} 题")
    lines.append(f"- 检索：离线 `hash-embed-v1` hybrid（top_k={payload.get('top_k')} candidate_k={payload.get('candidate_k')} rrf_k={payload.get('rrf_k')}），逐事实判定为检索证据与 gold 证据的确定性对照（不调用 LLM）")
    lines.append("- 预登记：`eval/experiments/phase5_gate_search_space.json`（候选/指标/选择规则在运行前登记）")
    lines.append("")
    lines.append("## 1. 候选指标总表")
    lines.append("")
    lines.append("| 候选 | yes/partial/no | retrieval_expected 准确率 | 决定性缺失仍作答 | unans 违规 | answerable 规则误拒 | partial 标签恰当率 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for cand_id, s in summaries.items():
        gc = s.get("grade_counts") or {}
        mark = " **（选中）**" if cand_id == selected else ""
        lines.append(
            f"| `{cand_id}`{mark} | {gc.get('yes', 0)}/{gc.get('partial', 0)}/{gc.get('no', 0)} "
            f"| {s.get('retrieval_expected_accuracy')} | {s.get('decisive_missing_answered_count')} "
            f"| {s.get('unanswerable_violation_count')} | {s['answerable_label'].get('no_rule_caused_false_refusal')} "
            f"| {s['partial_label'].get('partial_rate')} |"
        )
    lines.append("")
    lines.append("说明：`retrieval_expected` 为按本次检索实际覆盖的理想 grade（gap_aware 于真值判定）；")
    lines.append("与标签期望不一致来自检索失败（维度见第 3 节）。`grounded_rate` 在离线模拟下恒 1.0（判定即真值），不作候选区分，见预登记说明。")
    lines.append("")
    lines.append("## 2. 选择过程（预登记字典序）")
    lines.append("")
    for entry in payload.get("selection", {}).get("trace", []):
        lines.append(entry if entry.startswith("-") else f"{entry}")
    lines.append("")
    lines.append("## 3. 检索失败与标签期望的差异（归因）")
    lines.append("")
    lines.append("以下题目的 `retrieval_expected` 与标签期望不同：检索条件已变，任何规则都不应为此背责，分开统计：")
    lines.append("")
    lines.append("| id | answerability | 标签期望 | retrieval_expected | coverage | 决定性事实已检索 |")
    lines.append("| --- | --- | --- | --- | ---: | --- |")
    for row in per_item:
        if row.get("retrieval_expected_grade") != row.get("label_expected_grade"):
            lines.append(
                f"| {row['id']} | {row['answerability']} | {row['label_expected_grade']} "
                f"| {row['retrieval_expected_grade']} | {row.get('coverage')} "
                f"| {'是' if row.get('decisive_retrieved_supported') else '否'} |"
            )
    lines.append("")
    lines.append("## 4. 关键失败例")
    lines.append("")
    gap_mode_id = "gap_aware"
    threshold_ids = [cid for cid in summaries if cid.startswith("threshold")]
    failures: list[str] = []
    for row in per_item:
        for cand_id in threshold_ids:
            grade = (row.get("candidate_grades") or {}).get(
                str(summaries[cand_id].get("mode", ""))
            )
            if grade in {"yes", "partial"} and not row.get("decisive_retrieved_supported"):
                failures.append(
                    f"- `{row['id']}`（{row['answerability']}，coverage={row.get('coverage')}）："
                    f"`{cand_id}` 给出 `{grade}`，但决定性事实未被检索证据支持"
                    f"（理想 grade=`{row.get('retrieval_expected_grade')}`）。"
                )
    if failures:
        lines.extend(failures)
    else:
        lines.append("- 无阈值候选在决定性事实未召回时给出作答（本次检索分布下）。")
    lines.append("")
    lines.append("逐题逐候选 grade、逐事实检索判定见同名 JSON 结果文件。")
    lines.append("真实 LLM 逐事实判定与端到端行为不在本离线模拟范围内；真实模型状态见 `eval/PHASE5_EVIDENCE_GATE.md`。")
    lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="第五阶段三态证据门离线对照评测（phase5 dev）")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--governed", default=DEFAULT_GOVERNED)
    parser.add_argument("--search-space", default=DEFAULT_SEARCH_SPACE)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--report", default=DEFAULT_REPORT)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    started = time.perf_counter()
    dataset_path = _resolve(args.dataset)
    governed_path = _resolve(args.governed)
    search_space = json.loads(_resolve(args.search_space).read_text(encoding="utf-8"))
    candidates: list[dict[str, Any]] = list(search_space.get("candidates") or [])
    if not candidates:
        print("预登记候选为空，拒绝评测。", file=sys.stderr)
        return 1

    dataset = load_governed_dataset(dataset_path)
    items = [normalize_governed_item(item) for item in dataset["questions"]]
    errors: list[str] = []
    errors.extend(validate_governed_questions(items, ROOT / "notes"))
    errors.extend(validate_necessary_facts(items, ROOT / "notes"))
    if errors:
        print("phase5 dev 题集校验失败，拒绝评测：\n" + "\n".join(errors), file=sys.stderr)
        return 1

    governed = load_governed_dataset(governed_path)["questions"]
    combined = list(governed) + items
    leakage = validate_split_leakage(combined)
    if leakage:
        print("与既有治理题集隔离校验失败，拒绝评测：\n" + "\n".join(leakage), file=sys.stderr)
        return 1

    modes = [str(c["mode"]) for c in candidates]
    per_item: list[dict[str, Any]] = []

    # Windows 下 Chroma 文件可能短暂占用，忽略清理错误（临时目录由系统回收）。
    with tempfile.TemporaryDirectory(
        prefix="phase5_gate_chroma_", ignore_cleanup_errors=True
    ) as tmp:
        settings = Settings.offline(
            notes_dir=ROOT / "notes", chroma_dir=Path(tmp) / "chroma"
        )
        embeddings = build_embeddings(settings)
        split_docs = load_and_split(settings)
        vector_store, _info = IndexManager(settings, embeddings).ensure_index(split_docs)
        try:
            bm25 = build_bm25(split_docs)
            retriever = build_retriever(
                "hybrid",
                vector_store=vector_store,
                split_docs=split_docs,
                bm25=bm25,
                candidate_k=settings.candidate_k,
                rrf_k=settings.rrf_k,
            )
            # warmup（不计入结果）
            if items:
                retriever.retrieve(str(items[0]["query"]), 1)

            for item in items:
                query = str(item["query"])
                docs = retriever.retrieve(query, settings.top_k)
                facts = item.get("necessary_facts") or []
                judgments: list[FactJudgment] = []
                fact_rows: list[dict[str, Any]] = []
                ranks = _retrieval_ranks(item, docs)
                for fact, rank in zip(facts, ranks):
                    supported = _fact_retrieved_supported(fact, docs)
                    judgments.append(
                        FactJudgment(
                            fact=str(fact.get("fact", "")),
                            verdict="supported" if supported else "missing",
                            raw_verdict="supported" if supported else "missing",
                            is_critical=bool(fact.get("is_critical")),
                            is_decisive=bool(fact.get("is_decisive")),
                            evidence_sources=[
                                str(e.get("file", "")) for e in (fact.get("evidence") or [])
                            ]
                            if supported
                            else [],
                            reason="offline retrieval-ground-truth simulation",
                        )
                    )
                    fact_rows.append(
                        {
                            "fact_id": str(fact.get("id", "")),
                            "fact": str(fact.get("fact", "")),
                            "is_critical": bool(fact.get("is_critical")),
                            "is_decisive": bool(fact.get("is_decisive")),
                            "ground_truth_support": str(fact.get("support", "")),
                            "retrieved_supported": supported,
                            "retrieval_rank": rank,
                        }
                    )
                decisive_rows = [r for r in fact_rows if r["is_decisive"]]
                decisive_supported = bool(decisive_rows) and all(
                    r["retrieved_supported"] for r in decisive_rows
                )
                retrieval_expected, coverage, _, _ = decide_grade(judgments, "gap_aware")
                candidate_grades: dict[str, str] = {}
                for mode in modes:
                    grade, _, _, _ = decide_grade(judgments, mode)
                    candidate_grades[mode] = grade
                per_item.append(
                    {
                        "id": str(item["id"]),
                        "answerability": str(item["answerability"]),
                        "query_type": str(item["query_type"]),
                        "query": query,
                        "label_expected_grade": LABEL_EXPECTED.get(
                            str(item["answerability"]), "no"
                        ),
                        "retrieval_expected_grade": retrieval_expected,
                        "coverage": coverage,
                        "decisive_retrieved_supported": decisive_supported,
                        "retrieved_count": len(docs),
                        "retrieved_sources": [
                            str(d.metadata.get("source", "")) for d in docs
                        ],
                        "facts": fact_rows,
                        "candidate_grades": candidate_grades,
                    }
                )
        finally:
            close_vector_store(vector_store)

    summaries = evaluate_candidates(per_item, candidates)
    selected, trace = select_candidate(summaries, candidates)
    payload: dict[str, Any] = {
        "schema_version": "llm-compass-phase5-gate-offline-v1",
        "status": "completed",
        "kind": "offline_rule_simulation_retrieval_ground_truth",
        "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "code_commit": _git_commit(),
        "dataset_path": args.dataset,
        "dataset_version": dataset.get("dataset_version", ""),
        "search_space": args.search_space,
        "retrieval": {
            "backend": "offline",
            "embedding_model": "hash-embed-v1",
            "mode": "hybrid",
            "top_k": 3,
            "candidate_k": 20,
            "rrf_k": 60,
        },
        "top_k": 3,
        "candidate_k": 20,
        "rrf_k": 60,
        "candidate_summaries": summaries,
        "selection": {"selected": selected, "trace": trace},
        "per_item": per_item,
        "boundaries": search_space.get("offline_simulation", {}).get("limitations", []),
    }

    out_path = _resolve(args.out)
    report_path = _resolve(args.report)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_report_markdown(payload), encoding="utf-8")
    if not args.quiet:
        print(
            json.dumps(
                {
                    "status": payload["status"],
                    "selected": selected,
                    "candidates": {
                        cid: {
                            "retrieval_expected_accuracy": s["retrieval_expected_accuracy"],
                            "decisive_missing_answered_count": s[
                                "decisive_missing_answered_count"
                            ],
                        }
                        for cid, s in summaries.items()
                    },
                    "out": str(out_path),
                    "report": str(report_path),
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
