"""统一的错误分类、错误码与敏感信息脱敏。

所有对外错误都使用稳定的 ``code``，并带有明确的中文 ``message``、
``hint`` 与 HTTP 状态映射。API、CLI 与 Web 共用这套语义。
"""

from __future__ import annotations

import re
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class ErrorSpec:
    http_status: int
    retryable: bool
    default_message: str


def _spec(http_status: int, retryable: bool, message: str) -> ErrorSpec:
    return ErrorSpec(http_status=http_status, retryable=retryable, default_message=message)


ERROR_SPECS: dict[str, ErrorSpec] = {
    # 配置 / 请求
    "CONFIG_MISSING": _spec(503, False, "缺少必要的模型服务配置"),
    "CONFIG_INVALID": _spec(503, False, "配置无效"),
    "INVALID_PARAMETER": _spec(400, False, "请求参数不合法"),
    # 依赖与索引
    "DEPENDENCY_UNAVAILABLE": _spec(503, False, "依赖不可用"),
    "INDEX_READ_FAILED": _spec(500, False, "索引读取失败"),
    "INDEX_WRITE_FAILED": _spec(500, False, "索引写入失败"),
    "INDEX_INCOMPATIBLE": _spec(409, False, "索引与当前配置不兼容"),
    # 模型调用
    "MODEL_TIMEOUT": _spec(504, True, "模型调用超时"),
    "MODEL_RATE_LIMITED": _spec(429, True, "模型服务限流"),
    "MODEL_UNAVAILABLE": _spec(503, True, "模型服务不可用"),
    "MODEL_AUTH_FAILED": _spec(502, False, "模型服务认证失败"),
    "MODEL_ERROR": _spec(502, False, "模型调用失败"),
    # 嵌入调用
    "EMBEDDING_TIMEOUT": _spec(504, True, "嵌入调用超时"),
    "EMBEDDING_RATE_LIMITED": _spec(429, True, "嵌入服务限流"),
    "EMBEDDING_UNAVAILABLE": _spec(503, True, "嵌入服务不可用"),
    "EMBEDDING_AUTH_FAILED": _spec(502, False, "嵌入服务认证失败"),
    "EMBEDDING_ERROR": _spec(502, False, "嵌入调用失败"),
    # 本地语义嵌入（固定在 CPU 上运行）
    "SEMANTIC_DEPENDENCY_MISSING": _spec(503, False, "语义嵌入依赖缺失"),
    "SEMANTIC_MODEL_DOWNLOAD_FAILED": _spec(503, True, "语义模型下载失败"),
    "SEMANTIC_MODEL_LOAD_FAILED": _spec(503, False, "语义模型加载失败"),
    "SEMANTIC_MODEL_INCOMPATIBLE": _spec(409, False, "语义模型与配置不兼容"),
    "SEMANTIC_INFERENCE_TIMEOUT": _spec(504, True, "语义推理超时"),
    "SEMANTIC_INFERENCE_FAILED": _spec(502, False, "语义推理失败"),
    # 本地真实 Cross-Encoder 重排（显式 opt-in；不可用时 fail-clear，不回退词面重排）
    "RERANK_DEPENDENCY_MISSING": _spec(503, False, "Cross-Encoder 重排依赖缺失"),
    "RERANK_MODEL_DOWNLOAD_FAILED": _spec(503, True, "Cross-Encoder 模型下载失败"),
    "RERANK_MODEL_LOAD_FAILED": _spec(503, False, "Cross-Encoder 模型加载失败"),
    "RERANK_MODEL_INCOMPATIBLE": _spec(409, False, "Cross-Encoder 模型与固定规格不兼容"),
    "RERANK_INFERENCE_TIMEOUT": _spec(504, True, "Cross-Encoder 重排推理超时"),
    "RERANK_INFERENCE_FAILED": _spec(502, False, "Cross-Encoder 重排推理失败"),
    # 语义结果（HTTP 200）
    "OK": _spec(200, False, "OK"),
    "EMPTY_KNOWLEDGE_BASE": _spec(200, False, "知识库为空"),
    "NO_RETRIEVAL_RESULT": _spec(200, False, "未检索到相关片段"),
    "INSUFFICIENT_EVIDENCE": _spec(200, False, "证据不足"),
    # 本地服务韧性边界（第三阶段：端到端超时 / 背压 / 请求体上限）
    "REQUEST_TIMEOUT": _spec(504, True, "请求处理超时"),
    "REQUEST_CANCELLED": _spec(499, False, "请求已取消"),
    "SERVICE_BUSY": _spec(503, True, "服务繁忙，暂时拒绝新请求"),
    "REQUEST_TOO_LARGE": _spec(413, False, "请求体过大"),
    # 单管理员安全基线（第五阶段 B）：认证 / 会话 / 限流 / 注入拦截
    "AUTH_REQUIRED": _spec(401, False, "需要登录后访问"),
    "AUTH_FAILED": _spec(401, False, "用户名或密码不正确"),
    "AUTH_NOT_CONFIGURED": _spec(503, False, "管理员认证尚未配置"),
    "AUTH_RATE_LIMITED": _spec(429, True, "登录尝试过于频繁，请稍后再试"),
    "REQUEST_RATE_LIMITED": _spec(429, True, "请求过于频繁，请稍后再试"),
    "PROMPT_INJECTION_BLOCKED": _spec(403, False, "请求被安全策略拦截"),
    # 兜底
    "INTERNAL_ERROR": _spec(500, False, "服务内部错误"),
}

# request_id 上下文：服务层设置后，provider 重试日志等下游日志可串联同一请求。
_request_id_var: ContextVar[str] = ContextVar("llm_compass_request_id", default="")


def set_request_id(request_id: str) -> Token:
    return _request_id_var.set(request_id)


def reset_request_id(token: Token) -> None:
    _request_id_var.reset(token)


def get_request_id() -> str:
    return _request_id_var.get()


class CompassError(Exception):
    """可预期的业务/外部错误，带稳定错误码与 HTTP 状态。"""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        hint: str | None = None,
        http_status: int | None = None,
        retryable: bool | None = None,
    ) -> None:
        spec = ERROR_SPECS.get(code)
        if spec is None:
            spec = ERROR_SPECS["INTERNAL_ERROR"]
        self.code = code if code in ERROR_SPECS else "INTERNAL_ERROR"
        self.message = message or spec.default_message
        self.http_status = spec.http_status if http_status is None else http_status
        self.retryable = spec.retryable if retryable is None else retryable
        self.details: dict[str, Any] = dict(details or {})
        self.hint = hint
        super().__init__(self.message)

    @property
    def exit_code(self) -> int:
        """CLI 退出码：配置/参数错误为 2，其它运行期错误为 1。"""

        if self.code in {"CONFIG_MISSING", "CONFIG_INVALID", "INVALID_PARAMETER"}:
            return 2
        return 1

    def to_dict(self, request_id: str, secrets: Iterable[str] = ()) -> dict[str, Any]:
        secrets = tuple(secrets)
        return {
            "code": self.code,
            "message": redact_secrets(self.message, secrets),
            "request_id": request_id,
            "retryable": self.retryable,
            "details": redact_value(self.details, secrets),
            "hint": redact_secrets(self.hint, secrets) if self.hint else None,
        }

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


_SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{6,}")
_AUTH_PATTERN = re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+")
_COOKIE_PATTERN = re.compile(r"(?i)(cookie\s*[:=]\s*)[^\s;]+")
_PASSWORD_FIELD_PATTERN = re.compile(r"(?i)((?:password|passwd|pwd)\s*[:=]\s*)\S+")
_PASSWORD_HASH_PATTERN = re.compile(r"pbkdf2-sha256\$[^\s\"']+")


def redact_secrets(text: str | None, secrets: Iterable[str] = ()) -> str | None:
    """把已知密钥与常见密钥形态替换为 ***，用于日志和错误响应。"""

    if text is None:
        return None
    result = str(text)
    for secret in secrets:
        if secret and len(str(secret)) >= 3:
            result = result.replace(str(secret), "***")
    result = _SECRET_PATTERN.sub("***", result)
    result = _AUTH_PATTERN.sub(r"\1***", result)
    result = _COOKIE_PATTERN.sub(r"\1***", result)
    result = _PASSWORD_FIELD_PATTERN.sub(r"\1***", result)
    result = _PASSWORD_HASH_PATTERN.sub("***", result)
    return result


def redact_value(value: Any, secrets: Iterable[str] = ()) -> Any:
    secrets = tuple(secrets)
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    if isinstance(value, dict):
        return {k: redact_value(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(v, secrets) for v in value]
    return value
