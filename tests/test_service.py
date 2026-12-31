from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import pytest
from langchain_chroma import Chroma
from langchain_core.documents import Document

import llm_compass.indexing as indexing
from llm_compass.config import COLLECTION_NAME
from llm_compass.errors import CompassError
from llm_compass.indexing import KEY_CONFIG_FP, KEY_STATUS, close_vector_store
from llm_compass.offline import DeterministicHashEmbeddings
from llm_compass.providers import ResilientChatModel
from llm_compass.service import EMPTY_ANSWER, INSUFFICIENT_ANSWER
from tests.helpers import FakeLLM, make_service, make_test_settings, open_service, write_notes


def test_notes_route_runs_router_grade_answer_and_returns_sources(sample_settings):
    llm = FakeLLM(route="Notes.", grade="YES.")
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask("BM25 的 b 参数默认值是多少？", request_id="req-test")
        assert result.request_id == "req-test"
        assert result.code == "OK"
        assert result.outcome == "answered"
        assert result.route == "notes"
        assert result.grade == "yes"
        assert "alpha.md" in result.sources
        assert result.retrieved_count >= 1
        assert "根据笔记内容回答" in result.answer
        assert llm.kinds == ["router", "grade", "answer"]
        health = service.health_info()
        assert health["status"] == "ok"
        assert health["index"]["chunk_count"] >= 3
        assert health["retrieval"]["mode"] == "hybrid"
        assert health["retrieval"]["top_k"] == 3


def test_chat_route_skips_retrieval_and_grade(sample_settings):
    llm = FakeLLM(route="chat", direct_answer="你好呀，我在。")
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask("你好")
        assert result.route == "chat"
        assert result.code == "OK"
        assert result.outcome == "chat"
        assert result.answer == "你好呀，我在。"
        assert result.grade is None
        assert result.sources == []
        assert result.retrieved_count == 0
        assert llm.kinds == ["router", "direct"]


def test_empty_knowledge_base_returns_distinct_refusal_without_grading(tmp_path: Path):
    empty_notes = tmp_path / "empty_notes"
    empty_notes.mkdir()
    settings = make_test_settings(tmp_path, notes_dir=empty_notes)
    llm = FakeLLM(route="notes")
    with open_service(settings, llm=llm) as service:
        assert service.index_info.chunk_count == 0
        result = service.ask("BM25 是什么？")
        assert result.code == "EMPTY_KNOWLEDGE_BASE"
        assert result.outcome == "no_answer"
        assert result.answer == EMPTY_ANSWER
        assert result.sources == []
        assert result.retrieved_count == 0
        assert llm.kinds == ["router"]
    # 空库再次启动可以复用已经标记 ready 的空索引，不会反复重建崩溃
    with open_service(settings, llm=FakeLLM(route="notes")) as service2:
        assert service2.index_info.chunk_count == 0
        assert service2.index_info.rebuilt is False


def test_no_retrieval_result_returns_distinct_refusal_without_grading(
    sample_settings,
):
    class EmptyRetriever:
        name = "empty-stub"

        def retrieve(self, question, k, trace=None):
            return []

    llm = FakeLLM(route="notes")
    with open_service(sample_settings, llm=llm) as service:
        service.retriever = EmptyRetriever()
        result = service.ask("BM25 是什么？")
        assert result.code == "NO_RETRIEVAL_RESULT"
        assert result.outcome == "no_answer"
        assert result.answer == EMPTY_ANSWER
        assert result.sources == []
        assert result.retrieved_count == 0
        assert llm.kinds == ["router"]


def test_insufficient_evidence_returns_distinct_refusal_and_skips_answer(
    sample_settings,
):
    llm = FakeLLM(route="notes", grade="no")
    with open_service(sample_settings, llm=llm) as service:
        result = service.ask("笔记里没有的问题")
        assert result.code == "INSUFFICIENT_EVIDENCE"
        assert result.outcome == "no_answer"
        assert result.grade == "no"
        assert result.answer == INSUFFICIENT_ANSWER
        assert result.sources == []
        assert result.retrieved_count >= 1
        assert llm.kinds == ["router", "grade"]


@pytest.mark.parametrize(
    "question",
    ["", "   ", "x" * 2001],
)
def test_invalid_question_parameters(sample_settings, question):
    with open_service(sample_settings, llm=FakeLLM()) as service:
        with pytest.raises(CompassError) as exc_info:
            service.ask(question)
        assert exc_info.value.code == "INVALID_PARAMETER"
        assert exc_info.value.http_status == 400
        assert exc_info.value.exit_code == 2
        assert exc_info.value.details["field"] == "question"


def test_non_string_question_is_invalid_parameter(sample_settings):
    with open_service(sample_settings, llm=FakeLLM()) as service:
        with pytest.raises(CompassError) as exc_info:
            service.ask(123)  # type: ignore[arg-type]
        assert exc_info.value.code == "INVALID_PARAMETER"


def test_timeout_is_bounded_retried_and_propagated_with_request_id(
    sample_settings, caplog
):
    inner = FakeLLM(route="notes", error=TimeoutError("upstream timeout"))
    sleeps: list[float] = []
    wrapped = ResilientChatModel(
        inner,
        timeout=1.5,
        max_retries=1,
        backoff=0.1,
        secret="sk-test-secret-123456",
        sleep=sleeps.append,
    )
    with open_service(sample_settings, llm=wrapped) as service:
        with caplog.at_level(logging.ERROR, logger="llm_compass.service"):
            with pytest.raises(CompassError) as exc_info:
                service.ask("BM25 是什么？", request_id="req-timeout")
        error = exc_info.value
        assert error.code == "MODEL_TIMEOUT"
        assert error.http_status == 504
        assert error.retryable is True
        assert error.details["attempts"] == 2
        assert inner.kinds == ["router", "router"]
        assert sleeps == [0.1]
        assert "req-timeout" in caplog.text
        assert "MODEL_TIMEOUT" in caplog.text
        assert "sk-test-secret-123456" not in caplog.text


def test_timeout_during_grade_retries_only_grade_call(sample_settings):
    inner = FakeLLM(
        route="notes",
        error_sequence=[None, TimeoutError("grade slow"), TimeoutError("grade slow")],
    )
    wrapped = ResilientChatModel(
        inner,
        timeout=1.0,
        max_retries=1,
        backoff=0.0,
        sleep=lambda _: None,
    )
    with open_service(sample_settings, llm=wrapped) as service:
        with pytest.raises(CompassError) as exc_info:
            service.ask("BM25 是什么？")
        assert exc_info.value.code == "MODEL_TIMEOUT"
        assert inner.kinds == ["router", "grade", "grade"]


def test_index_reused_when_config_and_notes_unchanged(tmp_path: Path):
    notes = write_notes(tmp_path / "notes", {"doc.md": "BM25 的 b 参数默认值是 0.75。"})
    settings = make_test_settings(tmp_path, notes_dir=notes)
    with open_service(settings) as service:
        assert service.index_info.rebuilt is True
        assert service.index_info.rebuild_reason == "new_index"
        assert service.index_info.chunk_count == 1
    with open_service(settings) as service2:
        assert service2.index_info.rebuilt is False
        assert service2.index_info.chunk_count == 1


def test_embedding_model_change_is_not_silently_reused_and_can_rebuild(tmp_path: Path):
    notes = write_notes(tmp_path / "notes", {"doc.md": "BM25 的 b 参数默认值是 0.75。"})
    settings = make_test_settings(tmp_path, notes_dir=notes)
    with open_service(settings) as service:
        old_fingerprint = service.index_info.config_fingerprint
        assert service.index_info.embedding_model == "hash-embed-v1"

    changed = replace(settings, embedding_model="hash-embed-v2")
    with pytest.raises(CompassError) as exc_info:
        make_service(changed, llm=FakeLLM())
    error = exc_info.value
    assert error.code == "INDEX_INCOMPATIBLE"
    assert error.http_status == 409
    assert error.retryable is False
    assert "embedding_model" in error.details["changed_fields"]
    assert "--rebuild-index" in (error.hint or "")
    assert "INDEX_REBUILD_ON_CONFIG_CHANGE" in (error.hint or "")

    auto = replace(changed, auto_rebuild_on_config_change=True)
    with open_service(auto) as service2:
        assert service2.index_info.rebuilt is True
        assert service2.index_info.rebuild_reason == "config_changed"
        assert service2.index_info.embedding_model == "hash-embed-v2"
        assert service2.index_info.config_fingerprint != old_fingerprint
        meta = dict(service2.vector_store._collection.metadata or {})
        assert meta[KEY_CONFIG_FP] == service2.index_info.config_fingerprint
        assert meta[KEY_STATUS] == "ready"

    changed_chunk = replace(auto, auto_rebuild_on_config_change=False, chunk_size=300)
    with pytest.raises(CompassError) as exc_info:
        make_service(changed_chunk, llm=FakeLLM())
    assert exc_info.value.code == "INDEX_INCOMPATIBLE"
    assert "chunk_size" in exc_info.value.details["changed_fields"]
    with open_service(changed_chunk, rebuild_index=True) as service3:
        assert service3.index_info.rebuilt is True
        assert service3.index_info.rebuild_reason == "requested"


def test_notes_change_and_incomplete_index_trigger_safe_rebuild(tmp_path: Path):
    notes_dir = write_notes(
        tmp_path / "notes",
        {"doc.md": "第一版：BM25 的 b 参数默认值是 0.75。"},
    )
    settings = make_test_settings(
        tmp_path,
        notes_dir=notes_dir,
        chroma_dir=tmp_path / "chroma_notes",
    )
    with open_service(settings) as service:
        first_fp = service.index_info.notes_fingerprint
        meta = dict(service.vector_store._collection.metadata or {})
        meta[KEY_STATUS] = "incomplete"
        service.vector_store._collection.modify(metadata=meta)

    with open_service(settings) as service2:
        assert service2.index_info.rebuilt is True
        assert service2.index_info.rebuild_reason == "incomplete_index"

    (notes_dir / "doc.md").write_text(
        "第二版：Chroma 默认距离函数是 L2，内容更长一些用于切块。",
        encoding="utf-8",
    )
    with open_service(settings) as service3:
        # 第六阶段：笔记变化走增量更新（内容全变时 add/delete 各 1），
        # 不再是全量重建；指纹仍必须更新且与旧版本不同。
        assert service3.index_info.rebuilt is False
        assert service3.index_info.incremental is True
        assert service3.index_info.chunks_added == 1
        assert service3.index_info.chunks_deleted == 1
        assert service3.index_info.chunks_unchanged == 0
        assert service3.index_info.rebuild_reason == "notes_changed"
        assert service3.index_info.notes_fingerprint != first_fp


def test_legacy_index_without_schema_is_rejected_until_rebuilt(tmp_path: Path):
    notes = write_notes(tmp_path / "notes", {"doc.md": "BM25 的 b 参数默认值是 0.75。"})
    settings = make_test_settings(tmp_path, notes_dir=notes)
    legacy_store = Chroma(
        embedding_function=DeterministicHashEmbeddings(),
        persist_directory=str(settings.chroma_dir),
        collection_name=COLLECTION_NAME,
    )
    legacy_store.add_documents(
        [Document(page_content="旧索引内容", metadata={"source": "doc.md"})]
    )
    legacy_store._collection.modify(metadata={"fingerprint": "legacy-only"})
    close_vector_store(legacy_store)

    with pytest.raises(CompassError) as exc_info:
        make_service(settings, llm=FakeLLM())
    error = exc_info.value
    assert error.code == "INDEX_INCOMPATIBLE"
    assert error.details["reason"] == "legacy_index_without_schema"
    assert "--rebuild-index" in (error.hint or "")

    with open_service(settings, rebuild_index=True) as service:
        assert service.index_info.rebuilt is True
        assert service.index_info.rebuild_reason == "requested"
        assert service.index_info.chunk_count == 1


def test_index_read_failure_is_classified(tmp_path: Path, monkeypatch):
    notes = write_notes(tmp_path / "notes", {"doc.md": "BM25 内容"})
    settings = make_test_settings(tmp_path, notes_dir=notes)

    def broken_chroma(*args, **kwargs):
        raise RuntimeError("cannot open sqlite index")

    monkeypatch.setattr(indexing, "Chroma", broken_chroma)
    with pytest.raises(CompassError) as exc_info:
        make_service(settings, llm=FakeLLM())
    error = exc_info.value
    assert error.code == "INDEX_READ_FAILED"
    assert error.http_status == 500
    assert "CHROMA_DIR" in (error.hint or "") or "--rebuild-index" in (error.hint or "")


class FailingEmbeddings:
    def __init__(self, exc: BaseException):
        self.exc = exc

    def embed_documents(self, texts):
        raise self.exc

    def embed_query(self, text):
        raise self.exc


def test_index_write_failure_marks_incomplete_and_embedding_error_propagates(
    tmp_path: Path,
):
    notes = write_notes(tmp_path / "notes", {"doc.md": "BM25 的 b 参数默认值是 0.75。"})
    settings = make_test_settings(tmp_path, notes_dir=notes)
    with pytest.raises(CompassError) as exc_info:
        make_service(
            settings,
            llm=FakeLLM(),
            embeddings=FailingEmbeddings(RuntimeError("disk full")),
        )
    error = exc_info.value
    assert error.code == "INDEX_WRITE_FAILED"
    assert error.http_status == 500
    assert error.details["batch_start"] == 1

    with open_service(settings) as service:
        assert service.index_info.rebuilt is True
        assert service.index_info.rebuild_reason == "incomplete_index"

    embed_error = CompassError(
        "EMBEDDING_TIMEOUT",
        "嵌入调用超时（单次超时 3 秒）",
        details={"stage": "embedding"},
    )
    with pytest.raises(CompassError) as exc_info:
        make_service(
            settings,
            llm=FakeLLM(),
            embeddings=FailingEmbeddings(embed_error),
            rebuild_index=True,
        )
    # 嵌入层的稳定错误码不应被吞成 INDEX_WRITE_FAILED
    assert exc_info.value is embed_error
    assert exc_info.value.code == "EMBEDDING_TIMEOUT"


def test_retriever_public_method_validates_question(sample_settings):
    with open_service(sample_settings) as service:
        docs = service.retrieve("BM25 的 b 参数")
        assert docs
        with pytest.raises(CompassError) as exc_info:
            service.retrieve("  ")
        assert exc_info.value.code == "INVALID_PARAMETER"
