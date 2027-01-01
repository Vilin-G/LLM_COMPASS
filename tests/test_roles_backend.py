"""双角色后端契约测试（契约 §0~§5）：访客入口、隔离、反馈、管理端与笔记增量。

全部离线：FakeLLM + offline-hash 索引 + tmp_path 下临时 notes/chroma/db，
不发起真实付费调用，不触碰仓库真实 notes/。用例编号对应规格 §6。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api as api_module
from llm_compass.config import Settings, validate_provider_fields
from llm_compass.conversation import _assistant_metadata
from llm_compass.conversation_store import ConversationStore
from llm_compass.errors import CompassError
from llm_compass.notes_admin import (
    group_knowledge_sources,
    validate_note_content,
    validate_note_filename,
)
from llm_compass.roles import RoleApiError, validate_feedback_payload
from llm_compass.security import (
    AuthService,
    SessionStore,
    hash_api_token,
    hash_password,
)
from tests.helpers import FakeLLM, close_service, make_service

TEST_USERNAME = "admin"
TEST_PASSWORD = "roles-backend-test-password-42"
TEST_BEARER = "roles-backend-bearer-token-42"


def _settings(base, tmp_path: Path, **overrides):
    values = {
        "security_mode": "required",
        "admin_username": TEST_USERNAME,
        "admin_password_hash": hash_password(TEST_PASSWORD, iterations=1000),
        "guest_access_enabled": True,
        "conversation_db_path": tmp_path / "data" / "conversations.db",
    }
    values.update(overrides)
    return replace(base, **values)


def _make(base, tmp_path: Path, *, llm=None, **settings_overrides):
    settings = _settings(base, tmp_path, **settings_overrides)
    service = make_service(
        settings, llm=llm or FakeLLM(route="notes", grade="yes")
    )
    auth = AuthService(settings)
    app = api_module.create_app(service=service, auth_service=auth)
    return settings, service, auth, app


def _login_admin(client) -> dict:
    response = client.post(
        "/login",
        json={"username": TEST_USERNAME, "password": TEST_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _login_guest(client):
    response = client.post("/auth/guest", json={})
    assert response.status_code == 200, response.text
    return response


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for frame in text.split("\n\n"):
        for line in frame.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


def _ask_in_conversation(client, conversation_id: str, question: str):
    response = client.post(
        f"/conversations/{conversation_id}/ask", json={"question": question}
    )
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)
    finals = [e for e in events if e.get("event") == "final"]
    assert finals, response.text
    return finals[-1]


def _cookie_token(response) -> str:
    raw = response.headers.get("set-cookie", "")
    first = raw.split(";", 1)[0]
    assert "=" in first, raw
    return first.split("=", 1)[1]


# ---------------------------------------------------------------------------
# §6.1 访客入口开关、成功形态与 IP 限流
# ---------------------------------------------------------------------------

def test_guest_access_disabled_returns_403_forbidden(sample_settings, tmp_path):
    _settings_obj, service, _auth, app = _make(
        sample_settings, tmp_path, guest_access_enabled=False
    )
    try:
        client = TestClient(app)
        response = client.post("/auth/guest", json={})
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "FORBIDDEN"
        status = client.get("/auth/status")
        assert status.json()["guest_access_enabled"] is False
        assert status.json()["authenticated"] is False
    finally:
        close_service(service)


def test_guest_join_success_status_cookie_and_ip_rate_limit(
    sample_settings, tmp_path
):
    _settings_obj, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        client = TestClient(app)
        first = _login_guest(client)
        body = first.json()
        assert body["ok"] is True
        assert body["username"] == "guest"
        assert body["role"] == "guest"
        assert body["subject_id"].startswith("guest-")
        assert len(body["subject_id"]) > len("guest-")

        set_cookie = first.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie
        assert "SameSite=lax" in set_cookie
        assert "Path=/" in set_cookie

        status = client.get("/auth/status")
        assert status.headers.get("cache-control") == "no-store"
        status_body = status.json()
        assert status_body["role"] == "guest"
        assert status_body["username"] == "guest"
        assert status_body["subject_id"] == body["subject_id"]
        assert status_body["guest_access_enabled"] is True

        # 同 IP 继续成功至第 20 次，第 21 次 429 + Retry-After。
        for _ in range(19):
            assert client.post("/auth/guest", json={}).status_code == 200
        limited = client.post("/auth/guest", json={})
        assert limited.status_code == 429, limited.text
        assert limited.json()["code"] == "AUTH_RATE_LIMITED"
        assert limited.headers.get("retry-after")
    finally:
        close_service(service)


def test_guest_join_accepts_empty_body(sample_settings, tmp_path):
    _settings_obj, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        client = TestClient(app)
        response = client.post("/auth/guest")  # 无 body
        assert response.status_code == 200, response.text
        assert response.json()["role"] == "guest"
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.2 会话归属隔离（核心）+ 跨主体反馈 404
# ---------------------------------------------------------------------------

def test_conversation_isolation_between_guests_and_admin(
    sample_settings, tmp_path
):
    _settings_obj, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        client_a = TestClient(app)
        client_b = TestClient(app)
        client_admin = TestClient(app)
        _login_guest(client_a)
        _login_guest(client_b)
        _login_admin(client_admin)

        created_a = client_a.post("/conversations", json={})
        assert created_a.status_code == 201, created_a.text
        cid_a = created_a.json()["id"]
        created_b = client_b.post("/conversations", json={"title": "B 的会话"})
        cid_b = created_b.json()["id"]

        final = _ask_in_conversation(
            client_a, cid_a, "BM25 的 b 参数默认值是多少？"
        )
        assistant_id = final["assistant_message_id"]

        ids_a = [c["id"] for c in client_a.get("/conversations").json()]
        ids_b = [c["id"] for c in client_b.get("/conversations").json()]
        assert ids_a == [cid_a]
        assert ids_b == [cid_b]

        stolen = client_b.get(f"/conversations/{cid_a}")
        assert stolen.status_code == 404, stolen.text
        assert stolen.json()["code"] == "CONVERSATION_NOT_FOUND"

        cross_feedback = client_b.post(
            "/feedback",
            json={"message_id": assistant_id, "rating": "down", "reason": "other"},
        )
        assert cross_feedback.status_code == 404, cross_feedback.text
        assert cross_feedback.json()["code"] == "FEEDBACK_TARGET_NOT_FOUND"

        admin_ids = [
            c["id"] for c in client_admin.get("/conversations").json()
        ]
        assert cid_a not in admin_ids
        assert cid_b not in admin_ids

        detail = client_a.get(f"/conversations/{cid_a}")
        assert detail.status_code == 200
        messages = detail.json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[1]["id"] == assistant_id
        metadata = messages[1]["metadata"] or {}
        assert "evidence_coverage" in metadata
        assert "evidence_gaps" in metadata
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.3 admin 历史会话兼容 + Bearer admin
# ---------------------------------------------------------------------------

def test_admin_history_owner_compat_and_bearer_admin(sample_settings, tmp_path):
    settings, service, _auth, app = _make(
        sample_settings,
        tmp_path,
        admin_api_token_hash=hash_api_token(TEST_BEARER),
    )
    try:
        store = ConversationStore(settings.conversation_db_path)
        seeded = store.create_conversation(TEST_USERNAME, "旧管理员会话")
        seeded_id = seeded["id"]

        client_admin = TestClient(app)
        login_body = _login_admin(client_admin)
        assert login_body["role"] == "admin"
        assert login_body["subject_id"] == TEST_USERNAME
        ids = [c["id"] for c in client_admin.get("/conversations").json()]
        assert seeded_id in ids

        client_guest = TestClient(app)
        _login_guest(client_guest)
        guest_ids = [
            c["id"] for c in client_guest.get("/conversations").json()
        ]
        assert seeded_id not in guest_ids

        bearer_client = TestClient(app)
        status = bearer_client.get(
            "/auth/status",
            headers={"Authorization": f"Bearer {TEST_BEARER}"},
        )
        assert status.json()["role"] == "admin"
        assert status.json()["subject_id"] == TEST_USERNAME
        overview = bearer_client.get(
            "/admin/overview",
            headers={"Authorization": f"Bearer {TEST_BEARER}"},
        )
        assert overview.status_code == 200, overview.text
        assert overview.json()["health"]["index"]["chunk_count"] >= 1
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.4 guest 管理端全 403、未登录全 401、Nowledge 只读放行
# ---------------------------------------------------------------------------

_ADMIN_CALLS = [
    ("get", "/admin/overview", {}),
    (
        "post",
        "/admin/notes",
        {
            "json": {
                "filename": "访客不应写入.md",
                "content": "# 不应写入\n\n正文。",
                "overwrite": False,
                "sync_now": False,
            }
        },
    ),
    ("post", "/admin/index/refresh", {"json": {}}),
    ("get", "/admin/sessions", {}),
    ("delete", "/admin/sessions/0123456789abcdef", {}),
    ("post", "/admin/subjects/revoke", {"json": {"subject_id": "guest-x"}}),
    ("get", "/admin/feedback", {}),
    ("get", "/admin/audit", {}),
    ("get", "/metrics", {}),
]


def _call(client, method: str, path: str, kwargs: dict):
    fn = getattr(client, method)
    return fn(path, **kwargs)


def test_guest_admin_endpoints_403_and_readonly_allowed(sample_settings, tmp_path):
    _settings_obj, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        guest = TestClient(app)
        _login_guest(guest)
        for method, path, kwargs in _ADMIN_CALLS:
            response = _call(guest, method, path, kwargs)
            assert response.status_code == 403, (method, path, response.text)
            assert response.json()["code"] == "FORBIDDEN", (method, path)

        readyz = guest.get("/readyz")
        assert readyz.status_code == 200, readyz.text
        ready_body = readyz.json()
        assert set(ready_body) == {"status", "code", "request_id"}
        assert "config" not in ready_body and "index" not in ready_body

        assert guest.get("/knowledge/sources").status_code == 200
        preview = guest.get("/sources/preview", params={"source": "alpha.md"})
        assert preview.status_code == 200, preview.text
        mine = guest.get("/feedback/mine")
        assert mine.status_code == 200
        assert mine.json() == {"items": []}
    finally:
        close_service(service)


def test_unauthenticated_admin_and_read_apis_return_401_json(
    sample_settings, tmp_path
):
    _settings_obj, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        anon = TestClient(app)
        calls = list(_ADMIN_CALLS) + [
            ("post", "/feedback", {"json": {"message_id": "m1", "rating": "up"}}),
            ("get", "/feedback/mine", {}),
            ("get", "/knowledge/sources", {}),
        ]
        for method, path, kwargs in calls:
            response = _call(anon, method, path, kwargs)
            assert response.status_code == 401, (method, path, response.text)
            assert response.headers.get("content-type", "").startswith(
                "application/json"
            ), (method, path)
            assert response.json()["code"] == "AUTH_REQUIRED", (method, path)
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.5 反馈闭环
# ---------------------------------------------------------------------------

def test_feedback_lifecycle_upsert_validation_and_admin_view(
    sample_settings, tmp_path
):
    _settings_obj, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        guest = TestClient(app)
        guest_body = _login_guest(guest).json()
        subject_id = guest_body["subject_id"]

        cid = guest.post("/conversations", json={}).json()["id"]
        question = "BM25 的 b 参数默认值是多少？" + ("补充说明细节。" * 40)
        final = _ask_in_conversation(guest, cid, question)
        assistant_id = final["assistant_message_id"]
        detail = guest.get(f"/conversations/{cid}").json()
        user_id = next(m["id"] for m in detail["messages"] if m["role"] == "user")
        outcome = next(
            m["outcome"] for m in detail["messages"] if m["role"] == "assistant"
        )

        down = guest.post(
            "/feedback",
            json={
                "message_id": assistant_id,
                "rating": "down",
                "reason": "wrong_citation",
                "comment": "引用段落和问题不对应",
            },
        )
        assert down.status_code == 200, down.text
        assert down.json() == {
            "ok": True,
            "item": {
                "message_id": assistant_id,
                "rating": "down",
                "reason": "wrong_citation",
                "comment": "引用段落和问题不对应",
            },
        }

        up = guest.post(
            "/feedback",
            json={"message_id": assistant_id, "rating": "up", "reason": "wrong_citation"},
        )
        assert up.status_code == 200, up.text
        mine = guest.get("/feedback/mine").json()["items"]
        assert len(mine) == 1
        assert mine[0]["rating"] == "up"
        assert mine[0]["reason"] is None
        assert mine[0]["comment"] is None

        down_default = guest.post(
            "/feedback", json={"message_id": assistant_id, "rating": "down"}
        )
        assert down_default.status_code == 200, down_default.text
        assert down_default.json()["item"]["reason"] == "other"

        bad_reason = guest.post(
            "/feedback",
            json={"message_id": assistant_id, "rating": "down", "reason": "bogus"},
        )
        assert bad_reason.status_code == 400, bad_reason.text
        assert bad_reason.json()["code"] == "INVALID_FEEDBACK"

        long_comment = guest.post(
            "/feedback",
            json={
                "message_id": assistant_id,
                "rating": "down",
                "comment": "好" * 501,
            },
        )
        assert long_comment.status_code == 400
        assert long_comment.json()["code"] == "INVALID_FEEDBACK"

        user_target = guest.post(
            "/feedback", json={"message_id": user_id, "rating": "up"}
        )
        assert user_target.status_code == 404
        assert user_target.json()["code"] == "FEEDBACK_TARGET_NOT_FOUND"

        admin = TestClient(app)
        _login_admin(admin)
        listing = admin.get("/admin/feedback", params={"rating": "down"})
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["total"] == 1
        item = body["items"][0]
        assert item["owner"] == subject_id
        assert item["message_id"] == assistant_id
        assert item["conversation_id"] == cid
        assert item["outcome"] == outcome
        assert item["rating"] == "down"
        assert item["reason"] == "other"
        assert item["question_snapshot"] == question.strip()[:200]
        assert len(item["question_snapshot"]) == 200

        up_listing = admin.get("/admin/feedback", params={"rating": "up"}).json()
        assert up_listing["total"] == 0
        bad_rating = admin.get("/admin/feedback", params={"rating": "meh"})
        assert bad_rating.status_code == 400, bad_rating.text
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.6 限流桶隔离
# ---------------------------------------------------------------------------

def test_guest_ask_rate_limit_isolated_from_admin_and_other_guests(
    sample_settings, tmp_path
):
    _settings_obj, service, _auth, app = _make(
        sample_settings,
        tmp_path,
        ask_rate_limit=5,
        guest_ask_rate_limit=2,
        guest_ask_rate_window_seconds=60,
    )
    try:
        guest_a = TestClient(app)
        _login_guest(guest_a)
        question = {"json": {"question": "BM25 的 b 参数默认值是多少？"}}
        assert guest_a.post("/ask", **question).status_code == 200
        assert guest_a.post("/ask", **question).status_code == 200
        third = guest_a.post("/ask", **question)
        assert third.status_code == 429, third.text
        assert third.json()["code"] == "REQUEST_RATE_LIMITED"
        assert third.headers.get("retry-after")

        admin = TestClient(app)
        _login_admin(admin)
        assert admin.post("/ask", **question).status_code == 200

        guest_b = TestClient(app)
        _login_guest(guest_b)
        assert guest_b.post("/ask", **question).status_code == 200
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.7 会话管理与批量吊销
# ---------------------------------------------------------------------------

def test_admin_sessions_revoke_and_subject_revoke(sample_settings, tmp_path):
    _settings_obj, service, auth, app = _make(sample_settings, tmp_path)
    try:
        admin = TestClient(app)
        _login_admin(admin)

        guest_a = TestClient(app)
        subject_a = _login_guest(guest_a).json()["subject_id"]
        guest_b = TestClient(app)
        subject_b = _login_guest(guest_b).json()["subject_id"]

        # 同 subject 的第二个会话（服务端直建，模拟同一访客多窗体）。
        extra_token = auth.sessions.create(
            "guest", role="guest", subject_id=subject_b
        )
        guest_b_extra = TestClient(app)
        guest_b_extra.cookies.set("llm_compass_session", extra_token)
        assert guest_b_extra.get("/conversations").status_code == 200

        listing = admin.get("/admin/sessions")
        assert listing.status_code == 200, listing.text
        items = listing.json()["items"]
        current = [i for i in items if i["current"]]
        assert len(current) == 1
        assert current[0]["role"] == "admin"
        assert current[0]["username"] == TEST_USERNAME
        assert current[0]["subject_id"] == TEST_USERNAME
        subjects = {i["subject_id"] for i in items}
        assert subject_a in subjects and subject_b in subjects
        for item in items:
            assert set(item) == {
                "session_id",
                "username",
                "subject_id",
                "role",
                "created_at",
                "last_seen_at",
                "idle_expires_at",
                "absolute_expires_at",
                "current",
            }
            assert len(item["session_id"]) == 16

        session_a = next(i for i in items if i["subject_id"] == subject_a)
        revoked = admin.delete(f"/admin/sessions/{session_a['session_id']}")
        assert revoked.status_code == 200
        assert revoked.json() == {
            "session_id": session_a["session_id"],
            "revoked": True,
        }
        assert guest_a.get("/conversations").status_code == 401

        repeated = admin.delete(f"/admin/sessions/{session_a['session_id']}")
        assert repeated.status_code == 200
        assert repeated.json()["revoked"] is False

        bulk = admin.post(
            "/admin/subjects/revoke", json={"subject_id": subject_b}
        )
        assert bulk.status_code == 200, bulk.text
        assert bulk.json()["revoked_count"] >= 2
        assert guest_b.get("/conversations").status_code == 401
        assert guest_b_extra.get("/conversations").status_code == 401

        self_revoke = admin.post(
            "/admin/subjects/revoke", json={"subject_id": TEST_USERNAME}
        )
        assert self_revoke.status_code == 400, self_revoke.text
        assert self_revoke.json()["code"] == "CANNOT_REVOKE_SELF"
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.8 审计 ring（未配置落盘路径时非空且无秘密）
# ---------------------------------------------------------------------------

def test_audit_ring_records_events_without_secrets(sample_settings, tmp_path):
    _settings_obj, service, _auth, app = _make(
        sample_settings, tmp_path, audit_log_path=""
    )
    try:
        anon = TestClient(app)
        failed = anon.post(
            "/login",
            json={"username": TEST_USERNAME, "password": "wrong-wrong-wrong"},
        )
        assert failed.status_code == 401

        guest = TestClient(app)
        guest_response = _login_guest(guest)
        guest_token = _cookie_token(guest_response)
        assert guest.get("/admin/overview").status_code == 403

        admin = TestClient(app)
        _login_admin(admin)
        audit_response = admin.get("/admin/audit", params={"limit": 50})
        assert audit_response.status_code == 200, audit_response.text
        items = audit_response.json()["items"]
        assert items
        events = {item["event"] for item in items}
        assert "login_failed" in events
        assert "auth.guest_login" in events
        serialized = json.dumps(items, ensure_ascii=False)
        assert TEST_PASSWORD not in serialized
        assert "wrong-wrong-wrong" not in serialized
        assert guest_token not in serialized
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §6.9 笔记原子写与真实增量刷新
# ---------------------------------------------------------------------------

def test_admin_notes_validation_atomic_write_and_real_refresh(
    sample_settings, tmp_path
):
    settings, service, _auth, app = _make(sample_settings, tmp_path)
    try:
        admin = TestClient(app)
        _login_admin(admin)
        notes_dir = Path(settings.notes_dir)
        chunks_before = service.index_info.chunk_count
        repo_notes = Path(__file__).resolve().parent.parent / "notes"
        assert not (repo_notes / "运维备忘.md").exists()

        content = "# 运维备忘\n\n部署时先刷新索引再验证问答链路是否可用。"
        created = admin.post(
            "/admin/notes",
            json={
                "filename": "运维备忘.md",
                "content": content,
                "overwrite": False,
                "sync_now": False,
            },
        )
        assert created.status_code == 200, created.text
        created_body = created.json()
        assert created_body["action"] == "created"
        assert created_body["refresh"] is None
        assert created_body["sync_now"] is False
        assert created_body["bytes"] == len(content.encode("utf-8"))
        assert (notes_dir / "运维备忘.md").read_text(encoding="utf-8") == content
        assert not (repo_notes / "运维备忘.md").exists()
        assert (
            admin.get("/admin/overview").json()["index_dirty"] is True
        )

        conflict = admin.post(
            "/admin/notes",
            json={"filename": "运维备忘.md", "content": content},
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["code"] == "NOTE_EXISTS"

        new_content = "# 运维备忘（已覆盖）\n\n覆盖后的正文内容不同，用于触发增量更新。"
        overwritten = admin.post(
            "/admin/notes",
            json={
                "filename": "运维备忘.md",
                "content": new_content,
                "overwrite": True,
                "sync_now": False,
            },
        )
        assert overwritten.status_code == 200, overwritten.text
        assert overwritten.json()["action"] == "overwritten"
        assert (
            notes_dir / "运维备忘.md"
        ).read_text(encoding="utf-8") == new_content

        bad_names = [
            "../x.md",
            "a/b.md",
            "..\\x.md",
            ".hidden.md",
            "x.txt",
            "bad\x01name.md",
            "x..md",
            " x.md",
            "x.md ",
        ]
        for bad in bad_names:
            rejected = admin.post(
                "/admin/notes", json={"filename": bad, "content": "正文内容。"}
            )
            assert rejected.status_code == 400, (bad, rejected.text)
            assert rejected.json()["code"] == "INVALID_NOTE_FILENAME", (
                bad,
                rejected.text,
            )

        empty = admin.post(
            "/admin/notes", json={"filename": "空内容.md", "content": "   "}
        )
        assert empty.status_code == 400
        assert empty.json()["code"] == "INVALID_NOTE_CONTENT"
        too_long = admin.post(
            "/admin/notes",
            json={"filename": "超长.md", "content": "字" * 8001},
        )
        assert too_long.status_code == 400, too_long.text
        assert too_long.json()["code"] == "INVALID_NOTE_CONTENT"

        synced_content = (
            "# 增量刷新验证\n\n"
            "向量索引增量更新后新增片段应能被预览与资料库列出，"
            "这里记录 BM25 的 b 参数与 RRF 名次融合的关系。"
        )
        synced = admin.post(
            "/admin/notes",
            json={
                "filename": "增量笔记.md",
                "content": synced_content,
                "overwrite": False,
                "sync_now": True,
            },
        )
        assert synced.status_code == 200, synced.text
        refresh = synced.json()["refresh"]
        assert refresh["chunks_added"] >= 1, refresh
        assert refresh["chunk_count"] > chunks_before
        assert refresh["duration_ms"] >= 0

        preview = admin.get(
            "/sources/preview", params={"source": "增量笔记.md"}
        )
        assert preview.status_code == 200, preview.text
        assert "增量刷新验证" in preview.json()["chunks"][0]["text"]

        knowledge = admin.get("/knowledge/sources")
        assert knowledge.status_code == 200, knowledge.text
        knowledge_body = knowledge.json()
        match = [
            s for s in knowledge_body["sources"] if s["source"] == "增量笔记.md"
        ]
        assert match, knowledge_body
        assert match[0]["title"] == "增量刷新验证"
        assert knowledge_body["chunk_count"] == refresh["chunk_count"]

        overview = admin.get("/admin/overview").json()
        assert overview["index_dirty"] is False
        assert overview["disk_notes_fingerprint"]
        assert overview["limits"]["guest_ask_rate_limit"] == 20

        again = admin.post("/admin/index/refresh", json={})
        assert again.status_code == 200, again.text
        again_body = again.json()
        assert again_body["chunks_added"] == 0, again_body
        assert again_body["chunks_deleted"] == 0, again_body
        assert again_body["chunks_updated"] == 0, again_body
        assert again_body["chunk_count"] == refresh["chunk_count"]
        assert again_body["duration_ms"] >= 0
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# §2/§0 纯函数与配置校验（无服务快速用例）
# ---------------------------------------------------------------------------

def test_assistant_metadata_helper_is_json_safe_and_truncates():
    result = {
        "route": "notes",
        "grade": "yes",
        "retrieved_count": 3,
        "answerability": "answerable",
        "partial_generation": {"mode": "template_fallback", "extra": object()},
        "evidence_coverage": 0.5,
        "evidence_gaps": [f"gap-{i}" for i in range(25)],
        "decision_reason": "证据充分",
        "fact_judgments": [
            {"claim": "长" * 400, "verdict": "supported", "raw": {"a", "b"}}
            for _ in range(25)
        ],
    }
    metadata = _assistant_metadata(result, request_id="req-1", stream_mode="full")
    # 整体可 JSON 序列化（落库不会因复杂 fact_judgments 失败）。
    json.dumps(metadata, ensure_ascii=False)
    assert metadata["evidence_coverage"] == 0.5
    assert metadata["evidence_gaps"] == [f"gap-{i}" for i in range(20)]
    assert metadata["decision_reason"] == "证据充分"
    assert metadata["stream_mode"] == "full"
    assert len(metadata["fact_judgments"]) == 20
    assert len(metadata["fact_judgments"][0]["claim"]) == 300
    assert metadata["route"] == "notes"

    degraded = _assistant_metadata(
        {"evidence_coverage": "bad", "evidence_gaps": "nope"},
        request_id="req-2",
        stream_mode=None,
    )
    assert degraded["evidence_coverage"] is None
    assert degraded["evidence_gaps"] == []
    assert "decision_reason" not in degraded
    assert "stream_mode" not in degraded
    assert "fact_judgments" not in degraded


def test_role_validators_and_knowledge_grouping_unit():
    # feedback 校验
    with pytest.raises(RoleApiError) as caught:
        validate_feedback_payload({})
    assert caught.value.code == "INVALID_FEEDBACK"
    assert caught.value.http_status == 400
    assert validate_feedback_payload(
        {"message_id": "m1", "rating": "up", "reason": "bogus", "comment": "  "}
    ) == ("m1", "up", None, None)
    assert validate_feedback_payload({"message_id": "m1", "rating": "down"}) == (
        "m1",
        "down",
        "other",
        None,
    )

    # 笔记校验
    assert validate_note_filename("运维备忘.md") == "运维备忘.md"
    for bad in ("../x.md", ".hidden.md", "x.txt", "a/b.md", "..\\x.md", "bad\x01.md"):
        with pytest.raises(RoleApiError) as exc_info:
            validate_note_filename(bad)
        assert exc_info.value.code == "INVALID_NOTE_FILENAME"
    assert validate_note_content("字" * 8000)
    with pytest.raises(RoleApiError) as exc_info:
        validate_note_content("字" * 8001)
    assert exc_info.value.code == "INVALID_NOTE_CONTENT"

    # 知识库分组（纯内存）
    class _Doc:
        def __init__(self, source: str, text: str) -> None:
            self.metadata = {"source": source}
            self.page_content = text

    payload = group_knowledge_sources(
        [
            _Doc("b.md", "无标题正文  甲\n乙"),
            _Doc("a.md", "# 标题甲\n\n正文内容。"),
            _Doc("a.md", "第二段。"),
        ],
        notes_fingerprint="fp-1",
    )
    assert payload["chunk_count"] == 3
    assert payload["notes_fingerprint"] == "fp-1"
    assert [s["source"] for s in payload["sources"]] == ["a.md", "b.md"]
    assert payload["sources"][0]["title"] == "标题甲"
    assert payload["sources"][0]["chunk_count"] == 2
    assert payload["sources"][1]["title"] == "b"


def test_session_store_guest_helpers_and_no_token_leak():
    store = SessionStore(idle_seconds=600, absolute_seconds=7200)
    guest_token = store.create(
        "guest",
        role="guest",
        subject_id="guest-abc12345",
        idle_seconds=120,
        absolute_seconds=600,
    )
    admin_token = store.create("someone")
    items = store.list_sessions()
    serialized = json.dumps(items, ensure_ascii=False)
    assert guest_token not in serialized
    assert admin_token not in serialized
    by_subject = {i["subject_id"]: i for i in items}
    assert by_subject["guest-abc12345"]["role"] == "guest"
    assert by_subject["guest-abc12345"]["username"] == "guest"
    assert by_subject["someone"]["role"] == "admin"
    assert all(len(i["session_id"]) == 16 for i in items)

    guest_sid = by_subject["guest-abc12345"]["session_id"]
    assert store.revoke_by_id(guest_sid) is True
    assert store.validate(guest_token) is None
    assert store.revoke_by_id(guest_sid) is False

    store.create("guest", role="guest", subject_id="guest-xyz98765")
    store.create("guest", role="guest", subject_id="guest-xyz98765")
    assert store.revoke_subject("guest-xyz98765") == 2
    assert store.revoke_subject("guest-xyz98765") == 0


def test_guest_config_defaults_public_dict_and_validation(sample_settings):
    settings: Settings = sample_settings
    assert settings.guest_access_enabled is False
    assert settings.guest_ask_rate_limit == 20
    assert settings.guest_ask_rate_window_seconds == 60
    assert settings.guest_session_seconds == 7200
    assert settings.guest_session_idle_seconds == 1800
    public = settings.public_dict()
    assert public["guest_access_enabled"] is False
    assert public["guest_ask_rate_limit"] == 20
    assert "guest" in str(public)  # 非敏感摘要可公开

    invalid = replace(settings, guest_ask_rate_limit=0)
    with pytest.raises(CompassError) as caught:
        validate_provider_fields(
            invalid, need_chat=False, need_embedding=False
        )
    assert caught.value.code == "CONFIG_INVALID"
