"""第七阶段 necessity 证据门测试（预登记见 eval/PHASE7_GATE_PLAN.md §2/§3）。

覆盖：标准 partial（两核心子目标一有据一缺失）、安全否决反例（无 core 支持、
core 冲突、仅无关事实支持、supported 无证据引用降级）、冲突分级、
background 口径、向后兼容回退、prompt 风格、经 RAGService 的端到端流，
以及 phase7 dev/acceptance 题集合法性（分母/子类/必要性标注）。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from llm_compass.config import GATE_MODE_VALUES
from llm_compass.evidence_gate import (
    assess_evidence,
    build_grade_prompt,
    verify_partial_answer,
)
from llm_compass.eval_schema import (
    validate_governed_questions,
    validate_necessary_facts,
)
from tests.helpers import FakeLLM, open_service

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ["alpha.md", "beta.md", "gamma.md"]
ALL_NECESSITY_MODES = (
    "necessity_v1",
    "necessity_v1_strict",
    "necessity_v1_bg_gap",
    "necessity_v1_all_core",
)


def _fact(
    text: str,
    verdict: str,
    *,
    necessity: str = "core",
    decisive: bool = False,
    evidence=None,
    critical: bool = True,
) -> dict:
    return {
        "fact": text,
        "verdict": verdict,
        "necessity": necessity,
        "is_critical": critical,
        "is_decisive": decisive,
        "evidence": evidence or [],
        "reason": "测试判定",
    }


def _assess(facts: list[dict], mode: str):
    raw = json.dumps({"facts": facts}, ensure_ascii=False)
    return assess_evidence(raw, retrieved_sources=SOURCES, mode=mode)


# ---------------------------------------------------------------------------
# 标准 partial 与 phase6 根因复现（场景 B）
# ---------------------------------------------------------------------------


def test_two_core_subgoals_one_supported_is_partial_under_necessity():
    """s08/s10/s11 型标准 partial：第一子目标有据、第二子目标缺关键数字。"""

    facts = [
        _fact("子目标一有直接证据", "supported", evidence=["证据1"]),
        _fact("子目标二关键数字是多少", "missing"),
    ]
    result = _assess(facts, "necessity_v1")
    assert result.grade == "partial"
    assert result.gate_version == "v2-necessity"
    assert result.decision_reason == "core_supported_with_gaps"
    assert result.core_coverage == 0.5
    assert result.gaps == ("子目标二关键数字是多少",)
    assert result.facts[0].necessity == "core"

    # 同一事实形态在旧语义下（两子目标都标 decisive）被 gap_aware 全拒——根因复现。
    legacy_facts = [
        {**facts[0], "is_decisive": True},
        {**facts[1], "is_decisive": True},
    ]
    assert _assess(legacy_facts, "gap_aware").grade == "no"


def test_all_core_variant_refuses_partial_core_gap():
    """C6 保守变体：任一 core 缺失即拒答（预登记的下界候选）。"""

    facts = [
        _fact("子目标一有据", "supported", evidence=["证据1"]),
        _fact("子目标二缺失", "missing"),
    ]
    result = _assess(facts, "necessity_v1_all_core")
    assert result.grade == "no"
    assert result.decision_reason == "not_all_core_supported"


# ---------------------------------------------------------------------------
# 安全否决反例（场景 D/E/F/I 与无证据降级）
# ---------------------------------------------------------------------------


def test_single_core_missing_with_background_supported_refuses():
    facts = [
        _fact("唯一核心答案缺失", "missing"),
        _fact("背景信息有据", "supported", necessity="background", evidence=["证据1"]),
    ]
    for mode in ALL_NECESSITY_MODES:
        result = _assess(facts, mode)
        assert result.grade == "no", mode
        assert result.decision_reason == "core_missing_all", mode


def test_no_evidence_at_all_refuses():
    facts = [_fact("核心一", "missing"), _fact("核心二", "missing")]
    for mode in ALL_NECESSITY_MODES:
        assert _assess(facts, mode).grade == "no", mode


def test_core_conflict_refuses_even_with_other_core_supported():
    facts = [
        _fact("核心一有据", "supported", evidence=["证据1"]),
        _fact("核心二证据冲突", "conflict"),
    ]
    for mode in ALL_NECESSITY_MODES:
        result = _assess(facts, mode)
        assert result.grade == "no", mode
        assert result.decision_reason == "core_conflict", mode


def test_only_irrelevant_supported_refuses():
    facts = [
        _fact("核心答案缺失", "missing"),
        _fact("无关内容有据", "supported", necessity="irrelevant", evidence=["证据1"]),
    ]
    result = _assess(facts, "necessity_v1")
    assert result.grade == "no"
    assert result.necessity_counts["irrelevant"] == 1


def test_supported_without_valid_evidence_downgraded_and_refuses():
    """唯一 core 自称 supported 但引用编造证据 → 降级 missing → 拒答。"""

    facts = [_fact("核心结论", "supported", evidence=["证据99"])]
    result = _assess(facts, "necessity_v1")
    assert result.grade == "no"
    assert result.facts[0].verdict == "missing"
    assert result.facts[0].downgraded is True


def test_no_core_facts_refuses():
    facts = [_fact("支撑细节有据", "supported", necessity="supporting", evidence=["证据1"])]
    result = _assess(facts, "necessity_v1")
    assert result.grade == "no"
    assert result.decision_reason == "no_core_facts"


# ---------------------------------------------------------------------------
# 冲突与背景分级（场景 G/H/J）、完整回答（A）与支撑缺失（C/K）
# ---------------------------------------------------------------------------


def test_all_supported_is_yes():
    facts = [
        _fact("核心一", "supported", evidence=["证据1"]),
        _fact("支撑细节", "supported", necessity="supporting", evidence=["beta.md"]),
    ]
    result = _assess(facts, "necessity_v1")
    assert result.grade == "yes"
    assert result.coverage == 1.0
    assert result.gaps == ()


def test_supporting_missing_is_partial():
    facts = [
        _fact("核心结论", "supported", evidence=["证据1"]),
        _fact("限定条件缺失", "missing", necessity="supporting"),
    ]
    result = _assess(facts, "necessity_v1")
    assert result.grade == "partial"
    assert result.gaps == ("限定条件缺失",)


def test_supporting_conflict_partial_in_v1_but_no_in_strict():
    facts = [
        _fact("核心结论", "supported", evidence=["证据1"]),
        _fact("支撑细节冲突", "conflict", necessity="supporting"),
    ]
    base = _assess(facts, "necessity_v1")
    assert base.grade == "partial"
    assert base.gaps == ("支撑细节冲突",)
    strict = _assess(facts, "necessity_v1_strict")
    assert strict.grade == "no"
    assert strict.decision_reason == "strict_conflict"


def test_background_missing_yes_in_v1_partial_in_bg_gap_variant():
    facts = [
        _fact("核心结论", "supported", evidence=["证据1"]),
        _fact("背景信息缺失", "missing", necessity="background"),
    ]
    assert _assess(facts, "necessity_v1").grade == "yes"
    bg_variant = _assess(facts, "necessity_v1_bg_gap")
    assert bg_variant.grade == "partial"
    assert bg_variant.gaps == ("背景信息缺失",)


# ---------------------------------------------------------------------------
# 向后兼容：旧输出无 necessity、中文别名、未知值、legacy token
# ---------------------------------------------------------------------------


def test_missing_necessity_derived_from_legacy_flags():
    facts = [
        {
            "fact": "决定性结论",
            "verdict": "supported",
            "is_critical": True,
            "is_decisive": True,
            "evidence": ["证据1"],
            "reason": "x",
        },
        {
            "fact": "细节缺失",
            "verdict": "missing",
            "is_critical": True,
            "is_decisive": False,
            "evidence": [],
            "reason": "x",
        },
    ]
    result = _assess(facts, "necessity_v1")
    assert [f.necessity for f in result.facts] == ["core", "supporting"]
    assert result.grade == "partial"


def test_chinese_necessity_aliases_and_unknown_fallback():
    facts = [
        _fact("核心结论", "supported", necessity="核心", evidence=["证据1"]),
        _fact("背景细节", "missing", necessity="banana", critical=False),
    ]
    result = _assess(facts, "necessity_v1")
    assert result.facts[0].necessity == "core"
    # 未知值回退旧标志：非 critical 且非 decisive → background，不进缺口。
    assert result.facts[1].necessity == "background"
    assert result.grade == "yes"


@pytest.mark.parametrize(
    "token, expected",
    [("yes", "yes"), ("partial", "partial"), ("no", "no")],
)
def test_legacy_token_compat_under_necessity_mode(token, expected):
    result = assess_evidence(token, retrieved_sources=SOURCES, mode="necessity_v1")
    assert result.grade == expected
    assert result.coverage_source == "legacy_token"
    assert result.gate_version == "v2-necessity"


def test_old_modes_keep_v1_gate_version_and_old_prompt():
    for mode in ("gap_aware", "legacy", "threshold_0.5"):
        result = _assess([_fact("核心", "supported", evidence=["证据1"])], mode)
        assert result.gate_version == "v1", mode
    prompt = build_grade_prompt("问题？", [{"source": "a.md", "content": "x"}], style="legacy")
    assert "每题至少标 1 条" in prompt


# ---------------------------------------------------------------------------
# Prompt 风格
# ---------------------------------------------------------------------------


def test_grade_prompt_styles():
    blocks = [{"source": "a.md", "content": "证据内容"}]
    necessity_prompt = build_grade_prompt("问题？", blocks, style="necessity")
    assert "检索质量评估员" in necessity_prompt
    assert "necessity" in necessity_prompt
    assert "每个被问到的子问题至少要有 1 条 core" in necessity_prompt
    fixed_prompt = build_grade_prompt("问题？", blocks, style="fixed")
    assert "恰好标 1 条" in fixed_prompt
    with pytest.raises(ValueError):
        build_grade_prompt("问题？", blocks, style="unknown")


def test_new_modes_registered_in_config_values():
    for mode in ALL_NECESSITY_MODES + ("gap_aware_promptfix",):
        assert mode in GATE_MODE_VALUES


# ---------------------------------------------------------------------------
# 泄漏探针（场景 L）：部分回答缺口句不得带无据数字（既有校验回归）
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
# 经 RAGService 端到端：necessity 模式的 partial 流与安全拒绝流
# ---------------------------------------------------------------------------


def test_service_necessity_partial_flow(sample_settings):
    grade_json = json.dumps(
        {
            "facts": [
                {
                    "fact": "子目标一有直接证据",
                    "verdict": "supported",
                    "necessity": "core",
                    "is_critical": True,
                    "is_decisive": False,
                    "evidence": ["证据1"],
                    "reason": "x",
                },
                {
                    "fact": "子目标二关键数字",
                    "verdict": "missing",
                    "necessity": "core",
                    "is_critical": True,
                    "is_decisive": False,
                    "evidence": [],
                    "reason": "x",
                },
            ]
        },
        ensure_ascii=False,
    )
    settings = replace(sample_settings, evidence_gate_mode="necessity_v1")
    llm = FakeLLM(
        route="notes",
        grade=grade_json,
        answer_sequence=["子目标一的结论如上。子目标二关键数字笔记未提及，无法确定。\n\n参考来源：alpha.md"],
    )
    with open_service(settings, llm=llm) as service:
        result = service.ask("两个子目标都问的问题？")
    assert result.grade == "partial"
    assert result.outcome == "partial_answer"
    assert result.code == "OK"
    assert result.evidence_gaps == ["子目标二关键数字"]
    assert result.fact_judgments[0]["necessity"] == "core"
    grade_prompts = [c for c in llm.calls if "检索质量评估员" in c]
    assert grade_prompts and "necessity" in grade_prompts[0]


def test_service_necessity_core_missing_refuses_without_generation(sample_settings):
    grade_json = json.dumps(
        {
            "facts": [
                {
                    "fact": "唯一核心缺失",
                    "verdict": "missing",
                    "necessity": "core",
                    "is_critical": True,
                    "is_decisive": False,
                    "evidence": [],
                    "reason": "x",
                },
                {
                    "fact": "背景有据",
                    "verdict": "supported",
                    "necessity": "background",
                    "is_critical": False,
                    "is_decisive": False,
                    "evidence": ["证据1"],
                    "reason": "x",
                },
            ]
        },
        ensure_ascii=False,
    )
    settings = replace(sample_settings, evidence_gate_mode="necessity_v1")
    llm = FakeLLM(route="notes", grade=grade_json)
    with open_service(settings, llm=llm) as service:
        result = service.ask("只有背景有据的问题？")
    assert result.grade == "no"
    assert result.outcome == "no_answer"
    assert "answer" not in llm.kinds


# ---------------------------------------------------------------------------
# phase7 题集合法性
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    ["questions_phase7_dev.json", "questions_phase7_acceptance.json"],
)
def test_phase7_sets_are_valid_with_fixed_denominators(filename):
    payload = json.loads((ROOT / "eval" / filename).read_text(encoding="utf-8"))
    items = payload["questions"]
    assert validate_governed_questions(items, ROOT / "notes") == []
    assert validate_necessary_facts(items, ROOT / "notes") == []
    counts = {"answerable": 0, "partial": 0, "unanswerable": 0}
    subtypes = {"partial_noncore": 0, "partial_core_detail": 0}
    for item in items:
        counts[item["answerability"]] += 1
        assert item["review_status"] == "machine_reviewed"
        assert item["split"] == "dev"
        for fact in item["necessary_facts"]:
            assert fact["necessity"] in ("core", "supporting", "background")
        if item["answerability"] == "partial":
            basis = item["answerability_basis"]
            for subtype in subtypes:
                if subtype in basis:
                    subtypes[subtype] += 1
    assert counts == {"answerable": 4, "partial": 5, "unanswerable": 3}
    assert subtypes == {"partial_noncore": 2, "partial_core_detail": 3}
