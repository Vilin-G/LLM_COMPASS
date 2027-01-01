"""Vue 前端生产托管集成测试（docs/CONVERSATION_API.md §6）。

通过 ``create_app(frontend_dist=...)`` 注入 tmp_path 下的模拟 dist，
覆盖 dist 存在/不存在两种根路径行为、``/assets`` 静态资源、``/login``
仍返回原生登录页，以及强制认证下会话 API 的 401 不变。
不依赖仓库内真实 ``frontend/dist`` 是否已构建（CI 后端 job 不构建前端亦通过）。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

import api as api_module
from llm_compass.security import AuthService, hash_password
from tests.helpers import FakeLLM, close_service, make_service

ROOT = Path(__file__).resolve().parent.parent
VUE_MARKER = "VUE_DIST_INDEX_MARKER"
ASSET_MARKER = "vue-asset-marker"
FAVICON_MARKER = "dist-favicon-marker"


def _make_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "fake-dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        f'<!doctype html><title>Vue</title><div id="app">{VUE_MARKER}</div>'
        '<script src="/assets/app.js"></script>',
        encoding="utf-8",
    )
    (dist / "assets" / "app.js").write_text(
        f"console.log({ASSET_MARKER!r});\n", encoding="utf-8"
    )
    (dist / "favicon.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg"><text>{FAVICON_MARKER}</text></svg>',
        encoding="utf-8",
    )
    return dist


def test_vue_dist_served_at_root_assets_and_favicon(tmp_path, sample_settings):
    dist = _make_dist(tmp_path)
    service = make_service(sample_settings, llm=FakeLLM())
    try:
        app = api_module.create_app(service=service, frontend_dist=dist)
        with TestClient(app) as client:
            root = client.get("/")
            assert root.status_code == 200
            assert VUE_MARKER in root.text

            asset = client.get("/assets/app.js")
            assert asset.status_code == 200
            assert ASSET_MARKER in asset.text

            favicon = client.get("/favicon.svg")
            assert favicon.status_code == 200
            assert FAVICON_MARKER in favicon.text
            assert "image/svg" in favicon.headers.get("content-type", "")

            login = client.get("/login")
            assert login.status_code == 200
            assert "管理员登录" in login.text
            assert VUE_MARKER not in login.text
    finally:
        close_service(service)


def test_native_page_fallback_when_dist_missing(tmp_path, sample_settings):
    service = make_service(sample_settings, llm=FakeLLM())
    try:
        app = api_module.create_app(
            service=service, frontend_dist=tmp_path / "no-such-dist"
        )
        with TestClient(app) as client:
            root = client.get("/")
            assert root.status_code == 200
            expected = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
            assert root.text.replace("\r\n", "\n") == expected.replace("\r\n", "\n")
            assert VUE_MARKER not in root.text

            # /assets 未挂载时不可用（无 Vue 构建产物可 served）。
            assert client.get("/assets/app.js").status_code == 404

            login = client.get("/login")
            assert login.status_code == 200
            assert "管理员登录" in login.text
    finally:
        close_service(service)


def test_conversations_still_401_when_auth_enforced_with_dist(tmp_path, sample_settings):
    dist = _make_dist(tmp_path)
    password = "frontend-serving-auth-password-42"
    settings = replace(
        sample_settings,
        security_mode="required",
        admin_username="owner",
        admin_password_hash=hash_password(password, iterations=1000),
    )
    service = make_service(settings, llm=FakeLLM())
    app = api_module.create_app(
        service=service,
        auth_service=AuthService(settings),
        frontend_dist=dist,
    )
    try:
        with TestClient(app, follow_redirects=False) as client:
            conversations = client.get("/conversations")
            assert conversations.status_code == 401
            assert conversations.json()["code"] == "AUTH_REQUIRED"

            # Vue 构建产物就绪时：未登录访问根路径直接拿到 SPA 壳（浏览器内渲染全屏登录视图），
            # 不再 302 到旧 HTML 登录页；/assets 与 /favicon.svg 公开以便登录页离线渲染。
            root = client.get("/")
            assert root.status_code == 200
            assert VUE_MARKER in root.text
            asset_public = client.get("/assets/app.js")
            assert asset_public.status_code == 200
            assert ASSET_MARKER in asset_public.text

            # favicon.svg 为公开静态小文件：未登录也可取。
            favicon = client.get("/favicon.svg")
            assert favicon.status_code == 200
            assert FAVICON_MARKER in favicon.text

            login_page = client.get("/login")
            assert login_page.status_code == 200
            assert "管理员登录" in login_page.text

            login = client.post(
                "/login", json={"username": "owner", "password": password}
            )
            assert login.status_code == 200

            assert VUE_MARKER in client.get("/").text
            asset = client.get("/assets/app.js")
            assert asset.status_code == 200
            assert ASSET_MARKER in asset.text
            # 未登录仍不能访问 API 面；非公开 GET 页面仍跳登录页。
            after_login_root = client.get("/")
            assert after_login_root.status_code == 200

            # 其他未公开页面GET保持跳登录页语义。
            client.cookies.clear()
            debug = client.get("/debug")
            assert debug.status_code == 302
            assert debug.headers["location"].startswith("/login?next=")
    finally:
        close_service(service)
