"""第五阶段最终联调：强制认证全链路验收（真实 uvicorn + fake provider）。

流程：未登录 401 → 错误密码 401 → 登录 200 → 正常 ask 200（Cookie 与独立
API bearer 各一次）→ 测试小阈值限流 429 + Retry-After → 等待窗口恢复 200 →
logout 后旧 session 401。生产限流默认值不变：脚本只在被测子进程的进程环境
里把 ASK_RATE_LIMIT/ASK_RATE_WINDOW_SECONDS 调小（3 次/10s，均为配置下限）。

临时管理员密码与 API token 由本脚本运行时随机生成，只以哈希形式注入子进程
环境；明文不写文件、不进结果、不打印。索引/会话/审计均写临时目录并清理。
结果 JSON 只含状态码、错误码、Retry-After 与布尔断言。
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from llm_compass.security import generate_api_token, hash_api_token, hash_password  # noqa: E402


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _request(port: int, method: str, path: str, body: dict | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, dict, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    conn.request(method, path, body=payload, headers=headers or {})
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", errors="replace")
    hdrs = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        data = {"_raw_len": len(raw)}
    return resp.status, data, hdrs


def _wait_ready(port: int, proc: subprocess.Popen, timeout: float = 120.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"uvicorn 子进程提前退出，returncode={proc.returncode}")
        try:
            status, _, _ = _request(port, "GET", "/livez")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError("uvicorn 子进程 /livez 在限时内未就绪")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="eval/results/phase5_final_auth_check.json")
    parser.add_argument("--ask-limit", type=int, default=3, help="测试进程问答限流阈值（默认 3）")
    parser.add_argument("--ask-window", type=int, default=10, help="测试进程窗口秒数（配置下限 10）")
    args = parser.parse_args()

    password = secrets.token_urlsafe(24)
    api_token = generate_api_token()
    username = "admin"
    tmp = Path(tempfile.mkdtemp(prefix="phase5-final-auth-"))
    fake_port = _free_port()
    app_port = _free_port()
    env = {
        **os.environ,
        "DASHSCOPE_API_KEY": "test-key",
        "DASHSCOPE_BASE_URL": f"http://127.0.0.1:{fake_port}/v1",
        "CHAT_MODEL": "fake-chat",
        "EMBEDDING_MODEL": "fake-embedding",
        "EMBEDDING_BACKEND": "provider",
        "CHROMA_DIR": str(tmp / "chroma"),
        "SECURITY_MODE": "required",
        "ADMIN_USERNAME": username,
        "ADMIN_PASSWORD_HASH": hash_password(password),
        "ADMIN_API_TOKEN_HASH": hash_api_token(api_token),
        "ASK_RATE_LIMIT": str(args.ask_limit),
        "ASK_RATE_WINDOW_SECONDS": str(args.ask_window),
        "ADMIN_SESSION_STORE_PATH": str(tmp / "sessions.json"),
        "AUTH_AUDIT_LOG_PATH": str(tmp / "audit.jsonl"),
        "LOG_LEVEL": "WARNING",
    }
    # 避免子进程继承到真实凭据变量造成串扰（fake 链路不需要）。
    for name in ("OPENAI_API_KEY", "LLM_API_KEY", "DASHSCOPE_API_KEY_REAL"):
        env.pop(name, None)

    procs: list[subprocess.Popen] = []
    steps: list[dict] = []

    def record(step: str, expected: str, status: int, data: dict, hdrs: dict, extra: dict | None = None) -> None:
        entry = {
            "step": step,
            "expected": expected,
            "http_status": status,
            "code": data.get("code"),
            "retry_after": hdrs.get("retry-after"),
        }
        if extra:
            entry.update(extra)
        steps.append(entry)
        print(f"[{status}] {step}: code={entry['code']} retry_after={entry['retry_after']}", flush=True)

    try:
        fake = subprocess.Popen(
            [sys.executable, "scripts/fake_provider.py", "--port", str(fake_port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        procs.append(fake)
        time.sleep(1.5)
        app = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "api:app", "--host", "127.0.0.1", "--port", str(app_port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        procs.append(app)
        _wait_ready(app_port, app)

        question = {"question": "BM25 的 b 参数默认值是多少？"}
        json_h = {"Content-Type": "application/json"}

        s, d, h = _request(app_port, "POST", "/ask", question, json_h)
        record("unauthenticated_ask", "401 AUTH_REQUIRED", s, d, h)

        s, d, h = _request(app_port, "POST", "/login", {"username": username, "password": "wrong-password-value"}, json_h)
        record("login_wrong_password", "401 AUTH_FAILED", s, d, h,
               {"response_leaks_password": "wrong-password-value" in json.dumps(d, ensure_ascii=False)})

        s, d, h = _request(app_port, "POST", "/login", {"username": username, "password": password}, json_h)
        set_cookie = h.get("set-cookie", "")
        cookie_pair = set_cookie.split(";")[0] if set_cookie else ""
        record("login_ok", "200 + HttpOnly/SameSite=Lax cookie", s, d, h, {
            "cookie_present": bool(cookie_pair),
            "cookie_httponly": "httponly" in set_cookie.lower(),
            "cookie_samesite_lax": "samesite=lax" in set_cookie.lower(),
        })

        cookie_h = {**json_h, "Cookie": cookie_pair}
        bearer_h = {**json_h, "Authorization": f"Bearer {api_token}"}

        s, d, h = _request(app_port, "POST", "/ask", question, cookie_h)
        record("ask_cookie_1", "200 OK", s, d, h, {"outcome": d.get("outcome")})

        s, d, h = _request(app_port, "POST", "/ask", {"question": "什么是 reducer"}, bearer_h)
        record("ask_bearer_token", "200 OK（独立 API token，与密码无关）", s, d, h, {"outcome": d.get("outcome")})

        s, d, h = _request(app_port, "POST", "/ask", question, cookie_h)
        record("ask_cookie_2_at_limit", "200 OK（第 3 次，等于测试阈值）", s, d, h)

        s, d, h = _request(app_port, "POST", "/ask", question, cookie_h)
        retry_after = h.get("retry-after")
        record("ask_over_limit", "429 REQUEST_RATE_LIMITED + Retry-After", s, d, h)

        wait_s = (int(retry_after) + 2) if retry_after and retry_after.isdigit() else args.ask_window + 2
        print(f"等待 {wait_s}s 窗口恢复…", flush=True)
        time.sleep(wait_s)
        s, d, h = _request(app_port, "POST", "/ask", question, cookie_h)
        record("ask_after_window", "200 OK（窗口过期恢复）", s, d, h)

        s, d, h = _request(app_port, "POST", "/logout", None, {"Cookie": cookie_pair})
        record("logout", "200", s, d, h)

        s, d, h = _request(app_port, "POST", "/ask", question, cookie_h)
        record("ask_with_revoked_cookie", "401 AUTH_REQUIRED（服务端已撤销）", s, d, h)

        audit_path = tmp / "audit.jsonl"
        audit_text = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        leaks = {
            "password_in_audit": password in audit_text,
            "api_token_in_audit": api_token in audit_text,
            "question_in_audit": "BM25 的 b 参数" in audit_text,
        }
        events = []
        for line in audit_text.splitlines():
            try:
                events.append(json.loads(line).get("event"))
            except json.JSONDecodeError:
                pass
        record("audit_log", "含 login/logout/rate_limit 事件且不含秘密/正文", 200, {}, {}, {
            "events": sorted({e for e in events if e}),
            "leaks": leaks,
        })
    finally:
        for proc in reversed(procs):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    def ok(step: str, status: int, code: str | None = None) -> bool:
        for e in steps:
            if e["step"] == step:
                return e["http_status"] == status and (code is None or e["code"] == code)
        return False

    passed = (
        ok("unauthenticated_ask", 401, "AUTH_REQUIRED")
        and ok("login_wrong_password", 401, "AUTH_FAILED")
        and ok("login_ok", 200)
        and ok("ask_cookie_1", 200, "OK")
        and ok("ask_bearer_token", 200, "OK")
        and ok("ask_cookie_2_at_limit", 200, "OK")
        and ok("ask_over_limit", 429, "REQUEST_RATE_LIMITED")
        and ok("ask_after_window", 200, "OK")
        and ok("logout", 200)
        and ok("ask_with_revoked_cookie", 401, "AUTH_REQUIRED")
    )
    result = {
        "schema": "llm-compass-phase5-final-auth-check-v1",
        "backend": "fake provider（仅验证认证链路，非真实模型效果）",
        "security_mode": "required",
        "production_defaults_unchanged": {"ASK_RATE_LIMIT": 300, "ASK_RATE_WINDOW_SECONDS": 60},
        "test_process_only": {"ASK_RATE_LIMIT": args.ask_limit, "ASK_RATE_WINDOW_SECONDS": args.ask_window},
        "steps": steps,
        "passed": passed,
        "credentials": "运行时随机生成，未写入结果/日志/仓库",
    }
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"passed={passed} -> {out}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
