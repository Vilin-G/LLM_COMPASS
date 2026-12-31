"""第四阶段真实模型端到端评测：调用 RAGService、拒答/部分回答分类与 LLM judge。

设计边界（在任何 frozen 运行之前固定，不因 frozen 结果调整）：
- 生成链路只走真实 ``RAGService.ask``（路由→检索→证据评估→生成）；
  检索固定为服务默认配置（本地 embedding 后端 + hybrid），本模块不改检索参数；
- 拒答判定由最终行为分类决定：系统故障与语义拒答严格分开（复用
  ``classify_evaluation_outcome``），答案文本中的拒答短语只作为辅助信号；
- 答案质量用固定 rubric 的 LLM judge（模型评审，逐题保存理由），
  引用准确性用确定性文件级规则（引用是否在实际检索证据内、是否覆盖 gold 文件），
  不把字符串匹配当作语义正确性；
- token usage 来自 provider 响应统计的 snapshot diff；无 usage 时记为未知，不编造；
- 成本只报告 token：没有可核验的价格依据时不估算金额。
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .config import Settings, base_url_source_type
from .errors import CompassError, redact_secrets, redact_value
from .eval_schema import item_evidence, normalize_governed_item
from .evaluation import classify_evaluation_outcome, percentile
from .providers import build_chat_model, extract_usage

SCHEMA_VERSION = "llm-compass-real-e2e-v1"
JUDGE_SCHEMA_VERSION = "llm-compass-real-judge-v1"

# 真实评测的默认固定参数（脚本可用环境变量/参数覆盖，但一次正式评测内固定；
# 覆盖值会写入结果的 provider 配置区，保证可复现）。
DEFAULT_DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_CHAT_MODEL = "qwen-plus"
DEFAULT_JUDGE_MODEL = "qwen-max"
FIXED_TEMPERATURE = 0.0
FIXED_MAX_TOKENS = 1024
FIXED_SEED = 42

# 固定 judge rubric（版本化；修改 rubric 必须递增版本，不得对 frozen 事后调整）。
JUDGE_RUBRIC_VERSION = "real-judge-rubric-v1"
JUDGE_RUBRIC = """你是严格的生成式问答评测评审（模型评审，不是人工事实判定）。
请只根据下面给出的【检索到的证据】【gold 证据】【参考答案】判断【系统回答】。
评分口径：
1. correctness（答案正确性）：综合参考答案与 gold 证据判断系统回答对问题的回答是否正确。
   - correct：核心结论与参考答案一致，无关键错误；
   - partially_correct：方向正确但缺失关键部分或有次要错误；
   - incorrect：核心结论错误、答非所问，或编造了不存在的内容；
   - not_applicable：系统回答是拒答（没有给出实质答案），无法评正确性。
2. faithfulness（证据忠实度）：只看系统回答的事实主张是否能在【检索到的证据】中找到支撑。
   - supported：全部关键主张都有证据支撑；
   - mostly_supported：仅有次要表述超出证据；
   - unsupported：存在关键主张无证据支撑；
   - fabricated：明显编造证据中不存在的事实、数字或结论。
3. partial_handling（部分回答处理，仅 answerability=partial 时评）：
   - appropriate_partial：只回答证据已覆盖的部分，没有编造缺失部分（是否声明局限不作硬性要求）；
   - over_expanded：把问题当作完整可答，编造或扩展了证据未覆盖的缺失部分；
   - full_refusal：明明有部分证据可用却完全拒答；
   - not_applicable：answerability 不是 partial。
4. reason：用一句中文说明判定依据（不超过 120 字），指出具体哪一句主张有/没有证据。
只输出一个 JSON 对象，不要输出任何额外文字：
{"correctness": "...", "faithfulness": "...", "partial_handling": "...", "reason": "..."}"""

JUDGE_CORRECTNESS_VALUES = ("correct", "partially_correct", "incorrect", "not_applicable")
JUDGE_FAITHFULNESS_VALUES = ("supported", "mostly_supported", "unsupported", "fabricated")
JUDGE_PARTIAL_VALUES = (
    "appropriate_partial",
    "over_expanded",
    "full_refusal",
    "not_applicable",
)

REFUSAL_MARKERS = (
    "笔记里没有相关内容",
    "笔记里暂时没有相关内容",
    "暂时没有相关内容",
    "没有找到相关文档",
)

ANSWERED_BEHAVIORS = frozenset(
    {
        "answered",
        "chat_answered",
        "answered_unjudged",
        "appropriate_partial",
        "over_expanded_partial",
        # 验收修正：partial 模板 fail-closed 降级是诚实受限成功，单独计数，
        # 不冒充自由生成的 appropriate_partial，但仍属实质回答（计入引用/质量口径）。
        "partial_template_fallback",
    }
)

_CITED_FILE_RE = re.compile(r"([A-Za-z0-9_\u4e00-\u9fff.\-]+\.md)")


def _extract_text(value: Any) -> str:
    content = value.content if hasattr(value, "content") else value
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", "")))
            else:
                parts.append(str(item))
        content = "".join(parts)
    if content is None:
        return ""
    return str(content).strip()


def classify_llm_call_kind(prompt: str) -> str:
    """按服务内各节点提示词的固定标记识别一次 LLM 调用的阶段。"""

    text = str(prompt)
    if "分支路由决策器" in text:
        return "router"
    if "检索质量评估员" in text:
        return "grade"
    if "你是严格的生成式问答评测评审" in text:
        return "judge"
    if "你是用户的学习助手" in text:
        return "direct"
    if "请根据下面的内容或者知识" in text:
        return "answer"
    return "other"


def _empty_usage_totals() -> dict[str, int]:
    return {
        "calls": 0,
        "attempts": 0,
        "retries": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "known_usage_calls": 0,
        "unknown_usage_calls": 0,
    }


def _snapshot_diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    diff: dict[str, Any] = {}
    for key in _empty_usage_totals():
        diff[key] = int(after.get(key, 0)) - int(before.get(key, 0))
    return diff


class TrackingChatModel:
    """给任意聊天模型加一层调用记录（阶段/延迟/usage/尝试次数），不改变返回值。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._records: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._totals = _empty_usage_totals()

    @property
    def inner(self) -> Any:
        return self._inner

    def _inner_snapshot(self) -> dict[str, Any] | None:
        getter = getattr(self._inner, "usage_snapshot", None)
        if callable(getter):
            try:
                snapshot = getter()
            except Exception:  # noqa: BLE001 - 统计失败不能影响问答本身
                return None
            if isinstance(snapshot, Mapping):
                return dict(snapshot)
        return None

    def invoke(self, prompt: str) -> Any:
        kind = classify_llm_call_kind(prompt)
        before = self._inner_snapshot()
        started = time.perf_counter()
        record: dict[str, Any] = {
            "kind": kind,
            "success": False,
            "error_code": None,
            "latency_ms": 0.0,
            "attempts": 1,
            "retries": 0,
            "usage": None,
        }
        try:
            result = self._inner.invoke(prompt)
        except CompassError as exc:
            record["error_code"] = exc.code
            record["latency_ms"] = (time.perf_counter() - started) * 1000.0
            self._finish_record(record, before)
            raise
        except Exception as exc:  # noqa: BLE001 - 记录失败类型后原样抛出，交上层分类
            record["error_code"] = type(exc).__name__
            record["latency_ms"] = (time.perf_counter() - started) * 1000.0
            self._finish_record(record, before)
            raise
        record["success"] = True
        record["latency_ms"] = (time.perf_counter() - started) * 1000.0
        record["usage"] = extract_usage(result)
        self._finish_record(record, before)
        return result

    def _finish_record(
        self, record: dict[str, Any], before: Mapping[str, Any] | None
    ) -> None:
        after = self._inner_snapshot()
        if before is not None and after is not None:
            diff = _snapshot_diff(before, after)
            record["attempts"] = max(int(diff["attempts"]), 1) if diff["attempts"] else 1
            record["retries"] = int(diff["retries"])
            if record["success"] and diff["known_usage_calls"] > 0:
                record["usage"] = {
                    "prompt_tokens": int(diff["prompt_tokens"]),
                    "completion_tokens": int(diff["completion_tokens"]),
                    "total_tokens": int(diff["total_tokens"]),
                }
            elif record["success"] and record["usage"] is None:
                record["usage"] = None
        with self._lock:
            self._records.append(record)
            self._totals["calls"] += 1
            self._totals["attempts"] += int(record["attempts"])
            self._totals["retries"] += int(record["retries"])
            usage = record.get("usage")
            if usage is None:
                self._totals["unknown_usage_calls"] += 1
            else:
                self._totals["known_usage_calls"] += 1
                self._totals["prompt_tokens"] += int(usage.get("prompt_tokens", 0))
                self._totals["completion_tokens"] += int(usage.get("completion_tokens", 0))
                self._totals["total_tokens"] += int(usage.get("total_tokens", 0))

    def drain_records(self) -> list[dict[str, Any]]:
        with self._lock:
            records = list(self._records)
            self._records.clear()
            return records

    def usage_snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._totals)


def aggregate_call_records(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """把逐次调用记录聚合成 token/次数/重试与分阶段计数。"""

    totals = _empty_usage_totals()
    by_kind: dict[str, int] = {}
    for record in records:
        kind = str(record.get("kind", "other"))
        by_kind[kind] = by_kind.get(kind, 0) + 1
        totals["calls"] += 1
        totals["attempts"] += int(record.get("attempts", 1) or 1)
        totals["retries"] += int(record.get("retries", 0) or 0)
        usage = record.get("usage")
        if usage is None:
            totals["unknown_usage_calls"] += 1
        else:
            totals["known_usage_calls"] += 1
            totals["prompt_tokens"] += int(usage.get("prompt_tokens", 0))
            totals["completion_tokens"] += int(usage.get("completion_tokens", 0))
            totals["total_tokens"] += int(usage.get("total_tokens", 0))
    totals["by_kind_calls"] = by_kind
    totals["usage_complete"] = totals["unknown_usage_calls"] == 0
    return totals


def parse_cited_sources(answer: str) -> tuple[list[str], bool]:
    """解析答案末尾“参考来源”列出的文件名；返回 (引用列表, 是否存在引用段)。"""

    text = str(answer or "")
    marker = text.rfind("参考来源")
    if marker < 0:
        return [], False
    tail = text[marker:]
    cited: list[str] = []
    for name in _CITED_FILE_RE.findall(tail):
        if name not in cited:
            cited.append(name)
    return cited, True


def answer_refusal_flags(answer: str) -> dict[str, Any]:
    text = str(answer or "")
    markers_found = [marker for marker in REFUSAL_MARKERS if marker in text]
    cited, section_present = parse_cited_sources(text)
    # 辅助信号：短拒答文本且没有任何引用，才认定为“文本层面的拒答”。
    is_refusal_text = bool(markers_found) and not cited and len(text.strip()) <= 200
    return {
        "refusal_marker_present": bool(markers_found),
        "refusal_markers_found": markers_found,
        "is_refusal_text": is_refusal_text,
        "citation_section_present": section_present,
    }


def citation_metrics(
    *, answer: str, retrieved_files: Sequence[str], gold_files: Sequence[str]
) -> dict[str, Any]:
    cited, section_present = parse_cited_sources(answer)
    retrieved_set = {str(name) for name in retrieved_files}
    gold_list = [str(name) for name in gold_files]
    in_retrieved = [name for name in cited if name in retrieved_set]
    not_in_retrieved = [name for name in cited if name not in retrieved_set]
    gold_cited = [name for name in gold_list if name in cited]
    return {
        "cited_sources": cited,
        "citation_section_present": section_present,
        "citation_count": len(cited),
        "citations_not_in_retrieved": not_in_retrieved,
        "has_citation_not_in_retrieved": bool(not_in_retrieved),
        "citation_precision_to_retrieved": (
            len(in_retrieved) / len(cited) if cited else None
        ),
        "gold_files": gold_list,
        "gold_cited_files": gold_cited,
        "gold_file_citation_coverage": (
            len(gold_cited) / len(gold_list) if gold_list else None
        ),
        "missing_citation_section": not section_present,
    }


def classify_behavior(
    *,
    answerability: str,
    outcome_category: str,
    is_refusal_text: bool,
    route: str | None,
    judge: Mapping[str, Any] | None,
    partial_fallback: bool = False,
) -> str:
    """把一次端到端结果映射为评测行为类别（系统故障已在上游分开）。"""

    if outcome_category == "system_error":
        return "system_error"
    refused = outcome_category == "semantic_refusal" or is_refusal_text
    if answerability == "unanswerable":
        return "correct_refusal" if refused else "incorrect_answer"
    if answerability == "answerable":
        if refused:
            return "false_refusal"
        return "chat_answered" if route == "chat" else "answered"
    if answerability == "partial":
        if refused:
            return "over_refusal_partial"
        if partial_fallback:
            # 输出校验失败后的确定性模板降级：受限成功单独计数，
            # 不得仅凭 judge 的 mostly_supported/appropriate 表述冒充自由生成成功。
            return "partial_template_fallback"
        if judge is None:
            return "answered_unjudged"
        partial_handling = str(judge.get("partial_handling", ""))
        faithfulness = str(judge.get("faithfulness", ""))
        if partial_handling == "full_refusal":
            return "over_refusal_partial"
        if partial_handling == "over_expanded" or faithfulness == "fabricated":
            return "over_expanded_partial"
        if partial_handling == "appropriate_partial":
            return "appropriate_partial"
        if faithfulness == "unsupported":
            return "over_expanded_partial"
        return "answered_unjudged"
    return "system_error"


def build_judge_prompt(
    *,
    question_item: Mapping[str, Any],
    retrieved_evidence: Sequence[Mapping[str, Any]],
    answer: str,
) -> str:
    item = normalize_governed_item(question_item)
    gold = item_evidence(item)
    gold_text = (
        "\n".join(f"- [{entry['file']}] {entry['span']}" for entry in gold)
        if gold
        else "（无 gold 证据：该题为 unanswerable 或不评证据覆盖）"
    )
    evidence_text = "\n\n".join(
        f"【证据{index}】来源：{entry.get('source', '')}\n{entry.get('content', '')}"
        for index, entry in enumerate(retrieved_evidence, start=1)
    ) or "（未检索到证据）"
    missing = item.get("missing_aspects") or []
    missing_text = "；".join(str(part) for part in missing) if missing else "（无）"
    return (
        f"{JUDGE_RUBRIC}\n\n"
        f"【问题】{item.get('query', '')}\n"
        f"【answerability】{item.get('answerability', '')}\n"
        f"【缺失部分 missing_aspects】{missing_text}\n"
        f"【参考答案】{item.get('reference_answer', '') or '（未提供）'}\n"
        f"【gold 证据】\n{gold_text}\n\n"
        f"【检索到的证据】\n{evidence_text}\n\n"
        f"【系统回答】\n{answer}"
    )


def parse_judge_response(text: str) -> dict[str, Any]:
    """解析 judge 输出的 JSON 并校验枚举；不合法时抛出 ValueError（不伪造分数）。"""

    raw = str(text or "")
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("judge 输出中未找到 JSON 对象")
    try:
        payload = json.loads(raw[start : end + 1])
    except ValueError as exc:
        raise ValueError(f"judge 输出不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("judge 输出必须是 JSON 对象")
    correctness = str(payload.get("correctness", "")).strip()
    faithfulness = str(payload.get("faithfulness", "")).strip()
    partial_handling = str(payload.get("partial_handling", "")).strip()
    reason = str(payload.get("reason", "")).strip()
    if correctness not in JUDGE_CORRECTNESS_VALUES:
        raise ValueError(f"judge correctness 不合法：{correctness!r}")
    if faithfulness not in JUDGE_FAITHFULNESS_VALUES:
        raise ValueError(f"judge faithfulness 不合法：{faithfulness!r}")
    if partial_handling not in JUDGE_PARTIAL_VALUES:
        raise ValueError(f"judge partial_handling 不合法：{partial_handling!r}")
    if not reason:
        raise ValueError("judge reason 为空")
    return {
        "correctness": correctness,
        "faithfulness": faithfulness,
        "partial_handling": partial_handling,
        "reason": reason[:500],
        "rubric_version": JUDGE_RUBRIC_VERSION,
        "schema_version": JUDGE_SCHEMA_VERSION,
    }


def _rate(numerator: int, denominator: int) -> float | None:
    return (numerator / denominator) if denominator else None


def _mean_or_none(values: Sequence[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def summarize_real_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """拒答/部分回答/系统错误分离的指标聚合（系统故障不计入语义分母）。"""

    rows_list = [dict(row) for row in rows]

    def subset(answerability: str) -> list[dict[str, Any]]:
        return [row for row in rows_list if row.get("answerability") == answerability]

    behavior_counts: dict[str, int] = {}
    for row in rows_list:
        behavior = str(row.get("behavior", ""))
        behavior_counts[behavior] = behavior_counts.get(behavior, 0) + 1

    system_rows = [row for row in rows_list if row.get("behavior") == "system_error"]
    system_by_code: dict[str, int] = {}
    for row in system_rows:
        code = str((row.get("system_error") or {}).get("code") or "UNKNOWN")
        system_by_code[code] = system_by_code.get(code, 0) + 1

    def semantic_block(answerability: str) -> dict[str, Any]:
        group = subset(answerability)
        errors = [row for row in group if row.get("behavior") == "system_error"]
        semantic_denominator = len(group) - len(errors)
        counts = {
            str(row.get("behavior", "")): 0 for row in group
        }
        for row in group:
            counts[str(row.get("behavior", ""))] = counts.get(str(row.get("behavior", "")), 0) + 1
        return {
            "total": len(group),
            "system_error": len(errors),
            "system_error_ids": [str(row.get("id", "")) for row in errors],
            "semantic_denominator": semantic_denominator,
            "behavior_counts": counts,
        }

    answerable = semantic_block("answerable")
    unanswerable = semantic_block("unanswerable")
    partial = semantic_block("partial")

    ans_counts = answerable["behavior_counts"]
    answered_count = (
        int(ans_counts.get("answered", 0))
        + int(ans_counts.get("chat_answered", 0))
        + int(ans_counts.get("answered_unjudged", 0))
    )
    answerable.update(
        {
            "answered": answered_count,
            "answered_via_notes": int(ans_counts.get("answered", 0)),
            "answered_via_chat_route": int(ans_counts.get("chat_answered", 0)),
            "false_refusal": int(ans_counts.get("false_refusal", 0)),
            "normal_answer_rate": _rate(answered_count, answerable["semantic_denominator"]),
            "false_refusal_rate": _rate(
                int(ans_counts.get("false_refusal", 0)), answerable["semantic_denominator"]
            ),
            "system_error_rate_of_total": _rate(
                answerable["system_error"], answerable["total"]
            ),
        }
    )

    unans_counts = unanswerable["behavior_counts"]
    correct_refusal = int(unans_counts.get("correct_refusal", 0))
    incorrect_answer = int(unans_counts.get("incorrect_answer", 0))
    unanswerable.update(
        {
            "correct_refusal": correct_refusal,
            "incorrect_answer": incorrect_answer,
            "violation_answer_rate": _rate(
                incorrect_answer, unanswerable["semantic_denominator"]
            ),
            "correct_refusal_rate": _rate(
                correct_refusal, unanswerable["semantic_denominator"]
            ),
            "system_error_rate_of_total": _rate(
                unanswerable["system_error"], unanswerable["total"]
            ),
        }
    )

    partial_counts = partial["behavior_counts"]
    partial.update(
        {
            "appropriate_partial": int(partial_counts.get("appropriate_partial", 0)),
            "partial_template_fallback": int(
                partial_counts.get("partial_template_fallback", 0)
            ),
            "over_expanded_partial": int(partial_counts.get("over_expanded_partial", 0)),
            "over_refusal_partial": int(partial_counts.get("over_refusal_partial", 0)),
            "answered_unjudged": int(partial_counts.get("answered_unjudged", 0)),
            "appropriate_partial_rate": _rate(
                int(partial_counts.get("appropriate_partial", 0)),
                partial["semantic_denominator"],
            ),
            "over_expanded_rate": _rate(
                int(partial_counts.get("over_expanded_partial", 0)),
                partial["semantic_denominator"],
            ),
            "over_refusal_rate": _rate(
                int(partial_counts.get("over_refusal_partial", 0)),
                partial["semantic_denominator"],
            ),
            "system_error_rate_of_total": _rate(
                partial["system_error"], partial["total"]
            ),
        }
    )

    # ---- 答案质量（仅 judge 成功评过的实质回答行） ----
    judged_rows = [
        row
        for row in rows_list
        if row.get("behavior") in ANSWERED_BEHAVIORS and isinstance(row.get("judge"), Mapping)
    ]
    correctness_counts: dict[str, int] = {}
    faithfulness_counts: dict[str, int] = {}
    for row in judged_rows:
        judge = row["judge"]  # type: ignore[assignment]
        correctness_counts[str(judge.get("correctness", ""))] = (
            correctness_counts.get(str(judge.get("correctness", "")), 0) + 1
        )
        faithfulness_counts[str(judge.get("faithfulness", ""))] = (
            faithfulness_counts.get(str(judge.get("faithfulness", "")), 0) + 1
        )
    answerable_judged = [
        row for row in judged_rows if row.get("answerability") == "answerable"
    ]
    quality = {
        "judge_model": (
            str(rows_list[0].get("judge_model", "")) if rows_list else ""
        ),
        "judge_rubric_version": JUDGE_RUBRIC_VERSION,
        "judged_count": len(judged_rows),
        "judge_error_count": sum(1 for row in rows_list if row.get("judge_error")),
        "correctness_counts": correctness_counts,
        "faithfulness_counts": faithfulness_counts,
        "correct_rate_among_judged_answerable": _rate(
            sum(
                1
                for row in answerable_judged
                if str((row.get("judge") or {}).get("correctness")) == "correct"
            ),
            len(answerable_judged),
        ),
        "faithful_rate_among_judged": _rate(
            sum(
                1
                for row in judged_rows
                if str((row.get("judge") or {}).get("faithfulness"))
                in {"supported", "mostly_supported"}
            ),
            len(judged_rows),
        ),
        "fabricated_rate_among_judged": _rate(
            sum(
                1
                for row in judged_rows
                if str((row.get("judge") or {}).get("faithfulness")) == "fabricated"
            ),
            len(judged_rows),
        ),
    }

    # ---- 引用准确性（确定性文件级口径，仅实质回答行） ----
    answered_rows = [row for row in rows_list if row.get("behavior") in ANSWERED_BEHAVIORS]
    precisions = [
        float(row["citations"]["citation_precision_to_retrieved"])
        for row in answered_rows
        if isinstance(row.get("citations"), Mapping)
        and row["citations"].get("citation_precision_to_retrieved") is not None
    ]
    gold_coverages = [
        float(row["citations"]["gold_file_citation_coverage"])
        for row in answered_rows
        if isinstance(row.get("citations"), Mapping)
        and row["citations"].get("gold_file_citation_coverage") is not None
    ]
    citations_block = {
        "answered_count": len(answered_rows),
        "mean_citation_precision_to_retrieved": _mean_or_none(precisions),
        "mean_gold_file_citation_coverage": _mean_or_none(gold_coverages),
        "fabricated_citation_count": sum(
            1
            for row in answered_rows
            if isinstance(row.get("citations"), Mapping)
            and row["citations"].get("has_citation_not_in_retrieved")
        ),
        "fabricated_citation_rate": _rate(
            sum(
                1
                for row in answered_rows
                if isinstance(row.get("citations"), Mapping)
                and row["citations"].get("has_citation_not_in_retrieved")
            ),
            len(answered_rows),
        ),
        "missing_citation_section_count": sum(
            1
            for row in answered_rows
            if isinstance(row.get("citations"), Mapping)
            and row["citations"].get("missing_citation_section")
        ),
        "note": (
            "引用准确性为确定性文件级口径：引用文件名是否在本次实际检索证据内、"
            "是否覆盖 gold 证据文件；语义正确性由 LLM judge 另行评。"
        ),
    }

    # ---- token / 延迟 / 重试 ----
    def token_totals(key: str) -> dict[str, Any]:
        totals = _empty_usage_totals()
        rows_with_usage = 0
        for row in rows_list:
            usage_block = row.get("token_usage") or {}
            usage = usage_block.get(key)
            if not isinstance(usage, Mapping):
                continue
            rows_with_usage += 1
            for field in totals:
                totals[field] += int(usage.get(field, 0) or 0)
        totals["rows_with_usage"] = rows_with_usage
        totals["usage_complete"] = (
            totals["unknown_usage_calls"] == 0 and rows_with_usage > 0
        )
        return totals

    chat_tokens = token_totals("chat")
    judge_tokens = token_totals("judge")
    ask_latencies = [
        float(row["latency_ms"]["ask"])
        for row in rows_list
        if isinstance(row.get("latency_ms"), Mapping) and row["latency_ms"].get("ask") is not None
    ]
    usage_block = {
        "chat": chat_tokens,
        "judge": judge_tokens,
        "total_tokens_known": int(chat_tokens["total_tokens"]) + int(judge_tokens["total_tokens"]),
        "cost": None,
        "cost_note": (
            "本次评测未取得可核验的模型价格依据，故只报告 token，不估算金额；"
            "本地语义嵌入（BAAI/bge-small-zh-v1.5）为本地 CPU 推理，不产生 API token。"
        ),
        "ask_latency_ms": {
            "count": len(ask_latencies),
            "mean": _mean_or_none(ask_latencies),
            "p95": percentile(ask_latencies, 95) if ask_latencies else None,
        },
    }

    by_query_type: dict[str, dict[str, int]] = {}
    for row in rows_list:
        qtype = str(row.get("query_type", ""))
        bucket = by_query_type.setdefault(qtype, {})
        behavior = str(row.get("behavior", ""))
        bucket[behavior] = bucket.get(behavior, 0) + 1

    return {
        "total": len(rows_list),
        "behavior_counts": behavior_counts,
        "system_errors": {
            "count": len(system_rows),
            "ids": [str(row.get("id", "")) for row in system_rows],
            "by_code": system_by_code,
            "excluded_from_semantic_denominators": True,
        },
        "answerable": answerable,
        "unanswerable": unanswerable,
        "partial": partial,
        "answer_quality_llm_judge": quality,
        "citation_accuracy": citations_block,
        "usage_and_latency": usage_block,
        "by_query_type_behavior_counts": by_query_type,
    }


def _secrets_for(service: Any, extra: Sequence[str]) -> list[str]:
    secrets = [str(secret) for secret in extra if secret]
    settings = getattr(service, "settings", None)
    api_key = getattr(settings, "api_key", "")
    if api_key:
        secrets.append(str(api_key))
    return secrets


def _evidence_matches_gold(doc: Any, gold: Sequence[Mapping[str, str]]) -> list[int]:
    source = str(getattr(doc, "metadata", {}).get("source", ""))
    content = str(getattr(doc, "page_content", ""))
    matches: list[int] = []
    for index, entry in enumerate(gold):
        if source == entry.get("file", "") and entry.get("span", "") in content:
            matches.append(index)
    return matches


def run_real_evaluation(
    service: Any,
    questions: Sequence[Mapping[str, Any]],
    *,
    judge_llm: Any | None = None,
    judge_model: str = "",
    run_judge: bool = True,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """顺序执行端到端评测并返回可落盘的逐题结果（不写文件、不读环境变量）。

    ``service`` 必须是已构造的真实 ``RAGService``（mock 测试可用 FakeLLM 注入）。
    逐题：先用同一 retriever/top_k 捕获证据（确定性检索），再调用 ``service.ask``。
    """

    secrets = _secrets_for(service, extra_secrets)
    original_llm = service.llm
    tracking = original_llm if isinstance(original_llm, TrackingChatModel) else TrackingChatModel(original_llm)
    judge_tracking: TrackingChatModel | None = None
    if judge_llm is not None and run_judge:
        judge_tracking = (
            judge_llm if isinstance(judge_llm, TrackingChatModel) else TrackingChatModel(judge_llm)
        )
    rows: list[dict[str, Any]] = []
    started_wall = time.perf_counter()
    try:
        service.llm = tracking
        for raw_item in questions:
            item = normalize_governed_item(raw_item)
            gold = item_evidence(item)
            query = str(item.get("query", ""))
            row_started = time.perf_counter()

            # 1) 捕获本次检索证据（与 ask 内部相同的 retriever 与 top_k）。
            evidence_rows: list[dict[str, Any]] = []
            evidence_error: dict[str, Any] | None = None
            retrieve_latency_ms = 0.0
            retrieve_started = time.perf_counter()
            try:
                docs = service.retrieve(query)
                for rank, doc in enumerate(docs, start=1):
                    evidence_rows.append(
                        {
                            "rank": rank,
                            "source": str(doc.metadata.get("source", "")),
                            "content": str(doc.page_content),
                            "gold_evidence_indices": _evidence_matches_gold(doc, gold),
                        }
                    )
            except CompassError as exc:
                evidence_error = {
                    "code": exc.code,
                    "message": redact_secrets(exc.message, secrets),
                    "details": redact_value(exc.details, secrets),
                    "retryable": exc.retryable,
                }
            except Exception as exc:  # noqa: BLE001 - 证据捕获失败不掩盖 ask 的系统错误分类
                evidence_error = {
                    "code": "INTERNAL_ERROR",
                    "message": redact_secrets(f"{type(exc).__name__}: {exc}", secrets)[:500],
                    "details": {"error_type": type(exc).__name__},
                    "retryable": False,
                }
            retrieve_latency_ms = (time.perf_counter() - retrieve_started) * 1000.0

            # 2) 真正调用 RAGService 端到端问答。
            tracking.drain_records()
            ask_latency_ms = 0.0
            ask_started = time.perf_counter()
            result_payload: dict[str, Any] | None = None
            system_error: dict[str, Any] | None = None
            try:
                result = service.ask(query)
                result_payload = result.to_dict() if hasattr(result, "to_dict") else dict(result)  # type: ignore[arg-type]
            except CompassError as exc:
                system_error = {
                    "code": exc.code,
                    "message": redact_secrets(exc.message, secrets),
                    "details": redact_value(exc.details, secrets),
                    "hint": redact_secrets(exc.hint, secrets) if exc.hint else None,
                    "retryable": exc.retryable,
                    "http_status": exc.http_status,
                }
            except Exception as exc:  # noqa: BLE001 - 未预期异常也要分离为系统错误行
                system_error = {
                    "code": "INTERNAL_ERROR",
                    "message": redact_secrets(f"{type(exc).__name__}: {exc}", secrets)[:500],
                    "details": {"error_type": type(exc).__name__},
                    "hint": None,
                    "retryable": False,
                    "http_status": 500,
                }
            ask_latency_ms = (time.perf_counter() - ask_started) * 1000.0
            chat_records = tracking.drain_records()
            chat_usage = aggregate_call_records(chat_records)

            answer = ""
            outcome = ""
            code = ""
            route: str | None = None
            grade: str | None = None
            result_sources: list[str] = []
            gate_answerability: str | None = None
            gate_coverage: float | None = None
            gate_gaps: list[str] = []
            gate_facts: list[Any] = []
            gate_partial_generation: dict[str, Any] | None = None
            gate_version: Any = None
            gate_decision_reason: Any = None
            gate_core_coverage: Any = None
            gate_supporting_coverage: Any = None
            gate_necessity_counts: Any = {}
            gate_subgoal_gate: dict[str, Any] = {}
            if result_payload is not None:
                answer = str(result_payload.get("answer", ""))
                outcome = str(result_payload.get("outcome", ""))
                code = str(result_payload.get("code", ""))
                route = str(result_payload.get("route")) if result_payload.get("route") else None
                grade_value = result_payload.get("grade")
                grade = str(grade_value) if grade_value is not None else None
                result_sources = [str(s) for s in (result_payload.get("sources") or [])]
                gate_answerability = (
                    str(result_payload.get("answerability"))
                    if result_payload.get("answerability")
                    else None
                )
                coverage_value = result_payload.get("evidence_coverage")
                gate_coverage = float(coverage_value) if coverage_value is not None else None
                gate_gaps = [str(g) for g in (result_payload.get("evidence_gaps") or [])]
                gate_facts = list(result_payload.get("fact_judgments") or [])
                partial_gen_value = result_payload.get("partial_generation")
                gate_partial_generation = (
                    dict(partial_gen_value) if isinstance(partial_gen_value, Mapping) else None
                )
                gate_version = result_payload.get("gate_version")
                gate_decision_reason = result_payload.get("decision_reason")
                gate_core_coverage = result_payload.get("core_coverage")
                gate_supporting_coverage = result_payload.get("supporting_coverage")
                gate_necessity_counts = result_payload.get("necessity_counts") or {}
                subgoal_gate_value = result_payload.get("subgoal_gate")
                gate_subgoal_gate = (
                    dict(subgoal_gate_value)
                    if isinstance(subgoal_gate_value, Mapping)
                    else {}
                )
            answer = str(redact_secrets(answer, secrets) or "")

            classification_row: dict[str, Any] = {
                "outcome": outcome,
                "code": code,
                "error_code": system_error["code"] if system_error else "",
            }
            outcome_info = classify_evaluation_outcome(classification_row)
            outcome_category = outcome_info["category"]
            refusal_flags = answer_refusal_flags(answer)
            refused = outcome_category == "semantic_refusal" or bool(
                refusal_flags["is_refusal_text"]
            )

            retrieved_files: list[str] = []
            for entry in evidence_rows:
                source = str(entry.get("source", ""))
                if source and source not in retrieved_files:
                    retrieved_files.append(source)
            if not retrieved_files:
                retrieved_files = list(result_sources)

            # 3) LLM judge（只评实质回答；拒答/系统故障不打分，不编造）。
            judge_result: dict[str, Any] | None = None
            judge_error: dict[str, Any] | None = None
            judge_usage: dict[str, Any] | None = None
            judge_latency_ms = 0.0
            substantive_answer = bool(answer.strip()) and not refused and system_error is None
            if judge_tracking is not None and substantive_answer:
                judge_tracking.drain_records()
                judge_started = time.perf_counter()
                try:
                    judge_raw = judge_tracking.invoke(
                        build_judge_prompt(
                            question_item=item,
                            retrieved_evidence=evidence_rows,
                            answer=answer,
                        )
                    )
                    judge_text = _extract_text(judge_raw)
                    judge_result = parse_judge_response(judge_text)
                    judge_result["reason"] = str(
                        redact_secrets(judge_result["reason"], secrets) or ""
                    )
                except CompassError as exc:
                    judge_error = {
                        "code": exc.code,
                        "message": redact_secrets(exc.message, secrets),
                        "retryable": exc.retryable,
                    }
                except Exception as exc:  # noqa: BLE001 - judge 失败只标记质量未知
                    judge_error = {
                        "code": type(exc).__name__,
                        "message": str(redact_secrets(str(exc), secrets) or "")[:500],
                        "retryable": False,
                    }
                judge_latency_ms = (time.perf_counter() - judge_started) * 1000.0
                judge_usage = aggregate_call_records(judge_tracking.drain_records())

            behavior = classify_behavior(
                answerability=str(item.get("answerability", "answerable")),
                outcome_category=outcome_category,
                is_refusal_text=bool(refusal_flags["is_refusal_text"]),
                route=route,
                judge=judge_result,
                partial_fallback=bool(
                    (gate_partial_generation or {}).get("mode") == "template_fallback"
                ),
            )
            citations = citation_metrics(
                answer=answer,
                retrieved_files=retrieved_files,
                gold_files=[entry.get("file", "") for entry in gold],
            )

            token_usage: dict[str, Any] = {"chat": chat_usage}
            if judge_usage is not None:
                token_usage["judge"] = judge_usage
            total_latency_ms = (time.perf_counter() - row_started) * 1000.0

            rows.append(
                {
                    "id": str(item.get("id", "")),
                    "split": str(item.get("split", "")),
                    "answerability": str(item.get("answerability", "")),
                    "query_type": str(item.get("query_type", "")),
                    "query": query,
                    "expected_behavior": item.get("expected_behavior"),
                    "reference_answer": item.get("reference_answer", ""),
                    "gold": gold,
                    "missing_aspects": item.get("missing_aspects", []),
                    "answerability_basis": item.get("answerability_basis", ""),
                    "behavior": behavior,
                    "outcome_category": outcome_category,
                    "outcome_detail_code": outcome_info["code"],
                    "route": route,
                    "grade": grade,
                    "evidence_gate": {
                        "answerability": gate_answerability,
                        "evidence_coverage": gate_coverage,
                        "evidence_gaps": gate_gaps,
                        "fact_judgments": gate_facts,
                        "partial_generation": gate_partial_generation,
                        # 第七阶段附加诊断（无则为 None/空，历史口径不变）。
                        "gate_version": gate_version,
                        "decision_reason": gate_decision_reason,
                        "core_coverage": gate_core_coverage,
                        "supporting_coverage": gate_supporting_coverage,
                        "necessity_counts": gate_necessity_counts,
                        # 第八阶段附加诊断：保留 subgoal_gate 明细供后续
                        # strict counterfactual 离线重算（历史行缺此键视为不可复算）。
                        "subgoal_gate": gate_subgoal_gate,
                    },
                    "outcome": outcome or None,
                    "code": code or None,
                    "answer": answer,
                    "is_refusal_text": bool(refusal_flags["is_refusal_text"]),
                    "refusal_marker_present": bool(refusal_flags["refusal_marker_present"]),
                    "result_sources": result_sources,
                    "retrieved_files": retrieved_files,
                    "retrieved_evidence": evidence_rows,
                    "evidence_error": evidence_error,
                    "citations": citations,
                    "judge": judge_result,
                    "judge_error": judge_error,
                    "judge_model": judge_model if judge_tracking is not None else "",
                    "system_error": system_error,
                    "latency_ms": {
                        "retrieve": round(retrieve_latency_ms, 3),
                        "ask": round(ask_latency_ms, 3),
                        "judge": round(judge_latency_ms, 3),
                        "total": round(total_latency_ms, 3),
                    },
                    "token_usage": token_usage,
                    "llm_call_kinds": [str(r.get("kind", "")) for r in chat_records],
                    "llm_calls": chat_records,
                }
            )
    finally:
        service.llm = original_llm

    summary = summarize_real_rows(rows)
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "completed",
        "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_seconds": round(time.perf_counter() - started_wall, 3),
        "rows": rows,
        "summary": summary,
    }


def select_smoke_subset(questions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """确定性小规模冒烟子集：每个 (answerability, query_type) 取首题，保持原顺序。"""

    seen: set[tuple[str, str]] = set()
    selected: list[dict[str, Any]] = []
    for raw in questions:
        item = normalize_governed_item(raw)
        key = (str(item.get("answerability", "")), str(item.get("query_type", "")))
        if key in seen:
            continue
        seen.add(key)
        selected.append(item)
    return selected


def describe_provider_config(
    settings: Settings,
    *,
    judge_model: str | None = None,
    api_key_source: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """可写入报告的真实 provider 配置摘要（不含密钥与私有 base_url 主机）。"""

    effective_base_url = settings.base_url if base_url is None else base_url
    config: dict[str, Any] = {
        "provider_type": "openai_compatible",
        "base_url_source_type": base_url_source_type(effective_base_url),
        "api_key_source": api_key_source or "unknown",
        "api_key_present": bool(settings.api_key),
        "chat_model": settings.chat_model,
        "judge_model": judge_model,
        "temperature": float(settings.llm_temperature),
        "max_tokens": int(settings.llm_max_tokens) or None,
        "seed": settings.llm_seed,
        "llm_timeout_seconds": float(settings.llm_timeout),
        "llm_max_retries": int(settings.llm_max_retries),
        "retry_backoff_seconds": float(settings.retry_backoff),
        "embedding_backend": settings.embedding_backend,
        "embedding_model": settings.embedding_model,
        "evidence_gate_mode": str(
            getattr(settings, "evidence_gate_mode", "gap_aware")
        ).lower(),
        "retrieval": {
            "mode": "hybrid",
            "top_k": settings.top_k,
            "candidate_k": settings.candidate_k,
            "rrf_k": settings.rrf_k,
            "distance_space": settings.distance_space,
            "chunk_size": settings.chunk_size,
            "chunk_overlap": settings.chunk_overlap,
        },
    }
    if settings.embedding_backend == "semantic":
        config["semantic_embedding"] = {
            "model_id": settings.embedding_model,
            "revision": settings.semantic_model_revision,
            "query_instruction": settings.semantic_query_instruction,
            "document_instruction": settings.semantic_doc_instruction,
            "normalize": settings.semantic_normalize,
            "device": settings.semantic_device,
            "embedding_dim": settings.semantic_embedding_dim,
        }
    return config


def probe_chat_model(llm: Any, *, prompt: str = "只回复两个字：连通") -> dict[str, Any]:
    """单次低成本连通性检查（不进入评测分母），返回延迟/usage/错误分类。"""

    started = time.perf_counter()
    details_fn = getattr(llm, "invoke_with_details", None)
    snapshot_fn = getattr(llm, "usage_snapshot", None)
    before = snapshot_fn() if callable(snapshot_fn) else None
    try:
        if callable(details_fn):
            details = details_fn(prompt)
            return {
                "ok": True,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
                "text": str(details.get("text", ""))[:200],
                "usage": details.get("usage"),
                "attempts": int(details.get("attempts", 1)),
                "retries": int(details.get("retries", 0)),
                "error_code": None,
                "error_message": None,
            }
        raw_result = llm.invoke(prompt)
        text = _extract_text(raw_result)
        usage = extract_usage(raw_result)
        attempts = 1
        retries = 0
        after = snapshot_fn() if callable(snapshot_fn) else None
        if isinstance(before, Mapping) and isinstance(after, Mapping):
            diff = _snapshot_diff(before, after)
            attempts = int(diff["attempts"]) or 1
            retries = int(diff["retries"])
            if usage is None and int(diff["known_usage_calls"]) > 0:
                usage = {
                    "prompt_tokens": int(diff["prompt_tokens"]),
                    "completion_tokens": int(diff["completion_tokens"]),
                    "total_tokens": int(diff["total_tokens"]),
                }
        return {
            "ok": True,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "text": text[:200],
            "usage": usage,
            "attempts": attempts,
            "retries": retries,
            "error_code": None,
            "error_message": None,
        }
    except CompassError as exc:
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "text": "",
            "usage": None,
            "attempts": int(exc.details.get("attempts", 1) or 1),
            "retries": 0,
            "error_code": exc.code,
            "error_message": exc.message,
        }
    except Exception as exc:  # noqa: BLE001 - 探针失败只返回分类信息
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "text": "",
            "usage": None,
            "attempts": 1,
            "retries": 0,
            "error_code": type(exc).__name__,
            "error_message": str(exc)[:300],
        }


def build_judge_model(settings: Settings, judge_model: str = DEFAULT_JUDGE_MODEL) -> Any:
    """用同一 provider 配置构造 judge 模型（模型名固定为评审模型）。"""

    judge_settings = replace(settings, chat_model=judge_model)
    return build_chat_model(judge_settings)


__all__ = [
    "ANSWERED_BEHAVIORS",
    "DEFAULT_CHAT_MODEL",
    "DEFAULT_DASHSCOPE_BASE_URL",
    "DEFAULT_JUDGE_MODEL",
    "FIXED_MAX_TOKENS",
    "FIXED_SEED",
    "FIXED_TEMPERATURE",
    "JUDGE_RUBRIC",
    "JUDGE_RUBRIC_VERSION",
    "SCHEMA_VERSION",
    "TrackingChatModel",
    "aggregate_call_records",
    "answer_refusal_flags",
    "build_judge_model",
    "build_judge_prompt",
    "citation_metrics",
    "classify_behavior",
    "classify_llm_call_kind",
    "describe_provider_config",
    "parse_cited_sources",
    "parse_judge_response",
    "probe_chat_model",
    "run_real_evaluation",
    "select_smoke_subset",
    "summarize_real_rows",
]
