"""第五阶段最终联调：认证后端到端 fake 链路 20 并发小压测。

在 SECURITY_MODE=required 的真实 uvicorn 服务上，用本机 fake provider
（deterministic，非真实模型）以独立 API bearer token 做 20 并发压测，
验证 B 阶段默认问答限流未被破坏、且高测试阈值下链路稳定。
生产限流默认值（300 次/60s）不改：仅被测子进程把 ASK_RATE_LIMIT 调高，
API_MAX_CONCURRENT_REQUESTS=64 避免把背压上限误测为吞吐瓶颈。
结果只代表 fake 服务链路，绝不代表真实 LLM QPS；不对真实付费模型压测。
临时凭据只以哈希注入子进程，明文不落盘、不打印（load_test 本身也不写 token）。
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from llm_compass.security import generate_api_token, hash_api_token, hash_password  # noqa: E402
from scripts.load_test import main as load_test_main  # noqa: E402


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(port: int, proc: subprocess.Popen, timeout: float = 180.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"uvicorn 子进程提前退出，returncode={proc.returncode}")
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/livez")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            if resp.status == 200:
                return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError("uvicorn 子进程 /livez 在限时内未就绪")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="eval/results/phase5_final_load_check.json")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=20)
    args = parser.parse_args()

    api_token = generate_api_token()
    tmp = Path(tempfile.mkdtemp(prefix="phase5-final-load-"))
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
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD_HASH": hash_password("load-check-only-password-42"),
        "ADMIN_API_TOKEN_HASH": hash_api_token(api_token),
        "ASK_RATE_LIMIT": "100000",
        "ASK_RATE_WINDOW_SECONDS": "60",
        "API_MAX_CONCURRENT_REQUESTS": "64",
        "ADMIN_SESSION_STORE_PATH": str(tmp / "sessions.json"),
        "LOG_LEVEL": "WARNING",
    }
    for name in ("OPENAI_API_KEY", "LLM_API_KEY"):
        env.pop(name, None)

    procs: list[subprocess.Popen] = []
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

        rc = load_test_main([
            "--base-url", f"http://127.0.0.1:{app_port}",
            "--api-token", api_token,
            "--concurrency", str(args.concurrency),
            "--requests", str(args.requests),
            "--warmup", str(args.warmup),
            "--output", args.out,
            "--provider-label", "fake deterministic provider（本地演示，非真实模型端到端性能）",
        ])
    finally:
        for proc in reversed(procs):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    out = ROOT / args.out
    summary = {}
    if out.exists():
        payload = json.loads(out.read_text(encoding="utf-8"))
        summary = payload.get("summary") or payload.get("measurement") or {}
    print(f"load_test rc={rc} summary_keys={sorted(summary)[:12] if isinstance(summary, dict) else type(summary)}")
    return int(rc or 0)


if __name__ == "__main__":
    raise SystemExit(main())
