from __future__ import annotations

import threading
from pathlib import Path

from fastapi.testclient import TestClient

import api as api_module
from llm_compass.service import RAGService
from scripts.fake_provider import create_server
from tests.helpers import close_service, make_test_settings, write_notes


def test_full_chain_with_real_openai_clients_and_local_fake_provider(tmp_path: Path):
    server = create_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    service = None
    try:
        notes = write_notes(
            tmp_path / "notes",
            {
                "alpha.md": "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。",
                "beta.md": "Chroma 默认距离函数是 L2。",
            },
        )
        settings = make_test_settings(
            tmp_path,
            notes_dir=notes,
            api_key="test-key",
            base_url=f"http://{host}:{port}/v1",
            chat_model="fake-chat",
            embedding_model="fake-embedding",
            embedding_backend="provider",
            llm_timeout=5.0,
            embedding_timeout=5.0,
            retry_backoff=0.0,
        )
        service = RAGService.create(settings)
        result = service.ask("BM25 的 b 参数默认值是多少？")
        assert result.code == "OK"
        assert result.outcome == "answered"
        assert result.route == "notes"
        assert result.sources
        assert "alpha.md" in result.sources
        assert "fake provider" in result.answer
        assert server.state.chat_calls >= 3
        assert server.state.embedding_calls >= 1
        assert service.index_info.config_fingerprint

        app = api_module.create_app(service=service)
        with TestClient(app) as client:
            response = client.post(
                "/ask",
                json={"question": "BM25 的 b 参数默认值是多少？"},
                headers={"X-Request-ID": "req-integration"},
            )
            assert response.status_code == 200
            body = response.json()
            assert body["code"] == "OK"
            assert body["request_id"] == "req-integration"
            assert "alpha.md" in body["sources"]
    finally:
        if service is not None:
            close_service(service)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
