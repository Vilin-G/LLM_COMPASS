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
from .security import hash_password, parse_password_hash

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

# Cross-Encoder 重排（第五阶段专项；显式 opt-in，默认关闭）。
# rerank 是查询期行为，不产生/改变向量，只对已召回候选重新排序，因此
# 故意不进入 index_config()/config_fingerprint()：切换 rerank 策略不需要
# 也不应该触发向量索引全量重建或 INDEX_INCOMPATIBLE（见 index_config 注释）。
DEFAULT_RERANK_BACKEND = "none"
RERANK_BACKENDS = ("none", "lexical", "cross_encoder")
DEFAULT_RERANK_MODEL_ID = "BAAI/bge-reranker-base"
DEFAULT_RERANK_MODEL_REVISION = "2cfc18c9415c912f9d8155881c133215df768a70"
DEFAULT_RERANK_DEVICE = "cpu"
DEFAULT_RERANK_BATCH_SIZE = 32
DEFAULT_RERANK_MAX_LENGTH = 512
DEFAULT_RERANK_TIMEOUT_SECONDS = 30.0
RERANK_DEVICES = SEMANTIC_DEVICES
DEFAULT_RERANK_CANDIDATE_K = DEFAULT_CANDIDATE_K

EMBEDDING_BACKENDS = ("provider", "offline", "semantic")
DISTANCE_SPACES = ("l2", "cosine")
# 三态证据门模式（规则见 llm_compass/evidence_gate.py；此处复制取值避免循环导入）。
GATE_MODE_VALUES = (
    "gap_aware",
    "threshold_0.4",
    "threshold_0.5",
    "threshold_0.6",
    "legacy",
    # 第七阶段 necessity 家族（gate_version=v2-necessity，预登记见 eval/PHASE7_GATE_PLAN.md）
    "necessity_v1",
    "necessity_v1_strict",
    "necessity_v1_bg_gap",
    "necessity_v1_all_core",
    "gap_aware_promptfix",
    # 第八阶段子目标级证据门（gate_version=v3-subgoal；默认仍为 gap_aware，
    # 只有预登记门槛全过才允许切换，见 eval/PHASE8_GATE_PLAN.md）
    "subgoal_v1",
    "subgoal_v1_strict",
)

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


def re_fullmatch_hex64(value: str) -> bool:
    """是否为 64 位小写十六进制字符串（API token 的 SHA-256 哈希形态）。"""

    text = str(value or "")
    return len(text) == 64 and all(ch in "0123456789abcdef" for ch in text)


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
    # Cross-Encoder 重排（显式 opt-in）：
    # - "none"（默认）：与既有生产路径一致（hybrid 无重排），不加载任何重排模型，
    #   本地未下载 Cross-Encoder 权重也不会导致启动失败；
    # - "lexical"：本地确定性词面重排（LexicalOverlapReranker，评测基线）；
    # - "cross_encoder"：真实本地 Cross-Encoder 模型；不可用时以 RERANK_* 错误
    #   fail-clear，绝不静默回退 lexical/hash。
    rerank_backend: str = DEFAULT_RERANK_BACKEND
    rerank_model_id: str = DEFAULT_RERANK_MODEL_ID
    rerank_model_revision: str = DEFAULT_RERANK_MODEL_REVISION
    rerank_device: str = DEFAULT_RERANK_DEVICE
    rerank_batch_size: int = DEFAULT_RERANK_BATCH_SIZE
    rerank_max_length: int = DEFAULT_RERANK_MAX_LENGTH
    rerank_timeout: float = DEFAULT_RERANK_TIMEOUT_SECONDS
    rerank_cache_dir: str = ""
    rerank_local_files_only: bool = False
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
    # 第六阶段增量索引：笔记变化时只更新新增/修改/删除的 chunk（需旧索引
    # 带有稳定 chunk ID；旧随机 ID 索引自动回退全量重建）。设为 False 一律
    # 走原安全全量重建路径。该开关不进入 index_config 指纹（它是运行时
    # 更新策略，不改变向量值/维度/距离，切换不应使现有索引失效）。
    index_incremental_enabled: bool = True
    # 第五阶段三态证据门模式：gap_aware（默认候选）/ threshold_0.4 / threshold_0.5 /
    # threshold_0.6（纯覆盖率对照）/ legacy（二元基线）。规则见 llm_compass/evidence_gate.py。
    evidence_gate_mode: str = "gap_aware"
    # 第三阶段服务韧性边界：端到端请求超时（0=禁用）、并发上限/背压、请求体上限。
    request_timeout_seconds: float = 180.0
    max_concurrent_requests: int = 20
    max_request_body_bytes: int = 32768
    # 第五阶段 B 单管理员安全基线（解析规则见 llm_compass/security.py:is_enforced）。
    # security_mode: auto（默认：已配置凭据或非 loopback 绑定时强制认证，
    # 本机 loopback 开发关闭）/ required（总是强制）/ disabled（总是关闭，
    # 仅限本机开发）；AUTH_REQUIRED 显式设置时覆盖 security_mode。
    security_mode: str = "auto"
    auth_required: bool | None = None
    bind_host: str = ""
    admin_username: str = "admin"
    admin_password_hash: str = field(default="", repr=False)
    admin_api_token_hash: str = field(default="", repr=False)
    session_store_path: str = ""
    session_idle_seconds: int = 1800
    session_absolute_seconds: int = 43200
    auth_cookie_secure: bool | None = None
    trusted_proxy_headers: bool = False
    login_max_failures: int = 5
    login_ip_max_attempts: int = 30
    login_window_seconds: int = 300
    ask_rate_limit: int = 300
    ask_rate_window_seconds: int = 60
    audit_log_path: str = ""
    # 双角色访客体验（契约 §1）：默认关闭；开启后 POST /auth/guest 免密进入，
    # 访客按 subject_id 独立桶限流，配额与管理员互不挤占。
    guest_access_enabled: bool = False
    guest_ask_rate_limit: int = 20
    guest_ask_rate_window_seconds: int = 60
    guest_session_seconds: int = 7200
    guest_session_idle_seconds: int = 1800
    # 多轮会话（独立 SQLite，与 Chroma/笔记索引完全隔离；不进 index_config 指纹）：
    # 默认在仓库根 data/ 下（gitignore 忽略），Docker 镜像内为 /data/conversations.db。
    conversation_db_path: Path = BASE_DIR / "data" / "conversations.db"
    conversation_history_turns: int = 4
    conversation_history_max_chars: int = 2000
    conversation_rewrite_enabled: bool = True
    conversation_rewrite_timeout_seconds: float = 10.0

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
        """影响向量索引兼容性的全部配置。

        rerank_* 配置故意不在此处：重排只读取已索引 chunk 并在查询期
        重新排序，不改变向量值/维度/距离。切换 rerank_backend 或 Cross-Encoder
        模型不得改变 config_fingerprint、不得触发 INDEX_INCOMPATIBLE，
        不得错误地要求全量重建向量索引（有回归测试锁定这一点）。
        """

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
            "index_incremental_enabled": bool(self.index_incremental_enabled),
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
            # 只暴露目录名不暴露本机绝对路径（health/metrics 脱敏要求）。
            "notes_dir_name": Path(self.notes_dir).name,
            "chroma_dir_name": Path(self.chroma_dir).name,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_concurrent_requests": self.max_concurrent_requests,
            "max_request_body_bytes": self.max_request_body_bytes,
            "evidence_gate_mode": self.evidence_gate_mode,
            # rerank 摘要（非密钥；健康检查仅在已登录/未启用认证时返回详情）：
            # 记录当前生效策略与固定模型 revision，便于排障时确认未静默回退。
            "rerank_backend": str(self.rerank_backend).lower(),
            "rerank_model_id": self.rerank_model_id,
            "rerank_model_revision": (
                self.rerank_model_revision
                if str(self.rerank_backend).lower() == "cross_encoder"
                else None
            ),
            "rerank_device": str(self.rerank_device).lower(),
            "security_mode": str(self.security_mode).lower(),
            "auth_configured": bool(self.admin_password_hash or self.admin_api_token_hash),
            "trusted_proxy_headers": bool(self.trusted_proxy_headers),
            # 双角色访客开关与配额（非敏感，可公开给前端登录页判断按钮显隐）。
            "guest_access_enabled": bool(self.guest_access_enabled),
            "guest_ask_rate_limit": int(self.guest_ask_rate_limit),
            "guest_ask_rate_window_seconds": int(self.guest_ask_rate_window_seconds),
            "guest_session_seconds": int(self.guest_session_seconds),
            "guest_session_idle_seconds": int(self.guest_session_idle_seconds),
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

        # ---- Cross-Encoder 重排（显式 opt-in，默认 none 不加载模型） ----
        rerank_backend = (get("RERANK_BACKEND") or DEFAULT_RERANK_BACKEND).lower()
        if rerank_backend not in RERANK_BACKENDS:
            raise CompassError(
                "CONFIG_INVALID",
                f"RERANK_BACKEND={rerank_backend!r} 不受支持，只能是 "
                + " / ".join(RERANK_BACKENDS),
                details={"field": "RERANK_BACKEND", "allowed": list(RERANK_BACKENDS)},
                hint="默认 none（不重排）；lexical 为确定性词面重排；cross_encoder 为真实本地 Cross-Encoder（需先下载固定 revision 模型）。",
            )
        rerank_model_id = get("RERANK_MODEL_ID") or DEFAULT_RERANK_MODEL_ID
        rerank_model_revision = (
            get("RERANK_MODEL_REVISION") or DEFAULT_RERANK_MODEL_REVISION
        )
        rerank_device = (get("RERANK_DEVICE") or DEFAULT_RERANK_DEVICE).lower()
        if rerank_device not in RERANK_DEVICES:
            raise CompassError(
                "CONFIG_INVALID",
                f"RERANK_DEVICE={rerank_device!r} 不受支持，只能是 "
                + " / ".join(RERANK_DEVICES),
                details={"field": "RERANK_DEVICE", "allowed": list(RERANK_DEVICES)},
                hint="本机 CPU 运行请保持默认 cpu；无 GPU 时不要设为 cuda。",
            )
        rerank_batch_size = parse_int(
            "RERANK_BATCH_SIZE", DEFAULT_RERANK_BATCH_SIZE, minimum=1, maximum=128
        )
        rerank_max_length = parse_int(
            "RERANK_MAX_LENGTH", DEFAULT_RERANK_MAX_LENGTH, minimum=16, maximum=512
        )
        rerank_timeout = parse_float(
            "RERANK_TIMEOUT_SECONDS",
            DEFAULT_RERANK_TIMEOUT_SECONDS,
            minimum=0.1,
            maximum=300.0,
        )
        # 重排单次超时必须小于端到端请求超时（若已启用），否则全局
        # REQUEST_TIMEOUT 会先触发而使 rerank 超时错误不可达、语义含糊。
        if (
            rerank_backend == "cross_encoder"
            and request_timeout > 0
            and rerank_timeout >= request_timeout
        ):
            raise CompassError(
                "CONFIG_INVALID",
                f"RERANK_TIMEOUT_SECONDS={rerank_timeout:g} 必须小于 "
                f"API_REQUEST_TIMEOUT_SECONDS={request_timeout:g}",
                details={
                    "field": "RERANK_TIMEOUT_SECONDS",
                    "value": rerank_timeout,
                    "request_timeout_seconds": request_timeout,
                },
                hint="请调小 RERANK_TIMEOUT_SECONDS，或调大 API_REQUEST_TIMEOUT_SECONDS（0 表示禁用端到端超时）。",
            )
        rerank_local_files_only = parse_bool(
            "RERANK_LOCAL_FILES_ONLY", False
        )
        rerank_cache_dir = get("RERANK_CACHE_DIR")
        if rerank_cache_dir:
            cache_path = Path(rerank_cache_dir)
            if not cache_path.is_absolute():
                cache_path = BASE_DIR / cache_path
            rerank_cache_dir = str(cache_path)

        # ---- 第五阶段 B 单管理员安全基线配置 ----
        security_mode = (get("SECURITY_MODE") or "auto").lower()
        if security_mode not in {"auto", "required", "disabled"}:
            raise CompassError(
                "CONFIG_INVALID",
                f"SECURITY_MODE={security_mode!r} 不受支持，只能是 auto / required / disabled",
                details={"field": "SECURITY_MODE", "allowed": ["auto", "required", "disabled"]},
                hint="本机开发可用 auto 或 disabled；Docker/对外服务必须用 required。",
            )
        auth_required_raw = get("AUTH_REQUIRED")
        auth_required: bool | None = None
        if auth_required_raw:
            lowered_auth = auth_required_raw.lower()
            if lowered_auth in {"1", "true", "yes", "on"}:
                auth_required = True
            elif lowered_auth in {"0", "false", "no", "off"}:
                auth_required = False
            else:
                raise CompassError(
                    "CONFIG_INVALID",
                    f"AUTH_REQUIRED={auth_required_raw!r} 不是合法布尔值",
                    details={"field": "AUTH_REQUIRED", "value": auth_required_raw},
                    hint="AUTH_REQUIRED 可用 1/0；留空表示跟随 SECURITY_MODE。",
                )
        bind_host = (
            get("LLM_COMPASS_BIND_HOST") or get("APP_HOST") or get("BIND_HOST")
        )

        def read_secret_file(env_name: str, *, strip_all: bool = True) -> str:
            raw_path = get(env_name)
            if not raw_path:
                return ""
            file_path = Path(raw_path)
            if not file_path.is_absolute():
                file_path = BASE_DIR / file_path
            try:
                content = file_path.read_text(encoding="utf-8")
            except OSError as exc:
                raise CompassError(
                    "CONFIG_INVALID",
                    f"{env_name} 指向的 secret 文件不可读",
                    details={"field": env_name},
                    hint="请确认文件存在且权限正确；不要把 secret 文件提交到仓库。",
                ) from exc
            return content.strip() if strip_all else content.rstrip("\r\n")

        resolved_password_hash = read_secret_file("ADMIN_PASSWORD_HASH_FILE") or get(
            "ADMIN_PASSWORD_HASH"
        )
        plaintext_password = read_secret_file("ADMIN_PASSWORD_FILE", strip_all=False) or get_raw(
            "ADMIN_PASSWORD"
        )
        if resolved_password_hash:
            if parse_password_hash(resolved_password_hash) is None:
                raise CompassError(
                    "CONFIG_INVALID",
                    "管理员密码哈希格式不合法（应为 pbkdf2-sha256$iterations$salt$hash）",
                    details={"field": "ADMIN_PASSWORD_HASH"},
                    hint="请在本机运行 python scripts/hash_admin_password.py 生成哈希后填入。",
                )
        elif plaintext_password:
            if len(plaintext_password) < 12:
                raise CompassError(
                    "CONFIG_INVALID",
                    "ADMIN_PASSWORD 长度至少 12 个字符",
                    details={"field": "ADMIN_PASSWORD"},
                    hint="请使用更长的管理员密码；或用 scripts/hash_admin_password.py 生成哈希。",
                )
            # 明文只在内存中短暂存在，转为哈希后不再保留。
            resolved_password_hash = hash_password(plaintext_password)
            plaintext_password = ""
        resolved_api_token_hash = (
            read_secret_file("ADMIN_API_TOKEN_HASH_FILE") or get("ADMIN_API_TOKEN_HASH")
        ).lower()
        if resolved_api_token_hash and not re_fullmatch_hex64(resolved_api_token_hash):
            raise CompassError(
                "CONFIG_INVALID",
                "ADMIN_API_TOKEN_HASH 必须是 64 位十六进制 SHA-256 哈希",
                details={"field": "ADMIN_API_TOKEN_HASH"},
                hint="请运行 python scripts/hash_admin_password.py --generate-api-token 生成并填入哈希。",
            )
        cookie_secure_raw = (get("AUTH_COOKIE_SECURE") or "auto").lower()
        if cookie_secure_raw in {"auto", ""}:
            auth_cookie_secure: bool | None = None
        elif cookie_secure_raw in {"1", "true", "yes", "on"}:
            auth_cookie_secure = True
        elif cookie_secure_raw in {"0", "false", "no", "off"}:
            auth_cookie_secure = False
        else:
            raise CompassError(
                "CONFIG_INVALID",
                f"AUTH_COOKIE_SECURE={cookie_secure_raw!r} 不合法",
                details={"field": "AUTH_COOKIE_SECURE", "value": cookie_secure_raw},
                hint="AUTH_COOKIE_SECURE 可用 auto / 1 / 0（auto：HTTPS 时自动加 Secure）。",
            )
        session_idle = parse_int("ADMIN_SESSION_IDLE_SECONDS", 1800, minimum=30, maximum=86400)
        session_absolute = parse_int(
            "ADMIN_SESSION_ABSOLUTE_SECONDS", 43200, minimum=300, maximum=604800
        )
        if session_absolute < session_idle:
            raise CompassError(
                "CONFIG_INVALID",
                "ADMIN_SESSION_ABSOLUTE_SECONDS 不能小于 ADMIN_SESSION_IDLE_SECONDS",
                details={"field": "ADMIN_SESSION_ABSOLUTE_SECONDS"},
                hint="请把绝对会话时长设置为不小于 idle 时长。",
            )

        def parse_local_path(name: str) -> str:
            raw_value = get(name)
            if not raw_value:
                return ""
            result_path = Path(raw_value)
            if not result_path.is_absolute():
                result_path = BASE_DIR / result_path
            return str(result_path)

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
            rerank_backend=rerank_backend,
            rerank_model_id=rerank_model_id,
            rerank_model_revision=rerank_model_revision,
            rerank_device=rerank_device,
            rerank_batch_size=rerank_batch_size,
            rerank_max_length=rerank_max_length,
            rerank_timeout=rerank_timeout,
            rerank_cache_dir=rerank_cache_dir,
            rerank_local_files_only=rerank_local_files_only,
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
            security_mode=security_mode,
            auth_required=auth_required,
            bind_host=bind_host,
            admin_username=get("ADMIN_USERNAME") or "admin",
            admin_password_hash=resolved_password_hash,
            admin_api_token_hash=resolved_api_token_hash,
            session_store_path=parse_local_path("ADMIN_SESSION_STORE_PATH"),
            session_idle_seconds=session_idle,
            session_absolute_seconds=session_absolute,
            auth_cookie_secure=auth_cookie_secure,
            trusted_proxy_headers=parse_bool("TRUSTED_PROXY_HEADERS", False),
            login_max_failures=parse_int(
                "ADMIN_LOGIN_MAX_FAILURES", 5, minimum=1, maximum=100
            ),
            login_ip_max_attempts=parse_int(
                "ADMIN_LOGIN_IP_MAX_ATTEMPTS", 30, minimum=1, maximum=1000
            ),
            login_window_seconds=parse_int(
                "ADMIN_LOGIN_WINDOW_SECONDS", 300, minimum=10, maximum=3600
            ),
            ask_rate_limit=parse_int("ASK_RATE_LIMIT", 300, minimum=1, maximum=100000),
            ask_rate_window_seconds=parse_int(
                "ASK_RATE_WINDOW_SECONDS", 60, minimum=10, maximum=3600
            ),
            guest_access_enabled=parse_bool("GUEST_ACCESS_ENABLED", False),
            guest_ask_rate_limit=parse_int(
                "GUEST_ASK_RATE_LIMIT", 20, minimum=1, maximum=100000
            ),
            guest_ask_rate_window_seconds=parse_int(
                "GUEST_ASK_RATE_WINDOW_SECONDS", 60, minimum=1, maximum=3600
            ),
            guest_session_seconds=parse_int(
                "GUEST_SESSION_SECONDS", 7200, minimum=60, maximum=604800
            ),
            guest_session_idle_seconds=parse_int(
                "GUEST_SESSION_IDLE_SECONDS", 1800, minimum=60, maximum=86400
            ),
            audit_log_path=parse_local_path("AUTH_AUDIT_LOG_PATH"),
            index_incremental_enabled=parse_bool(
                "INDEX_INCREMENTAL_ENABLED", True
            ),
            conversation_db_path=parse_path(
                "CONVERSATION_DB_PATH", BASE_DIR / "data" / "conversations.db"
            ),
            conversation_history_turns=parse_int(
                "CONVERSATION_HISTORY_TURNS", 4, minimum=1, maximum=12
            ),
            conversation_history_max_chars=parse_int(
                "CONVERSATION_HISTORY_MAX_CHARS", 2000, minimum=200, maximum=20000
            ),
            conversation_rewrite_enabled=parse_bool(
                "CONVERSATION_REWRITE_ENABLED", True
            ),
            conversation_rewrite_timeout_seconds=parse_float(
                "CONVERSATION_REWRITE_TIMEOUT_SECONDS",
                10.0,
                minimum=0.5,
                maximum=60.0,
            ),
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
    # Cross-Encoder 重排（直接构造 Settings 时同样校验；rerank_backend 本身
    # 任意后端都必须合法，其余字段仅在 cross_encoder 时强制）。
    if str(settings.rerank_backend).lower() not in RERANK_BACKENDS:
        raise CompassError(
            "CONFIG_INVALID",
            f"rerank_backend={settings.rerank_backend!r} 不受支持",
            details={"field": "RERANK_BACKEND", "allowed": list(RERANK_BACKENDS)},
        )
    if str(settings.rerank_backend).lower() == "cross_encoder":
        if not str(settings.rerank_model_id).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "cross_encoder 后端需要非空的模型 ID",
                details={"field": "RERANK_MODEL_ID"},
                hint=f"默认模型为 {DEFAULT_RERANK_MODEL_ID}。",
            )
        if not str(settings.rerank_model_revision).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "cross_encoder 后端必须固定模型 revision",
                details={"field": "RERANK_MODEL_REVISION"},
                hint=f"默认固定 revision 为 {DEFAULT_RERANK_MODEL_REVISION}。",
            )
        if settings.rerank_device not in RERANK_DEVICES:
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_device={settings.rerank_device!r} 不受支持",
                details={"field": "RERANK_DEVICE", "allowed": list(RERANK_DEVICES)},
            )
        if not (1 <= int(settings.rerank_batch_size) <= 128):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_batch_size={settings.rerank_batch_size} 超出允许范围 [1, 128]",
                details={"field": "RERANK_BATCH_SIZE"},
            )
        if not (16 <= int(settings.rerank_max_length) <= 512):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_max_length={settings.rerank_max_length} 超出允许范围 [16, 512]",
                details={"field": "RERANK_MAX_LENGTH"},
                hint="固定模型最大序列长度为 512，超过会被截断且超出位置编码能力。",
            )
        if not (0.1 <= float(settings.rerank_timeout) <= 300.0):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_timeout={settings.rerank_timeout} 超出允许范围 [0.1, 300]",
                details={"field": "RERANK_TIMEOUT_SECONDS"},
            )
        if float(settings.request_timeout_seconds) > 0 and float(
            settings.rerank_timeout
        ) >= float(settings.request_timeout_seconds):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_timeout={settings.rerank_timeout} 必须小于 "
                f"request_timeout_seconds={settings.request_timeout_seconds}",
                details={"field": "RERANK_TIMEOUT_SECONDS"},
                hint="请调小 RERANK_TIMEOUT_SECONDS，或调大 API_REQUEST_TIMEOUT_SECONDS（0 表示禁用端到端超时）。",
            )
    # 第五阶段 B 安全配置（直接构造 Settings 时同样校验）。
    if str(settings.security_mode).lower() not in {"auto", "required", "disabled"}:
        raise CompassError(
            "CONFIG_INVALID",
            f"security_mode={settings.security_mode!r} 不受支持",
            details={"field": "SECURITY_MODE", "allowed": ["auto", "required", "disabled"]},
        )
    if settings.admin_password_hash and parse_password_hash(settings.admin_password_hash) is None:
        raise CompassError(
            "CONFIG_INVALID",
            "admin_password_hash 格式不合法（应为 pbkdf2-sha256$iterations$salt$hash）",
            details={"field": "ADMIN_PASSWORD_HASH"},
        )
    if settings.admin_api_token_hash and not re_fullmatch_hex64(
        str(settings.admin_api_token_hash).strip().lower()
    ):
        raise CompassError(
            "CONFIG_INVALID",
            "admin_api_token_hash 必须是 64 位十六进制 SHA-256 哈希",
            details={"field": "ADMIN_API_TOKEN_HASH"},
        )
    if int(settings.session_absolute_seconds) < int(settings.session_idle_seconds):
        raise CompassError(
            "CONFIG_INVALID",
            "session_absolute_seconds 不能小于 session_idle_seconds",
            details={"field": "ADMIN_SESSION_ABSOLUTE_SECONDS"},
        )
    for field_name, env_name, low, high in (
        ("session_idle_seconds", "ADMIN_SESSION_IDLE_SECONDS", 30, 86400),
        ("session_absolute_seconds", "ADMIN_SESSION_ABSOLUTE_SECONDS", 300, 604800),
        ("login_max_failures", "ADMIN_LOGIN_MAX_FAILURES", 1, 100),
        ("login_ip_max_attempts", "ADMIN_LOGIN_IP_MAX_ATTEMPTS", 1, 1000),
        ("login_window_seconds", "ADMIN_LOGIN_WINDOW_SECONDS", 10, 3600),
        ("ask_rate_limit", "ASK_RATE_LIMIT", 1, 100000),
        ("ask_rate_window_seconds", "ASK_RATE_WINDOW_SECONDS", 10, 3600),
        ("guest_ask_rate_limit", "GUEST_ASK_RATE_LIMIT", 1, 100000),
        ("guest_ask_rate_window_seconds", "GUEST_ASK_RATE_WINDOW_SECONDS", 1, 3600),
        ("guest_session_seconds", "GUEST_SESSION_SECONDS", 60, 604800),
        ("guest_session_idle_seconds", "GUEST_SESSION_IDLE_SECONDS", 60, 86400),
        ("conversation_history_turns", "CONVERSATION_HISTORY_TURNS", 1, 12),
        ("conversation_history_max_chars", "CONVERSATION_HISTORY_MAX_CHARS", 200, 20000),
    ):
        value = int(getattr(settings, field_name))
        if not (low <= value <= high):
            raise CompassError(
                "CONFIG_INVALID",
                f"{field_name}={value} 超出允许范围 [{low}, {high}]",
                details={"field": env_name, "value": value, "range": [low, high]},
            )
    if not (0.5 <= float(settings.conversation_rewrite_timeout_seconds) <= 60.0):
        raise CompassError(
            "CONFIG_INVALID",
            f"conversation_rewrite_timeout_seconds={settings.conversation_rewrite_timeout_seconds} "
            "超出允许范围 [0.5, 60]",
            details={
                "field": "CONVERSATION_REWRITE_TIMEOUT_SECONDS",
                "value": settings.conversation_rewrite_timeout_seconds,
            },
        )
    if not str(settings.conversation_db_path or "").strip():
        raise CompassError(
            "CONFIG_INVALID",
            "conversation_db_path 不能为空",
            details={"field": "CONVERSATION_DB_PATH"},
        )


def with_index_dirs(settings: Settings, notes_dir: Path, chroma_dir: Path) -> Settings:
    return replace(settings, notes_dir=notes_dir, chroma_dir=chroma_dir)
