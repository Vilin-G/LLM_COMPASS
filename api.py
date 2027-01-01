"""FastAPI 入口：与 CLI 共用 RAGService 与同一套错误语义。"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from llm_compass.config import Settings
from llm_compass.conversation import ConversationService
from llm_compass.errors import CompassError, redact_secrets
from llm_compass.feedback import FeedbackStore
from llm_compass.metrics import MetricsRegistry
from llm_compass.notes_admin import (
    flatten_refresh,
    group_knowledge_sources,
    resolve_note_target,
    safe_notes_fingerprint,
    validate_note_content,
    validate_note_filename,
    write_note_atomically,
)
from llm_compass.roles import (
    GUEST_JOIN_LIMIT,
    GUEST_JOIN_WINDOW_SECONDS,
    ROLE_ADMIN,
    ROLE_GUEST,
    RoleApiError,
    forbidden_error,
    principal_role,
    principal_subject,
    validate_admin_rating_filter,
    validate_feedback_payload,
    validate_revoke_subject_payload,
)
from llm_compass.security import SESSION_COOKIE_NAME, AuthService
from llm_compass.service import RAGService
from llm_compass.source_preview import SourceNotFoundError, preview_source_chunks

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


def _error_response(
    app: FastAPI,
    request: Request,
    exc: CompassError,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or _new_request_id()
    headers = {"X-Request-ID": request_id}
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        status_code=exc.http_status,
        content=exc.to_dict(request_id, _secrets_for(app)),
        headers=headers,
    )


def _secrets_for(app: FastAPI) -> list[str]:
    secrets: list[str] = []
    service = getattr(app.state, "service", None)
    settings = getattr(service, "settings", None)
    auth = getattr(app.state, "auth_service", None)
    if settings is None and auth is not None:
        settings = getattr(auth, "settings", None)
    if settings is not None:
        for attr in ("api_key", "admin_password_hash", "admin_api_token_hash"):
            value = getattr(settings, attr, "")
            if value:
                secrets.append(str(value))
    env_key = os.getenv("DASHSCOPE_API_KEY", "")
    if env_key:
        secrets.append(env_key)
    env_hash = os.getenv("ADMIN_PASSWORD_HASH", "")
    if env_hash:
        secrets.append(env_hash)
    return secrets


def _auth_for(app: FastAPI) -> AuthService | None:
    auth = getattr(app.state, "auth_service", None)
    return auth if isinstance(auth, AuthService) else None


def _auth_enforced(app: FastAPI, request: Request) -> bool:
    auth = _auth_for(app)
    if auth is None:
        return False
    return auth.is_enforced(request.scope.get("server"))


def _principal(request: Request) -> dict[str, Any] | None:
    principal = getattr(request.state, "principal", None)
    return principal if isinstance(principal, dict) else None


def _client_ip(app: FastAPI, request: Request) -> str:
    auth = _auth_for(app)
    client_host = request.client.host if request.client is not None else None
    if auth is not None:
        return auth.client_ip(request.headers, client_host)
    return str(client_host or "unknown")


# 公开路径：登录页、存活检查、就绪/健康最小状态（handler 内决定详情边界）。
# /auth/status 只返回是否强制认证与当前会话主体，未登录可访问且不占限流额度。
_PUBLIC_PATHS = {
    "/login",
    "/livez",
    "/readyz",
    "/health",
    "/favicon.ico",
    "/favicon.svg",
    "/auth/status",
    "/auth/guest",
}
# API 路径未登录返回 401 JSON（不重定向）；其余页面 GET 跳登录页。
_API_PATHS = {
    "/ask",
    "/ask/stream",
    "/metrics",
    "/logout",
    "/docs",
    "/openapi.json",
    "/sources/preview",
}


def _is_api_path(path: str) -> bool:
    """是否属于 API 面（未登录返 401 JSON 而非跳登录页）。

    会话端点 ``/conversations`` 与 ``/conversations/{id}/ask`` 是带路径
    参数的 API 面，必须与 ``/ask`` 同样 401，不得按页面 GET 重定向。
    双角色新增面（契约 §0）：``/feedback``、``/admin``、``/knowledge``
    同样未登录 401 JSON。
    """

    return (
        path in _API_PATHS
        or path == "/conversations"
        or path.startswith("/conversations/")
        or path == "/feedback"
        or path.startswith("/feedback/")
        or path == "/admin"
        or path.startswith("/admin/")
        or path == "/knowledge"
        or path.startswith("/knowledge/")
    )


def _auth_not_configured_error(missing: list[str] | None = None) -> CompassError:
    return CompassError(
        "AUTH_NOT_CONFIGURED",
        "管理员认证尚未配置，服务拒绝对外提供问答",
        details={"missing": missing or ["ADMIN_PASSWORD_HASH"]},
        hint=(
            "请在本机运行 python scripts/hash_admin_password.py 生成密码哈希，"
            "写入 .env 的 ADMIN_PASSWORD_HASH 后重启（见 SECURITY.md）。"
        ),
    )


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str
    password: str


class CreateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None


class RenameConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str


class ConversationAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    # 契约保留字段：当前恒返回 SSE（text/event-stream），忽略该值。
    stream: bool = True


class ConversationSummaryOut(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0


class ConversationMessageOut(BaseModel):
    id: str
    role: str
    content: str
    created_at: str
    outcome: str | None = None
    partial_mode: str | None = None
    code: str | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] | None = None


class ConversationDetailOut(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[ConversationMessageOut] = Field(default_factory=list)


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
    decision_reason: str | None = None
    fact_judgments: list[dict[str, Any]] = Field(default_factory=list)
    partial_generation: dict[str, Any] | None = None


def create_app(
    service: RAGService | None = None,
    auth_service: AuthService | None = None,
    conversation_service: ConversationService | None = None,
    frontend_dist: Path | str | None = None,
) -> FastAPI:
    _repo_root = Path(__file__).resolve().parent
    # Vue 构建产物目录：默认仓库内 frontend/dist，可由调用方注入临时目录
    # （集成测试据此模拟 dist 存在/不存在，不依赖本地是否已构建前端）。
    _dist = (
        Path(frontend_dist).resolve()
        if frontend_dist is not None
        else _repo_root / "frontend" / "dist"
    )
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.service is None:
            try:
                settings = Settings.from_env()
                if getattr(app.state, "auth_service", None) is None:
                    app.state.auth_service = AuthService(settings)
                auth = app.state.auth_service
                if auth.is_enforced(None) and not auth.configured:
                    # 对外/强制认证但未配置管理员：fail-closed（/readyz 503，
                    # /ask 拒绝），不构建索引、不降级为无认证服务。
                    app.state.service = None
                    app.state.startup_error = _auth_not_configured_error()
                    logger.error(
                        "管理员认证未配置（AUTH_NOT_CONFIGURED）：强制认证模式拒绝启动问答服务"
                    )
                else:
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
    # Vue 构建产物是否就绪：就绪时根路径与 /assets 作为公开 SPA 壳，
    # 未登录也能加载前端并在浏览器内渲染全屏登录视图（不跳转旧 HTML 页）；
    # 构建产物不存在时保持原生页回退与原 302 跳转语义不变。
    _spa_ready = (_dist / "index.html").is_file() and (_dist / "assets").is_dir()

    def _is_public_path(path: str, method: str = "GET") -> bool:
        if path in _PUBLIC_PATHS:
            return True
        if _spa_ready and method in {"GET", "HEAD"} and (
            path == "/" or path.startswith("/assets/")
        ):
            return True
        return False

    app.state.service = service
    app.state.frontend_dist = _dist
    # 会话服务默认懒构造（首次访问 /conversations* 时按当前 RAGService 的
    # 设置创建，见 _conversation_service_for）；测试可显式注入隔离了
    # tmp_path 数据库的实例。懒构造避免普通 /ask 场景仅因建 app 就在
    # 仓库 data/ 下生成会话库文件。
    app.state.conversation_service = conversation_service
    # 反馈存储懒构造（与 conversation_service 同模式）：首次访问反馈接口时
    # 按当前 RAGService 设置的 conversation_db_path 构造（同一 SQLite 文件）。
    app.state.feedback_store = None
    app.state.startup_error = None
    if auth_service is not None:
        app.state.auth_service = auth_service
    elif service is not None:
        app.state.auth_service = AuthService(service.settings)
        if app.state.auth_service.is_enforced(None) and not app.state.auth_service.configured:
            app.state.startup_error = _auth_not_configured_error()
    else:
        app.state.auth_service = None

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = _request_id_from_header(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        started = time.perf_counter()
        # 第五阶段 B 认证门：强制认证且未登录时，API 返回 401、页面跳 /login。
        # 公开路径（/login、/livez、/readyz、/health 最小状态）放行由 handler
        # 决定详情边界；reenabled 检查在 handler 内重复（纵深防御）。
        auth = _auth_for(app)
        request.state.principal = None
        if auth is not None and auth.is_enforced(request.scope.get("server")):
            principal = auth.authenticate(request.headers)
            request.state.principal = principal
            path = request.url.path
            if not _is_public_path(path, request.method) and principal is None:
                auth.audit(
                    "auth_failed",
                    result="denied",
                    ip=_client_ip(app, request),
                    request_id=request_id,
                    detail=path,
                )
                if _is_api_path(path) or path.startswith("/__admin") or request.method != "GET":
                    problem = CompassError(
                        "AUTH_REQUIRED",
                        "需要登录后访问",
                        hint="请先在 /login 登录（或使用单独生成的 API bearer token）。",
                    )
                    return _error_response(app, request, problem)
                from urllib.parse import quote

                return RedirectResponse(
                    url=f"/login?next={quote(path, safe='/')}", status_code=302
                )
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
        if exc.code == "PROMPT_INJECTION_BLOCKED":
            auth = _auth_for(app)
            if auth is not None:
                principal = _principal(request)
                auth.audit(
                    "prompt_guard_blocked",
                    result="blocked",
                    subject=principal.get("username") if principal else None,
                    ip=_client_ip(app, request),
                    request_id=request_id,
                    detail=",".join(str(c) for c in exc.details.get("categories", [])) or None,
                )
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

    def _minimal_status(request: Request) -> tuple[bool, str]:
        """最小就绪状态（仅状态与稳定码，不含任何配置/路径/索引详情）。"""

        auth = _auth_for(app)
        if (
            auth is not None
            and auth.is_enforced(request.scope.get("server"))
            and not auth.configured
        ):
            # 强制认证（含仅由实际绑定地址触发的 auto 情形）但无凭据：不通过。
            return False, "AUTH_NOT_CONFIGURED"
        startup_problem = getattr(app.state, "startup_error", None)
        if startup_problem is not None:
            return False, str(getattr(startup_problem, "code", "DEPENDENCY_UNAVAILABLE"))
        if getattr(app.state, "service", None) is None:
            return False, "DEPENDENCY_UNAVAILABLE"
        return True, "OK"

    @app.get("/health")
    def health(request: Request):
        request_id = _request_id(request)
        # 强制认证模式下未登录仅返回最小状态；登录后/未启用认证返回详情
        # （health_info 的 config 已脱敏为目录名级摘要，不含绝对路径/密钥）。
        # 双角色（契约 §1）：guest 登录态同样只返回最小状态，不暴露配置/索引详情。
        _health_principal = _principal(request)
        if (_auth_enforced(app, request) and _health_principal is None) or (
            _health_principal is not None
            and str(_health_principal.get("role") or "") == ROLE_GUEST
        ):
            ready, code = _minimal_status(request)
            return JSONResponse(
                status_code=200 if ready else 503,
                content={
                    "status": "ready" if ready else "not_ready",
                    "code": code,
                    "request_id": request_id,
                },
                headers={"X-Request-ID": request_id},
            )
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
        """Readiness：配置合法且索引就绪才 200；语义拒答不影响就绪状态。

        强制认证时未登录只返回最小状态（Docker 健康检查据此判活/判就绪，
        且缺管理员配置时以 AUTH_NOT_CONFIGURED 503 fail-closed）；
        登录后返回完整 health_info 详情。
        """

        # 双角色（契约 §1）：guest 登录态访问 /readyz 只返回最小状态。
        _ready_principal = _principal(request)
        if (_auth_enforced(app, request) and _ready_principal is None) or (
            _ready_principal is not None
            and str(_ready_principal.get("role") or "") == ROLE_GUEST
        ):
            ready, code = _minimal_status(request)
            return JSONResponse(
                status_code=200 if ready else 503,
                content={
                    "status": "ready" if ready else "not_ready",
                    "code": code,
                    "request_id": _request_id(request),
                },
                headers={"X-Request-ID": _request_id(request)},
            )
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

        # 双角色（契约 §1）：未登录 401、guest 403（本机免登录放行）。
        _require_admin(request)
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

    @app.get("/auth/status")
    def auth_status(request: Request):
        """最小认证状态（公开、不占问答限流额度、不泄露任何哈希/配置细节）。

        前端启动时据此决定显示全屏登录视图还是主界面：
        required/auto 强认证且未登录 → auth_required=true, authenticated=false；
        auto 未配置凭据的本机模式 → auth_required=false（免登录兼容）。
        双角色（契约 §1）：已登录返回真实 role/subject_id；guest 开关恒为
        真实布尔值（未登录也不省略），响应保持 Cache-Control: no-store。
        """

        principal = _principal(request)
        enforced = _auth_enforced(app, request)
        username = principal.get("username") if principal else None
        role = None
        subject_id = None
        if principal is not None:
            role_value = str(principal.get("role") or ROLE_ADMIN)
            role = role_value if role_value in {ROLE_ADMIN, ROLE_GUEST} else ROLE_ADMIN
            subject_value = principal_subject(principal)
            subject_id = subject_value or None
        guest_enabled = False
        _status_settings = None
        _status_svc = getattr(app.state, "service", None)
        _status_settings = getattr(_status_svc, "settings", None)
        if _status_settings is None:
            _status_auth = _auth_for(app)
            _status_settings = getattr(_status_auth, "settings", None) if _status_auth else None
        if _status_settings is not None:
            guest_enabled = bool(getattr(_status_settings, "guest_access_enabled", False))
        return JSONResponse(
            content={
                "auth_required": bool(enforced),
                "authenticated": principal is not None,
                "username": str(username) if username else None,
                "role": role,
                "subject_id": subject_id,
                "guest_access_enabled": guest_enabled,
            },
            headers={
                "Cache-Control": "no-store",
                "X-Request-ID": _request_id(request),
            },
        )

    @app.get("/sources/preview")
    def source_preview(request: Request, source: str = ""):
        """只读来源片段预览：仅精确过滤内存已索引 chunks，不读任意路径。"""

        _require_ask_ready(request)
        current_service = getattr(app.state, "service", None)
        payload = preview_source_chunks(
            getattr(current_service, "split_docs", []) or [], source
        )
        if payload is None:
            raise SourceNotFoundError()
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "no-store", "X-Request-ID": _request_id(request)},
        )

    @app.get("/login")
    def login_page():
        return FileResponse(Path(__file__).resolve().parent / "static" / "login.html")

    @app.post("/login")
    def login(payload: LoginRequest, request: Request):
        request_id = _request_id(request)
        auth = _auth_for(app)
        if auth is None or not auth.password_configured:
            raise _auth_not_configured_error()
        ip = _client_ip(app, request)
        retry_after = auth.login_retry_after(payload.username, ip)
        if retry_after > 0:
            auth.audit(
                "rate_limited", result="denied", subject=payload.username,
                ip=ip, request_id=request_id, detail="login",
            )
            problem = CompassError(
                "AUTH_RATE_LIMITED",
                "登录尝试过于频繁，请稍后再试",
                details={"retry_after_seconds": retry_after},
                hint="连续登录失败已触发限流；请等待窗口结束后再试（管理员本人从其他网络登录不受影响）。",
            )
            return _error_response(
                app, request, problem, {"Retry-After": str(retry_after)}
            )
        if not auth.verify_login(payload.username, payload.password):
            auth.record_login_failure(payload.username, ip)
            auth.audit(
                "login_failed", result="denied", subject=payload.username,
                ip=ip, request_id=request_id, detail="credentials",
            )
            raise CompassError(
                "AUTH_FAILED",
                "用户名或密码不正确",
                hint="请核对管理员用户名与密码；多次失败会触发短暂限流。",
            )
        auth.clear_login_failures(payload.username, ip)
        # 登录轮换：若请求携带旧会话 Cookie，先撤销旧会话再发新 token。
        old_token = auth.cookie_token_from_headers(request.headers)
        if old_token:
            auth.sessions.revoke(old_token)
        token = auth.sessions.create(auth.username)
        auth.audit(
            "login_success", result="ok", subject=auth.username,
            ip=ip, request_id=request_id, detail="cookie",
        )
        response = JSONResponse(
            content={
                "status": "ok",
                "username": auth.username,
                "request_id": request_id,
                "role": ROLE_ADMIN,
                "subject_id": auth.username,
            },
            headers={"X-Request-ID": request_id},
        )
        idle_seconds = int(getattr(auth.settings, "session_idle_seconds", 1800))
        response.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            max_age=idle_seconds,
            path="/",
            httponly=True,
            samesite="lax",
            secure=auth.cookie_secure(scheme=request.url.scheme, headers=request.headers),
        )
        return response

    @app.post("/auth/guest")
    def guest_login(request: Request, payload: Any = Body(default=None)):
        """免密访客进入（契约 §1）：公开路径，先判开关再判 IP 限流。

        开关关闭 → 403 FORBIDDEN；同 IP 超 20 次/300 秒 → 429
        AUTH_RATE_LIMITED + Retry-After。成功种与 /login 完全相同的
        Cookie（max_age 用访客 idle 配置），审计只记脱敏事件。
        """

        request_id = _request_id(request)
        auth = _auth_for(app)
        settings = getattr(auth, "settings", None) if auth is not None else None
        if settings is None:
            _svc = getattr(app.state, "service", None)
            settings = getattr(_svc, "settings", None)
        if settings is None or not bool(getattr(settings, "guest_access_enabled", False)):
            raise forbidden_error("访客体验入口未开放")
        if auth is None:
            raise _auth_not_configured_error()
        ip = _client_ip(app, request)
        allowed, retry_after = auth.login_limiter.try_acquire(
            f"guest-join:{ip}", GUEST_JOIN_LIMIT, float(GUEST_JOIN_WINDOW_SECONDS)
        )
        if not allowed:
            auth.audit(
                "rate_limited", result="denied", subject=None,
                ip=ip, request_id=request_id, detail="guest-join",
            )
            problem = CompassError(
                "AUTH_RATE_LIMITED",
                "访客进入尝试过于频繁，请稍后再试",
                details={"retry_after_seconds": retry_after},
                hint="同一网络的访客进入过于频繁；请等待窗口结束后再试。",
            )
            return _error_response(
                app, request, problem, {"Retry-After": str(retry_after)}
            )
        token, subject_id = auth.create_guest_session()
        auth.audit(
            "auth.guest_login", result="ok", subject=subject_id,
            ip=ip, request_id=request_id, detail="guest",
        )
        response = JSONResponse(
            content={
                "ok": True,
                "username": "guest",
                "role": ROLE_GUEST,
                "subject_id": subject_id,
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )
        idle_seconds = int(getattr(settings, "guest_session_idle_seconds", 1800))
        response.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            max_age=idle_seconds,
            path="/",
            httponly=True,
            samesite="lax",
            secure=auth.cookie_secure(scheme=request.url.scheme, headers=request.headers),
        )
        return response

    @app.post("/logout")
    def logout(request: Request):
        request_id = _request_id(request)
        auth = _auth_for(app)
        principal = _principal(request)
        if auth is not None:
            old_token = auth.cookie_token_from_headers(request.headers)
            if old_token:
                auth.sessions.revoke(old_token)
            auth.audit(
                "logout",
                result="ok",
                subject=principal.get("username") if principal else auth.username,
                ip=_client_ip(app, request),
                request_id=request_id,
                detail="cookie" if old_token else "bearer-or-anonymous",
            )
        response = JSONResponse(
            content={"status": "ok", "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )
        secure = (
            auth.cookie_secure(scheme=request.url.scheme, headers=request.headers)
            if auth is not None
            else False
        )
        response.set_cookie(
            SESSION_COOKIE_NAME,
            "",
            max_age=0,
            path="/",
            httponly=True,
            samesite="lax",
            secure=secure,
        )
        return response

    # Vue 生产托管（docs/CONVERSATION_API.md §6 最小片段）：dist 存在时挂载
    # /assets 且根路径返回 dist/index.html；不存在时回退原生 static/index.html。
    if (_dist / "index.html").is_file() and (_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(_dist / "assets")), name="assets")

    @app.get("/favicon.svg")
    def favicon_svg():
        candidate = _dist / "favicon.svg"
        if not candidate.is_file():
            candidate = _repo_root / "frontend" / "public" / "favicon.svg"
        if candidate.is_file():
            return FileResponse(candidate, media_type="image/svg+xml")
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    @app.get("/")
    def index():
        if (_dist / "index.html").is_file():
            return FileResponse(_dist / "index.html")
        return FileResponse(_repo_root / "static" / "index.html")

    # ---- /ask、/ask/stream 与会话问答共用的准入帮助（收敛 seam）----
    def _require_ask_ready(request: Request):
        """统一准入：强制认证未登录 401、启动错误原样抛、服务未就绪 503。

        与收敛前 /ask、/ask/stream 逐行等价；会话 CRUD 与会话问答复用
        同一准入，不另设绕过就绪检查的侧门。
        """

        auth = _auth_for(app)
        enforced = _auth_enforced(app, request)
        principal = _principal(request)
        if enforced and principal is None:
            raise CompassError(
                "AUTH_REQUIRED",
                "需要登录后访问",
                hint="请先在 /login 登录（或使用单独生成的 API bearer token）。",
            )
        if getattr(app.state, "startup_error", None) is not None:
            raise app.state.startup_error
        current_service = getattr(app.state, "service", None)
        if current_service is None:
            raise CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "问答服务尚未初始化",
                hint="检查服务端启动日志与配置。",
            )
        return current_service

    def _ask_rate_limit_response(request: Request, *, detail: str):
        """统一问答限流：仅强制认证+已登录时按管理员+IP 同桶计数。

        超限返回 429 JSON（含 Retry-After）+ 审计；未超限/未启用认证
        返回 None。与收敛前行为一致：未启用认证的本机开发模式不计限流。
        会话问答传 detail="conversation-ask"，与 /ask 共用同一限流桶。
        双角色（契约 §1）：guest 走 ``ask-guest:{subject_id}`` 独立桶与
        访客配额，与 admin 及其他访客互不挤占。
        """

        request_id = _request_id(request)
        auth = _auth_for(app)
        enforced = _auth_enforced(app, request)
        principal = _principal(request)
        if enforced and auth is not None and principal is not None:
            role = principal_role(principal, enforced=True)
            subject = principal_subject(principal) or str(
                principal.get("username") or auth.username
            )
            allowed, retry_after = auth.ask_try_acquire(
                subject, _client_ip(app, request), role=role
            )
            if not allowed:
                auth.audit(
                    "rate_limited", result="denied",
                    subject=subject,
                    ip=_client_ip(app, request), request_id=request_id, detail=detail,
                )
                problem = CompassError(
                    "REQUEST_RATE_LIMITED",
                    "请求过于频繁，请稍后再试",
                    details={"retry_after_seconds": retry_after},
                    hint="问答窗口内请求过多；请等待 Retry-After 秒数后重试（压测演示可调大 ASK_RATE_LIMIT）。",
                )
                return _error_response(
                    app, request, problem, {"Retry-After": str(retry_after)}
                )
        return None

    def _conversation_owner(request: Request) -> str:
        """会话归属主体：优先 subject_id；未启用认证的本机开发固定 "local"。"""

        principal = _principal(request)
        if principal is not None:
            subject = principal_subject(principal)
            if subject:
                return subject
        auth = _auth_for(app)
        if auth is not None and _auth_enforced(app, request):
            return auth.username
        return "local"

    def _conversation_service_for() -> ConversationService:
        """懒构造会话服务：注入优先，其次按当前 RAGService 设置构造。"""

        existing = getattr(app.state, "conversation_service", None)
        if existing is not None:
            return existing
        current_service = getattr(app.state, "service", None)
        if current_service is None:
            raise CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "问答服务尚未初始化",
                hint="检查服务端启动日志与配置。",
            )
        created = ConversationService(current_service)
        app.state.conversation_service = created
        return created

    # ---- 双角色准入与反馈存储（契约 §1/§3）--------------------------
    def _request_role(request: Request) -> str:
        """当前请求角色：principal 优先；本机免登录模式视为 admin。"""

        return principal_role(
            _principal(request), enforced=_auth_enforced(app, request)
        )

    def _require_admin(request: Request):
        """管理端统一准入：未登录 401、guest 403、本机免登录放行。

        强制认证时中间件已对 API 面返回 401，这里纵深再查一次（/metrics
        等直接调用 handler 的场景同样受保护）；guest 拒绝写脱敏审计。
        """

        principal = _principal(request)
        enforced = _auth_enforced(app, request)
        if enforced and principal is None:
            raise CompassError(
                "AUTH_REQUIRED",
                "需要登录后访问",
                hint="请先在 /login 登录（或使用单独生成的 API bearer token）。",
            )
        if principal is not None and _request_role(request) != ROLE_ADMIN:
            auth = _auth_for(app)
            if auth is not None:
                auth.audit(
                    "admin_forbidden", result="denied",
                    subject=principal_subject(principal) or principal.get("username"),
                    ip=_client_ip(app, request),
                    request_id=_request_id(request),
                    detail=request.url.path,
                )
            raise forbidden_error()
        return principal

    def _require_login(request: Request):
        """已登录准入（反馈等登录用户接口）：强制认证未登录 401；本机免登录放行。"""

        if _auth_enforced(app, request) and _principal(request) is None:
            raise CompassError(
                "AUTH_REQUIRED",
                "需要登录后访问",
                hint="请先在 /login 登录（或使用单独生成的 API bearer token）。",
            )
        return _principal(request)

    def _feedback_store_for() -> FeedbackStore:
        """懒构造反馈存储：与会话共用 conversation_db_path（同一 SQLite 文件）。"""

        existing = getattr(app.state, "feedback_store", None)
        if existing is not None:
            return existing
        current_service = getattr(app.state, "service", None)
        settings = getattr(current_service, "settings", None)
        if settings is None:
            auth = _auth_for(app)
            settings = getattr(auth, "settings", None) if auth is not None else None
        db_path = getattr(settings, "conversation_db_path", None) if settings else None
        if not db_path:
            raise CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "问答服务尚未初始化",
                hint="检查服务端启动日志与配置。",
            )
        created = FeedbackStore(db_path)
        app.state.feedback_store = created
        return created

    def _sse_frame(event: dict[str, Any]) -> str:
        import json as _json

        name = str(event.get("event") or "message")
        data = _json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        return f"event: {name}\ndata: {data}\n\n"

    def _stream_response(request: Request, request_id: str, event_gen, cancel_event):
        """统一 SSE 泵送：生产者线程 → asyncio 队列 → SSE 帧。

        客户端断连时设置 cancel_event，生产者在下一阶段/chunk 边界停止；
        生成器异常只记日志（服务生成器以 error 事件承载业务错误）。
        /ask/stream 与会话问答共用本帮助，确保断连/取消语义一致。
        """

        async def _generate():
            loop = asyncio.get_running_loop()
            bridge: asyncio.Queue = asyncio.Queue()

            def _pump() -> None:
                try:
                    for event in event_gen:
                        loop.call_soon_threadsafe(bridge.put_nowait, event)
                except BaseException:  # noqa: BLE001 - 服务生成器以事件承载错误
                    logger.warning("流式生产者异常退出 request_id=%s", request_id)
                finally:
                    try:
                        loop.call_soon_threadsafe(bridge.put_nowait, None)
                    except RuntimeError:
                        pass  # 事件循环已关闭（客户端先行离开）

            pump_thread = threading.Thread(
                target=_pump, name=f"sse-pump-{request_id[:8]}", daemon=True
            )
            pump_thread.start()
            try:
                while True:
                    if await request.is_disconnected():
                        cancel_event.set()
                        break
                    try:
                        item = await asyncio.wait_for(bridge.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        continue
                    if item is None:
                        break
                    yield _sse_frame(item)
            finally:
                cancel_event.set()

        return StreamingResponse(
            _generate(),
            media_type="text/event-stream",
            headers={
                "X-Request-ID": request_id,
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/ask", response_model=AskResponse)
    def ask(payload: AskRequest, request: Request):
        request_id = _request_id(request)
        current_service = _require_ask_ready(request)
        # 问答限流（管理员+IP 固定窗口）；与全局并发背压 SERVICE_BUSY
        # 是两层独立保护，超限返回 429 + Retry-After。
        rate_limited = _ask_rate_limit_response(request, detail="ask")
        if rate_limited is not None:
            return rate_limited
        # API 层零等待背压：满载立即 SERVICE_BUSY，不把请求堆进无界队列。
        result = current_service.ask(
            payload.question, request_id=request_id, slot_wait_seconds=0.0
        )
        return AskResponse(**result.to_dict())

    @app.post("/ask/stream")
    async def ask_stream(payload: AskRequest, request: Request):
        """流式问答（SSE）：模型/门/安全语义与 POST /ask 完全一致。

        协议：``meta`` / ``stage`` / ``token`` / ``final`` / ``error``
        事件（见 RAGService.ask_stream）。流开始前的拒绝（未登录 401、
        未配置 503、限流 429、参数校验 400、请求体过大）与 /ask 相同，
        仍返回普通 JSON 错误；流开始后的业务/模型错误以 SSE ``error``
        事件终结（结构与同步错误体相同）。客户端断连时取消事件被设置，
        生产者在下一 chunk/阶段边界停止。
        """

        request_id = _request_id(request)
        current_service = _require_ask_ready(request)
        rate_limited = _ask_rate_limit_response(request, detail="ask-stream")
        if rate_limited is not None:
            return rate_limited

        cancel_event = threading.Event()
        service_gen = current_service.ask_stream(
            payload.question,
            request_id=request_id,
            slot_wait_seconds=0.0,
            cancel_event=cancel_event,
        )
        return _stream_response(request, request_id, service_gen, cancel_event)

    # ---- 多轮会话（契约见 docs/CONVERSATION_API.md）-------------------
    # 与 /ask 同一准入（_require_ask_ready）与同一问答限流桶
    # （_ask_rate_limit_response, detail="conversation-ask"）；并发槽位/
    # 超时/背压由 ConversationService 内层 RAGService.ask_stream 共用外圈
    # 承担，不设侧门。owner 按认证主体隔离（见 _conversation_owner）。

    @app.get("/conversations", response_model=list[ConversationSummaryOut])
    def list_conversations(request: Request):
        _require_ask_ready(request)
        conversations = _conversation_service_for()
        return conversations.list_conversations(_conversation_owner(request))

    @app.post("/conversations", response_model=ConversationSummaryOut, status_code=201)
    def create_conversation(payload: CreateConversationRequest, request: Request):
        _require_ask_ready(request)
        conversations = _conversation_service_for()
        return conversations.create_conversation(
            _conversation_owner(request), payload.title
        )

    @app.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
    def get_conversation(conversation_id: str, request: Request):
        _require_ask_ready(request)
        conversations = _conversation_service_for()
        return conversations.get_conversation(
            _conversation_owner(request), conversation_id
        )

    @app.patch("/conversations/{conversation_id}", response_model=ConversationSummaryOut)
    def rename_conversation(
        conversation_id: str, payload: RenameConversationRequest, request: Request
    ):
        _require_ask_ready(request)
        conversations = _conversation_service_for()
        return conversations.rename_conversation(
            _conversation_owner(request), conversation_id, payload.title
        )

    @app.delete("/conversations/{conversation_id}")
    def delete_conversation(conversation_id: str, request: Request):
        request_id = _request_id(request)
        _require_ask_ready(request)
        conversations = _conversation_service_for()
        conversations.delete_conversation(_conversation_owner(request), conversation_id)
        return JSONResponse(
            content={"deleted": True, "id": conversation_id},
            headers={"X-Request-ID": request_id},
        )

    @app.post("/conversations/{conversation_id}/ask")
    async def conversation_ask(
        conversation_id: str, payload: ConversationAskRequest, request: Request
    ):
        """会话内 SSE 提问。

        流开始前拒绝仍为普通 JSON：未登录 401、启动错误原样、会话不存在
        404（CONVERSATION_NOT_FOUND）、问答限流 429（与 /ask 同桶）；
        进入流后沿用 /ask/stream 的 meta/stage/token/final/error 协议，
        meta/error 带 conversation_id，final 另带已持久化的
        user_message_id/assistant_message_id（见 ConversationService）。
        请求体 ``stream`` 字段按契约忽略，恒返回 SSE。
        """

        request_id = _request_id(request)
        _require_ask_ready(request)
        conversations = _conversation_service_for()
        owner = _conversation_owner(request)
        # 建流前存在性检查：404 JSON（不发出半截 SSE）。
        conversations.get_summary(owner, conversation_id)
        rate_limited = _ask_rate_limit_response(
            request, detail="conversation-ask"
        )
        if rate_limited is not None:
            return rate_limited

        cancel_event = threading.Event()
        conversation_gen = conversations.ask_stream(
            conversation_id,
            owner=owner,
            question=payload.question,
            request_id=request_id,
            slot_wait_seconds=0.0,
            cancel_event=cancel_event,
        )
        return _stream_response(request, request_id, conversation_gen, cancel_event)

    # ---- 知识资料库（登录用户只读，契约 §4） -------------------------
    @app.get("/knowledge/sources")
    def knowledge_sources(request: Request):
        """当前索引内笔记分组只读列表（admin/guest 均可）。"""

        current_service = _require_ask_ready(request)
        fingerprint = ""
        try:
            health = current_service.health_info()
            fingerprint = str(
                (health.get("index") or {}).get("notes_fingerprint", "") or ""
            )
        except Exception:  # noqa: BLE001 - 取不到指纹安全降级为空串
            fingerprint = ""
        payload = group_knowledge_sources(
            getattr(current_service, "split_docs", []) or [],
            notes_fingerprint=fingerprint,
        )
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "no-store", "X-Request-ID": _request_id(request)},
        )

    # ---- 用户反馈（登录用户，按 subject_id 隔离，契约 §3） -------------
    @app.post("/feedback")
    def submit_feedback(request: Request, payload: Any = Body(default=None)):
        _require_login(request)
        message_id, rating, reason, comment = validate_feedback_payload(payload)
        owner = _conversation_owner(request)
        store = _feedback_store_for()
        target = store.resolve_target(message_id, owner)
        if target is None:
            raise RoleApiError(
                "FEEDBACK_TARGET_NOT_FOUND",
                "反馈目标不存在、不是助手消息或不属于当前账号",
                http_status=404,
                details={"message_id": message_id},
                hint="请对当前会话中刚生成的助手回答进行反馈。",
            )
        item = store.upsert(
            owner=owner,
            message_id=target["message_id"],
            conversation_id=target["conversation_id"],
            outcome=target["outcome"],
            rating=rating,
            reason=reason,
            comment=comment,
            question_snapshot=target["question_snapshot"],
        )
        return JSONResponse(
            content={"ok": True, "item": item},
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.get("/feedback/mine")
    def my_feedback(request: Request):
        _require_login(request)
        items = _feedback_store_for().list_mine(_conversation_owner(request))
        return JSONResponse(
            content={"items": items},
            headers={"X-Request-ID": _request_id(request)},
        )

    # ---- 运行与治理（仅 admin，契约 §5） ------------------------------
    @app.get("/admin/feedback")
    def admin_feedback(request: Request, rating: str | None = None, limit: int = 100):
        _require_admin(request)
        rating_value = validate_admin_rating_filter(rating)
        if not (1 <= int(limit) <= 200):
            raise RoleApiError(
                "INVALID_FEEDBACK",
                "limit 须在 1~200 之间",
                http_status=400,
                details={"field": "limit"},
            )
        total, items = _feedback_store_for().list_admin(
            rating=rating_value, limit=int(limit)
        )
        return JSONResponse(
            content={"total": total, "items": items},
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.get("/admin/overview")
    def admin_overview(request: Request):
        _require_admin(request)
        current_service = _require_ask_ready(request)
        health = current_service.health_info()
        settings = getattr(current_service, "settings", None)
        disk_fingerprint = safe_notes_fingerprint(
            Path(getattr(settings, "notes_dir", ""))
        ) if settings is not None else ""
        index_fingerprint = str(
            (health.get("index") or {}).get("notes_fingerprint", "") or ""
        )
        registry = getattr(current_service, "metrics", None)
        metrics_payload = (
            registry.snapshot()
            if isinstance(registry, MetricsRegistry)
            else MetricsRegistry().snapshot()
        )
        return JSONResponse(
            content={
                "health": health,
                "disk_notes_fingerprint": disk_fingerprint,
                "index_dirty": bool(disk_fingerprint)
                and disk_fingerprint != index_fingerprint,
                "metrics": metrics_payload,
                "limits": {
                    "ask_rate_limit": int(
                        getattr(settings, "ask_rate_limit", 300) or 300
                    ),
                    "ask_rate_window_seconds": int(
                        getattr(settings, "ask_rate_window_seconds", 60) or 60
                    ),
                    "guest_ask_rate_limit": int(
                        getattr(settings, "guest_ask_rate_limit", 20) or 20
                    ),
                    "guest_ask_rate_window_seconds": int(
                        getattr(settings, "guest_ask_rate_window_seconds", 60) or 60
                    ),
                    "guest_access_enabled": bool(
                        getattr(settings, "guest_access_enabled", False)
                    ),
                },
            },
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.post("/admin/notes")
    async def admin_create_note(
        request: Request, payload: Any = Body(default=None)
    ):
        _require_admin(request)
        data = payload if isinstance(payload, dict) else {}
        filename = validate_note_filename(data.get("filename"))
        content = validate_note_content(data.get("content"))
        overwrite_raw = data.get("overwrite", False)
        sync_raw = data.get("sync_now", False)
        if not isinstance(overwrite_raw, bool) or not isinstance(sync_raw, bool):
            raise RoleApiError(
                "INVALID_PARAMETER",
                "overwrite 与 sync_now 必须是布尔值",
                http_status=400,
                details={"field": "overwrite/sync_now"},
            )
        # notes_dir 解析：优先当前服务设置，其次认证服务设置（服务未就绪
        # 且不要求 sync_now 时仍可只写文件；sync_now 时下方先查就绪）。
        current_service = getattr(app.state, "service", None)
        settings = getattr(current_service, "settings", None)
        if settings is None:
            auth = _auth_for(app)
            settings = getattr(auth, "settings", None) if auth is not None else None
        if settings is None or not getattr(settings, "notes_dir", None):
            raise CompassError(
                "DEPENDENCY_UNAVAILABLE",
                "问答服务尚未初始化",
                hint="检查服务端启动日志与配置。",
            )
        notes_dir = Path(settings.notes_dir)
        # 同步刷新前先确认就绪（契约 §5）：未就绪返回 503，不把文件半截写坏。
        service_for_refresh = None
        if sync_raw:
            service_for_refresh = _require_ask_ready(request)
        resolve_note_target(notes_dir, filename)
        action, nbytes, _target = write_note_atomically(
            notes_dir, filename, content, overwrite=bool(overwrite_raw)
        )
        refresh_payload = None
        if sync_raw:
            started = time.perf_counter()
            info = await run_in_threadpool(service_for_refresh.refresh_index)
            refresh_payload = flatten_refresh(
                info, (time.perf_counter() - started) * 1000.0
            )
        return JSONResponse(
            content={
                "filename": filename,
                "bytes": nbytes,
                "action": action,
                "sync_now": bool(sync_raw),
                "refresh": refresh_payload,
            },
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.post("/admin/index/refresh")
    async def admin_refresh_index(
        request: Request, payload: Any = Body(default=None)
    ):
        _require_admin(request)
        current_service = _require_ask_ready(request)
        started = time.perf_counter()
        info = await run_in_threadpool(current_service.refresh_index)
        return JSONResponse(
            content=flatten_refresh(info, (time.perf_counter() - started) * 1000.0),
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.get("/admin/sessions")
    def admin_sessions(request: Request):
        _require_admin(request)
        auth = _auth_for(app)
        items = auth.sessions.list_sessions() if auth is not None else []
        principal = _principal(request)
        current_id = str(principal.get("session_id") or "") if principal else ""
        for item in items:
            item["current"] = bool(
                current_id and str(item.get("session_id") or "") == current_id
            )
        return JSONResponse(
            content={"items": items},
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.delete("/admin/sessions/{session_id}")
    def admin_revoke_session(session_id: str, request: Request):
        _require_admin(request)
        auth = _auth_for(app)
        revoked = auth.sessions.revoke_by_id(session_id) if auth is not None else False
        return JSONResponse(
            content={"session_id": session_id, "revoked": bool(revoked)},
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.post("/admin/subjects/revoke")
    def admin_revoke_subject(
        request: Request, payload: Any = Body(default=None)
    ):
        _require_admin(request)
        subject_id = validate_revoke_subject_payload(payload)
        principal = _principal(request)
        current_subject = principal_subject(principal) if principal else ""
        if not current_subject:
            auth = _auth_for(app)
            current_subject = (
                str(auth.username)
                if auth is not None and _auth_enforced(app, request)
                else "local"
            )
        if subject_id == current_subject:
            raise RoleApiError(
                "CANNOT_REVOKE_SELF",
                "不能吊销当前账号自身的全部会话",
                http_status=400,
                details={"subject_id": subject_id},
                hint="吊销其他访客请传其 subject_id；退出登录请用 POST /logout。",
            )
        auth = _auth_for(app)
        count = auth.sessions.revoke_subject(subject_id) if auth is not None else 0
        return JSONResponse(
            content={"subject_id": subject_id, "revoked_count": int(count)},
            headers={"X-Request-ID": _request_id(request)},
        )

    @app.get("/admin/audit")
    def admin_audit(request: Request, limit: int = 50):
        _require_admin(request)
        auth = _auth_for(app)
        items = auth.recent_audit(limit) if auth is not None else []
        return JSONResponse(
            content={"items": items},
            headers={"X-Request-ID": _request_id(request)},
        )

    return app


app = create_app()
