"""双角色（admin/guest）纯校验与错误类型（契约 §0/§1/§3）。

本模块只放无状态的角色/请求校验函数，避免把 ``api.py`` 撑大；
``errors.py`` 不在可改白名单内且会对未知 code 强制改写为
``INTERNAL_ERROR``，故此处定义轻量子类在构造后覆盖 ``code``，
使既有 ``CompassError`` handler 输出契约规定的错误码与 HTTP 状态。
"""

from __future__ import annotations

from typing import Any

from .errors import CompassError

ROLE_ADMIN = "admin"
ROLE_GUEST = "guest"
ROLES = frozenset({ROLE_ADMIN, ROLE_GUEST})

# 访客进入限流（契约 §1）：按键 ``guest-join:{ip}``。
GUEST_JOIN_LIMIT = 20
GUEST_JOIN_WINDOW_SECONDS = 300

FEEDBACK_REASONS = frozenset(
    {"off_topic", "wrong_refusal", "wrong_citation", "incomplete", "other"}
)
FEEDBACK_RATINGS = frozenset({"up", "down"})
MAX_FEEDBACK_COMMENT_CHARS = 500
MAX_FEEDBACK_MESSAGE_ID_CHARS = 64
MAX_SUBJECT_ID_CHARS = 64


class RoleApiError(CompassError):
    """契约业务错误：保留自定义 ``code`` 与指定 HTTP 状态。

    先以白名单内的 ``INVALID_PARAMETER``/``INTERNAL_ERROR`` 构造走完
    基类初始化，再覆盖 ``self.code``，这样 ``to_dict()`` 输出的正是
    传入 code（``FORBIDDEN``/``NOTE_EXISTS``/``INVALID_FEEDBACK`` 等）。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(
            "INVALID_PARAMETER" if http_status == 400 else "INTERNAL_ERROR",
            message,
            details=details,
            hint=hint,
            http_status=http_status,
            retryable=retryable,
        )
        self.code = code


def forbidden_error(message: str = "当前角色无权访问该接口") -> RoleApiError:
    return RoleApiError(
        "FORBIDDEN",
        message,
        http_status=403,
        hint="管理端接口仅管理员可用；访客请使用书房问答或知识资料库。",
    )


def principal_role(principal: dict[str, Any] | None, *, enforced: bool) -> str:
    """当前请求角色：已登录看 principal；本机免登录（未强制）视为 admin。

    与契约 §1 一致：``auth.is_enforced(...) == False`` 且无 principal 时
    返回 ``"admin"`` 以兼容本机免登录开发与既有测试；强制模式下无
    principal 时返回空串（调用方必须先走 401，绝不凭此放行管理端）。
    """

    if principal is not None:
        role = str(principal.get("role") or ROLE_ADMIN)
        return role if role in ROLES else ROLE_ADMIN
    if not enforced:
        return ROLE_ADMIN
    return ""


def principal_subject(principal: dict[str, Any] | None) -> str:
    """主体键：优先 ``subject_id``，回退 ``username``（契约 §1）。"""

    if principal is None:
        return ""
    subject = principal.get("subject_id") or principal.get("username") or ""
    return str(subject)


def _invalid_feedback(message: str, *, field: str) -> RoleApiError:
    return RoleApiError(
        "INVALID_FEEDBACK",
        message,
        http_status=400,
        details={"field": field},
        hint="请按契约提交 {message_id, rating, reason?, comment?}。",
    )


def validate_feedback_payload(
    payload: Any,
) -> tuple[str, str, str | None, str | None]:
    """校验 ``POST /feedback`` 请求体（契约 §3），返回归一化四元组。

    非dict视为 ``{}``；rating=up 时 reason 一律归一为 None（忽略客户端
    传入值）；rating=down 时 reason 缺省/None 归一为 ``"other"``；
    comment strip 后空归一为 None，超 500 字 400。
    """

    data = payload if isinstance(payload, dict) else {}

    message_id_raw = data.get("message_id")
    if not isinstance(message_id_raw, str) or not message_id_raw.strip():
        raise _invalid_feedback("message_id 必填且为非空字符串", field="message_id")
    if len(message_id_raw) > MAX_FEEDBACK_MESSAGE_ID_CHARS:
        raise _invalid_feedback(
            f"message_id 超过最大长度 {MAX_FEEDBACK_MESSAGE_ID_CHARS} 字符",
            field="message_id",
        )
    message_id = message_id_raw.strip()

    rating_raw = data.get("rating")
    if rating_raw not in FEEDBACK_RATINGS:
        raise _invalid_feedback('rating 只能是 "up" 或 "down"', field="rating")
    rating = str(rating_raw)

    if rating == "up":
        reason: str | None = None
    else:
        reason_raw = data.get("reason", None)
        if reason_raw is None:
            reason = "other"
        elif not isinstance(reason_raw, str) or reason_raw not in FEEDBACK_REASONS:
            raise _invalid_feedback(
                "reason 不在允许枚举内：" + "、".join(sorted(FEEDBACK_REASONS)),
                field="reason",
            )
        else:
            reason = reason_raw

    comment_raw = data.get("comment", None)
    if comment_raw is None:
        comment: str | None = None
    elif not isinstance(comment_raw, str):
        raise _invalid_feedback("comment 必须是字符串或 null", field="comment")
    else:
        stripped = comment_raw.strip()
        if len(stripped) > MAX_FEEDBACK_COMMENT_CHARS:
            raise _invalid_feedback(
                f"comment 超过最大长度 {MAX_FEEDBACK_COMMENT_CHARS} 字符",
                field="comment",
            )
        comment = stripped or None

    return message_id, rating, reason, comment


def validate_revoke_subject_payload(payload: Any) -> str:
    """校验 ``POST /admin/subjects/revoke`` 请求体，返回 subject_id。"""

    data = payload if isinstance(payload, dict) else {}
    raw = data.get("subject_id")
    if not isinstance(raw, str) or not raw.strip():
        raise RoleApiError(
            "INVALID_PARAMETER",
            "subject_id 必填且为非空字符串",
            http_status=400,
            details={"field": "subject_id"},
            hint='请求体示例：{"subject_id": "guest-xxxxxxxx"}。',
        )
    subject_id = raw.strip()
    if len(subject_id) > MAX_SUBJECT_ID_CHARS:
        raise RoleApiError(
            "INVALID_PARAMETER",
            f"subject_id 超过最大长度 {MAX_SUBJECT_ID_CHARS} 字符",
            http_status=400,
            details={"field": "subject_id", "max_length": MAX_SUBJECT_ID_CHARS},
        )
    return subject_id


def validate_admin_rating_filter(value: str | None) -> str | None:
    """校验 ``GET /admin/feedback?rating=``（不用 Literal，避免默认 422）。"""

    if value is None:
        return None
    if value not in FEEDBACK_RATINGS:
        raise _invalid_feedback(
            'rating 只能是 "up" 或 "down"（或不传）', field="rating"
        )
    return value


__all__ = [
    "FEEDBACK_RATINGS",
    "FEEDBACK_REASONS",
    "GUEST_JOIN_LIMIT",
    "GUEST_JOIN_WINDOW_SECONDS",
    "MAX_FEEDBACK_COMMENT_CHARS",
    "ROLE_ADMIN",
    "ROLE_GUEST",
    "ROLES",
    "RoleApiError",
    "forbidden_error",
    "principal_role",
    "principal_subject",
    "validate_admin_rating_filter",
    "validate_feedback_payload",
    "validate_revoke_subject_payload",
]
