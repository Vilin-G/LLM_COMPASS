"""单管理员认证、会话、限流与安全审计（第五阶段 B）。

设计边界（与 owner 约定一致：个人/演示用，单管理员、全权限，不做注册、
多租户与 RBAC）：

- 管理员用户名可配置；密码只以 PBKDF2-HMAC-SHA256 高迭代哈希（每密码
  独立随机 salt）存在于环境/secret 文件中，明文不落盘、不进日志；
  本机生成命令见 ``scripts/hash_admin_password.py``。
- 会话 cookie 是随机不透明 token，服务端只存其 SHA-256 与到期信息；
  支持 idle/absolute 双 TTL、登录轮换、logout 服务端撤销。默认纯内存，
  可选 JSON 原子落盘（``ADMIN_SESSION_STORE_PATH``）；单实例部署，
  多 worker/多副本不共享（Dockerfile 固定单 worker）。
- API 客户端可用单独生成的随机 bearer token（同样只存哈希），密码
  永远不被接受为 API token。
- 登录失败按“账号+IP”与“IP”双维固定窗口限流，问答按“管理员+IP”
  限流；计数为进程内状态，重启清零（单实例边界，见 SECURITY.md）。
- 审计只记时间/事件/结果/subject 非可逆指纹/必要 IP，不记问题正文、
  密码、令牌或答案；审计落盘失败时降级为仅日志告警，不阻断服务。
"""

from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import secrets
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Callable, Mapping

from .errors import CompassError

logger = logging.getLogger("llm_compass.security")
audit_logger = logging.getLogger("llm_compass.security.audit")

SESSION_COOKIE_NAME = "llm_compass_session"
DEFAULT_PBKDF2_ITERATIONS = 600_000
_PBKDF2_SCHEME = "pbkdf2-sha256"
_MIN_ITERATIONS = 1_000
_MAX_ITERATIONS = 5_000_000
_SALT_BYTES = 16
_DK_BYTES = 32
MAX_TRACKED_SESSIONS = 256
MAX_TRACKED_LIMITER_KEYS = 10_000
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}


def _b64encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def hash_password(password: str, *, iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    """生成 PBKDF2-HMAC-SHA256 密码哈希（独立随机 salt），供本机初始化使用。"""

    if not password:
        raise ValueError("password 不能为空")
    if not (_MIN_ITERATIONS <= iterations <= _MAX_ITERATIONS):
        raise ValueError(f"iterations 必须在 [{_MIN_ITERATIONS}, {_MAX_ITERATIONS}]")
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=_DK_BYTES
    )
    return f"{_PBKDF2_SCHEME}${iterations}${_b64encode(salt)}${_b64encode(derived)}"


def parse_password_hash(stored: str) -> tuple[int, bytes, bytes] | None:
    """解析 ``pbkdf2-sha256$iterations$salt_b64$hash_b64``；格式不合法返回 None。"""

    parts = str(stored or "").strip().split("$")
    if len(parts) != 4 or parts[0] != _PBKDF2_SCHEME:
        return None
    try:
        iterations = int(parts[1])
        salt = _b64decode(parts[2])
        derived = _b64decode(parts[3])
    except (ValueError, Exception):  # noqa: BLE001 - 畸形哈希只表示不可用，不外泄细节
        return None
    if not (_MIN_ITERATIONS <= iterations <= _MAX_ITERATIONS):
        return None
    if len(salt) < 8 or len(derived) < 16:
        return None
    return iterations, salt, derived


def verify_password_hash(password: str, stored: str) -> bool:
    parsed = parse_password_hash(stored)
    if parsed is None:
        return False
    iterations, salt, expected = parsed
    candidate = hashlib.pbkdf2_hmac(
        "sha256", str(password or "").encode("utf-8"), salt, iterations, dklen=len(expected)
    )
    return hmac.compare_digest(candidate, expected)


def hash_api_token(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def generate_api_token() -> str:
    """生成随机 API bearer token（明文只应出现一次：本机生成时输出给 owner）。"""

    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def is_loopback_host(host: Any) -> bool:
    """判断绑定/服务端主机是否为 loopback（含 TestClient 合成主机 testserver）。"""

    value = str(host or "").strip().lower().strip("[]")
    if not value:
        return True
    if value in _LOOPBACK_HOSTS or value.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.is_loopback


def _uvicorn_cli_bind_host(argv: list[str] | None = None) -> str:
    """从 uvicorn CLI 参数中解析 ``--host``（文档化的启动路径均为 CLI）。

    uvicorn 的 ASGI scope ``server`` 是连接的本地套接字地址：绑定
    ``0.0.0.0`` 时经 loopback 访问该值会是 ``127.0.0.1``，单靠它无法
    识别通配绑定。CLI 的 ``--host`` 出现在 ``sys.argv`` 中，可据此在
    auto 模式下识别非 loopback 绑定（程序化 ``uvicorn.run(host=...)``
    启动不在此列，那种情形须用 ``LLM_COMPASS_BIND_HOST`` 显式声明）。
    """

    args = list(sys.argv[1:] if argv is None else argv)
    host = ""
    for index, arg in enumerate(args):
        if arg == "--host" and index + 1 < len(args):
            host = args[index + 1]
        elif arg.startswith("--host="):
            host = arg.split("=", 1)[1]
    return host.strip().strip("[]")


@dataclass
class _SessionRecord:
    username: str
    created_at: float
    last_seen_at: float
    absolute_expires_at: float
    idle_expires_at: float
    # 双角色（契约 §0/§1）：均带默认值保持向后兼容；旧 JSON 无这些键时
    # role 默认 admin、subject_id 回填 username、session_id 由 digest 推导。
    role: str = "admin"
    subject_id: str = ""
    session_id: str = ""
    # 该会话自身的 idle 时长（访客可与管理员不同）；0 表示用 store 默认。
    idle_seconds: int = 0

    def __post_init__(self) -> None:
        if not self.subject_id:
            self.subject_id = self.username
        if not self.role:
            self.role = "admin"


class SessionStore:
    """服务端会话存储：内存为主，可选 JSON 原子持久化（单实例）。"""

    def __init__(
        self,
        *,
        idle_seconds: int,
        absolute_seconds: int,
        clock: Callable[[], float] = time.time,
        path: str = "",
        max_sessions: int = MAX_TRACKED_SESSIONS,
    ) -> None:
        self._idle = int(idle_seconds)
        self._absolute = int(absolute_seconds)
        self._clock = clock
        self._path = Path(path) if path else None
        self._max = max(1, int(max_sessions))
        self._lock = threading.Lock()
        self._sessions: dict[str, _SessionRecord] = {}
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        assert self._path is not None
        try:
            raw = self._path.read_text(encoding="utf-8")
            payload = json.loads(raw)
            entries = payload.get("sessions") if isinstance(payload, dict) else None
            if not isinstance(entries, dict):
                raise ValueError("bad session store shape")
            now = self._clock()
            for digest, item in entries.items():
                if not isinstance(item, dict):
                    continue
                try:
                    record_idle = int(item.get("idle_seconds") or 0)
                except (TypeError, ValueError):
                    record_idle = 0
                record = _SessionRecord(
                    username=str(item.get("username", "")),
                    created_at=float(item.get("created_at", now)),
                    last_seen_at=float(item.get("last_seen_at", now)),
                    absolute_expires_at=float(item.get("absolute_expires_at", 0)),
                    idle_expires_at=float(item.get("idle_expires_at", 0)),
                    role=str(item.get("role") or "admin"),
                    subject_id=str(item.get("subject_id") or item.get("username", "")),
                    session_id=str(digest)[:16],
                    idle_seconds=record_idle,
                )
                if record.username and record.absolute_expires_at > now and record.idle_expires_at > now:
                    self._sessions[str(digest)] = record
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001 - 损坏的会话文件降级为空会话表（fail-closed：全部需重新登录）
            logger.warning("会话存储加载失败，已退化为内存空会话表：type=%s", type(exc).__name__)
            self._sessions = {}

    def _save_locked(self) -> None:
        if self._path is None:
            return
        payload = {
            "version": 1,
            "sessions": {
                digest: {
                    "username": record.username,
                    "created_at": record.created_at,
                    "last_seen_at": record.last_seen_at,
                    "absolute_expires_at": record.absolute_expires_at,
                    "idle_expires_at": record.idle_expires_at,
                    "role": record.role or "admin",
                    "subject_id": record.subject_id or record.username,
                    "idle_seconds": int(record.idle_seconds or 0),
                }
                for digest, record in self._sessions.items()
            },
        }
        tmp_path = self._path.with_name(f"{self._path.name}.tmp.{os.getpid()}")
        try:
            tmp_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, self._path)
        except OSError as exc:
            logger.warning("会话存储落盘失败，已降级为内存模式：type=%s", type(exc).__name__)
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def create(
        self,
        username: str,
        *,
        role: str = "admin",
        subject_id: str | None = None,
        idle_seconds: int | None = None,
        absolute_seconds: int | None = None,
    ) -> str:
        """创建会话并返回原始 token（旧调用 ``create(username)`` 兼容）。"""

        token = secrets.token_urlsafe(32)
        digest = token_digest(token)
        now = self._clock()
        idle_value = self._idle if idle_seconds is None else int(idle_seconds)
        absolute_value = (
            self._absolute if absolute_seconds is None else int(absolute_seconds)
        )
        record = _SessionRecord(
            username=username,
            created_at=now,
            last_seen_at=now,
            absolute_expires_at=now + absolute_value,
            idle_expires_at=now + min(idle_value, absolute_value),
            role=str(role or "admin"),
            subject_id=str(subject_id or username),
            session_id=digest[:16],
            idle_seconds=idle_value,
        )
        with self._lock:
            # 先清过期，再按最久未活跃淘汰，保证有界。
            expired = [
                key
                for key, item in self._sessions.items()
                if item.absolute_expires_at <= now or item.idle_expires_at <= now
            ]
            for key in expired:
                del self._sessions[key]
            while len(self._sessions) >= self._max:
                oldest = min(self._sessions, key=lambda k: self._sessions[k].last_seen_at)
                del self._sessions[oldest]
            self._sessions[digest] = record
            self._save_locked()
        return token

    def validate(self, token: str) -> _SessionRecord | None:
        if not token:
            return None
        digest = token_digest(token)
        now = self._clock()
        with self._lock:
            record = self._sessions.get(digest)
            if record is None:
                return None
            if record.absolute_expires_at <= now or record.idle_expires_at <= now:
                del self._sessions[digest]
                self._save_locked()
                return None
            # 滑动 idle（用该会话自身时长，访客可不同），但永远不超过 absolute。
            if not record.session_id:
                record.session_id = digest[:16]
            if not record.subject_id:
                record.subject_id = record.username
            record.last_seen_at = now
            idle_value = int(record.idle_seconds or self._idle)
            record.idle_expires_at = min(
                now + idle_value, record.absolute_expires_at
            )
            self._save_locked()
            return record

    def revoke(self, token: str) -> bool:
        if not token:
            return False
        digest = token_digest(token)
        with self._lock:
            existed = self._sessions.pop(digest, None) is not None
            if existed:
                self._save_locked()
            return existed

    def list_sessions(self) -> list[dict[str, Any]]:
        """列出未过期会话元数据（绝不返回 token 或完整 digest）。

        按 ``last_seen_at`` 倒序；每项仅含契约字段。
        """

        now = self._clock()
        with self._lock:
            items: list[dict[str, Any]] = []
            for digest, record in self._sessions.items():
                if record.absolute_expires_at <= now or record.idle_expires_at <= now:
                    continue
                items.append(
                    {
                        "session_id": str(record.session_id or digest[:16]),
                        "username": record.username,
                        "subject_id": str(record.subject_id or record.username),
                        "role": str(record.role or "admin"),
                        "created_at": float(record.created_at),
                        "last_seen_at": float(record.last_seen_at),
                        "idle_expires_at": float(record.idle_expires_at),
                        "absolute_expires_at": float(record.absolute_expires_at),
                    }
                )
        items.sort(key=lambda item: item["last_seen_at"], reverse=True)
        return items

    def revoke_by_id(self, session_id: str) -> bool:
        """按 ``digest[:16] == session_id`` 定位并删除（绝不经 revoke 再哈希）。"""

        if not session_id:
            return False
        target = str(session_id)
        with self._lock:
            matched = [
                key
                for key, record in self._sessions.items()
                if key == target
                or key[:16] == target
                or str(record.session_id or "") == target
            ]
            for key in matched:
                del self._sessions[key]
            if matched:
                self._save_locked()
            return bool(matched)

    def revoke_subject(self, subject_id: str) -> int:
        """吊销某主体（subject_id）的全部会话，返回数量。"""

        if not subject_id:
            return 0
        target = str(subject_id)
        with self._lock:
            matched = [
                key
                for key, record in self._sessions.items()
                if str(record.subject_id or record.username) == target
            ]
            for key in matched:
                del self._sessions[key]
            if matched:
                self._save_locked()
            return len(matched)


class FixedWindowLimiter:
    """进程内固定窗口限流（有界键数；重启清零；时钟可注入便于测试）。"""

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        *,
        max_keys: int = MAX_TRACKED_LIMITER_KEYS,
    ) -> None:
        self._clock = clock
        self._max_keys = max(1, int(max_keys))
        self._lock = threading.Lock()
        self._entries: dict[str, list[float]] = {}  # key -> [window_start, count]

    def _prune_locked(self, now: float, window: float) -> None:
        if len(self._entries) <= self._max_keys:
            return
        expired = [k for k, (start, _c) in self._entries.items() if now >= start + window]
        for key in expired:
            del self._entries[key]
        while len(self._entries) > self._max_keys:
            oldest = min(self._entries, key=lambda k: self._entries[k][0])
            del self._entries[oldest]

    def check(self, key: str, limit: int, window_seconds: float) -> tuple[bool, int]:
        """只读检查：返回 (是否允许, 不允许时的 Retry-After 秒数)。"""

        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or now >= entry[0] + window_seconds:
                return True, 0
            if entry[1] < limit:
                return True, 0
            retry_after = max(1, math.ceil(entry[0] + window_seconds - now))
            return False, retry_after

    def record(self, key: str, window_seconds: float) -> None:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or now >= entry[0] + window_seconds:
                self._entries[key] = [now, 1.0]
            else:
                entry[1] += 1
            self._prune_locked(now, window_seconds)

    def try_acquire(self, key: str, limit: int, window_seconds: float) -> tuple[bool, int]:
        allowed, retry_after = self.check(key, limit, window_seconds)
        if allowed:
            self.record(key, window_seconds)
        return allowed, retry_after

    def clear(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)


def subject_fingerprint(username: str | None) -> str | None:
    if not username:
        return None
    return hashlib.sha256(str(username).encode("utf-8")).hexdigest()[:12]


class AuthService:
    """单管理员认证服务：登录校验、会话、bearer、限流与审计的组合根。"""

    def __init__(self, settings: Any, *, clock: Callable[[], float] = time.time) -> None:
        self.settings = settings
        self._clock = clock
        idle = int(getattr(settings, "session_idle_seconds", 1800))
        absolute = int(getattr(settings, "session_absolute_seconds", 43200))
        if absolute < idle:
            raise CompassError(
                "CONFIG_INVALID",
                "session_absolute_seconds 不能小于 session_idle_seconds",
                details={"field": "ADMIN_SESSION_ABSOLUTE_SECONDS"},
                hint="请把绝对会话时长设置为不小于 idle 时长。",
            )
        self.sessions = SessionStore(
            idle_seconds=idle,
            absolute_seconds=absolute,
            clock=clock,
            path=str(getattr(settings, "session_store_path", "") or ""),
        )
        self.login_limiter = FixedWindowLimiter(clock)
        self.ask_limiter = FixedWindowLimiter(clock)
        self._audit_path = str(getattr(settings, "audit_log_path", "") or "")
        self._audit_lock = threading.Lock()
        self._audit_degraded_warned = False
        # 内存审计环（契约 §1）：与落盘共用同一脱敏 record；必须在
        # audit() 的无路径早退之前 append，否则默认无路径时管理端
        # 审计列表永远为空。单实例进程内状态，重启清零（见 SECURITY.md）。
        self._audit_ring: collections.deque[dict[str, Any]] = collections.deque(
            maxlen=200
        )
        self._audit_ring_lock = threading.Lock()

    # -- 配置状态 ---------------------------------------------------------
    @property
    def username(self) -> str:
        return str(getattr(self.settings, "admin_username", "") or "admin")

    @property
    def password_configured(self) -> bool:
        return parse_password_hash(str(getattr(self.settings, "admin_password_hash", "") or "")) is not None

    @property
    def api_token_configured(self) -> bool:
        return bool(str(getattr(self.settings, "admin_api_token_hash", "") or "").strip())

    @property
    def configured(self) -> bool:
        return self.password_configured or self.api_token_configured

    def is_enforced(self, bind_host_hint: Any = None) -> bool:
        """是否强制认证。模式解析：

        1. ``AUTH_REQUIRED`` 显式设置时覆盖一切（1/true→强制，0/false→关闭）；
        2. ``SECURITY_MODE=required/disabled`` 直接生效；
        3. ``auto``：已配置管理员凭据 → 强制；或绑定主机非 loopback →
           强制（未配置则由调用方 fail-closed）。绑定主机的判定来源：
           调用方传入的 hint（如 scope server 为本次连接本地地址）、
           ``LLM_COMPASS_BIND_HOST`` 等环境声明、uvicorn CLI 的
           ``--host`` 参数（识别 ``0.0.0.0`` 类通配绑定经 loopback
           访问的情形）；Docker 镜像默认
           ``SECURITY_MODE=required``（且 ``LLM_COMPASS_IN_DOCKER=1``），
           本机 loopback 开发（auto 且未配置）→ 关闭，保证 CLI/测试/fake
           压测不因无条件认证而全坏。
        """

        override = getattr(self.settings, "auth_required", None)
        if override is not None:
            return bool(override)
        mode = str(getattr(self.settings, "security_mode", "auto") or "auto").lower()
        if mode == "required":
            return True
        if mode == "disabled":
            return False
        if self.configured:
            return True
        hint: Any = bind_host_hint
        if isinstance(hint, (tuple, list)):
            hint = hint[0] if hint else None
        if hint and not is_loopback_host(hint):
            return True
        env_bind = str(getattr(self.settings, "bind_host", "") or "")
        if env_bind and not is_loopback_host(env_bind):
            return True
        cli_bind = _uvicorn_cli_bind_host()
        if cli_bind and not is_loopback_host(cli_bind):
            return True
        if os.getenv("LLM_COMPASS_IN_DOCKER", "") == "1":
            return True
        return False

    # -- 凭据校验 ---------------------------------------------------------
    def verify_login(self, username: str, password: str) -> bool:
        """校验登录；未知用户名也跑等成本 PBKDF2，避免明显计时枚举。"""

        stored = str(getattr(self.settings, "admin_password_hash", "") or "")
        user_ok = hmac.compare_digest(
            str(username or "").encode("utf-8"), self.username.encode("utf-8")
        )
        if user_ok and self.password_configured:
            return verify_password_hash(str(password or ""), stored)
        parsed = parse_password_hash(stored)
        iterations = parsed[0] if parsed else DEFAULT_PBKDF2_ITERATIONS
        dummy = hashlib.pbkdf2_hmac(
            "sha256",
            str(password or "").encode("utf-8"),
            b"\x00" * _SALT_BYTES,
            iterations,
            dklen=_DK_BYTES,
        )
        hmac.compare_digest(dummy, b"\x00" * _DK_BYTES)
        return False

    def verify_api_token(self, token: str) -> bool:
        stored = str(getattr(self.settings, "admin_api_token_hash", "") or "").strip().lower()
        if not stored or not token:
            return False
        return hmac.compare_digest(hash_api_token(token), stored)

    # -- 请求侧解析 -------------------------------------------------------
    def client_ip(self, headers: Mapping[str, str], client_host: str | None) -> str:
        if bool(getattr(self.settings, "trusted_proxy_headers", False)):
            forwarded = str(headers.get("x-forwarded-for", "") or "")
            first = forwarded.split(",")[0].strip() if forwarded else ""
            if first:
                try:
                    ipaddress.ip_address(first.strip("[]"))
                    return first
                except ValueError:
                    pass
        return str(client_host or "unknown")

    def cookie_token_from_headers(self, headers: Mapping[str, str]) -> str:
        raw = str(headers.get("cookie", "") or "")
        if not raw:
            return ""
        try:
            parsed = SimpleCookie()
            parsed.load(raw)
            morsel = parsed.get(SESSION_COOKIE_NAME)
            return morsel.value if morsel is not None else ""
        except Exception:  # noqa: BLE001 - 畸形 Cookie 视为未登录
            return ""

    def bearer_token_from_headers(self, headers: Mapping[str, str]) -> str:
        value = str(headers.get("authorization", "") or "")
        parts = value.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
        return ""

    def authenticate(self, headers: Mapping[str, str]) -> dict[str, Any] | None:
        """按 bearer（优先）或会话 Cookie 认证；返回 principal 或 None。

        principal 至少含 ``username``/``via``/``subject_id``/``role``；
        Cookie 会话另带 ``session_id``（digest 前 16 位）供管理端标记
        当前会话，Bearer 固定 ``session_id=""``、role=admin（向后兼容）。
        """

        bearer = self.bearer_token_from_headers(headers)
        if bearer:
            if self.verify_api_token(bearer):
                return {
                    "username": self.username,
                    "via": "bearer",
                    "subject_id": self.username,
                    "role": "admin",
                    "session_id": "",
                }
            return None
        cookie_token = self.cookie_token_from_headers(headers)
        if cookie_token:
            record = self.sessions.validate(cookie_token)
            if record is not None:
                return {
                    "username": record.username,
                    "via": "cookie",
                    "subject_id": str(record.subject_id or record.username),
                    "role": str(record.role or "admin"),
                    "session_id": str(
                        record.session_id or token_digest(cookie_token)[:16]
                    ),
                }
        return None

    def cookie_secure(self, *, scheme: str, headers: Mapping[str, str]) -> bool:
        setting = getattr(self.settings, "auth_cookie_secure", None)
        if setting is not None:
            return bool(setting)
        if str(scheme or "").lower() == "https":
            return True
        if bool(getattr(self.settings, "trusted_proxy_headers", False)):
            proto = str(headers.get("x-forwarded-proto", "") or "").split(",")[0].strip().lower()
            return proto == "https"
        return False

    # -- 登录限流 ---------------------------------------------------------
    def _login_account_key(self, username: str, ip: str) -> str:
        return f"login-acct:{str(username or '').casefold()}|{ip}"

    def _login_ip_key(self, ip: str) -> str:
        return f"login-ip:{ip}"

    def login_retry_after(self, username: str, ip: str) -> int:
        """返回 0 表示可尝试登录，否则为 Retry-After 秒数（双维任一锁定即锁定）。"""

        window = float(getattr(self.settings, "login_window_seconds", 300))
        account_limit = int(getattr(self.settings, "login_max_failures", 5))
        ip_limit = int(getattr(self.settings, "login_ip_max_attempts", 30))
        ok_acct, retry_acct = self.login_limiter.check(
            self._login_account_key(username, ip), account_limit, window
        )
        if not ok_acct:
            return retry_acct
        ok_ip, retry_ip = self.login_limiter.check(
            self._login_ip_key(ip), ip_limit, window
        )
        if not ok_ip:
            return retry_ip
        return 0

    def record_login_failure(self, username: str, ip: str) -> None:
        window = float(getattr(self.settings, "login_window_seconds", 300))
        self.login_limiter.record(self._login_account_key(username, ip), window)
        self.login_limiter.record(self._login_ip_key(ip), window)

    def clear_login_failures(self, username: str, ip: str) -> None:
        self.login_limiter.clear(self._login_account_key(username, ip))
        self.login_limiter.clear(self._login_ip_key(ip))

    def create_guest_session(self) -> tuple[str, str]:
        """创建访客会话，返回 (原始 token, subject_id)。

        ``subject_id = "guest-" + secrets.token_hex(4)``，每访客独立；
        会话行 username 固定 ``"guest"``、role=guest，TTL 用访客配置。
        """

        subject_id = "guest-" + secrets.token_hex(4)
        token = self.sessions.create(
            "guest",
            role="guest",
            subject_id=subject_id,
            idle_seconds=int(
                getattr(self.settings, "guest_session_idle_seconds", 1800)
            ),
            absolute_seconds=int(
                getattr(self.settings, "guest_session_seconds", 7200)
            ),
        )
        return token, subject_id

    def ask_try_acquire(
        self, subject: str, ip: str, *, role: str = "admin"
    ) -> tuple[bool, int]:
        """问答限流：guest 按 subject 独立桶+访客配额；admin 保持原桶不变。"""

        if str(role or "admin") == "guest":
            limit = int(getattr(self.settings, "guest_ask_rate_limit", 20))
            window = float(
                getattr(self.settings, "guest_ask_rate_window_seconds", 60)
            )
            return self.ask_limiter.try_acquire(f"ask-guest:{subject}", limit, window)
        limit = int(getattr(self.settings, "ask_rate_limit", 300))
        window = float(getattr(self.settings, "ask_rate_window_seconds", 60))
        return self.ask_limiter.try_acquire(f"ask:{subject}|{ip}", limit, window)

    # -- 审计 -------------------------------------------------------------
    def audit(
        self,
        event: str,
        *,
        result: str,
        subject: str | None = None,
        ip: str | None = None,
        request_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        """写一条脱敏审计记录；永不包含密码/token/问题正文。落盘失败降级为日志。"""

        record: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "result": result,
            "request_id": request_id,
            "subject_fp": subject_fingerprint(subject),
            "ip": ip,
        }
        if detail:
            record["detail"] = detail
        line = json.dumps(record, ensure_ascii=False)
        audit_logger.info("audit %s", line)
        # 先进内存环再考虑落盘：无 audit_log_path 时管理端也要能看到最近事件。
        with self._audit_ring_lock:
            self._audit_ring.append(dict(record))
        if not self._audit_path:
            return
        try:
            with self._audit_lock:
                path = Path(self._audit_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
        except OSError as exc:
            if not self._audit_degraded_warned:
                self._audit_degraded_warned = True
                logger.warning(
                    "审计落盘失败，已降级为仅日志（error_type=%s）；鉴权链路不因审计落盘中断",
                    type(exc).__name__,
                )

    def recent_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        """最近审计（内存环，最新在前）；limit 夹在 1..200。"""

        try:
            bounded = int(limit)
        except (TypeError, ValueError):
            bounded = 50
        bounded = max(1, min(bounded, 200))
        with self._audit_ring_lock:
            snapshot = list(reversed(self._audit_ring))
        return [dict(item) for item in snapshot[:bounded]]


__all__ = [
    "AuthService",
    "DEFAULT_PBKDF2_ITERATIONS",
    "FixedWindowLimiter",
    "MAX_TRACKED_LIMITER_KEYS",
    "MAX_TRACKED_SESSIONS",
    "SESSION_COOKIE_NAME",
    "SessionStore",
    "generate_api_token",
    "hash_api_token",
    "hash_password",
    "is_loopback_host",
    "parse_password_hash",
    "subject_fingerprint",
    "token_digest",
    "verify_password_hash",
]
