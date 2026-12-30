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
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.offline import DeterministicHashEmbeddings  # noqa: E402


class FakeProviderState:
    def __init__(self) -> None:
        self.embeddings = DeterministicHashEmbeddings(dimension=256)
        self.chat_calls = 0
        self.embedding_calls = 0

    def chat_response(self, prompt: str) -> str:
        self.chat_calls += 1
        if "分支路由决策器" in prompt:
            question = prompt.split("问题：", 1)[-1]
            if any(word in question for word in ("你好", "谢谢", "你是谁", "再见")):
                return "chat"
            return "notes"
        if "检索质量评估员" in prompt:
            if "知识内容：" in prompt:
                context = prompt.split("知识内容：", 1)[-1].split("问题：", 1)[0].strip()
                return "yes" if context else "no"
            return "no"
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
        if path.endswith("/embeddings"):
            self._handle_embeddings(data, state)
        elif path.endswith("/chat/completions"):
            self._handle_chat(data, state)
        else:
            self._send_json(404, {"error": {"message": "not found"}})

    def _handle_embeddings(self, data: dict[str, Any], state: FakeProviderState) -> None:
        texts = data.get("input")
        if isinstance(texts, str):
            texts = [texts]
        if not isinstance(texts, list) or not all(isinstance(item, str) for item in texts):
            self._send_json(
                400,
                {"error": {"message": "input must be a string or array of strings"}},
            )
            return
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


def create_server(host: str = "127.0.0.1", port: int = 0) -> FakeHTTPServer:
    return FakeHTTPServer((host, port))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地 OpenAI 兼容 fake provider")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port)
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
