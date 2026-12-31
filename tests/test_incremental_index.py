"""第六阶段增量索引测试：最小更新、失败回滚、孤儿清理与重载行为。

全部使用临时目录与离线确定性嵌入（计数包装），不触碰正式 notes。
嵌入计数直接证明“只嵌入变化的 chunk”而非全库重建。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.documents import Document

from llm_compass.errors import CompassError
from llm_compass.indexing import KEY_CHUNK_ID, KEY_NOTES_FP, IndexManager, close_vector_store
from llm_compass.offline import DeterministicHashEmbeddings
from tests.helpers import FakeLLM, close_service, make_service, make_test_settings, open_service, write_notes

ALPHA_V1 = "alpha 一号 内容包含独特词 zebralpha 用于检索验证。\n"
BETA_V1 = "beta 二号 内容包含独特词 yellowbeta 用于检索验证。\n"
GAMMA_V1 = "gamma 三号 内容包含独特词 xengamma 用于检索验证。\n"


class CountingEmbeddings:
    def __init__(self) -> None:
        self.inner = DeterministicHashEmbeddings()
        self.document_texts = 0
        self.document_calls = 0

    def embed_documents(self, texts):
        self.document_calls += 1
        self.document_texts += len(texts)
        return self.inner.embed_documents(texts)

    def embed_query(self, text):
        return self.inner.embed_query(text)


class FailingOnTextEmbeddings(CountingEmbeddings):
    def embed_documents(self, texts):
        if any("FAILME" in t for t in texts):
            raise RuntimeError("embedding exploded on marker text")
        return super().embed_documents(texts)


def _sources(docs) -> list[str]:
    return [str(d.metadata.get("source", "")) for d in docs]


def test_incremental_add_modify_delete_and_noop(tmp_path: Path):
    notes_dir = write_notes(
        tmp_path / "notes",
        {"alpha.md": ALPHA_V1, "beta.md": BETA_V1, "gamma.md": GAMMA_V1},
    )
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    counting = CountingEmbeddings()
    with open_service(settings, llm=FakeLLM(), embeddings=counting) as service:
        assert service.index_info.chunk_count == 3
        assert counting.document_texts == 3  # 首次构建嵌入全部 chunk

        # 无变化刷新：零嵌入、非增量、无删除。
        info = service.refresh_index()
        assert info.incremental is False
        assert info.chunks_added == 0 and info.chunks_deleted == 0
        assert counting.document_texts == 3

        # 修改一个文件：只嵌入该文件的新 chunk（1 条），其余 2 条不动。
        (notes_dir / "alpha.md").write_text(
            "alpha 改版 内容包含独特词 zebralpha-new 用于检索验证。\n", encoding="utf-8"
        )
        info = service.refresh_index()
        assert info.incremental is True
        assert (info.chunks_added, info.chunks_deleted, info.chunks_unchanged) == (1, 1, 2)
        assert counting.document_texts == 4
        docs = service.retrieve("zebralpha-new")
        assert any("zebralpha-new" in d.page_content for d in docs)

        # 新增文件：只嵌入新 chunk。
        (notes_dir / "delta.md").write_text(
            "delta 四号 独特词 wdeltaword 内容。\n", encoding="utf-8"
        )
        info = service.refresh_index()
        assert (info.chunks_added, info.chunks_deleted, info.chunks_unchanged) == (1, 0, 3)
        assert info.chunk_count == 4
        assert counting.document_texts == 5
        docs = service.retrieve("wdeltaword")
        assert any("wdeltaword" in d.page_content for d in docs)

        # 删除文件：只删除其 chunk（孤儿清理），不重新嵌入任何内容。
        (notes_dir / "beta.md").unlink()
        info = service.refresh_index()
        assert (info.chunks_added, info.chunks_deleted, info.chunks_unchanged) == (0, 1, 3)
        assert info.chunk_count == 3
        assert counting.document_texts == 5
        docs = service.retrieve("yellowbeta")
        assert "beta.md" not in _sources(docs)

    # 重新加载：启动时指纹一致直接复用增量后的索引，检索行为保持。
    with open_service(settings, llm=FakeLLM(), embeddings=counting) as service2:
        assert service2.index_info.rebuilt is False
        assert service2.index_info.incremental is False
        assert service2.index_info.chunk_count == 3
        docs = service2.retrieve("zebralpha-new")
        assert any("zebralpha-new" in d.page_content for d in docs)
        assert counting.document_texts == 5  # 无变化加载不嵌入文档


def test_startup_detects_notes_change_incrementally(tmp_path: Path):
    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1, "beta.md": BETA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    counting = CountingEmbeddings()
    with open_service(settings, llm=FakeLLM(), embeddings=counting) as service:
        assert service.index_info.chunk_count == 2
    (notes_dir / "beta.md").write_text(
        "beta 改版 独特词 yellowbeta-v2 内容。\n", encoding="utf-8"
    )
    with open_service(settings, llm=FakeLLM(), embeddings=counting) as service2:
        assert service2.index_info.incremental is True
        assert service2.index_info.rebuilt is False
        assert (service2.index_info.chunks_added, service2.index_info.chunks_deleted) == (1, 1)
        docs = service2.retrieve("yellowbeta-v2")
        assert any("yellowbeta-v2" in d.page_content for d in docs)


def test_lowercase_note_lifecycle_via_ask(tmp_path: Path):
    """端到端：刷新后 ask 的检索证据随 notes 变化（FakeLLM 只答有据时）。"""

    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    with open_service(settings, llm=FakeLLM(route="notes", grade="no")) as service:
        refused = service.ask("zebralpha 是什么？")
        assert refused.retrieved_count >= 1  # 能检索到但证据门拒答（grade=no）
    (notes_dir / "alpha.md").unlink()
    with open_service(settings, llm=FakeLLM(route="notes", grade="yes")) as service2:
        info = service2.index_info
        assert info.chunk_count == 0
        result = service2.ask("zebralpha 是什么？")
        assert result.code == "EMPTY_KNOWLEDGE_BASE"
        assert result.retrieved_count == 0


def test_incremental_embedding_failure_keeps_old_index(tmp_path: Path):
    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1, "beta.md": BETA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    failing = FailingOnTextEmbeddings()
    with open_service(settings, llm=FakeLLM(), embeddings=failing) as service:
        old_fp = service.index_info.notes_fingerprint
        (notes_dir / "alpha.md").write_text(
            "alpha 坏内容 FAILME 独特词不会被索引。\n", encoding="utf-8"
        )
        with pytest.raises(CompassError) as exc_info:
            service.refresh_index()
        assert exc_info.value.code == "INDEX_WRITE_FAILED"
        # 旧索引与旧 BM25 仍可用：指纹未变、旧内容仍可检索。
        assert service.index_info.notes_fingerprint == old_fp
        meta = dict(service.vector_store._collection.metadata or {})
        assert meta[KEY_NOTES_FP] == old_fp
        docs = service.retrieve("zebralpha")
        assert any("zebralpha" in d.page_content for d in docs)
        # 把文件改回原内容后刷新即恢复无变化状态（无需重建）。
        (notes_dir / "alpha.md").write_text(ALPHA_V1, encoding="utf-8")
        info = service.refresh_index()
        assert info.incremental is False
        assert info.notes_fingerprint == old_fp


def test_incremental_write_failure_rolls_back(tmp_path: Path, monkeypatch):
    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1, "beta.md": BETA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    with open_service(settings, llm=FakeLLM()) as service:
        old_ids = set(service.vector_store._collection.get(include=[])["ids"])
        (notes_dir / "alpha.md").write_text(
            "alpha 新版 独特词 zebralpha-v2。\n", encoding="utf-8"
        )
        collection = service.vector_store._collection
        real_upsert = collection.upsert

        def broken_upsert(*args, **kwargs):
            raise RuntimeError("disk full during upsert")

        monkeypatch.setattr(collection, "upsert", broken_upsert)
        with pytest.raises(CompassError) as exc_info:
            service.refresh_index()
        assert exc_info.value.code == "INDEX_WRITE_FAILED"
        monkeypatch.setattr(collection, "upsert", real_upsert)
        # 回滚后 ID 集合与更新前一致，旧内容仍可检索。
        assert set(collection.get(include=[])["ids"]) == old_ids
        docs = service.retrieve("zebralpha")
        assert any("zebralpha" in d.page_content for d in docs)
        # 恢复写入后刷新成功（此时才完成增量更新）。
        info = service.refresh_index()
        assert info.incremental is True
        docs = service.retrieve("zebralpha-v2")
        assert any("zebralpha-v2" in d.page_content for d in docs)


def test_incremental_verify_read_failure_rolls_back(tmp_path: Path, monkeypatch):
    # 写入完成后校验阶段读 ID 集合失败时也必须回滚到更新前快照，
    # 旧 collection 元数据指纹不变（不能留下 Chroma 已更新、manifest 仍旧的半更新）。
    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1, "beta.md": BETA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    with open_service(settings, llm=FakeLLM()) as service:
        collection = service.vector_store._collection
        old_ids = set(collection.get(include=[])["ids"])
        old_fp = service.index_info.notes_fingerprint
        (notes_dir / "alpha.md").write_text(
            "alpha 新版 独特词 zebralpha-v2。\n", encoding="utf-8"
        )
        real_get = collection.get
        calls = {"n": 0}

        def flaky_get(*args, **kwargs):
            if kwargs.get("include") == []:
                calls["n"] += 1
                if calls["n"] >= 2:
                    raise RuntimeError("read failed during verify")
            return real_get(*args, **kwargs)

        monkeypatch.setattr(collection, "get", flaky_get)
        with pytest.raises(CompassError) as exc_info:
            service.refresh_index()
        assert exc_info.value.code == "INDEX_READ_FAILED"
        monkeypatch.setattr(collection, "get", real_get)
        assert set(collection.get(include=[])["ids"]) == old_ids
        meta = dict(collection.metadata or {})
        assert meta[KEY_NOTES_FP] == old_fp
        assert service.index_info.notes_fingerprint == old_fp
        info = service.refresh_index()
        assert info.incremental is True


def test_orphan_chunk_cleaned_on_refresh(tmp_path: Path):
    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    with open_service(settings, llm=FakeLLM()) as service:
        collection = service.vector_store._collection
        orphan_id = "compass-chunk-" + "0" * 32
        collection.add(
            ids=[orphan_id],
            embeddings=[service.embeddings.embed_query("orphan unique zzzorphan")],
            documents=["孤儿 chunk 内容 zzzorphan 不属于任何笔记"],
            metadatas=[{"source": "ghost.md", KEY_CHUNK_ID: orphan_id}],
        )
        assert collection.count() == 2
        info = service.refresh_index()
        assert info.chunks_deleted == 1
        assert info.chunk_count == 1
        assert orphan_id not in set(collection.get(include=[])["ids"])
        docs = service.retrieve("zzzorphan")
        assert all("ghost.md" != d.metadata.get("source") for d in docs)


def test_legacy_random_id_index_falls_back_to_full_rebuild(tmp_path: Path):
    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1, "beta.md": BETA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    service = make_service(settings, llm=FakeLLM())
    try:
        collection = service.vector_store._collection
        stable_ids = list(collection.get(include=[])["ids"])
        assert all(i.startswith("compass-chunk-") for i in stable_ids)
        # 模拟旧版构建：删除稳定 ID 文档，写入随机 ID 文档（元数据指纹不变）。
        collection.delete(ids=stable_ids)
        service.vector_store.add_documents(
            [
                Document(page_content=ALPHA_V1.strip(), metadata={"source": "alpha.md"}),
                Document(page_content=BETA_V1.strip(), metadata={"source": "beta.md"}),
            ]
        )
        assert collection.count() == 2
    finally:
        close_service(service)

    (notes_dir / "alpha.md").write_text(
        "alpha 新版 独特词 zebralpha-v3。\n", encoding="utf-8"
    )
    with open_service(settings, llm=FakeLLM()) as service2:
        # 无法增量（身份不可靠）→ 安全全量重建，且不误报增量。
        assert service2.index_info.rebuilt is True
        assert service2.index_info.incremental is False
        assert service2.index_info.rebuild_reason == "notes_changed"
        ids = list(service2.vector_store._collection.get(include=[])["ids"])
        assert all(i.startswith("compass-chunk-") for i in ids)
        docs = service2.retrieve("zebralpha-v3")
        assert any("zebralpha-v3" in d.page_content for d in docs)


def test_incremental_can_be_disabled_via_settings(tmp_path: Path):
    from dataclasses import replace as _replace

    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    with open_service(settings, llm=FakeLLM()) as service:
        assert service.index_info.chunk_count == 1
    (notes_dir / "alpha.md").write_text(
        "alpha 新版 独特词 zebralpha-off。\n", encoding="utf-8"
    )
    disabled = _replace(settings, index_incremental_enabled=False)
    with open_service(disabled, llm=FakeLLM()) as service2:
        assert service2.index_info.rebuilt is True
        assert service2.index_info.incremental is False
        assert service2.index_info.rebuild_reason == "notes_changed"


def test_manager_update_existing_rejects_config_change(tmp_path: Path):
    """运行时刷新遇配置指纹变化 fail-closed，不静默全量重建。"""

    from dataclasses import replace as _replace

    notes_dir = write_notes(tmp_path / "notes", {"alpha.md": ALPHA_V1})
    settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma")
    with open_service(settings, llm=FakeLLM()) as service:
        changed = _replace(settings, embedding_model="hash-embed-v2")
        manager = IndexManager(changed, DeterministicHashEmbeddings(model_id="hash-embed-v2"))
        from llm_compass.indexing import load_and_split

        with pytest.raises(CompassError) as exc_info:
            manager.update_existing(service.vector_store, load_and_split(changed))
        assert exc_info.value.code == "INDEX_INCOMPATIBLE"
