"""压测脚本纯函数与 HTTP 客户端路径单元测试。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scripts.load_test import _git_info, percentile, run_phase, summarize


def test_percentile_nearest_rank():
    values = [float(i) for i in range(1, 101)]  # 1..100
    assert percentile(values, 50) == 50.0
    assert percentile(values, 95) == 95.0
    assert percentile(values, 99) == 99.0
    assert percentile([], 95) == 0.0
    assert percentile([5.0], 99) == 5.0


def test_summarize_distribution_and_error_rate():
    rows = [
        {"http_status": 200, "code": "OK", "duration_ms": 10.0},
        {"http_status": 200, "code": "INSUFFICIENT_EVIDENCE", "duration_ms": 20.0},
        {"http_status": 429, "code": "MODEL_RATE_LIMITED", "duration_ms": 30.0},
        {"http_status": 0, "code": "CLIENT_TIMEOUT", "duration_ms": 40.0},
    ]
    summary = summarize(rows, elapsed_seconds=2.0)
    assert summary["requests"] == 4
    assert summary["errors"] == 2
    assert summary["error_rate"] == 0.5
    assert summary["throughput_rps"] == 2.0
    assert summary["by_http_status"] == {"0": 1, "200": 2, "429": 1}
    assert summary["by_code"]["MODEL_RATE_LIMITED"] == 1
    assert summary["latency_ms"]["avg"] == 25.0
    assert summary["latency_ms"]["max"] == 40.0


def test_git_info_survives_broken_git_config_env(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "10")
    monkeypatch.delenv("GIT_CONFIG_KEY_0", raising=False)
    info = _git_info()
    # 在 git 仓库内应能取到 HEAD（清除残缺 GIT_CONFIG_* 后）；非仓库环境允许 None
    assert "commit" in info and "dirty" in info


class _StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: A002
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = json.dumps({"code": "OK", "answer": "ok"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_run_phase_against_real_http_stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        summary, rows = run_phase(
            f"http://{host}:{port}",
            phase="unit", total=20, concurrency=20,
            questions=["BM25 是什么"], timeout=10.0,
        )
        assert len(rows) == 20
        assert summary["requests"] == 20
        assert summary["errors"] == 0
        assert summary["by_code"] == {"OK": 20}
        assert all(row["request_id"].startswith("load-unit-") for row in rows)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
