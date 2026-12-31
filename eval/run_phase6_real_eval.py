"""第六阶段真实评测（显式门控，顺序执行，预算硬上限）。

执行顺序（预算不足时按此优先级停止，剩余项如实报告未完成）：
1. 连通探针（qwen-plus，1 次极小调用）；
2. ``phase6-dev-v1`` 新独立集（18 题，machine_reviewed，非人工验收）
   同步端到端评测 + qwen-max 固定 rubric judge；
3. 流式冒烟（同一服务 ``ask_stream`` 跑 s01/s08/s13 三题，记录
   first_token/阶段耗时/token 事件模式）；
4. ``phase5-dev`` 回归观察子集（select_smoke_subset，仅作旧数据回归
   观察，与新集独立结果严格分开报告）。

预算硬上限：整场真实运行原始 API 尝试 ≤ 160、已知生成+judge 返回
token 合计 ≤ 220000。每题开始前按保守投影（同步+judge 最坏
10 attempts / 18000 tokens，流式 6 / 9000，探针 2 / 2000）检查守卫：
投影会越上限即停止剩余付费调用并在结果中列明未执行题，不重试耗尽
预算。attempts 以各 ResilientChatModel 的 usage_snapshot diff 为准
（SDK 内层重试固定为 0）；无 usage 的调用记 unknown，不编造 token。

离线管道验证（不消耗真实 API）：
    python eval/run_phase6_real_eval.py --fake-provider-url http://127.0.0.1:PORT/v1
真实运行：
    python eval/run_phase6_real_eval.py
密钥只从环境变量读取（DASHSCOPE_API_KEY 等），不打印、不写结果文件。
temperature 固定 0、max_tokens 1024、seed 42（与第四阶段固定口径一致）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings, base_url_source_type  # noqa: E402
from llm_compass.evaluation import percentile  # noqa: E402
from llm_compass.providers import build_chat_model  # noqa: E402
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
    select_smoke_subset,
    summarize_real_rows,
)
from llm_compass.service import RAGService  # noqa: E402

SCHEMA_VERSION = "llm-compass-phase6-real-eval-v1"
PHASE6_DATASET = ROOT / "eval" / "questions_phase6_dev.json"
PHASE5_DATASET = ROOT / "eval" / "questions_phase5_dev.json"
STREAM_SMOKE_IDS = ("s01", "s08", "s13")

# 保守投影（最坏情况）：同步题 = 至多 4 次生成调用（含一次 partial 修复）
# ×(1 重试+1) + judge ×(1+1) = 10 attempts；token 按经验上限预留。
PROJ_SYNC_ATTEMPTS = 10
PROJ_SYNC_TOKENS = 18000
PROJ_STREAM_ATTEMPTS = 6
PROJ_STREAM_TOKENS = 9000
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

    def can_start(self, projected_attempts: int, projected_tokens: int, label: str) -> bool:
        if self.exhausted:
            return False
        if self.attempts >= self.max_attempts or self.known_tokens >= self.max_tokens:
            self.exhausted = True
            self.stop_reason = (
                f"达到硬上限（attempts={self.attempts}/{self.max_attempts}，"
                f"known_tokens={self.known_tokens}/{self.max_tokens}），在 {label} 前停止"
            )
            return False
        if self.attempts + projected_attempts > self.max_attempts:
            self.exhausted = True
            self.stop_reason = (
                f"预算守卫：{label} 保守投影 {projected_attempts} attempts "
                f"会越过上限 {self.max_attempts}（已用 {self.attempts}），停止剩余付费调用"
            )
            return False
        if self.known_tokens + projected_tokens > self.max_tokens:
            self.exhausted = True
            self.stop_reason = (
                f"预算守卫：{label} 保守投影 {projected_tokens} tokens "
                f"会越过上限 {self.max_tokens}（已用 {self.known_tokens}），停止剩余付费调用"
            )
            return False
        return True

    def account(self, *, attempts: int, total_tokens: int | None, unknown_usage_calls: int = 0) -> None:
        self.attempts += int(attempts or 0)
        if total_tokens is None:
            self.unknown_usage_calls += int(unknown_usage_calls or 0)
        else:
            self.known_tokens += int(total_tokens)
            self.unknown_usage_calls += int(unknown_usage_calls or 0)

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
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True,
            text=True, timeout=10, env=env,
        )
        return (result.stdout or "").strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _stratified_order(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按 answerability 轮转执行，保证预算中途停止时分母仍分层可报。"""

    groups: dict[str, list[dict[str, Any]]] = {"answerable": [], "partial": [], "unanswerable": []}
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


def _denominators(planned: Sequence[Mapping[str, Any]], executed_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    planned_counts = Counter(str(i.get("answerability", "")) for i in planned)
    executed_counts = Counter(str(r.get("answerability", "")) for r in executed_rows)
    return {
        "planned_by_answerability": dict(planned_counts),
        "executed_by_answerability": dict(executed_counts),
        "planned_total": len(planned),
        "executed_total": len(executed_rows),
    }


def _latency_stats(rows: Sequence[Mapping[str, Any]], field: str) -> dict[str, Any]:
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


def _load_questions(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [dict(q) for q in payload["questions"]]


def build_settings(args: argparse.Namespace) -> Settings:
    if args.fake_provider_url:
        os.environ["DASHSCOPE_API_KEY"] = "fake-dry-run-key"
        os.environ["DASHSCOPE_BASE_URL"] = args.fake_provider_url.rstrip("/")
        os.environ["CHAT_MODEL"] = "fake-chat"
        os.environ["EMBEDDING_BACKEND"] = "offline"
        settings = Settings.from_env(require_chat=True)
        from dataclasses import replace

        return replace(
            settings,
            embedding_backend="offline",
            embedding_model="hash-embed-v1",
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
    from dataclasses import replace

    return replace(
        settings,
        chat_model=DEFAULT_CHAT_MODEL,
        llm_temperature=FIXED_TEMPERATURE,
        llm_max_tokens=FIXED_MAX_TOKENS,
        llm_seed=FIXED_SEED,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="第六阶段真实评测（预算硬上限 160 attempts / 220k known tokens）")
    parser.add_argument("--output", default="eval/results/phase6_real_eval.json")
    parser.add_argument("--budget-attempts", type=int, default=160)
    parser.add_argument("--budget-tokens", type=int, default=220000)
    parser.add_argument("--embedding-backend", default="semantic", choices=["semantic", "provider", "offline"])
    parser.add_argument("--fake-provider-url", default="")
    parser.add_argument("--probe-only", action="store_true")
    parser.add_argument("--skip-phase5-regression", action="store_true")
    parser.add_argument("--stream-smoke-count", type=int, default=3)
    args = parser.parse_args(argv)

    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = ROOT / output_path
    ledger = BudgetLedger(args.budget_attempts, args.budget_tokens)
    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "running",
        "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit_at_start": _git_commit(),
        "mode": "fake_provider_dry_run" if args.fake_provider_url else "real",
        "budget": ledger.as_dict(),
        "sets": {},
        "streaming_smoke": {"planned_ids": [], "executed": []},
    }

    def save() -> None:
        state["budget"] = ledger.as_dict()
        state["finished_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(output_path)

    settings = build_settings(args)
    state["provider"] = describe_provider_config(
        settings,
        judge_model=DEFAULT_JUDGE_MODEL,
        api_key_source=(
            "fake_dry_run" if args.fake_provider_url
            else ("process_environment" if os.environ.get("DASHSCOPE_API_KEY") else "unknown")
        ),
    )
    state["provider"]["base_url_source_type"] = base_url_source_type(settings.base_url)

    with tempfile.TemporaryDirectory(
        prefix="llm-compass-phase6-eval-", ignore_cleanup_errors=True
    ) as tmp_dir:
        from dataclasses import replace

        eval_settings = replace(settings, chroma_dir=Path(tmp_dir) / "chroma")
        try:
            service = RAGService.create(eval_settings)
        except Exception as exc:  # noqa: BLE001 - 启动失败如实落盘（常见：语义依赖缺失）
            state["status"] = "startup_failed"
            state["startup_error"] = f"{type(exc).__name__}: {exc}"[:500]
            save()
            print(f"startup failed: {state['startup_error']}", file=sys.stderr)
            return 1
        try:
            # 1) 探针
            probe_result: dict[str, Any] | None = None
            if ledger.can_start(PROJ_PROBE_ATTEMPTS, PROJ_PROBE_TOKENS, "连通探针"):
                probe_result = probe_chat_model(service.llm)
                usage = probe_result.get("usage") or {}
                ledger.account(
                    attempts=int(probe_result.get("attempts", 1) or 1),
                    total_tokens=(int(usage.get("total_tokens", 0)) if usage else None),
                    unknown_usage_calls=0 if usage else 1,
                )
                save()
            state["probe"] = probe_result
            if probe_result is not None and not probe_result.get("ok"):
                state["status"] = "probe_failed"
                save()
                print(f"probe failed: {probe_result.get('error_code')}", file=sys.stderr)
                return 1
            if args.probe_only:
                state["status"] = "probe_only_completed"
                save()
                print(json.dumps({"probe": probe_result, "budget": ledger.as_dict()}, ensure_ascii=False))
                return 0

            judge_llm = build_judge_model(eval_settings, DEFAULT_JUDGE_MODEL)

            def run_set(name: str, planned_items: list[dict[str, Any]], dataset_version: str) -> list[dict[str, Any]]:
                rows: list[dict[str, Any]] = []
                executed_ids: list[str] = []
                ordered = _stratified_order(planned_items)
                for item in ordered:
                    qid = str(item.get("id", ""))
                    if not ledger.can_start(PROJ_SYNC_ATTEMPTS, PROJ_SYNC_TOKENS, f"{name}/{qid}"):
                        break
                    result = run_real_evaluation(
                        service, [item], judge_llm=judge_llm, judge_model=DEFAULT_JUDGE_MODEL
                    )
                    row = result["rows"][0]
                    rows.append(row)
                    executed_ids.append(qid)
                    chat_u = (row.get("token_usage") or {}).get("chat") or {}
                    judge_u = (row.get("token_usage") or {}).get("judge") or {}
                    known = int(chat_u.get("total_tokens", 0) or 0) + int(judge_u.get("total_tokens", 0) or 0)
                    has_unknown = (
                        int(chat_u.get("unknown_usage_calls", 0) or 0)
                        + int(judge_u.get("unknown_usage_calls", 0) or 0)
                    )
                    ledger.account(
                        attempts=int(chat_u.get("attempts", 0) or 0) + int(judge_u.get("attempts", 0) or 0),
                        total_tokens=known if has_unknown == 0 else known,
                        unknown_usage_calls=has_unknown,
                    )
                    state["sets"][name] = {
                        "dataset_version": dataset_version,
                        "label": (
                            "phase6-dev-v1 新独立集（machine_reviewed，非人工验收）"
                            if name == "phase6_dev"
                            else "phase5-dev 旧数据回归观察（非新独立结果）"
                        ),
                        "denominators": _denominators(planned_items, rows),
                        "planned_ids": [str(i.get("id", "")) for i in planned_items],
                        "executed_ids": list(executed_ids),
                        "unexecuted_ids": [
                            str(i.get("id", "")) for i in planned_items
                            if str(i.get("id", "")) not in set(executed_ids)
                        ],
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

            # 2) phase6 新集
            phase6_items = _load_questions(PHASE6_DATASET)
            phase6_rows = run_set("phase6_dev", phase6_items, "phase6-dev-v1")
            sync_by_id = {str(r.get("id", "")): r for r in phase6_rows}

            # 3) 流式冒烟（同服务 ask_stream）
            smoke_ids = [qid for qid in STREAM_SMOKE_IDS[: max(args.stream_smoke_count, 0)]]
            state["streaming_smoke"]["planned_ids"] = smoke_ids
            by_id = {str(i.get("id", "")): i for i in phase6_items}
            for qid in smoke_ids:
                if not ledger.can_start(PROJ_STREAM_ATTEMPTS, PROJ_STREAM_TOKENS, f"stream-smoke/{qid}"):
                    break
                item = by_id[qid]
                events = list(service.ask_stream(str(item.get("query", ""))))
                final_event = next((e for e in reversed(events) if e.get("event") == "final"), None)
                error_event = next((e for e in reversed(events) if e.get("event") == "error"), None)
                tokens = [e for e in events if e.get("event") == "token"]
                concat = "".join(str(t.get("text", "")) for t in tokens)
                final_result = (final_event or {}).get("result") or {}
                usage = (final_event or {}).get("usage") or {}
                ledger.account(
                    attempts=int((final_event or {}).get("llm_attempts") or 0),
                    total_tokens=(int(usage.get("total_tokens", 0)) if usage else None),
                    unknown_usage_calls=0 if usage else 1,
                )
                sync_row = sync_by_id.get(qid) or {}
                state["streaming_smoke"]["executed"].append({
                    "id": qid,
                    "event_counts": dict(Counter(str(e.get("event", "")) for e in events)),
                    "token_modes": sorted({str(t.get("stream_mode", "")) for t in tokens}),
                    "token_count": len(tokens),
                    "concat_equals_final_answer": bool(
                        final_result.get("answer") is not None and concat == final_result.get("answer")
                    ),
                    "timing": (final_event or {}).get("timing") or (error_event or {}).get("timing"),
                    "usage": usage or None,
                    "llm_attempts": (final_event or {}).get("llm_attempts"),
                    "stream_mode": (final_event or {}).get("stream_mode"),
                    "final_outcome": final_result.get("outcome"),
                    "final_code": final_result.get("code"),
                    "sync_behavior_same_question": sync_row.get("behavior"),
                    "sync_outcome_same_question": sync_row.get("outcome"),
                    "error": (error_event or {}).get("error"),
                })
                save()

            # 4) phase5 回归观察子集（预算允许时）
            if not args.skip_phase5_regression:
                phase5_items = select_smoke_subset(_load_questions(PHASE5_DATASET))
                run_set("phase5_regression", phase5_items, "phase5-dev-v1 (smoke subset)")
        finally:
            service.close()
            from llm_compass.indexing import close_vector_store

            close_vector_store(service.vector_store)

    state["status"] = "budget_exhausted_partial" if ledger.exhausted else "completed"
    save()
    print(json.dumps({
        "status": state["status"],
        "budget": ledger.as_dict(),
        "phase6_executed": state["sets"].get("phase6_dev", {}).get("executed_ids"),
        "stream_executed": [e["id"] for e in state["streaming_smoke"]["executed"]],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
