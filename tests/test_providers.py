from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from llm_compass import providers
from llm_compass.config import Settings
from llm_compass.errors import CompassError, redact_secrets
from llm_compass.providers import (
    ResilientChatModel,
    ResilientEmbeddings,
    call_with_retry,
)


class StatusError(Exception):
    def __init__(self, status_code: int, message: str = "upstream error"):
        self.status_code = status_code
        super().__init__(message)


class ScriptedChat:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def invoke(self, prompt):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def test_chat_model_retries_timeout_then_succeeds():
    sleeps: list[float] = []
    inner = ScriptedChat([TimeoutError("slow"), SimpleNamespace(content="ok")])
    model = ResilientChatModel(
        inner, timeout=2.5, max_retries=1, backoff=0.2, sleep=sleeps.append
    )
    assert model.invoke("hi") == "ok"
    assert inner.calls == 2
    assert sleeps == [0.2]


def test_chat_model_exhausts_bounded_retries_on_timeout():
    sleeps: list[float] = []
    inner = ScriptedChat([TimeoutError("slow"), TimeoutError("slow again")])
    model = ResilientChatModel(
        inner, timeout=2.5, max_retries=1, backoff=0.2, sleep=sleeps.append
    )
    with pytest.raises(CompassError) as exc_info:
        model.invoke("hi")
    error = exc_info.value
    assert error.code == "MODEL_TIMEOUT"
    assert error.http_status == 504
    assert error.retryable is True
    assert error.details["attempts"] == 2
    assert error.details["max_attempts"] == 2
    assert inner.calls == 2
    assert sleeps == [0.2]


def test_chat_model_rate_limit_retries_until_exhausted():
    sleeps: list[float] = []
    inner = ScriptedChat(
        [StatusError(429), StatusError(429), StatusError(429)]
    )
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=2, backoff=0.1, sleep=sleeps.append
    )
    with pytest.raises(CompassError) as exc_info:
        model.invoke("hi")
    error = exc_info.value
    assert error.code == "MODEL_RATE_LIMITED"
    assert error.http_status == 429
    assert error.retryable is True
    assert error.details["attempts"] == 3
    assert inner.calls == 3
    assert sleeps == [0.1, 0.2]


@pytest.mark.parametrize(
    ("exc", "expected_code", "retryable"),
    [
        (StatusError(401), "MODEL_AUTH_FAILED", False),
        (StatusError(403), "MODEL_AUTH_FAILED", False),
        (StatusError(400), "MODEL_ERROR", False),
        (ConnectionError("refused"), "MODEL_UNAVAILABLE", True),
        (RuntimeError("unknown"), "MODEL_ERROR", False),
    ],
)
def test_non_retryable_and_connection_errors(exc, expected_code, retryable):
    sleeps: list[float] = []
    inner = ScriptedChat([exc] * 3 if retryable else [exc])
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=2, backoff=0.1, sleep=sleeps.append
    )
    with pytest.raises(CompassError) as exc_info:
        model.invoke("hi")
    error = exc_info.value
    assert error.code == expected_code
    assert error.retryable is retryable
    assert error.details["attempts"] == (3 if retryable else 1)
    if retryable:
        assert inner.calls == 3
        assert len(sleeps) == 2
    else:
        assert inner.calls == 1
        assert sleeps == []


def test_server_5xx_is_retried_then_succeeds():
    sleeps: list[float] = []
    inner = ScriptedChat([StatusError(500), "ok"])
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=1, backoff=0.0, sleep=sleeps.append
    )
    assert model.invoke("hi") == "ok"
    assert inner.calls == 2
    assert sleeps == []


def test_zero_retries_means_single_attempt():
    inner = ScriptedChat([TimeoutError("slow")])
    model = ResilientChatModel(
        inner, timeout=1.0, max_retries=0, backoff=0.1, sleep=lambda _: None
    )
    with pytest.raises(CompassError) as exc_info:
        model.invoke("hi")
    assert exc_info.value.code == "MODEL_TIMEOUT"
    assert exc_info.value.details["attempts"] == 1
    assert inner.calls == 1


def test_embedding_retry_boundaries():
    class ScriptedEmbeddings:
        def __init__(self, outcomes):
            self.outcomes = list(outcomes)
            self.calls = 0

        def embed_documents(self, texts):
            self.calls += 1
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        def embed_query(self, text):
            self.calls += 1
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

    sleeps: list[float] = []
    inner = ScriptedEmbeddings([TimeoutError("slow"), [[0.1, 0.2]]])
    embeddings = ResilientEmbeddings(
        inner,
        timeout=3.0,
        max_retries=1,
        backoff=0.1,
        sleep=sleeps.append,
    )
    assert embeddings.embed_documents(["a"]) == [[0.1, 0.2]]
    assert inner.calls == 2
    assert sleeps == [0.1]

    inner2 = ScriptedEmbeddings([StatusError(429), StatusError(429)])
    embeddings2 = ResilientEmbeddings(
        inner2,
        timeout=3.0,
        max_retries=1,
        backoff=0.0,
        sleep=lambda _: None,
    )
    with pytest.raises(CompassError) as exc_info:
        embeddings2.embed_query("a")
    assert exc_info.value.code == "EMBEDDING_RATE_LIMITED"
    assert exc_info.value.http_status == 429
    assert exc_info.value.details["attempts"] == 2
    assert inner2.calls == 2


def test_secrets_are_redacted_from_errors_and_logs(caplog):
    secret = "sk-test-secret-abcdef123456"
    inner = ScriptedChat([TimeoutError(f"timeout using {secret}"), TimeoutError(f"again {secret}")])
    model = ResilientChatModel(
        inner,
        timeout=1.0,
        max_retries=1,
        backoff=0.0,
        secret=secret,
        sleep=lambda _: None,
    )
    with caplog.at_level(logging.WARNING, logger="llm_compass.providers"):
        with pytest.raises(CompassError) as exc_info:
            model.invoke("hi")
    error = exc_info.value
    rendered = str(error.to_dict("req-1", [secret]))
    assert secret not in error.message
    assert secret not in str(error.details)
    assert secret not in rendered
    assert "***" in str(error.details)
    assert secret not in caplog.text
    assert "attempt=1/2" in caplog.text
    assert redact_secrets(f"Authorization: Bearer {secret}") == "Authorization: Bearer ***"


def test_call_with_retry_rejects_negative_retries():
    with pytest.raises(ValueError):
        call_with_retry(
            lambda: "x",
            stage="model",
            timeout=1.0,
            max_retries=-1,
            backoff=0.0,
        )


def test_build_clients_pin_bounded_timeout_and_disable_sdk_retries(monkeypatch):
    captured: dict[str, dict] = {}

    class CapturingChat:
        def __init__(self, **kwargs):
            captured["chat"] = kwargs

    def capturing_embeddings(**kwargs):
        captured["embeddings"] = kwargs
        return object()

    monkeypatch.setattr(providers, "ChatOpenAI", CapturingChat)
    monkeypatch.setattr(providers, "OpenAIEmbeddings", capturing_embeddings)

    settings = Settings(
        api_key="sk-test-secret-123456",
        base_url="https://example.invalid/v1",
        chat_model="chat-model",
        embedding_model="embed-model",
        embedding_backend="provider",
        llm_timeout=7.5,
        llm_max_retries=2,
        embedding_timeout=3.5,
        embedding_max_retries=1,
        retry_backoff=0.25,
    )
    chat = providers.build_chat_model(settings)
    assert isinstance(chat, ResilientChatModel)
    assert chat.timeout == 7.5
    assert chat.max_retries == 2
    assert captured["chat"]["timeout"] == 7.5
    assert captured["chat"]["max_retries"] == 0
    assert captured["chat"]["temperature"] == 0
    assert captured["chat"]["model"] == "chat-model"

    embeddings = providers.build_embeddings(settings)
    assert isinstance(embeddings, ResilientEmbeddings)
    assert embeddings.timeout == 3.5
    assert embeddings.max_retries == 1
    assert captured["embeddings"]["timeout"] == 3.5
    assert captured["embeddings"]["max_retries"] == 0
    assert captured["embeddings"]["check_embedding_ctx_length"] is False


def test_offline_embeddings_need_no_provider_config():
    settings = Settings.offline()
    embeddings = providers.build_embeddings(settings)
    vector = embeddings.embed_query("BM25 的 b 参数")
    assert len(vector) == settings.offline_embedding_dim
    assert vector == embeddings.embed_query("BM25 的 b 参数")


# ---------------------------------------------------------------------------
# 第六阶段真实流式：重试只发生在首 token 之前；无 stream 时明确回退。
# ---------------------------------------------------------------------------


class ScriptedStreamChat:
    """stream() 按脚本逐项产出 chunk（异常项在产出时抛出）。"""

    def __init__(self, attempts):
        # attempts: 每轮 stream() 的产出列表（chunk 或异常实例）
        self.attempts = [list(a) for a in attempts]
        self.stream_calls = 0

    def stream(self, prompt):
        self.stream_calls += 1
        items = self.attempts.pop(0)

        def _gen():
            for item in items:
                if isinstance(item, BaseException):
                    raise item
                yield item

        return _gen()


def _msg(text: str, usage: dict | None = None) -> SimpleNamespace:
    namespace = SimpleNamespace(content=text)
    if usage is not None:
        namespace.usage_metadata = usage
    return namespace


def test_stream_retries_before_first_token_then_succeeds():
    sleeps: list[float] = []
    inner = ScriptedStreamChat(
        [
            [StatusError(500)],
            [
                _msg("你好，"),
                _msg("世界", usage={"input_tokens": 11, "output_tokens": 4, "total_tokens": 15}),
            ],
        ]
    )
    model = ResilientChatModel(inner, timeout=2.0, max_retries=1, backoff=0.2, sleep=sleeps.append)
    events = list(model.stream_with_details("hi"))
    tokens = [e["text"] for e in events if e["type"] == "token"]
    done = events[-1]
    assert tokens == ["你好，", "世界"]
    assert done["type"] == "done"
    assert done["stream_mode"] == "live"
    assert done["text"] == "你好，世界"
    assert done["attempts"] == 2
    assert done["usage"] == {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15}
    assert inner.stream_calls == 2
    assert sleeps == [0.2]
    snapshot = model.usage_snapshot()
    assert snapshot["attempts"] == 2
    assert snapshot["total_tokens"] == 15


def test_stream_failure_after_first_token_is_not_retried():
    inner = ScriptedStreamChat([[_msg("部分"), StatusError(500)]])
    model = ResilientChatModel(
        inner, timeout=2.0, max_retries=3, backoff=0.0, sleep=lambda _: None
    )
    with pytest.raises(CompassError) as exc_info:
        list(model.stream_with_details("hi"))
    assert exc_info.value.code == "MODEL_ERROR"
    assert inner.stream_calls == 1


def test_stream_without_inner_stream_falls_back_single_chunk():
    inner = ScriptedChat([SimpleNamespace(content="整块回答")])
    model = ResilientChatModel(inner, timeout=2.0, max_retries=1, backoff=0.0, sleep=lambda _: None)
    assert model.supports_streaming is False
    events = list(model.stream_with_details("hi"))
    assert [e["type"] for e in events] == ["done"]
    done = events[0]
    assert done["stream_mode"] == "fallback_single_chunk"
    assert done["text"] == "整块回答"
    assert inner.calls == 1


def test_stream_cancel_between_chunks():
    inner = ScriptedStreamChat([[_msg("一"), _msg("二"), _msg("三")]])
    model = ResilientChatModel(inner, timeout=2.0, max_retries=0, backoff=0.0, sleep=lambda _: None)
    calls = {"count": 0}

    def cancel_check() -> bool:
        calls["count"] += 1
        return calls["count"] > 2

    with pytest.raises(CompassError) as exc_info:
        list(model.stream_with_details("hi", cancel_check=cancel_check))
    assert exc_info.value.code == "REQUEST_CANCELLED"
    # 取消路径只记一次调用统计（不得内外双记 attempts）。
    snapshot = model.usage_snapshot()
    assert snapshot["calls"] == 1
    assert snapshot["attempts"] == 1
