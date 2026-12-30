"""第三阶段韧性验收：端到端超时、背压、部分失败隔离、错误不误判为拒答。"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from llm_compass.config import Settings
from llm_compass.errors import CompassError
from llm_compass.offline import DeterministicHashEmbeddings
from llm_compass.providers import ResilientChatModel, ResilientEmbeddings
from llm_compass.service import RAGService
from scripts.fake_provider import create_server
from tests.helpers import (
    FakeLLM,
    close_service,
    make_service,
    make_test_settings,
    open_service,
    write_notes,
)
from tests.test_providers import StatusError


class SlowLLM(FakeLLM):
    def __init__(self, delay: float = 0.3, **kwargs):
        super().__init__(**kwargs)
        self.delay = delay
        self._lock = threading.Lock()
        self.current = 0
        self.peak = 0

    def invoke(self, prompt: str) -> str:
        with self._lock:
            self.current += 1
            self.peak = max(self.peak, self.current)
        try:
            time.sleep(self.delay)
            return super().invoke(prompt)
        finally:
            with self._lock:
                self.current -= 1


class FlakyOnceLLM:
    """第一次调用 500，之后委托 FakeLLM。"""

    def __init__(self, secret: str = ""):
        self.delegate = FakeLLM()
        self.calls = 0
        self.secret = secret

    def invoke(self, prompt: str) -> str:
        self.calls += 1
        if self.calls == 1:
            raise StatusError(500, f"upstream exploded key={self.secret}")
        return self.delegate.invoke(prompt)


def test_service_end_to_end_timeout_and_slot_held_by_slow_worker(sample_settings):
    slow = SlowLLM(delay=0.6)
    settings = replace(sample_settings, max_concurrent_requests=1, request_timeout_seconds=5.0)
    service = make_service(settings, llm=slow)
    try:
        started = time.perf_counter()
        with pytest.raises(CompassError) as exc_info:
            service.ask("BM25 是什么", request_id="req-timeout", timeout_seconds=0.05)
        elapsed = time.perf_counter() - started
        assert exc_info.value.code == "REQUEST_TIMEOUT"
        assert exc_info.value.http_status == 504
        assert elapsed < 0.4
        # 慢工作线程仍持有唯一槽位：立即拒绝，不无界排队/起线程
        with pytest.raises(CompassError) as busy:
            service.ask("BM25 是什么", request_id="req-busy", slot_wait_seconds=0.0)
        assert busy.value.code == "SERVICE_BUSY"
        assert busy.value.http_status == 503
        assert busy.value.retryable is True
        # 慢调用返回后服务恢复
        time.sleep(0.7)
        result = service.ask("BM25 是什么", request_id="req-after", timeout_seconds=5.0)
        assert result.code == "OK"
        assert slow.peak == 1
    finally:
        close_service(service)


def test_service_backpressure_peak_concurrency_is_bounded(sample_settings):
    baseline_threads = threading.active_count()
    slow = SlowLLM(delay=0.3)
    settings = replace(sample_settings, max_concurrent_requests=2, request_timeout_seconds=10.0)
    service = make_service(settings, llm=slow)
    try:
        entered = threading.Event()
        real_invoke = slow.invoke

        def tracking_invoke(prompt: str) -> str:
            if slow.current >= 2:
                entered.set()
            return real_invoke(prompt)

        slow.invoke = tracking_invoke  # type: ignore[method-assign]
        results: list[str] = []
        errors: list[str] = []

        def worker(i: int) -> None:
            try:
                results.append(service.ask("BM25", request_id=f"req-p{i}", slot_wait_seconds=10.0).code)
            except CompassError as exc:
                errors.append(exc.code)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(worker, i) for i in range(8)]
            for fut in futures:
                fut.result(timeout=15)
        assert slow.peak <= 2
        assert set(results) == {"OK"}
        assert errors == []
        # 释放后无遗留工作线程增长（池关闭后回落）
    finally:
        close_service(service)
    time.sleep(0.2)
    assert threading.active_count() <= baseline_threads + 2


def test_service_partial_failure_isolation(sample_settings):
    class BoomLLM(FakeLLM):
        def invoke(self, prompt: str) -> str:
            if "BOOM" in prompt:
                raise RuntimeError("boom for this question only")
            return super().invoke(prompt)

    service = make_service(sample_settings, llm=BoomLLM())
    try:
        def run(question: str) -> str:
            try:
                return service.ask(question).code
            except CompassError as exc:
                return exc.code

        questions = ["BM25 是什么"] * 5 + ["BOOM 什么"] * 5
        with ThreadPoolExecutor(max_workers=10) as pool:
            outcomes = list(pool.map(run, questions))
        assert outcomes.count("OK") == 5
        # 系统错误被包装为 INTERNAL_ERROR，绝不误算成语义拒答
        assert outcomes.count("INTERNAL_ERROR") == 5
        assert "INSUFFICIENT_EVIDENCE" not in outcomes
        snap = service.metrics.snapshot()
        assert snap["requests_total"] == 10
        assert snap["errors_total"] == 5
        assert snap["by_code"]["INTERNAL_ERROR"] == 5
        assert snap["by_code"]["OK"] == 5
        assert snap["peak_in_flight"] <= 10
    finally:
        close_service(service)


def test_system_error_not_counted_as_semantic_refusal_and_secret_redacted(sample_settings):
    secret = "sk-phase3-secret-123456"
    inner = FlakyOnceLLM(secret=secret)

    class AlwaysFail:
        def invoke(self, prompt: str) -> str:
            raise StatusError(500, f"upstream failed with key {secret}")

    llm = ResilientChatModel(
        AlwaysFail(), timeout=1.0, max_retries=1, backoff=0.0,
        secret=secret, sleep=lambda _: None,
    )
    settings = replace(sample_settings, api_key=secret)
    service = make_service(settings, llm=llm)
    try:
        with pytest.raises(CompassError) as exc_info:
            service.ask("BM25 是什么", request_id="req-sys")
        error = exc_info.value
        assert error.code == "MODEL_ERROR"
        assert error.http_status == 502
        assert error.details["attempts"] == 2
        rendered = str(error.to_dict("req-sys", [secret]))
        assert secret not in rendered
        assert secret not in str(error.details)
        snap = service.metrics.snapshot()
        assert snap["by_code"].get("MODEL_ERROR") == 1
        assert snap["errors_total"] == 1
    finally:
        close_service(service)
    _ = inner


def test_retry_warning_log_carries_request_id_and_redacts_secret(sample_settings, caplog):
    secret = "sk-phase3-secret-abcdef"
    inner = FlakyOnceLLM(secret=secret)
    llm = ResilientChatModel(
        inner, timeout=1.0, max_retries=1, backoff=0.0,
        secret=secret, sleep=lambda _: None,
    )
    settings = replace(sample_settings, api_key=secret)
    service = make_service(settings, llm=llm)
    try:
        with caplog.at_level(logging.WARNING):
            result = service.ask("BM25 是什么", request_id="req-phase3-42")
        assert result.code == "OK"
        assert result.request_id == "req-phase3-42"
        assert "req-phase3-42" in caplog.text
        assert "attempt=1/2" in caplog.text
        assert secret not in caplog.text
    finally:
        close_service(service)


def test_retry_backoff_is_capped_and_bounded():
    sleeps: list[float] = []

    class AlwaysTimeout:
        calls = 0

        def invoke(self, prompt: str) -> str:
            self.calls += 1
            raise TimeoutError("slow")

    inner = AlwaysTimeout()
    model = ResilientChatModel(inner, timeout=1.0, max_retries=3, backoff=2.0, sleep=sleeps.append)
    with pytest.raises(CompassError) as exc_info:
        model.invoke("hi")
    assert exc_info.value.code == "MODEL_TIMEOUT"
    assert exc_info.value.details["attempts"] == 4
    assert inner.calls == 4
    assert sleeps == [2.0, 4.0, 5.0]  # 指数退避且封顶 5 秒


def test_auth_and_bad_request_never_retried_embedding():
    class CountingEmbeddings:
        def __init__(self, exc: Exception):
            self.exc = exc
            self.calls = 0

        def embed_documents(self, texts):
            self.calls += 1
            raise self.exc

        def embed_query(self, text):
            self.calls += 1
            raise self.exc

    for status, expected in [(401, "EMBEDDING_AUTH_FAILED"), (403, "EMBEDDING_AUTH_FAILED"), (400, "EMBEDDING_ERROR")]:
        inner = CountingEmbeddings(StatusError(status))
        emb = ResilientEmbeddings(inner, timeout=1.0, max_retries=3, backoff=0.0, sleep=lambda _: None)
        with pytest.raises(CompassError) as exc_info:
            emb.embed_query("x")
        assert exc_info.value.code == expected
        assert inner.calls == 1


def test_embedding_query_failure_is_system_error_not_refusal(sample_settings):
    class QueryFailEmbeddings:
        def __init__(self):
            self.inner = DeterministicHashEmbeddings(dimension=256)
            self.query_calls = 0

        def embed_documents(self, texts):
            return self.inner.embed_documents(texts)

        def embed_query(self, text):
            self.query_calls += 1
            raise StatusError(429, "embedding rate limited")

    inner = QueryFailEmbeddings()
    emb = ResilientEmbeddings(inner, timeout=1.0, max_retries=1, backoff=0.0, sleep=lambda _: None)
    service = make_service(sample_settings, llm=FakeLLM(route="notes"), embeddings=emb)
    try:
        with pytest.raises(CompassError) as exc_info:
            service.ask("BM25 是什么", request_id="req-emb")
        assert exc_info.value.code == "EMBEDDING_RATE_LIMITED"
        assert exc_info.value.http_status == 429
        assert exc_info.value.details["attempts"] == 2
        assert inner.query_calls == 2
    finally:
        close_service(service)


def test_empty_kb_and_no_retrieval_and_insufficient_evidence(sample_settings, tmp_path: Path):
    # 空库：notes 目录无 md
    empty_settings = make_test_settings(tmp_path / "emptycase", notes_dir=tmp_path / "no-notes")
    (tmp_path / "no-notes").mkdir(parents=True, exist_ok=True)
    with open_service(empty_settings, llm=FakeLLM(route="notes")) as service:
        result = service.ask("任何问题")
        assert result.code == "EMPTY_KNOWLEDGE_BASE"
        assert result.outcome == "no_answer"

    with open_service(sample_settings, llm=FakeLLM(route="notes", grade="yes")) as service:
        service.retriever.retrieve = lambda *a, **kw: []  # type: ignore[method-assign]
        result = service.ask("BM25 是什么")
        assert result.code == "NO_RETRIEVAL_RESULT"
        assert result.retrieved_count == 0

    with open_service(sample_settings, llm=FakeLLM(route="notes", grade="no")) as service:
        result = service.ask("笔记里没有的问题")
        assert result.code == "INSUFFICIENT_EVIDENCE"
        assert result.outcome == "no_answer"
        # 语义拒答不计入 errors_total
        snap = service.metrics.snapshot()
        assert snap["errors_total"] == 0
        assert snap["by_code"]["INSUFFICIENT_EVIDENCE"] == 1


def test_index_read_failure_when_chroma_dir_is_file(tmp_path: Path):
    notes = write_notes(tmp_path / "notes", {"a.md": "BM25 内容。"})
    chroma_file = tmp_path / "chroma_is_a_file"
    chroma_file.write_text("not a dir", encoding="utf-8")
    settings = make_test_settings(tmp_path, notes_dir=notes, chroma_dir=chroma_file)
    with pytest.raises(CompassError) as exc_info:
        RAGService.create(settings, llm=FakeLLM())
    assert exc_info.value.code == "INDEX_READ_FAILED"


def test_index_write_failure_when_embedding_documents_fail(tmp_path: Path):
    notes = write_notes(tmp_path / "notes", {"a.md": "BM25 内容足够长。" * 3})

    class BrokenEmbeddings:
        def embed_documents(self, texts):
            raise RuntimeError("embedding backend exploded")

        def embed_query(self, text):
            return [0.1] * 256

    settings = make_test_settings(tmp_path, notes_dir=notes)
    with pytest.raises(CompassError) as exc_info:
        RAGService.create(settings, llm=FakeLLM(), embeddings=BrokenEmbeddings())
    assert exc_info.value.code == "INDEX_WRITE_FAILED"


def test_index_incompatible_when_embedding_model_changes(tmp_path: Path):
    notes = write_notes(tmp_path / "notes", {"a.md": "BM25 内容。" * 5})
    base = make_test_settings(tmp_path, notes_dir=notes, embedding_model="model-a")
    with open_service(base, llm=FakeLLM()) as _s1:
        pass
    changed = replace(base, embedding_model="model-b")
    with pytest.raises(CompassError) as exc_info:
        RAGService.create(changed, llm=FakeLLM())
    assert exc_info.value.code == "INDEX_INCOMPATIBLE"
    assert "embedding_model" in exc_info.value.details.get("changed_fields", [])


@pytest.mark.parametrize(
    "env",
    [
        {"API_MAX_CONCURRENT_REQUESTS": "0"},
        {"API_MAX_CONCURRENT_REQUESTS": "9999"},
        {"API_MAX_CONCURRENT_REQUESTS": "abc"},
        {"API_REQUEST_TIMEOUT_SECONDS": "abc"},
        {"API_REQUEST_TIMEOUT_SECONDS": "99999"},
        {"API_MAX_REQUEST_BODY_BYTES": "10"},
    ],
)
def test_invalid_resilience_config_rejected(env):
    payload = {
        "DASHSCOPE_API_KEY": "sk-test-123456",
        "DASHSCOPE_BASE_URL": "https://example.com/v1",
        "CHAT_MODEL": "chat-model",
        "EMBEDDING_MODEL": "embed-model",
        **env,
    }
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(payload, load_env_file=False)
    assert exc_info.value.code == "CONFIG_INVALID"


def test_missing_config_still_clear(tmp_path: Path):
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env({}, load_env_file=False)
    assert exc_info.value.code == "CONFIG_MISSING"
    assert "DASHSCOPE_API_KEY" in exc_info.value.details["missing"]


def test_metrics_counts_validation_errors(sample_settings):
    with open_service(sample_settings, llm=FakeLLM()) as service:
        service.ask("BM25 是什么")
        with pytest.raises(CompassError):
            service.ask("")
        snap = service.metrics.snapshot()
        assert snap["requests_total"] == 2
        assert snap["by_code"].get("INVALID_PARAMETER") == 1
        assert snap["errors_total"] == 1
        assert snap["latency_ms"]["count"] == 2
        assert snap["in_flight"] == 0


def test_e2e_fake_provider_429_retry_then_recovery(tmp_path: Path):
    server = create_server("127.0.0.1", 0, admin_enabled=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    service = None
    try:
        notes = write_notes(
            tmp_path / "notes",
            {"alpha.md": "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。"},
        )
        settings = make_test_settings(
            tmp_path,
            notes_dir=notes,
            api_key="test-key",
            base_url=f"http://{host}:{port}/v1",
            chat_model="fake-chat",
            embedding_model="fake-embedding",
            embedding_backend="provider",
            llm_timeout=5.0,
            embedding_timeout=5.0,
            llm_max_retries=2,
            retry_backoff=0.0,
        )
        service = RAGService.create(settings)
        # 前 2 次 chat 调用 429：服务端重试（上限 2 次重试）后恢复正常
        server.state.set_faults(chat={"mode": "status", "status": 429, "times": 2})
        result = service.ask("BM25 的 b 参数默认值是多少？", request_id="req-fault-recover")
        assert result.code == "OK"
        assert server.state.snapshot()["fault_hits"]["chat"] == 2
        # 故障次数耗尽后系统错误分类正确且可恢复
        server.state.set_faults(chat={"mode": "status", "status": 429, "times": 30})
        with pytest.raises(CompassError) as exc_info:
            service.ask("BM25 的 b 参数默认值是多少？", request_id="req-fault-stuck")
        assert exc_info.value.code == "MODEL_RATE_LIMITED"
        assert exc_info.value.details["attempts"] == 3
        server.state.reset()
        result = service.ask("BM25 的 b 参数默认值是多少？", request_id="req-fault-cleared")
        assert result.code == "OK"
    finally:
        if service is not None:
            close_service(service)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
