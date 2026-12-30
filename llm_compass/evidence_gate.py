"""第五阶段三态证据门：逐事实判定 + 确定性决策规则。

背景（第四阶段负结果）：原二元 ``grade`` 只有 yes/no，无法表达
“只能部分回答”——frozen partial 8 题中 7 题的支持证据已在 top-3 内，
仍因证据不足以完整回答而被完全拒答（见 ``eval/PHASE4_REAL_EVAL.md``）。

本模块把 grade 门扩展为 ``yes / partial / no``：

- 覆盖率定义：有直接证据支持的必要事实数 / 必要事实总数
  （``supported / total``；missing 与 conflict 都计为不支持）。
  覆盖率只是描述量，不是决策真理：``0.5`` 仅作为“可能进入部分回答”的
  初始候选下限参与对照，缺决定性结论时即使覆盖率达标也不能回答。
- 模型逐事实判定（supported/missing/conflict、是否关键、是否决定性、
  证据引用、理由）；代码侧做两类硬校验后才计为 supported：
  证据引用必须非空且必须指向本次实际检索到的证据（编号或来源文件），
  否则降级为 missing——仅主题相似/背景信息不得算支持。
- 决策由确定性规则计算，不信任模型自报的 grade：
  - ``gap_aware``（默认候选）：全部支持且无冲突 → yes；决定性事实全部
    支持、无决定性冲突且至少一项支持 → partial（缺口须声明）；
    决定性事实缺失/冲突或零支持 → no。
  - ``threshold_0.4`` / ``threshold_0.5`` / ``threshold_0.6``：纯覆盖率
    候选（覆盖率 1.0 → yes，达到阈值 → partial，否则 no），不看关键缺口，
    仅作对照，不宣称最优。
  - ``legacy``：二元基线（覆盖率 1.0 → yes，否则 no），复刻旧门禁语义。
- 模型未返回合法结构时 fail-closed：纯标记 ``yes``/``no``/``partial``
  按 legacy token 兼容（合成最小事实集并标记 ``coverage_source``），
  其余不可解析输出一律拒答（grade=no）并记录 ``parse_error``，
  绝不因输出中偶然包含 "yes" 子串而放行。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

GRADE_VALUES = ("yes", "partial", "no")
VERDICT_VALUES = ("supported", "missing", "conflict")
GATE_MODES = ("gap_aware", "threshold_0.4", "threshold_0.5", "threshold_0.6", "legacy")
THRESHOLD_BY_MODE = {
    "threshold_0.4": 0.4,
    "threshold_0.5": 0.5,
    "threshold_0.6": 0.6,
}

ANSWERABILITY_BY_GRADE = {
    "yes": "answerable",
    "partial": "partially_answerable",
    "no": "not_answerable",
}

# 提示词必须包含“检索质量评估员”标记：real_eval 的调用阶段分类
# （classify_llm_call_kind）与测试 FakeLLM 都按该标记识别 grade 调用。
GRADE_PROMPT_MARKER = "检索质量评估员"

_LEGACY_TOKEN_RE = re.compile(r"^[{}\[\]\"'`\s]*(yes|no|partial)[{}.。\s\"'`]*$", re.IGNORECASE)
_EVIDENCE_REF_RE = re.compile(r"证据\s*(\d+)|(\d+)")


@dataclass(frozen=True)
class FactJudgment:
    """逐事实判定结果（校验/降级后）。"""

    fact: str
    verdict: str  # supported | missing | conflict（降级后生效值）
    raw_verdict: str
    is_critical: bool
    is_decisive: bool
    evidence_sources: list[str] = field(default_factory=list)
    reason: str = ""
    downgraded: bool = False
    downgrade_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "fact": self.fact,
            "verdict": self.verdict,
            "raw_verdict": self.raw_verdict,
            "is_critical": self.is_critical,
            "is_decisive": self.is_decisive,
            "evidence_sources": list(self.evidence_sources),
            "reason": self.reason[:300],
            "downgraded": self.downgraded,
            "downgrade_reason": self.downgrade_reason,
        }


@dataclass(frozen=True)
class EvidenceAssessment:
    """一次三态证据门判定的完整结果（可安全对外：不含密钥与系统提示）。"""

    grade: str  # yes | partial | no
    mode: str
    coverage: float | None  # supported/total；不可解析输出为 None
    coverage_source: str | None  # facts | legacy_token | None
    facts: tuple[FactJudgment, ...] = ()
    gaps: tuple[str, ...] = ()  # missing/conflict 的事实文本
    decisive_supported: bool = False
    has_conflict: bool = False
    parse_ok: bool = True
    parse_error: str | None = None
    legacy_token: str | None = None

    @property
    def answerability(self) -> str:
        return ANSWERABILITY_BY_GRADE.get(self.grade, "not_answerable")

    def supported_sources(self) -> list[str]:
        """supported 事实实际引用的来源文件（保持出现顺序、去重）。"""

        out: list[str] = []
        for fact in self.facts:
            if fact.verdict != "supported":
                continue
            for source in fact.evidence_sources:
                if source not in out:
                    out.append(source)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "grade": self.grade,
            "mode": self.mode,
            "answerability": self.answerability,
            "evidence_coverage": self.coverage,
            "coverage_source": self.coverage_source,
            "evidence_gaps": list(self.gaps),
            "decisive_supported": self.decisive_supported,
            "has_conflict": self.has_conflict,
            "parse_ok": self.parse_ok,
            "parse_error": self.parse_error,
            "legacy_token": self.legacy_token,
            "fact_judgments": [fact.to_dict() for fact in self.facts],
        }


def _clean_text(value: Any, limit: int = 500) -> str:
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    return text[:limit]


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "是", "1"}:
            return True
        if lowered in {"false", "no", "否", "0"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _resolve_evidence_refs(
    raw_refs: Any,
    *,
    evidence_sources: Sequence[str],
    sources_by_index: Mapping[int, str],
) -> tuple[list[str], list[str]]:
    """把模型给出的证据引用（编号/来源文件名）映射为实际来源文件。

    返回 (有效来源列表, 无效引用原文列表)。引用必须是本次检索实际
    存在的证据；无法映射的引用一律视为无效（防编造证据引用）。
    """

    valid: list[str] = []
    invalid: list[str] = []
    if raw_refs is None:
        return valid, invalid
    refs = raw_refs if isinstance(raw_refs, (list, tuple)) else [raw_refs]
    for ref in refs:
        text = _clean_text(ref, limit=120)
        if not text:
            continue
        resolved: str | None = None
        match = _EVIDENCE_REF_RE.fullmatch(text)
        if match:
            index = int(match.group(1) or match.group(2))
            resolved = sources_by_index.get(index)
        elif text in evidence_sources:
            resolved = text
        else:
            # 容忍带序号前缀的写法，如“证据1（检索算法.md）”：提取编号。
            loose = re.search(r"证据\s*(\d+)", text)
            if loose:
                resolved = sources_by_index.get(int(loose.group(1)))
        if resolved:
            if resolved not in valid:
                valid.append(resolved)
        else:
            invalid.append(text)
    return valid, invalid


def _effective_decisive(facts: Sequence[FactJudgment]) -> list[FactJudgment]:
    """生效决定性事实集合：显式 is_decisive 优先，其次 is_critical，再其次全部。"""

    decisive = [fact for fact in facts if fact.is_decisive]
    if decisive:
        return decisive
    critical = [fact for fact in facts if fact.is_critical]
    if critical:
        return critical
    return list(facts)


def decide_grade(facts: Sequence[FactJudgment], mode: str) -> tuple[str, float | None, bool, bool]:
    """确定性决策：返回 (grade, coverage, decisive_supported, has_conflict)。"""

    if mode not in GATE_MODES:
        raise ValueError(f"未知 evidence gate mode: {mode!r}，只能是 {GATE_MODES}")
    fact_list = list(facts)
    if not fact_list:
        return "no", None, False, False
    supported = sum(1 for fact in fact_list if fact.verdict == "supported")
    coverage = supported / len(fact_list)
    decisive = _effective_decisive(fact_list)
    decisive_supported = bool(decisive) and all(f.verdict == "supported" for f in decisive)
    has_conflict = any(f.verdict == "conflict" for f in fact_list)

    if mode == "legacy":
        # 二元基线：全部必要事实有直接证据才放行（复刻旧门禁语义）。
        return ("yes" if coverage >= 1.0 else "no"), coverage, decisive_supported, has_conflict

    threshold = THRESHOLD_BY_MODE.get(mode)
    if threshold is not None:
        # 纯覆盖率候选：不看决定性/冲突，仅作对照（其缺陷在对照评测中量化）。
        if coverage >= 1.0:
            return "yes", coverage, decisive_supported, has_conflict
        if coverage >= threshold:
            return "partial", coverage, decisive_supported, has_conflict
        return "no", coverage, decisive_supported, has_conflict

    # gap_aware：不依赖固定数值阈值，看关键缺口与冲突。
    if any(f.verdict == "conflict" for f in decisive):
        return "no", coverage, decisive_supported, has_conflict
    if not decisive_supported:
        # 决定性结论缺失（即使覆盖率达标）不能答：避免无据补全关键结论。
        return "no", coverage, decisive_supported, has_conflict
    if supported == len(fact_list):
        return "yes", coverage, decisive_supported, has_conflict
    if supported >= 1:
        return "partial", coverage, decisive_supported, has_conflict
    return "no", coverage, decisive_supported, has_conflict


def _legacy_assessment(token: str, retrieved_sources: Sequence[str], mode: str) -> EvidenceAssessment:
    """旧式单 token 输出兼容：合成最小事实集并明确标记来源。"""

    token = token.lower()
    sources = [str(s) for s in retrieved_sources if str(s)]
    if token == "yes":
        facts = (
            FactJudgment(
                fact="（旧式判定：模型以单 token yes 表示证据足够）",
                verdict="supported",
                raw_verdict="supported",
                is_critical=True,
                is_decisive=True,
                evidence_sources=sources[:1],
                reason="门禁输出为旧式单 token yes，未提供逐事实明细",
            ),
        )
    elif token == "no":
        facts = (
            FactJudgment(
                fact="（旧式判定：模型以单 token no 表示证据不足）",
                verdict="missing",
                raw_verdict="missing",
                is_critical=True,
                is_decisive=True,
                evidence_sources=[],
                reason="门禁输出为旧式单 token no",
            ),
        )
    else:  # partial
        facts = (
            FactJudgment(
                fact="（旧式判定：模型以单 token partial 表示部分证据可用）",
                verdict="supported",
                raw_verdict="supported",
                is_critical=True,
                is_decisive=True,
                evidence_sources=sources[:1],
                reason="门禁输出为旧式单 token partial，未提供逐事实明细",
            ),
            FactJudgment(
                fact="（旧式 partial 的缺口部分，明细未提供）",
                verdict="missing",
                raw_verdict="missing",
                is_critical=True,
                is_decisive=False,
                evidence_sources=[],
                reason="旧式 partial 无逐事实缺口明细",
            ),
        )
    # legacy 模式下旧 token 直接对应二元结论；其余模式对合成事实跑同一规则，
    # 保证三态语义一致（partial token 在 gap_aware 下得到 partial）。
    grade, coverage, decisive_supported, has_conflict = decide_grade(facts, mode)
    gaps = tuple(f.fact for f in facts if f.verdict != "supported")
    return EvidenceAssessment(
        grade=grade,
        mode=mode,
        coverage=coverage,
        coverage_source="legacy_token",
        facts=facts,
        gaps=gaps,
        decisive_supported=decisive_supported,
        has_conflict=has_conflict,
        parse_ok=False,
        parse_error="legacy_token_fallback",
        legacy_token=token,
    )


def assess_evidence(
    raw: str,
    *,
    retrieved_sources: Sequence[str],
    mode: str,
) -> EvidenceAssessment:
    """解析模型门禁输出并给出三态判定（解析失败 fail-closed 拒答）。"""

    if mode not in GATE_MODES:
        raise ValueError(f"未知 evidence gate mode: {mode!r}，只能是 {GATE_MODES}")
    sources_by_index = {
        index: str(source)
        for index, source in enumerate(retrieved_sources, start=1)
        if str(source)
    }
    source_set = {str(s) for s in retrieved_sources if str(s)}
    text = str(raw or "").strip()

    payload: dict[str, Any] | None = None
    parse_error: str | None = None
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
        except ValueError as exc:
            parse_error = f"invalid_json: {exc}"
        else:
            if isinstance(parsed, dict) and isinstance(parsed.get("facts"), list):
                payload = parsed
            else:
                parse_error = "missing_facts_list"
    else:
        parse_error = "no_json_object"

    if payload is None:
        legacy_match = _LEGACY_TOKEN_RE.match(text)
        if legacy_match:
            return _legacy_assessment(legacy_match.group(1).lower(), retrieved_sources, mode)
        return EvidenceAssessment(
            grade="no",
            mode=mode,
            coverage=None,
            coverage_source=None,
            facts=(),
            gaps=(),
            decisive_supported=False,
            has_conflict=False,
            parse_ok=False,
            parse_error=parse_error or "invalid_gate_output",
        )

    facts: list[FactJudgment] = []
    for item in payload.get("facts", []):
        if not isinstance(item, Mapping):
            continue
        fact_text = _clean_text(item.get("fact"), limit=500)
        if not fact_text:
            continue
        raw_verdict = _clean_text(item.get("verdict"), limit=40).lower()
        verdict = raw_verdict if raw_verdict in VERDICT_VALUES else "missing"
        downgraded = raw_verdict not in VERDICT_VALUES
        downgrade_reason: str | None = "invalid_verdict" if downgraded else None
        is_critical = _as_bool(item.get("is_critical"), default=True)
        is_decisive = _as_bool(item.get("is_decisive"), default=False)
        valid_sources, invalid_refs = _resolve_evidence_refs(
            item.get("evidence"),
            evidence_sources=source_set,
            sources_by_index=sources_by_index,
        )
        if verdict == "supported" and not valid_sources:
            # 直接证据要求：supported 必须引用本次检索中实际存在的证据；
            # 只有主题相似/背景描述、引用编造或未引用时，一律降级为 missing。
            verdict = "missing"
            downgraded = True
            downgrade_reason = (
                "evidence_not_in_retrieved" if invalid_refs else "supported_without_evidence"
            )
            valid_sources = []
        facts.append(
            FactJudgment(
                fact=fact_text,
                verdict=verdict,
                raw_verdict=raw_verdict or "missing",
                is_critical=is_critical,
                is_decisive=is_decisive,
                evidence_sources=valid_sources,
                reason=_clean_text(item.get("reason"), limit=300),
                downgraded=bool(downgraded),
                downgrade_reason=downgrade_reason,
            )
        )

    if not facts:
        return EvidenceAssessment(
            grade="no",
            mode=mode,
            coverage=None,
            coverage_source=None,
            facts=(),
            gaps=(),
            decisive_supported=False,
            has_conflict=False,
            parse_ok=False,
            parse_error="empty_facts",
        )

    grade, coverage, decisive_supported, has_conflict = decide_grade(facts, mode)
    gaps = tuple(f.fact for f in facts if f.verdict != "supported")
    return EvidenceAssessment(
        grade=grade,
        mode=mode,
        coverage=coverage,
        coverage_source="facts",
        facts=tuple(facts),
        gaps=gaps,
        decisive_supported=decisive_supported,
        has_conflict=has_conflict,
        parse_ok=True,
        parse_error=None,
    )


def build_grade_prompt(question: str, evidence_blocks: Sequence[Mapping[str, Any]]) -> str:
    """构造逐事实证据门提示词（证据带编号，供模型引用实际检索证据）。"""

    blocks_text: list[str] = []
    for index, block in enumerate(evidence_blocks, start=1):
        source = str(block.get("source", "")).strip()
        content = str(block.get("content", "")).strip()
        blocks_text.append(f"【证据{index}·来源：{source}】\n{content}")
    context = "\n\n".join(blocks_text) if blocks_text else "（无检索证据）"
    return f"""
                你是检索质量评估员，下面是用户问题和检索到的知识内容。请按“必要事实”逐条判定证据覆盖情况：
                1. 先把回答这个问题所需的必要事实拆解出来（每条一个可核查的事实或结论）；
                2. 对每条事实逐一判定 verdict：
                   - supported：证据中存在直接支持该事实的原文内容（只写主题相似、背景介绍不算支持）；
                   - missing：证据中没有支持该事实的直接内容；
                   - conflict：证据之间或证据与该事实相互矛盾、无法同时成立；
                3. is_decisive=true 表示决定性结论（问题成立的关键结论，缺失它回答就会误导或无意义），
                   每题至少标 1 条；is_critical=true 表示该事实是完整回答不可缺少的必要事实；
                4. supported 的事实必须在 evidence 中引用实际证据编号（如“证据1”）；
                只输出一个 JSON 对象，不要输出任何额外文字：
                {{"facts":[{{"fact":"必要事实文本","verdict":"supported|missing|conflict","is_critical":true,"is_decisive":false,"evidence":["证据1"],"reason":"一句话判定理由"}}]}}
                知识内容：
                    {context}
                问题：
                    {question}
                """


def build_partial_answer_prompt(
    question: str, context: str, gaps: Sequence[str]
) -> str:
    """部分回答提示：只答有据部分，明确声明缺口，不补全推测。"""

    gap_text = "；".join(str(gap) for gap in gaps) if gaps else "部分问题所需信息"
    return f"""
                    你是知识库问答助手。下面的检索证据只能回答问题的一部分，请根据下面的内容或者知识，
                    只认真回答有直接证据支持的那部分内容，并在回答中明确指出下列缺失/不确定的内容，
                    说明笔记未覆盖、无法确定，不得把未知内容补成推测或常识性补充。
                    回答结束时单独列出“参考来源”，只写你实际引用的文件名。
                    如果你实际能回答的部分也没有可靠根据，请直接回答“笔记里没有相关内容”，且不要输出参考来源。
                    绝对不准捏造内容。

                    已知缺口（必须在回答中声明）：
                    {gap_text}

                    知识内容：
                    {context}

                    问题：
                    {question}
                    """


__all__ = [
    "ANSWERABILITY_BY_GRADE",
    "GATE_MODES",
    "GRADE_VALUES",
    "THRESHOLD_BY_MODE",
    "VERDICT_VALUES",
    "EvidenceAssessment",
    "FactJudgment",
    "assess_evidence",
    "build_grade_prompt",
    "build_partial_answer_prompt",
    "decide_grade",
]
