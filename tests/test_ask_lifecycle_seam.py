"""ask/ask_stream 共用外圈 seam 与 invoke_chat 无会话 seam 的回归测试。

锁定收敛后的不变量（行为与错误码不得回退）：
- ``invoke_chat`` 只做一次底层 chat 调用，不占槽位、不记 ask 指标、
  不读写任何会话/索引状态；
- 超时/槽位等待解析（``_effective_timeout``/``_effective_slot_wait``）
  与收敛前 ask/ask_stream 逐项一致；
- ``_AskSlot`` 准入满载时立即 SERVICE_BUSY 且不泄漏 in_flight 计数，
  正常 ask 后槽位归零（无双重释放/泄漏）。
"""

from __future__ import annotations

import pytest

from llm_compass.errors import CompassError
from llm_compass.service import _AskSlot
from tests.helpers import FakeLLM, open_service


def test_invoke_chat_is_stateless_and_records_no_ask_metrics(sample_settings):
    llm = FakeLLM(answer="一次补全的返回。")
    with open_service(sample_settings, llm=llm) as service:
        before = service.metrics.snapshot()
        text = service.invoke_chat("请补全这句话")
        after = service.metrics.snapshot()
        assert text == "一次补全的返回。"
        assert llm.kinds == ["answer"]  # 只调一次底层模型
        assert after["requests_total"] == before["requests_total"]
        assert after["by_code"] == before["by_code"]
        assert after["in_flight"] == 0


def test_effective_timeout_and_slot_wait_resolution(sample_settings):
    with open_service(sample_settings, llm=FakeLLM()) as service:
        configured = service.request_timeout_seconds
        assert service._effective_timeout(None) == configured or configured == 0
        assert service._effective_timeout(0) is None  # 0=禁用
        assert service._effective_timeout(2.5) == 2.5
        assert service._effective_slot_wait(5.0, None) == 5.0
        assert service._effective_slot_wait(None, None) == 30.0
        assert service._effective_slot_wait(5.0, 0.0) == 0.0
        busy = service._service_busy_error()
        assert busy.code == "SERVICE_BUSY"
        assert busy.http_status == 503
        timeout = service._request_timeout_error(3.0)
        assert timeout.code == "REQUEST_TIMEOUT"
        assert timeout.details["timeout_seconds"] == 3.0


def test_ask_slot_busy_when_full_and_no_leak(sample_settings):
    with open_service(sample_settings, llm=FakeLLM()) as service:
        held: list[_AskSlot] = []
        try:
            while True:
                slot = _AskSlot(service)
                try:
                    slot.admit(0.0)
                except CompassError as exc:
                    assert exc.code == "SERVICE_BUSY"
                    break
                held.append(slot)
            assert len(held) == service.max_concurrent_requests
            assert service.metrics.in_flight() == len(held)
        finally:
            for slot in held:
                slot.release_if_owned()
        assert service.metrics.in_flight() == 0


def test_sync_ask_after_seam_refactor_still_records_metrics(sample_settings):
    with open_service(sample_settings, llm=FakeLLM(route="notes", grade="yes")) as service:
        result = service.ask("BM25 的 b 参数默认值是多少？")
        assert result.code == "OK"
        snap = service.metrics.snapshot()
        assert snap["requests_total"] == 1
        assert snap["by_code"] == {"OK": 1}
        assert snap["in_flight"] == 0
        # 同步 ask 与流式 ask_stream 共用同一槽位池：流后计数同口径。
        events = list(service.ask_stream("BM25 的 b 参数默认值是多少？"))
        assert events[-1]["event"] == "final"
        snap2 = service.metrics.snapshot()
        assert snap2["requests_total"] == 2
        assert snap2["in_flight"] == 0
