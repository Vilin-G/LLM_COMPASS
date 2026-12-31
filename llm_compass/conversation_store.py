"""多轮会话的独立 SQLite 持久化（``llm_compass/conversation.py`` 的存储层）。

边界（冻结契约 docs/CONVERSATION_API.md）：
- 会话数据只进本模块的 SQLite 文件（默认 ``data/conversations.db``，
  Docker 内 ``/data/conversations.db``），绝不写 notes/Chroma/BM25，
  也不复用认证 ``SessionStore`` 或 ``CHROMA_DIR``；
- 每操作短连接 + 参数化查询 + WAL + ``busy_timeout``，进程内写锁串行；
  ``RAGService`` 本身不感知本模块（无会话状态）；
- 会话按 ``owner`` 隔离：单管理员模式下为认证用户名，未启用认证的
  本机开发模式为 ``"local"``（由 API 层解析后传入）；所有查询都带
  owner 条件，他人会话一律按不存在（404）处理，不泄露存在性。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .errors import CompassError

logger = logging.getLogger("llm_compass.conversation_store")

DEFAULT_CONVERSATION_TITLE = "新对话"
MAX_CONVERSATION_TITLE_LENGTH = 80
DEFAULT_OWNER = "local"


class ConversationNotFoundError(CompassError):
    """会话不存在（或不属于当前 owner）：稳定码 ``CONVERSATION_NOT_FOUND``。

    ``errors.ERROR_SPECS`` 基线没有该码（本轮白名单不含 errors.py），
    故在构造时显式覆盖 ``code`` 并指定 404；经既有 CompassError 处理器
    输出的正是契约要求的 ``code="CONVERSATION_NOT_FOUND"`` + HTTP 404。
    """

    def __init__(self, conversation_id: str) -> None:
        super().__init__(
            "INTERNAL_ERROR",
            "会话不存在",
            details={"conversation_id": conversation_id},
            hint="请先创建会话（POST /conversations），或检查 conversation_id 是否正确。",
            http_status=404,
            retryable=False,
        )
        self.code = "CONVERSATION_NOT_FOUND"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _store_error(exc: Exception) -> CompassError:
    logger.error(
        "conversation store failure type=%s message=%s",
        type(exc).__name__,
        str(exc)[:300],
    )
    return CompassError(
        "INTERNAL_ERROR",
        "会话存储不可用，请稍后重试或检查服务端日志。",
        details={"stage": "conversation_store", "error_type": type(exc).__name__},
        hint="检查 CONVERSATION_DB_PATH 指向的目录是否可写；使用 request_id 在日志中定位。",
    )


def normalize_title(value: Any, *, required: bool) -> str:
    """标题规范化：去首尾空白/控制字符，1~80 字符（契约 PATCH 规则）。

    创建时 ``required=False``：省略/空一律默认 ``"新对话"``；
    重命名时 ``required=True``：空标题返回 INVALID_PARAMETER。
    """

    if value is None:
        if required:
            raise CompassError(
                "INVALID_PARAMETER",
                "title 不能为空",
                details={"field": "title"},
                hint="title 需要是 1~80 字符的非空字符串。",
            )
        return DEFAULT_CONVERSATION_TITLE
    if not isinstance(value, str):
        raise CompassError(
            "INVALID_PARAMETER",
            "title 必须是字符串",
            details={"field": "title"},
            hint="title 需要是 1~80 字符的字符串。",
        )
    cleaned = "".join(
        ch if unicodedata.category(ch) != "Cc" else " " for ch in value
    ).strip()
    if not cleaned:
        if required:
            raise CompassError(
                "INVALID_PARAMETER",
                "title 不能为空",
                details={"field": "title"},
                hint="title 需要是 1~80 字符的非空字符串。",
            )
        return DEFAULT_CONVERSATION_TITLE
    if len(cleaned) > MAX_CONVERSATION_TITLE_LENGTH:
        raise CompassError(
            "INVALID_PARAMETER",
            f"title 超过最大长度 {MAX_CONVERSATION_TITLE_LENGTH} 字符",
            details={"field": "title", "max_length": MAX_CONVERSATION_TITLE_LENGTH},
            hint="请缩短标题后重试。",
        )
    return cleaned


_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    outcome TEXT,
    partial_mode TEXT,
    code TEXT,
    citations TEXT,
    metadata TEXT
);
CREATE INDEX IF NOT EXISTS idx_conversations_owner_updated
    ON conversations(owner, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
    ON messages(conversation_id, created_at);
"""

_SUMMARY_SELECT = """
SELECT c.id AS id, c.title AS title, c.created_at AS created_at,
       c.updated_at AS updated_at, COUNT(m.id) AS message_count
FROM conversations c
LEFT JOIN messages m ON m.conversation_id = c.id
WHERE c.owner = ? AND c.id = ?
GROUP BY c.id
"""


class ConversationStore:
    """会话 SQLite 存储：短连接、参数化查询、WAL、进程内写锁。"""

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
            conn = sqlite3.connect(
                str(self._path), timeout=5.0, check_same_thread=False
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
        except CompassError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise _store_error(exc) from exc
        finally:
            if conn is not None:
                conn.close()

    # -- 行转换 -----------------------------------------------------------
    @staticmethod
    def _summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "message_count": int(row["message_count"] or 0),
        }

    @staticmethod
    def _message(row: sqlite3.Row) -> dict[str, Any]:
        citations: Any = []
        if row["citations"]:
            try:
                parsed = json.loads(row["citations"])
                citations = parsed if isinstance(parsed, list) else []
            except (TypeError, ValueError):
                citations = []
        metadata: Any = None
        if row["metadata"]:
            try:
                parsed_meta = json.loads(row["metadata"])
                metadata = parsed_meta if isinstance(parsed_meta, dict) else None
            except (TypeError, ValueError):
                metadata = None
        return {
            "id": row["id"],
            "role": row["role"],
            "content": row["content"],
            "created_at": row["created_at"],
            "outcome": row["outcome"],
            "partial_mode": row["partial_mode"],
            "code": row["code"],
            "citations": citations,
            "metadata": metadata,
        }

    # -- 会话 CRUD --------------------------------------------------------
    def create_conversation(self, owner: str, title: Any = None) -> dict[str, Any]:
        normalized = normalize_title(title, required=False)
        conversation_id = str(uuid.uuid4())
        now = _now_iso()
        with self._lock, self._db() as conn:
            conn.execute(
                "INSERT INTO conversations (id, owner, title, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (conversation_id, owner or DEFAULT_OWNER, normalized, now, now),
            )
            conn.commit()
        return {
            "id": conversation_id,
            "title": normalized,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
        }

    def list_conversations(self, owner: str) -> list[dict[str, Any]]:
        with self._lock, self._db() as conn:
            rows = conn.execute(
                """
                SELECT c.id AS id, c.title AS title, c.created_at AS created_at,
                       c.updated_at AS updated_at, COUNT(m.id) AS message_count
                FROM conversations c
                LEFT JOIN messages m ON m.conversation_id = c.id
                WHERE c.owner = ?
                GROUP BY c.id
                ORDER BY c.updated_at DESC, c.created_at DESC, c.id DESC
                """,
                (owner or DEFAULT_OWNER,),
            ).fetchall()
        return [self._summary(row) for row in rows]

    def get_summary(self, owner: str, conversation_id: str) -> dict[str, Any]:
        """仅摘要（存在性检查用）；不存在按 owner 隔离抛 NotFound。"""

        with self._lock, self._db() as conn:
            row = conn.execute(
                _SUMMARY_SELECT, (owner or DEFAULT_OWNER, conversation_id)
            ).fetchone()
        if row is None:
            raise ConversationNotFoundError(conversation_id)
        return self._summary(row)

    def get_conversation(self, owner: str, conversation_id: str) -> dict[str, Any]:
        with self._lock, self._db() as conn:
            row = conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations"
                " WHERE owner = ? AND id = ?",
                (owner or DEFAULT_OWNER, conversation_id),
            ).fetchone()
            if row is None:
                raise ConversationNotFoundError(conversation_id)
            messages = conn.execute(
                "SELECT id, role, content, created_at, outcome, partial_mode,"
                " code, citations, metadata FROM messages"
                " WHERE conversation_id = ? ORDER BY created_at ASC, rowid ASC",
                (conversation_id,),
            ).fetchall()
        return {
            "id": row["id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "messages": [self._message(item) for item in messages],
        }

    def rename_conversation(
        self, owner: str, conversation_id: str, title: Any
    ) -> dict[str, Any]:
        normalized = normalize_title(title, required=True)
        now = _now_iso()
        with self._lock, self._db() as conn:
            cursor = conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ?"
                " WHERE owner = ? AND id = ?",
                (normalized, now, owner or DEFAULT_OWNER, conversation_id),
            )
            if cursor.rowcount == 0:
                conn.rollback()
                raise ConversationNotFoundError(conversation_id)
            conn.commit()
            row = conn.execute(
                _SUMMARY_SELECT, (owner or DEFAULT_OWNER, conversation_id)
            ).fetchone()
        assert row is not None
        return self._summary(row)

    def delete_conversation(self, owner: str, conversation_id: str) -> bool:
        with self._lock, self._db() as conn:
            cursor = conn.execute(
                "DELETE FROM conversations WHERE owner = ? AND id = ?",
                (owner or DEFAULT_OWNER, conversation_id),
            )
            if cursor.rowcount == 0:
                conn.rollback()
                raise ConversationNotFoundError(conversation_id)
            conn.commit()
        return True

    # -- 消息 -------------------------------------------------------------
    def append_turn(
        self,
        owner: str,
        conversation_id: str,
        *,
        user_content: str,
        assistant_content: str,
        outcome: str | None,
        partial_mode: str | None,
        code: str | None,
        citations: list[Any],
        metadata: dict[str, Any] | None,
    ) -> tuple[str, str]:
        """成对落库一轮问答并刷新 updated_at（单事务）。

        任一步失败整体回滚并抛错——调用方不得对前端声称已持久化；
        会话不存在（或 owner 不符）抛 ConversationNotFoundError。
        """

        user_id = str(uuid.uuid4())
        assistant_id = str(uuid.uuid4())
        now = _now_iso()
        citations_json = json.dumps(citations or [], ensure_ascii=False)
        metadata_json = (
            json.dumps(metadata, ensure_ascii=False) if metadata is not None else None
        )
        with self._lock, self._db() as conn:
            try:
                exists = conn.execute(
                    "SELECT 1 FROM conversations WHERE owner = ? AND id = ?",
                    (owner or DEFAULT_OWNER, conversation_id),
                ).fetchone()
                if exists is None:
                    raise ConversationNotFoundError(conversation_id)
                conn.execute(
                    "INSERT INTO messages (id, conversation_id, role, content,"
                    " created_at, outcome, partial_mode, code, citations, metadata)"
                    " VALUES (?, ?, 'user', ?, ?, NULL, NULL, NULL, NULL, NULL)",
                    (user_id, conversation_id, user_content, now),
                )
                conn.execute(
                    "INSERT INTO messages (id, conversation_id, role, content,"
                    " created_at, outcome, partial_mode, code, citations, metadata)"
                    " VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, ?, ?)",
                    (
                        assistant_id,
                        conversation_id,
                        assistant_content,
                        now,
                        outcome,
                        partial_mode,
                        code,
                        citations_json,
                        metadata_json,
                    ),
                )
                conn.execute(
                    "UPDATE conversations SET updated_at = ? WHERE owner = ? AND id = ?",
                    (now, owner or DEFAULT_OWNER, conversation_id),
                )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return user_id, assistant_id

    def recent_messages(
        self,
        owner: str,
        conversation_id: str,
        *,
        turns: int,
        max_chars: int,
    ) -> list[dict[str, Any]]:
        """最近有限轮次的历史消息（oldest→newest，总字符不超 max_chars）。

        只取最近 ``turns`` 轮（最后 2*turns 条），并按 user/assistant
        配对从新到旧累加：整轮放不进字符预算就停止（不产生半轮孤儿
        消息）；仅当最新一轮本身就超过预算时才截断其助手消息头部，
        保证上下文非空且最新内容优先。落库原文不受本截断影响。
        """

        limit = max(1, int(turns)) * 2
        with self._lock, self._db() as conn:
            exists = conn.execute(
                "SELECT 1 FROM conversations WHERE owner = ? AND id = ?",
                (owner or DEFAULT_OWNER, conversation_id),
            ).fetchone()
            if exists is None:
                raise ConversationNotFoundError(conversation_id)
            rows = conn.execute(
                "SELECT id, role, content, created_at FROM messages"
                " WHERE conversation_id = ? ORDER BY created_at DESC, rowid DESC"
                " LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        def _item(row: sqlite3.Row, *, content: str | None = None) -> dict[str, Any]:
            return {
                "id": row["id"],
                "role": row["role"],
                "content": str(row["content"]) if content is None else content,
                "created_at": row["created_at"],
            }

        budget = int(max_chars)
        selected: list[dict[str, Any]] = []  # newest-first 收集，末尾反转
        total = 0
        index = 0
        while index < len(rows):
            pair = rows[index : index + 2]
            # 配对完整性：pair 应为 (assistant, user)（newest-first）；
            # 末尾单条（奇数尾巴）按单条成组处理。
            pair_chars = sum(len(str(row["content"])) for row in pair)
            if total + pair_chars <= budget:
                selected.extend(_item(row) for row in pair)
                total += pair_chars
                index += 2
                continue
            if not selected and pair:
                # 最新一轮本身超预算：截断保留最新助手消息头部（上下文非空）。
                head = pair[0]
                selected.append(_item(head, content=str(head["content"])[:budget]))
            break
        selected.reverse()
        return selected
