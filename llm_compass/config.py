"""环境配置加载、校验与索引配置指纹。"""

from __future__ import annotations

import hashlib
import ipaddress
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
DEFAULT_SEMANTIC_MODEL_ID = "BAAI/bge-small-zh-v1.5"
DEFAULT_SEMANTIC_MODEL_REVISION = "7999e1d3359715c523056ef9478215996d62a620"
DEFAULT_SEMANTIC_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
DEFAULT_SEMANTIC_DOC_INSTRUCTION = ""
DEFAULT_SEMANTIC_NORMALIZE = True
DEFAULT_SEMANTIC_DEVICE = "cpu"
DEFAULT_SEMANTIC_BATCH_SIZE = 32
DEFAULT_SEMANTIC_TIMEOUT_SECONDS = 60.0
DEFAULT_SEMANTIC_EMBEDDING_DIM = 512
SEMANTIC_DEVICES = ("cpu", "cuda", "auto")

EMBEDDING_BACKENDS = ("provider", "offline", "semantic")
DISTANCE_SPACES = ("l2", "cosine")
# 三态证据门模式（规则见 llm_compass/evidence_gate.py；此处复制取值避免循环导入）。
GATE_MODE_VALUES = ("gap_aware", "threshold_0.4", "threshold_0.5", "threshold_0.6", "legacy")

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

# 仓库支持的 provider 环境变量别名：优先规范名 DASHSCOPE_*，其余为等价 OpenAI 兼容别名。
API_KEY_ENV_NAMES = ("DASHSCOPE_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY")
BASE_URL_ENV_NAMES = ("DASHSCOPE_BASE_URL", "OPENAI_BASE_URL", "LLM_BASE_URL")
CHAT_MODEL_ENV_NAMES = ("CHAT_MODEL", "LLM_MODEL")


def base_url_source_type(base_url: str) -> str:
    """返回 base_url 的非敏感来源类型（不返回主机名/IP，便于写入报告与日志）。"""

    raw = (base_url or "").strip()
    if not raw:
        return "unset"
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if not host or parsed.scheme not in {"http", "https"}:
        return "invalid"
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".localhost"):
        return "localhost"
    if host == "dashscope.aliyuncs.com":
        return "dashscope_public_compatible_mode"
    if host.endswith(".aliyuncs.com"):
        return "aliyuncs_public"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "custom_public_host"
    return "private_ip" if ip.is_private or ip.is_loopback else "custom_public_ip"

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
    semantic_model_revision: str = DEFAULT_SEMANTIC_MODEL_REVISION
    semantic_query_instruction: str = DEFAULT_SEMANTIC_QUERY_INSTRUCTION
    semantic_doc_instruction: str = DEFAULT_SEMANTIC_DOC_INSTRUCTION
    semantic_normalize: bool = DEFAULT_SEMANTIC_NORMALIZE
    semantic_device: str = DEFAULT_SEMANTIC_DEVICE
    semantic_batch_size: int = DEFAULT_SEMANTIC_BATCH_SIZE
    semantic_timeout: float = DEFAULT_SEMANTIC_TIMEOUT_SECONDS
    semantic_cache_dir: str = ""
    semantic_local_files_only: bool = False
    semantic_embedding_dim: int = DEFAULT_SEMANTIC_EMBEDDING_DIM
    llm_timeout: float = 20.0
    llm_max_retries: int = 1
    # 真实生成参数（第四阶段评测时固定记录）：temperature 默认 0，max_tokens=0 表示不显式设置。
    llm_temperature: float = 0.0
    llm_max_tokens: int = 0
    llm_seed: int | None = None
    embedding_timeout: float = 15.0
    embedding_max_retries: int = 1
    retry_backoff: float = 0.5
    auto_rebuild_on_config_change: bool = False
    # 第五阶段三态证据门模式：gap_aware（默认候选）/ threshold_0.4 / threshold_0.5 /
    # threshold_0.6（纯覆盖率对照）/ legacy（二元基线）。规则见 llm_compass/evidence_gate.py。
    evidence_gate_mode: str = "gap_aware"
    # 第三阶段服务韧性边界：端到端请求超时（0=禁用）、并发上限/背压、请求体上限。
    request_timeout_seconds: float = 180.0
    max_concurrent_requests: int = 20
    max_request_body_bytes: int = 32768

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

    @classmethod
    def semantic(
        cls,
        *,
        notes_dir: Path | str | None = None,
        chroma_dir: Path | str | None = None,
        **overrides: Any,
    ) -> "Settings":
        """构造本地真实语义嵌入配置（BAAI/bge-small-zh-v1.5，CPU）。"""

        values: dict[str, Any] = {
            "embedding_backend": "semantic",
            "embedding_model": DEFAULT_SEMANTIC_MODEL_ID,
            "semantic_model_revision": DEFAULT_SEMANTIC_MODEL_REVISION,
            "semantic_query_instruction": DEFAULT_SEMANTIC_QUERY_INSTRUCTION,
            "semantic_doc_instruction": DEFAULT_SEMANTIC_DOC_INSTRUCTION,
            "semantic_normalize": DEFAULT_SEMANTIC_NORMALIZE,
            "semantic_device": DEFAULT_SEMANTIC_DEVICE,
            "semantic_batch_size": DEFAULT_SEMANTIC_BATCH_SIZE,
            "semantic_timeout": DEFAULT_SEMANTIC_TIMEOUT_SECONDS,
            "semantic_embedding_dim": DEFAULT_SEMANTIC_EMBEDDING_DIM,
        }
        if notes_dir is not None:
            values["notes_dir"] = Path(notes_dir)
        if chroma_dir is not None:
            values["chroma_dir"] = Path(chroma_dir)
        values.update(overrides)
        return cls(**values)

    def index_config(self) -> dict[str, Any]:
        """影响向量索引兼容性的全部配置。"""

        config: dict[str, Any] = {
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
        if self.embedding_backend == "semantic":
            from .semantic import semantic_runtime_versions

            config.update(
                {
                    "semantic_model_revision": self.semantic_model_revision,
                    "semantic_query_instruction": self.semantic_query_instruction,
                    "semantic_doc_instruction": self.semantic_doc_instruction,
                    "semantic_normalize": self.semantic_normalize,
                    "semantic_embedding_dim": self.semantic_embedding_dim,
                    "semantic_dependencies": semantic_runtime_versions(),
                }
            )
        return config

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
            "semantic_model_revision": (
                self.semantic_model_revision
                if self.embedding_backend == "semantic"
                else None
            ),
            "chat_model": self.chat_model,
            "llm_temperature": self.llm_temperature,
            "llm_max_tokens": self.llm_max_tokens,
            "llm_seed": self.llm_seed,
            "llm_timeout_seconds": self.llm_timeout,
            "llm_max_retries": self.llm_max_retries,
            "base_url_source_type": base_url_source_type(self.base_url),
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "top_k": self.top_k,
            "candidate_k": self.candidate_k,
            "rrf_k": self.rrf_k,
            "distance_space": self.distance_space,
            "notes_dir": str(self.notes_dir),
            "chroma_dir": str(self.chroma_dir),
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_concurrent_requests": self.max_concurrent_requests,
            "max_request_body_bytes": self.max_request_body_bytes,
            "evidence_gate_mode": self.evidence_gate_mode,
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

        def get_raw(name: str, default: str = "") -> str:
            value = env.get(name, default)
            return value if isinstance(value, str) else str(value)

        embedding_backend = get("EMBEDDING_BACKEND", "provider").lower() or "provider"
        if embedding_backend not in EMBEDDING_BACKENDS:
            raise CompassError(
                "CONFIG_INVALID",
                f"EMBEDDING_BACKEND={embedding_backend!r} 不受支持，只能是 "
                + " / ".join(EMBEDDING_BACKENDS),
                details={"field": "EMBEDDING_BACKEND", "allowed": list(EMBEDDING_BACKENDS)},
                hint="默认使用 provider；离线评测可在命令行传 --backend offline，无需设置此变量。",
            )

        def get_first(names: tuple[str, ...]) -> str:
            for name in names:
                value = get(name)
                if value:
                    return value
            return ""

        need_provider = require_chat or embedding_backend == "provider"
        # 别名解析：规范名优先，其次 OPENAI_* / LLM_* 等价名（见模块常量）。
        resolved_api_key = get_first(API_KEY_ENV_NAMES)
        resolved_base_url = get_first(BASE_URL_ENV_NAMES)
        resolved_chat_model = get_first(CHAT_MODEL_ENV_NAMES)
        required: list[str] = []
        if need_provider:
            required.extend(["DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL"])
        if require_chat:
            required.append("CHAT_MODEL")
        if embedding_backend == "provider":
            required.append("EMBEDDING_MODEL")

        raw: dict[str, str] = {
            "DASHSCOPE_API_KEY": resolved_api_key,
            "DASHSCOPE_BASE_URL": resolved_base_url,
            "CHAT_MODEL": resolved_chat_model,
            "EMBEDDING_MODEL": get("EMBEDDING_MODEL"),
        }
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
            api_key = resolved_api_key
            base_url = resolved_base_url.rstrip("/")

        if require_chat:
            chat_model = raw["CHAT_MODEL"]
            if chat_model.lower() in _PLACEHOLDER_VALUES or chat_model.lower().startswith("your_"):
                invalid.append("CHAT_MODEL")
                invalid_messages.append("CHAT_MODEL 仍是模板占位值")
        else:
            chat_model = resolved_chat_model

        if embedding_backend == "provider":
            embedding_model = raw["EMBEDDING_MODEL"]
            if (
                embedding_model.lower() in _PLACEHOLDER_VALUES
                or embedding_model.lower().startswith("your_")
            ):
                invalid.append("EMBEDDING_MODEL")
                invalid_messages.append("EMBEDDING_MODEL 仍是模板占位值")
        elif embedding_backend == "semantic":
            embedding_model = (
                get("SEMANTIC_MODEL_ID") or DEFAULT_SEMANTIC_MODEL_ID
            )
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
        llm_temperature = parse_float(
            "LLM_TEMPERATURE", 0.0, minimum=0.0, maximum=2.0
        )
        llm_max_tokens = parse_int("LLM_MAX_TOKENS", 0, minimum=0, maximum=16384)
        if llm_max_tokens != 0 and llm_max_tokens < 16:
            raise CompassError(
                "CONFIG_INVALID",
                f"LLM_MAX_TOKENS={llm_max_tokens} 不合法（0=不显式设置，或 >= 16）",
                details={"field": "LLM_MAX_TOKENS", "value": llm_max_tokens},
                hint="请把 LLM_MAX_TOKENS 设为 0 或 16 到 16384 之间的整数。",
            )
        llm_seed_raw = get("LLM_SEED")
        llm_seed: int | None = None
        if llm_seed_raw:
            try:
                llm_seed = int(llm_seed_raw)
            except ValueError as exc:
                raise CompassError(
                    "CONFIG_INVALID",
                    f"LLM_SEED={llm_seed_raw!r} 不是合法整数",
                    details={"field": "LLM_SEED", "value": llm_seed_raw},
                    hint="LLM_SEED 需要整数；留空表示不向 provider 发送 seed。",
                ) from exc
            if not (-2147483648 <= llm_seed <= 2147483647):
                raise CompassError(
                    "CONFIG_INVALID",
                    f"LLM_SEED={llm_seed} 超出 32 位整数范围",
                    details={"field": "LLM_SEED", "value": llm_seed},
                )
        embedding_max_retries = parse_int(
            "EMBEDDING_MAX_RETRIES", 1, minimum=0, maximum=5
        )
        auto_rebuild = parse_bool("INDEX_REBUILD_ON_CONFIG_CHANGE", False)
        evidence_gate_mode = (get("EVIDENCE_GATE_MODE") or "gap_aware").lower()
        if evidence_gate_mode not in GATE_MODE_VALUES:
            raise CompassError(
                "CONFIG_INVALID",
                f"EVIDENCE_GATE_MODE={evidence_gate_mode!r} 不受支持，只能是 "
                + " / ".join(GATE_MODE_VALUES),
                details={"field": "EVIDENCE_GATE_MODE", "allowed": list(GATE_MODE_VALUES)},
                hint="默认 gap_aware（必要事实+关键缺口）；纯覆盖率对照可用 threshold_0.4/0.5/0.6。",
            )
        # request_timeout=0 表示禁用端到端超时；parse_float 下限放到 0 后再校验取值。
        request_timeout = parse_float(
            "API_REQUEST_TIMEOUT_SECONDS", 180.0, minimum=0.0, maximum=600.0
        )
        if 0 < request_timeout < 0.1:
            raise CompassError(
                "CONFIG_INVALID",
                f"API_REQUEST_TIMEOUT_SECONDS={request_timeout} 超出允许范围 [0, 0.1) 或 >= 0.1",
                details={"field": "API_REQUEST_TIMEOUT_SECONDS", "value": request_timeout},
                hint="请设置为 0（禁用）或 0.1 到 600 之间的秒数。",
            )
        max_concurrent = parse_int(
            "API_MAX_CONCURRENT_REQUESTS", 20, minimum=1, maximum=256
        )
        max_body_bytes = parse_int(
            "API_MAX_REQUEST_BODY_BYTES", 32768, minimum=1024, maximum=1048576
        )
        semantic_normalize = parse_bool(
            "SEMANTIC_NORMALIZE", DEFAULT_SEMANTIC_NORMALIZE
        )
        semantic_local_files_only = parse_bool("SEMANTIC_LOCAL_FILES_ONLY", False)
        semantic_timeout = parse_float(
            "SEMANTIC_TIMEOUT_SECONDS",
            DEFAULT_SEMANTIC_TIMEOUT_SECONDS,
            minimum=0.1,
            maximum=300.0,
        )
        semantic_batch_size = parse_int(
            "SEMANTIC_BATCH_SIZE", DEFAULT_SEMANTIC_BATCH_SIZE, minimum=1, maximum=128
        )
        semantic_device = (get("SEMANTIC_DEVICE") or DEFAULT_SEMANTIC_DEVICE).lower()
        if semantic_device not in SEMANTIC_DEVICES:
            raise CompassError(
                "CONFIG_INVALID",
                f"SEMANTIC_DEVICE={semantic_device!r} 不受支持，只能是 "
                + " / ".join(SEMANTIC_DEVICES),
                details={
                    "field": "SEMANTIC_DEVICE",
                    "value": semantic_device,
                    "allowed": list(SEMANTIC_DEVICES),
                },
                hint="本机 CPU 运行请保持默认 cpu；无 GPU 时不要设为 cuda。",
            )
        semantic_cache_dir = get("SEMANTIC_CACHE_DIR")
        if semantic_cache_dir:
            cache_path = Path(semantic_cache_dir)
            if not cache_path.is_absolute():
                cache_path = BASE_DIR / cache_path
            semantic_cache_dir = str(cache_path)

        return cls(
            api_key=api_key,
            base_url=base_url,
            chat_model=chat_model,
            embedding_model=embedding_model,
            embedding_backend=embedding_backend,
            notes_dir=parse_path("NOTES_DIR", BASE_DIR / "notes"),
            chroma_dir=parse_path("CHROMA_DIR", BASE_DIR / "chroma_db"),
            semantic_model_revision=(
                get("SEMANTIC_MODEL_REVISION") or DEFAULT_SEMANTIC_MODEL_REVISION
            ),
            semantic_query_instruction=get_raw(
                "SEMANTIC_QUERY_INSTRUCTION", DEFAULT_SEMANTIC_QUERY_INSTRUCTION
            ),
            semantic_doc_instruction=get_raw(
                "SEMANTIC_DOC_INSTRUCTION", DEFAULT_SEMANTIC_DOC_INSTRUCTION
            ),
            semantic_normalize=semantic_normalize,
            semantic_device=semantic_device,
            semantic_batch_size=semantic_batch_size,
            semantic_timeout=semantic_timeout,
            semantic_cache_dir=semantic_cache_dir,
            semantic_local_files_only=semantic_local_files_only,
            llm_timeout=llm_timeout,
            llm_max_retries=llm_max_retries,
            llm_temperature=llm_temperature,
            llm_max_tokens=llm_max_tokens,
            llm_seed=llm_seed,
            embedding_timeout=embedding_timeout,
            embedding_max_retries=embedding_max_retries,
            retry_backoff=retry_backoff,
            auto_rebuild_on_config_change=auto_rebuild,
            evidence_gate_mode=evidence_gate_mode,
            request_timeout_seconds=request_timeout,
            max_concurrent_requests=max_concurrent,
            max_request_body_bytes=max_body_bytes,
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
    if not (0.0 <= float(settings.request_timeout_seconds) <= 600.0) or (
        0 < float(settings.request_timeout_seconds) < 0.1
    ):
        raise CompassError(
            "CONFIG_INVALID",
            f"request_timeout_seconds={settings.request_timeout_seconds} 不合法（0=禁用，或 0.1~600）",
            details={"field": "API_REQUEST_TIMEOUT_SECONDS"},
        )
    if not (1 <= int(settings.max_concurrent_requests) <= 256):
        raise CompassError(
            "CONFIG_INVALID",
            f"max_concurrent_requests={settings.max_concurrent_requests} 超出允许范围 [1, 256]",
            details={"field": "API_MAX_CONCURRENT_REQUESTS"},
        )
    if not (1024 <= int(settings.max_request_body_bytes) <= 1048576):
        raise CompassError(
            "CONFIG_INVALID",
            f"max_request_body_bytes={settings.max_request_body_bytes} 超出允许范围 [1024, 1048576]",
            details={"field": "API_MAX_REQUEST_BODY_BYTES"},
        )
    if not (0.0 <= float(settings.llm_temperature) <= 2.0):
        raise CompassError(
            "CONFIG_INVALID",
            f"llm_temperature={settings.llm_temperature} 超出允许范围 [0, 2]",
            details={"field": "LLM_TEMPERATURE", "value": settings.llm_temperature},
        )
    _max_tokens = int(settings.llm_max_tokens)
    if _max_tokens != 0 and not (16 <= _max_tokens <= 16384):
        raise CompassError(
            "CONFIG_INVALID",
            f"llm_max_tokens={_max_tokens} 不合法（0=不显式设置，或 16~16384）",
            details={"field": "LLM_MAX_TOKENS", "value": _max_tokens},
        )
    if settings.llm_seed is not None and not (
        -2147483648 <= int(settings.llm_seed) <= 2147483647
    ):
        raise CompassError(
            "CONFIG_INVALID",
            f"llm_seed={settings.llm_seed} 超出 32 位整数范围",
            details={"field": "LLM_SEED", "value": settings.llm_seed},
        )
    if settings.embedding_backend not in EMBEDDING_BACKENDS:
        raise CompassError(
            "CONFIG_INVALID",
            f"embedding_backend={settings.embedding_backend!r} 不受支持",
            details={"field": "embedding_backend", "allowed": list(EMBEDDING_BACKENDS)},
        )
    if str(settings.evidence_gate_mode).lower() not in GATE_MODE_VALUES:
        raise CompassError(
            "CONFIG_INVALID",
            f"evidence_gate_mode={settings.evidence_gate_mode!r} 不受支持",
            details={
                "field": "EVIDENCE_GATE_MODE",
                "allowed": list(GATE_MODE_VALUES),
            },
        )
    if settings.distance_space not in DISTANCE_SPACES:
        raise CompassError(
            "CONFIG_INVALID",
            f"distance_space={settings.distance_space!r} 不受支持",
            details={"field": "distance_space", "allowed": list(DISTANCE_SPACES)},
        )
    if settings.embedding_backend == "semantic":
        if not str(settings.embedding_model).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "semantic 后端需要非空的模型 ID",
                details={"field": "SEMANTIC_MODEL_ID"},
                hint=f"默认模型为 {DEFAULT_SEMANTIC_MODEL_ID}。",
            )
        if not str(settings.semantic_model_revision).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "semantic 后端必须固定模型 revision",
                details={"field": "SEMANTIC_MODEL_REVISION"},
                hint=f"默认固定 revision 为 {DEFAULT_SEMANTIC_MODEL_REVISION}。",
            )
        if settings.semantic_device not in SEMANTIC_DEVICES:
            raise CompassError(
                "CONFIG_INVALID",
                f"semantic_device={settings.semantic_device!r} 不受支持",
                details={"field": "SEMANTIC_DEVICE", "allowed": list(SEMANTIC_DEVICES)},
            )
        if not (0.1 <= float(settings.semantic_timeout) <= 300.0):
            raise CompassError(
                "CONFIG_INVALID",
                f"semantic_timeout={settings.semantic_timeout} 超出允许范围 [0.1, 300]",
                details={"field": "SEMANTIC_TIMEOUT_SECONDS"},
            )
        if not (1 <= int(settings.semantic_batch_size) <= 128):
            raise CompassError(
                "CONFIG_INVALID",
                f"semantic_batch_size={settings.semantic_batch_size} 超出允许范围 [1, 128]",
                details={"field": "SEMANTIC_BATCH_SIZE"},
            )


def with_index_dirs(settings: Settings, notes_dir: Path, chroma_dir: Path) -> Settings:
    return replace(settings, notes_dir=notes_dir, chroma_dir=chroma_dir)
