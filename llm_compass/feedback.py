"""用户反馈 SQLite 存储（契约 §3）。

与 ``ConversationStore`` 共用 ``settings.conversation_db_path`` 同一
SQLite 文件（WAL + busy_timeout，短连接、参数化查询），只新增
``feedback`` 表（``CREATE TABLE IF NOT EXISTS``，不破坏既有
``conversations``/``messages`` 表）。归属校验与问题快照全部在服务端
联表查询中完成，不信任客户端传来的 owner/question/outcome。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .errors import CompassError

logger = logging.getLogger("llm_compass.feedback")

MAX_QUESTION_SNAPSHOT_CHARS = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    message_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    outcome TEXT,
    rating TEXT NOT NULL,
    reason TEXT,
    comment TEXT,
    question_snapshot TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(owner, message_id)
);
CREATE INDEX IF NOT EXISTS idx_feedback_created
    ON feedback(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_owner
    ON feedback(owner, created_at DESC);
"""

_UPSERT = """
INSERT INTO feedback
    (id, owner, message_id, conversation_id, outcome, rating, reason,
     comment, question_snapshot, created_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(owner, message_id) DO UPDATE SET
    rating = excluded.rating,
    reason = excluded.reason,
    comment = excluded.comment,
    question_snapshot = excluded.question_snapshot,
    created_at = excluded.created_at
"""


def _now_iso() -> str:
    """与 ``conversation_store._now_iso()`` 相同的 ISO 格式。"""

    return datetime.now(timezone.utc).isoformat()


def _store_error(exc: Exception) -> CompassError:
    logger.error(
        "feedback store failure type=%s message=%s",
        type(exc).__name__,
        str(exc)[:300],
    )
    return CompassError(
        "INTERNAL_ERROR",
        "反馈存储不可用，请稍后重试或检查服务端日志。",
        details={"stage": "feedback_store", "error_type": type(exc).__name__},
        hint="检查 CONVERSATION_DB_PATH 指向的目录是否可写；使用 request_id 在日志中定位。",
    )


class FeedbackStore:
    """反馈表存储：短连接 + WAL + 进程内写锁串行（单实例边界）。"""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _store_error(exc) from exc
        with self._lock, self._db() as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    @property
    def path(self) -> Path:
        return self._path

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(self._path), timeout=5.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            yield conn
        except (sqlite3.Error, OSError) as exc:
            raise _store_error(exc) from exc
        finally:
            if conn is not None:
                conn.close()

    # -- 归属与快照 ---------------------------------------------------------
    def resolve_target(self, message_id: str, owner: str) -> dict[str, str] | None:
        """服务端归属校验与快照提取（契约 §3，不信任客户端字段）。

        必须满足消息为 assistant 且所属会话 ``owner`` 等于当前主体，
        否则返回 None（调用方以 404 ``FEEDBACK_TARGET_NOT_FOUND`` 拒绝，
        不泄露存在性）。``question_snapshot`` 取同一会话中该消息之前
        最近一条 user 消息内容（strip 后截断 200 字，找不到为 ``""``）；
        ``outcome`` 取消息 outcome 列（缺失时回退 metadata.outcome）。
        """

        with self._lock, self._db() as conn:
            try:
                row = conn.execute(
                    """
                    SELECT m.id AS message_id, m.conversation_id AS conversation_id,
                           m.role AS role, m.outcome AS outcome,
                           m.metadata AS metadata, c.owner AS conv_owner
                    FROM messages m
                    JOIN conversations c ON m.conversation_id = c.id
                    WHERE m.id = ?
                    """,
                    (message_id,),
                ).fetchone()
            except sqlite3.Error as exc:
                # 会话表尚未建（空库上先点反馈）：按不存在处理，不抛 500。
                if "no such table" in str(exc):
                    return None
                raise _store_error(exc) from exc
            if row is None or row["role"] != "assistant" or row["conv_owner"] != owner:
                return None
            conversation_id = str(row["conversation_id"])
            outcome = str(row["outcome"] or "")
            if not outcome and row["metadata"]:
                try:
                    metadata = json.loads(str(row["metadata"]))
                except (ValueError, TypeError):
                    metadata = {}
                if isinstance(metadata, dict) and metadata.get("outcome") is not None:
                    outcome = str(metadata["outcome"])
            snapshot_row = conn.execute(
                """
                SELECT content FROM messages
                WHERE conversation_id = ? AND role = 'user'
                  AND rowid < (SELECT rowid FROM messages WHERE id = ?)
                ORDER BY rowid DESC LIMIT 1
                """,
                (conversation_id, message_id),
            ).fetchone()
            snapshot = ""
            if snapshot_row is not None:
                snapshot = str(snapshot_row["content"] or "").strip()[
                    :MAX_QUESTION_SNAPSHOT_CHARS
                ]
            return {
                "message_id": str(row["message_id"]),
                "conversation_id": conversation_id,
                "outcome": outcome,
                "question_snapshot": snapshot,
            }

    # -- 写入（upsert） -------------------------------------------------------
    def upsert(
        self,
        *,
        owner: str,
        message_id: str,
        conversation_id: str,
        outcome: str,
        rating: str,
        reason: str | None,
        comment: str | None,
        question_snapshot: str,
    ) -> dict[str, Any]:
        """按 ``UNIQUE(owner, message_id)`` upsert；冲突时保留原 ``id``。"""

        new_id = f"fb-{uuid.uuid4().hex}"
        created_at = _now_iso()
        with self._lock, self._db() as conn:
            conn.executescript(_SCHEMA)  # feedback 表幂等兜底（库文件被删后自愈）
            conn.commit()
            conn.execute(
                _UPSERT,
                (
                    new_id,
                    owner,
                    message_id,
                    conversation_id,
                    outcome,
                    rating,
                    reason,
                    comment,
                    question_snapshot,
                    created_at,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT message_id, rating, reason, comment FROM feedback "
                "WHERE owner = ? AND message_id = ?",
                (owner, message_id),
            ).fetchone()
        if row is None:  # 理论上刚写入必然存在；防御性兜底
            raise _store_error(RuntimeError("feedback upsert disappeared"))
        return {
            "message_id": str(row["message_id"]),
            "rating": str(row["rating"]),
            "reason": row["reason"],
            "comment": row["comment"],
        }

    # -- 查询 -----------------------------------------------------------------
    def list_mine(self, owner: str) -> list[dict[str, Any]]:
        """当前主体自己的反馈（``GET /feedback/mine`` 的四字段形态）。"""

        with self._lock, self._db() as conn:
            rows = conn.execute(
                """
                SELECT message_id, rating, reason, comment FROM feedback
                WHERE owner = ?
                ORDER BY created_at DESC, rowid DESC
                """,
                (owner,),
            ).fetchall()
        return [
            {
                "message_id": str(row["message_id"]),
                "rating": str(row["rating"]),
                "reason": row["reason"],
                "comment": row["comment"],
            }
            for row in rows
        ]

    def list_admin(
        self, *, rating: str | None = None, limit: int = 100
    ) -> tuple[int, list[dict[str, Any]]]:
        """管理员查询（按 created_at 倒序）；返回 (满足筛选的总数, 本页条目)。"""

        bounded = max(1, min(int(limit), 200))
        with self._lock, self._db() as conn:
            if rating is None:
                total_row = conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()
                rows = conn.execute(
                    """
                    SELECT id, owner, message_id, conversation_id, outcome,
                           rating, reason, comment, question_snapshot, created_at
                    FROM feedback ORDER BY created_at DESC, rowid DESC LIMIT ?
                    """,
                    (bounded,),
                ).fetchall()
            else:
                total_row = conn.execute(
                    "SELECT COUNT(*) AS n FROM feedback WHERE rating = ?", (rating,)
                ).fetchone()
                rows = conn.execute(
                    """
                    SELECT id, owner, message_id, conversation_id, outcome,
                           rating, reason, comment, question_snapshot, created_at
                    FROM feedback WHERE rating = ?
                    ORDER BY created_at DESC, rowid DESC LIMIT ?
                    """,
                    (rating, bounded),
                ).fetchall()
        total = int(total_row["n"]) if total_row is not None else 0
        items = [
            {
                "id": str(row["id"]),
                "owner": str(row["owner"]),
                "message_id": str(row["message_id"]),
                "conversation_id": str(row["conversation_id"]),
                "outcome": str(row["outcome"] or ""),
                "rating": str(row["rating"]),
                "reason": row["reason"],
                "comment": row["comment"],
                "question_snapshot": str(row["question_snapshot"] or ""),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]
        return total, items


__all__ = ["MAX_QUESTION_SNAPSHOT_CHARS", "FeedbackStore"]
