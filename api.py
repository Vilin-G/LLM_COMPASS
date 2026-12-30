"""FastAPI 入口：与 CLI 共用 RAGService 与同一套错误语义。"""

from __future__ import annotations

import logging
import os
import re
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
from llm_compass.service import RAGService

logger = logging.getLogger("llm_compass.api")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _new_request_id() -> str:
    return uuid.uuid4().hex


def _request_id_from_header(value: str | None) -> str:
    if value and _REQUEST_ID_RE.fullmatch(value):
        return value
    return _new_request_id()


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
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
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
        result = current_service.ask(payload.question, request_id=request_id)
        return AskResponse(**result.to_dict())

    return app


app = create_app()
