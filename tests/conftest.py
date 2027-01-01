from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import SAMPLE_NOTES, make_test_settings, write_notes  # noqa: E402

_ENV_KEYS = (
    "DASHSCOPE_API_KEY",
    "DASHSCOPE_BASE_URL",
    "CHAT_MODEL",
    "EMBEDDING_MODEL",
    "EMBEDDING_BACKEND",
    "LLM_TIMEOUT_SECONDS",
    "EMBEDDING_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "EMBEDDING_MAX_RETRIES",
    "RETRY_BACKOFF_SECONDS",
    "INDEX_REBUILD_ON_CONFIG_CHANGE",
    "NOTES_DIR",
    "CHROMA_DIR",
    "LOG_LEVEL",
    "SEMANTIC_MODEL_ID",
    "SEMANTIC_MODEL_REVISION",
    "SEMANTIC_QUERY_INSTRUCTION",
    "SEMANTIC_DOC_INSTRUCTION",
    "SEMANTIC_NORMALIZE",
    "SEMANTIC_DEVICE",
    "SEMANTIC_BATCH_SIZE",
    "SEMANTIC_TIMEOUT_SECONDS",
    "SEMANTIC_CACHE_DIR",
    "SEMANTIC_LOCAL_FILES_ONLY",
    "EVIDENCE_GATE_MODE",
    # 第五阶段 B 安全配置：测试环境默认全部清空（各用例按需显式设置）。
    "SECURITY_MODE",
    "AUTH_REQUIRED",
    "LLM_COMPASS_BIND_HOST",
    "APP_HOST",
    "BIND_HOST",
    "ADMIN_USERNAME",
    "ADMIN_PASSWORD",
    "ADMIN_PASSWORD_HASH",
    "ADMIN_PASSWORD_HASH_FILE",
    "ADMIN_PASSWORD_FILE",
    "ADMIN_API_TOKEN_HASH",
    "ADMIN_API_TOKEN_HASH_FILE",
    "ADMIN_SESSION_STORE_PATH",
    "ADMIN_SESSION_IDLE_SECONDS",
    "ADMIN_SESSION_ABSOLUTE_SECONDS",
    "AUTH_COOKIE_SECURE",
    "TRUSTED_PROXY_HEADERS",
    "ADMIN_LOGIN_MAX_FAILURES",
    "ADMIN_LOGIN_IP_MAX_ATTEMPTS",
    "ADMIN_LOGIN_WINDOW_SECONDS",
    "ASK_RATE_LIMIT",
    "ASK_RATE_WINDOW_SECONDS",
    "AUTH_AUDIT_LOG_PATH",
    # 双角色访客配置（契约 §1）：防宿主环境污染测试。
    "GUEST_ACCESS_ENABLED",
    "GUEST_ASK_RATE_LIMIT",
    "GUEST_ASK_RATE_WINDOW_SECONDS",
    "GUEST_SESSION_SECONDS",
    "GUEST_SESSION_IDLE_SECONDS",
    "LLM_COMPASS_IN_DOCKER",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest):
    # 第五阶段最终联调修复：真实 API 门（LLM_COMPASS_RUN_REAL_API=1）只对
    # test_real_api.py 豁免环境清理与 .env 桩——否则门开启时凭据被删、.env 不加载，
    # 该测试必然 CONFIG_MISSING，门形同虚设。默认套件行为不变（仍全清理）。
    if (
        os.getenv("LLM_COMPASS_RUN_REAL_API") == "1"
        and request.node.path.name == "test_real_api.py"
    ):
        yield
        return
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        "llm_compass.config.load_dotenv", lambda *args, **kwargs: False
    )
    yield


@pytest.fixture
def sample_notes(tmp_path: Path) -> Path:
    return write_notes(tmp_path / "notes", SAMPLE_NOTES)


@pytest.fixture
def sample_settings(tmp_path: Path, sample_notes: Path):
    return make_test_settings(tmp_path, notes_dir=sample_notes)
