from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import api as api_module
from llm_compass.config import Settings
from llm_compass.errors import CompassError
from tests.helpers import FakeLLM, close_service, make_service


def test_api_ask_success_health_and_static_page(sample_settings, sample_notes, tmp_path):
    service = make_service(sample_settings, llm=FakeLLM(route="notes", grade="yes"))
    try:
        # 显式指向不存在的 dist：本用例锁定原生页回退，不受本地已构建 Vue 产物影响。
        app = api_module.create_app(service=service, frontend_dist=tmp_path / "missing-dist")
        with TestClient(app) as client:
            response = client.post(
                "/ask",
                json={"question": "BM25 的 b 参数默认值是多少？"},
                headers={"X-Request-ID": "req-abc-123"},
            )
            assert response.status_code == 200
            assert response.headers["X-Request-ID"] == "req-abc-123"
            data = response.json()
            assert data["request_id"] == "req-abc-123"
            assert data["code"] == "OK"
            assert data["outcome"] == "answered"
            assert data["route"] == "notes"
            assert data["grade"] == "yes"
            assert "alpha.md" in data["sources"]
            assert data["retrieved_count"] >= 1
            assert "根据笔记内容回答" in data["answer"]

            health = client.get("/health", headers={"X-Request-ID": "health-1"})
            assert health.status_code == 200
            health_data = health.json()
            assert health_data["status"] == "ok"
            assert health_data["request_id"] == "health-1"
            assert health_data["index"]["chunk_count"] >= 3
            assert "api_key" not in str(health_data)

            root = client.get("/")
            assert root.status_code == 200
            assert "LLM Compass" in root.text
            assert "sources" in root.text
    finally:
        close_service(service)


def test_api_generates_request_id_when_header_missing_or_invalid(sample_settings):
    service = make_service(sample_settings, llm=FakeLLM())
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post("/ask", json={"question": "BM25 是什么"})
            assert response.status_code == 200
            assert response.json()["request_id"]
            assert response.headers["X-Request-ID"] == response.json()["request_id"]

            injected = client.post(
                "/ask",
                json={"question": "BM25 是什么"},
                headers={"X-Request-ID": "bad id with spaces"},
            )
            assert injected.status_code == 200
            assert injected.json()["request_id"] != "bad id with spaces"
            assert injected.headers["X-Request-ID"] == injected.json()["request_id"]
    finally:
        close_service(service)


def test_api_semantic_refusal_is_200_with_structured_code(sample_settings):
    service = make_service(sample_settings, llm=FakeLLM(route="notes", grade="no"))
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post("/ask", json={"question": "笔记里没有的问题"})
            assert response.status_code == 200
            data = response.json()
            assert data["code"] == "INSUFFICIENT_EVIDENCE"
            assert data["outcome"] == "no_answer"
            assert data["grade"] == "no"
            assert data["sources"] == []
            assert data["request_id"]
    finally:
        close_service(service)


@pytest.mark.parametrize(
    "payload",
    [
        {"question": ""},
        {"question": "   "},
        {},
        {"question": "hi", "extra": 1},
        {"question": 123},
    ],
)
def test_api_parameter_errors_return_400_with_request_id(sample_settings, payload):
    service = make_service(sample_settings, llm=FakeLLM())
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post(
                "/ask", json=payload, headers={"X-Request-ID": "req-bad"}
            )
            assert response.status_code == 400
            assert response.headers["X-Request-ID"] == "req-bad"
            data = response.json()
            assert data["code"] == "INVALID_PARAMETER"
            assert data["request_id"] == "req-bad"
            assert data["retryable"] is False
            assert data["hint"]
    finally:
        close_service(service)


def test_api_malformed_json_is_parameter_error(sample_settings):
    service = make_service(sample_settings, llm=FakeLLM())
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post(
                "/ask",
                content="{bad json",
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 400
            data = response.json()
            assert data["code"] == "INVALID_PARAMETER"
            assert data["request_id"]
    finally:
        close_service(service)


@pytest.mark.parametrize(
    ("code", "status", "retryable"),
    [
        ("MODEL_TIMEOUT", 504, True),
        ("MODEL_RATE_LIMITED", 429, True),
        ("MODEL_UNAVAILABLE", 503, True),
        ("DEPENDENCY_UNAVAILABLE", 503, False),
        ("INDEX_INCOMPATIBLE", 409, False),
        ("INDEX_READ_FAILED", 500, False),
    ],
)
def test_api_maps_compass_errors_to_stable_status_and_code(
    sample_settings, monkeypatch, code, status, retryable
):
    service = make_service(sample_settings, llm=FakeLLM())

    def failing_ask(question, request_id=None, **kwargs):
        raise CompassError(
            code,
            f"模拟错误 {code}",
            details={"stage": "test"},
            hint="检查配置或稍后重试",
        )

    monkeypatch.setattr(service, "ask", failing_ask)
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post(
                "/ask",
                json={"question": "BM25"},
                headers={"X-Request-ID": f"req-{code}"},
            )
            assert response.status_code == status
            assert response.headers["X-Request-ID"] == f"req-{code}"
            data = response.json()
            assert data["code"] == code
            assert data["request_id"] == f"req-{code}"
            assert data["retryable"] is retryable
            assert data["message"]
            assert data["hint"] == "检查配置或稍后重试"
            assert data["details"] == {"stage": "test"}
    finally:
        close_service(service)


def test_api_error_redacts_secret_and_request_id_consistency(sample_settings, monkeypatch):
    secret = "sk-test-secret-abcdef123456"
    settings = replace(sample_settings, api_key=secret)
    service = make_service(settings, llm=FakeLLM())

    def failing_ask(question, request_id=None, **kwargs):
        raise CompassError(
            "MODEL_ERROR",
            f"upstream failed with key {secret}",
            details={"raw": secret},
            hint=f"check {secret}",
        )

    monkeypatch.setattr(service, "ask", failing_ask)
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post(
                "/ask",
                json={"question": "BM25"},
                headers={"X-Request-ID": "req-redact"},
            )
            assert response.status_code == 502
            text = response.text
            assert secret not in text
            assert "***" in text
            data = response.json()
            assert data["request_id"] == "req-redact"
            assert response.headers["X-Request-ID"] == "req-redact"
    finally:
        close_service(service)


def test_api_startup_missing_config_returns_clear_503_everywhere():
    with TestClient(api_module.create_app()) as client:
        ask_response = client.post(
            "/ask", json={"question": "BM25"}, headers={"X-Request-ID": "req-cfg"}
        )
        assert ask_response.status_code == 503
        assert ask_response.headers["X-Request-ID"] == "req-cfg"
        data = ask_response.json()
        assert data["code"] == "CONFIG_MISSING"
        assert data["request_id"] == "req-cfg"
        assert "DASHSCOPE_API_KEY" in data["message"]
        assert ".env.example" in data["hint"]
        assert data["retryable"] is False

        health_response = client.get("/health", headers={"X-Request-ID": "req-h"})
        assert health_response.status_code == 503
        health_data = health_response.json()
        assert health_data["code"] == "CONFIG_MISSING"
        assert health_data["request_id"] == "req-h"
        assert health_data["hint"]


def test_api_startup_index_incompatible_exposes_409_on_ask_and_503_on_health(
    monkeypatch,
):
    monkeypatch.setattr(
        api_module.Settings, "from_env", lambda *args, **kwargs: Settings.offline()
    )

    def failing_create(*args, **kwargs):
        raise CompassError(
            "INDEX_INCOMPATIBLE",
            "检测到索引配置变化（embedding_model）",
            details={"changed_fields": ["embedding_model"]},
            hint="运行 --rebuild-index",
        )

    monkeypatch.setattr(api_module.RAGService, "create", failing_create)
    with TestClient(api_module.create_app()) as client:
        ask_response = client.post(
            "/ask", json={"question": "BM25"}, headers={"X-Request-ID": "req-idx"}
        )
        assert ask_response.status_code == 409
        assert ask_response.json()["code"] == "INDEX_INCOMPATIBLE"
        assert ask_response.json()["request_id"] == "req-idx"
        assert "--rebuild-index" in ask_response.json()["hint"]

        health = client.get("/health", headers={"X-Request-ID": "req-idx-h"})
        assert health.status_code == 503
        assert health.json()["code"] == "INDEX_INCOMPATIBLE"
        assert health.json()["request_id"] == "req-idx-h"
