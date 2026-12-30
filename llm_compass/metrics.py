"""轻量进程内指标：请求计数、业务码/HTTP 状态分布与延迟汇总。

只存内存计数器与汇总量（不存每条请求明细），供 ``GET /metrics`` 与
压测脚本读取；不引入任何重型监控栈。计数器线程安全。
"""

from __future__ import annotations

import threading
import time
from typing import Any

# 语义拒答类业务码是 HTTP 200 的正常业务结果，不计入错误。
_SEMANTIC_OK_CODES = {"OK", "EMPTY_KNOWLEDGE_BASE", "NO_RETRIEVAL_RESULT", "INSUFFICIENT_EVIDENCE"}


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_at = time.monotonic()
        self._requests_total = 0
        self._errors_total = 0
        self._by_code: dict[str, int] = {}
        self._by_http_status: dict[str, int] = {}
        self._in_flight = 0
        self._peak_in_flight = 0
        self._latency_count = 0
        self._latency_sum_ms = 0.0
        self._latency_max_ms = 0.0

    def request_started(self) -> None:
        with self._lock:
            self._in_flight += 1
            self._peak_in_flight = max(self._peak_in_flight, self._in_flight)

    def request_finished(self) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    def record_ask(self, code: str, duration_ms: float, *, http_status: int | None = None) -> None:
        """记录一次 ask 的最终业务码与耗时；系统错误才计 errors_total。"""

        with self._lock:
            self._requests_total += 1
            self._by_code[code] = self._by_code.get(code, 0) + 1
            if code not in _SEMANTIC_OK_CODES:
                self._errors_total += 1
            if http_status is not None:
                key = str(http_status)
                self._by_http_status[key] = self._by_http_status.get(key, 0) + 1
            self._latency_count += 1
            self._latency_sum_ms += max(duration_ms, 0.0)
            self._latency_max_ms = max(self._latency_max_ms, duration_ms)

    def record_http(self, status: int) -> None:
        with self._lock:
            key = str(status)
            self._by_http_status[key] = self._by_http_status.get(key, 0) + 1

    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            count = self._latency_count
            return {
                "uptime_seconds": round(time.monotonic() - self._started_at, 3),
                "requests_total": self._requests_total,
                "errors_total": self._errors_total,
                "in_flight": self._in_flight,
                "peak_in_flight": self._peak_in_flight,
                "by_code": dict(sorted(self._by_code.items())),
                "by_http_status": dict(sorted(self._by_http_status.items())),
                "latency_ms": {
                    "count": count,
                    "avg": round(self._latency_sum_ms / count, 3) if count else 0.0,
                    "max": round(self._latency_max_ms, 3),
                },
            }
