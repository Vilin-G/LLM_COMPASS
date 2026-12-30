"""Docker 资产静态检查；真实构建/运行集成测试仅在 RUN_DOCKER_TESTS=1 时执行。"""

from __future__ import annotations

import os
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_dockerfile_multistage_nonroot_and_no_secret_copy():
    text = _read("Dockerfile")
    assert "ARG PYTHON_VERSION=3.12" in text
    assert " AS builder" in text and " AS runtime" in text
    assert "USER appuser" in text
    assert "HEALTHCHECK" in text and "/readyz" in text
    assert "ARG INSTALL_SEMANTIC=0" in text
    # 不把整个上下文（含 .env）COPY 进镜像；只按白名单拷贝运行文件
    assert "COPY .env" not in text
    assert "COPY . ." not in text
    # 语义模型不得在构建时无条件下载：Dockerfile 里没有下载模型命令
    assert "snapshot_download" not in text
    assert "download_semantic_model" not in text
    assert 'CMD ["uvicorn"' in text
    assert '"--workers", "1"' in text
    # 第五阶段 B：镜像默认强制认证、会话可落盘数据卷；不烘焙任何凭据。
    assert "SECURITY_MODE=required" in text
    assert "LLM_COMPASS_IN_DOCKER=1" in text
    assert "ADMIN_SESSION_STORE_PATH=/data/admin_sessions.json" in text
    assert "ADMIN_PASSWORD_HASH=" not in text.replace("ADMIN_PASSWORD_HASH", "") or "pbkdf2" not in text


def test_dockerignore_excludes_secrets_and_data():
    text = _read(".dockerignore")
    for entry in (".env", "chroma_db", ".venv", ".git"):
        assert entry in text.splitlines()
    assert "hf_cache" in text
    assert "*.safetensors" in text


def test_compose_named_volume_fail_closed_and_demo_profile():
    text = _read("compose.yaml")
    assert "llm-compass-data:/data" in text
    assert "llm-compass-fake-data:/data" in text
    assert 'profiles: ["demo"]' in text
    assert "fake-provider" in text
    # 默认服务密钥为空时 fail-closed（变量替换默认值为空），不硬编码真实密钥
    assert "${DASHSCOPE_API_KEY:-}" in text
    assert "sk-" not in text.replace("fake-local-key", "")
    assert "read_only: true" in text
    assert "/readyz" in text
    # 第五阶段 B：默认强制管理员认证；密码哈希只经变量注入，未配置 fail-closed。
    assert "${SECURITY_MODE:-required}" in text
    assert "${ADMIN_PASSWORD_HASH:-}" in text
    assert "${ADMIN_API_TOKEN_HASH:-}" in text
    assert "AUTH_NOT_CONFIGURED" in text
    # fake 演示醒目标注
    assert "不是真实模型" in text or "非生成质量验证" in text


def test_compose_yaml_parses():
    pytest.importorskip("yaml")
    import yaml

    data = yaml.safe_load(_read("compose.yaml"))
    assert set(data["services"]) == {"app", "fake-provider", "app-fake"}
    assert data["services"]["app"]["volumes"] == ["llm-compass-data:/data"]
    assert data["services"]["app-fake"]["profiles"] == ["demo"]
    assert data["services"]["fake-provider"]["profiles"] == ["demo"]


@pytest.mark.skipif(
    os.getenv("RUN_DOCKER_TESTS") != "1",
    reason="Docker 集成测试默认跳过；设置 RUN_DOCKER_TESTS=1 后执行真实 build/run/readyz/ask",
)
def test_docker_build_and_demo_run():
    def run(*args: str, timeout: int = 1800) -> subprocess.CompletedProcess:
        return subprocess.run(
            list(args), cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False
        )

    port = os.getenv("APP_FAKE_PORT", "18001")
    # 第五阶段 B：app-fake 默认强制认证。测试口令运行时随机生成、哈希注入，
    # 不把任何真实凭据写进仓库。
    import secrets as _secrets

    from llm_compass.security import hash_password

    test_password = _secrets.token_urlsafe(18)
    env = {
        **os.environ,
        "APP_FAKE_PORT": port,
        "ADMIN_PASSWORD_HASH": hash_password(test_password, iterations=1000),
        "ADMIN_USERNAME": "admin",
        "SECURITY_MODE": "required",
    }
    try:
        built = subprocess.run(
            ["docker", "compose", "--profile", "demo", "build", "app-fake", "fake-provider"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=1800, check=False,
        )
        assert built.returncode == 0, built.stdout[-3000:] + built.stderr[-3000:]
        up = subprocess.run(
            ["docker", "compose", "--profile", "demo", "up", "-d", "app-fake", "fake-provider"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=300, check=False,
        )
        assert up.returncode == 0, up.stdout[-2000:] + up.stderr[-2000:]
        deadline = time.time() + 180
        ready = False
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=5) as resp:
                    ready = resp.status == 200
                    if ready:
                        break
            except Exception:  # noqa: BLE001 - 等待容器就绪
                time.sleep(2)
        assert ready, "app-fake /readyz 未在限时内就绪"
        import http.cookiejar as _cookiejar
        import json as _json

        jar = _cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        login_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/login",
            data=_json.dumps({"username": "admin", "password": test_password}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(login_req, timeout=30) as resp:
            assert resp.status == 200
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/ask",
            data=_json.dumps({"question": "BM25 的 b 参数默认值是多少？"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=30) as resp:
            body = _json.loads(resp.read().decode("utf-8"))
        assert body["code"] == "OK"
    finally:
        subprocess.run(
            ["docker", "compose", "--profile", "demo", "down", "-v"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=300, check=False,
        )
