"""第七阶段真实评测（显式门控，顺序执行，预算硬上限，见 PHASE7_GATE_PLAN.md §4）。

两种运行模式（互斥，状态分文件落盘、预算跨文件累计）：

- ``--smoke``：连通探针 + dev 集 5 题冒烟（t03/t05/t06/t09/t11）完整 ask
  （当选候选 ``necessity_v1``）+ 同 5 题旧 prompt grade-only 对照。
  输出 ``eval/results/phase7_dev_smoke.json``。
- ``--acceptance``：策略冻结后对 acceptance 集 12 题只运行一次完整评测；
  同次保存的逐事实判定离线重放旧 ``gap_aware`` 规则作同题对照
  （counterfactual，非独立运行，报告中如实标注）。
  输出 ``eval/results/phase7_real_eval.json``（含两阶段预算合计）。

预算硬上限（两阶段合计）：原始尝试 ≤ 120、已知生成+judge token 合计
≤ 120,000；每题开始前按保守投影检查，越限即停并如实报告未执行分母。
temperature 0、顺序执行；密钥只从环境变量读取，不打印、不写结果文件。
离线管道验证：``--fake-provider-url``（假 provider，无真实花费、无质量含意）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings, base_url_source_type  # noqa: E402
from llm_compass.evaluation import percentile  # noqa: E402
from llm_compass.evidence_gate import (  # noqa: E402
    FactJudgment,
    assess_evidence,
    build_grade_prompt,
    decide_grade,
)
from llm_compass.real_eval import (  # noqa: E402
    DEFAULT_CHAT_MODEL,
    DEFAULT_DASHSCOPE_BASE_URL,
    DEFAULT_JUDGE_MODEL,
    FIXED_MAX_TOKENS,
    FIXED_SEED,
    FIXED_TEMPERATURE,
    build_judge_model,
    describe_provider_config,
    probe_chat_model,
    run_real_evaluation,
    summarize_real_rows,
)
from llm_compass.service import RAGService  # noqa: E402

SCHEMA_VERSION = "llm-compass-phase7-real-eval-v1"
DEV_DATASET = ROOT / "eval" / "questions_phase7_dev.json"
ACC_DATASET = ROOT / "eval" / "questions_phase7_acceptance.json"
SMOKE_OUT = ROOT / "eval" / "results" / "phase7_dev_smoke.json"
ACC_OUT = ROOT / "eval" / "results" / "phase7_real_eval.json"
SMOKE_IDS = ("t03", "t05", "t06", "t09", "t11")
MAX_ATTEMPTS = 120
MAX_TOKENS = 120000
# 保守投影（单次同步题含 judge 最坏 7 attempts / 7,000 tokens）。
PROJ_SYNC_ATTEMPTS = 7
PROJ_SYNC_TOKENS = 7000
PROJ_GRADE_ATTEMPTS = 2
PROJ_GRADE_TOKENS = 3000
PROJ_PROBE_ATTEMPTS = 2
PROJ_PROBE_TOKENS = 2000


class BudgetLedger:
    def __init__(self, max_attempts: int, max_tokens: int) -> None:
        self.max_attempts = max_attempts
        self.max_tokens = max_tokens
        self.attempts = 0
        self.known_tokens = 0
        self.unknown_usage_calls = 0
        self.exhausted = False
        self.stop_reason: str | None = None

    def seed(self, attempts: int, known_tokens: int, unknown: int) -> None:
        self.attempts += attempts
        self.known_tokens += known_tokens
        self.unknown_usage_calls += unknown

    def can_start(self, projected_attempts: int, projected_tokens: int, label: str) -> bool:
        if self.exhausted:
            return False
        if self.attempts + projected_attempts > self.max_attempts or (
            self.known_tokens + projected_tokens > self.max_tokens
        ):
            self.exhausted = True
            self.stop_reason = (
                f"投影越限（attempts={self.attempts}+{projected_attempts}/{self.max_attempts}，"
                f"known_tokens={self.known_tokens}+{projected_tokens}/{self.max_tokens}），在 {label} 前停止"
            )
            return False
        return True

    def account(
        self,
        *,
        attempts: int,
        total_tokens: int | None,
        unknown_usage_calls: int,
    ) -> None:
        self.attempts += attempts
        if total_tokens is None:
            self.unknown_usage_calls += max(unknown_usage_calls, 1)
        else:
            self.known_tokens += total_tokens
            self.unknown_usage_calls += unknown_usage_calls
        if self.attempts >= self.max_attempts or self.known_tokens >= self.max_tokens:
            self.exhausted = True
            self.stop_reason = (
                f"达到硬上限（attempts={self.attempts}/{self.max_attempts}，"
                f"known_tokens={self.known_tokens}/{self.max_tokens}）"
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_raw_attempts": self.max_attempts,
            "max_known_tokens": self.max_tokens,
            "attempts_used": self.attempts,
            "known_tokens_used": self.known_tokens,
            "unknown_usage_calls": self.unknown_usage_calls,
            "exhausted": self.exhausted,
            "stop_reason": self.stop_reason,
        }


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT, capture_output=True, text=True, timeout=10, check=False,
        )
        return out.stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _load_questions(path: Path) -> list[dict[str, Any]]:
    return [dict(q) for q in json.loads(path.read_text(encoding="utf-8"))["questions"]]


def _stratified_order(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(str(item.get("answerability", "")), []).append(dict(item))
    order: list[dict[str, Any]] = []
    while any(groups.values()):
        for key in ("answerable", "partial", "unanswerable"):
            if groups.get(key):
                order.append(groups[key].pop(0))
        for key in list(groups):
            if key not in {"answerable", "partial", "unanswerable"} and groups[key]:
                order.append(groups[key].pop(0))
    return order


def _latency_stats(rows: list[dict[str, Any]], field: str) -> dict[str, Any]:
    values = [
        float(r["latency_ms"][field])
        for r in rows
        if isinstance(r.get("latency_ms"), dict) and r["latency_ms"].get(field) is not None
    ]
    if not values:
        return {"count": 0, "mean_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "count": len(values),
        "mean_ms": round(sum(values) / len(values), 3),
        "p95_ms": round(float(percentile(values, 95)), 3),
        "max_ms": round(max(values), 3),
    }


def build_settings(args: argparse.Namespace, gate_mode: str) -> Settings:
    if args.fake_provider_url:
        os.environ["DASHSCOPE_API_KEY"] = "fake-dry-run-key"
        os.environ["DASHSCOPE_BASE_URL"] = args.fake_provider_url.rstrip("/")
        os.environ["CHAT_MODEL"] = "fake-chat"
        os.environ["EMBEDDING_BACKEND"] = "offline"
        settings = Settings.from_env(require_chat=True)
        return replace(
            settings,
            embedding_backend="offline",
            embedding_model="hash-embed-v1",
            evidence_gate_mode=gate_mode,
            llm_temperature=FIXED_TEMPERATURE,
            llm_max_tokens=FIXED_MAX_TOKENS,
            llm_seed=FIXED_SEED,
        )
    if not any(os.environ.get(n, "").strip() for n in ("DASHSCOPE_BASE_URL", "OPENAI_BASE_URL", "LLM_BASE_URL")):
        os.environ["DASHSCOPE_BASE_URL"] = DEFAULT_DASHSCOPE_BASE_URL
    if not any(os.environ.get(n, "").strip() for n in ("CHAT_MODEL", "LLM_MODEL")):
        os.environ["CHAT_MODEL"] = DEFAULT_CHAT_MODEL
    os.environ["EMBEDDING_BACKEND"] = args.embedding_backend
    settings = Settings.from_env(require_chat=True)
    return replace(
        settings,
        chat_model=DEFAULT_CHAT_MODEL,
        evidence_gate_mode=gate_mode,
        llm_temperature=FIXED_TEMPERATURE,
        llm_max_tokens=FIXED_MAX_TOKENS,
        llm_seed=FIXED_SEED,
    )


def _expected_grade(answerability: str) -> str:
    return {"answerable": "yes", "partial": "partial", "unanswerable": "no"}[answerability]


def _snapshot_diff(before: dict[str, int], after: dict[str, int]) -> dict[str, Any]:
    attempts = int(after.get("attempts", 0) - before.get("attempts", 0))
    tokens = int(after.get("total_tokens", 0) - before.get("total_tokens", 0))
    unknown = int(after.get("unknown_usage_calls", 0) - before.get("unknown_usage_calls", 0))
    return {"attempts": attempts, "total_tokens": tokens if unknown == 0 else None,
            "unknown_usage_calls": unknown}


def _old_gate_replay(row: dict[str, Any]) -> dict[str, Any] | None:
    """同题离线对照：保存的逐事实判定按旧 gap_aware 规则重放（counterfactual）。"""

    gate = row.get("evidence_gate") or {}
    facts_raw = gate.get("fact_judgments") or []
    if not facts_raw:
        return None
    facts = [
        FactJudgment(
            fact=str(f.get("fact", "")),
            verdict=str(f.get("verdict", "missing")),
            raw_verdict=str(f.get("raw_verdict", f.get("verdict", "missing"))),
            is_critical=bool(f.get("is_critical", True)),
            is_decisive=bool(f.get("is_decisive", False)),
            evidence_sources=[str(s) for s in (f.get("evidence_sources") or [])],
            necessity=str(f.get("necessity") or "supporting"),
        )
        for f in facts_raw
    ]
    grade, coverage, decisive_supported, _conflict = decide_grade(facts, "gap_aware")
    return {
        "old_gate_mode": "gap_aware",
        "old_grade_counterfactual": grade,
        "old_coverage_counterfactual": coverage,
        "old_decisive_supported_counterfactual": decisive_supported,
        "note": "同一批逐事实判定（v2 prompt 产出）按旧规则离线重放，非独立运行",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="第七阶段真实评测（预算硬上限 120 attempts / 120,000 known tokens）"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--smoke", action="store_true", help="dev 冒烟（探针+5题+旧prompt对照）")
    group.add_argument("--acceptance", action="store_true", help="acceptance 集一次性运行")
    parser.add_argument("--gate-mode", default="necessity_v1")
    parser.add_argument("--embedding-backend", default="semantic", choices=["semantic", "provider", "offline"])
    parser.add_argument("--fake-provider-url", default="")
    parser.add_argument("--allow-continue-on-failed-smoke", action="store_true",
                        help="acceptance 前置检查失败时仍运行（必须人工确认并记录理由）")
    args = parser.parse_args(argv)

    mode_name = "smoke" if args.smoke else "acceptance"
    output_path = SMOKE_OUT if args.smoke else ACC_OUT
    ledger = BudgetLedger(MAX_ATTEMPTS, MAX_TOKENS)
    prior_budget: dict[str, Any] = {}
    if not args.smoke and not args.fake_provider_url and SMOKE_OUT.exists():
        prior = json.loads(SMOKE_OUT.read_text(encoding="utf-8"))
        prior_budget = prior.get("budget") or {}
        ledger.seed(
            int(prior_budget.get("attempts_used", 0) or 0),
            int(prior_budget.get("known_tokens_used", 0) or 0),
            int(prior_budget.get("unknown_usage_calls", 0) or 0),
        )

    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "running",
        "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit_at_start": _git_commit(),
        "mode": "fake_provider_dry_run" if args.fake_provider_url else "real",
        "run_kind": mode_name,
        "gate_mode": args.gate_mode,
        "budget_seeded_from_smoke": prior_budget or None,
        "budget": ledger.as_dict(),
        "sets": {},
        "probe": None,
        "grade_only_old_prompt": [],
    }
    if not args.smoke and not args.fake_provider_url:
        smoke_state = (
            json.loads(SMOKE_OUT.read_text(encoding="utf-8")) if SMOKE_OUT.exists() else {}
        )
        smoke_passed = bool((smoke_state.get("smoke_verdict") or {}).get("passed"))
        state["smoke_gate"] = {
            "smoke_file_present": SMOKE_OUT.exists(),
            "smoke_passed": smoke_passed,
            "continued_despite_failed_smoke": bool(
                not smoke_passed and args.allow_continue_on_failed_smoke
            ),
        }
        if not smoke_passed and not args.allow_continue_on_failed_smoke:
            state["status"] = "blocked_smoke_not_passed"
            output_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print("blocked: dev smoke 未通过（见 PHASE7_GATE_PLAN.md §4），acceptance 不运行。", file=sys.stderr)
            return 2

    def save() -> None:
        state["budget"] = ledger.as_dict()
        state["finished_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(output_path)

    settings = build_settings(args, args.gate_mode)
    state["provider"] = describe_provider_config(
        settings,
        judge_model=DEFAULT_JUDGE_MODEL,
        api_key_source=(
            "fake_dry_run" if args.fake_provider_url
            else ("process_environment" if os.environ.get("DASHSCOPE_API_KEY") else "unknown")
        ),
    )
    state["provider"]["base_url_source_type"] = base_url_source_type(settings.base_url)

    with tempfile.TemporaryDirectory(prefix="llm-compass-phase7-eval-", ignore_cleanup_errors=True) as tmp_dir:
        eval_settings = replace(settings, chroma_dir=Path(tmp_dir) / "chroma")
        try:
            service = RAGService.create(eval_settings)
        except Exception as exc:  # noqa: BLE001
            state["status"] = "startup_failed"
            state["startup_error"] = f"{type(exc).__name__}: {exc}"[:500]
            save()
            print(f"startup failed: {state['startup_error']}", file=sys.stderr)
            return 1
        try:
            # 1) 探针（仅 smoke 阶段）
            if args.smoke and ledger.can_start(PROJ_PROBE_ATTEMPTS, PROJ_PROBE_TOKENS, "连通探针"):
                probe_result = probe_chat_model(service.llm)
                usage = probe_result.get("usage") or {}
                ledger.account(
                    attempts=int(probe_result.get("attempts", 1) or 1),
                    total_tokens=int(usage.get("total_tokens", 0)) if usage else None,
                    unknown_usage_calls=0 if usage else 1,
                )
                state["probe"] = probe_result
                save()
                if probe_result is not None and not probe_result.get("ok"):
                    state["status"] = "probe_failed"
                    save()
                    print(f"probe failed: {probe_result.get('error_code')}", file=sys.stderr)
                    return 1

            judge_llm = build_judge_model(eval_settings, DEFAULT_JUDGE_MODEL)

            def run_set(set_name: str, planned_items: list[dict[str, Any]], dataset_version: str) -> list[dict[str, Any]]:
                rows: list[dict[str, Any]] = []
                executed_ids: list[str] = []
                for item in _stratified_order(planned_items):
                    qid = str(item.get("id", ""))
                    if not ledger.can_start(PROJ_SYNC_ATTEMPTS, PROJ_SYNC_TOKENS, f"{set_name}/{qid}"):
                        break
                    result = run_real_evaluation(
                        service, [item], judge_llm=judge_llm, judge_model=DEFAULT_JUDGE_MODEL
                    )
                    row = result["rows"][0]
                    row["old_gate_counterfactual"] = _old_gate_replay(row)
                    rows.append(row)
                    executed_ids.append(qid)
                    chat_u = (row.get("token_usage") or {}).get("chat") or {}
                    judge_u = (row.get("token_usage") or {}).get("judge") or {}
                    known = int(chat_u.get("total_tokens", 0) or 0) + int(judge_u.get("total_tokens", 0) or 0)
                    unknown = int(chat_u.get("unknown_usage_calls", 0) or 0) + int(
                        judge_u.get("unknown_usage_calls", 0) or 0
                    )
                    ledger.account(
                        attempts=int(chat_u.get("attempts", 0) or 0) + int(judge_u.get("attempts", 0) or 0),
                        total_tokens=known if unknown == 0 else None,
                        unknown_usage_calls=unknown,
                    )
                    state["sets"][set_name] = {
                        "dataset_version": dataset_version,
                        "denominators": {
                            "planned_ids": [str(i.get("id", "")) for i in planned_items],
                            "executed_ids": list(executed_ids),
                            "unexecuted_ids": [
                                str(i.get("id", "")) for i in planned_items
                                if str(i.get("id", "")) not in set(executed_ids)
                            ],
                        },
                        "summary": summarize_real_rows(rows),
                        "latency_ms": {
                            "ask": _latency_stats(rows, "ask"),
                            "retrieve": _latency_stats(rows, "retrieve"),
                            "judge": _latency_stats(rows, "judge"),
                            "total_row": _latency_stats(rows, "total"),
                        },
                        "rows": rows,
                    }
                    save()
                return rows

            if args.smoke:
                dev_items = _load_questions(DEV_DATASET)
                by_id = {str(i["id"]): i for i in dev_items}
                planned = [by_id[qid] for qid in SMOKE_IDS]
                rows = run_set("phase7_dev_smoke", planned, "phase7-dev-v1 (smoke subset)")
                # 旧 prompt + 旧规则 grade-only 对照（同题同证据，仅 prompt/规则不同）。
                snapshot = getattr(service.llm, "usage_snapshot", None)
                for item in planned:
                    qid = str(item["id"])
                    if qid not in {str(r.get("id")) for r in rows}:
                        continue
                    if not ledger.can_start(PROJ_GRADE_ATTEMPTS, PROJ_GRADE_TOKENS, f"grade-only/{qid}"):
                        break
                    docs = service.retrieve(str(item["query"]))
                    blocks = [
                        {
                            "source": str(d.metadata.get("source", "")),
                            "content": str(d.page_content),
                        }
                        for d in docs
                    ]
                    prompt = build_grade_prompt(str(item["query"]), blocks, style="legacy")
                    before = snapshot() if callable(snapshot) else {}
                    raw = service._invoke_llm(prompt)  # noqa: SLF001 - 评测脚本内的同进程调用
                    after = snapshot() if callable(snapshot) else {}
                    diff = _snapshot_diff(before, after) if callable(snapshot) else {
                        "attempts": 1, "total_tokens": None, "unknown_usage_calls": 1,
                    }
                    ledger.account(
                        attempts=int(diff["attempts"]),
                        total_tokens=diff["total_tokens"],
                        unknown_usage_calls=int(diff["unknown_usage_calls"]),
                    )
                    sources = [str(d.metadata.get("source", "")) for d in docs]
                    assessment = assess_evidence(raw, retrieved_sources=sources, mode="gap_aware")
                    payload = assessment.to_dict()
                    state["grade_only_old_prompt"].append(
                        {
                            "id": qid,
                            "expected_grade": _expected_grade(str(item["answerability"])),
                            "old_prompt_grade": assessment.grade,
                            "assessment": payload,
                            "usage_diff": diff,
                        }
                    )
                    save()
                # 冒烟通过条件（计划 §4）：5 题档位符合期望、产出 necessity。
                checks: list[dict[str, Any]] = []
                rows_by_id = {str(r.get("id")): r for r in rows}
                necessity_produced = True
                for item in planned:
                    qid = str(item["id"])
                    row = rows_by_id.get(qid)
                    got = row.get("grade") if row else None
                    counts = ((row or {}).get("evidence_gate") or {}).get("necessity_counts") or {}
                    has_necessity = any(int(v) for v in counts.values()) if counts else False
                    necessity_produced = necessity_produced and has_necessity
                    checks.append(
                        {
                            "id": qid,
                            "answerability": item["answerability"],
                            "expected_grade": _expected_grade(str(item["answerability"])),
                            "got_grade": got,
                            "match": got == _expected_grade(str(item["answerability"])),
                            "necessity_counts": counts,
                        }
                    )
                state["smoke_verdict"] = {
                    "checks": checks,
                    "all_grades_match": all(c["match"] for c in checks) and len(checks) == len(planned),
                    "necessity_produced": necessity_produced,
                    "passed": bool(
                        all(c["match"] for c in checks)
                        and len(checks) == len(planned)
                        and necessity_produced
                    ),
                }
                save()
            else:
                acc_items = _load_questions(ACC_DATASET)
                run_set("phase7_acceptance", acc_items, "phase7-acceptance-v1")
        finally:
            service.close()
            from llm_compass.indexing import close_vector_store

            close_vector_store(service.vector_store)

    state["status"] = "budget_exhausted_partial" if ledger.exhausted else "completed"
    save()
    print(
        json.dumps(
            {
                "status": state["status"],
                "run_kind": mode_name,
                "budget": ledger.as_dict(),
                "sets": {
                    name: info.get("denominators", {}).get("executed_ids")
                    for name, info in state["sets"].items()
                },
                "smoke_passed": (state.get("smoke_verdict") or {}).get("passed"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
