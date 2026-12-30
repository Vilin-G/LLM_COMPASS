"""本地 OpenAI 兼容 fake provider，用于无密钥端到端冒烟测试。

只实现本项目用到的两个接口：
    POST /v1/embeddings
    POST /v1/chat/completions
嵌入使用与离线评测一致的确定性哈希函数；聊天回答根据提示词类型返回
固定的路由/评估/回答文本。它不是模型服务，只用于验证 HTTP 客户端、
检索、LangGraph 与 CLI/API 完整链路。

用法：
    python scripts/fake_provider.py --port 8765
    # 另开终端设置：
    # DASHSCOPE_BASE_URL=http://127.0.0.1:8765/v1
    # DASHSCOPE_API_KEY=test-key
    # CHAT_MODEL=fake-chat
    # EMBEDDING_MODEL=fake-embedding

故障注入（仅此本地 fake 进程；生产 API 没有任何故障开关）：
    环境变量 FAKE_PROVIDER_FAULT_CHAT / FAKE_PROVIDER_FAULT_EMBEDDING，
    或命令行 --fault-chat / --fault-embedding，格式：
        status:<code>[:<times>[:<delay_seconds>]]   如 status:429:3
        delay:<seconds>[:<times>]                  如 delay:2:5
        drop[:<times>]                             直接断开连接
    times 省略或 -1 表示不限次（需用 admin/reset 或重启恢复），
    times 用尽后自动恢复正常（flaky → ok）。
    常态延迟：FAKE_PROVIDER_CHAT_DELAY_SECONDS / --chat-delay。
    运行时控制 POST /__admin/faults、GET /__admin/state、POST /__admin/reset
    仅在 --enable-admin 或 FAKE_PROVIDER_ENABLE_ADMIN=1 时可用，默认 403。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.offline import DeterministicHashEmbeddings  # noqa: E402


@dataclass
class FaultSpec:
    """单端点故障规格：mode=status|delay|drop；remaining=-1 表示不限次，0 表示耗尽。"""

    mode: str = "none"
    status: int = 500
    remaining: int = 0
    delay_seconds: float = 0.0
    message: str = "injected fault"

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "status": self.status,
            "remaining": self.remaining,
            "delay_seconds": self.delay_seconds,
            "message": self.message,
        }


def parse_fault_spec(raw: Any) -> FaultSpec:
    """解析故障规格（dict / 环境变量字符串）；格式见模块 docstring。"""

    if raw is None or raw == "" or raw == "none":
        return FaultSpec()
    if isinstance(raw, FaultSpec):
        return replace(raw)
    if isinstance(raw, int):
        return FaultSpec(mode="status", status=raw, remaining=-1)
    if isinstance(raw, dict):
        mode = str(raw.get("mode", "status")).lower()
        times = raw.get("times", raw.get("fail_times", raw.get("remaining", -1)))
        return FaultSpec(
            mode=mode,
            status=int(raw.get("status", 500)),
            remaining=int(times),
            delay_seconds=float(raw.get("delay_seconds", raw.get("delay", 0.0))),
            message=str(raw.get("message", "injected fault")),
        )
    if isinstance(raw, str):
        parts = raw.split(":")
        head = parts[0].strip().lower()
        if head.isdigit():
            return FaultSpec(mode="status", status=int(head), remaining=-1)
        if head == "status" and len(parts) >= 2:
            return FaultSpec(
                mode="status",
                status=int(parts[1]),
                remaining=int(parts[2]) if len(parts) > 2 and parts[2] else -1,
                delay_seconds=float(parts[3]) if len(parts) > 3 and parts[3] else 0.0,
            )
        if head == "delay" and len(parts) >= 2:
            return FaultSpec(
                mode="delay",
                delay_seconds=float(parts[1]),
                remaining=int(parts[2]) if len(parts) > 2 and parts[2] else -1,
            )
        if head == "drop":
            return FaultSpec(
                mode="drop",
                remaining=int(parts[1]) if len(parts) > 1 and parts[1] else -1,
            )
    raise ValueError(f"无法解析故障规格: {raw!r}")


def _env_float(name: str, default: float = 0.0) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


class FakeProviderState:
    def __init__(self) -> None:
        self.embeddings = DeterministicHashEmbeddings(dimension=256)
        self.lock = threading.Lock()
        self.chat_calls = 0
        self.embedding_calls = 0
        self.fault_hits = {"chat": 0, "embedding": 0}
        self.admin_enabled = False
        self.chat_delay_seconds = _env_float("FAKE_PROVIDER_CHAT_DELAY_SECONDS")
        self.embedding_delay_seconds = _env_float("FAKE_PROVIDER_EMBEDDING_DELAY_SECONDS")
        self.chat_fault = parse_fault_spec(os.getenv("FAKE_PROVIDER_FAULT_CHAT", ""))
        self.embedding_fault = parse_fault_spec(os.getenv("FAKE_PROVIDER_FAULT_EMBEDDING", ""))

    def consume_fault(self, kind: str) -> FaultSpec | None:
        """取一次故障（次数耗尽自动恢复为正常响应）；无故障返回 None。"""

        with self.lock:
            spec = self.chat_fault if kind == "chat" else self.embedding_fault
            if spec.mode == "none" or spec.remaining == 0:
                return None
            if spec.remaining > 0:
                spec.remaining -= 1
            self.fault_hits[kind] += 1
            return replace(spec)

    def set_faults(self, *, chat: Any = ..., embedding: Any = ...) -> None:
        with self.lock:
            if chat is not ...:
                self.chat_fault = parse_fault_spec(chat)
            if embedding is not ...:
                self.embedding_fault = parse_fault_spec(embedding)

    def reset(self) -> None:
        with self.lock:
            self.chat_calls = 0
            self.embedding_calls = 0
            self.fault_hits = {"chat": 0, "embedding": 0}
            self.chat_fault = FaultSpec()
            self.embedding_fault = FaultSpec()
            self.chat_delay_seconds = 0.0
            self.embedding_delay_seconds = 0.0

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "chat_calls": self.chat_calls,
                "embedding_calls": self.embedding_calls,
                "fault_hits": dict(self.fault_hits),
                "faults": {
                    "chat": self.chat_fault.to_dict(),
                    "embedding": self.embedding_fault.to_dict(),
                },
                "delay_seconds": {
                    "chat": self.chat_delay_seconds,
                    "embedding": self.embedding_delay_seconds,
                },
            }

    def chat_response(self, prompt: str) -> str:
        with self.lock:
            self.chat_calls += 1
        if "分支路由决策器" in prompt:
            question = prompt.split("问题：", 1)[-1]
            if any(word in question for word in ("你好", "谢谢", "你是谁", "再见")):
                return "chat"
            return "notes"
        if "检索质量评估员" in prompt:
            # 第五阶段三态证据门：返回逐事实 JSON（fake 只按“有无证据”判定）。
            has_evidence = "【证据" in prompt
            if has_evidence:
                return json.dumps(
                    {
                        "facts": [
                            {
                                "fact": "检索证据是否足以回答该问题（fake provider 判定）",
                                "verdict": "supported",
                                "is_critical": True,
                                "is_decisive": True,
                                "evidence": ["证据1"],
                                "reason": "fake provider：存在检索证据",
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "facts": [
                        {
                            "fact": "检索证据是否足以回答该问题（fake provider 判定）",
                            "verdict": "missing",
                            "is_critical": True,
                            "is_decisive": True,
                            "evidence": [],
                            "reason": "fake provider：无检索证据",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        if "你是用户的学习助手" in prompt:
            return "你好，我是学习助手（fake provider）。"
        sources = re.findall(r"【来源】：([^\n]+)", prompt)
        unique_sources = list(dict.fromkeys(source.strip() for source in sources if source.strip()))
        answer = "（fake provider）已根据检索到的笔记生成回答。"
        if unique_sources:
            answer += "\n\n参考来源：" + "、".join(unique_sources)
        return answer


class FakeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], state: FakeProviderState | None = None):
        super().__init__(address, FakeHandler)
        self.state = state or FakeProviderState()


class FakeHandler(BaseHTTPRequestHandler):
    server_version = "FakeOpenAI/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _apply_fault(self, kind: str, state: FakeProviderState) -> bool:
        """注入延迟/状态码/断连；返回 True 表示本请求已处理完毕。"""

        base_delay = state.chat_delay_seconds if kind == "chat" else state.embedding_delay_seconds
        spec = state.consume_fault(kind)
        total_delay = base_delay + (spec.delay_seconds if spec else 0.0)
        if total_delay > 0:
            time.sleep(total_delay)
        if spec is None or spec.mode == "delay":
            return False
        if spec.mode == "drop":
            self.close_connection = True
            try:
                self.request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.request.close()
            except OSError:
                pass
            return True
        # status
        self._send_json(spec.status, {"error": {"message": spec.message}})
        return True

    def _admin_guard(self, state: FakeProviderState) -> bool:
        if state.admin_enabled:
            return True
        self._send_json(
            403,
            {
                "error": {
                    "message": (
                        "fake-provider admin 已禁用；仅本地测试可用 "
                        "--enable-admin 或 FAKE_PROVIDER_ENABLE_ADMIN=1 开启"
                    )
                }
            },
        )
        return False

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (ValueError, UnicodeError):
            return None

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/")
        state: FakeProviderState = self.server.state  # type: ignore[attr-defined]
        if path == "/__admin/state":
            if self._admin_guard(state):
                self._send_json(200, {"admin_enabled": True, **state.snapshot()})
            return
        if path in {"/health", "/v1/health"}:
            self._send_json(200, {"status": "ok", "mode": "fake-provider"})
        elif path.endswith("/models"):
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": "fake-chat", "object": "model"},
                        {"id": "fake-embedding", "object": "model"},
                    ],
                },
            )
        else:
            self._send_json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/")
        data = self._read_json()
        if data is None:
            self._send_json(400, {"error": {"message": "invalid JSON body"}})
            return
        state: FakeProviderState = self.server.state  # type: ignore[attr-defined]
        if path.startswith("/__admin/"):
            if not self._admin_guard(state):
                return
            try:
                if path == "/__admin/reset":
                    state.reset()
                elif path == "/__admin/faults":
                    if "chat" in data:
                        state.set_faults(chat=data.get("chat"))
                    if "embedding" in data:
                        state.set_faults(embedding=data.get("embedding"))
                    with state.lock:
                        if "chat_delay_seconds" in data:
                            state.chat_delay_seconds = float(data["chat_delay_seconds"] or 0.0)
                        if "embedding_delay_seconds" in data:
                            state.embedding_delay_seconds = float(
                                data["embedding_delay_seconds"] or 0.0
                            )
                else:
                    self._send_json(404, {"error": {"message": "admin not found"}})
                    return
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"error": {"message": f"invalid fault spec: {exc}"}})
                return
            self._send_json(200, {"admin_enabled": True, **state.snapshot()})
            return
        if path.endswith("/embeddings"):
            self._handle_embeddings(data, state)
        elif path.endswith("/chat/completions"):
            self._handle_chat(data, state)
        else:
            self._send_json(404, {"error": {"message": "not found"}})

    def _handle_embeddings(self, data: dict[str, Any], state: FakeProviderState) -> None:
        if self._apply_fault("embedding", state):
            return
        texts = data.get("input")
        if isinstance(texts, str):
            texts = [texts]
        if not isinstance(texts, list) or not all(isinstance(item, str) for item in texts):
            self._send_json(
                400,
                {"error": {"message": "input must be a string or array of strings"}},
            )
            return
        with state.lock:
            state.embedding_calls += 1
        vectors = state.embeddings.embed_documents(texts)
        total_tokens = sum(max(len(text), 1) for text in texts)
        self._send_json(
            200,
            {
                "object": "list",
                "data": [
                    {
                        "object": "embedding",
                        "index": index,
                        "embedding": vector,
                    }
                    for index, vector in enumerate(vectors)
                ],
                "model": str(data.get("model", "fake-embedding")),
                "usage": {"prompt_tokens": total_tokens, "total_tokens": total_tokens},
            },
        )

    def _handle_chat(self, data: dict[str, Any], state: FakeProviderState) -> None:
        if self._apply_fault("chat", state):
            return
        messages = data.get("messages") or []
        prompt = "\n".join(
            str(message.get("content", ""))
            for message in messages
            if isinstance(message, dict)
        )
        content = state.chat_response(prompt)
        model = str(data.get("model", "fake-chat"))
        if data.get("stream"):
            chunks = [
                {
                    "id": "chatcmpl-fake",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": content},
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "chatcmpl-fake",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
            body = "".join(
                f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks
            ) + "data: [DONE]\n\n"
            encoded = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            return
        self._send_json(
            200,
            {
                "id": "chatcmpl-fake",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": max(len(prompt), 1),
                    "completion_tokens": max(len(content), 1),
                    "total_tokens": max(len(prompt), 1) + max(len(content), 1),
                },
            },
        )


def create_server(
    host: str = "127.0.0.1", port: int = 0, *, admin_enabled: bool = False
) -> FakeHTTPServer:
    server = FakeHTTPServer((host, port))
    if admin_enabled or os.getenv("FAKE_PROVIDER_ENABLE_ADMIN") == "1":
        server.state.admin_enabled = True
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地 OpenAI 兼容 fake provider（仅本地测试）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--enable-admin",
        action="store_true",
        help="启用 /__admin/* 故障控制端点（默认关闭；仅本地测试/演示进程，生产 API 无此开关）",
    )
    parser.add_argument("--fault-chat", default="", help='如 "status:429:3"、"delay:2:5"、"drop:2"')
    parser.add_argument("--fault-embedding", default="", help='如 "status:500:10"')
    parser.add_argument("--chat-delay", type=float, default=0.0)
    parser.add_argument("--embedding-delay", type=float, default=0.0)
    args = parser.parse_args(argv)
    try:
        chat_fault = parse_fault_spec(args.fault_chat)
        embedding_fault = parse_fault_spec(args.fault_embedding)
    except ValueError as exc:
        parser.error(str(exc))
    server = create_server(args.host, args.port, admin_enabled=args.enable_admin)
    if args.fault_chat:
        server.state.chat_fault = chat_fault
    if args.fault_embedding:
        server.state.embedding_fault = embedding_fault
    if args.chat_delay:
        server.state.chat_delay_seconds = args.chat_delay
    if args.embedding_delay:
        server.state.embedding_delay_seconds = args.embedding_delay
    server.verbose = args.verbose  # type: ignore[attr-defined]
    host, port = server.server_address
    print(f"Fake OpenAI-compatible provider listening on http://{host}:{port}/v1", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping fake provider.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
