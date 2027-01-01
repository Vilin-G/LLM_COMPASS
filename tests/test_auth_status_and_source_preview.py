"""前端登录生命周期与来源预览两个最小只读接口的测试。

覆盖：
- ``GET /auth/status``：required 模式未登录/已登录/退出后的字段与最小化边界、
  不占问答限流额度、auto 未配置凭据与 disabled 模式的免登录兼容；
- ``GET /sources/preview``：强制认证未登录 401 JSON、精确匹配已索引来源、
  只读内存 chunks（删除磁盘笔记后仍可用）、条数与字数上限、特殊字符与
  路径穿越一律 404、auto 模式下免登录兼容、不修改索引文档。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

import api as api_module
from llm_compass.security import AuthService, hash_password
from llm_compass.source_preview import preview_source_chunks
from tests.helpers import FakeLLM, close_service, make_service, make_test_settings, write_notes

TEST_USERNAME = "owner"
TEST_PASSWORD = "source-preview-test-password-42"


def _required_settings(sample_settings, **overrides):
    values = {
        "security_mode": "required",
        "admin_username": TEST_USERNAME,
        "admin_password_hash": hash_password(TEST_PASSWORD, iterations=1000),
    }
    values.update(overrides)
    return replace(sample_settings, **values)


def _client_for(settings, *, llm=None, with_auth=True):
    service = make_service(settings, llm=llm or FakeLLM(route="notes", grade="yes"))
    auth = AuthService(settings) if with_auth else None
    app = api_module.create_app(service=service, auth_service=auth)
    return service, TestClient(app)


def _login(client) -> None:
    response = client.post(
        "/login", json={"username": TEST_USERNAME, "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text


def test_auth_status_public_minimal_and_tracks_session(sample_settings):
    settings = _required_settings(sample_settings)
    service, client = _client_for(settings)
    try:
        with client:
            unauth = client.get("/auth/status")
            assert unauth.status_code == 200
            assert unauth.headers.get("cache-control") == "no-store"
            body = unauth.json()
            # 双角色契约增补 role/subject_id/guest_access_enabled（未登录为 null/null/真实布尔）。
            assert set(body) == {
                "auth_required",
                "authenticated",
                "username",
                "role",
                "subject_id",
                "guest_access_enabled",
            }
            assert body == {
                "auth_required": True,
                "authenticated": False,
                "username": None,
                "role": None,
                "subject_id": None,
                "guest_access_enabled": False,
            }
            # 不泄露哈希、口令、用户名或内网配置。
            raw = unauth.text
            assert "pbkdf2" not in raw
            assert TEST_PASSWORD not in raw
            assert TEST_USERNAME not in raw
            assert "admin_password" not in raw

            _login(client)
            authed = client.get("/auth/status")
            assert authed.status_code == 200
            assert authed.json() == {
                "auth_required": True,
                "authenticated": True,
                "username": TEST_USERNAME,
                "role": "admin",
                "subject_id": TEST_USERNAME,
                "guest_access_enabled": False,
            }

            assert client.post("/logout").status_code == 200
            after_logout = client.get("/auth/status")
            assert after_logout.status_code == 200
            assert after_logout.json() == {
                "auth_required": True,
                "authenticated": False,
                "username": None,
                "role": None,
                "subject_id": None,
                "guest_access_enabled": False,
            }
    finally:
        close_service(service)


def test_auth_status_does_not_consume_ask_rate_limit(sample_settings):
    settings = _required_settings(sample_settings, ask_rate_limit=1)
    service, client = _client_for(settings)
    try:
        with client:
            for _ in range(5):
                assert client.get("/auth/status").status_code == 200
            _login(client)
            for _ in range(5):
                assert client.get("/auth/status").json()["authenticated"] is True
            # 问答限流额度仍完整保留给真正的问答请求。
            ask = client.post("/ask", json={"question": "BM25 的 b 参数默认值是多少？"})
            assert ask.status_code == 200, ask.text
    finally:
        close_service(service)


def test_auth_status_auto_mode_without_credentials_is_open(sample_settings):
    # auto + 本机 loopback + 未配置任何管理员凭据 → 关闭认证（免登录兼容）。
    settings = replace(
        sample_settings,
        security_mode="auto",
        admin_password_hash="",
        admin_api_token_hash="",
    )
    service = make_service(settings, llm=FakeLLM())
    try:
        app = api_module.create_app(service=service)
        with TestClient(app) as client:
            status = client.get("/auth/status")
            assert status.status_code == 200
            assert status.json() == {
                "auth_required": False,
                "authenticated": False,
                "username": None,
                "role": None,
                "subject_id": None,
                "guest_access_enabled": False,
            }
            conversations = client.get("/conversations")
            assert conversations.status_code == 200
            # 认证关闭时来源预览也可用（只读、精确匹配）。
            preview = client.get("/sources/preview", params={"source": "alpha.md"})
            assert preview.status_code == 200
            assert preview.json()["source"] == "alpha.md"
    finally:
        close_service(service)


def test_auth_status_disabled_mode_overrides_credentials(sample_settings):
    settings = _required_settings(sample_settings, security_mode="disabled")
    service, client = _client_for(settings)
    try:
        with client:
            status = client.get("/auth/status")
            assert status.status_code == 200
            assert status.json() == {
                "auth_required": False,
                "authenticated": False,
                "username": None,
                "role": None,
                "subject_id": None,
                "guest_access_enabled": False,
            }
    finally:
        close_service(service)


def test_source_preview_requires_login_and_returns_401_json(sample_settings):
    settings = _required_settings(sample_settings)
    service, client = _client_for(settings)
    try:
        with client:
            response = client.get(
                "/sources/preview", params={"source": "alpha.md"}, follow_redirects=False
            )
            assert response.status_code == 401
            assert response.headers.get("content-type", "").startswith("application/json")
            body = response.json()
            assert body["code"] == "AUTH_REQUIRED"
            assert "alpha" not in response.text
    finally:
        close_service(service)


def test_source_preview_returns_real_chunks_and_respects_caps(sample_settings):
    settings = _required_settings(sample_settings)
    service, client = _client_for(settings)
    try:
        with client:
            _login(client)
            response = client.get("/sources/preview", params={"source": "alpha.md"})
            assert response.status_code == 200
            assert response.headers.get("cache-control") == "no-store"
            body = response.json()
            assert body["source"] == "alpha.md"
            assert body["max_chunks"] == 3
            assert body["max_chars"] == 800
            assert body["returned_chunks"] == len(body["chunks"]) <= 3
            assert body["total_chunks"] >= 1
            assert body["returned_chunks"] == min(3, body["total_chunks"])

            expected = [
                doc
                for doc in service.split_docs
                if str(doc.metadata.get("source", "")) == "alpha.md"
            ]
            assert body["total_chunks"] == len(expected)
            joined = ""
            for position, chunk in enumerate(body["chunks"], start=1):
                assert chunk["index"] == position
                assert isinstance(chunk["text"], str) and chunk["text"]
                assert len(chunk["text"]) <= 800
                assert chunk["truncated"] is False
                # 返回的是内存已索引 chunk 的真实前缀，不是编造片段。
                assert expected[position - 1].page_content.startswith(chunk["text"])
                joined += chunk["text"]
            assert "BM25 的 b 参数默认值是 0.75" in joined
            # 不泄露服务端绝对路径。
            assert str(Path.cwd()) not in response.text
    finally:
        close_service(service)


def test_source_preview_caps_long_multi_chunk_note(tmp_path):
    notes_dir = tmp_path / "notes"
    write_notes(
        notes_dir,
        {
            "long-note.md": "".join(
                f"第{i:02d}段：证据链片段唯一标记{i:02d}，用于核对来源预览上限；这一行补充足够长度确保切分出多个 chunk，并且每段内容都能从内存索引中核对。\n\n"
                for i in range(1, 80)
            ),
            "other.md": "另一篇笔记不应混入 long-note 的预览。",
        },
    )
    settings = replace(
        make_test_settings(tmp_path, notes_dir=notes_dir),
        security_mode="required",
        admin_username=TEST_USERNAME,
        admin_password_hash=hash_password(TEST_PASSWORD, iterations=1000),
        chunk_size=500,
        chunk_overlap=40,
    )
    service, client = _client_for(settings)
    try:
        with client:
            _login(client)
            response = client.get("/sources/preview", params={"source": "long-note.md"})
            assert response.status_code == 200
            body = response.json()
            assert body["total_chunks"] > 3
            assert body["returned_chunks"] == 3
            assert len(body["chunks"]) == 3
            assert all(len(chunk["text"]) <= 800 for chunk in body["chunks"])
            assert all("另一篇笔记" not in chunk["text"] for chunk in body["chunks"])
            expected = [
                doc.page_content
                for doc in service.split_docs
                if str(doc.metadata.get("source", "")) == "long-note.md"
            ]
            assert len(expected) == body["total_chunks"]
            for chunk, raw_text in zip(body["chunks"], expected[:3]):
                assert chunk["text"] == raw_text[:800]
                assert chunk["truncated"] is (len(raw_text) > 800)
    finally:
        close_service(service)


def test_source_preview_reads_memory_only_after_notes_removed(tmp_path):
    notes_dir = tmp_path / "notes"
    write_notes(notes_dir, {"memory-only.md": "内存索引片段：即便磁盘笔记被移走，预览也只读内存。"})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir)
    service = make_service(settings, llm=FakeLLM())
    try:
        for path in notes_dir.glob("*.md"):
            path.unlink()
        app = api_module.create_app(service=service)
        with TestClient(app) as client:
            response = client.get(
                "/sources/preview", params={"source": "memory-only.md"}
            )
            assert response.status_code == 200
            body = response.json()
            assert body["returned_chunks"] == 1
            assert "内存索引片段" in body["chunks"][0]["text"]
    finally:
        close_service(service)


def test_source_preview_matches_special_filename_exactly_and_rejects_traversal(
    tmp_path,
):
    notes_dir = tmp_path / "notes"
    write_notes(
        notes_dir,
        {
            "检索 笔记#1.md": "特殊文件名笔记：BM25 的 b 参数默认值是 0.75。",
            "alpha.md": "alpha 内容。",
        },
    )
    settings = replace(
        make_test_settings(tmp_path, notes_dir=notes_dir),
        security_mode="required",
        admin_username=TEST_USERNAME,
        admin_password_hash=hash_password(TEST_PASSWORD, iterations=1000),
    )
    service, client = _client_for(settings)
    try:
        with client:
            _login(client)
            found = client.get("/sources/preview", params={"source": "检索 笔记#1.md"})
            assert found.status_code == 200
            assert found.json()["source"] == "检索 笔记#1.md"
            assert "BM25" in found.json()["chunks"][0]["text"]

            rejected_sources = [
                "",
                "   ",
                "../../etc/passwd",
                "..\\..\\Windows\\win.ini",
                "/etc/passwd",
                "alpha.md/../beta.md",
                "notes/alpha.md",
                "alpha.md ",
                "alpha.md\x00.png",
                "<script>alert(1)</script>",
                "' OR 1=1 --",
                "不存在的来源.md",
                "x" * 300,
            ]
            for source in rejected_sources:
                response = client.get(
                    "/sources/preview", params={"source": source}
                )
                assert response.status_code == 404, (source, response.text)
                assert response.headers.get("content-type", "").startswith(
                    "application/json"
                )
                body = response.json()
                assert body["code"] == "SOURCE_NOT_FOUND"
                assert body["retryable"] is False
                assert "root:" not in response.text
                assert "alpha 内容" not in response.text
                assert "special" not in response.text.lower()

            # 特殊字符来源名在未登录时仍先被认证拦住。
            client.post("/logout")
            blocked = client.get(
                "/sources/preview", params={"source": "检索 笔记#1.md"}
            )
            assert blocked.status_code == 401
    finally:
        close_service(service)


def test_preview_helper_caps_chunks_and_chars_directly():
    class _Doc:
        def __init__(self, source: str, content: str) -> None:
            self.metadata = {"source": source}
            self.page_content = content

    docs = [
        _Doc("a.md", "A" * 2000),
        _Doc("a.md", "B" * 900),
        _Doc("a.md", "C" * 10),
        _Doc("b.md", "不应出现"),
    ]
    payload = preview_source_chunks(docs, "a.md", max_chunks=2, max_chars=800)
    assert payload is not None
    assert payload["total_chunks"] == 3
    assert payload["returned_chunks"] == 2
    assert [c["index"] for c in payload["chunks"]] == [1, 2]
    assert len(payload["chunks"][0]["text"]) == 800
    assert payload["chunks"][0]["truncated"] is True
    assert len(payload["chunks"][1]["text"]) == 800
    assert payload["chunks"][1]["truncated"] is True
    assert preview_source_chunks(docs, "../a.md") is None
    assert preview_source_chunks(docs, "") is None
    assert preview_source_chunks(docs, "a.md\x00") is None
    assert preview_source_chunks([], "a.md") is None


def test_source_preview_does_not_mutate_indexed_docs_or_break_ask(sample_settings):
    settings = _required_settings(sample_settings)
    service, client = _client_for(settings)
    try:
        with client:
            _login(client)
            before = [
                (str(doc.metadata.get("source", "")), doc.page_content)
                for doc in service.split_docs
            ]
            for _ in range(3):
                assert client.get(
                    "/sources/preview", params={"source": "alpha.md"}
                ).status_code == 200
                assert client.get(
                    "/sources/preview", params={"source": "../../etc/passwd"}
                ).status_code == 404
            after = [
                (str(doc.metadata.get("source", "")), doc.page_content)
                for doc in service.split_docs
            ]
            assert before == after
            ask = client.post("/ask", json={"question": "BM25 的 b 参数默认值是多少？"})
            assert ask.status_code == 200
            assert ask.json()["outcome"] in {"answered", "partial_answer", "no_answer"}
    finally:
        close_service(service)
