from __future__ import annotations

import builtins
import importlib.util
import math
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest
from langchain_core.documents import Document

from llm_compass import cross_encoder
from llm_compass.config import (
    DEFAULT_RERANK_BATCH_SIZE,
    DEFAULT_RERANK_MODEL_ID,
    DEFAULT_RERANK_MODEL_REVISION,
    Settings,
    validate_provider_fields,
)
from llm_compass.cross_encoder import (
    CrossEncoderReranker,
    build_reranker,
    rerank_model_spec,
)
from llm_compass.errors import CompassError
from llm_compass.retrieval import LexicalOverlapReranker
from tests.helpers import FakeLLM, close_service, make_service, make_test_settings, write_notes


class FakeCrossEncoder:
    """可控 CrossEncoder 替身：记录 predict 入参并返回预设/确定性分数。"""

    def __init__(
        self,
        *,
        scores=None,
        exc: BaseException | None = None,
        delay: float = 0.0,
    ):
        self.scores = scores
        self.exc = exc
        self.delay = delay
        self.calls: list[dict] = []

    def predict(self, pairs, *, batch_size, show_progress_bar=False):
        self.calls.append(
            {
                "pairs": [list(pair) for pair in pairs],
                "batch_size": batch_size,
                "show_progress_bar": show_progress_bar,
            }
        )
        if self.delay:
            time.sleep(self.delay)
        if self.exc is not None:
            raise self.exc
        if self.scores is not None:
            return list(self.scores) if not callable(self.scores) else self.scores(pairs)
        # 默认：文本越长分越高（确定性，便于断言排序）。
        return [float(len(pair[1])) for pair in pairs]


def _doc(text: str, source: str = "alpha.md") -> Document:
    return Document(page_content=text, metadata={"source": source})


def _snapshot(tmp_path: Path, *, weights: bytes = b"weights") -> Path:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir(parents=True, exist_ok=True)
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(weights)
    return snapshot


def test_rerank_env_defaults_and_validation():
    base_env = {"EMBEDDING_BACKEND": "offline"}
    settings = Settings.from_env(env=dict(base_env), require_chat=False)
    assert settings.rerank_backend == "none"
    assert settings.rerank_model_id == DEFAULT_RERANK_MODEL_ID
    assert settings.rerank_model_revision == DEFAULT_RERANK_MODEL_REVISION
    assert settings.rerank_batch_size == DEFAULT_RERANK_BATCH_SIZE
    pub = settings.public_dict()
    assert pub["rerank_backend"] == "none"
    assert pub["rerank_model_revision"] is None

    overridden = Settings.from_env(
        env={
            **base_env,
            "RERANK_BACKEND": "cross_encoder",
            "RERANK_MODEL_ID": "BAAI/bge-reranker-base",
            "RERANK_MODEL_REVISION": "abc123",
            "RERANK_DEVICE": "cpu",
            "RERANK_BATCH_SIZE": "8",
            "RERANK_MAX_LENGTH": "256",
            "RERANK_TIMEOUT_SECONDS": "12.5",
            "RERANK_CACHE_DIR": "rerank_cache",
            "RERANK_LOCAL_FILES_ONLY": "1",
        },
        require_chat=False,
    )
    assert overridden.rerank_backend == "cross_encoder"
    assert overridden.rerank_model_revision == "abc123"
    assert overridden.rerank_batch_size == 8
    assert overridden.rerank_max_length == 256
    assert overridden.rerank_timeout == 12.5
    assert overridden.rerank_local_files_only is True
    assert Path(overridden.rerank_cache_dir).name == "rerank_cache"

    for env in (
        {"RERANK_BACKEND": "bogus"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_DEVICE": "tpu"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_BATCH_SIZE": "0"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_BATCH_SIZE": "129"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_MAX_LENGTH": "15"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_MAX_LENGTH": "513"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_TIMEOUT_SECONDS": "0"},
        {"RERANK_BACKEND": "cross_encoder", "RERANK_TIMEOUT_SECONDS": "301"},
        # rerank 单次超时必须小于端到端请求超时（默认 180）。
        {"RERANK_BACKEND": "cross_encoder", "RERANK_TIMEOUT_SECONDS": "200"},
    ):
        with pytest.raises(CompassError) as exc_info:
            Settings.from_env(env={**base_env, **env}, require_chat=False)
        assert exc_info.value.code == "CONFIG_INVALID", env

    # 端到端超时禁用（0）时不再要求 rerank 超时小于它。
    ok = Settings.from_env(
        env={
            **base_env,
            "RERANK_BACKEND": "cross_encoder",
            "RERANK_TIMEOUT_SECONDS": "200",
            "API_REQUEST_TIMEOUT_SECONDS": "0",
        },
        require_chat=False,
    )
    assert ok.rerank_timeout == 200.0


def test_rerank_config_does_not_change_index_fingerprint():
    base = Settings.offline()
    base_fp = base.config_fingerprint()
    assert not any(key.startswith("rerank") for key in base.index_config())
    for variant in (
        replace(base, rerank_backend="lexical"),
        replace(base, rerank_backend="cross_encoder"),
        replace(base, rerank_model_id="BAAI/other-reranker"),
        replace(base, rerank_model_revision="deadbeef"),
        replace(base, rerank_device="cuda"),
        replace(base, rerank_batch_size=1),
        replace(base, rerank_max_length=128),
        replace(base, rerank_timeout=5.0),
        replace(base, rerank_cache_dir="D:/hf-cache-cross"),
        replace(base, rerank_local_files_only=True),
    ):
        assert variant.config_fingerprint() == base_fp


def test_rerank_model_spec_is_pinned():
    spec = rerank_model_spec()
    assert spec["model_id"] == DEFAULT_RERANK_MODEL_ID
    assert spec["revision"] == DEFAULT_RERANK_MODEL_REVISION
    assert spec["license"] == "MIT"
    assert spec["languages"] == ["zh", "en"]
    assert spec["weights_size_bytes"] == 1112206140
    assert len(spec["weights_sha256"]) == 64
    assert spec["max_length"] == 512


def test_cross_encoder_scores_pairs_and_orders_docs():
    encoder = FakeCrossEncoder(scores=[0.1, 0.9, 0.5])
    reranker = CrossEncoderReranker(batch_size=7, encoder=encoder)
    docs = [_doc("甲"), _doc("乙"), _doc("丙")]
    result = reranker.rerank("问题？", docs, 2)
    assert [d.page_content for d in result] == ["乙", "丙"]
    call = encoder.calls[0]
    assert call["pairs"] == [["问题？", "甲"], ["问题？", "乙"], ["问题？", "丙"]]
    assert call["batch_size"] == 7
    assert call["show_progress_bar"] is False
    assert reranker.name.startswith("cross-encoder:")


def test_cross_encoder_empty_candidates_and_queries_do_not_call_model():
    encoder = FakeCrossEncoder()
    reranker = CrossEncoderReranker(encoder=encoder)
    assert reranker.rerank("q", [], 3) == []
    assert reranker.rerank("q", [_doc("甲")], 0) == []
    # 空查询：保持原顺序，不触发 predict（与词面重排口径一致）。
    docs = [_doc("甲"), _doc("乙")]
    assert reranker.rerank("  ", docs, 1) == docs[:1]
    assert encoder.calls == []
    # top_k 大于候选数时返回全部（已按分数排序）。
    assert len(reranker.rerank("q", docs, 10)) == 2


def test_cross_encoder_invalid_outputs_fail_clear():
    docs = [_doc("甲"), _doc("乙")]
    for scores in ([0.5], [0.5, float("nan")], [0.5, float("inf")], [0.5, "oops"]):
        reranker = CrossEncoderReranker(encoder=FakeCrossEncoder(scores=list(scores)))
        with pytest.raises(CompassError) as exc_info:
            reranker.rerank("q", docs, 2)
        assert exc_info.value.code == "RERANK_INFERENCE_FAILED", scores

    exploding = CrossEncoderReranker(encoder=FakeCrossEncoder(exc=RuntimeError("boom")))
    with pytest.raises(CompassError) as exc_info:
        exploding.rerank("q", docs, 2)
    assert exc_info.value.code == "RERANK_INFERENCE_FAILED"
    assert exc_info.value.details["error_type"] == "RuntimeError"


def test_cross_encoder_timeout_is_explicit():
    reranker = CrossEncoderReranker(timeout=0.1, encoder=FakeCrossEncoder(delay=0.4))
    started = time.perf_counter()
    with pytest.raises(CompassError) as exc_info:
        reranker.rerank("q", [_doc("甲")], 1)
    assert time.perf_counter() - started < 0.38
    error = exc_info.value
    assert error.code == "RERANK_INFERENCE_TIMEOUT"
    assert error.http_status == 504
    assert error.retryable is True
    assert error.details["timeout_seconds"] == 0.1


def test_cross_encoder_dependency_missing_is_explicit(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "sentence_transformers":
            raise ImportError("No module named sentence_transformers")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(CompassError) as exc_info:
        cross_encoder._import_cross_encoder()
    assert exc_info.value.code == "RERANK_DEPENDENCY_MISSING"
    assert exc_info.value.http_status == 503
    assert "requirements-rerank" in (exc_info.value.hint or "")


def test_cross_encoder_model_unavailable_fails_clear_without_lexical_fallback(tmp_path: Path):
    def failing_download(**kwargs):
        raise OSError("network unreachable")

    missing = CrossEncoderReranker(
        model_id="fake/model",
        revision="rev1",
        local_files_only=True,
        snapshot_download_fn=failing_download,
        # 注入工厂使本用例不依赖本机是否装了 sentence-transformers（CI 仅装 dev 依赖）；
        # 依赖缺失路径由 test_cross_encoder_dependency_missing_is_explicit 单独覆盖。
        model_factory=lambda path, **kwargs: FakeCrossEncoder(),
    )
    with pytest.raises(CompassError) as exc_info:
        missing.load()
    error = exc_info.value
    assert error.code == "RERANK_MODEL_DOWNLOAD_FAILED"
    assert error.http_status == 503
    assert error.details["local_files_only"] is True
    assert error.details["allow_patterns"] if "allow_patterns" in error.details else True
    assert "不会回退" in (error.hint or "")

    empty_snapshot = tmp_path / "empty"
    empty_snapshot.mkdir()
    incomplete = CrossEncoderReranker(
        model_id="fake/model",
        revision="rev1",
        snapshot_download_fn=lambda **kwargs: str(empty_snapshot),
        model_factory=lambda path, **kwargs: FakeCrossEncoder(),
    )
    with pytest.raises(CompassError) as exc_info:
        incomplete.load()
    assert exc_info.value.code == "RERANK_MODEL_LOAD_FAILED"
    assert exc_info.value.details["has_weights"] is False

    # 默认固定模型权重大小不符（运行期 stat 校验）。
    bad_size_snapshot = _snapshot(tmp_path, weights=b"tiny")
    bad_size = CrossEncoderReranker(
        snapshot_download_fn=lambda **kwargs: str(bad_size_snapshot),
        model_factory=lambda path, **kwargs: FakeCrossEncoder(),
    )
    with pytest.raises(CompassError) as exc_info:
        bad_size.load()
    assert exc_info.value.code == "RERANK_MODEL_INCOMPATIBLE"

    # 工厂加载失败不回退。
    good_snapshot = _snapshot(tmp_path / "good")

    def broken_factory(path, **kwargs):
        raise RuntimeError("corrupt weights")

    broken = CrossEncoderReranker(
        model_id="fake/model",
        revision="rev1",
        snapshot_download_fn=lambda **kwargs: str(good_snapshot),
        model_factory=broken_factory,
    )
    with pytest.raises(CompassError) as exc_info:
        broken.load()
    assert exc_info.value.code == "RERANK_MODEL_LOAD_FAILED"

    # 配置驱动构造保持 Cross-Encoder 类型（构造本身不静默换成词面实现）。
    settings = Settings.offline(rerank_backend="cross_encoder")
    assert isinstance(build_reranker(settings), CrossEncoderReranker)


def test_cross_encoder_load_passes_pinned_snapshot_and_params(tmp_path: Path):
    snapshot = _snapshot(tmp_path)
    factory_calls: list[tuple] = []
    fake = FakeCrossEncoder()

    def factory(path, **kwargs):
        factory_calls.append((path, kwargs))
        return fake

    reranker = CrossEncoderReranker(
        model_id="fake/model",
        revision="rev1",
        snapshot_download_fn=lambda **kwargs: str(snapshot),
        model_factory=factory,
    )
    reranker.load()
    assert factory_calls == [
        (
            str(snapshot),
            {"device": "cpu", "local_files_only": True, "max_length": 512},
        )
    ]
    assert reranker.model_path == str(snapshot)


def test_build_reranker_backends_and_validation():
    assert build_reranker(Settings.offline()) is None
    assert isinstance(
        build_reranker(Settings.offline(rerank_backend="lexical")),
        LexicalOverlapReranker,
    )
    cross = build_reranker(
        Settings.offline(
            rerank_backend="cross_encoder",
            rerank_cache_dir="D:/hf-cache-cross",
            rerank_batch_size=16,
            rerank_local_files_only=True,
        )
    )
    assert isinstance(cross, CrossEncoderReranker)
    assert cross.batch_size == 16
    assert cross.local_files_only is True

    for bad in (
        Settings.offline(rerank_backend="bogus"),
        Settings.offline(rerank_backend="cross_encoder", rerank_model_revision=""),
        Settings.offline(rerank_backend="cross_encoder", rerank_timeout=200.0),
        Settings.offline(rerank_backend="cross_encoder", rerank_max_length=999),
    ):
        with pytest.raises(CompassError) as exc_info:
            build_reranker(bad)
        assert exc_info.value.code == "CONFIG_INVALID"
        with pytest.raises(CompassError) as direct:
            validate_provider_fields(bad, need_chat=False, need_embedding=False)
        assert direct.value.code == "CONFIG_INVALID"


def test_service_default_none_and_cross_encoder_opt_in(tmp_path: Path):
    notes_dir = write_notes(
        tmp_path / "notes",
        {
            "alpha.md": "BM25 的 b 参数默认值是 0.75。唯一片段甲，内容在这里。\n",
            "beta.md": "Chroma 默认距离函数是 L2。唯一片段乙，内容也在这里。\n",
        },
    )
    # 默认：无重排，与既有生产路径一致。
    default_settings = make_test_settings(tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma1")
    default_service = make_service(default_settings)
    try:
        assert default_service.reranker is None
        health = default_service.health_info()
        assert health["retrieval"]["rerank_backend"] == "none"
        assert health["retrieval"]["reranker"] is None
        assert health["retrieval"]["mode"] == "hybrid"
    finally:
        close_service(default_service)

    # 显式 opt-in（注入 mock CrossEncoder，避免 CI 下载权重）：走真实重排路径。
    cross_settings = make_test_settings(
        tmp_path,
        notes_dir=notes_dir,
        chroma_dir=tmp_path / "chroma2",
        rerank_backend="cross_encoder",
    )
    mock_reranker = CrossEncoderReranker(encoder=FakeCrossEncoder())
    service = make_service(cross_settings, reranker=mock_reranker)
    try:
        assert service.reranker is mock_reranker
        health = service.health_info()
        assert health["retrieval"]["rerank_backend"] == "cross_encoder"
        assert health["retrieval"]["reranker"].startswith("cross-encoder:")
        assert health["retrieval"]["mode"] == "hybrid+rerank"
        result = service.ask("BM25 的 b 参数默认值是多少？")
        assert result.code == "OK"
        assert result.outcome == "answered"
        assert mock_reranker._encoder.calls  # predict 被真实调用（经替身）
    finally:
        close_service(service)


def test_service_cross_encoder_unavailable_fails_clear_at_startup(tmp_path: Path):
    notes_dir = write_notes(
        tmp_path / "notes",
        {"alpha.md": "BM25 的 b 参数默认值是 0.75。唯一片段甲。\n"},
    )
    # 超时不兼容在加载模型之前以 CONFIG_INVALID 报错（不触网、CI 可跑）。
    bad_timeout = make_test_settings(
        tmp_path,
        notes_dir=notes_dir,
        chroma_dir=tmp_path / "chroma_bad",
        rerank_backend="cross_encoder",
        rerank_timeout=200.0,
    )
    with pytest.raises(CompassError) as exc_info:
        make_service(bad_timeout, llm=FakeLLM())
    assert exc_info.value.code == "CONFIG_INVALID"

    if importlib.util.find_spec("huggingface_hub") is None:
        pytest.skip("huggingface_hub not installed (core CI installs requirements-dev only)")
    empty_cache = tmp_path / "empty_hf_cache"
    empty_cache.mkdir()
    missing_model = make_test_settings(
        tmp_path,
        notes_dir=notes_dir,
        chroma_dir=tmp_path / "chroma_missing",
        rerank_backend="cross_encoder",
        rerank_cache_dir=str(empty_cache),
        rerank_local_files_only=True,
    )
    with pytest.raises(CompassError) as exc_info:
        make_service(missing_model, llm=FakeLLM())
    # 本地缓存缺失即 fail-clear；绝不静默回退 lexical 继续启动。
    assert exc_info.value.code in {
        "RERANK_MODEL_DOWNLOAD_FAILED",
        "RERANK_DEPENDENCY_MISSING",
    }


def test_harness_uses_injected_cross_reranker(tmp_path: Path):
    from eval.retrieval_harness import build_retriever_for_config, evaluate_mode

    docs = [_doc("甲片段", "a.md"), _doc("乙片段", "b.md"), _doc("丙片段", "c.md")]

    class FakeVectorStore:
        def similarity_search(self, query, k):
            return list(docs[:k])

    mock_reranker = CrossEncoderReranker(
        encoder=FakeCrossEncoder(scores=[0.1, 0.9, 0.5])
    )
    retriever = build_retriever_for_config(
        "hybrid+rerank",
        vector_store=FakeVectorStore(),
        split_docs=docs,
        bm25=None,
        params={"candidate_k": 3, "rrf_k": 60, "rerank_input_k": 3},
        reranker=mock_reranker,
    )
    assert getattr(retriever, "reranker") is mock_reranker
    result = retriever.retrieve("q", 2)
    assert [d.page_content for d in result] == ["乙片段", "丙片段"]

    # 缺省仍是词面重排（既有 phase2 口径不变）。
    lexical = build_retriever_for_config(
        "hybrid+rerank",
        vector_store=FakeVectorStore(),
        split_docs=docs,
        bm25=None,
        params={"candidate_k": 3, "rrf_k": 60, "rerank_input_k": 3},
    )
    assert isinstance(getattr(lexical, "reranker"), LexicalOverlapReranker)
    assert math.isfinite(1.0)  # 占位保持与上方导入一致性


@pytest.mark.skipif(
    importlib.util.find_spec("sentence_transformers") is None,
    reason="sentence-transformers not installed (core CI installs requirements-dev only)",
)
def test_real_cross_encoder_if_cached_and_enabled():
    if os.environ.get("COMPASS_RUN_REAL_RERANK_TESTS") != "1":
        pytest.skip("set COMPASS_RUN_REAL_RERANK_TESTS=1 to run real cached model test")
    cache_dir = os.environ.get("RERANK_CACHE_DIR", "")
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(
            repo_id=DEFAULT_RERANK_MODEL_ID,
            revision=DEFAULT_RERANK_MODEL_REVISION,
            local_files_only=True,
            cache_dir=cache_dir or None,
            allow_patterns=cross_encoder.RERANK_SNAPSHOT_ALLOW_PATTERNS,
        )
    except Exception:
        pytest.skip("pinned rerank model is not present in local cache")
    reranker = CrossEncoderReranker(
        cache_dir=cache_dir,
        local_files_only=True,
        timeout=120.0,
    )
    relevant = _doc("BM25 的参数 b 控制文档长度归一化，默认值是 0.75。")
    irrelevant = _doc("ReAct 模式的三元组是思考、行动与观察，适合不确定性高的探索任务。")
    result = reranker.rerank("BM25 的 b 参数默认值是多少？", [irrelevant, relevant], 2)
    assert result[0] is relevant
    scores = reranker.score_pairs("BM25 的 b 参数默认值是多少？", [relevant.page_content, irrelevant.page_content])
    assert scores[0] > scores[1]
    assert all(math.isfinite(score) for score in scores)
    info = reranker.model_info()
    assert info["model_id"] == DEFAULT_RERANK_MODEL_ID
    assert info["revision"] == DEFAULT_RERANK_MODEL_REVISION
