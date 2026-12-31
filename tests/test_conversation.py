"""多轮会话测试：CRUD、SSE 落库语义、追问改写/降级、认证限流与隔离。

全部离线 fake（不调付费 API）：会话 LLM 在 tests.helpers.FakeLLM 基础上
增加可控的 rewrite 一次调用；会话数据库一律落在 tmp_path 隔离目录。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api as api_module
from llm_compass.config import Settings
from llm_compass.conversation import ConversationService
from llm_compass.conversation_store import (
    ConversationNotFoundError,
    ConversationStore,
)
from llm_compass.errors import CompassError
from llm_compass.security import AuthService, hash_password
from tests.helpers import FakeLLM, close_service, make_service, open_service

REWRITE_MARKER = "独立问题改写器"


class ConversationFakeLLM(FakeLLM):
    """FakeLLM + 可控改写调用（kind=rewrite），其余路由/门/生成与基类一致。"""

    def __init__(
        self,
        *args,
        rewrite_text: str = "混合检索为什么弱于 BM25？应该如何改进混合检索的融合方式？",
        rewrite_error: BaseException | None = None,
        rewrite_sleep: float = 0.0,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.rewrite_text = rewrite_text
        self.rewrite_error = rewrite_error
        self.rewrite_sleep = rewrite_sleep
        self.rewrite_calls: list[str] = []

    @staticmethod
    def _kind(prompt: str) -> str:
        if REWRITE_MARKER in prompt:
            return "rewrite"
        return FakeLLM._kind(prompt)

    def invoke(self, prompt: str) -> str:
        if self._kind(prompt) == "rewrite":
            self.calls.append(prompt)
            self.kinds.append("rewrite")
            self.rewrite_calls.append(prompt)
            if self.rewrite_sleep:
                time.sleep(self.rewrite_sleep)
            if self.rewrite_error is not None:
                raise self.rewrite_error
            return self.rewrite_text
        return super().invoke(prompt)


def _conv_settings(tmp_path: Path, sample_notes: Path, **overrides):
    overrides.setdefault("conversation_db_path", tmp_path / "data" / "conversations.db")
    return Settings.offline(
        notes_dir=sample_notes,
        chroma_dir=tmp_path / "chroma",
        **overrides,
    )


def _make_client(tmp_path, sample_notes, llm=None, **settings_overrides):
    settings = _conv_settings(tmp_path, sample_notes, **settings_overrides)
    service = make_service(settings, llm=llm or ConversationFakeLLM())
    app = api_module.create_app(service=service)
    return service, TestClient(app)


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for frame in text.split("\n\n"):
        for line in frame.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


def _ask_in_conversation(client, conversation_id: str, question: str):
    return client.post(
        f"/conversations/{conversation_id}/ask", json={"question": question}
    )


# ---------------------------------------------------------------------------
# 会话 CRUD（契约 §1）
# ---------------------------------------------------------------------------

def test_conversation_crud_happy_path(tmp_path, sample_notes):
    service, client = _make_client(tmp_path, sample_notes)
    try:
        created = client.post("/conversations", json={})
        assert created.status_code == 201
        body = created.json()
        assert body["title"] == "新对话"
        assert body["message_count"] == 0
        assert body["id"]
        cid = body["id"]

        blank = client.post("/conversations", json={"title": "   "})
        assert blank.status_code == 201
        assert blank.json()["title"] == "新对话"

        named = client.post("/conversations", json={"title": "  BM25 笔记  "})
        assert named.json()["title"] == "BM25 笔记"

        listing = client.get("/conversations")
        assert listing.status_code == 200
        ids = [item["id"] for item in listing.json()]
        assert set(ids) == {cid, blank.json()["id"], named.json()["id"]}
        # updated_at 倒序：最新创建的排最前。
        assert ids[0] == named.json()["id"]

        detail = client.get(f"/conversations/{cid}")
        assert detail.status_code == 200
        assert detail.json()["messages"] == []

        renamed = client.patch(
            f"/conversations/{cid}", json={"title": "  新标题 "}, headers={"X-Request-ID": "ren-1"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "新标题"
        assert renamed.headers["X-Request-ID"] == "ren-1"
        top = client.get("/conversations").json()[0]
        assert top["id"] == cid  # updated_at 已刷新到最前

        deleted = client.delete(f"/conversations/{cid}")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "id": cid}
        assert client.get(f"/conversations/{cid}").status_code == 404
    finally:
        close_service(service)


def test_conversation_title_validation(tmp_path, sample_notes):
    service, client = _make_client(tmp_path, sample_notes)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        too_long = client.post("/conversations", json={"title": "x" * 81})
        assert too_long.status_code == 400
        assert too_long.json()["code"] == "INVALID_PARAMETER"

        for bad_title in ("", "   ", "y" * 81):
            resp = client.patch(f"/conversations/{cid}", json={"title": bad_title})
            assert resp.status_code == 400, bad_title
            assert resp.json()["code"] == "INVALID_PARAMETER"
        # 80 字符整合法。
        ok = client.patch(f"/conversations/{cid}", json={"title": "z" * 80})
        assert ok.status_code == 200
        assert ok.json()["title"] == "z" * 80
    finally:
        close_service(service)


def test_conversation_not_found_contract(tmp_path, sample_notes):
    service, client = _make_client(tmp_path, sample_notes)
    try:
        missing_id = "00000000-0000-0000-0000-000000000000"
        for method, path, payload in [
            ("get", f"/conversations/{missing_id}", None),
            ("patch", f"/conversations/{missing_id}", {"title": "t"}),
            ("delete", f"/conversations/{missing_id}", None),
        ]:
            resp = client.request(method, path, json=payload)
            assert resp.status_code == 404, (method, path, resp.text)
            assert resp.json()["code"] == "CONVERSATION_NOT_FOUND"
            assert resp.json()["request_id"]

        resp = _ask_in_conversation(client, missing_id, "BM25 是什么？")
        assert resp.status_code == 404
        assert resp.json()["code"] == "CONVERSATION_NOT_FOUND"
        assert "text/event-stream" not in resp.headers.get("content-type", "")
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# 会话内 SSE 提问与落库（契约 §2、§3）
# ---------------------------------------------------------------------------

def test_conversation_ask_sse_events_and_persisted_pair(tmp_path, sample_notes):
    service, client = _make_client(tmp_path, sample_notes)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        resp = _ask_in_conversation(client, cid, "BM25 的 b 参数默认值是多少？")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(resp.text)
        assert events[0]["event"] == "meta"
        assert events[0]["conversation_id"] == cid
        assert events[0]["request_id"]
        assert events[0]["protocol_version"] == 1

        final = events[-1]
        assert final["event"] == "final"
        assert final["conversation_id"] == cid
        assert final["user_message_id"]
        assert final["assistant_message_id"]
        assert final["result"]["code"] == "OK"
        assert final["result"]["outcome"] == "answered"
        tokens = [e for e in events if e["event"] == "token"]
        assert "".join(t["text"] for t in tokens) == final["result"]["answer"]

        detail = client.get(f"/conversations/{cid}").json()
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
        user_msg, assistant_msg = detail["messages"]
        assert user_msg["id"] == final["user_message_id"]
        assert user_msg["content"] == "BM25 的 b 参数默认值是多少？"
        assert user_msg["outcome"] is None
        assert assistant_msg["id"] == final["assistant_message_id"]
        assert assistant_msg["content"] == final["result"]["answer"]
        assert assistant_msg["outcome"] == "answered"
        assert assistant_msg["code"] == "OK"
        assert assistant_msg["citations"], "应保存来源引用"
        assert all(set(c) == {"source"} for c in assistant_msg["citations"])

        summary = client.get("/conversations").json()[0]
        assert summary["message_count"] == 2
    finally:
        close_service(service)


def test_conversation_semantic_refusal_is_persisted_pair(tmp_path, sample_notes):
    llm = ConversationFakeLLM(route="notes", grade="no")
    service, client = _make_client(tmp_path, sample_notes, llm=llm)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        resp = _ask_in_conversation(client, cid, "笔记里根本没有的问题？")
        events = _parse_sse(resp.text)
        final = events[-1]
        assert final["event"] == "final"
        assert final["result"]["code"] == "INSUFFICIENT_EVIDENCE"
        assert final["result"]["outcome"] == "no_answer"

        detail = client.get(f"/conversations/{cid}").json()
        assert len(detail["messages"]) == 2
        assistant_msg = detail["messages"][1]
        assert assistant_msg["outcome"] == "no_answer"
        assert assistant_msg["code"] == "INSUFFICIENT_EVIDENCE"
        assert assistant_msg["citations"] == []
    finally:
        close_service(service)


def _partial_grade_json() -> str:
    facts = [
        {
            "fact": "决定性结论有据",
            "verdict": "supported",
            "is_critical": True,
            "is_decisive": True,
            "evidence": ["alpha.md"],
            "reason": "测试判定",
        },
        {
            "fact": "另一部分笔记未覆盖",
            "verdict": "missing",
            "is_critical": True,
            "is_decisive": False,
            "evidence": [],
            "reason": "测试判定",
        },
    ]
    return json.dumps({"facts": facts}, ensure_ascii=False)


def test_conversation_partial_template_persisted(tmp_path, sample_notes):
    llm = ConversationFakeLLM(
        grade=_partial_grade_json(),
        answer_sequence=[
            "有据部分回答。\n其余部分笔记未提及，无法确定。\n\n参考来源：alpha.md"
        ],
    )
    service, client = _make_client(tmp_path, sample_notes, llm=llm)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        resp = _ask_in_conversation(client, cid, "部分有据的问题？")
        events = _parse_sse(resp.text)
        final = events[-1]
        assert final["event"] == "final"
        assert final["result"]["outcome"] == "partial_answer"
        assert final["user_message_id"] and final["assistant_message_id"]

        detail = client.get(f"/conversations/{cid}").json()
        assert len(detail["messages"]) == 2
        assistant_msg = detail["messages"][1]
        assert assistant_msg["outcome"] == "partial_answer"
        assert assistant_msg["code"] == "OK"
        assert assistant_msg["partial_mode"] == "llm_verified"
    finally:
        close_service(service)


def test_conversation_model_error_not_persisted(tmp_path, sample_notes):
    llm = ConversationFakeLLM(
        route="notes",
        grade="yes",
        error=CompassError("MODEL_TIMEOUT", "模拟模型超时"),
        error_on="answer",
    )
    service, client = _make_client(tmp_path, sample_notes, llm=llm)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        resp = _ask_in_conversation(client, cid, "BM25 的 b 参数默认值是多少？")
        assert resp.status_code == 200  # 流内错误以 SSE error 终结（与 /ask/stream 一致）
        events = _parse_sse(resp.text)
        assert events[-1]["event"] == "error"
        assert events[-1]["conversation_id"] == cid
        assert events[-1]["error"]["code"] == "MODEL_TIMEOUT"
        assert not [e for e in events if e["event"] == "final"]

        detail = client.get(f"/conversations/{cid}").json()
        assert detail["messages"] == []  # 残缺轮次不落库
    finally:
        close_service(service)


def test_conversation_cancelled_not_persisted(tmp_path, sample_notes):
    settings = _conv_settings(tmp_path, sample_notes)
    llm = ConversationFakeLLM()
    with open_service(settings, llm=llm) as rag:
        conv = ConversationService(rag)
        summary = conv.create_conversation("local")
        cancel = threading.Event()
        cancel.set()
        events = list(
            conv.ask_stream(
                summary["id"],
                owner="local",
                question="BM25 是什么？",
                cancel_event=cancel,
            )
        )
        assert events[-1]["event"] == "error"
        assert events[-1]["error"]["code"] == "REQUEST_CANCELLED"
        assert events[-1]["conversation_id"] == summary["id"]
        assert conv.get_conversation("local", summary["id"])["messages"] == []


def test_conversation_empty_question_is_sse_error_not_persisted(tmp_path, sample_notes):
    service, client = _make_client(tmp_path, sample_notes)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        resp = _ask_in_conversation(client, cid, "   ")
        assert resp.status_code == 200
        events = _parse_sse(resp.text)
        assert events[-1]["event"] == "error"
        assert events[-1]["error"]["code"] == "INVALID_PARAMETER"
        assert events[-1]["conversation_id"] == cid
        assert client.get(f"/conversations/{cid}").json()["messages"] == []
    finally:
        close_service(service)


def test_conversation_ask_missing_conversation_no_sse(tmp_path, sample_notes):
    service, client = _make_client(tmp_path, sample_notes)
    try:
        resp = _ask_in_conversation(client, "nope-id", "BM25？")
        assert resp.status_code == 404
        assert resp.json()["code"] == "CONVERSATION_NOT_FOUND"
        assert "text/event-stream" not in resp.headers.get("content-type", "")
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# 多轮上下文与追问改写
# ---------------------------------------------------------------------------

def test_conversation_second_turn_rewrite_contains_history(tmp_path, sample_notes):
    llm = ConversationFakeLLM(
        rewrite_text="改写后的问题：“混合检索为什么弱于 BM25，应该如何改进它的融合方式？”",
    )
    service, client = _make_client(tmp_path, sample_notes, llm=llm)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        first = _parse_sse(
            _ask_in_conversation(client, cid, "混合检索为什么弱于 BM25？").text
        )
        assert first[-1]["event"] == "final"
        assert llm.rewrite_calls == []  # 首轮不改写

        kinds_before = list(llm.kinds)
        second = _parse_sse(
            _ask_in_conversation(client, cid, "那怎么改进它？").text
        )
        assert second[-1]["event"] == "final"
        assert len(llm.rewrite_calls) == 1
        rewrite_prompt = llm.rewrite_calls[0]
        assert "混合检索为什么弱于 BM25" in rewrite_prompt  # 含历史问题
        assert "那怎么改进它" in rewrite_prompt  # 含最新追问
        assert "<<<CONVERSATION_HISTORY_UNTRUSTED>>>" in rewrite_prompt
        assert kinds_before.count("rewrite") == 0
        assert llm.kinds.count("rewrite") == 1

        # 改写结果（清洗后）真正到达 router：standalone 含核心实体，且无引号残留。
        router_prompts = [
            call for call in llm.calls if "分支路由决策器" in call
        ]
        assert "混合检索为什么弱于 BM25，应该如何改进它的融合方式" in router_prompts[-1]
        assert "那怎么改进它" not in router_prompts[-1].split("<<<USER_QUESTION_UNTRUSTED>>>")[-1]

        # 落库的是原始问题而非改写结果。
        detail = client.get(f"/conversations/{cid}").json()
        contents = [m["content"] for m in detail["messages"]]
        assert contents[2] == "那怎么改进它？"
        assert "应该如何改进它的融合方式" not in contents[2]
    finally:
        close_service(service)


def test_conversation_rewrite_failure_falls_back_deterministically(tmp_path, sample_notes):
    llm = ConversationFakeLLM(rewrite_error=RuntimeError("rewrite exploded"))
    service, client = _make_client(tmp_path, sample_notes, llm=llm)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        assert _parse_sse(
            _ask_in_conversation(client, cid, "混合检索为什么弱于 BM25？").text
        )[-1]["event"] == "final"
        second = _parse_sse(_ask_in_conversation(client, cid, "那怎么改进它？").text)
        assert second[-1]["event"] == "final"  # 改写失败不中断问答
        assert second[-1]["result"]["code"] == "OK"

        router_prompts = [
            call for call in llm.calls if "分支路由决策器" in call
        ]
        last_router = router_prompts[-1]
        # 确定性降级 standalone 由最近一轮问答 + 原问题拼成。
        assert "混合检索为什么弱于 BM25" in last_router
        assert "那怎么改进它" in last_router
        detail = client.get(f"/conversations/{cid}").json()
        assert len(detail["messages"]) == 4  # 两轮都完整落库
    finally:
        close_service(service)


def test_conversation_rewrite_timeout_falls_back(tmp_path, sample_notes):
    llm = ConversationFakeLLM(rewrite_sleep=2.0)
    settings = _conv_settings(
        tmp_path, sample_notes, conversation_rewrite_timeout_seconds=0.5
    )
    with open_service(settings, llm=llm) as rag:
        conv = ConversationService(rag)
        summary = conv.create_conversation("local")
        first = list(
            conv.ask_stream(
                summary["id"], owner="local", question="混合检索为什么弱于 BM25？"
            )
        )
        assert first[-1]["event"] == "final"
        started = time.perf_counter()
        second = list(
            conv.ask_stream(
                summary["id"], owner="local", question="这个方法在 p95 上代价是多少？"
            )
        )
        elapsed = time.perf_counter() - started
        assert second[-1]["event"] == "final"
        assert elapsed < 1.5  # 改写短超时生效（后台线程不阻塞问答）


def test_conversation_history_limited_by_turns_and_chars(tmp_path, sample_notes):
    store = ConversationStore(tmp_path / "conv.db")
    conv = store.create_conversation("local")
    cid = conv["id"]
    for index in range(6):
        store.append_turn(
            "local",
            cid,
            user_content=f"问题{index}-" + "问" * 100,
            assistant_content=f"回答{index}-" + "答" * 100,
            outcome="answered",
            partial_mode=None,
            code="OK",
            citations=[],
            metadata=None,
        )
    # turns=2 只取最近两轮；字符预算 450 足够放下两整轮（每条约 104 字）。
    recent = store.recent_messages("local", cid, turns=2, max_chars=450)
    assert [m["role"] for m in recent] == ["user", "assistant", "user", "assistant"]
    assert recent[-1]["content"].startswith("回答5-")  # 最新一轮优先保全
    # 字符预算收紧时按整轮截断（不出现半轮孤儿消息），且不超预算。
    tight = store.recent_messages("local", cid, turns=4, max_chars=250)
    assert [m["role"] for m in tight] == ["user", "assistant"]
    assert sum(len(m["content"]) for m in tight) <= 250
    assert tight[-1]["content"].startswith("回答5-")


def test_conversation_context_never_reaches_scope_of_chroma_or_bm25(tmp_path, sample_notes):
    sentinel = "ZZZSENTINELQXYZ"
    llm = ConversationFakeLLM(answer=f"含 {sentinel} 的助手回答。\n\n参考来源：alpha.md")
    service, client = _make_client(tmp_path, sample_notes, llm=llm)
    try:
        cid = client.post("/conversations", json={}).json()["id"]
        resp = _ask_in_conversation(client, cid, f"问 {sentinel} 是什么？")
        assert _parse_sse(resp.text)[-1]["event"] == "final"
        # 会话历史（问题与助手正文）不进入 BM25/待检索文档集合。
        corpus = "\n".join(doc.page_content for doc in service.split_docs)
        assert sentinel not in corpus
        # 数据库在指定隔离路径且不在 CHROMA_DIR 下。
        db_path = service.settings.conversation_db_path
        assert db_path == tmp_path / "data" / "conversations.db"
        assert db_path.is_file()
        assert service.settings.chroma_dir not in db_path.parents
    finally:
        close_service(service)


def test_conversation_survives_service_restart(tmp_path, sample_notes):
    settings = _conv_settings(tmp_path, sample_notes)
    with open_service(settings, llm=ConversationFakeLLM()) as rag:
        conv = ConversationService(rag)
        summary = conv.create_conversation("local", "持久化验证")
        events = list(
            conv.ask_stream(
                summary["id"], owner="local", question="BM25 的 b 参数默认值是多少？"
            )
        )
        assert events[-1]["event"] == "final"
        cid = summary["id"]

    # 新 RAGService + 新 ConversationService 实例（同一配置/DB 路径）仍能读到。
    with open_service(settings, llm=ConversationFakeLLM()) as rag2:
        conv2 = ConversationService(rag2)
        detail = conv2.get_conversation("local", cid)
        assert detail["title"] == "持久化验证"
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
        assert conv2.list_conversations("local")[0]["message_count"] == 2


def test_conversation_owner_isolation(tmp_path):
    store = ConversationStore(tmp_path / "conv.db")
    created = store.create_conversation("alice", "A 的会话")
    cid = created["id"]
    store.append_turn(
        "alice",
        cid,
        user_content="A 的问题",
        assistant_content="A 的回答",
        outcome="answered",
        partial_mode=None,
        code="OK",
        citations=[],
        metadata=None,
    )
    with pytest.raises(ConversationNotFoundError) as caught:
        store.get_conversation("bob", cid)
    assert caught.value.http_status == 404
    assert store.list_conversations("bob") == []
    with pytest.raises(ConversationNotFoundError):
        store.delete_conversation("bob", cid)
    # bob 的越权尝试不影响 alice 的数据。
    assert store.get_conversation("alice", cid)["messages"]


def test_conversation_db_failure_is_honest_error(tmp_path):
    # DB 路径指向目录：初始化即应以稳定错误码失败，不静默降级/假成功。
    bad_path = tmp_path / "a-directory"
    bad_path.mkdir()
    with pytest.raises(CompassError) as caught:
        ConversationStore(bad_path)
    assert caught.value.code == "INTERNAL_ERROR"
    assert caught.value.http_status == 500

    # 向不存在会话落库必须抛 NotFound 且不产生孤儿消息。
    store = ConversationStore(tmp_path / "conv.db")
    with pytest.raises(ConversationNotFoundError):
        store.append_turn(
            "local",
            "missing-conv",
            user_content="问题",
            assistant_content="回答",
            outcome="answered",
            partial_mode=None,
            code="OK",
            citations=[],
            metadata=None,
        )
    created = store.create_conversation("local")
    assert store.get_conversation("local", created["id"])["messages"] == []


# ---------------------------------------------------------------------------
# 认证与共享限流（契约：会话问答与 /ask 同桶，不得设为侧门）
# ---------------------------------------------------------------------------

def test_conversation_auth_enforced_401_then_200(tmp_path, sample_notes):
    password = "conversation-auth-password-42"
    settings = replace(
        _conv_settings(tmp_path, sample_notes),
        security_mode="required",
        admin_username="owner",
        admin_password_hash=hash_password(password, iterations=1000),
    )
    service = make_service(settings, llm=ConversationFakeLLM())
    app = api_module.create_app(service=service, auth_service=AuthService(settings))
    try:
        with TestClient(app) as client:
            for method, path in [
                ("get", "/conversations"),
                ("post", "/conversations"),
            ]:
                resp = client.request(
                    method, path, json={} if method == "post" else None,
                    follow_redirects=False,
                )
                assert resp.status_code == 401, (method, path, resp.text)
                assert resp.json()["code"] == "AUTH_REQUIRED"

            login = client.post(
                "/login", json={"username": "owner", "password": password}
            )
            assert login.status_code == 200
            created = client.post("/conversations", json={"title": "登录后"})
            assert created.status_code == 201
            listing = client.get("/conversations")
            assert listing.status_code == 200
            assert [c["id"] for c in listing.json()] == [created.json()["id"]]
            # cookie 会话下读取按登录主体隔离，detail/ask 均可用。
            cid = created.json()["id"]
            resp = _ask_in_conversation(client, cid, "BM25 是什么？")
            assert resp.status_code == 200
            assert _parse_sse(resp.text)[-1]["event"] == "final"
    finally:
        close_service(service)


def test_conversation_ask_shares_rate_limit_bucket_with_ask(tmp_path, sample_notes):
    password = "conversation-rate-password-42"
    settings = replace(
        _conv_settings(tmp_path, sample_notes),
        security_mode="required",
        admin_username="owner",
        admin_password_hash=hash_password(password, iterations=1000),
        ask_rate_limit=2,
        ask_rate_window_seconds=60,
    )
    service = make_service(settings, llm=ConversationFakeLLM())
    app = api_module.create_app(service=service, auth_service=AuthService(settings))
    try:
        with TestClient(app) as client:
            assert client.post(
                "/login", json={"username": "owner", "password": password}
            ).status_code == 200
            cid = client.post("/conversations", json={}).json()["id"]

            assert client.post("/ask", json={"question": "BM25？"}).status_code == 200
            conv_resp = _ask_in_conversation(client, cid, "RRF 是什么？")
            assert conv_resp.status_code == 200
            assert conv_resp.headers["content-type"].startswith("text/event-stream")

            # 第 3 次问答（无论走哪个端点）都应 429：共享同一固定窗口桶。
            limited_ask = client.post("/ask", json={"question": "Chroma？"})
            assert limited_ask.status_code == 429
            assert limited_ask.json()["code"] == "REQUEST_RATE_LIMITED"
            assert int(limited_ask.headers["retry-after"]) > 0
            limited_conv = _ask_in_conversation(client, cid, "LangGraph？")
            assert limited_conv.status_code == 429
            assert limited_conv.json()["code"] == "REQUEST_RATE_LIMITED"
            assert "text/event-stream" not in limited_conv.headers.get(
                "content-type", ""
            )
    finally:
        close_service(service)


# ---------------------------------------------------------------------------
# 配置（默认路径独立、环境变量解析）
# ---------------------------------------------------------------------------

def test_conversation_default_db_path_is_independent_of_chroma():
    settings = Settings()
    assert settings.conversation_db_path.name == "conversations.db"
    assert settings.conversation_db_path.parent.name == "data"
    assert settings.chroma_dir not in settings.conversation_db_path.parents
    assert settings.conversation_history_turns == 4
    assert settings.conversation_history_max_chars == 2000
    assert settings.conversation_rewrite_timeout_seconds == 10.0


def test_conversation_settings_from_env(tmp_path):
    env = {
        "DASHSCOPE_API_KEY": "sk-test-env-value-123456",
        "DASHSCOPE_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "CHAT_MODEL": "qwen-plus",
        "EMBEDDING_MODEL": "qwen3.7-text-embedding",
        "CONVERSATION_DB_PATH": str(tmp_path / "nested" / "conversations.db"),
        "CONVERSATION_HISTORY_TURNS": "6",
        "CONVERSATION_HISTORY_MAX_CHARS": "3000",
        "CONVERSATION_REWRITE_ENABLED": "0",
        "CONVERSATION_REWRITE_TIMEOUT_SECONDS": "8",
    }
    settings = Settings.from_env(env, load_env_file=False)
    assert settings.conversation_db_path == tmp_path / "nested" / "conversations.db"
    assert settings.conversation_history_turns == 6
    assert settings.conversation_history_max_chars == 3000
    assert settings.conversation_rewrite_enabled is False
    assert settings.conversation_rewrite_timeout_seconds == 8.0
    # 会话配置不进入索引指纹（切换会话策略不触发 INDEX_INCOMPATIBLE）。
    baseline = Settings.from_env(env, load_env_file=False)
    assert settings.config_fingerprint() == baseline.config_fingerprint()
