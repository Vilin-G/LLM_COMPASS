from __future__ import annotations

import builtins
import importlib.util
import time
from dataclasses import replace
from pathlib import Path

import pytest
from langchain_core.documents import Document

from llm_compass import semantic
from llm_compass.config import (
    DEFAULT_SEMANTIC_MODEL_ID,
    DEFAULT_SEMANTIC_MODEL_REVISION,
    DEFAULT_SEMANTIC_QUERY_INSTRUCTION,
    Settings,
)
from llm_compass.errors import CompassError
from llm_compass.indexing import IndexManager, close_vector_store
from llm_compass.offline import DeterministicHashEmbeddings
from llm_compass.providers import build_embeddings
from llm_compass.semantic import LocalSemanticEmbeddings, semantic_model_spec
from tests.helpers import write_notes


class FakeEncoder:
    def __init__(self, dimension: int = 4, output=None):
        self.dimension = dimension
        self.calls: list[dict] = []
        self.output = output

    def get_embedding_dimension(self):
        return self.dimension

    def encode(
        self,
        texts,
        *,
        batch_size,
        normalize_embeddings,
        convert_to_numpy,
        show_progress_bar,
    ):
        self.calls.append(
            {
                "texts": list(texts),
                "batch_size": batch_size,
                "normalize_embeddings": normalize_embeddings,
                "convert_to_numpy": convert_to_numpy,
                "show_progress_bar": show_progress_bar,
            }
        )
        if self.output is not None:
            return self.output
        return [[1.0] + [0.0] * (self.dimension - 1) for _ in texts]


def test_semantic_env_defaults_and_validation():
    settings = Settings.from_env(env={"EMBEDDING_BACKEND": "semantic"}, require_chat=False)
    assert settings.embedding_backend == "semantic"
    assert settings.embedding_model == DEFAULT_SEMANTIC_MODEL_ID
    assert settings.semantic_model_revision == DEFAULT_SEMANTIC_MODEL_REVISION
    assert settings.semantic_query_instruction == DEFAULT_SEMANTIC_QUERY_INSTRUCTION
    assert settings.semantic_doc_instruction == ""
    assert settings.semantic_normalize is True
    assert settings.semantic_device == "cpu"
    assert settings.api_key == ""

    overridden = Settings.from_env(
        env={
            "EMBEDDING_BACKEND": "semantic",
            "SEMANTIC_MODEL_ID": "BAAI/bge-small-zh-v1.5",
            "SEMANTIC_MODEL_REVISION": "abc123",
            "SEMANTIC_QUERY_INSTRUCTION": "query: ",
            "SEMANTIC_DOC_INSTRUCTION": "passage: ",
            "SEMANTIC_NORMALIZE": "false",
            "SEMANTIC_TIMEOUT_SECONDS": "12.5",
            "SEMANTIC_BATCH_SIZE": "8",
            "SEMANTIC_DEVICE": "cpu",
            "SEMANTIC_CACHE_DIR": "model_cache",
            "SEMANTIC_LOCAL_FILES_ONLY": "1",
        },
        require_chat=False,
    )
    assert overridden.semantic_model_revision == "abc123"
    assert overridden.semantic_query_instruction == "query: "
    assert overridden.semantic_doc_instruction == "passage: "
    assert overridden.semantic_normalize is False
    assert overridden.semantic_timeout == 12.5
    assert overridden.semantic_batch_size == 8
    assert overridden.semantic_local_files_only is True
    assert Path(overridden.semantic_cache_dir).name == "model_cache"

    for key, value in (
        ("SEMANTIC_DEVICE", "tpu"),
        ("SEMANTIC_TIMEOUT_SECONDS", "0"),
        ("SEMANTIC_TIMEOUT_SECONDS", "301"),
        ("SEMANTIC_BATCH_SIZE", "0"),
        ("SEMANTIC_BATCH_SIZE", "200"),
        ("SEMANTIC_NORMALIZE", "maybe"),
    ):
        with pytest.raises(CompassError) as exc_info:
            Settings.from_env(
                env={"EMBEDDING_BACKEND": "semantic", key: value}, require_chat=False
            )
        assert exc_info.value.code == "CONFIG_INVALID"
        assert exc_info.value.hint or exc_info.value.details


def test_semantic_config_fingerprint_covers_model_revision_instructions_and_normalization():
    base = Settings.semantic()
    base_fp = base.config_fingerprint()
    variants = [
        replace(base, embedding_model="BAAI/other-model"),
        replace(base, semantic_model_revision="deadbeef"),
        replace(base, semantic_query_instruction="query: "),
        replace(base, semantic_doc_instruction="passage: "),
        replace(base, semantic_normalize=False),
        replace(base, semantic_embedding_dim=384),
        replace(base, chunk_size=400),
        replace(base, chunk_overlap=20),
        replace(base, distance_space="cosine"),
    ]
    for variant in variants:
        assert variant.config_fingerprint() != base_fp
    # 与向量表示/索引无关的运行参数不改变指纹
    for runtime_only in (
        replace(base, semantic_cache_dir="D:/hf-cache"),
        replace(base, semantic_device="cpu"),
        replace(base, semantic_batch_size=8),
        replace(base, semantic_timeout=10.0),
        replace(base, semantic_local_files_only=True),
        replace(base, candidate_k=40, rrf_k=10),
    ):
        assert runtime_only.config_fingerprint() == base_fp

    spec = semantic_model_spec()
    assert spec["model_id"] == DEFAULT_SEMANTIC_MODEL_ID
    assert spec["revision"] == DEFAULT_SEMANTIC_MODEL_REVISION
    assert spec["license"] == "MIT"
    assert spec["weights_size_bytes"] == 95827648
    assert len(spec["weights_sha256"]) == 64
    assert "not-installed" in spec["dependency_versions"].values() or any(
        version != "not-installed" for version in spec["dependency_versions"].values()
    )


def test_semantic_embeddings_apply_query_doc_instructions_and_pass_normalize_flag():
    encoder = FakeEncoder(dimension=4)
    embeddings = LocalSemanticEmbeddings(
        embedding_dim=4,
        query_instruction="为问题生成向量：",
        doc_instruction="文档：",
        normalize=True,
        batch_size=8,
        encoder=encoder,
    )
    query_vector = embeddings.embed_query("BM25 的 b 参数")
    assert query_vector == [1.0, 0.0, 0.0, 0.0]
    assert encoder.calls[-1]["texts"] == ["为问题生成向量：BM25 的 b 参数"]
    assert encoder.calls[-1]["normalize_embeddings"] is True
    assert encoder.calls[-1]["batch_size"] == 8

    docs = embeddings.embed_documents(["片段甲", "片段乙"])
    assert len(docs) == 2
    assert encoder.calls[-1]["texts"] == ["文档：片段甲", "文档：片段乙"]

    no_norm = LocalSemanticEmbeddings(
        embedding_dim=4, normalize=False, encoder=FakeEncoder(dimension=4)
    )
    no_norm.embed_query("q")
    assert no_norm._encoder.calls[-1]["normalize_embeddings"] is False


def test_semantic_dependency_missing_is_explicit_and_never_falls_back_to_hash(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "sentence_transformers":
            raise ImportError("No module named sentence_transformers")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(CompassError) as exc_info:
        semantic._import_sentence_transformers()
    assert exc_info.value.code == "SEMANTIC_DEPENDENCY_MISSING"
    assert exc_info.value.http_status == 503
    assert "requirements-semantic" in (exc_info.value.hint or "")

    embeddings = LocalSemanticEmbeddings(embedding_dim=4)
    with pytest.raises(CompassError) as exc_info:
        embeddings.embed_query("会失败")
    assert exc_info.value.code == "SEMANTIC_DEPENDENCY_MISSING"


def test_semantic_download_failure_is_clear_and_does_not_silently_use_hash():
    calls: list[dict] = []

    def failing_download(**kwargs):
        calls.append(kwargs)
        raise OSError("network unreachable")

    embeddings = LocalSemanticEmbeddings(
        embedding_dim=4,
        local_files_only=True,
        snapshot_download_fn=failing_download,
        # 注入工厂使本用例不依赖本机是否装了 sentence-transformers（CI 仅装 dev 依赖）；
        # 依赖缺失路径由 test_semantic_dependency_missing_is_explicit 单独覆盖。
        model_factory=lambda path, **kwargs: FakeEncoder(),
    )
    with pytest.raises(CompassError) as exc_info:
        embeddings.embed_query("semantic probe")
    error = exc_info.value
    assert error.code == "SEMANTIC_MODEL_DOWNLOAD_FAILED"
    assert error.http_status == 503
    assert error.details["model"] == DEFAULT_SEMANTIC_MODEL_ID
    assert error.details["revision"] == DEFAULT_SEMANTIC_MODEL_REVISION
    assert error.details["local_files_only"] is True
    assert "不会回退到 hash" in (error.hint or "")
    assert calls and calls[0]["local_files_only"] is True
    # build_embeddings 返回真实语义后端，而不是 hash 后端
    built = build_embeddings(
        Settings.semantic(
            semantic_local_files_only=True,
            semantic_embedding_dim=4,
            semantic_timeout=0.1,
        )
    )
    assert isinstance(built, LocalSemanticEmbeddings)
    assert not isinstance(built, DeterministicHashEmbeddings)
    assert not isinstance(
        LocalSemanticEmbeddings(snapshot_download_fn=failing_download),
        DeterministicHashEmbeddings,
    )


def test_semantic_model_loading_incompatible_dimension_and_load_failure(tmp_path: Path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"weights")
    factory_calls: list[tuple] = []

    def factory(path, **kwargs):
        factory_calls.append((path, kwargs))
        return FakeEncoder(dimension=4)

    embeddings = LocalSemanticEmbeddings(
        embedding_dim=4,
        snapshot_download_fn=lambda **kwargs: str(snapshot),
        model_factory=factory,
    )
    assert embeddings.embed_query("hello") == [1.0, 0.0, 0.0, 0.0]
    assert factory_calls == [(str(snapshot), {"device": "cpu", "local_files_only": True})]
    assert embeddings.model_path == str(snapshot)
    assert embeddings.loaded_dimension == 4

    def wrong_dim_factory(path, **kwargs):
        return FakeEncoder(dimension=3)

    wrong_dim = LocalSemanticEmbeddings(
        embedding_dim=4,
        snapshot_download_fn=lambda **kwargs: str(snapshot),
        model_factory=wrong_dim_factory,
    )
    with pytest.raises(CompassError) as exc_info:
        wrong_dim.embed_query("hello")
    assert exc_info.value.code == "SEMANTIC_MODEL_INCOMPATIBLE"
    assert exc_info.value.details["actual_dimension"] == 3
    assert exc_info.value.details["expected_dimension"] == 4

    def broken_factory(path, **kwargs):
        raise RuntimeError("corrupt weights")

    broken = LocalSemanticEmbeddings(
        embedding_dim=4,
        snapshot_download_fn=lambda **kwargs: str(snapshot),
        model_factory=broken_factory,
    )
    with pytest.raises(CompassError) as exc_info:
        broken.embed_query("hello")
    assert exc_info.value.code == "SEMANTIC_MODEL_LOAD_FAILED"
    assert exc_info.value.details["error_type"] == "RuntimeError"

    empty_snapshot = tmp_path / "empty_snapshot"
    empty_snapshot.mkdir()
    incomplete = LocalSemanticEmbeddings(
        embedding_dim=4,
        snapshot_download_fn=lambda **kwargs: str(empty_snapshot),
        model_factory=factory,
    )
    with pytest.raises(CompassError) as exc_info:
        incomplete.embed_query("hello")
    assert exc_info.value.code == "SEMANTIC_MODEL_LOAD_FAILED"
    assert exc_info.value.details["has_weights"] is False


def test_semantic_inference_timeout_and_failures_are_explicit():
    class SlowEncoder:
        def encode(self, texts, **kwargs):
            time.sleep(0.4)
            return [[1.0, 0.0] for _ in texts]

    slow = LocalSemanticEmbeddings(
        embedding_dim=2, timeout=0.1, encoder=SlowEncoder()
    )
    started = time.perf_counter()
    with pytest.raises(CompassError) as exc_info:
        slow.embed_query("slow")
    elapsed = time.perf_counter() - started
    assert elapsed < 0.38
    error = exc_info.value
    assert error.code == "SEMANTIC_INFERENCE_TIMEOUT"
    assert error.http_status == 504
    assert error.retryable is True
    assert error.details["timeout_seconds"] == 0.1

    class RaisingEncoder:
        def encode(self, texts, **kwargs):
            raise RuntimeError("boom")

    with pytest.raises(CompassError) as exc_info:
        LocalSemanticEmbeddings(embedding_dim=2, encoder=RaisingEncoder()).embed_query("q")
    assert exc_info.value.code == "SEMANTIC_INFERENCE_FAILED"

    wrong_shape = FakeEncoder(dimension=2, output=[[1.0, 0.0]])
    with pytest.raises(CompassError) as exc_info:
        LocalSemanticEmbeddings(embedding_dim=2, encoder=wrong_shape).embed_documents(
            ["a", "b"]
        )
    assert exc_info.value.code == "SEMANTIC_INFERENCE_FAILED"

    wrong_vector_dim = FakeEncoder(dimension=2, output=[[1.0, 0.0, 0.0]])
    with pytest.raises(CompassError) as exc_info:
        LocalSemanticEmbeddings(embedding_dim=2, encoder=wrong_vector_dim).embed_query("a")
    assert exc_info.value.code == "SEMANTIC_MODEL_INCOMPATIBLE"


def test_semantic_index_incompatibility_when_model_revision_or_instruction_changes(tmp_path: Path):
    notes_dir = write_notes(
        tmp_path / "notes",
        {
            "alpha.md": "BM25 的 b 参数默认值是 0.75。唯一片段甲。",
            "beta.md": "Chroma 默认距离函数是 L2。唯一片段乙。",
        },
    )
    base_settings = Settings.semantic(
        notes_dir=notes_dir,
        chroma_dir=tmp_path / "chroma",
        semantic_embedding_dim=4,
    )
    fake_embeddings = DeterministicHashEmbeddings(dimension=4, model_id="fake-semantic-test")
    split_docs = [
        Document(
            page_content=notes_dir.joinpath("alpha.md").read_text(encoding="utf-8"),
            metadata={"source": "alpha.md"},
        ),
        Document(
            page_content=notes_dir.joinpath("beta.md").read_text(encoding="utf-8"),
            metadata={"source": "beta.md"},
        ),
    ]
    store, info = IndexManager(base_settings, fake_embeddings).ensure_index(
        split_docs, rebuild=True
    )
    assert info.rebuilt is True
    assert info.semantic_model_revision == DEFAULT_SEMANTIC_MODEL_REVISION
    meta = dict(store._collection.metadata or {})
    assert meta["compass_semantic_model_revision"] == DEFAULT_SEMANTIC_MODEL_REVISION
    assert meta["compass_semantic_query_instruction"] == DEFAULT_SEMANTIC_QUERY_INSTRUCTION
    close_vector_store(store)

    for changed in (
        replace(base_settings, semantic_model_revision="another-revision"),
        replace(base_settings, semantic_query_instruction="query: "),
        replace(base_settings, semantic_doc_instruction="passage: "),
        replace(base_settings, semantic_normalize=False),
    ):
        with pytest.raises(CompassError) as exc_info:
            IndexManager(changed, fake_embeddings).ensure_index(split_docs)
        error = exc_info.value
        assert error.code == "INDEX_INCOMPATIBLE"
        assert error.http_status == 409
        assert "semantic_model_revision" in error.details["changed_fields"] or any(
            field.startswith("semantic_") for field in error.details["changed_fields"]
        )


@pytest.mark.skipif(
    importlib.util.find_spec("sentence_transformers") is None,
    reason="sentence-transformers not installed (core CI installs requirements-dev only)",
)
def test_real_semantic_model_if_cached_and_enabled():
    import os

    if os.environ.get("COMPASS_RUN_REAL_SEMANTIC_TESTS") != "1":
        pytest.skip("set COMPASS_RUN_REAL_SEMANTIC_TESTS=1 to run real cached model test")
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(
            repo_id=DEFAULT_SEMANTIC_MODEL_ID,
            revision=DEFAULT_SEMANTIC_MODEL_REVISION,
            local_files_only=True,
        )
    except Exception:
        pytest.skip("pinned semantic model is not present in user cache")
    settings = Settings.semantic(semantic_local_files_only=True)
    embeddings = LocalSemanticEmbeddings.from_settings(settings)
    vector = embeddings.embed_query("BM25 的 b 参数默认值是多少？")
    vector_again = embeddings.embed_query("BM25 的 b 参数默认值是多少？")
    assert len(vector) == 512
    norm = sum(value * value for value in vector) ** 0.5
    assert norm == pytest.approx(1.0, abs=1e-4)
    assert max(abs(a - b) for a, b in zip(vector, vector_again)) < 1e-6
    docs = embeddings.embed_documents(["BM25 的 b 参数默认值是 0.75。", "Reducer 合并新旧值。"])
    assert len(docs) == 2 and all(len(item) == 512 for item in docs)
    info = embeddings.model_info()
    assert info["model_id"] == DEFAULT_SEMANTIC_MODEL_ID
    assert info["revision"] == DEFAULT_SEMANTIC_MODEL_REVISION
    assert info["loaded_dimension"] == 512
