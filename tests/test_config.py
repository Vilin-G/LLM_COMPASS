from __future__ import annotations

from dataclasses import replace

import pytest

from llm_compass.config import Settings, validate_provider_fields
from llm_compass.errors import CompassError

VALID_ENV = {
    "DASHSCOPE_API_KEY": "sk-test-secret-123456",
    "DASHSCOPE_BASE_URL": "https://example.invalid/v1",
    "CHAT_MODEL": "qwen-max",
    "EMBEDDING_MODEL": "qwen-embed",
}


def test_missing_config_lists_all_required_vars_actionably():
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(env={})
    error = exc_info.value
    assert error.code == "CONFIG_MISSING"
    assert error.http_status == 503
    assert error.exit_code == 2
    assert set(error.details["missing"]) == {
        "DASHSCOPE_API_KEY",
        "DASHSCOPE_BASE_URL",
        "CHAT_MODEL",
        "EMBEDDING_MODEL",
    }
    assert ".env.example" in (error.hint or "")
    assert "DASHSCOPE_API_KEY" in error.message


def test_placeholder_values_are_rejected_before_network_call():
    env = dict(VALID_ENV)
    env["DASHSCOPE_API_KEY"] = "your_api_key_here"
    env["DASHSCOPE_BASE_URL"] = "https://your-compatible-endpoint/v1"
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(env=env)
    error = exc_info.value
    assert error.code == "CONFIG_INVALID"
    assert error.http_status == 503
    assert set(error.details["invalid"]) == {
        "DASHSCOPE_API_KEY",
        "DASHSCOPE_BASE_URL",
    }
    assert "your_api_key_here" not in error.message


@pytest.mark.parametrize(
    "base_url",
    [
        "not-a-url",
        "ftp://example.invalid/v1",
        "https://",
        "https://example.invalid/v 1",
    ],
)
def test_invalid_base_url_is_config_invalid(base_url):
    env = dict(VALID_ENV)
    env["DASHSCOPE_BASE_URL"] = base_url
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(env=env)
    assert exc_info.value.code == "CONFIG_INVALID"
    assert "DASHSCOPE_BASE_URL" in exc_info.value.details["invalid"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("LLM_TIMEOUT_SECONDS", "abc"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "301"),
        ("EMBEDDING_TIMEOUT_SECONDS", "-1"),
        ("LLM_MAX_RETRIES", "6"),
        ("LLM_MAX_RETRIES", "-1"),
        ("EMBEDDING_MAX_RETRIES", "2.5"),
        ("RETRY_BACKOFF_SECONDS", "11"),
        ("INDEX_REBUILD_ON_CONFIG_CHANGE", "maybe"),
        ("EMBEDDING_BACKEND", "unknown"),
    ],
)
def test_invalid_numeric_or_flag_config_is_actionable(key, value):
    env = dict(VALID_ENV)
    env[key] = value
    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(env=env)
    error = exc_info.value
    assert error.code == "CONFIG_INVALID"
    assert error.http_status == 503
    assert error.details.get("field") == key or key in error.details.get("invalid", [])
    assert error.hint


def test_valid_env_parses_pinned_defaults_and_overrides():
    settings = Settings.from_env(env=VALID_ENV)
    assert settings.embedding_backend == "provider"
    assert settings.chunk_size == 500
    assert settings.chunk_overlap == 60
    assert settings.top_k == 3
    assert settings.candidate_k == 20
    assert settings.rrf_k == 60
    assert settings.distance_space == "l2"
    assert settings.llm_timeout == 20.0
    assert settings.llm_max_retries == 1
    assert settings.embedding_timeout == 15.0
    assert settings.embedding_max_retries == 1
    assert settings.retry_backoff == 0.5
    assert settings.auto_rebuild_on_config_change is False

    env = dict(VALID_ENV)
    env.update(
        {
            "LLM_TIMEOUT_SECONDS": "12.5",
            "LLM_MAX_RETRIES": "2",
            "EMBEDDING_TIMEOUT_SECONDS": "7",
            "EMBEDDING_MAX_RETRIES": "0",
            "RETRY_BACKOFF_SECONDS": "0.25",
            "INDEX_REBUILD_ON_CONFIG_CHANGE": "true",
            "NOTES_DIR": "custom_notes",
        }
    )
    overridden = Settings.from_env(env=env)
    assert overridden.llm_timeout == 12.5
    assert overridden.llm_max_retries == 2
    assert overridden.embedding_timeout == 7.0
    assert overridden.embedding_max_retries == 0
    assert overridden.retry_backoff == 0.25
    assert overridden.auto_rebuild_on_config_change is True
    assert overridden.notes_dir.is_absolute()
    assert overridden.notes_dir.name == "custom_notes"


def test_embedding_only_mode_does_not_require_chat_model():
    env = {
        "DASHSCOPE_API_KEY": "sk-test-secret-123456",
        "DASHSCOPE_BASE_URL": "https://example.invalid/v1",
        "EMBEDDING_MODEL": "qwen-embed",
    }
    settings = Settings.from_env(env=env, require_chat=False)
    assert settings.chat_model == ""
    assert settings.embedding_model == "qwen-embed"

    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(env=env, require_chat=True)
    assert exc_info.value.code == "CONFIG_MISSING"
    assert exc_info.value.details["missing"] == ["CHAT_MODEL"]


def test_offline_embedding_mode_can_be_built_without_credentials():
    settings = Settings.from_env(
        env={"EMBEDDING_BACKEND": "offline"}, require_chat=False
    )
    assert settings.embedding_backend == "offline"
    assert settings.embedding_model == "hash-embed-v1"
    assert settings.api_key == ""

    with pytest.raises(CompassError) as exc_info:
        Settings.from_env(env={"EMBEDDING_BACKEND": "offline"}, require_chat=True)
    assert exc_info.value.code == "CONFIG_MISSING"


def test_provider_field_validation_for_direct_settings():
    with pytest.raises(CompassError) as exc_info:
        validate_provider_fields(Settings(), need_chat=True, need_embedding=True)
    assert exc_info.value.code == "CONFIG_MISSING"

    bad = Settings(
        api_key="your_api_key_here",
        base_url="https://your-compatible-endpoint/v1",
        chat_model="qwen-max",
        embedding_model="qwen-embed",
    )
    with pytest.raises(CompassError) as exc_info:
        validate_provider_fields(bad, need_chat=True, need_embedding=True)
    assert exc_info.value.code == "CONFIG_INVALID"


def test_secrets_not_in_repr_or_public_dict():
    settings = Settings.from_env(env=VALID_ENV)
    assert VALID_ENV["DASHSCOPE_API_KEY"] not in repr(settings)
    assert "api_key" not in repr(settings)
    public = settings.public_dict()
    assert "api_key" not in public
    assert VALID_ENV["DASHSCOPE_API_KEY"] not in str(public)


def test_index_fingerprint_changes_with_embedding_and_key_index_config():
    base = Settings.offline()
    assert base.config_fingerprint() == Settings.offline().config_fingerprint()
    variants = [
        replace(base, embedding_model="hash-embed-v2"),
        replace(base, offline_embedding_dim=128),
        replace(base, chunk_size=400),
        replace(base, chunk_overlap=20),
        replace(base, distance_space="cosine"),
        replace(base, embedding_backend="provider", embedding_model="qwen-embed"),
    ]
    for variant in variants:
        assert variant.config_fingerprint() != base.config_fingerprint()


def test_retrieval_params_do_not_change_index_fingerprint():
    base = Settings.offline()
    changed = replace(base, top_k=5, candidate_k=30, rrf_k=10)
    assert changed.config_fingerprint() == base.config_fingerprint()
