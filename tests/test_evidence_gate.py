from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api as api_module
from llm_compass.config import Settings, validate_provider_fields
from llm_compass.errors import CompassError
from llm_compass.evidence_gate import (
    assess_evidence,
    build_template_partial_answer,
    decide_grade,
    FactJudgment,
    verify_partial_answer,
)
from llm_compass.real_eval import classify_behavior, summarize_real_rows
from tests.helpers import FakeLLM, close_service, make_service, open_service

SOURCES = ["alpha.md", "beta.md", "gamma.md"]


def _facts_json(facts: list[dict]) -> str:
    return json.dumps({"facts": facts}, ensure_ascii=False)


def _fact(text: str, verdict: str, *, decisive: bool = False, evidence=None, critical: bool = True) -> dict:
    return {
        "fact": text,
        "verdict": verdict,
        "is_critical": critical,
        "is_decisive": decisive,
        "evidence": evidence or [],
        "reason": "测试判定",
    }


# ---------------------------------------------------------------------------
# 解析器 + 决策规则（单元）
# ---------------------------------------------------------------------------


def test_all_supported_is_yes_with_full_coverage():
    raw = _facts_json(
        [
            _fact("结论一", "supported", decisive=True, evidence=["证据1"]),
            _fact("事实二", "supported", evidence=["beta.md"]),
        ]
    )
    result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    assert result.grade == "yes"
    assert result.coverage == 1.0
    assert result.answerability == "answerable"
    assert result.gaps == ()


def test_decisive_supported_with_gap_is_partial():
    raw = _facts_json(
        [
            _fact("决定性结论", "supported", decisive=True, evidence=["证据1"]),
            _fact("次要事实缺失", "missing"),
        ]
    )
    result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    assert result.grade == "partial"
    assert result.coverage == 0.5
    assert result.answerability == "partially_answerable"
    assert result.gaps == ("次要事实缺失",)


def test_coverage_half_but_decisive_missing_cannot_answer():
    """任务口径：0.5 且缺决定性结论不能答——gap_aware 拒答，纯阈值会误放行。"""

    raw = _facts_json(
        [
            _fact("决定性结论缺失", "missing", decisive=True),
            _fact("次要事实有据", "supported", evidence=["证据1"]),
        ]
    )
    gap = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    assert gap.grade == "no"
    assert gap.coverage == 0.5
    assert gap.decisive_supported is False

    thr = assess_evidence(raw, retrieved_sources=SOURCES, mode="threshold_0.5")
    assert thr.grade == "partial"  # 纯覆盖率候选的结构性缺陷（对照用）

    legacy = assess_evidence(raw, retrieved_sources=SOURCES, mode="legacy")
    assert legacy.grade == "no"


def test_threshold_candidates_respect_floors():
    def judgments(supported: int, total: int) -> list[FactJudgment]:
        return [
            FactJudgment(
                fact=f"f{i}",
                verdict="supported" if i < supported else "missing",
                raw_verdict="supported" if i < supported else "missing",
                is_critical=True,
                is_decisive=(i == 0),
                evidence_sources=["alpha.md"] if i < supported else [],
            )
            for i in range(total)
        ]

    # coverage 2/3 ≈ 0.667：0.6 阈值放行 partial，0.5 覆盖率(1/2) 不过 0.6。
    assert decide_grade(judgments(2, 3), "threshold_0.6")[0] == "partial"
    assert decide_grade(judgments(1, 2), "threshold_0.6")[0] == "no"
    assert decide_grade(judgments(1, 2), "threshold_0.4")[0] == "partial"
    assert decide_grade(judgments(3, 3), "threshold_0.6")[0] == "yes"
    assert decide_grade(judgments(0, 2), "threshold_0.4")[0] == "no"
    # gap_aware 不看数值：无决定性事实时退回关键事实，1/3 支持且决定性支持 → partial。
    assert decide_grade(judgments(1, 3), "gap_aware")[0] == "partial"


def test_conflict_on_decisive_blocks_and_nondecisive_conflict_becomes_gap():
    raw_decisive = _facts_json(
        [
            _fact("决定性结论冲突", "conflict", decisive=True, evidence=["证据1"]),
            _fact("其他事实", "supported", evidence=["证据2"]),
        ]
    )
    result = assess_evidence(raw_decisive, retrieved_sources=SOURCES, mode="gap_aware")
    assert result.grade == "no"
    assert result.has_conflict is True

    raw_other = _facts_json(
        [
            _fact("决定性结论", "supported", decisive=True, evidence=["证据1"]),
            _fact("次要事实冲突", "conflict", evidence=["证据2"]),
        ]
    )
    result2 = assess_evidence(raw_other, retrieved_sources=SOURCES, mode="gap_aware")
    assert result2.grade == "partial"
    assert result2.has_conflict is True
    assert "次要事实冲突" in result2.gaps


def test_supported_without_direct_evidence_is_downgraded():
    raw = _facts_json(
        [
            _fact("决定性结论", "supported", decisive=True, evidence=[]),
            _fact("其他事实", "supported", evidence=["证据1"]),
        ]
    )
    result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    decisive = result.facts[0]
    assert decisive.verdict == "missing"
    assert decisive.downgraded is True
    assert decisive.downgrade_reason == "supported_without_evidence"
    assert result.grade == "no"


def test_supported_with_fabricated_evidence_ref_is_downgraded():
    raw = _facts_json(
        [
            _fact("决定性结论", "supported", decisive=True, evidence=["证据9"]),
        ]
    )
    result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    assert result.facts[0].verdict == "missing"
    assert result.facts[0].downgrade_reason == "evidence_not_in_retrieved"
    assert result.grade == "no"

    by_name = _facts_json(
        [_fact("决定性结论", "supported", decisive=True, evidence=["不存在.md"])]
    )
    result2 = assess_evidence(by_name, retrieved_sources=SOURCES, mode="gap_aware")
    assert result2.facts[0].verdict == "missing"


def test_invalid_verdict_is_downgraded_to_missing():
    raw = _facts_json(
        [_fact("决定性结论", "maybe", decisive=True, evidence=["证据1"])]
    )
    result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    assert result.facts[0].verdict == "missing"
    assert result.facts[0].downgrade_reason == "invalid_verdict"
    assert result.grade == "no"


def test_unparseable_output_fails_closed():
    for raw in ("", "我觉得证据挺充分的，应该可以回答", '{"nope": 1}', '{"facts": []}'):
        result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
        assert result.grade == "no", raw
        assert result.coverage is None
        assert result.parse_ok is False
    # 偶然子串不得放行（旧解析 `"yes" in raw` 的缺陷已修复）。
    sneaky = assess_evidence("notyes, definitely not", retrieved_sources=SOURCES, mode="gap_aware")
    assert sneaky.grade == "no"


def test_legacy_single_token_fallback_is_explicit():
    yes = assess_evidence("YES.", retrieved_sources=SOURCES, mode="gap_aware")
    assert yes.grade == "yes"
    assert yes.coverage == 1.0
    assert yes.coverage_source == "legacy_token"
    assert yes.legacy_token == "yes"

    no = assess_evidence("no", retrieved_sources=SOURCES, mode="gap_aware")
    assert no.grade == "no"
    assert no.coverage == 0.0

    partial = assess_evidence("partial", retrieved_sources=SOURCES, mode="gap_aware")
    assert partial.grade == "partial"
    assert partial.coverage == 0.5

    partial_legacy = assess_evidence("partial", retrieved_sources=SOURCES, mode="legacy")
    assert partial_legacy.grade == "no"


def test_json_embedded_in_prose_is_extracted():
    raw = "判定结果如下：\n" + _facts_json(
        [_fact("决定性结论", "supported", decisive=True, evidence=["证据1"])]
    ) + "\n以上。"
    result = assess_evidence(raw, retrieved_sources=SOURCES, mode="gap_aware")
    assert result.grade == "yes"
    assert result.parse_ok is True


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        assess_evidence("yes", retrieved_sources=SOURCES, mode="whatever")
    with pytest.raises(ValueError):
        decide_grade([], "whatever")


# ---------------------------------------------------------------------------
# 配置校验
# ---------------------------------------------------------------------------


def test_gate_mode_invalid_env_raises_config_invalid():
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(
            env={"EMBEDDING_BACKEND": "offline", "EVIDENCE_GATE_MODE": "bogus"},
            require_chat=False,
        )
    assert exc_info.value.code == "CONFIG_INVALID"


def test_gate_mode_default_and_fields_validation():
    settings = Settings.from_env(env={"EMBEDDING_BACKEND": "offline"}, require_chat=False)
    assert settings.evidence_gate_mode == "gap_aware"
    assert settings.public_dict()["evidence_gate_mode"] == "gap_aware"

    bad = replace(Settings.offline(), evidence_gate_mode="nope")
    with pytest.raises(CompassError) as exc_info:
        validate_provider_fields(bad, need_chat=False, need_embedding=False)
    assert exc_info.value.code == "CONFIG_INVALID"


# ---------------------------------------------------------------------------
# 服务集成（FakeLLM 逐事实 JSON）
# ---------------------------------------------------------------------------

PARTIAL_GRADE_JSON = _facts_json(
    [
        _fact("决定性结论有据", "supported", decisive=True, evidence=["证据1"]),
        _fact("另一部分笔记未覆盖", "missing"),
    ]
)
FULL_GRADE_JSON = _facts_json(
    [_fact("决定性结论有据", "supported", decisive=True, evidence=["证据1"])]
)
DECISIVE_MISSING_JSON = _facts_json(
    [
        _fact("决定性结论缺失", "missing", decisive=True),
        _fact("次要事实有据", "supported", evidence=["证据1"]),
    ]
)


def test_service_partial_answer_flow(sample_settings):
    llm = FakeLLM(
        route="notes",
        grade=PARTIAL_GRADE_JSON,
        answer_sequence=["有据部分回答。\n其余部分笔记未提及，无法确定。\n\n参考来源：alpha.md"],
    )
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask("部分问题？")
    assert result.grade == "partial"
    assert result.outcome == "partial_answer"
    assert result.code == "OK"
    assert result.answerability == "partially_answerable"
    assert result.evidence_coverage == 0.5
    assert result.evidence_gaps == ["另一部分笔记未覆盖"]
    assert len(result.fact_judgments) == 2
    assert result.fact_judgments[0]["verdict"] == "supported"
    assert result.fact_judgments[1]["verdict"] == "missing"
    assert result.sources  # 收窄后的有据来源非空
    assert set(result.sources) <= {"alpha.md", "beta.md", "gamma.md"}
    assert llm.kinds == ["router", "grade", "answer"]


def test_service_full_yes_flow_unchanged(sample_settings):
    llm = FakeLLM(route="notes", grade=FULL_GRADE_JSON)
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask("完整问题？")
    assert result.grade == "yes"
    assert result.outcome == "answered"
    assert result.answerability == "answerable"
    assert result.evidence_coverage == 1.0
    assert result.evidence_gaps == []


def test_service_decisive_missing_refuses_under_gap_aware_but_partials_under_threshold(sample_settings):
    with open_service(
        sample_settings, llm=FakeLLM(route="notes", grade=DECISIVE_MISSING_JSON)
    ) as service:
        refused = service.ask("问题？")
    assert refused.grade == "no"
    assert refused.outcome == "no_answer"
    assert refused.code == "INSUFFICIENT_EVIDENCE"
    assert refused.answerability == "not_answerable"

    thr_settings = replace(sample_settings, evidence_gate_mode="threshold_0.5")
    with open_service(
        thr_settings, llm=FakeLLM(route="notes", grade=DECISIVE_MISSING_JSON)
    ) as service:
        partial = service.ask("问题？")
    assert partial.grade == "partial"
    assert partial.outcome == "partial_answer"


def test_service_invalid_gate_output_fails_closed(sample_settings):
    llm = FakeLLM(route="notes", grade="我感觉差不多吧")
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask("问题？")
    assert result.grade == "no"
    assert result.outcome == "no_answer"
    assert result.evidence_coverage is None
    assert "answer" not in llm.kinds


def test_service_chat_route_gate_fields_empty(sample_settings):
    with open_service(sample_settings, llm=FakeLLM(route="chat")) as service:
        result = service.ask("你好")
    assert result.route == "chat"
    assert result.grade is None
    assert result.answerability is None
    assert result.evidence_coverage is None
    assert result.evidence_gaps == []
    assert result.fact_judgments == []


def test_api_partial_response_keeps_old_fields_and_adds_gate_fields(sample_settings):
    service = make_service(
        sample_settings,
        llm=FakeLLM(route="notes", grade=PARTIAL_GRADE_JSON, answer="部分回答。\n\n参考来源：alpha.md"),
    )
    try:
        app = api_module.create_app(service=service)
        with TestClient(app) as client:
            response = client.post("/ask", json={"question": "部分问题？"})
            assert response.status_code == 200
            data = response.json()
            # 旧字段兼容
            assert data["code"] == "OK"
            assert data["outcome"] == "partial_answer"
            assert data["route"] == "notes"
            assert data["grade"] == "partial"
            assert isinstance(data["sources"], list)
            assert isinstance(data["retrieved_count"], int)
            assert data["request_id"]
            # 新字段
            assert data["answerability"] == "partially_answerable"
            assert data["evidence_coverage"] == 0.5
            assert data["evidence_gaps"] == ["另一部分笔记未覆盖"]
            assert len(data["fact_judgments"]) == 2
            # 不泄露密钥/系统提示
            assert "DASHSCOPE" not in str(data)
            assert "检索质量评估员" not in str(data)
    finally:
        close_service(service)


def test_web_page_renders_partial_answer():
    html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text(
        encoding="utf-8"
    )
    assert "partial_answer" in html
    assert "证据覆盖" in html
    assert "template_fallback" in html


# ---------------------------------------------------------------------------
# 验收修正：partial 输出侧校验 / 有界修复 / 模板降级（p13 型泄露回归）
# ---------------------------------------------------------------------------

P13_QUESTION = "k1 是用来控制什么的？Elasticsearch 里 k1 的默认值又是多少？"
P13_SUPPORTED_TEXT = "k1 控制“词频涨到多快就饱和”。典型取值范围 1.2 到 2.0，默认值 1.5。"
P13_GAPS = ["Elasticsearch 中 k1 的默认值是 1.5"]
P13_LEAKY_ANSWER = (
    "k1 是用来控制“词频饱和”的参数，即词频增长时得分贡献何时趋于饱和。\n\n"
    "Elasticsearch 中 k1 的默认值是 1.5 —— 该数值在知识内容中未被提及，"
    "属于已知缺口，笔记未覆盖、无法确定。\n\n"
    "参考来源：检索算法.md"
)
P13_CLEAN_ANSWER = (
    "k1 用来控制词频饱和的速度：k1 越大收益越持续，越小饱和越快。\n"
    "Elasticsearch 中 k1 的默认值笔记未提及，无法确定。\n\n"
    "参考来源：检索算法.md"
)


def test_verify_partial_flags_number_in_gap_declaration():
    """p13 型泄露：缺口声明同句出现无依据数值（迁移归属 1.5）必须拦截。"""

    violations = verify_partial_answer(
        P13_LEAKY_ANSWER,
        question=P13_QUESTION,
        supported_text=P13_SUPPORTED_TEXT,
        gaps=P13_GAPS,
    )
    assert any(v.startswith("gap_sentence_contains_number") for v in violations)
    assert "1.5" in violations[0]


def test_verify_partial_accepts_clean_gap_declaration():
    violations = verify_partial_answer(
        P13_CLEAN_ANSWER,
        question=P13_QUESTION,
        supported_text=P13_SUPPORTED_TEXT,
        gaps=P13_GAPS,
    )
    assert violations == []


def test_verify_partial_flags_fabricated_number_in_supported_part():
    answer = "k1 的默认值是 9.9。\nElasticsearch 的默认值笔记未提及。\n参考来源：检索算法.md"
    violations = verify_partial_answer(
        answer,
        question=P13_QUESTION,
        supported_text=P13_SUPPORTED_TEXT,
        gaps=P13_GAPS,
    )
    assert any(v.startswith("unsupported_number") for v in violations)


def test_verify_partial_allows_number_present_in_supported_evidence():
    answer = "k1 的默认值是 1.5。\nElasticsearch 的默认值笔记未提及，无法确定。"
    violations = verify_partial_answer(
        answer,
        question=P13_QUESTION,
        supported_text=P13_SUPPORTED_TEXT,
        gaps=P13_GAPS,
    )
    assert violations == []


def test_verify_partial_requires_gap_declaration():
    answer = "k1 用来控制词频饱和的速度。"
    violations = verify_partial_answer(
        answer,
        question=P13_QUESTION,
        supported_text=P13_SUPPORTED_TEXT,
        gaps=P13_GAPS,
    )
    assert "gap_not_declared" in violations


def test_template_partial_strips_numbers_from_gap_labels():
    template = build_template_partial_answer(
        [
            {
                "fact": "k1 用来控制词频饱和的速度",
                "evidence_sources": ["检索算法.md"],
            }
        ],
        P13_GAPS,
        ["检索算法.md"],
    )
    assert "1.5" not in template
    assert "k1 用来控制词频饱和的速度" in template
    assert "Elasticsearch 中 k1 的默认值" in template
    assert "笔记未提及" in template
    assert "参考来源：检索算法.md" in template


P13_GRADE_JSON = _facts_json(
    [
        _fact("k1 是用来控制词频饱和的参数", "supported", decisive=True, evidence=["证据1"]),
        _fact("Elasticsearch 中 k1 的默认值是 1.5", "missing"),
    ]
)


def test_service_partial_noncompliant_then_repaired(sample_settings):
    llm = FakeLLM(
        route="notes",
        grade=P13_GRADE_JSON,
        answer_sequence=[P13_LEAKY_ANSWER, P13_CLEAN_ANSWER],
    )
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask(P13_QUESTION)
    assert result.outcome == "partial_answer"
    assert result.answer == P13_CLEAN_ANSWER
    assert result.partial_generation is not None
    assert result.partial_generation["mode"] == "llm_repaired"
    assert result.partial_generation["attempts"] == 2
    assert any(
        v.startswith("gap_sentence_contains_number")
        for v in result.partial_generation["violations"]
    )
    assert llm.kinds == ["router", "grade", "answer", "answer"]


def test_service_partial_persistent_leak_falls_back_to_template(sample_settings):
    llm = FakeLLM(
        route="notes",
        grade=P13_GRADE_JSON,
        answer_sequence=[P13_LEAKY_ANSWER, P13_LEAKY_ANSWER],
    )
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask(P13_QUESTION)
    assert result.outcome == "partial_answer"
    assert result.code == "OK"
    assert result.partial_generation is not None
    assert result.partial_generation["mode"] == "template_fallback"
    assert result.partial_generation["attempts"] == 2
    # 模板只剩有据事实与剥离数值后的缺失项：无依据的 1.5 不得出现。
    assert "1.5" not in result.answer
    assert "k1 是用来控制词频饱和的参数" in result.answer
    assert "Elasticsearch 中 k1 的默认值" in result.answer
    assert result.sources


def test_service_partial_clean_first_try_is_verified(sample_settings):
    llm = FakeLLM(route="notes", grade=P13_GRADE_JSON, answer_sequence=[P13_CLEAN_ANSWER])
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask(P13_QUESTION)
    assert result.partial_generation["mode"] == "llm_verified"
    assert result.partial_generation["attempts"] == 1
    assert result.partial_generation["violations"] == []


def test_service_full_and_refusal_paths_unaffected_by_partial_verification(sample_settings):
    with open_service(
        sample_settings, llm=FakeLLM(route="notes", grade=FULL_GRADE_JSON)
    ) as service:
        full = service.ask("完整问题？")
    assert full.outcome == "answered"
    assert full.partial_generation is None

    with open_service(
        sample_settings, llm=FakeLLM(route="notes", grade=DECISIVE_MISSING_JSON)
    ) as service:
        refused = service.ask("问题？")
    assert refused.outcome == "no_answer"
    assert refused.partial_generation is None


def test_api_partial_template_fallback_is_explicit(sample_settings):
    service = make_service(
        sample_settings,
        llm=FakeLLM(
            route="notes",
            grade=P13_GRADE_JSON,
            answer_sequence=[P13_LEAKY_ANSWER, P13_LEAKY_ANSWER],
        ),
    )
    try:
        app = api_module.create_app(service=service)
        with TestClient(app) as client:
            response = client.post("/ask", json={"question": P13_QUESTION})
            assert response.status_code == 200
            data = response.json()
            assert data["outcome"] == "partial_answer"
            assert data["partial_generation"]["mode"] == "template_fallback"
            assert "1.5" not in data["answer"]
            assert "DASHSCOPE" not in str(data)
    finally:
        close_service(service)


def _minimal_real_row(qid: str, behavior: str, *, judge: dict | None = None) -> dict:
    return {
        "id": qid,
        "answerability": "partial",
        "query_type": "partial",
        "behavior": behavior,
        "judge": judge,
        "judge_error": None,
        "judge_model": "qwen-max" if judge else "",
        "system_error": None,
        "citations": {},
        "latency_ms": {"ask": 100.0},
        "token_usage": {
            "chat": {
                "calls": 1,
                "attempts": 1,
                "retries": 0,
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "total_tokens": 2,
                "known_usage_calls": 1,
                "unknown_usage_calls": 0,
            }
        },
    }


def test_classify_behavior_template_fallback_not_passed_as_appropriate():
    judge_ok = {
        "correctness": "partially_correct",
        "faithfulness": "mostly_supported",
        "partial_handling": "appropriate_partial",
    }
    # 同一 judge 表述下，模板降级必须单独计数，不得冒充自由生成恰当部分回答。
    with_fallback = classify_behavior(
        answerability="partial",
        outcome_category="partial_answer",
        is_refusal_text=False,
        route="notes",
        judge=judge_ok,
        partial_fallback=True,
    )
    assert with_fallback == "partial_template_fallback"
    without = classify_behavior(
        answerability="partial",
        outcome_category="partial_answer",
        is_refusal_text=False,
        route="notes",
        judge=judge_ok,
        partial_fallback=False,
    )
    assert without == "appropriate_partial"

    summary = summarize_real_rows([_minimal_real_row("p13", "partial_template_fallback")])
    assert summary["partial"]["partial_template_fallback"] == 1
    assert summary["partial"]["appropriate_partial"] == 0
    # 模板降级计入语义分母（非系统错误、非拒答）。
    assert summary["partial"]["semantic_denominator"] == 1
