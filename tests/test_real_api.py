"""真实 API 连通性测试：默认跳过，显式开启才运行。

开启方式（仅在有可用密钥的本机执行）：
    $env:LLM_COMPASS_RUN_REAL_API = "1"
    python -m pytest tests/test_real_api.py -q

密钥只从环境变量/`.env` 读取；本测试只做一次极小的连通性调用，
不进入任何正式评测分母，也不会打印密钥。
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("LLM_COMPASS_RUN_REAL_API") != "1",
    reason="真实 API 测试默认跳过；设置 LLM_COMPASS_RUN_REAL_API=1 后才运行",
)


def test_real_chat_connectivity_probe():
    from llm_compass.config import Settings
    from llm_compass.providers import build_chat_model
    from llm_compass.real_eval import probe_chat_model

    settings = Settings.from_env(require_chat=True)
    result = probe_chat_model(build_chat_model(settings), prompt="只回复两个字：连通")
    assert result["ok"], {
        "error_code": result.get("error_code"),
        "error_message": result.get("error_message"),
    }
    usage = result.get("usage")
    if usage is not None:
        assert int(usage.get("total_tokens", 0)) > 0
