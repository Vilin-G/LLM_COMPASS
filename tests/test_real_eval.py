from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_compass import providers
from llm_compass.config import Settings, base_url_source_type, validate_provider_fields
from llm_compass.errors import CompassError
from llm_compass.providers import ResilientChatModel, extract_usage
from llm_compass.real_eval import (
    TrackingChatModel,
    aggregate_call_records,
    answer_refusal_flags,
    build_judge_prompt,
    citation_metrics,
    classify_behavior,
    classify_llm_call_kind,
    describe_provider_config,
    parse_cited_sources,
    parse_judge_response,
    probe_chat_model,
    run_real_evaluation,
    select_smoke_subset,
    summarize_real_rows,
)
from tests.helpers import SAMPLE_NOTES, open_service, write_notes


# ---------------------------------------------------------------------------
# 配置：别名、生成参数与 base_url 来源分类
# ---------------------------------------------------------------------------


def _base_env(**overrides):
    env = {
        "DASHSCOPE_API_KEY": "sk-test-secret-123456",
        "DASHSCOPE_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "CHAT_MODEL": "qwen-plus",
        "EMBEDDING_BACKEND": "semantic",
    }
    env.update(overrides)
    return env


def test_settings_support_openai_alias_env_names():
    env = _base_env()
    del env["DASHSCOPE_API_KEY"]
    del env["DASHSCOPE_BASE_URL"]
    del env["CHAT_MODEL"]
    env["OPENAI_API_KEY"] = "sk-alias-secret-123456"
    env["OPENAI_BASE_URL"] = "https://example.invalid/v1"
    env["LLM_MODEL"] = "alias-model"
    settings = Settings.from_env(env=env, require_chat=True, load_env_file=False)
    assert settings.api_key == "sk-alias-secret-123456"
    assert settings.base_url == "https://example.invalid/v1"
    assert settings.chat_model == "alias-model"


def test_settings_parse_generation_params():
    env = _base_env(
        LLM_TEMPERATURE="0",
        LLM_MAX_TOKENS="1024",
        LLM_SEED="42",
    )
    settings = Settings.from_env(env=env, require_chat=True, load_env_file=False)
    assert settings.llm_temperature == 0.0
    assert settings.llm_max_tokens == 1024
    assert settings.llm_seed == 42
    public = settings.public_dict()
    assert public["llm_seed"] == 42
    assert public["base_url_source_type"] == "dashscope_public_compatible_mode"
    assert "api_key" not in public
    assert "sk-test-secret" not in json.dumps(public)


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"LLM_TEMPERATURE": "3"}, "LLM_TEMPERATURE"),
        ({"LLM_MAX_TOKENS": "8"}, "LLM_MAX_TOKENS"),
        ({"LLM_MAX_TOKENS": "99999"}, "LLM_MAX_TOKENS"),
        ({"LLM_SEED": "not-an-int"}, "LLM_SEED"),
    ],
)
def test_settings_reject_invalid_generation_params(overrides, field):
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(
            env=_base_env(**overrides), require_chat=True, load_env_file=False
        )
    assert exc_info.value.code == "CONFIG_INVALID"
    assert exc_info.value.details["field"] == field


def test_validate_provider_fields_rejects_bad_generation_params():
    settings = Settings(
        api_key="sk-test-123456",
        base_url="https://example.invalid/v1",
        chat_model="m",
        embedding_backend="semantic",
        embedding_model="BAAI/bge-small-zh-v1.5",
        llm_temperature=3.0,
    )
    with pytest.raises(CompassError) as exc_info:
        validate_provider_fields(settings, need_chat=True, need_embedding=True)
    assert exc_info.value.code == "CONFIG_INVALID"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("", "unset"),
        ("not-a-url", "invalid"),
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "dashscope_public_compatible_mode"),
        ("http://127.0.0.1:8765/v1", "localhost"),
        ("https://192.168.1.10/v1", "private_ip"),
        ("https://llm.example.com/v1", "custom_public_host"),
    ],
)
def test_base_url_source_type_does_not_leak_host(url, expected):
    assert base_url_source_type(url) == expected


def test_describe_provider_config_is_sanitized():
    settings = Settings.from_env(
        env=_base_env(LLM_SEED="42", LLM_MAX_TOKENS="1024"),
        require_chat=True,
        load_env_file=False,
    )
    described = describe_provider_config(
        settings, judge_model="qwen-max", api_key_source="process_environment"
    )
    serialized = json.dumps(described, ensure_ascii=False)
    assert "sk-test-secret" not in serialized
    assert "dashscope.aliyuncs.com" not in serialized
    assert described["base_url_source_type"] == "dashscope_public_compatible_mode"
    assert described["api_key_source"] == "process_environment"
    assert described["seed"] == 42
    assert described["retrieval"]["mode"] == "hybrid"


# ---------------------------------------------------------------------------
# provider usage 提取与统计
# ---------------------------------------------------------------------------


def test_extract_usage_supports_both_shapes():
    langchain_style = SimpleNamespace(
        content="ok",
        usage_metadata={"input_tokens": 10, "output_tokens": 3, "total_tokens": 13},
        response_metadata={},
    )
    assert extract_usage(langchain_style) == {
        "prompt_tokens": 10,
        "completion_tokens": 3,
        "total_tokens": 13,
    }
    openai_style = SimpleNamespace(
        content="ok",
        usage_metadata=None,
        response_metadata={
            "token_usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
        },
    )
    assert extract_usage(openai_style)["total_tokens"] == 9
    assert extract_usage("plain string") is None


class _UsageChat:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def invoke(self, prompt):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _msg(text, prompt_tokens=10, completion_tokens=2):
    return SimpleNamespace(
        content=text,
        usage_metadata={
            "input_tokens": prompt_tokens,
            "output_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
        response_metadata={},
    )


def test_resilient_chat_model_tracks_usage_and_retries():
    inner = _UsageChat([TimeoutError("slow"), _msg("ok")])
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=1, backoff=0.0, sleep=lambda _: None
    )
    details = model.invoke_with_details("hi")
    assert details["text"] == "ok"
    assert details["attempts"] == 2
    assert details["retries"] == 1
    assert details["usage"] == {
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "total_tokens": 12,
    }
    snapshot = model.usage_snapshot()
    assert snapshot["calls"] == 1
    assert snapshot["attempts"] == 2
    assert snapshot["retries"] == 1
    assert snapshot["total_tokens"] == 12
    assert snapshot["known_usage_calls"] == 1


def test_resilient_chat_model_failed_call_counts_attempts_without_tokens():
    inner = _UsageChat([TimeoutError("a"), TimeoutError("b")])
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=1, backoff=0.0, sleep=lambda _: None
    )
    with pytest.raises(CompassError):
        model.invoke("hi")
    snapshot = model.usage_snapshot()
    assert snapshot["calls"] == 1
    assert snapshot["attempts"] == 2
    assert snapshot["retries"] == 1
    assert snapshot["total_tokens"] == 0
    assert snapshot["unknown_usage_calls"] == 1


def test_build_chat_model_passes_seed_and_max_tokens(monkeypatch):
    captured: dict[str, dict] = {}

    class CapturingChat:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(providers, "ChatOpenAI", CapturingChat)
    settings = Settings(
        api_key="sk-test-123456",
        base_url="https://example.invalid/v1",
        chat_model="qwen-plus",
        llm_temperature=0.0,
        llm_max_tokens=1024,
        llm_seed=42,
    )
    providers.build_chat_model(settings)
    assert captured["temperature"] == 0.0
    assert captured["max_tokens"] == 1024
    assert captured["seed"] == 42


def test_probe_chat_model_reports_usage():
    inner = _UsageChat([_msg("连通")])
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=0, backoff=0.0, sleep=lambda _: None
    )
    result = probe_chat_model(model)
    assert result["ok"] is True
    assert result["usage"]["total_tokens"] == 12


# ---------------------------------------------------------------------------
# 引用解析 / 拒答文本 / 行为分类 / judge 解析
# ---------------------------------------------------------------------------


def test_parse_cited_sources():
    cited, present = parse_cited_sources(
        "根据笔记，……\n\n参考来源：alpha.md、beta.md、alpha.md"
    )
    assert cited == ["alpha.md", "beta.md"]
    assert present is True
    assert parse_cited_sources("没有引用段的回答 alpha.md") == ([], False)


def test_answer_refusal_flags():
    short = answer_refusal_flags("笔记里没有相关内容。")
    assert short["is_refusal_text"] is True
    long_answer = (
        "笔记里没有相关内容的误判不应发生。关于 BM25 的长篇回答……"
        + "内容" * 120
        + "\n\n参考来源：alpha.md"
    )
    flags = answer_refusal_flags(long_answer)
    assert flags["refusal_marker_present"] is True
    assert flags["is_refusal_text"] is False


def test_citation_metrics():
    metrics = citation_metrics(
        answer="回答。\n\n参考来源：alpha.md、不存在.md",
        retrieved_files=["alpha.md", "beta.md"],
        gold_files=["alpha.md"],
    )
    assert metrics["citation_precision_to_retrieved"] == 0.5
    assert metrics["has_citation_not_in_retrieved"] is True
    assert metrics["gold_file_citation_coverage"] == 1.0
    assert metrics["missing_citation_section"] is False


@pytest.mark.parametrize(
    ("answerability", "category", "is_refusal", "route", "judge", "expected"),
    [
        ("answerable", "answered", False, "notes", None, "answered"),
        ("answerable", "answered", False, "chat", None, "chat_answered"),
        ("answerable", "semantic_refusal", False, "notes", None, "false_refusal"),
        ("answerable", "answered", True, "notes", None, "false_refusal"),
        ("unanswerable", "semantic_refusal", False, "notes", None, "correct_refusal"),
        ("unanswerable", "answered", False, "notes", None, "incorrect_answer"),
        ("unanswerable", "system_error", False, "notes", None, "system_error"),
        ("partial", "semantic_refusal", False, "notes", None, "over_refusal_partial"),
        ("partial", "answered", False, "notes", None, "answered_unjudged"),
        (
            "partial",
            "answered",
            False,
            "notes",
            {"partial_handling": "appropriate_partial", "faithfulness": "supported"},
            "appropriate_partial",
        ),
        (
            "partial",
            "answered",
            False,
            "notes",
            {"partial_handling": "over_expanded", "faithfulness": "mostly_supported"},
            "over_expanded_partial",
        ),
        (
            "partial",
            "answered",
            False,
            "notes",
            {"partial_handling": "appropriate_partial", "faithfulness": "fabricated"},
            "over_expanded_partial",
        ),
    ],
)
def test_classify_behavior_matrix(answerability, category, is_refusal, route, judge, expected):
    assert (
        classify_behavior(
            answerability=answerability,
            outcome_category=category,
            is_refusal_text=is_refusal,
            route=route,
            judge=judge,
        )
        == expected
    )


def test_parse_judge_response_valid_and_invalid():
    parsed = parse_judge_response(
        '前置文字 {"correctness": "correct", "faithfulness": "supported",'
        ' "partial_handling": "not_applicable", "reason": "与证据一致。"} 后缀'
    )
    assert parsed["correctness"] == "correct"
    assert parsed["rubric_version"]
    with pytest.raises(ValueError):
        parse_judge_response('{"correctness": "maybe", "faithfulness": "supported", "partial_handling": "not_applicable", "reason": "x"}')
    with pytest.raises(ValueError):
        parse_judge_response("不是 JSON")


def test_judge_prompt_contains_fixed_rubric():
    prompt = build_judge_prompt(
        question_item={
            "id": "p1",
            "query": "部分问题？",
            "answerability": "partial",
            "query_type": "partial",
            "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
            "reference_answer": "参考答案",
            "missing_aspects": ["缺失方面A"],
        },
        retrieved_evidence=[{"source": "alpha.md", "content": "证据内容"}],
        answer="系统回答",
    )
    assert "你是严格的生成式问答评测评审" in prompt
    assert "缺失方面A" in prompt
    assert classify_llm_call_kind(prompt) == "judge"


def test_tracking_chat_model_records_kinds_and_usage():
    inner = ResilientChatModel(
        _UsageChat([_msg("notes")]),
        timeout=1.0,
        max_retries=0,
        backoff=0.0,
        sleep=lambda _: None,
    )
    tracking = TrackingChatModel(inner)
    result = tracking.invoke("你是分支路由决策器……问题：BM25？")
    assert result == "notes"  # 返回值原样透传给服务层（ResilientChatModel 返回文本）
    records = tracking.drain_records()
    assert len(records) == 1
    assert records[0]["kind"] == "router"
    assert records[0]["usage"]["total_tokens"] == 12
    assert tracking.drain_records() == []
    aggregated = aggregate_call_records(records)
    assert aggregated["by_kind_calls"] == {"router": 1}
    assert aggregated["usage_complete"] is True


# ---------------------------------------------------------------------------
# summarize：拒答/部分回答/系统错误分离与 token 聚合
# ---------------------------------------------------------------------------


def _row(qid, answerability, behavior, *, judge=None, latency=100.0, tokens=10):
    return {
        "id": qid,
        "answerability": answerability,
        "query_type": "paraphrase",
        "behavior": behavior,
        "judge": judge,
        "judge_error": None,
        "judge_model": "qwen-max" if judge else "",
        "system_error": (
            {"code": "MODEL_AUTH_FAILED"} if behavior == "system_error" else None
        ),
        "citations": (
            {
                "citation_precision_to_retrieved": 1.0,
                "gold_file_citation_coverage": 1.0,
                "has_citation_not_in_retrieved": False,
                "missing_citation_section": False,
            }
            if behavior in {"answered", "appropriate_partial"}
            else {}
        ),
        "latency_ms": {"ask": latency},
        "token_usage": {
            "chat": {
                "calls": 3,
                "attempts": 3,
                "retries": 0,
                "prompt_tokens": tokens * 2,
                "completion_tokens": tokens,
                "total_tokens": tokens * 3,
                "known_usage_calls": 3,
                "unknown_usage_calls": 0,
            }
        },
    }


def test_summarize_real_rows_separates_system_errors():
    judged_ok = {
        "correctness": "correct",
        "faithfulness": "supported",
        "partial_handling": "not_applicable",
    }
    judged_partial = {
        "correctness": "partially_correct",
        "faithfulness": "supported",
        "partial_handling": "appropriate_partial",
    }
    rows = [
        _row("a1", "answerable", "answered", judge=judged_ok),
        _row("a2", "answerable", "false_refusal"),
        _row("a3", "answerable", "system_error"),
        _row("u1", "unanswerable", "correct_refusal"),
        _row("u2", "unanswerable", "incorrect_answer"),
        _row("p1", "partial", "appropriate_partial", judge=judged_partial),
        _row("p2", "partial", "over_expanded_partial"),
        _row("p3", "partial", "over_refusal_partial"),
    ]
    summary = summarize_real_rows(rows)
    # answerable：系统错误不进分母（分母=已评语义题 2 题）
    assert summary["answerable"]["semantic_denominator"] == 2
    assert summary["answerable"]["normal_answer_rate"] == 0.5
    assert summary["answerable"]["false_refusal_rate"] == 0.5
    assert summary["answerable"]["system_error"] == 1
    # unanswerable
    assert summary["unanswerable"]["correct_refusal_rate"] == 0.5
    assert summary["unanswerable"]["violation_answer_rate"] == 0.5
    # partial
    assert summary["partial"]["appropriate_partial_rate"] == pytest.approx(1 / 3)
    assert summary["partial"]["over_expanded_rate"] == pytest.approx(1 / 3)
    assert summary["partial"]["over_refusal_rate"] == pytest.approx(1 / 3)
    # 质量与引用
    assert summary["answer_quality_llm_judge"]["judged_count"] == 2
    assert summary["answer_quality_llm_judge"]["correct_rate_among_judged_answerable"] == 1.0
    assert summary["citation_accuracy"]["mean_citation_precision_to_retrieved"] == 1.0
    # token 与延迟
    assert summary["usage_and_latency"]["chat"]["total_tokens"] == 8 * 30
    assert summary["usage_and_latency"]["ask_latency_ms"]["mean"] == 100.0
    assert summary["usage_and_latency"]["cost"] is None


# ---------------------------------------------------------------------------
# run_real_evaluation 端到端（mock LLM + mock judge）
# ---------------------------------------------------------------------------


class _ScriptedEvalLLM:
    """按问题内容编排路由/评估/回答的替身（仅测试用）。"""

    def invoke(self, prompt: str) -> str:
        if "分支路由决策器" in prompt:
            return "notes"
        if "故障问题" in prompt:
            error = RuntimeError("upstream 401")
            error.status_code = 401  # type: ignore[attr-defined]
            raise error
        if "检索质量评估员" in prompt:
            return "no" if "无答案问题" in prompt else "yes"
        if "部分问题" in prompt:
            return "根据证据只回答已覆盖部分。\n\n参考来源：alpha.md"
        return "根据检索证据回答。\n\n参考来源：alpha.md"


class _MockJudge:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    def invoke(self, prompt: str) -> str:
        self.calls += 1
        if self.fail:
            return "这不是 JSON"
        if "partial_handling" in prompt and "【answerability】partial" in prompt:
            return json.dumps(
                {
                    "correctness": "partially_correct",
                    "faithfulness": "supported",
                    "partial_handling": "appropriate_partial",
                    "reason": "只回答了证据覆盖的部分，没有编造缺失部分。",
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "correctness": "correct",
                "faithfulness": "supported",
                "partial_handling": "not_applicable",
                "reason": "核心结论与参考答案一致且有证据支撑。",
            },
            ensure_ascii=False,
        )


def _eval_questions():
    return [
        {
            "id": "t-answerable",
            "query": "BM25 的 b 参数默认值是多少？",
            "answerability": "answerable",
            "query_type": "keyword",
            "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
            "reference_answer": "BM25 的 b 参数默认值是 0.75。",
            "split": "dev",
            "review_status": "machine_reviewed",
            "expected_behavior": "answer",
        },
        {
            "id": "t-unanswerable",
            "query": "无答案问题：火星基地的食堂菜单是什么？",
            "answerability": "unanswerable",
            "query_type": "unanswerable",
            "gold": [],
            "reference_answer": "",
            "split": "dev",
            "review_status": "machine_reviewed",
            "expected_behavior": "refuse",
            "answerability_basis": "notes 中没有火星基地相关内容。",
        },
        {
            "id": "t-partial",
            "query": "部分问题：BM25 的 b 参数和不存在的 c 参数分别是多少？",
            "answerability": "partial",
            "query_type": "partial",
            "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
            "reference_answer": "只能回答 b 参数部分。",
            "missing_aspects": ["不存在的 c 参数"],
            "split": "dev",
            "review_status": "machine_reviewed",
            "expected_behavior": "partial_answer",
            "answerability_basis": "只覆盖 b 参数部分。",
        },
        {
            "id": "t-system",
            "query": "故障问题：触发上游认证失败的问题？",
            "answerability": "answerable",
            "query_type": "keyword",
            "gold": [{"file": "alpha.md", "span": "BM25 的 b 参数默认值是 0.75"}],
            "reference_answer": "参考答案",
            "split": "dev",
            "review_status": "machine_reviewed",
            "expected_behavior": "answer",
        },
    ]


def test_run_real_evaluation_end_to_end_with_mocks(tmp_path):
    settings = Settings.offline(
        notes_dir=tmp_path / "notes", chroma_dir=tmp_path / "chroma"
    )
    write_notes(tmp_path / "notes", SAMPLE_NOTES)
    service_llm = _ScriptedEvalLLM()
    with open_service(settings, llm=service_llm) as service:
        result = run_real_evaluation(
            service,
            _eval_questions(),
            judge_llm=_MockJudge(),
            judge_model="mock-judge",
        )
    rows = {row["id"]: row for row in result["rows"]}
    assert rows["t-answerable"]["behavior"] == "answered"
    assert rows["t-answerable"]["judge"]["correctness"] == "correct"
    assert rows["t-answerable"]["retrieved_evidence"]
    assert rows["t-answerable"]["token_usage"]["chat"]["by_kind_calls"] == {
        "router": 1,
        "grade": 1,
        "answer": 1,
    }
    assert rows["t-unanswerable"]["behavior"] == "correct_refusal"
    assert rows["t-unanswerable"]["judge"] is None
    assert rows["t-partial"]["behavior"] == "appropriate_partial"
    assert rows["t-system"]["behavior"] == "system_error"
    assert rows["t-system"]["system_error"]["code"] == "INTERNAL_ERROR"
    summary = result["summary"]
    assert summary["unanswerable"]["correct_refusal_rate"] == 1.0
    assert summary["partial"]["appropriate_partial_rate"] == 1.0
    assert summary["answerable"]["system_error"] == 1
    assert summary["answerable"]["semantic_denominator"] == 1
    assert "sk-" not in json.dumps(result, ensure_ascii=False)


def test_run_real_evaluation_judge_failure_is_not_system_error(tmp_path):
    settings = Settings.offline(
        notes_dir=tmp_path / "notes", chroma_dir=tmp_path / "chroma"
    )
    write_notes(tmp_path / "notes", SAMPLE_NOTES)
    with open_service(settings, llm=_ScriptedEvalLLM()) as service:
        result = run_real_evaluation(
            service,
            _eval_questions()[:1],
            judge_llm=_MockJudge(fail=True),
            judge_model="mock-judge",
        )
    row = result["rows"][0]
    assert row["behavior"] == "answered"
    assert row["judge"] is None
    assert row["judge_error"] is not None
    assert result["summary"]["answer_quality_llm_judge"]["judge_error_count"] == 1


def test_select_smoke_subset_takes_first_per_group():
    questions = [
        {"id": str(i), "answerability": a, "query_type": q, "query": "问题", "gold": []}
        for i, (a, q) in enumerate(
            [
                ("answerable", "keyword"),
                ("answerable", "keyword"),
                ("answerable", "paraphrase"),
                ("partial", "partial"),
                ("unanswerable", "unanswerable"),
                ("partial", "partial"),
            ]
        )
    ]
    selected = select_smoke_subset(questions)
    assert [item["id"] for item in selected] == ["0", "2", "3", "4"]


# ---------------------------------------------------------------------------
# eval/run_real_eval.py 的 guard 与来源检测
# ---------------------------------------------------------------------------


def test_frozen_guard_blocks_completed_rerun(tmp_path):
    from eval.run_real_eval import FrozenRealEvalAlreadyCompleted, check_frozen_guard

    record = tmp_path / "frozen.json"
    record.write_text(
        json.dumps({"status": "completed", "split": "frozen", "dataset": {"sha256": "abc"}}),
        encoding="utf-8",
    )
    with pytest.raises(FrozenRealEvalAlreadyCompleted):
        check_frozen_guard(record, current_dataset_sha256="abc", allow_rerun=False)
    # 显式允许时放行（并由调用方在报告中记录）
    assert check_frozen_guard(record, current_dataset_sha256="abc", allow_rerun=True)
    # 新数据集版本（sha 不同）不被旧记录阻断
    assert check_frozen_guard(record, current_dataset_sha256="xyz", allow_rerun=False)


def test_detect_api_key_source(tmp_path, monkeypatch):
    for name in ("DASHSCOPE_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("DASHSCOPE_API_KEY=sk-hidden\n", encoding="utf-8")
    from eval.run_real_eval import detect_api_key_source

    assert detect_api_key_source(dotenv) == "dotenv_file"
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-from-env")
    assert detect_api_key_source(dotenv) == "process_environment"


def test_git_commit_survives_broken_git_config_env(monkeypatch):
    from eval.run_real_eval import _git_commit

    monkeypatch.setenv("GIT_CONFIG_COUNT", "10")
    for index in range(10):
        monkeypatch.delenv(f"GIT_CONFIG_KEY_{index}", raising=False)
        monkeypatch.delenv(f"GIT_CONFIG_VALUE_{index}", raising=False)
    commit = _git_commit()
    # 在 git 工作树内应得到真实提交；不在工作树（极少数 CI 浅克隆）时允许 unknown，
    # 但绝不能因为残缺的 GIT_CONFIG_* 变量而误杀本可成功的读取。
    assert commit == "unknown" or all(c in "0123456789abcdef" for c in commit)


def test_build_report_markdown_mentions_boundaries():
    from eval.run_real_eval import build_report_markdown

    payload = {
        "status": "completed",
        "split": "dev",
        "schema_version": "llm-compass-real-e2e-v1",
        "finished_at_utc": "2026-01-01T00:00:00+00:00",
        "elapsed_seconds": 1.0,
        "code_commit": "abc123",
        "dataset": {"version": "v1", "sha256": "deadbeef"},
        "selection": "split=dev，smoke",
        "judge_rubric_version": "real-judge-rubric-v1",
        "provider_config": {
            "chat_model": "qwen-plus",
            "judge_model": "qwen-max",
            "temperature": 0.0,
            "max_tokens": 1024,
            "seed": 42,
            "llm_timeout_seconds": 20.0,
            "llm_max_retries": 1,
            "retry_backoff_seconds": 0.5,
            "base_url_source_type": "dashscope_public_compatible_mode",
            "api_key_source": "process_environment",
            "embedding_backend": "semantic",
            "embedding_model": "BAAI/bge-small-zh-v1.5",
            "retrieval": {"mode": "hybrid", "top_k": 3, "candidate_k": 20, "rrf_k": 60, "chunk_size": 500, "chunk_overlap": 60},
            "semantic_embedding": {"revision": "rev", "device": "cpu", "embedding_dim": 512},
        },
        "connectivity_probe": {"ok": True, "latency_ms": 100.0, "attempts": 1, "usage": {"total_tokens": 15}},
        "rows": [],
        "summary": summarize_real_rows([]),
    }
    markdown = build_report_markdown(payload)
    assert "qwen-plus" in markdown
    assert "本地检索" in markdown
    assert "模型评审" in markdown
    assert "sk-" not in markdown
