"""第三阶段 API 边界：liveness/readiness 分离、/metrics、请求体上限、背压参数。"""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import api as api_module
from llm_compass.errors import CompassError
from tests.helpers import FakeLLM, close_service, make_service


def test_livez_alive_but_readyz_and_health_fail_on_startup_error(monkeypatch):
    secret = "sk-live-secret-123456"

    def failing_from_env(*args, **kwargs):
        raise CompassError(
            "CONFIG_MISSING",
            f"缺少配置 DASHSCOPE_API_KEY (key={secret})",
            details={"missing": ["DASHSCOPE_API_KEY"]},
            hint="见 .env.example",
        )

    monkeypatch.setattr(api_module.Settings, "from_env", failing_from_env)
    monkeypatch.setenv("DASHSCOPE_API_KEY", secret)
    with TestClient(api_module.create_app()) as client:
        live = client.get("/livez", headers={"X-Request-ID": "live-1"})
        assert live.status_code == 200
        assert live.json()["status"] == "alive"
        assert live.json()["request_id"] == "live-1"

        ready = client.get("/readyz", headers={"X-Request-ID": "ready-1"})
        assert ready.status_code == 503
        assert ready.json()["code"] == "CONFIG_MISSING"
        assert ready.json()["request_id"] == "ready-1"
        assert secret not in ready.text

        # /health 保持兼容语义：就绪探针（未就绪 503）
        health = client.get("/health")
        assert health.status_code == 503
        assert health.json()["code"] == "CONFIG_MISSING"

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        body = metrics.json()
        assert body["ready"] is False
        assert body["startup_error_code"] == "CONFIG_MISSING"
        assert body["metrics"]["requests_total"] == 0
        assert secret not in metrics.text

        ask = client.post("/ask", json={"question": "BM25"})
        assert ask.status_code == 503
        assert ask.json()["code"] == "CONFIG_MISSING"


def test_readyz_ok_and_semantic_refusal_keeps_ready(sample_settings):
    service = make_service(sample_settings, llm=FakeLLM(route="notes", grade="no"))
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            ready = client.get("/readyz")
            assert ready.status_code == 200
            assert ready.json()["status"] == "ready"
            assert ready.json()["concurrency"]["max_concurrent_requests"] >= 1

            refused = client.post("/ask", json={"question": "不存在的问题xyz"})
            assert refused.status_code == 200
            assert refused.json()["code"] == "INSUFFICIENT_EVIDENCE"

            ready_after = client.get("/readyz")
            assert ready_after.status_code == 200
            live = client.get("/livez")
            assert live.status_code == 200
    finally:
        close_service(service)


def test_metrics_endpoint_counts_and_hides_secrets(sample_settings, monkeypatch):
    secret = "sk-metrics-secret-123456"
    settings = replace(sample_settings, api_key=secret)
    service = make_service(settings, llm=FakeLLM(route="notes", grade="yes"))
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            client.post("/ask", json={"question": "BM25 的 b 参数"}, headers={"X-Request-ID": "m-1"})
            metrics = client.get("/metrics")
            assert metrics.status_code == 200
            body = metrics.json()
            assert body["ready"] is True
            snap = body["metrics"]
            assert snap["requests_total"] >= 1
            assert snap["by_code"].get("OK", 0) >= 1
            assert snap["by_http_status"].get("200", 0) >= 1
            assert snap["latency_ms"]["count"] >= 1
            assert secret not in metrics.text
            assert "api_key" not in metrics.text
    finally:
        close_service(service)
    _ = monkeypatch


def test_request_body_too_large_returns_413(sample_settings):
    settings = replace(sample_settings, max_request_body_bytes=2048)
    service = make_service(settings, llm=FakeLLM())
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            big = "x" * 5000
            response = client.post(
                "/ask",
                json={"question": big},
                headers={"X-Request-ID": "req-big"},
            )
            assert response.status_code == 413
            assert response.headers["X-Request-ID"] == "req-big"
            data = response.json()
            assert data["code"] == "REQUEST_TOO_LARGE"
            assert data["request_id"] == "req-big"
            assert data["retryable"] is False
            assert data["details"]["max_request_body_bytes"] == 2048

            ok = client.post("/ask", json={"question": "BM25"}, headers={"X-Request-ID": "req-small"})
            assert ok.status_code == 200
    finally:
        close_service(service)


def test_api_passes_zero_slot_wait_for_backpressure(sample_settings, monkeypatch):
    service = make_service(sample_settings, llm=FakeLLM())
    captured: dict = {}

    def capturing_ask(question, request_id=None, **kwargs):
        captured.update(kwargs)
        captured["request_id"] = request_id
        raise CompassError(
            "SERVICE_BUSY",
            "满载",
            details={"max_concurrent_requests": 1},
            hint="稍后重试",
        )

    monkeypatch.setattr(service, "ask", capturing_ask)
    try:
        with TestClient(api_module.create_app(service=service)) as client:
            response = client.post(
                "/ask", json={"question": "BM25"}, headers={"X-Request-ID": "req-busy-api"}
            )
            assert response.status_code == 503
            assert response.json()["code"] == "SERVICE_BUSY"
            assert response.json()["retryable"] is True
            assert captured.get("slot_wait_seconds") == 0.0
            assert captured.get("request_id") == "req-busy-api"
    finally:
        close_service(service)


def test_access_log_contains_request_id_but_not_secret_or_question(sample_settings, monkeypatch, caplog):
    secret = "sk-accesslog-secret-123456"
    settings = replace(sample_settings, api_key=secret)
    service = make_service(settings, llm=FakeLLM())

    def failing_ask(question, request_id=None, **kwargs):
        raise CompassError("MODEL_TIMEOUT", f"slow key={secret}", hint="稍后重试")

    monkeypatch.setattr(service, "ask", failing_ask)
    try:
        with caplog.at_level(logging.INFO, logger="llm_compass.api"):
            with TestClient(api_module.create_app(service=service)) as client:
                response = client.post(
                    "/ask",
                    json={"question": "敏感问题不应进日志"},
                    headers={"X-Request-ID": "req-log-1"},
                )
        assert response.status_code == 504
        assert "req-log-1" in caplog.text
        assert "duration_ms=" in caplog.text
        assert secret not in caplog.text
        assert "敏感问题不应进日志" not in caplog.text
        assert secret not in response.text
    finally:
        close_service(service)
