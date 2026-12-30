from __future__ import annotations

import json

from llm_compass.config import Settings
from llm_compass.errors import CompassError
from llm_compass.service import AskResult
from tests.helpers import make_test_settings, write_notes

import app as cli


class DummyService:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.requests = []

    def ask(self, question, request_id=None):
        self.requests.append((question, request_id))
        if self.error is not None:
            raise self.error
        return self.result


def test_cli_missing_config_exits_2_with_actionable_error(capsys):
    code = cli.main(["--question", "BM25 是什么？"])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "[CONFIG_MISSING]" in captured.err
    assert "DASHSCOPE_API_KEY" in captured.err
    assert "request_id=" in captured.err
    assert "提示:" in captured.err
    assert ".env.example" in captured.err
    assert "Traceback" not in captured.err


def test_cli_json_error_matches_api_error_schema(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.Settings, "from_env", lambda *args, **kwargs: Settings.offline()
    )
    error = CompassError(
        "MODEL_TIMEOUT",
        "模型调用超时（单次超时 20 秒）",
        details={"attempts": 2, "max_attempts": 2},
        hint="检查模型服务网络或调大 LLM_TIMEOUT_SECONDS。",
    )
    monkeypatch.setattr(cli.RAGService, "create", lambda *args, **kwargs: DummyService(error=error))
    code = cli.main(["--question", "BM25", "--json"])
    captured = capsys.readouterr()
    assert code == 1
    payload = json.loads(captured.out)
    assert set(payload) == {
        "code",
        "message",
        "request_id",
        "retryable",
        "details",
        "hint",
    }
    assert payload["code"] == "MODEL_TIMEOUT"
    assert payload["retryable"] is True
    assert payload["details"] == {"attempts": 2, "max_attempts": 2}
    assert payload["request_id"]
    assert "模型调用超时" in payload["message"]


def test_cli_human_error_uses_same_code_and_request_id(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.Settings, "from_env", lambda *args, **kwargs: Settings.offline()
    )
    error = CompassError("MODEL_RATE_LIMITED", "模型服务触发限流（HTTP 429）", hint="稍后重试")
    monkeypatch.setattr(cli.RAGService, "create", lambda *args, **kwargs: DummyService(error=error))
    code = cli.main(["--question", "BM25"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "[MODEL_RATE_LIMITED]" in captured.err
    assert "request_id=" in captured.err
    assert "稍后重试" in captured.err


def test_cli_json_success(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.Settings, "from_env", lambda *args, **kwargs: Settings.offline()
    )
    result = AskResult(
        request_id="req-cli",
        answer="BM25 的 b 参数默认值是 0.75。",
        code="OK",
        outcome="answered",
        route="notes",
        grade="yes",
        sources=["检索算法.md"],
        retrieved_count=3,
    )
    service = DummyService(result=result)
    monkeypatch.setattr(cli.RAGService, "create", lambda *args, **kwargs: service)
    code = cli.main(["--question", "BM25 的 b 参数默认值", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["code"] == "OK"
    assert payload["outcome"] == "answered"
    assert payload["sources"] == ["检索算法.md"]
    assert payload["answer"] == result.answer
    assert service.requests[0][0] == "BM25 的 b 参数默认值"
    assert service.requests[0][1]


def test_cli_interactive_loop_handles_answer_and_quit(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.Settings, "from_env", lambda *args, **kwargs: Settings.offline()
    )
    result = AskResult(
        request_id="req-1",
        answer="回答内容",
        code="OK",
        outcome="answered",
        route="notes",
        grade="yes",
        sources=["alpha.md"],
        retrieved_count=1,
    )
    service = DummyService(result=result)
    monkeypatch.setattr(cli.RAGService, "create", lambda *args, **kwargs: service)
    inputs = iter(["BM25 是什么", "quit"])
    monkeypatch.setattr("builtins.input", lambda: next(inputs))
    code = cli.main([])
    captured = capsys.readouterr()
    assert code == 0
    assert "回答内容" in captured.out
    assert "来源: alpha.md" in captured.out
    assert "感谢使用" in captured.out
    assert len(service.requests) == 1


def test_cli_rebuild_index_offline_json(tmp_path, monkeypatch, capsys):
    notes = write_notes(tmp_path / "notes", {"doc.md": "BM25 的 b 参数默认值是 0.75。"})
    settings = make_test_settings(tmp_path, notes_dir=notes)
    monkeypatch.setattr(
        cli.Settings, "from_env", lambda *args, **kwargs: settings
    )
    code = cli.main(["--rebuild-index", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["chunk_count"] == 1
    assert payload["rebuilt"] is True
    assert payload["rebuild_reason"] == "requested"
    assert payload["embedding_backend"] == "offline"
