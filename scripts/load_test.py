"""20 并发压测脚本（标准库实现，无额外依赖）。

对正在运行的服务（本地 uvicorn 或 Docker 容器）执行固定并发请求，
先预热再测量，输出机器可读 JSON（延迟分位、吞吐、错误率、HTTP 与
业务错误分布、机器与 commit 信息）。

    python scripts/load_test.py --base-url http://127.0.0.1:8000 \
        --concurrency 20 --requests 200 --warmup 40 \
        --output eval/results/phase3_load_test.json

故障注入场景（需 fake provider 开启 admin，见 scripts/fake_provider.py）：
先让 chat 端点返回有限次 429，再跑测量流量，结束后清除故障并校验恢复：

    python scripts/load_test.py --scenario fault429 \
        --fake-admin-url http://127.0.0.1:8765 --fault-times 40 ...

注意：测 fake provider 时测的是本服务吞吐与韧性边界，
不是真实模型端到端性能，也不能推算真实模型单次调用成本。
结果 JSON 中 provider_label 会明确标注被测 provider 类型。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_QUESTIONS = [
    "BM25 的 b 参数默认值是多少？",
    "Chroma 默认距离函数是什么？",
    "什么是 RRF 融合？",
    "LangGraph 的 Reducer 是什么？",
    "你好",
]


def percentile(sorted_values: list[float], pct: float) -> float:
    """最近秩分位数（nearest-rank），空列表返回 0。"""

    if not sorted_values:
        return 0.0
    rank = math.ceil(pct / 100.0 * len(sorted_values))
    index = min(max(rank - 1, 0), len(sorted_values) - 1)
    return sorted_values[index]


def summarize(rows: list[dict[str, Any]], elapsed_seconds: float) -> dict[str, Any]:
    latencies = sorted(row["duration_ms"] for row in rows)
    by_status: dict[str, int] = {}
    by_code: dict[str, int] = {}
    errors = 0
    for row in rows:
        by_status[str(row["http_status"])] = by_status.get(str(row["http_status"]), 0) + 1
        by_code[row["code"]] = by_code.get(row["code"], 0) + 1
        if row["http_status"] == 0 or row["http_status"] >= 400:
            errors += 1
    total = len(rows)
    return {
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 6) if total else 0.0,
        "duration_seconds": round(elapsed_seconds, 3),
        "throughput_rps": round(total / elapsed_seconds, 3) if elapsed_seconds > 0 else 0.0,
        "latency_ms": {
            "avg": round(sum(latencies) / total, 3) if total else 0.0,
            "p50": round(percentile(latencies, 50), 3),
            "p95": round(percentile(latencies, 95), 3),
            "p99": round(percentile(latencies, 99), 3),
            "max": round(latencies[-1], 3) if latencies else 0.0,
        },
        "by_http_status": dict(sorted(by_status.items())),
        "by_code": dict(sorted(by_code.items())),
    }


def _post_json(url: str, payload: dict[str, Any], timeout: float, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request_headers = {"Content-Type": "application/json"}
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=request_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body) if body else {}
        except json.JSONDecodeError:
            parsed = {"code": f"HTTP_{exc.code}_UNPARSEABLE"}
        return exc.code, parsed


def _get_json(url: str, timeout: float) -> tuple[int, dict[str, Any]]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body) if body else {}
        except json.JSONDecodeError:
            parsed = {}
        return exc.code, parsed


def run_phase(
    base_url: str,
    *,
    phase: str,
    total: int,
    concurrency: int,
    questions: list[str],
    timeout: float,
    auth_headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    def one(index: int) -> dict[str, Any]:
        question = questions[index % len(questions)]
        started = time.perf_counter()
        request_id = f"load-{phase}-{index}"
        try:
            headers = {"X-Request-ID": request_id}
            if auth_headers:
                headers.update(auth_headers)
            status, body = _post_json(
                f"{base_url}/ask",
                {"question": question},
                timeout,
                headers=headers,
            )
            code = str(body.get("code") or (f"HTTP_{status}" if status != 200 else "OK"))
            return {
                "index": index,
                "http_status": status,
                "code": code,
                "duration_ms": (time.perf_counter() - started) * 1000.0,
                "request_id": request_id,
            }
        except (TimeoutError, socket.timeout):
            return {
                "index": index,
                "http_status": 0,
                "code": "CLIENT_TIMEOUT",
                "duration_ms": (time.perf_counter() - started) * 1000.0,
                "request_id": request_id,
            }
        except urllib.error.URLError as exc:
            reason = exc.reason
            code = "CLIENT_TIMEOUT" if isinstance(reason, (TimeoutError, socket.timeout)) else "CLIENT_ERROR"
            return {
                "index": index,
                "http_status": 0,
                "code": code,
                "duration_ms": (time.perf_counter() - started) * 1000.0,
                "request_id": request_id,
            }

    started_all = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        rows = list(pool.map(one, range(total)))
    elapsed = time.perf_counter() - started_all
    return summarize(rows, elapsed), rows


def _git_info() -> dict[str, Any]:
    info: dict[str, Any] = {"commit": None, "dirty": None}
    # 调用方环境可能注入不完整的 GIT_CONFIG_*（缺 KEY 时 git 直接报错），记录元数据前先清除。
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG")}
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False, env=env
        )
        if commit.returncode == 0:
            info["commit"] = commit.stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True, timeout=10, check=False, env=env
        )
        if status.returncode == 0:
            info["dirty"] = bool(status.stdout.strip())
    except Exception:  # noqa: BLE001 - 压测脚本不依赖 git 存在
        pass
    return info


def machine_info() -> dict[str, Any]:
    docker_version = None
    try:
        out = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if out.returncode == 0:
            docker_version = out.stdout.strip() or None
    except Exception:  # noqa: BLE001
        pass
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "python_version": platform.python_version(),
        "docker_server_version": docker_version,
    }


def set_fake_fault(admin_url: str, payload: dict[str, Any], timeout: float) -> None:
    status, body = _post_json(f"{admin_url}/__admin/faults", payload, timeout)
    if status != 200:
        raise RuntimeError(f"设置 fake provider 故障失败 HTTP {status}: {body}")


def reset_fake(admin_url: str, timeout: float) -> None:
    status, body = _post_json(f"{admin_url}/__admin/reset", {}, timeout)
    if status != 200:
        raise RuntimeError(f"重置 fake provider 故障失败 HTTP {status}: {body}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Compass 20 并发压测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--requests", type=int, default=200, help="测量阶段请求总数")
    parser.add_argument("--warmup", type=int, default=40, help="预热请求数（不计入结果）")
    parser.add_argument("--timeout", type=float, default=30.0, help="单请求客户端超时（秒）")
    parser.add_argument("--scenario", choices=["normal", "fault429"], default="normal")
    parser.add_argument("--fake-admin-url", default="", help="fault429 场景必填，如 http://127.0.0.1:8765")
    parser.add_argument("--fault-times", type=int, default=40)
    parser.add_argument("--provider-label", default="fake deterministic provider（本地演示，非真实模型端到端性能）")
    parser.add_argument("--output", default="")
    parser.add_argument("--api-token", default="", help="API bearer token（或环境变量 LLM_COMPASS_API_TOKEN）；token 不写入结果文件")
    parser.add_argument("--cookie", default="", help='会话 Cookie，如 "llm_compass_session=..."（或环境变量 LLM_COMPASS_SESSION_COOKIE）；不写入结果文件')
    parser.add_argument("--questions", nargs="*", default=None)
    parser.add_argument("--fail-on-error-rate", type=float, default=None, help="错误率超过该值时退出码 1（fault 场景默认不设）")
    args = parser.parse_args(argv)
    if args.concurrency < 1:
        parser.error("--concurrency 必须 >= 1")
    if args.scenario == "fault429" and not args.fake_admin_url:
        parser.error("--scenario fault429 需要 --fake-admin-url")

    base_url = args.base_url.rstrip("/")
    # 认证口径（第五阶段 B）：优先显式参数，其次本机环境变量；凭据只用于
    # 本次请求头，不打印、不写结果 JSON。无认证（本机 loopback disabled
    # 模式）时两项皆空，行为与旧版一致。
    auth_headers: dict[str, str] = {}
    api_token = args.api_token or os.getenv("LLM_COMPASS_API_TOKEN", "")
    cookie = args.cookie or os.getenv("LLM_COMPASS_SESSION_COOKIE", "")
    if api_token:
        auth_headers["Authorization"] = f"Bearer {api_token}"
    elif cookie:
        auth_headers["Cookie"] = cookie if "llm_compass_session=" in cookie else f"llm_compass_session={cookie}"
    questions = args.questions or DEFAULT_QUESTIONS
    ready_status, ready_body = _get_json(f"{base_url}/readyz", args.timeout)
    print(f"readyz: HTTP {ready_status} {json.dumps(ready_body, ensure_ascii=False)[:300]}")
    if ready_status != 200:
        print("服务未就绪（/readyz 非 200），中止压测。", file=sys.stderr)
        return 2

    warmup_summary: dict[str, Any] | None = None
    if args.warmup > 0:
        warmup_summary, _ = run_phase(
            base_url, phase="warmup", total=args.warmup,
            concurrency=args.concurrency, questions=questions, timeout=args.timeout,
            auth_headers=auth_headers,
        )
        print(f"warmup: {json.dumps(warmup_summary, ensure_ascii=False)}")

    fault_spec: dict[str, Any] | None = None
    if args.scenario == "fault429":
        reset_fake(args.fake_admin_url, args.timeout)
        fault_spec = {"mode": "status", "status": 429, "times": args.fault_times, "delay_seconds": 0}
        set_fake_fault(args.fake_admin_url, {"chat": fault_spec}, args.timeout)
        print(f"已注入 chat 429 x{args.fault_times}（fake provider，前端/服务端按配置有限重试）")

    try:
        measured_summary, _rows = run_phase(
            base_url, phase=args.scenario, total=args.requests,
            concurrency=args.concurrency, questions=questions, timeout=args.timeout,
            auth_headers=auth_headers,
        )
    finally:
        if args.scenario == "fault429":
            reset_fake(args.fake_admin_url, args.timeout)
    print(f"measured: {json.dumps(measured_summary, ensure_ascii=False)}")

    recovery: dict[str, Any] | None = None
    if args.scenario == "fault429":
        recovery_total = 20
        recovery_summary, _ = run_phase(
            base_url, phase="recovery", total=recovery_total,
            concurrency=min(args.concurrency, recovery_total),
            questions=questions, timeout=args.timeout, auth_headers=auth_headers,
        )
        recovery = {**recovery_summary, "recovered": recovery_summary["errors"] == 0}
        print(f"recovery: {json.dumps(recovery, ensure_ascii=False)}")

    fake_state: dict[str, Any] | None = None
    if args.fake_admin_url:
        state_status, state_body = _get_json(f"{args.fake_admin_url}/__admin/state", args.timeout)
        if state_status == 200:
            fake_state = state_body

    result: dict[str, Any] = {
        "schema_version": "phase3-load-test/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scenario": args.scenario,
        "provider_label": args.provider_label,
        "note": "fake provider 结果只代表服务吞吐/韧性边界，不是真实模型端到端性能或单次真实模型成本。",
        "base_url": base_url,
        "auth_mode": "bearer" if api_token else ("cookie" if cookie else "none"),
        "concurrency": args.concurrency,
        "warmup_requests": args.warmup,
        "measured_requests": args.requests,
        "client_timeout_seconds": args.timeout,
        "fault_spec": fault_spec,
        "git": _git_info(),
        "machine": machine_info(),
        "warmup": warmup_summary,
        "measured": measured_summary,
        "recovery": recovery,
        "fake_provider_state_after": fake_state,
    }

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果已写入 {output_path}")

    lat = measured_summary["latency_ms"]
    print(
        f"\n[{'/'.join(map(str, [args.scenario]))}] concurrency={args.concurrency} "
        f"requests={measured_summary['requests']} rps={measured_summary['throughput_rps']} "
        f"avg={lat['avg']}ms p50={lat['p50']}ms p95={lat['p95']}ms p99={lat['p99']}ms max={lat['max']}ms "
        f"errors={measured_summary['errors']} ({measured_summary['error_rate']:.2%})"
    )
    print(f"by_http_status={measured_summary['by_http_status']} by_code={measured_summary['by_code']}")

    if recovery is not None and not recovery["recovered"]:
        print("故障清除后恢复校验失败：仍有错误请求。", file=sys.stderr)
        return 1
    if args.fail_on_error_rate is not None and measured_summary["error_rate"] > args.fail_on_error_rate:
        print(f"错误率 {measured_summary['error_rate']} 超过阈值 {args.fail_on_error_rate}。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

