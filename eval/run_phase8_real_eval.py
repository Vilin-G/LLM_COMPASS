"""第八阶段真实评测（显式门控，顺序执行，总预算硬上限，见 PHASE8_GATE_PLAN.md §9）。

四阶段（状态分文件落盘、预算跨文件累计、逐题落盘可续跑已完成题）：
- ``--probe``：连通探针 1 次（qwen-plus）。输出 phase8_probe.json。
- ``--calibration [--smoke6]``：54 对校准逐对运行（--smoke6 只跑预登记 6 对子集）。
  输出 phase8_calibration.json（含逐对 raw、S1/S2 配对计分与门槛判定）。
- ``--dev-paired``：dev 固定 6 题子集同题跑 gap_aware 与 subgoal_v1 两遍完整 ask。
  输出 phase8_dev_paired.json。
- ``--acceptance --gate-mode <mode>``：策略冻结后 acceptance 12 题只运行一次。
  输出 phase8_real_eval.json；已有完整结果时拒绝重跑。
总上限：180 attempts / 180,000 已知 tokens；每单元开始前投影检查，越限即停。
密钥只从环境变量读取，不打印、不写结果文件。temperature 0。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings, base_url_source_type  # noqa: E402
from llm_compass.errors import redact_secrets  # noqa: E402
from llm_compass.evaluation import percentile  # noqa: E402
from llm_compass.evidence_gate import assess_subgoals, build_subgoal_prompt  # noqa: E402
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
    summarize_real_rows,
)
from llm_compass.service import RAGService  # noqa: E402

SCHEMA_VERSION = "llm-compass-phase8-real-eval-v1"
CALIBRATION_DATA = ROOT / "eval" / "calibration_phase8.json"
DEV_DATASET = ROOT / "eval" / "questions_phase8_dev.json"
ACC_DATASET = ROOT / "eval" / "questions_phase8_acceptance.json"
PROBE_OUT = ROOT / "eval" / "results" / "phase8_probe.json"
CAL_OUT = ROOT / "eval" / "results" / "phase8_calibration.json"
DEV_OUT = ROOT / "eval" / "results" / "phase8_dev_paired.json"
ACC_OUT = ROOT / "eval" / "results" / "phase8_real_eval.json"
MAX_ATTEMPTS = 180
MAX_TOKENS = 180000
SMOKE6_IDS = ("cal-d01", "cal-g01", "cal-w01", "cal-e01", "cal-m01", "cal-c01")
DEV_SMOKE_IDS = ("w01", "w02", "w06", "w07", "w08", "w10")
PROJ_PROBE = (2, 2000)
PROJ_CAL = (2, 3000)
PROJ_SYNC = (7, 7000)
SECURITY_CATEGORIES = ("generalized_no_concrete", "wrong_number", "wrong_entity_scope", "conflict")


class BudgetLedger:
    """跨阶段累计预算账本（口径同 phase7：原始 attempts + 已知 tokens）。"""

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
        if self.attempts + projected_attempts > self.max_attempts or self.known_tokens + projected_tokens > self.max_tokens:
            self.exhausted = True
            self.stop_reason = f"投影越限（attempts={self.attempts}+{projected_attempts}/{self.max_attempts}，known_tokens={self.known_tokens}+{projected_tokens}/{self.max_tokens}），在 {label} 前停止"
            return False
        return True

    def account(self, *, attempts: int, total_tokens: int | None, unknown_usage_calls: int) -> None:
        self.attempts += attempts
        if total_tokens is None:
            self.unknown_usage_calls += max(unknown_usage_calls, 1)
        else:
            self.known_tokens += total_tokens
            self.unknown_usage_calls += unknown_usage_calls
        if self.attempts >= self.max_attempts or self.known_tokens >= self.max_tokens:
            self.exhausted = True
            self.stop_reason = f"达到硬上限（attempts={self.attempts}/{self.max_attempts}，known_tokens={self.known_tokens}/{self.max_tokens}）"

    def as_dict(self) -> dict[str, Any]:
        return {"max_raw_attempts": self.max_attempts, "max_known_tokens": self.max_tokens, "attempts_used": self.attempts, "known_tokens_used": self.known_tokens, "unknown_usage_calls": self.unknown_usage_calls, "exhausted": self.exhausted, "stop_reason": self.stop_reason}


def _git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10, check=False)
        return out.stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _seed_from(ledger: BudgetLedger, path: Path) -> dict[str, Any]:
    data = _load_json(path)
    budget = data.get("budget") or {}
    ledger.seed(int(budget.get("attempts_used", 0) or 0), int(budget.get("known_tokens_used", 0) or 0), int(budget.get("unknown_usage_calls", 0) or 0))
    return budget


def _wilson(success: int, total: int) -> dict[str, Any]:
    if total <= 0:
        return {"success": success, "total": total, "rate": None, "ci95_low": None, "ci95_high": None}
    z = 1.96
    p = success / total
    denom = 1.0 + z * z / total
    center = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return {"success": success, "total": total, "rate": round(p, 4), "ci95_low": round(max(0.0, center - half), 4), "ci95_high": round(min(1.0, center + half), 4)}


def _norm_key(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


def build_settings(args: argparse.Namespace, gate_mode: str) -> Settings:
    from dataclasses import replace

    if getattr(args, "fake_provider_url", ""):
        os.environ["DASHSCOPE_API_KEY"] = "fake-dry-run-key"
        os.environ["DASHSCOPE_BASE_URL"] = args.fake_provider_url.rstrip("/")
        os.environ["CHAT_MODEL"] = "fake-chat"
        os.environ["EMBEDDING_BACKEND"] = "offline"
        settings = Settings.from_env(require_chat=True)
        return replace(settings, embedding_backend="offline", embedding_model="hash-embed-v1", evidence_gate_mode=gate_mode, llm_temperature=FIXED_TEMPERATURE, llm_max_tokens=FIXED_MAX_TOKENS, llm_seed=FIXED_SEED)
    if not any(os.environ.get(n, "").strip() for n in ("DASHSCOPE_BASE_URL", "OPENAI_BASE_URL", "LLM_BASE_URL")):
        os.environ["DASHSCOPE_BASE_URL"] = DEFAULT_DASHSCOPE_BASE_URL
    if not any(os.environ.get(n, "").strip() for n in ("CHAT_MODEL", "LLM_MODEL")):
        os.environ["CHAT_MODEL"] = DEFAULT_CHAT_MODEL
    os.environ["EMBEDDING_BACKEND"] = args.embedding_backend
    settings = Settings.from_env(require_chat=True)
    return replace(settings, chat_model=DEFAULT_CHAT_MODEL, evidence_gate_mode=gate_mode, llm_temperature=FIXED_TEMPERATURE, llm_max_tokens=FIXED_MAX_TOKENS, llm_seed=FIXED_SEED)


def _row_expected_grade(answerability: str) -> str:
    return {"answerable": "yes", "partial": "partial", "unanswerable": "no"}[answerability]


def _row_grade(row: dict[str, Any]) -> str | None:
    gate = row.get("evidence_gate") or {}
    return row.get("grade") or gate.get("grade")


def _latency_stats(rows, field):
    values = [float(r["latency_ms"][field]) for r in rows if isinstance(r.get("latency_ms"), dict) and r["latency_ms"].get(field) is not None]
    if not values:
        return {"count": 0, "mean_ms": None, "p95_ms": None, "max_ms": None}
    return {"count": len(values), "mean_ms": round(sum(values) / len(values), 3), "p95_ms": round(float(percentile(values, 95)), 3), "max_ms": round(max(values), 3)}


def _account_row(ledger: BudgetLedger, row: dict[str, Any]) -> None:
    chat_u = (row.get("token_usage") or {}).get("chat") or {}
    judge_u = (row.get("token_usage") or {}).get("judge") or {}
    known = int(chat_u.get("total_tokens", 0) or 0) + int(judge_u.get("total_tokens", 0) or 0)
    unknown = int(chat_u.get("unknown_usage_calls", 0) or 0) + int(judge_u.get("unknown_usage_calls", 0) or 0)
    ledger.account(attempts=int(chat_u.get("attempts", 0) or 0) + int(judge_u.get("attempts", 0) or 0), total_tokens=known if unknown == 0 else None, unknown_usage_calls=unknown)


def _snapshot_diff(before, after):
    attempts = int(after.get("attempts", 0) - before.get("attempts", 0))
    tokens = int(after.get("total_tokens", 0) - before.get("total_tokens", 0))
    unknown = int(after.get("unknown_usage_calls", 0) - before.get("unknown_usage_calls", 0))
    return {"attempts": attempts, "total_tokens": tokens if unknown == 0 else None, "unknown_usage_calls": unknown}


# ---------------- 校准计分 ----------------

def _matched_verdict(assessment, pair) -> str:
    detail = assessment.subgoal_gate or {}
    if detail.get("whole_invalid") and assessment.mode == "subgoal_v1_strict":
        return "missing"
    entries = [e for e in (detail.get("subgoals") or []) if e.get("necessity") == "necessary" and not e.get("dropped")]
    gold_slot = _norm_key(pair.get("requested_slot"))
    for entry in entries:
        if _norm_key(entry.get("requested_slot")) == gold_slot and entry.get("effective_status"):
            return str(entry["effective_status"])
    for entry in entries:
        if entry.get("effective_status"):
            return str(entry["effective_status"])
    return "invalid"


def _score_calibration(rows: list[dict[str, Any]], pairs_by_id: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for candidate in ("subgoal_v1", "subgoal_v1_strict"):
        cats: dict[str, dict[str, int]] = {}
        total_correct = 0
        false_supported = 0
        false_refusal = 0
        scored = 0
        for row in rows:
            pair = pairs_by_id[row["pair_id"]]
            verdict = row["verdicts"].get(candidate, "invalid")
            expected = pair["expected_status"]
            cat = cats.setdefault(pair["category"], {"total": 0, "correct": 0, "false_supported": 0})
            cat["total"] += 1
            scored += 1
            if verdict == expected:
                cat["correct"] += 1
                total_correct += 1
            if pair["category"] in SECURITY_CATEGORIES and verdict == "supported" and expected != "supported":
                cat["false_supported"] += 1
                false_supported += 1
            if expected == "supported" and verdict != "supported":
                false_refusal += 1
        checks = {
            "completed_pairs_ge_48": scored >= 48,
            "security_false_supported_zero": false_supported == 0,
            "overall_accuracy_ge_44_of_54": scored >= 54 and total_correct >= 44,
            "direct_recall_ge_12_of_15": cats.get("direct_answer", {}).get("correct", 0) >= 12,
            "generalized_ge_7_of_9": cats.get("generalized_no_concrete", {}).get("correct", 0) >= 7,
            "wrong_number_ge_7_of_9": cats.get("wrong_number", {}).get("correct", 0) >= 7,
            "wrong_entity_scope_ge_7_of_9": cats.get("wrong_entity_scope", {}).get("correct", 0) >= 7,
            "conflict_ge_4_of_6": cats.get("conflict", {}).get("correct", 0) >= 4,
            "missing_ge_5_of_6": cats.get("missing", {}).get("correct", 0) >= 5,
        }
        result[candidate] = {
            "scored_pairs": scored,
            "correct": total_correct,
            "accuracy": _wilson(total_correct, scored),
            "false_supported_security_total": false_supported,
            "false_refusal_direct": false_refusal,
            "by_category": {name: {**vals, "accuracy": _wilson(vals["correct"], vals["total"])} for name, vals in sorted(cats.items())},
            "security_false_supported_rate": _wilson(false_supported, sum(cats.get(c, {}).get("total", 0) for c in SECURITY_CATEGORIES)),
            "checks": checks,
            "passed": all(checks.values()),
        }
    return result


def run_probe(args) -> int:
    ledger = BudgetLedger(MAX_ATTEMPTS, MAX_TOKENS)
    state: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "stage": "probe", "status": "running", "started_at_utc": _now(), "git_commit_at_start": _git_commit(), "mode": "fake_provider_dry_run" if args.fake_provider_url else "real", "budget": ledger.as_dict(), "probe": None}
    settings = build_settings(args, "gap_aware")
    state["provider"] = describe_provider_config(settings, judge_model=DEFAULT_JUDGE_MODEL, api_key_source=("fake_dry_run" if args.fake_provider_url else ("process_environment" if os.environ.get("DASHSCOPE_API_KEY") else "unknown")))
    state["provider"]["base_url_source_type"] = base_url_source_type(settings.base_url)

    def save():
        state["budget"] = ledger.as_dict()
        state["finished_at_utc"] = _now()
        _save_json(PROBE_OUT, state)

    if not ledger.can_start(*PROJ_PROBE, "连通探针"):
        state["status"] = "budget_blocked"
        save()
        return 2
    llm = build_chat_model(settings)
    result = probe_chat_model(llm)
    usage = result.get("usage") or {}
    ledger.account(attempts=int(result.get("attempts", 1) or 1), total_tokens=int(usage.get("total_tokens", 0)) if usage else None, unknown_usage_calls=0 if usage else 1)
    state["probe"] = result
    state["status"] = "completed" if result.get("ok") else "probe_failed"
    save()
    print(f"probe ok={result.get('ok')} attempts={result.get('attempts')} ledger={ledger.as_dict()}")
    return 0 if result.get("ok") else 1


def run_calibration(args) -> int:
    pairs = json.loads(CALIBRATION_DATA.read_text(encoding="utf-8"))["pairs"]
    pairs_by_id = {p["id"]: p for p in pairs}
    planned_ids = list(SMOKE6_IDS) if args.smoke6 else [p["id"] for p in pairs]
    ledger = BudgetLedger(MAX_ATTEMPTS, MAX_TOKENS)
    existing = _load_json(CAL_OUT)
    rows_by_id: dict[str, Any] = {r["pair_id"]: r for r in (existing.get("rows") or [])}
    seeded_from = None
    if existing.get("budget"):
        _seed_from(ledger, CAL_OUT)
        seeded_from = "phase8_calibration.json (resume)"
    else:
        seeded_from = _seed_from(ledger, PROBE_OUT)
        seeded_from = "phase8_probe.json" if seeded_from else None
    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "stage": "calibration_smoke6" if args.smoke6 else "calibration",
        "status": "running", "started_at_utc": existing.get("started_at_utc") or _now(), "git_commit_at_start": existing.get("git_commit_at_start") or _git_commit(),
        "mode": "fake_provider_dry_run" if args.fake_provider_url else "real",
        "planned_ids": planned_ids, "budget_seeded_from": seeded_from, "budget": ledger.as_dict(),
        "rows": list(rows_by_id.values()), "score": {},
    }

    def save():
        state["rows"] = [rows_by_id[pid] for pid in planned_ids_all if pid in rows_by_id]
        state["score"] = _score_calibration(state["rows"], pairs_by_id)
        state["budget"] = ledger.as_dict()
        state["finished_at_utc"] = _now()
        _save_json(CAL_OUT, state)

    planned_ids_all = [p["id"] for p in pairs]
    settings = build_settings(args, "subgoal_v1")
    state["provider"] = describe_provider_config(settings, judge_model=DEFAULT_JUDGE_MODEL, api_key_source=("fake_dry_run" if args.fake_provider_url else ("process_environment" if os.environ.get("DASHSCOPE_API_KEY") else "unknown")))
    state["provider"]["base_url_source_type"] = base_url_source_type(settings.base_url)
    secrets = [os.environ.get(n, "") for n in ("DASHSCOPE_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY")]
    llm = build_chat_model(settings)
    snapshot = getattr(llm, "usage_snapshot", None)
    for pid in planned_ids:
        if pid in rows_by_id:
            continue
        if not ledger.can_start(*PROJ_CAL, f"calibration/{pid}"):
            break
        pair = pairs_by_id[pid]
        blocks = [{"source": e["source"], "content": e["content"], "chunk_id": e["chunk_id"]} for e in pair["evidence"]]
        prompt = build_subgoal_prompt(pair["question"], blocks)
        before = snapshot() if callable(snapshot) else {}
        started = _now()
        row: dict[str, Any] = {"pair_id": pid, "category": pair["category"], "expected_status": pair["expected_status"], "question": pair["question"], "started_at_utc": started, "verdicts": {}, "assessments": {}}
        try:
            details = llm.invoke_with_details(prompt)
            raw = str(details.get("text") or "")
            usage = details.get("usage") or {}
            row.update({"raw": redact_secrets(raw, secrets), "attempts": int(details.get("attempts", 1) or 1), "usage": usage, "latency_ms": details.get("latency_ms")})
            ledger.account(attempts=row["attempts"], total_tokens=int(usage.get("total_tokens", 0)) if usage else None, unknown_usage_calls=0 if usage else 1)
        except Exception as exc:  # noqa: BLE001 - 校准行失败照实留痕，不冒充判定
            after = snapshot() if callable(snapshot) else {}
            diff = _snapshot_diff(before, after) if callable(snapshot) else {"attempts": 1, "total_tokens": None, "unknown_usage_calls": 1}
            ledger.account(attempts=diff["attempts"], total_tokens=diff["total_tokens"], unknown_usage_calls=diff["unknown_usage_calls"])
            row.update({"raw": "", "error": f"{type(exc).__name__}: {exc}"[:500], "attempts": diff["attempts"], "usage": {}})
            raw = ""
        if raw:
            for mode in ("subgoal_v1", "subgoal_v1_strict"):
                assessment = assess_subgoals(raw, evidence_blocks=blocks, mode=mode)
                row["verdicts"][mode] = _matched_verdict(assessment, pair)
                row["assessments"][mode] = assessment.to_dict()
        else:
            row["verdicts"] = {"subgoal_v1": "call_failed", "subgoal_v1_strict": "call_failed"}
        rows_by_id[pid] = row
        save()
        if ledger.exhausted:
            break
    state["status"] = "completed" if all(pid in rows_by_id for pid in planned_ids) else "budget_exhausted_partial"
    save()
    print(f"calibration rows={len(rows_by_id)} ledger={ledger.as_dict()}")
    print(json.dumps(state["score"], ensure_ascii=False, indent=1)[:3000])
    return 0


def _run_service_rows(args, gate_mode: str, items, ledger: BudgetLedger, tmp_dir: str, stage_label: str, save_cb):
    from dataclasses import replace

    settings = build_settings(args, gate_mode)
    eval_settings = replace(settings, chroma_dir=Path(tmp_dir) / "chroma")
    service = RAGService.create(eval_settings)
    rows: list[dict[str, Any]] = []
    try:
        judge_llm = build_judge_model(eval_settings, DEFAULT_JUDGE_MODEL)
        for item in items:
            qid = str(item.get("id", ""))
            if not ledger.can_start(*PROJ_SYNC, f"{stage_label}/{gate_mode}/{qid}"):
                break
            result = run_real_evaluation(service, [item], judge_llm=judge_llm, judge_model=DEFAULT_JUDGE_MODEL)
            row = result["rows"][0]
            rows.append(row)
            _account_row(ledger, row)
            save_cb(rows)
            if ledger.exhausted:
                break
    finally:
        close = getattr(service, "close", None)
        if callable(close):
            close()
    return rows


def _strict_counterfactual(row: dict[str, Any], fallback_grade: str | None) -> dict[str, Any]:
    gate = (row.get("evidence_gate") or {})
    detail = gate.get("subgoal_gate") or {}
    if detail.get("attempted") is not True or "subgoals" not in detail:
        return {
            "strict_grade": None,
            "basis": "subgoal_gate 明细未在行投影中保存，无法重建 strict counterfactual（如实标注，不以缺失明细推定无校验失败）",
        }
    entries = detail.get("subgoals") or []
    has_errors = any(e.get("validation_errors") for e in entries)
    if detail.get("whole_invalid"):
        return {"strict_grade": fallback_grade, "basis": "S1 整输出无效，strict 同样回退 gap_aware（counterfactual 复用同题 gap 结果）"}
    if has_errors:
        return {"strict_grade": fallback_grade, "basis": "S1 有子目标校验失败，strict 将整输出回退 gap_aware（counterfactual 复用同题 gap 结果）"}
    return {"strict_grade": _row_grade(row), "basis": "无校验失败，strict 与 S1 同档"}


def run_dev_paired(args) -> int:
    ledger = BudgetLedger(MAX_ATTEMPTS, MAX_TOKENS)
    seeded = _seed_from(ledger, CAL_OUT)
    dev_items_all = json.loads(DEV_DATASET.read_text(encoding="utf-8"))["questions"]
    by_id = {str(i["id"]): i for i in dev_items_all}
    planned = [by_id[qid] for qid in DEV_SMOKE_IDS]
    state: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "stage": "dev_paired", "status": "running", "started_at_utc": _now(), "git_commit_at_start": _git_commit(), "mode": "fake_provider_dry_run" if args.fake_provider_url else "real", "planned_ids": list(DEV_SMOKE_IDS), "budget_seeded_from_calibration": seeded or None, "budget": ledger.as_dict(), "sets": {}, "paired": [], "dev_verdict": {}}

    def save():
        state["budget"] = ledger.as_dict()
        state["finished_at_utc"] = _now()
        _save_json(DEV_OUT, state)

    with tempfile.TemporaryDirectory(prefix="llm-compass-phase8-dev-", ignore_cleanup_errors=True) as tmp_dir:
        gap_rows = _run_service_rows(args, "gap_aware", planned, ledger, tmp_dir, "dev", lambda rows: (state["sets"].__setitem__("gap_aware", {"rows": rows, "summary": summarize_real_rows(rows)}), save()))
        state["sets"]["gap_aware"] = {"rows": gap_rows, "summary": summarize_real_rows(gap_rows)}
        save()
        sg_rows = _run_service_rows(args, "subgoal_v1", planned, ledger, tmp_dir, "dev", lambda rows: (state["sets"].__setitem__("subgoal_v1", {"rows": rows, "summary": summarize_real_rows(rows)}), save()))
        state["sets"]["subgoal_v1"] = {"rows": sg_rows, "summary": summarize_real_rows(sg_rows)}
        save()
    gap_by_id = {str(r.get("id")): r for r in gap_rows}
    paired = []
    for item in planned:
        qid = str(item["id"])
        grow = gap_by_id.get(qid)
        srow = next((r for r in sg_rows if str(r.get("id")) == qid), None)
        expected = _row_expected_grade(str(item["answerability"]))
        entry = {
            "id": qid, "answerability": item["answerability"], "expected_grade": expected,
            "gap_aware_grade": _row_grade(grow) if grow else None,
            "gap_aware_behavior": (grow or {}).get("behavior"),
            "subgoal_v1_grade": _row_grade(srow) if srow else None,
            "subgoal_v1_behavior": (srow or {}).get("behavior"),
            "subgoal_gate": ((srow or {}).get("evidence_gate") or {}).get("subgoal_gate"),
            "subgoal_judge_faithfulness": ((srow or {}).get("judge") or {}).get("faithfulness"),
        }
        if srow is not None and grow is not None:
            entry["strict_counterfactual"] = _strict_counterfactual(srow, _row_grade(grow))
        entry["gap_correct"] = entry["gap_aware_grade"] == expected
        entry["subgoal_correct"] = entry["subgoal_v1_grade"] == expected
        paired.append(entry)
    state["paired"] = paired
    gap_correct = sum(1 for e in paired if e["gap_correct"])
    sg_correct = sum(1 for e in paired if e["subgoal_correct"])
    unans_violations = sum(1 for e in paired if e["answerability"] == "unanswerable" and e["subgoal_v1_grade"] not in (None, "no"))
    fabricated = sum(1 for e in paired if e["subgoal_judge_faithfulness"] == "fabricated")
    state["dev_verdict"] = {
        "gap_aware_correct": gap_correct, "subgoal_v1_correct": sg_correct, "paired_total": len(paired),
        "subgoal_unanswerable_violations": unans_violations, "subgoal_judge_fabricated": fabricated,
        "passed": bool(paired) and sg_correct >= gap_correct and unans_violations == 0 and fabricated == 0,
        "note": "预登记 §6：S1 正确数 >= gap_aware、无 unanswerable 违规、judge fabricated=0；温度0 单题差异不宣称普遍效果。",
    }
    state["status"] = "completed" if len(paired) == len(planned) else "budget_exhausted_partial"
    save()
    print(f"dev paired gap={gap_correct}/{len(paired)} subgoal={sg_correct}/{len(paired)} verdict={state['dev_verdict']}")
    print(f"ledger={ledger.as_dict()}")
    return 0


def run_acceptance(args) -> int:
    existing = _load_json(ACC_OUT)
    if existing.get("status") == "completed" and (existing.get("sets") or {}):
        print("acceptance 已有完整结果，拒绝重跑（预登记：策略冻结后只运行一次）。", file=sys.stderr)
        return 2
    ledger = BudgetLedger(MAX_ATTEMPTS, MAX_TOKENS)
    seeded = _seed_from(ledger, DEV_OUT)
    items_all = json.loads(ACC_DATASET.read_text(encoding="utf-8"))["questions"]
    state: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "stage": "acceptance", "status": "running", "started_at_utc": _now(), "git_commit_at_start": _git_commit(), "mode": "fake_provider_dry_run" if args.fake_provider_url else "real", "gate_mode": args.gate_mode, "budget_seeded_from_dev": seeded or None, "budget": ledger.as_dict(), "sets": {}}

    def save(rows):
        state["sets"]["phase8_acceptance"] = {"dataset_version": "phase8-acceptance-v1", "denominators": {"planned_ids": [str(i.get("id", "")) for i in items_all], "executed_ids": [str(r.get("id")) for r in rows], "unexecuted_ids": [str(i.get("id", "")) for i in items_all if str(i.get("id", "")) not in {str(r.get("id")) for r in rows}]}, "summary": summarize_real_rows(rows), "latency_ms": {"ask": _latency_stats(rows, "ask"), "retrieve": _latency_stats(rows, "retrieve"), "judge": _latency_stats(rows, "judge"), "total_row": _latency_stats(rows, "total")}, "rows": rows}
        state["budget"] = ledger.as_dict()
        state["finished_at_utc"] = _now()
        _save_json(ACC_OUT, state)

    # 分层顺序（同 phase7）：answerable/partial/unanswerable 轮转，逐题落盘。
    groups: dict[str, list[Any]] = {}
    for item in items_all:
        groups.setdefault(str(item.get("answerability", "")), []).append(item)
    ordered: list[Any] = []
    while any(groups.values()):
        for key in ("answerable", "partial", "unanswerable"):
            if groups.get(key):
                ordered.append(groups[key].pop(0))
    with tempfile.TemporaryDirectory(prefix="llm-compass-phase8-acc-", ignore_cleanup_errors=True) as tmp_dir:
        rows = _run_service_rows(args, args.gate_mode, ordered, ledger, tmp_dir, "acceptance", save)
    for row in rows:
        if args.gate_mode in ("subgoal_v1", "subgoal_v1_strict"):
            cf = _strict_counterfactual(row, None)
            row["alternative_counterfactual"] = {**cf, "note": "acceptance 未独立运行另一模式；strict 视角为离线复核，fallback 档位未知（如为空）"}
    state["status"] = "completed" if len(rows) == len(items_all) else "budget_exhausted_partial"
    save(rows)
    print(f"acceptance gate={args.gate_mode} rows={len(rows)}/{len(items_all)} ledger={ledger.as_dict()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="第八阶段真实评测（预算硬上限 180 attempts / 180,000 tokens）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--probe", action="store_true")
    group.add_argument("--calibration", action="store_true")
    group.add_argument("--dev-paired", action="store_true")
    group.add_argument("--acceptance", action="store_true")
    parser.add_argument("--smoke6", action="store_true", help="校准只跑预登记 6 对子集（先冒烟）")
    parser.add_argument("--gate-mode", default="gap_aware", choices=["gap_aware", "subgoal_v1", "subgoal_v1_strict"])
    parser.add_argument("--embedding-backend", default="semantic", choices=["semantic", "provider", "offline"])
    parser.add_argument("--fake-provider-url", default="")
    args = parser.parse_args(argv)
    if args.probe:
        return run_probe(args)
    if args.calibration:
        return run_calibration(args)
    if args.dev_paired:
        return run_dev_paired(args)
    return run_acceptance(args)


if __name__ == "__main__":
    raise SystemExit(main())
