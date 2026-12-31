"""第八阶段子目标级证据门测试（预登记见 eval/PHASE8_GATE_PLAN.md §8 探针 P1–P16）。

覆盖：逐子目标状态机聚合（全支持/部分支持/冲突子目标/背景不参与）、
chunk_id 归属与连续 span 校验、跨 chunk 引用、数字/实体可机检约束、
同槽位冲突检出、整输出无效（解析失败/非法顶层字段/无必要子目标/超上限）、
strict 模式整输出作废、经 RAGService 的端到端 partial 与回退旧门、
标注调用异常回退、同步/流式一致性，以及 phase8 两套题集合法性。
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from llm_compass.config import GATE_MODE_VALUES
from llm_compass.evidence_gate import (
    assess_subgoals,
    build_subgoal_prompt,
    verify_partial_answer,
)
from llm_compass.eval_schema import (
    validate_governed_questions,
    validate_necessary_facts,
)
from tests.helpers import open_service

ROOT = Path(__file__).resolve().parent.parent

BLOCKS = [
    {
        "source": "alpha.md",
        "content": "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。RRF 的 k 论文经验值是 60。",
        "chunk_id": "chunk-alpha-1",
    },
    {
        "source": "beta.md",
        "content": "Chroma 默认距离函数是 L2。HNSW 的 M 是 16，construction_ef 是 100。",
        "chunk_id": "chunk-beta-1",
    },
]


def _subgoal(
    subgoal_id: str,
    text: str,
    *,
    slot: str = "b默认值",
    scope: str = "BM25 默认值",
    requested_type: str = "number",
    necessity: str = "necessary",
    candidate: str = "",
    status: str = "missing",
    chunk_id: str = "",
    span: str = "",
) -> dict:
    return {
        "subgoal_id": subgoal_id,
        "subgoal_text": text,
        "requested_slot": slot,
        "requested_type": requested_type,
        "requested_scope": scope,
        "necessity": necessity,
        "candidate_answer": candidate,
        "status": status,
        "evidence_chunk_id": chunk_id,
        "evidence_span": span,
        "reason": "测试判定",
    }


def _supported_b(subgoal_id: str = "s1") -> dict:
    return _subgoal(
        subgoal_id,
        "BM25 的 b 默认值是多少",
        candidate="0.75",
        status="supported",
        chunk_id="chunk-alpha-1",
        span="BM25 的 b 参数默认值是 0.75",
    )


def _assess(subgoals: list[dict], mode: str = "subgoal_v1", blocks=BLOCKS):
    raw = json.dumps({"subgoals": subgoals}, ensure_ascii=False)
    return assess_subgoals(raw, evidence_blocks=blocks, mode=mode)


def _detail(result, subgoal_id: str) -> dict:
    for entry in result.subgoal_gate["subgoals"]:
        if entry["subgoal_id"] == subgoal_id:
            return entry
    raise AssertionError(f"subgoal detail not found: {subgoal_id}")


# ---------------------------------------------------------------------------
# P1–P6：逐子目标状态机聚合
# ---------------------------------------------------------------------------


def test_all_necessary_supported_is_yes():
    other = _subgoal(
        "s2",
        "Chroma 默认距离函数是什么",
        slot="距离函数",
        scope="Chroma 创建 collection 时",
        requested_type="entity",
        candidate="L2",
        status="supported",
        chunk_id="chunk-beta-1",
        span="Chroma 默认距离函数是 L2",
    )
    result = _assess([_supported_b(), other])
    assert result.grade == "yes"
    assert result.gate_version == "v3-subgoal"
    assert result.decision_reason == "subgoal_all_supported"
    assert result.coverage == 1.0
    assert result.gaps == ()
    assert result.subgoal_gate["whole_invalid"] is False
    assert result.facts[0].necessity == "core"


def test_one_supported_one_missing_is_partial():
    missing = _subgoal(
        "s2",
        "本项目实测的 BM25 分数最大值是多少",
        slot="实测分数最大值",
        scope="本项目实测",
    )
    result = _assess([_supported_b(), missing])
    assert result.grade == "partial"
    assert result.decision_reason == "subgoal_partial_supported"
    assert result.coverage == 0.5
    assert result.gaps == ("本项目实测的 BM25 分数最大值是多少",)
    assert _detail(result, "s2")["effective_status"] == "missing"


def test_one_supported_one_conflict_is_partial_with_gap_only():
    conflict = _subgoal(
        "s2",
        "冲突子目标的数值是多少",
        slot="hnsw_m",
        scope="Chroma HNSW",
        status="conflict",
    )
    result = _assess([_supported_b(), conflict])
    assert result.grade == "partial"
    assert result.has_conflict is True
    assert result.gaps == ("冲突子目标的数值是多少",)
    assert _detail(result, "s2")["effective_status"] == "conflict"
    # 冲突子目标不得计为 supported 事实（partial 生成不会拿到它）。
    assert result.facts[1].verdict == "conflict"


def test_all_missing_is_no():
    facts = [
        _subgoal("s1", "问题一"),
        _subgoal("s2", "问题二", slot="另一槽位", scope="另一范围"),
    ]
    result = _assess(facts)
    assert result.grade == "no"
    assert result.decision_reason == "subgoal_no_supported"
    assert result.coverage == 0.0


def test_background_missing_does_not_downgrade_yes():
    background = _subgoal(
        "s2",
        "背景细节是多少",
        slot="背景槽位",
        scope="背景范围",
        necessity="background",
    )
    result = _assess([_supported_b(), background])
    assert result.grade == "yes"
    assert result.gaps == ()


def test_only_background_supported_is_no():
    background = _subgoal(
        "s2",
        "背景细节有据",
        slot="距离函数",
        scope="Chroma",
        requested_type="entity",
        necessity="background",
        candidate="L2",
        status="supported",
        chunk_id="chunk-beta-1",
        span="Chroma 默认距离函数是 L2",
    )
    result = _assess([_subgoal("s1", "唯一必要子目标缺失"), background])
    assert result.grade == "no"
    assert result.decision_reason == "subgoal_no_supported"


# ---------------------------------------------------------------------------
# P7–P11：来源/span/类型约束与冲突检出（安全校验）
# ---------------------------------------------------------------------------


def test_span_not_contiguous_downgrades_only_that_subgoal():
    bad = _supported_b("s2")
    bad["subgoal_text"] = "被改写的子目标"
    bad["requested_slot"] = "b改写槽位"
    bad["evidence_span"] = "b 参数默认值大约是 0.75 左右"  # 非原文连续片段
    other = _subgoal(
        "s3",
        "Chroma 默认距离函数是什么",
        slot="距离函数",
        scope="Chroma 创建 collection 时",
        requested_type="entity",
        candidate="L2",
        status="supported",
        chunk_id="chunk-beta-1",
        span="Chroma 默认距离函数是 L2",
    )
    result = _assess([bad, other])
    assert result.grade == "partial"
    assert "span_not_contiguous" in _detail(result, "s2")["validation_errors"]
    assert _detail(result, "s2")["effective_status"] == "missing"


def test_foreign_chunk_id_rejected():
    bad = _supported_b()
    bad["evidence_chunk_id"] = "chunk-not-retrieved"
    result = _assess([bad])
    assert result.grade == "no"
    assert "chunk_not_in_retrieval" in _detail(result, "s1")["validation_errors"]


def test_cross_chunk_span_rejected():
    bad = _supported_b()
    # span 真实存在，但属于 beta chunk 而非所引 alpha chunk（跨 chunk 引用）。
    bad["evidence_span"] = "Chroma 默认距离函数是 L2"
    bad["candidate_answer"] = "L2"
    bad["requested_type"] = "entity"
    result = _assess([bad])
    assert result.grade == "no"
    assert "span_not_contiguous" in _detail(result, "s1")["validation_errors"]


def test_number_candidate_not_in_span_rejected():
    bad = _supported_b()
    bad["candidate_answer"] = "999"
    result = _assess([bad])
    assert result.grade == "no"
    assert "candidate_number_not_in_span" in _detail(result, "s1")["validation_errors"]


def test_number_candidate_unit_mismatch_rejected():
    bad = _supported_b()
    bad["candidate_answer"] = "0.75个"
    result = _assess([bad])
    assert result.grade == "no"
    assert any(
        e.startswith("candidate_unit_not_in_span")
        for e in _detail(result, "s1")["validation_errors"]
    )


def test_entity_candidate_not_in_span_rejected():
    bad = _subgoal(
        "s1",
        "距离函数是什么",
        slot="距离函数",
        scope="Chroma",
        requested_type="entity",
        candidate="CosineXYZ",
        status="supported",
        chunk_id="chunk-beta-1",
        span="Chroma 默认距离函数是 L2",
    )
    result = _assess([bad])
    assert result.grade == "no"
    assert "candidate_not_in_span" in _detail(result, "s1")["validation_errors"]


def test_same_slot_conflicting_candidates_both_invalid():
    first = _subgoal(
        "s1",
        "HNSW 的 M 是多少",
        slot="hnsw_m",
        scope="Chroma HNSW 默认值",
        candidate="16",
        status="supported",
        chunk_id="chunk-beta-1",
        span="HNSW 的 M 是 16，construction_ef 是 100",
    )
    second = _subgoal(
        "s2",
        "HNSW 的 M 是多少（另一标注）",
        slot="hnsw_m",
        scope="Chroma HNSW 默认值",
        candidate="100",
        status="supported",
        chunk_id="chunk-beta-1",
        span="HNSW 的 M 是 16，construction_ef 是 100",
    )
    result = _assess([first, second])
    assert result.grade == "no"
    for sid in ("s1", "s2"):
        assert "duplicate_conflicting_subgoal" in _detail(result, sid)["validation_errors"]


def test_exact_duplicate_subgoal_deduped():
    result = _assess([_supported_b("s1"), _supported_b("s2")])
    # 内容完全一致（仅 id 不同）→ 只保留一条聚合，另一条标 dropped。
    assert result.grade == "yes"
    assert result.coverage == 1.0
    dropped = [e for e in result.subgoal_gate["subgoals"] if e["dropped"]]
    assert len(dropped) == 1


def test_missing_with_candidate_is_ignored_not_supported():
    entry = _subgoal("s1", "缺失子目标", candidate="42")
    result = _assess([entry])
    assert result.grade == "no"
    detail = _detail(result, "s1")
    assert detail["candidate_ignored"] is True
    assert detail["validation_errors"] == []


# ---------------------------------------------------------------------------
# P12/P13/P15：整输出无效与 strict 对照
# ---------------------------------------------------------------------------


def test_parse_failure_is_whole_invalid():
    result = assess_subgoals("不是 JSON", evidence_blocks=BLOCKS, mode="subgoal_v1")
    assert result.grade == "no"
    assert result.parse_ok is False
    assert result.subgoal_gate["whole_invalid"] is True
    assert result.subgoal_gate["fallback_reason"].startswith("parse_failed")


def test_illegal_top_level_grade_field_is_whole_invalid():
    raw = json.dumps(
        {"grade": "yes", "subgoals": [_supported_b()]}, ensure_ascii=False
    )
    result = assess_subgoals(raw, evidence_blocks=BLOCKS, mode="subgoal_v1")
    assert result.subgoal_gate["whole_invalid"] is True
    assert "illegal_top_level_fields" in result.subgoal_gate["fallback_reason"]


def test_no_necessary_subgoal_is_whole_invalid():
    background = _subgoal("s1", "只有背景", necessity="background")
    result = _assess([background])
    assert result.subgoal_gate["whole_invalid"] is True
    assert result.subgoal_gate["fallback_reason"] == "no_necessary_subgoals"


def test_too_many_subgoals_is_whole_invalid():
    many = [_subgoal(f"s{i}", f"子目标{i}", slot=f"槽位{i}", scope="范围") for i in range(9)]
    result = _assess(many)
    assert result.subgoal_gate["whole_invalid"] is True
    assert result.subgoal_gate["fallback_reason"] == "too_many_subgoals"


def test_strict_any_validation_error_is_whole_invalid_but_v1_is_not():
    bad = _supported_b()
    bad["candidate_answer"] = "999"
    v1 = _assess([bad], mode="subgoal_v1")
    assert v1.subgoal_gate["whole_invalid"] is False
    assert v1.grade == "no"
    strict = _assess([bad], mode="subgoal_v1_strict")
    assert strict.subgoal_gate["whole_invalid"] is True
    assert strict.subgoal_gate["fallback_reason"] == "strict_validation_failed"
    assert strict.subgoal_gate["strict"] is True


def test_illegal_item_field_is_validation_error():
    bad = _supported_b()
    bad["is_decisive"] = True
    result = _assess([bad])
    assert any(
        e.startswith("illegal_field:") for e in _detail(result, "s1")["validation_errors"]
    )
    assert result.grade == "no"


def test_modes_registered_and_prompt_carries_chunk_ids():
    for mode in ("subgoal_v1", "subgoal_v1_strict"):
        assert mode in GATE_MODE_VALUES
    prompt = build_subgoal_prompt("问题？", BLOCKS)
    assert "检索质量评估员" in prompt
    assert "chunk-alpha-1" in prompt
    assert "不得输出任何放行" in prompt
    # 无 chunk_id 的块由 resolve_chunk_ids 确定性合成并展示。
    bare = build_subgoal_prompt("问题？", [{"source": "a.md", "content": "内容"}])
    assert "compass-chunk-" in bare


# ---------------------------------------------------------------------------
# P14：partial 输出侧泄漏探针回归（既有机制，subgoal 门不绕过）
# ---------------------------------------------------------------------------


def test_partial_leak_probe_still_blocked():
    violations = verify_partial_answer(
        "核心结论成立。缺失的数值是 42，笔记未提及。",
        question="核心结论是什么？缺失的数值是多少？",
        supported_text="核心结论成立",
        gaps=["缺失的数值是多少"],
    )
    assert any(v.startswith("gap_sentence_contains_number") for v in violations)


# ---------------------------------------------------------------------------
# P16：经 RAGService 端到端（partial 只答有据部分、回退旧门、标注异常回退）
# ---------------------------------------------------------------------------


class ScriptedLLM:
    """按 prompt 内容分发：router / 子目标标注 / 旧门 grade / 生成。"""

    def __init__(self, *, annotation=None, grade="yes", answer="根据笔记内容回答。"):
        self.annotation = annotation  # str | Exception | callable(prompt)->str
        self.grade = grade
        self.answer = answer
        self.calls: list[str] = []

    def invoke(self, prompt: str) -> str:
        self.calls.append(prompt)
        if "分支路由决策器" in prompt:
            return "notes"
        if "chunk_id=" in prompt and "subgoals" in prompt:
            if isinstance(self.annotation, BaseException):
                raise self.annotation
            if callable(self.annotation):
                return self.annotation(prompt)
            return str(self.annotation or "{}")
        if "检索质量评估员" in prompt:
            return self.grade
        return self.answer


def _annotation_from_prompt(prompt: str) -> str:
    """从服务拼装的标注 prompt 中动态摘取 chunk_id 与含 0.75 的原文片段。"""

    chunk_match = re.search(r"chunk_id=(\S+?)·", prompt)
    assert chunk_match, "prompt 中应包含 chunk_id"
    span_match = re.search(r"[^\n。]*0\.75[^\n。]*", prompt)
    assert span_match, "prompt 中应包含 0.75 原文"
    span = span_match.group(0)
    return json.dumps(
        {
            "subgoals": [
                {
                    "subgoal_id": "s1",
                    "subgoal_text": "BM25 的 b 参数默认值是多少",
                    "requested_slot": "b默认值",
                    "requested_type": "number",
                    "requested_scope": "BM25 参数默认值",
                    "necessity": "necessary",
                    "candidate_answer": "0.75",
                    "status": "supported",
                    "evidence_chunk_id": chunk_match.group(1),
                    "evidence_span": span,
                    "reason": "原文直接给出",
                },
                {
                    "subgoal_id": "s2",
                    "subgoal_text": "本项目实测的 BM25 分数最大值是多少",
                    "requested_slot": "实测分数最大值",
                    "requested_type": "number",
                    "requested_scope": "本项目实测",
                    "necessity": "necessary",
                    "candidate_answer": "",
                    "status": "missing",
                    "evidence_chunk_id": "",
                    "evidence_span": "",
                    "reason": "证据只有泛化上界描述",
                },
            ]
        },
        ensure_ascii=False,
    )


_GAP_AWARE_YES = json.dumps(
    {
        "facts": [
            {
                "fact": "BM25 的 b 参数默认值是 0.75",
                "verdict": "supported",
                "is_critical": True,
                "is_decisive": True,
                "evidence": ["alpha.md"],
                "reason": "原文直接给出",
            }
        ]
    },
    ensure_ascii=False,
)


def test_service_subgoal_partial_only_answers_supported_part(sample_settings):
    settings = replace(sample_settings, evidence_gate_mode="subgoal_v1")
    llm = ScriptedLLM(
        annotation=_annotation_from_prompt,
        answer=(
            "BM25 的 b 参数默认值是 0.75。"
            "本项目实测的 BM25 分数最大值笔记未提及，无法确定。\n\n参考来源：alpha.md"
        ),
    )
    with open_service(settings, llm=llm) as service:
        result = service.ask("BM25 的 b 默认值是多少？本项目实测的 BM25 分数最大值是多少？")
    assert result.grade == "partial"
    assert result.outcome == "partial_answer"
    assert result.gate_version == "v3-subgoal"
    assert result.subgoal_gate["attempted"] is True
    assert result.subgoal_gate["judged_calls"] == 1
    assert result.subgoal_gate["whole_invalid"] is False
    assert "本项目实测的 BM25 分数最大值是多少" in result.evidence_gaps
    statuses = {e["subgoal_id"]: e["effective_status"] for e in result.subgoal_gate["subgoals"]}
    assert statuses == {"s1": "supported", "s2": "missing"}


def test_service_subgoal_parse_failure_falls_back_to_gap_aware(sample_settings):
    settings = replace(sample_settings, evidence_gate_mode="subgoal_v1")
    llm = ScriptedLLM(annotation="不是 JSON", grade=_GAP_AWARE_YES)
    with open_service(settings, llm=llm) as service:
        result = service.ask("BM25 的 b 默认值是多少？")
    assert result.grade == "yes"
    assert result.gate_version == "v1"
    gate = result.subgoal_gate
    assert gate["whole_invalid"] is True
    assert gate["fallback_reason"].startswith("parse_failed")
    assert gate["fallback_mode"] == "gap_aware"
    assert gate["judged_calls"] == 2


def test_service_subgoal_annotation_timeout_falls_back(sample_settings):
    settings = replace(sample_settings, evidence_gate_mode="subgoal_v1")
    llm = ScriptedLLM(
        annotation=TimeoutError("simulated judge timeout"), grade=_GAP_AWARE_YES
    )
    with open_service(settings, llm=llm) as service:
        result = service.ask("BM25 的 b 默认值是多少？")
    assert result.grade == "yes"
    assert result.subgoal_gate["fallback_reason"] == (
        "annotation_call_failed:TimeoutError"
    )
    assert result.subgoal_gate["judged_calls"] == 2


def test_service_subgoal_partial_stream_and_sync_agree(sample_settings):
    settings = replace(sample_settings, evidence_gate_mode="subgoal_v1")
    answer = (
        "BM25 的 b 参数默认值是 0.75。"
        "本项目实测的 BM25 分数最大值笔记未提及，无法确定。\n\n参考来源：alpha.md"
    )
    question = "BM25 的 b 默认值是多少？本项目实测的 BM25 分数最大值是多少？"
    llm_sync = ScriptedLLM(annotation=_annotation_from_prompt, answer=answer)
    with open_service(settings, llm=llm_sync) as service:
        sync_result = service.ask(question)
    llm_stream = ScriptedLLM(annotation=_annotation_from_prompt, answer=answer)
    with open_service(settings, llm=llm_stream) as service:
        events = list(service.ask_stream(question))
    assert events[-1]["event"] == "final"
    streamed = events[-1]["result"]
    assert streamed["grade"] == sync_result.grade == "partial"
    assert streamed["outcome"] == sync_result.outcome == "partial_answer"
    assert streamed["subgoal_gate"]["judged_calls"] == 1


# ---------------------------------------------------------------------------
# phase8 题集合法性（分母与机器评审标记；详细隔离由构建器校验）
# ---------------------------------------------------------------------------


def test_phase8_sets_valid_with_fixed_denominators():
    for filename in (
        "questions_phase8_dev.json",
        "questions_phase8_acceptance.json",
    ):
        payload = json.loads((ROOT / "eval" / filename).read_text(encoding="utf-8"))
        items = payload["questions"]
        assert validate_governed_questions(items, ROOT / "notes") == []
        assert validate_necessary_facts(items, ROOT / "notes") == []
        counts = {"answerable": 0, "partial": 0, "unanswerable": 0}
        for item in items:
            counts[item["answerability"]] += 1
            assert item["review_status"] == "machine_reviewed"
        assert counts == {"answerable": 5, "partial": 4, "unanswerable": 3}


# ---------------------------------------------------------------------------
# 独立验收修正：real_eval 行投影保留 subgoal_gate，缺明细时 strict 不可重建
# ---------------------------------------------------------------------------


class _JudgeStub:
    def invoke(self, prompt: str) -> str:
        return json.dumps(
            {
                "correctness": "partially_correct",
                "faithfulness": "supported",
                "partial_handling": "appropriate_partial",
                "reason": "只回答了证据覆盖的部分，没有编造缺失部分。",
            },
            ensure_ascii=False,
        )


def test_real_eval_row_preserves_subgoal_gate(sample_settings):
    from llm_compass.real_eval import run_real_evaluation

    settings = replace(sample_settings, evidence_gate_mode="subgoal_v1")
    llm = ScriptedLLM(
        annotation=_annotation_from_prompt,
        answer=(
            "BM25 的 b 参数默认值是 0.75。"
            "本项目实测的 BM25 分数最大值笔记未提及，无法确定。\n\n参考来源：alpha.md"
        ),
    )
    item = {
        "id": "t-subgoal-partial",
        "query": "BM25 的 b 默认值是多少？本项目实测的 BM25 分数最大值是多少？",
        "answerability": "partial",
        "query_type": "partial",
        "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
        "reference_answer": "BM25 的 b 参数默认值是 0.75，本项目实测最大值笔记未提及。",
        "missing_aspects": ["本项目实测的 BM25 分数最大值是多少"],
        "split": "dev",
        "review_status": "machine_reviewed",
        "expected_behavior": "partial_answer",
        "answerability_basis": "只覆盖 b 参数部分。",
    }
    with open_service(settings, llm=llm) as service:
        result = run_real_evaluation(
            service, [item], judge_llm=_JudgeStub(), judge_model="mock-judge"
        )
    row = result["rows"][0]
    subgoal_gate = row["evidence_gate"]["subgoal_gate"]
    assert subgoal_gate["attempted"] is True
    assert subgoal_gate["attempted_gate_version"] == "v3-subgoal"
    assert subgoal_gate["whole_invalid"] is False
    statuses = {
        entry["subgoal_id"]: entry["effective_status"]
        for entry in subgoal_gate["subgoals"]
    }
    assert statuses == {"s1": "supported", "s2": "missing"}
    supported = subgoal_gate["subgoals"][0]
    assert supported["evidence_chunk_id"]
    assert supported["evidence_span"]
    assert supported["validation_errors"] == []


def test_strict_counterfactual_missing_detail_is_not_reconstructable():
    from eval.run_phase8_real_eval import _strict_counterfactual

    missing = _strict_counterfactual({"grade": "yes", "evidence_gate": {}}, "yes")
    assert missing["strict_grade"] is None
    assert "无法重建" in missing["basis"]

    with_errors = _strict_counterfactual(
        {
            "grade": "partial",
            "evidence_gate": {
                "subgoal_gate": {
                    "attempted": True,
                    "whole_invalid": False,
                    "subgoals": [{"validation_errors": ["span_not_contiguous"]}],
                }
            },
        },
        "yes",
    )
    assert with_errors["strict_grade"] == "yes"

    without_errors = _strict_counterfactual(
        {
            "grade": "partial",
            "evidence_gate": {
                "subgoal_gate": {
                    "attempted": True,
                    "whole_invalid": False,
                    "subgoals": [{"validation_errors": []}],
                }
            },
        },
        "yes",
    )
    assert without_errors["strict_grade"] == "partial"
