from __future__ import annotations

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
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch):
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
