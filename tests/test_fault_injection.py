"""fake provider 故障注入：状态码/延迟/断连/有限次后恢复 + admin 默认关闭。"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import Iterator

import pytest

from scripts.fake_provider import create_server, parse_fault_spec
from tests.test_providers import StatusError


def _post(url: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


@contextmanager
def fake_server(admin_enabled: bool = True) -> Iterator[tuple[str, object]]:
    server = create_server("127.0.0.1", 0, admin_enabled=admin_enabled)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}", server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


CHAT_PAYLOAD = {
    "model": "fake-chat",
    "messages": [{"role": "user", "content": "你好"}],
    "input": None,
}
EMBED_PAYLOAD = {"model": "fake-embedding", "input": ["hello"]}


def test_parse_fault_spec_formats():
    assert parse_fault_spec("").mode == "none"
    spec = parse_fault_spec("status:429:3")
    assert (spec.mode, spec.status, spec.remaining) == ("status", 429, 3)
    spec = parse_fault_spec("status:500:2:0.5")
    assert (spec.status, spec.remaining, spec.delay_seconds) == (500, 2, 0.5)
    spec = parse_fault_spec("delay:1.5:4")
    assert (spec.mode, spec.delay_seconds, spec.remaining) == ("delay", 1.5, 4)
    spec = parse_fault_spec("drop:2")
    assert (spec.mode, spec.remaining) == ("drop", 2)
    spec = parse_fault_spec({"mode": "status", "status": 503, "times": 7})
    assert (spec.status, spec.remaining) == (503, 7)
    with pytest.raises(ValueError):
        parse_fault_spec("bogus:1:2:3:4")


def test_admin_disabled_by_default():
    with fake_server(admin_enabled=False) as (base, _server):
        status, _ = _get(f"{base}/__admin/state")
        assert status == 403
        status, _ = _post(f"{base}/__admin/faults", {"chat": {"mode": "status", "status": 429, "times": 1}})
        assert status == 403
        # 正常聊天接口不受影响
        status, _ = _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)
        assert status == 200


def test_status_fault_recovers_after_times_exhausted():
    with fake_server() as (base, server):
        status, body = _post(
            f"{base}/__admin/faults",
            {"chat": {"mode": "status", "status": 429, "times": 2, "message": "slow down"}},
        )
        assert status == 200
        assert _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)[0] == 429
        assert _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)[0] == 429
        assert _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)[0] == 200
        snap = server.state.snapshot()
        assert snap["fault_hits"]["chat"] == 2
        assert snap["faults"]["chat"]["remaining"] == 0


def test_embedding_status_fault_then_recovers():
    with fake_server() as (base, server):
        _post(f"{base}/__admin/faults", {"embedding": "status:500:1"})
        assert _post(f"{base}/v1/embeddings", EMBED_PAYLOAD)[0] == 500
        assert _post(f"{base}/v1/embeddings", EMBED_PAYLOAD)[0] == 200
        assert server.state.snapshot()["fault_hits"]["embedding"] == 1


def test_delay_fault_sleeps_then_responds():
    with fake_server() as (base, _server):
        _post(f"{base}/__admin/faults", {"chat": {"mode": "delay", "delay_seconds": 0.3, "times": 1}})
        started = time.perf_counter()
        status, _ = _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)
        elapsed = time.perf_counter() - started
        assert status == 200
        assert elapsed >= 0.3
        # 用尽后不再延迟
        started = time.perf_counter()
        _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)
        assert time.perf_counter() - started < 0.3


def test_drop_fault_disconnects_then_recovers():
    with fake_server() as (base, _server):
        _post(f"{base}/__admin/faults", {"chat": {"mode": "drop", "times": 1}})
        with pytest.raises(Exception):  # noqa: B017 - 断连的客户端异常形态因平台而异
            _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)
        assert _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)[0] == 200


def test_env_fault_spec_applies_at_startup(monkeypatch):
    monkeypatch.setenv("FAKE_PROVIDER_FAULT_CHAT", "status:503:1")
    with fake_server(admin_enabled=False) as (base, _server):
        assert _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)[0] == 503
        assert _post(f"{base}/v1/chat/completions", CHAT_PAYLOAD)[0] == 200


def test_admin_state_and_reset():
    with fake_server() as (base, _server):
        _post(f"{base}/__admin/faults", {"chat": "status:429:5"})
        status, body = _get(f"{base}/__admin/state")
        assert status == 200
        assert body["faults"]["chat"]["remaining"] == 5
        status, body = _post(f"{base}/__admin/reset", {})
        assert status == 200
        assert body["faults"]["chat"]["mode"] == "none"
        assert body["chat_calls"] == 0


def test_invalid_fault_spec_via_admin_returns_400():
    with fake_server() as (base, _server):
        status, body = _post(f"{base}/__admin/faults", {"chat": "bogus:1:2:3:4"})
        assert status == 400
        assert "message" in body["error"]


def test_status_error_helper_shared_shape():
    # 保持与 test_providers 的 StatusError 形态一致（status_code 属性）。
    assert StatusError(429).status_code == 429
