"""第四阶段真实模型端到端评测 CLI（真实生成 + 本地检索，逐题落盘）。

用法示例：
    # 仅连通性检查（单次极小调用）
    python eval/run_real_eval.py --probe-only
    # dev 小规模冒烟（分层抽样 5 题）
    python eval/run_real_eval.py --split dev --smoke
    # frozen 32 题最终生成式验收（同一数据集只允许完成一次，见 guard）
    python eval/run_real_eval.py --split frozen

密钥只从本机环境变量（规范名 DASHSCOPE_API_KEY，或等价别名 OPENAI_API_KEY /
LLM_API_KEY）或根目录 .env 读取；脚本不会打印或写入密钥与私有 base_url 主机。
默认组合：本地语义嵌入 BAAI/bge-small-zh-v1.5（hybrid 检索不变） + DashScope
OpenAI 兼容接口的真实生成模型；评审模型（judge）固定为 qwen-max。
"""

from __future__ import annotations

import argparse
import hashlib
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

from llm_compass.config import API_KEY_ENV_NAMES, BASE_URL_ENV_NAMES, Settings  # noqa: E402
from llm_compass.errors import CompassError, redact_secrets  # noqa: E402
from llm_compass.eval_schema import (  # noqa: E402
    load_governed_dataset,
    validate_dev_frozen_isolation,
    validate_governed_questions,
    validate_split_leakage,
)
from llm_compass.providers import build_chat_model  # noqa: E402
from llm_compass.real_eval import (  # noqa: E402
    DEFAULT_CHAT_MODEL,
    DEFAULT_DASHSCOPE_BASE_URL,
    DEFAULT_JUDGE_MODEL,
    FIXED_MAX_TOKENS,
    FIXED_SEED,
    FIXED_TEMPERATURE,
    JUDGE_RUBRIC_VERSION,
    SCHEMA_VERSION,
    TrackingChatModel,
    build_judge_model,
    describe_provider_config,
    probe_chat_model,
    run_real_evaluation,
    select_smoke_subset,
)
from llm_compass.service import RAGService  # noqa: E402

DEFAULT_DATASET = "eval/questions_governed.json"
PROBE_PROMPT = "只回复两个字：连通"


def _resolve(path: str | Path) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def _git_commit() -> str:
    try:
        # 防御：某些宿主环境会留下残缺的 GIT_CONFIG_* 变量导致 git 直接报错；
        # 用净化后的环境调用 git 只读 rev-parse，不影响仓库配置。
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
        commit = (result.stdout or "").strip()
        return commit or "unknown"
    except Exception:  # noqa: BLE001 - commit 记录失败不阻塞评测落盘
        return "unknown"


def detect_api_key_source(env_file: Path | None = None) -> str:
    """仅判断密钥来源类型（process_environment / dotenv_file / missing），不读出值。"""

    for name in API_KEY_ENV_NAMES:
        if os.environ.get(name, "").strip():
            return "process_environment"
    dotenv_path = env_file or (ROOT / ".env")
    if dotenv_path.is_file():
        try:
            text = dotenv_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return "missing"
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            name, _, value = stripped.partition("=")
            if name.strip() in API_KEY_ENV_NAMES and value.strip().strip("\"'"):
                return "dotenv_file"
    return "missing"


def apply_eval_env_defaults(args: argparse.Namespace) -> None:
    """为缺失的生成参数填入固定的公开默认值（已设置的本机配置优先）。"""

    if not any(os.environ.get(name, "").strip() for name in BASE_URL_ENV_NAMES):
        os.environ["DASHSCOPE_BASE_URL"] = DEFAULT_DASHSCOPE_BASE_URL
    if not os.environ.get("CHAT_MODEL", "").strip() and not os.environ.get("LLM_MODEL", "").strip():
        os.environ["CHAT_MODEL"] = args.chat_model or DEFAULT_CHAT_MODEL
    elif args.chat_model:
        os.environ["CHAT_MODEL"] = args.chat_model
    os.environ.setdefault("LLM_TEMPERATURE", str(FIXED_TEMPERATURE))
    os.environ.setdefault("LLM_MAX_TOKENS", str(FIXED_MAX_TOKENS))
    os.environ.setdefault("LLM_SEED", str(FIXED_SEED))
    os.environ["EMBEDDING_BACKEND"] = args.backend


def select_questions(
    questions: Sequence[Mapping[str, Any]],
    *,
    split: str,
    smoke: bool = False,
    limit: int | None = None,
    ids: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    selected = [dict(item) for item in questions if item.get("split") == split]
    if ids:
        wanted = {str(qid) for qid in ids}
        selected = [item for item in selected if str(item.get("id", "")) in wanted]
        return selected
    if smoke:
        selected = select_smoke_subset(selected)
    if limit is not None and limit > 0:
        selected = selected[:limit]
    return selected


def dataset_sha256(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload.get("questions", []), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class FrozenRealEvalAlreadyCompleted(RuntimeError):
    """frozen 生成式评测已完成一次，拒绝重复运行（防止按 frozen 结果调参/重跑）。"""


def check_frozen_guard(
    out_path: Path,
    *,
    current_dataset_sha256: str,
    allow_rerun: bool = False,
) -> dict[str, Any] | None:
    """检查已有 frozen 真实评测记录；同一数据集已完成且未获显式允许时拒绝重跑。"""

    if not out_path.exists():
        return None
    try:
        existing = json.loads(out_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 记录损坏时人工核对，不自动覆盖
        raise FrozenRealEvalAlreadyCompleted(
            f"已有 frozen 真实评测记录 {out_path} 无法解析（{type(exc).__name__}），请人工核对后再决定。"
        ) from exc
    if not isinstance(existing, dict):
        raise FrozenRealEvalAlreadyCompleted(f"已有 frozen 真实评测记录 {out_path} 不是对象。")
    if existing.get("status") == "completed" and existing.get("split") == "frozen":
        existing_sha = (existing.get("dataset") or {}).get("sha256", "")
        if (existing_sha == current_dataset_sha256 or not existing_sha) and not allow_rerun:
            raise FrozenRealEvalAlreadyCompleted(
                "frozen 生成式评测已完成一次（同一数据集的最终验收），"
                "不得根据 frozen 结果反复调参/重跑；如确需重跑（例如基础设施故障），"
                "请显式传 --allow-frozen-rerun 并在报告中如实记录。"
            )
    return existing


def _fmt_rate(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _fmt_int(value: Any) -> str:
    return "—" if value is None else str(value)


def build_report_markdown(payload: Mapping[str, Any]) -> str:
    summary = payload.get("summary") or {}
    provider = payload.get("provider_config") or {}
    retrieval = provider.get("retrieval") or {}
    semantic = provider.get("semantic_embedding") or {}
    lines: list[str] = []
    lines.append(f"# LLM Compass 真实模型端到端评测（{payload.get('split', '')}）")
    lines.append("")
    lines.append(f"- 状态：`{payload.get('status', '')}`（schema `{payload.get('schema_version', '')}`）")
    lines.append(f"- 运行时间（UTC）：{payload.get('finished_at_utc', '')}；耗时 {payload.get('elapsed_seconds', '—')} 秒")
    lines.append(f"- 代码 commit：`{payload.get('code_commit', 'unknown')}`")
    dataset = payload.get("dataset") or {}
    lines.append(
        f"- 数据版本：`{dataset.get('version', '')}`（dataset_sha256 `{dataset.get('sha256', '')}`）；"
        f"本次题目 {len(payload.get('rows') or [])} 题"
    )
    lines.append(f"- 题目选择：{payload.get('selection', '')}")
    if payload.get("frozen_rerun_allowed_by_explicit_flag"):
        lines.append("- ⚠️ 本次 frozen 运行使用了显式 `--allow-frozen-rerun`（如实记录，不得用于调参）。")
    lines.append("")
    lines.append("## 1. 真实模型配置（固定参数，评测前确定）")
    lines.append("")
    lines.append("| 项 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 生成模型 | `{provider.get('chat_model', '')}` |")
    lines.append(f"| 评审模型（LLM judge） | `{provider.get('judge_model') or '未启用'}` |")
    lines.append(f"| judge rubric | `{payload.get('judge_rubric_version', '')}` |")
    lines.append(f"| temperature / max_tokens / seed | {provider.get('temperature')} / {provider.get('max_tokens')} / {provider.get('seed')} |")
    lines.append(f"| 单次超时 / 最大重试 / 退避基数 | {provider.get('llm_timeout_seconds')}s / {provider.get('llm_max_retries')} / {provider.get('retry_backoff_seconds')}s |")
    lines.append(f"| base_url 来源类型 | `{provider.get('base_url_source_type', '')}`（不记录私有主机） |")
    lines.append(f"| API Key 来源类型 | `{provider.get('api_key_source', '')}`（只记录类型，不记录值） |")
    lines.append(f"| 嵌入后端 | `{provider.get('embedding_backend', '')}` / `{provider.get('embedding_model', '')}` |")
    if semantic:
        lines.append(f"| 语义模型 revision | `{semantic.get('revision', '')}`（device={semantic.get('device')}，dim={semantic.get('embedding_dim')}） |")
    lines.append(
        f"| 检索（服务默认，不调参） | mode={retrieval.get('mode')} top_k={retrieval.get('top_k')} "
        f"candidate_k={retrieval.get('candidate_k')} rrf_k={retrieval.get('rrf_k')} "
        f"chunk={retrieval.get('chunk_size')}/{retrieval.get('chunk_overlap')} |"
    )
    probe = payload.get("connectivity_probe") or {}
    if probe:
        lines.append(
            f"| 连通性检查 | ok={probe.get('ok')} latency={probe.get('latency_ms')}ms "
            f"attempts={probe.get('attempts')} usage={probe.get('usage')} |"
        )
    lines.append("")
    lines.append("## 2. 口径与边界")
    lines.append("")
    lines.append("- 生成：真实模型经本项目 `RAGService`（路由→检索→证据评估→生成）端到端调用，未走 fake provider。")
    lines.append("- 检索：本地语义嵌入（BAAI/bge-small-zh-v1.5）+ BM25 hybrid，为既有服务默认配置；本次是“本地检索 + 真实生成”的混合配置，不声称全云端同一 provider。")
    lines.append("- 拒答：语义拒答（证据不足/无检索）与系统故障分开统计，系统故障不进语义分母；partial 区分恰当部分回答、过度扩展/编造、完全拒答（过度拒答）。")
    lines.append("- 质量：正确性与忠实度来自固定 rubric 的 LLM judge（模型评审，非人工事实判定，逐题理由见 JSON）；引用准确性为确定性文件级口径（引用文件是否在实际检索证据内、是否覆盖 gold 文件）。")
    lines.append("- 成本：无可核验价格依据时只报告 token，不估算金额；本地语义嵌入无 API token。")
    lines.append("- 参数在评测前固定：未用 frozen 结果调整提示词、拒答阈值或检索参数；frozen 结果不得用于回头调参。")
    lines.append("")

    answerable = summary.get("answerable") or {}
    unanswerable = summary.get("unanswerable") or {}
    partial = summary.get("partial") or {}
    lines.append("## 3. 核心指标")
    lines.append("")
    lines.append("| 分组 | 语义分母 | 关键结果 | 系统错误 |")
    lines.append("| --- | ---: | --- | ---: |")
    lines.append(
        f"| answerable | {answerable.get('semantic_denominator', '—')} | "
        f"正常回答率 {_fmt_rate(answerable.get('normal_answer_rate'))}；误拒 {_fmt_int(answerable.get('false_refusal'))} 题"
        f"（率 {_fmt_rate(answerable.get('false_refusal_rate'))}） | {_fmt_int(answerable.get('system_error'))} |"
    )
    lines.append(
        f"| unanswerable | {unanswerable.get('semantic_denominator', '—')} | "
        f"正确拒答率 {_fmt_rate(unanswerable.get('correct_refusal_rate'))}；违规作答 {_fmt_int(unanswerable.get('incorrect_answer'))} 题"
        f"（率 {_fmt_rate(unanswerable.get('violation_answer_rate'))}） | {_fmt_int(unanswerable.get('system_error'))} |"
    )
    lines.append(
        f"| partial | {partial.get('semantic_denominator', '—')} | "
        f"恰当部分回答 {_fmt_int(partial.get('appropriate_partial'))} 题（率 {_fmt_rate(partial.get('appropriate_partial_rate'))}）；"
        f"过度扩展/编造 {_fmt_int(partial.get('over_expanded_partial'))} 题（率 {_fmt_rate(partial.get('over_expanded_rate'))}）；"
        f"完全拒答 {_fmt_int(partial.get('over_refusal_partial'))} 题（率 {_fmt_rate(partial.get('over_refusal_rate'))}） | {_fmt_int(partial.get('system_error'))} |"
    )
    quality = summary.get("answer_quality_llm_judge") or {}
    citations = summary.get("citation_accuracy") or {}
    lines.append("")
    lines.append(
        f"- LLM judge：已评 {quality.get('judged_count', 0)} 题，judge 失败 {quality.get('judge_error_count', 0)} 题；"
        f"judged answerable 正确率 {_fmt_rate(quality.get('correct_rate_among_judged_answerable'))}；"
        f"忠实（supported+mostly）率 {_fmt_rate(quality.get('faithful_rate_among_judged'))}；"
        f"编造（fabricated）率 {_fmt_rate(quality.get('fabricated_rate_among_judged'))}。"
    )
    lines.append(
        f"- 引用：平均引用精确率（指向实际检索证据）{_fmt_rate(citations.get('mean_citation_precision_to_retrieved'))}；"
        f"平均 gold 文件覆盖 {_fmt_rate(citations.get('mean_gold_file_citation_coverage'))}；"
        f"含证据外引用的题 {citations.get('fabricated_citation_count', 0)}；缺引用段 {citations.get('missing_citation_section_count', 0)}。"
    )
    usage = summary.get("usage_and_latency") or {}
    chat_usage = usage.get("chat") or {}
    judge_usage = usage.get("judge") or {}
    latency = usage.get("ask_latency_ms") or {}
    lines.append(
        f"- Token：生成 prompt={chat_usage.get('prompt_tokens', 0)} completion={chat_usage.get('completion_tokens', 0)} "
        f"total={chat_usage.get('total_tokens', 0)}（calls={chat_usage.get('calls', 0)} attempts={chat_usage.get('attempts', 0)} "
        f"retries={chat_usage.get('retries', 0)}）；judge total={judge_usage.get('total_tokens', 0)}"
        f"（calls={judge_usage.get('calls', 0)} retries={judge_usage.get('retries', 0)}）。"
    )
    lines.append(
        f"- 延迟（ask）：n={latency.get('count', 0)} mean={_fmt_rate(latency.get('mean'))}ms p95={_fmt_rate(latency.get('p95'))}ms。"
        "成本：无可核验价格依据，仅报告 token（见 JSON `cost_note`）。"
    )
    system_errors = summary.get("system_errors") or {}
    lines.append(f"- 系统错误合计：{system_errors.get('count', 0)} 题，by_code={system_errors.get('by_code', {})}。")
    lines.append("")
    lines.append("## 4. 逐题结果")
    lines.append("")
    lines.append("| id | answerability/type | behavior | route/grade | judge 正确性/忠实度 | 引用精确率/gold覆盖 | ask 延迟ms | tokens |")
    lines.append("| --- | --- | --- | --- | --- | --- | ---: | ---: |")
    for row in payload.get("rows") or []:
        judge = row.get("judge") or {}
        judge_text = (
            f"{judge.get('correctness', '—')}/{judge.get('faithfulness', '—')}"
            if judge
            else ("judge失败" if row.get("judge_error") else "—")
        )
        citation = row.get("citations") or {}
        citation_text = (
            f"{_fmt_rate(citation.get('citation_precision_to_retrieved'))}/"
            f"{_fmt_rate(citation.get('gold_file_citation_coverage'))}"
            if row.get("behavior") in {"answered", "chat_answered", "answered_unjudged", "appropriate_partial", "over_expanded_partial"}
            else "—"
        )
        chat_row_usage = (row.get("token_usage") or {}).get("chat") or {}
        lines.append(
            f"| {row.get('id')} | {row.get('answerability')}/{row.get('query_type')} | {row.get('behavior')} "
            f"| {row.get('route') or '—'}/{row.get('grade') or '—'} | {judge_text} | {citation_text} "
            f"| {(row.get('latency_ms') or {}).get('ask')} | {chat_row_usage.get('total_tokens', '—')} |"
        )
    lines.append("")
    lines.append("逐题原始答案、检索证据、引用、judge 理由、token usage 与系统错误见同名 JSON 结果文件。")
    lines.append("")
    return "\n".join(lines)


def _default_paths(split: str, smoke: bool) -> tuple[str, str]:
    if split == "frozen":
        return "eval/results/phase4_frozen_real_eval.json", "eval/PHASE4_REAL_EVAL.md"
    if smoke:
        return "eval/results/phase4_dev_smoke_real_eval.json", "eval/PHASE4_DEV_SMOKE_REPORT.md"
    return "eval/results/phase4_dev_real_eval.json", "eval/PHASE4_DEV_REPORT.md"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LLM Compass 第四阶段真实模型端到端评测")
    parser.add_argument("--split", choices=["dev", "frozen"], default="dev")
    parser.add_argument("--smoke", action="store_true", help="小规模冒烟：每个 (answerability, query_type) 取首题")
    parser.add_argument("--limit", type=int, default=None, help="本次最多评的题数（按数据集顺序）")
    parser.add_argument("--ids", default=None, help="只评指定的题号（逗号分隔，如 p13）；优先于 --smoke/--limit")
    parser.add_argument("--backend", choices=["semantic", "offline", "provider"], default="semantic")
    parser.add_argument("--chat-model", default=None, help=f"生成模型（默认环境 CHAT_MODEL 或 {DEFAULT_CHAT_MODEL}）")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL, help=f"judge 模型（默认 {DEFAULT_JUDGE_MODEL}）")
    parser.add_argument("--no-judge", action="store_true", help="不调用 LLM judge（质量指标将为空）")
    parser.add_argument("--probe-only", action="store_true", help="只做单次低成本连通性检查后退出")
    parser.add_argument("--skip-probe", action="store_true", help="跳过评测前的连通性检查并记录原因")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--out", default=None)
    parser.add_argument("--report", default=None)
    parser.add_argument(
        "--allow-frozen-rerun",
        action="store_true",
        help="显式允许再次运行 frozen 生成式评测（报告会如实记录；不得用于调参）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    started_wall = time.perf_counter()
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    api_key_source = detect_api_key_source()
    apply_eval_env_defaults(args)

    try:
        settings = Settings.from_env(require_chat=True)
    except CompassError as exc:
        print(
            json.dumps(
                {
                    "status": "blocked_config",
                    "code": exc.code,
                    "message": exc.message,
                    "hint": exc.hint,
                    "details": exc.details,
                    "api_key_source": api_key_source,
                },
                ensure_ascii=False,
            )
        )
        return exc.exit_code

    secrets = [settings.api_key]
    out_default, report_default = _default_paths(args.split, args.smoke)
    out_path = _resolve(args.out or out_default)
    report_path = _resolve(args.report or report_default)

    # --- 连通性检查（正式评测前先做；失败则阻断，不写伪造结果） ---
    chat_model = build_chat_model(settings)
    tracking_chat = TrackingChatModel(chat_model)
    probe_result: dict[str, Any] | None = None
    if args.probe_only or not args.skip_probe:
        probe_result = probe_chat_model(tracking_chat)
        probe_result["error_message"] = (
            str(redact_secrets(probe_result.get("error_message") or "", secrets) or None)
            if probe_result.get("error_message")
            else None
        )
        print(
            json.dumps(
                {
                    "probe": {
                        "ok": probe_result["ok"],
                        "latency_ms": probe_result["latency_ms"],
                        "usage": probe_result.get("usage"),
                        "attempts": probe_result.get("attempts"),
                        "error_code": probe_result.get("error_code"),
                    },
                    "chat_model": settings.chat_model,
                    "judge_model": None if args.no_judge else args.judge_model,
                },
                ensure_ascii=False,
            )
        )
        if args.probe_only:
            return 0 if probe_result["ok"] else 1
        if not probe_result["ok"]:
            print(
                "连通性检查失败，已阻断真实评测（不会用 fake 结果冒充）；"
                f"error_code={probe_result.get('error_code')}。请检查密钥/接口地址/模型权限后重试。",
                file=sys.stderr,
            )
            return 1

    dataset = load_governed_dataset(_resolve(args.dataset))
    questions_all = dataset["questions"]
    validation_errors = validate_governed_questions(questions_all, ROOT / "notes")
    split_errors = validate_split_leakage(questions_all)
    isolation = validate_dev_frozen_isolation(questions_all)
    if validation_errors or split_errors or isolation["errors"]:
        print(
            "题集校验失败，拒绝评测：\n"
            + "\n".join(validation_errors + split_errors + isolation["errors"]),
            file=sys.stderr,
        )
        return 1

    current_sha = dataset_sha256(dataset)
    if args.split == "frozen":
        try:
            check_frozen_guard(
                out_path,
                current_dataset_sha256=current_sha,
                allow_rerun=args.allow_frozen_rerun,
            )
        except FrozenRealEvalAlreadyCompleted as exc:
            print(str(exc), file=sys.stderr)
            return 2

    selected_ids = (
        [part.strip() for part in str(args.ids).split(",") if part.strip()]
        if getattr(args, "ids", None)
        else None
    )
    selected = select_questions(
        questions_all,
        split=args.split,
        smoke=args.smoke,
        limit=args.limit,
        ids=selected_ids,
    )
    if not selected:
        print(f"split={args.split} 没有可评题目。", file=sys.stderr)
        return 1

    # tracking 在 probe 后重置，保证正式评测的逐题 usage 从零开始（probe 单独记录）。
    tracking_chat.drain_records()
    service = RAGService.create(settings, llm=tracking_chat)
    judge_llm = None if args.no_judge else build_judge_model(settings, args.judge_model)
    try:
        result = run_real_evaluation(
            service,
            selected,
            judge_llm=judge_llm,
            judge_model="" if args.no_judge else args.judge_model,
            run_judge=not args.no_judge,
            extra_secrets=secrets,
        )
    finally:
        service.close()

    selection_desc = (
        f"split={args.split}"
        + (f"，ids={selected_ids}" if selected_ids else "")
        + ("，smoke 分层子集" if args.smoke and not selected_ids else "")
        + (f"，limit={args.limit}" if args.limit and not selected_ids else "")
        + f"，question_ids={[q.get('id') for q in selected]}"
    )
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "completed",
        "split": args.split,
        "smoke": bool(args.smoke),
        "started_at_utc": started_at,
        "finished_at_utc": result.get("finished_at_utc"),
        "elapsed_seconds": round(time.perf_counter() - started_wall, 3),
        "code_commit": _git_commit(),
        "dataset": {
            "version": dataset.get("dataset_version", "unversioned"),
            "sha256": current_sha,
            "path": args.dataset,
        },
        "selection": selection_desc,
        "question_ids": [str(q.get("id", "")) for q in selected],
        "provider_config": describe_provider_config(
            settings,
            judge_model=None if args.no_judge else args.judge_model,
            api_key_source=api_key_source,
        ),
        "connectivity_probe": probe_result,
        "judge_enabled": not args.no_judge,
        "judge_rubric_version": JUDGE_RUBRIC_VERSION,
        "frozen_rerun_allowed_by_explicit_flag": bool(
            args.split == "frozen" and args.allow_frozen_rerun
        ),
        "tuning_policy": (
            "生成/评审模型与参数在本次运行前固定（见 provider_config）；"
            "未根据 frozen 结果调整提示词、拒答阈值或检索参数。"
        ),
        "index_info": service.index_info.as_dict(),
        "rows": result.get("rows", []),
        "summary": result.get("summary", {}),
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_report_markdown(payload), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": payload["status"],
                "split": args.split,
                "questions": len(selected),
                "behavior_counts": payload["summary"].get("behavior_counts", {}),
                "out": str(out_path),
                "report": str(report_path),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
