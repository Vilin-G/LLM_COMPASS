"""环境配置加载、校验与索引配置指纹。"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from dotenv import load_dotenv

from .errors import CompassError

BASE_DIR = Path(__file__).resolve().parent.parent

# 项目运行时模型/索引固定参数。
COLLECTION_NAME = "langchain"
INDEX_SCHEMA_VERSION = "2"
DEFAULT_CHUNK_SIZE = 500
DEFAULT_CHUNK_OVERLAP = 60
DEFAULT_TOP_K = 3
DEFAULT_CANDIDATE_K = 20
DEFAULT_RRF_K = 60
DEFAULT_DISTANCE_SPACE = "l2"
DEFAULT_OFFLINE_EMBEDDING_MODEL = "hash-embed-v1"
DEFAULT_OFFLINE_EMBEDDING_DIM = 256

EMBEDDING_BACKENDS = ("provider", "offline")
DISTANCE_SPACES = ("l2", "cosine")

_PLACEHOLDER_VALUES = {
    "your_api_key_here",
    "your-api-key-here",
    "your_model_here",
    "changeme",
    "change_me",
    "replace_me",
    "replace-me",
}
_PLACEHOLDER_HOSTS = {"your-compatible-endpoint", "your-compatible-endpoint.example"}

@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
    base_url: str = ""
    chat_model: str = ""
    embedding_model: str = ""
    embedding_backend: str = "provider"
    notes_dir: Path = BASE_DIR / "notes"
    chroma_dir: Path = BASE_DIR / "chroma_db"
    chunk_size: int = DEFAULT_CHUNK_SIZE
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP
    top_k: int = DEFAULT_TOP_K
    candidate_k: int = DEFAULT_CANDIDATE_K
    rrf_k: int = DEFAULT_RRF_K
    distance_space: str = DEFAULT_DISTANCE_SPACE
    offline_embedding_dim: int = DEFAULT_OFFLINE_EMBEDDING_DIM
    llm_timeout: float = 20.0
    llm_max_retries: int = 1
    embedding_timeout: float = 15.0
    embedding_max_retries: int = 1
    retry_backoff: float = 0.5
    auto_rebuild_on_config_change: bool = False

    @classmethod
    def offline(
        cls,
        *,
        notes_dir: Path | str | None = None,
        chroma_dir: Path | str | None = None,
        **overrides: Any,
    ) -> "Settings":
        """构造离线确定性嵌入配置（评测/测试/无密钥复现用）。"""

        values: dict[str, Any] = {
            "embedding_backend": "offline",
            "embedding_model": DEFAULT_OFFLINE_EMBEDDING_MODEL,
            "offline_embedding_dim": DEFAULT_OFFLINE_EMBEDDING_DIM,
        }
        if notes_dir is not None:
            values["notes_dir"] = Path(notes_dir)
        if chroma_dir is not None:
            values["chroma_dir"] = Path(chroma_dir)
        values.update(overrides)
        return cls(**values)

    def index_config(self) -> dict[str, Any]:
        """影响向量索引兼容性的全部配置。"""

        return {
            "schema_version": INDEX_SCHEMA_VERSION,
            "collection_name": COLLECTION_NAME,
            "embedding_backend": self.embedding_backend,
            "embedding_model": self.embedding_model,
            "offline_embedding_dim": (
                self.offline_embedding_dim if self.embedding_backend == "offline" else None
            ),
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "distance_space": self.distance_space,
        }

    def config_fingerprint(self) -> str:
        payload = json.dumps(
            self.index_config(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def public_dict(self) -> dict[str, Any]:
        """可安全写入健康检查/日志的配置摘要（不含密钥）。"""

        return {
            "embedding_backend": self.embedding_backend,
            "embedding_model": self.embedding_model,
            "chat_model": self.chat_model,
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "top_k": self.top_k,
            "candidate_k": self.candidate_k,
            "rrf_k": self.rrf_k,
            "distance_space": self.distance_space,
            "notes_dir": str(self.notes_dir),
            "chroma_dir": str(self.chroma_dir),
        }

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        require_chat: bool = True,
        load_env_file: bool = True,
    ) -> "Settings":
        if env is None:
            if load_env_file:
                load_dotenv(str(BASE_DIR / ".env"))
            env = os.environ

        def get(name: str, default: str = "") -> str:
            value = env.get(name, default)
            return value.strip() if isinstance(value, str) else str(value).strip()

        embedding_backend = get("EMBEDDING_BACKEND", "provider").lower() or "provider"
        if embedding_backend not in EMBEDDING_BACKENDS:
            raise CompassError(
                "CONFIG_INVALID",
                f"EMBEDDING_BACKEND={embedding_backend!r} 不受支持，只能是 "
                + " / ".join(EMBEDDING_BACKENDS),
                details={"field": "EMBEDDING_BACKEND", "allowed": list(EMBEDDING_BACKENDS)},
                hint="默认使用 provider；离线评测可在命令行传 --backend offline，无需设置此变量。",
            )

        need_provider = require_chat or embedding_backend == "provider"
        required: list[str] = []
        if need_provider:
            required.extend(["DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL"])
        if require_chat:
            required.append("CHAT_MODEL")
        if embedding_backend == "provider":
            required.append("EMBEDDING_MODEL")

        raw: dict[str, str] = {key: get(key) for key in set(required)}
        missing = [key for key in required if not raw.get(key)]
        if missing:
            raise CompassError(
                "CONFIG_MISSING",
                "缺少必要的模型/嵌入配置：" + ", ".join(missing),
                details={"missing": missing},
                hint=(
                    "请在项目根目录复制 .env.example 为 .env，并填写："
                    + "、".join(missing)
                    + "；不要提交 .env 或把密钥写进代码。"
                ),
            )

        invalid: list[str] = []
        invalid_messages: list[str] = []
        if need_provider:
            api_key = raw["DASHSCOPE_API_KEY"]
            if api_key.lower() in _PLACEHOLDER_VALUES or api_key.lower().startswith("your_"):
                invalid.append("DASHSCOPE_API_KEY")
                invalid_messages.append("DASHSCOPE_API_KEY 仍是模板占位值")
            base_url = raw["DASHSCOPE_BASE_URL"].rstrip("/")
            parsed = urlparse(base_url)
            placeholder_url = (
                parsed.hostname in _PLACEHOLDER_HOSTS
                or (parsed.hostname or "").startswith("your-")
                or "your-compatible-endpoint" in base_url.lower()
            )
            if (
                placeholder_url
                or parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or any(ch.isspace() for ch in base_url)
            ):
                invalid.append("DASHSCOPE_BASE_URL")
                invalid_messages.append(
                    "DASHSCOPE_BASE_URL 必须是有效的 http(s) OpenAI 兼容接口地址"
                )
        else:
            api_key = get("DASHSCOPE_API_KEY")
            base_url = get("DASHSCOPE_BASE_URL").rstrip("/")

        if require_chat:
            chat_model = raw["CHAT_MODEL"]
            if chat_model.lower() in _PLACEHOLDER_VALUES or chat_model.lower().startswith("your_"):
                invalid.append("CHAT_MODEL")
                invalid_messages.append("CHAT_MODEL 仍是模板占位值")
        else:
            chat_model = get("CHAT_MODEL")

        if embedding_backend == "provider":
            embedding_model = raw["EMBEDDING_MODEL"]
            if (
                embedding_model.lower() in _PLACEHOLDER_VALUES
                or embedding_model.lower().startswith("your_")
            ):
                invalid.append("EMBEDDING_MODEL")
                invalid_messages.append("EMBEDDING_MODEL 仍是模板占位值")
        else:
            embedding_model = get("EMBEDDING_MODEL") or DEFAULT_OFFLINE_EMBEDDING_MODEL

        if invalid:
            raise CompassError(
                "CONFIG_INVALID",
                "配置校验失败：" + "；".join(invalid_messages),
                details={"invalid": invalid},
                hint=(
                    "请检查 .env 中的 API Key、接口地址与模型名；"
                    "接口地址示例：https://dashscope.aliyuncs.com/compatible-mode/v1。"
                ),
            )

        def parse_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
            raw_value = get(name)
            if not raw_value:
                return default
            try:
                value = float(raw_value)
            except ValueError as exc:
                raise CompassError(
                    "CONFIG_INVALID",
                    f"{name}={raw_value!r} 不是合法数字",
                    details={"field": name, "value": raw_value},
                    hint=f"{name} 需要在 {minimum} 到 {maximum} 之间。",
                ) from exc
            if not (minimum <= value <= maximum):
                raise CompassError(
                    "CONFIG_INVALID",
                    f"{name}={value} 超出允许范围 [{minimum}, {maximum}]",
                    details={"field": name, "value": value, "range": [minimum, maximum]},
                    hint=f"请把 {name} 设置在 {minimum} 到 {maximum} 之间。",
                )
            return value

        def parse_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
            raw_value = get(name)
            if not raw_value:
                return default
            try:
                value = int(raw_value)
            except ValueError as exc:
                raise CompassError(
                    "CONFIG_INVALID",
                    f"{name}={raw_value!r} 不是合法整数",
                    details={"field": name, "value": raw_value},
                    hint=f"{name} 需要在 {minimum} 到 {maximum} 之间。",
                ) from exc
            if not (minimum <= value <= maximum):
                raise CompassError(
                    "CONFIG_INVALID",
                    f"{name}={value} 超出允许范围 [{minimum}, {maximum}]",
                    details={"field": name, "value": value, "range": [minimum, maximum]},
                    hint=f"请把 {name} 设置在 {minimum} 到 {maximum} 之间。",
                )
            return value

        def parse_bool(name: str, default: bool) -> bool:
            raw_value = get(name)
            if not raw_value:
                return default
            lowered = raw_value.lower()
            if lowered in {"1", "true", "yes", "on"}:
                return True
            if lowered in {"0", "false", "no", "off"}:
                return False
            raise CompassError(
                "CONFIG_INVALID",
                f"{name}={raw_value!r} 不是合法布尔值",
                details={"field": name, "value": raw_value},
                hint=f"{name} 可用 1/0 或 true/false。",
            )

        def parse_path(name: str, default: Path) -> Path:
            raw_value = get(name)
            path = Path(raw_value) if raw_value else default
            if not path.is_absolute():
                path = BASE_DIR / path
            return path

        llm_timeout = parse_float(
            "LLM_TIMEOUT_SECONDS", 20.0, minimum=0.1, maximum=300.0
        )
        embedding_timeout = parse_float(
            "EMBEDDING_TIMEOUT_SECONDS", 15.0, minimum=0.1, maximum=300.0
        )
        retry_backoff = parse_float(
            "RETRY_BACKOFF_SECONDS", 0.5, minimum=0.0, maximum=10.0
        )
        llm_max_retries = parse_int("LLM_MAX_RETRIES", 1, minimum=0, maximum=5)
        embedding_max_retries = parse_int(
            "EMBEDDING_MAX_RETRIES", 1, minimum=0, maximum=5
        )
        auto_rebuild = parse_bool("INDEX_REBUILD_ON_CONFIG_CHANGE", False)

        return cls(
            api_key=api_key,
            base_url=base_url,
            chat_model=chat_model,
            embedding_model=embedding_model,
            embedding_backend=embedding_backend,
            notes_dir=parse_path("NOTES_DIR", BASE_DIR / "notes"),
            chroma_dir=parse_path("CHROMA_DIR", BASE_DIR / "chroma_db"),
            llm_timeout=llm_timeout,
            llm_max_retries=llm_max_retries,
            embedding_timeout=embedding_timeout,
            embedding_max_retries=embedding_max_retries,
            retry_backoff=retry_backoff,
            auto_rebuild_on_config_change=auto_rebuild,
        )


def validate_provider_fields(
    settings: Settings,
    *,
    need_chat: bool,
    need_embedding: bool,
) -> None:
    """校验已构造 Settings 的 provider 字段，供测试直接实例化 Settings 时使用。"""

    required: list[str] = []
    values: dict[str, str] = {}
    if need_chat or (need_embedding and settings.embedding_backend == "provider"):
        for key, value in (
            ("DASHSCOPE_API_KEY", settings.api_key),
            ("DASHSCOPE_BASE_URL", settings.base_url),
        ):
            values[key] = value.strip() if isinstance(value, str) else ""
            required.append(key)
    if need_chat:
        values["CHAT_MODEL"] = settings.chat_model.strip()
        required.append("CHAT_MODEL")
    if need_embedding and settings.embedding_backend == "provider":
        values["EMBEDDING_MODEL"] = settings.embedding_model.strip()
        required.append("EMBEDDING_MODEL")
    missing = [key for key in required if not values.get(key)]
    if missing:
        raise CompassError(
            "CONFIG_MISSING",
            "缺少必要的模型/嵌入配置：" + ", ".join(missing),
            details={"missing": missing},
            hint=(
                "请在项目根目录复制 .env.example 为 .env，并填写："
                + "、".join(missing)
                + "；不要提交 .env 或把密钥写进代码。"
            ),
        )
    if "DASHSCOPE_API_KEY" in values:
        key = values["DASHSCOPE_API_KEY"]
        if key.lower() in _PLACEHOLDER_VALUES or key.lower().startswith("your_"):
            raise CompassError(
                "CONFIG_INVALID",
                "DASHSCOPE_API_KEY 仍是模板占位值",
                details={"invalid": ["DASHSCOPE_API_KEY"]},
                hint="请把 .env 中的 DASHSCOPE_API_KEY 换成真实 Key。",
            )
    if "DASHSCOPE_BASE_URL" in values:
        base_url = values["DASHSCOPE_BASE_URL"].rstrip("/")
        parsed = urlparse(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or any(ch.isspace() for ch in base_url)
            or parsed.hostname in _PLACEHOLDER_HOSTS
            or (parsed.hostname or "").startswith("your-")
        ):
            raise CompassError(
                "CONFIG_INVALID",
                "DASHSCOPE_BASE_URL 必须是有效的 http(s) OpenAI 兼容接口地址",
                details={"invalid": ["DASHSCOPE_BASE_URL"]},
                hint="示例：DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1",
            )
    if settings.embedding_backend not in EMBEDDING_BACKENDS:
        raise CompassError(
            "CONFIG_INVALID",
            f"embedding_backend={settings.embedding_backend!r} 不受支持",
            details={"field": "embedding_backend", "allowed": list(EMBEDDING_BACKENDS)},
        )
    if settings.distance_space not in DISTANCE_SPACES:
        raise CompassError(
            "CONFIG_INVALID",
            f"distance_space={settings.distance_space!r} 不受支持",
            details={"field": "distance_space", "allowed": list(DISTANCE_SPACES)},
        )


def with_index_dirs(settings: Settings, notes_dir: Path, chroma_dir: Path) -> Settings:
    return replace(settings, notes_dir=notes_dir, chroma_dir=chroma_dir)
