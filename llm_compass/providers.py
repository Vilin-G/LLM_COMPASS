"""外部模型/嵌入调用：有界超时、有限重试与稳定错误分类。"""

from __future__ import annotations

import logging
import threading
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


def _extract_chunk_text(result: Any) -> str:
    """流式 chunk 文本提取：与 ``_extract_content`` 相同，但不 strip。

    token 流的空白与换行是正文的一部分，由调用方累积后再统一处理；
    此处做 strip 会把中文回答里词间的空格逐个吞掉。
    """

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
    return str(content)


def _coerce_token_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def extract_usage(result: Any) -> dict[str, int] | None:
    """从 LangChain AIMessage / OpenAI 兼容响应中提取 token usage（归一化键名）。

    兼容两种形态：LangChain ``usage_metadata``（input/output_tokens）与
    原始 ``response_metadata['token_usage']``（prompt/completion_tokens）。
    无法识别或无 usage 时返回 None，不编造数字。
    """

    candidates: list[Any] = []
    usage_metadata = getattr(result, "usage_metadata", None)
    if isinstance(usage_metadata, dict):
        candidates.append(usage_metadata)
    response_metadata = getattr(result, "response_metadata", None)
    if isinstance(response_metadata, dict):
        for key in ("token_usage", "usage"):
            if isinstance(response_metadata.get(key), dict):
                candidates.append(response_metadata[key])
        if isinstance(response_metadata.get("usage_metadata"), dict):
            candidates.append(response_metadata["usage_metadata"])
    usage_attr = getattr(result, "usage", None)
    if isinstance(usage_attr, dict):
        candidates.append(usage_attr)
    for candidate in candidates:
        prompt = _coerce_token_int(
            candidate.get("prompt_tokens", candidate.get("input_tokens"))
        )
        completion = _coerce_token_int(
            candidate.get("completion_tokens", candidate.get("output_tokens"))
        )
        total = _coerce_token_int(candidate.get("total_tokens"))
        if prompt is None and completion is None and total is None:
            continue
        if total is None and prompt is not None and completion is not None:
            total = prompt + completion
        return {
            "prompt_tokens": prompt or 0,
            "completion_tokens": completion or 0,
            "total_tokens": total or ((prompt or 0) + (completion or 0)),
        }
    return None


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
    """包装 LangChain/自定义聊天模型，统一返回文本并施加有限重试。

    同时累计调用级统计（次数/尝试/重试/token usage），供真实评测做
    逐题与总量的调用diff；统计只记数字，不记录提示词与密钥。
    """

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
        self._stats_lock = threading.Lock()
        self._stats: dict[str, int] = {
            "calls": 0,
            "attempts": 0,
            "retries": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "known_usage_calls": 0,
            "unknown_usage_calls": 0,
        }

    def usage_snapshot(self) -> dict[str, int]:
        """返回累计调用统计的副本（线程安全）。"""

        with self._stats_lock:
            return dict(self._stats)

    def reset_usage_stats(self) -> None:
        with self._stats_lock:
            for key in self._stats:
                self._stats[key] = 0

    def _record_stats(
        self, *, attempts: int, usage: dict[str, int] | None
    ) -> None:
        with self._stats_lock:
            self._stats["calls"] += 1
            self._stats["attempts"] += attempts
            self._stats["retries"] += max(attempts - 1, 0)
            if usage is None:
                self._stats["unknown_usage_calls"] += 1
            else:
                self._stats["known_usage_calls"] += 1
                self._stats["prompt_tokens"] += int(usage.get("prompt_tokens", 0))
                self._stats["completion_tokens"] += int(
                    usage.get("completion_tokens", 0)
                )
                self._stats["total_tokens"] += int(usage.get("total_tokens", 0))

    def invoke_with_details(self, prompt: str) -> dict[str, Any]:
        """调用并返回 ``text`` 及本次调用的 usage/attempts/retries/latency。"""

        started = time.perf_counter()
        attempt_counter = {"count": 0}
        captured_usage: dict[str, dict[str, int] | None] = {"usage": None}

        def _call() -> str:
            attempt_counter["count"] += 1
            raw_result = self._inner.invoke(prompt)
            captured_usage["usage"] = extract_usage(raw_result)
            return _extract_content(raw_result)

        try:
            text = call_with_retry(
                _call,
                stage="model",
                timeout=self.timeout,
                max_retries=self.max_retries,
                backoff=self.backoff,
                secret=self._secret,
                sleep=self._sleep,
            )
        except BaseException:
            # 失败调用没有可信 usage：attempts 照实计数，token 不编造。
            self._record_stats(attempts=attempt_counter["count"] or 1, usage=None)
            raise
        attempts = attempt_counter["count"] or 1
        usage = captured_usage["usage"]
        self._record_stats(attempts=attempts, usage=usage)
        return {
            "text": text,
            "usage": usage,
            "attempts": attempts,
            "retries": max(attempts - 1, 0),
            "latency_ms": (time.perf_counter() - started) * 1000.0,
        }

    def invoke(self, prompt: str) -> str:
        return str(self.invoke_with_details(prompt)["text"])

    @property
    def supports_streaming(self) -> bool:
        return callable(getattr(self._inner, "stream", None))

    def stream_with_details(self, prompt: str, *, cancel_check: Callable[[], bool] | None = None):
        """真实流式调用：逐 chunk yield ``token`` 事件，末尾 yield ``done``。

        协议（生成器）：``{"type": "token", "text": ...}`` 若干个，
        最后 ``{"type": "done", "text": 全文, "usage": ..., "attempts": ...,
        "stream_mode": "live"|"fallback_single_chunk", "latency_ms": ...}``。

        重试边界：只有在尚未发出任何 token 时，失败才可按既有有限重试
        策略重试（已发出的正文无法撤回，静默重试会造成重复文本）；
        一旦发出过 token，后续失败直接分类为 CompassError 抛出。
        内层模型没有 ``stream`` 时不假装流式：走一次普通 invoke，
        以 ``fallback_single_chunk`` 明确标记只发出一个整块 token。
        取消通过 ``cancel_check`` 在 chunk 间轮询（同步模型调用无法
        中断进行中的单次 HTTP 请求，取消在下一个 chunk 边界生效）。
        """

        started = time.perf_counter()

        def _cancelled() -> bool:
            return bool(cancel_check and cancel_check())

        if not self.supports_streaming:
            if _cancelled():
                self._record_stats(attempts=1, usage=None)
                raise CompassError("REQUEST_CANCELLED", "请求已取消（流式开始前）")
            details = self.invoke_with_details(prompt)
            yield {
                "type": "done",
                "text": details["text"],
                "usage": details["usage"],
                "attempts": details["attempts"],
                "retries": details["retries"],
                "stream_mode": "fallback_single_chunk",
                "latency_ms": (time.perf_counter() - started) * 1000.0,
                "chunks_fallback": True,
            }
            return

        attempts = 0
        emitted_any = False
        full_parts: list[str] = []
        last_usage: dict[str, int] | None = None
        while True:
            attempts += 1
            try:
                iterator = iter(self._inner.stream(prompt))
                while True:
                    if _cancelled():
                        self._record_stats(attempts=attempts, usage=None)
                        raise CompassError(
                            "REQUEST_CANCELLED", "请求已取消（客户端断连或调用方停止）"
                        )
                    try:
                        chunk = next(iterator)
                    except StopIteration:
                        break
                    text = _extract_chunk_text(chunk)
                    usage = extract_usage(chunk)
                    if usage is not None:
                        last_usage = usage
                    if not text:
                        continue
                    emitted_any = True
                    full_parts.append(text)
                    yield {"type": "token", "text": text}
                break
            except CompassError:
                if not emitted_any:
                    self._record_stats(attempts=attempts, usage=None)
                else:
                    self._record_stats(attempts=attempts, usage=last_usage)
                raise
            except Exception as exc:  # noqa: BLE001 - 统一分类后再抛出
                error = classify_provider_error(
                    exc, stage="model", timeout=self.timeout, secret=self._secret
                )
                error.details.setdefault("attempts", attempts)
                error.details.setdefault(
                    "max_attempts", self.max_retries + 1
                )
                if (
                    not emitted_any
                    and error.retryable
                    and attempts <= self.max_retries
                ):
                    delay = min(
                        max(self.backoff, 0.0) * (2 ** (attempts - 1)),
                        MAX_BACKOFF_SECONDS,
                    )
                    logger.warning(
                        "流式调用未发出 token 即失败 request_id=%s code=%s attempt=%d/%d retry_in=%.2fs",
                        get_request_id() or "-",
                        error.code,
                        attempts,
                        self.max_retries + 1,
                        delay,
                    )
                    if delay > 0:
                        self._sleep(delay)
                    continue
                self._record_stats(attempts=attempts, usage=last_usage if emitted_any else None)
                raise error from exc
        self._record_stats(attempts=attempts, usage=last_usage)
        yield {
            "type": "done",
            "text": "".join(full_parts),
            "usage": last_usage,
            "attempts": attempts,
            "retries": max(attempts - 1, 0),
            "stream_mode": "live",
            "latency_ms": (time.perf_counter() - started) * 1000.0,
            "chunks_fallback": False,
        }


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
    chat_kwargs: dict[str, Any] = {
        "model": settings.chat_model,
        "api_key": settings.api_key,
        "base_url": settings.base_url,
        "timeout": settings.llm_timeout,
        "max_retries": 0,
        "temperature": float(settings.llm_temperature),
        # 流式时请 provider 在末尾 chunk 附带 usage（不支持的端点会忽略；
        # 无 usage 时统计记 unknown，不编造）。同步 invoke 不受影响。
        "stream_usage": True,
    }
    if int(settings.llm_max_tokens) > 0:
        chat_kwargs["max_tokens"] = int(settings.llm_max_tokens)
    if settings.llm_seed is not None:
        chat_kwargs["seed"] = int(settings.llm_seed)
    inner = ChatOpenAI(**chat_kwargs)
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
