"""外部模型/嵌入调用：有界超时、有限重试与稳定错误分类。"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, TypeVar

from langchain_core.embeddings import Embeddings
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from .config import Settings, validate_provider_fields
from .errors import CompassError, get_request_id, redact_secrets
from .offline import DeterministicHashEmbeddings

logger = logging.getLogger("llm_compass.providers")

T = TypeVar("T")
MAX_BACKOFF_SECONDS = 5.0


def _extract_content(result: Any) -> str:
    content = result.content if hasattr(result, "content") else result
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", "")))
            else:
                parts.append(str(item))
        content = "".join(parts)
    if content is None:
        return ""
    return str(content).strip()


def _status_code(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def classify_provider_error(
    exc: Exception,
    *,
    stage: str,
    timeout: float,
    secret: str = "",
) -> CompassError:
    """把 provider SDK / 网络异常映射为稳定错误码；只标记真正可重试的错误。"""

    prefix = "MODEL" if stage == "model" else "EMBEDDING"
    label = "模型" if stage == "model" else "嵌入"
    status = _status_code(exc)
    name = type(exc).__name__.lower()
    safe_text = redact_secrets(str(exc), [secret]) or ""
    safe_text = safe_text[:500]
    details: dict[str, Any] = {
        "stage": stage,
        "timeout_seconds": timeout,
        "exception_type": type(exc).__name__,
    }
    if status is not None:
        details["upstream_status"] = status
    if safe_text:
        details["upstream_error"] = safe_text

    timeout_hint = (
        "检查模型服务网络与响应速度，或调大 LLM_TIMEOUT_SECONDS。"
        if stage == "model"
        else "检查嵌入服务网络与响应速度，或调大 EMBEDDING_TIMEOUT_SECONDS。"
    )
    rate_hint = "降低请求频率或稍后重试；已按配置上限重试，不会无限重试。"

    if isinstance(exc, TimeoutError) or "timeout" in name or status == 408:
        return CompassError(
            f"{prefix}_TIMEOUT",
            f"{label}调用超时（单次超时 {timeout:g} 秒）",
            details=details,
            hint=timeout_hint,
        )
    if status == 429 or "ratelimit" in name:
        return CompassError(
            f"{prefix}_RATE_LIMITED",
            f"{label}服务触发限流（HTTP 429）",
            details=details,
            hint=rate_hint,
        )
    if status in {401, 403}:
        return CompassError(
            f"{prefix}_AUTH_FAILED",
            f"{label}服务认证失败（HTTP {status}）",
            details=details,
            hint="检查 DASHSCOPE_API_KEY 是否有效、是否有该模型权限，以及 DASHSCOPE_BASE_URL 是否正确。",
        )
    if isinstance(exc, ConnectionError) or "connection" in name:
        return CompassError(
            f"{prefix}_UNAVAILABLE",
            f"无法连接{label}服务",
            details=details,
            hint="检查 DASHSCOPE_BASE_URL、网络连通性与服务端是否可用。",
        )
    if status is not None and status >= 500:
        return CompassError(
            f"{prefix}_ERROR",
            f"{label}服务返回错误（HTTP {status}）",
            details=details,
            hint="上游服务临时错误，已按配置上限做有限重试；如持续失败请检查服务状态。",
            retryable=True,
        )
    if status is not None and 400 <= status < 500:
        return CompassError(
            f"{prefix}_ERROR",
            f"{label}服务拒绝了请求（HTTP {status}）",
            details=details,
            hint="检查模型名、接口地址与请求参数；该类错误不会自动重试。",
            retryable=False,
        )
    return CompassError(
        f"{prefix}_ERROR",
        f"{label}调用失败：{safe_text or type(exc).__name__}",
        details=details,
        hint="检查模型服务配置与输入；未知错误不会自动重试。",
        retryable=False,
    )


def call_with_retry(
    fn: Callable[[], T],
    *,
    stage: str,
    timeout: float,
    max_retries: int,
    backoff: float,
    secret: str = "",
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """最多尝试 ``max_retries + 1`` 次；只对 timeout/429/连接/5xx 重试。"""

    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    total_attempts = max_retries + 1
    for attempt in range(1, total_attempts + 1):
        try:
            return fn()
        except CompassError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一分类后再抛出
            error = classify_provider_error(
                exc, stage=stage, timeout=timeout, secret=secret
            )
            error.details.setdefault("attempts", attempt)
            error.details.setdefault("max_attempts", total_attempts)
            if error.retryable and attempt < total_attempts:
                delay = min(max(backoff, 0.0) * (2 ** (attempt - 1)), MAX_BACKOFF_SECONDS)
                safe_message = redact_secrets(error.message, [secret])
                logger.warning(
                    "外部调用失败 request_id=%s stage=%s code=%s attempt=%d/%d retry_in=%.2fs message=%s",
                    get_request_id() or "-",
                    stage,
                    error.code,
                    attempt,
                    total_attempts,
                    delay,
                    safe_message,
                )
                if delay > 0:
                    sleep(delay)
                continue
            raise error from exc
    raise AssertionError("unreachable")  # pragma: no cover


class ResilientChatModel:
    """包装 LangChain/自定义聊天模型，统一返回文本并施加有限重试。"""

    def __init__(
        self,
        inner: Any,
        *,
        timeout: float,
        max_retries: int,
        backoff: float,
        secret: str = "",
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._inner = inner
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self._secret = secret
        self._sleep = sleep

    def invoke(self, prompt: str) -> str:
        def _call() -> str:
            return _extract_content(self._inner.invoke(prompt))

        return call_with_retry(
            _call,
            stage="model",
            timeout=self.timeout,
            max_retries=self.max_retries,
            backoff=self.backoff,
            secret=self._secret,
            sleep=self._sleep,
        )


class ResilientEmbeddings(Embeddings):
    """包装嵌入客户端，对 embed_documents / embed_query 统一施加有限重试。"""

    def __init__(
        self,
        inner: Any,
        *,
        timeout: float,
        max_retries: int,
        backoff: float,
        secret: str = "",
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._inner = inner
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self._secret = secret
        self._sleep = sleep

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        batch = list(texts)
        return call_with_retry(
            lambda: self._inner.embed_documents(batch),
            stage="embedding",
            timeout=self.timeout,
            max_retries=self.max_retries,
            backoff=self.backoff,
            secret=self._secret,
            sleep=self._sleep,
        )

    def embed_query(self, text: str) -> list[float]:
        return call_with_retry(
            lambda: self._inner.embed_query(text),
            stage="embedding",
            timeout=self.timeout,
            max_retries=self.max_retries,
            backoff=self.backoff,
            secret=self._secret,
            sleep=self._sleep,
        )


def build_chat_model(settings: Settings) -> ResilientChatModel:
    validate_provider_fields(settings, need_chat=True, need_embedding=False)
    inner = ChatOpenAI(
        model=settings.chat_model,
        api_key=settings.api_key,
        base_url=settings.base_url,
        timeout=settings.llm_timeout,
        max_retries=0,
        temperature=0,
    )
    return ResilientChatModel(
        inner,
        timeout=settings.llm_timeout,
        max_retries=settings.llm_max_retries,
        backoff=settings.retry_backoff,
        secret=settings.api_key,
    )


def build_embeddings(settings: Settings) -> Embeddings:
    validate_provider_fields(settings, need_chat=False, need_embedding=True)
    if settings.embedding_backend == "offline":
        return DeterministicHashEmbeddings(
            dimension=settings.offline_embedding_dim,
            model_id=settings.embedding_model or "hash-embed-v1",
        )
    if settings.embedding_backend == "semantic":
        from .semantic import build_semantic_embeddings

        return build_semantic_embeddings(settings)
    inner = OpenAIEmbeddings(
        model=settings.embedding_model,
        api_key=settings.api_key,
        base_url=settings.base_url,
        check_embedding_ctx_length=False,
        timeout=settings.embedding_timeout,
        max_retries=0,
    )
    return ResilientEmbeddings(
        inner,
        timeout=settings.embedding_timeout,
        max_retries=settings.embedding_max_retries,
        backoff=settings.retry_backoff,
        secret=settings.api_key,
    )
