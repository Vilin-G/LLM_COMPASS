"""FastAPI 入口：与 CLI 共用 RAGService 与同一套错误语义。"""

from __future__ import annotations

import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from llm_compass.config import Settings
from llm_compass.errors import CompassError, redact_secrets
from llm_compass.metrics import MetricsRegistry
from llm_compass.service import RAGService

logger = logging.getLogger("llm_compass.api")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _new_request_id() -> str:
    return uuid.uuid4().hex


def _request_id_from_header(value: str | None) -> str:
    if value and _REQUEST_ID_RE.fullmatch(value):
        return value
    return _new_request_id()


def _max_body_bytes(app: FastAPI) -> int:
    service = getattr(app.state, "service", None)
    settings = getattr(service, "settings", None)
    value = getattr(settings, "max_request_body_bytes", None)
    if value:
        return int(value)
    try:
        return int(os.getenv("API_MAX_REQUEST_BODY_BYTES", "32768"))
    except ValueError:
        return 32768


def _error_response(app: FastAPI, request: Request, exc: CompassError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or _new_request_id()
    return JSONResponse(
        status_code=exc.http_status,
        content=exc.to_dict(request_id, _secrets_for(app)),
        headers={"X-Request-ID": request_id},
    )


def _secrets_for(app: FastAPI) -> list[str]:
    secrets: list[str] = []
    service = getattr(app.state, "service", None)
    settings = getattr(service, "settings", None)
    if settings is not None and getattr(settings, "api_key", ""):
        secrets.append(settings.api_key)
    env_key = os.getenv("DASHSCOPE_API_KEY", "")
    if env_key:
        secrets.append(env_key)
    return secrets


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str


class AskResponse(BaseModel):
    answer: str
    request_id: str
    code: str
    outcome: str
    route: str
    grade: str | None = None
    sources: list[str] = Field(default_factory=list)
    retrieved_count: int = 0
    # 第五阶段三态证据门附加字段（向后兼容）：chat 路由时为空值。
    answerability: str | None = None
    evidence_coverage: float | None = None
    evidence_gaps: list[str] = Field(default_factory=list)
    fact_judgments: list[dict[str, Any]] = Field(default_factory=list)
    partial_generation: dict[str, Any] | None = None


def create_app(service: RAGService | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.service is None:
            try:
                settings = Settings.from_env()
                app.state.service = RAGService.create(settings)
                app.state.startup_error = None
                logger.info("RAG 服务启动完成（索引 chunks=%s）", app.state.service.index_info.chunk_count)
            except CompassError as exc:
                app.state.service = None
                app.state.startup_error = exc
                request_id = _new_request_id()
                logger.error(
                    "RAG 服务启动失败 request_id=%s code=%s message=%s hint=%s",
                    request_id,
                    exc.code,
                    redact_secrets(exc.message, _secrets_for(app)),
                    exc.hint,
                )
            except Exception as exc:  # noqa: BLE001 - 启动阶段也要给出可解释错误
                wrapped = CompassError(
                    "INTERNAL_ERROR",
                    "服务启动失败，请查看服务端日志。",
                    details={"error_type": type(exc).__name__},
                    hint="检查配置与索引目录权限；使用日志中的 request_id 定位。",
                )
                app.state.service = None
                app.state.startup_error = wrapped
                request_id = _new_request_id()
                logger.error(
                    "RAG 服务启动异常 request_id=%s type=%s message=%s",
                    request_id,
                    type(exc).__name__,
                    redact_secrets(str(exc), _secrets_for(app)),
                )
        yield
        service = getattr(app.state, "service", None)
        close = getattr(service, "close", None)
        if callable(close):
            close()

    app = FastAPI(
        title="学习笔记 RAG 问答 API",
        version="1.2.0",
        lifespan=lifespan,
    )
    app.state.service = service
    app.state.startup_error = None

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = _request_id_from_header(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        started = time.perf_counter()
        # 请求体上限：先看 Content-Length，再以实际读到的 body 长度为准（防伪造头）。
        if request.method in {"POST", "PUT", "PATCH"}:
            limit = _max_body_bytes(app)
            content_length = request.headers.get("content-length", "")
            too_large = False
            if content_length.isdigit() and int(content_length) > limit:
                too_large = True
            else:
                body = await request.body()
                too_large = len(body) > limit
            if too_large:
                problem = CompassError(
                    "REQUEST_TOO_LARGE",
                    f"请求体超过上限 {limit} 字节",
                    details={"max_request_body_bytes": limit},
                    hint="请缩短 question 后重试；当前接口只需发送很小的 JSON 请求体。",
                )
                response = _error_response(app, request, problem)
                response.headers["X-Request-ID"] = request_id
                logger.info(
                    "request_id=%s method=%s path=%s status=%d duration_ms=%.1f too_large=1",
                    request_id, request.method, request.url.path, response.status_code,
                    (time.perf_counter() - started) * 1000.0,
                )
                return response
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        duration_ms = (time.perf_counter() - started) * 1000.0
        svc = getattr(app.state, "service", None)
        metrics = getattr(svc, "metrics", None)
        if isinstance(metrics, MetricsRegistry):
            metrics.record_http(response.status_code)
        logger.info(
            "request_id=%s method=%s path=%s status=%d duration_ms=%.1f",
            request_id, request.method, request.url.path, response.status_code, duration_ms,
        )
        return response

    def _request_id(request: Request) -> str:
        return getattr(request.state, "request_id", None) or _new_request_id()

    @app.exception_handler(CompassError)
    async def compass_error_handler(request: Request, exc: CompassError):
        request_id = _request_id(request)
        payload = exc.to_dict(request_id, _secrets_for(app))
        return JSONResponse(
            status_code=exc.http_status,
            content=payload,
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        request_id = _request_id(request)
        errors = [
            {
                "loc": list(error.get("loc", [])),
                "msg": error.get("msg", ""),
                "type": error.get("type", ""),
            }
            for error in exc.errors()
        ]
        wrapped = CompassError(
            "INVALID_PARAMETER",
            "请求参数不合法：question 必须是字符串",
            details={"errors": errors},
            hint='请求体示例：{"question": "什么是 RRF？"}',
        )
        return JSONResponse(
            status_code=wrapped.http_status,
            content=wrapped.to_dict(request_id, _secrets_for(app)),
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        request_id = _request_id(request)
        safe = str(redact_secrets(str(exc), _secrets_for(app)))[:300]
        logger.error(
            "request_id=%s unhandled_error type=%s message=%s",
            request_id,
            type(exc).__name__,
            safe,
        )
        wrapped = CompassError(
            "INTERNAL_ERROR",
            "服务内部错误，请查看服务端日志。",
            details={"error_type": type(exc).__name__},
            hint="使用 response 中的 request_id 在服务端日志中定位问题。",
        )
        return JSONResponse(
            status_code=wrapped.http_status,
            content=wrapped.to_dict(request_id, _secrets_for(app)),
            headers={"X-Request-ID": request_id},
        )

    @app.get("/health")
    def health(request: Request):
        request_id = _request_id(request)
        startup_problem = getattr(app.state, "startup_error", None)
        if startup_problem is not None:
            return JSONResponse(
                status_code=503,
                content=startup_problem.to_dict(request_id, _secrets_for(app)),
                headers={"X-Request-ID": request_id},
            )
        current_service = getattr(app.state, "service", None)
        if current_service is None:
            problem = CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "服务尚未初始化完成",
                hint="等待服务启动完成，或检查服务端日志。",
            )
            return JSONResponse(
                status_code=503,
                content=problem.to_dict(request_id, _secrets_for(app)),
                headers={"X-Request-ID": request_id},
            )
        return {
            "status": "ok",
            "request_id": request_id,
            **current_service.health_info(),
        }

    @app.get("/livez")
    def livez(request: Request):
        """Liveness：进程活着就 200，不依赖配置/索引/上游模型。"""

        svc = getattr(app.state, "service", None)
        metrics = getattr(svc, "metrics", None)
        uptime = metrics.snapshot()["uptime_seconds"] if isinstance(metrics, MetricsRegistry) else 0.0
        return {
            "status": "alive",
            "request_id": _request_id(request),
            "uptime_seconds": uptime,
        }

    def _readiness_problem(request: Request):
        startup_problem = getattr(app.state, "startup_error", None)
        if startup_problem is not None:
            return _error_response(app, request, startup_problem)
        current_service = getattr(app.state, "service", None)
        if current_service is None:
            problem = CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "服务尚未初始化完成",
                hint="等待服务启动完成，或检查服务端日志。",
            )
            return _error_response(app, request, problem)
        return None

    @app.get("/readyz")
    def readyz(request: Request):
        """Readiness：配置合法且索引就绪才 200；语义拒答不影响就绪状态。"""

        problem = _readiness_problem(request)
        if problem is not None:
            return problem
        svc = app.state.service
        return {
            **svc.health_info(),
            "status": "ready",
            "request_id": _request_id(request),
        }

    @app.get("/metrics")
    def metrics(request: Request):
        """轻量进程内指标（计数/分布/延迟汇总），不含密钥与请求明细。"""

        svc = getattr(app.state, "service", None)
        ready = svc is not None and getattr(app.state, "startup_error", None) is None
        registry = getattr(svc, "metrics", None)
        snapshot = registry.snapshot() if isinstance(registry, MetricsRegistry) else MetricsRegistry().snapshot()
        payload: dict[str, Any] = {
            "status": "ok" if ready else "not_ready",
            "ready": ready,
            "request_id": _request_id(request),
            "metrics": snapshot,
        }
        if not ready:
            problem = getattr(app.state, "startup_error", None)
            payload["startup_error_code"] = getattr(problem, "code", "DEPENDENCY_UNAVAILABLE")
        return payload

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).resolve().parent / "static" / "index.html")

    @app.post("/ask", response_model=AskResponse)
    def ask(payload: AskRequest, request: Request):
        request_id = _request_id(request)
        if getattr(app.state, "startup_error", None) is not None:
            raise app.state.startup_error
        current_service = getattr(app.state, "service", None)
        if current_service is None:
            raise CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "问答服务尚未初始化",
                hint="检查服务端启动日志与配置。",
            )
        # API 层零等待背压：满载立即 SERVICE_BUSY，不把请求堆进无界队列。
        result = current_service.ask(
            payload.question, request_id=request_id, slot_wait_seconds=0.0
        )
        return AskResponse(**result.to_dict())

    return app


app = create_app()
