"""本机 CPU 真实语义嵌入后端（BAAI/bge-small-zh-v1.5，固定 revision）。

设计边界：
- 模型来自 Hugging Face（MIT 许可），固定精确 revision，默认缓存在用户缓存目录
  （``~/.cache/huggingface`` 或 ``SEMANTIC_CACHE_DIR``），工作树不提交权重；
- 查询与文档使用不同指令/前缀；输出向量统一 L2 归一化；
- 依赖缺失、模型下载/加载失败、模型不兼容、推理超时都抛出明确的 ``CompassError``，
  **绝不静默回退到 hash 嵌入**。
"""

from __future__ import annotations

import importlib.metadata
import queue
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from langchain_core.embeddings import Embeddings

from .config import (
    DEFAULT_SEMANTIC_BATCH_SIZE,
    DEFAULT_SEMANTIC_DEVICE,
    DEFAULT_SEMANTIC_DOC_INSTRUCTION,
    DEFAULT_SEMANTIC_EMBEDDING_DIM,
    DEFAULT_SEMANTIC_MODEL_ID,
    DEFAULT_SEMANTIC_MODEL_REVISION,
    DEFAULT_SEMANTIC_NORMALIZE,
    DEFAULT_SEMANTIC_QUERY_INSTRUCTION,
    DEFAULT_SEMANTIC_TIMEOUT_SECONDS,
    SEMANTIC_DEVICES,
    Settings,
    validate_provider_fields,
)
from .errors import CompassError

SEMANTIC_MODEL_REPO_URL = "https://huggingface.co/BAAI/bge-small-zh-v1.5"
SEMANTIC_MODEL_LICENSE = "MIT"
SEMANTIC_MODEL_WEIGHTS_FILE = "model.safetensors"
SEMANTIC_MODEL_WEIGHTS_SIZE_BYTES = 95827648
SEMANTIC_MODEL_WEIGHTS_SHA256 = (
    "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
)
SEMANTIC_MODEL_POOLING = "cls"
SEMANTIC_MODEL_MAX_SEQUENCE_LENGTH = 512
SEMANTIC_MODEL_LANGUAGES = ("zh",)
SEMANTIC_REQUIRED_PACKAGES = (
    "sentence-transformers",
    "torch",
    "transformers",
    "tokenizers",
)
SEMANTIC_EXTRA_PACKAGES = (
    "huggingface-hub",
    "safetensors",
    "numpy",
    "scikit-learn",
    "scipy",
)


def semantic_runtime_versions() -> dict[str, str]:
    """返回语义后端关键依赖的实际安装版本（未安装记为 not-installed）。"""

    versions: dict[str, str] = {}
    for package in SEMANTIC_REQUIRED_PACKAGES + SEMANTIC_EXTRA_PACKAGES:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = "not-installed"
        except Exception:  # pragma: no cover - 防御损坏的 metadata
            versions[package] = "unknown"
    return versions


def semantic_model_spec() -> dict[str, Any]:
    """可写入报告/机器可读结果的固定模型规格与许可证信息。"""

    return {
        "backend": "semantic",
        "model_id": DEFAULT_SEMANTIC_MODEL_ID,
        "revision": DEFAULT_SEMANTIC_MODEL_REVISION,
        "source_url": SEMANTIC_MODEL_REPO_URL,
        "license": SEMANTIC_MODEL_LICENSE,
        "languages": list(SEMANTIC_MODEL_LANGUAGES),
        "weights_file": SEMANTIC_MODEL_WEIGHTS_FILE,
        "weights_size_bytes": SEMANTIC_MODEL_WEIGHTS_SIZE_BYTES,
        "weights_sha256": SEMANTIC_MODEL_WEIGHTS_SHA256,
        "embedding_dimension": DEFAULT_SEMANTIC_EMBEDDING_DIM,
        "pooling": SEMANTIC_MODEL_POOLING,
        "max_sequence_length": SEMANTIC_MODEL_MAX_SEQUENCE_LENGTH,
        "query_instruction": DEFAULT_SEMANTIC_QUERY_INSTRUCTION,
        "document_instruction": DEFAULT_SEMANTIC_DOC_INSTRUCTION,
        "normalize_embeddings": DEFAULT_SEMANTIC_NORMALIZE,
        "device": DEFAULT_SEMANTIC_DEVICE,
        "dependency_versions": semantic_runtime_versions(),
        "cache_policy": (
            "模型权重缓存于用户缓存目录（~/.cache/huggingface 或 SEMANTIC_CACHE_DIR），"
            "不提交到工作树；运行实验不依赖工作树内权重。"
        ),
        "note": (
            "真实语义模型 BAAI/bge-small-zh-v1.5（中文），固定 Hugging Face revision；"
            "不是 hash-embed-v1。模型不可用时报错，不回退 hash 嵌入。"
        ),
    }


def _import_sentence_transformers() -> Any:
    try:
        import sentence_transformers  # type: ignore
    except Exception as exc:  # noqa: BLE001 - 依赖缺失需转为稳定错误码
        raise CompassError(
            "SEMANTIC_DEPENDENCY_MISSING",
            f"缺少语义嵌入依赖 sentence-transformers：{type(exc).__name__}",
            details={
                "missing": "sentence-transformers",
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            },
            hint="运行 `pip install -r requirements-semantic.txt` 安装固定版本的语义依赖；不会回退 hash 嵌入。",
        ) from exc
    return sentence_transformers


def _default_snapshot_download(**kwargs: Any) -> str:
    try:
        from huggingface_hub import snapshot_download  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise CompassError(
            "SEMANTIC_DEPENDENCY_MISSING",
            f"缺少语义模型下载依赖 huggingface_hub：{type(exc).__name__}",
            details={"missing": "huggingface-hub", "error_type": type(exc).__name__},
            hint="运行 `pip install -r requirements-semantic.txt` 安装固定版本依赖。",
        ) from exc
    return str(snapshot_download(**kwargs))


class LocalSemanticEmbeddings(Embeddings):
    """基于 SentenceTransformer 的本地 CPU 语义嵌入。

    参数固定记录在对象上并通过 ``model_info`` 输出；延迟加载/推理在可控超时内运行。
    """

    def __init__(
        self,
        *,
        model_id: str = DEFAULT_SEMANTIC_MODEL_ID,
        revision: str = DEFAULT_SEMANTIC_MODEL_REVISION,
        query_instruction: str = DEFAULT_SEMANTIC_QUERY_INSTRUCTION,
        doc_instruction: str = DEFAULT_SEMANTIC_DOC_INSTRUCTION,
        normalize: bool = DEFAULT_SEMANTIC_NORMALIZE,
        device: str = DEFAULT_SEMANTIC_DEVICE,
        batch_size: int = DEFAULT_SEMANTIC_BATCH_SIZE,
        timeout: float = DEFAULT_SEMANTIC_TIMEOUT_SECONDS,
        cache_dir: str = "",
        local_files_only: bool = False,
        embedding_dim: int = DEFAULT_SEMANTIC_EMBEDDING_DIM,
        snapshot_download_fn: Callable[..., str] | None = None,
        model_factory: Callable[..., Any] | None = None,
        encoder: Any | None = None,
    ) -> None:
        if not str(model_id).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "semantic 后端需要非空的模型 ID",
                details={"field": "SEMANTIC_MODEL_ID"},
            )
        if not str(revision).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "semantic 后端必须固定模型 revision",
                details={"field": "SEMANTIC_MODEL_REVISION"},
            )
        if device not in SEMANTIC_DEVICES:
            raise CompassError(
                "CONFIG_INVALID",
                f"semantic_device={device!r} 不受支持",
                details={"field": "SEMANTIC_DEVICE", "allowed": list(SEMANTIC_DEVICES)},
            )
        if not (0.1 <= float(timeout) <= 300.0):
            raise CompassError(
                "CONFIG_INVALID",
                f"semantic_timeout={timeout} 超出允许范围 [0.1, 300]",
                details={"field": "SEMANTIC_TIMEOUT_SECONDS"},
            )
        if not (1 <= int(batch_size) <= 128):
            raise CompassError(
                "CONFIG_INVALID",
                f"semantic_batch_size={batch_size} 超出允许范围 [1, 128]",
                details={"field": "SEMANTIC_BATCH_SIZE"},
            )
        self.model_id = model_id
        self.revision = revision
        self.query_instruction = query_instruction
        self.doc_instruction = doc_instruction
        self.normalize = bool(normalize)
        self.device = device
        self.batch_size = int(batch_size)
        self.timeout = float(timeout)
        self.cache_dir = cache_dir or ""
        self.local_files_only = bool(local_files_only)
        self.embedding_dim = int(embedding_dim)
        self._snapshot_download_fn = snapshot_download_fn
        self._model_factory = model_factory
        self._encoder = encoder
        self.model_path: str | None = None
        self.loaded_dimension: int | None = None

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        snapshot_download_fn: Callable[..., str] | None = None,
        model_factory: Callable[..., Any] | None = None,
        encoder: Any | None = None,
    ) -> "LocalSemanticEmbeddings":
        validate_provider_fields(settings, need_chat=False, need_embedding=True)
        return cls(
            model_id=settings.embedding_model,
            revision=settings.semantic_model_revision,
            query_instruction=settings.semantic_query_instruction,
            doc_instruction=settings.semantic_doc_instruction,
            normalize=settings.semantic_normalize,
            device=settings.semantic_device,
            batch_size=settings.semantic_batch_size,
            timeout=settings.semantic_timeout,
            cache_dir=settings.semantic_cache_dir,
            local_files_only=settings.semantic_local_files_only,
            embedding_dim=settings.semantic_embedding_dim,
            snapshot_download_fn=snapshot_download_fn,
            model_factory=model_factory,
            encoder=encoder,
        )

    # ------------------------------------------------------------------
    # 模型加载与推理
    # ------------------------------------------------------------------
    def _resolve_model_path(self) -> str:
        downloader = self._snapshot_download_fn or _default_snapshot_download
        kwargs: dict[str, Any] = {
            "repo_id": self.model_id,
            "revision": self.revision,
            "local_files_only": self.local_files_only,
        }
        if self.cache_dir:
            kwargs["cache_dir"] = self.cache_dir
        try:
            snapshot = downloader(**kwargs)
        except CompassError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "SEMANTIC_MODEL_DOWNLOAD_FAILED",
                f"无法获取语义模型 {self.model_id}@{self.revision}：{type(exc).__name__}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "cache_dir": self.cache_dir or "huggingface default cache",
                    "local_files_only": self.local_files_only,
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                },
                hint=(
                    "检查网络/Hugging Face 访问与缓存目录权限；可先运行 "
                    "`python eval/download_semantic_model.py` 预下载固定 revision。"
                    "下载失败不会回退到 hash 嵌入。"
                ),
            ) from exc
        path = Path(str(snapshot))
        if not path.is_dir():
            raise CompassError(
                "SEMANTIC_MODEL_LOAD_FAILED",
                f"语义模型快照路径无效：{path}",
                details={"model": self.model_id, "revision": self.revision},
                hint="删除损坏的模型缓存后重新下载固定 revision。",
            )
        has_weights = (path / SEMANTIC_MODEL_WEIGHTS_FILE).is_file() or (
            path / "pytorch_model.bin"
        ).is_file()
        if not (path / "config.json").is_file() or not has_weights:
            raise CompassError(
                "SEMANTIC_MODEL_LOAD_FAILED",
                f"语义模型快照缺少权重或 config.json：{path}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "has_config": (path / "config.json").is_file(),
                    "has_weights": has_weights,
                },
                hint="缓存可能不完整；删除对应缓存后重新运行下载脚本。",
            )
        return str(path)

    def _load_encoder(self) -> Any:
        if self._encoder is not None:
            return self._encoder
        # 注入了 model_factory（测试替身）时不导入 sentence-transformers，
        # 使离线 CI（仅 requirements-dev）也能覆盖加载参数/失败路径（与
        # cross_encoder.py 同口径）；无工厂时才导入真实类，缺失依赖以
        # SEMANTIC_DEPENDENCY_MISSING fail-clear。
        if self._model_factory is not None:
            factory = self._model_factory
        else:
            factory = _import_sentence_transformers().SentenceTransformer
        snapshot = self._resolve_model_path()
        try:
            encoder = factory(snapshot, device=self.device, local_files_only=True)
        except CompassError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "SEMANTIC_MODEL_LOAD_FAILED",
                f"加载语义模型失败 {self.model_id}@{self.revision}：{type(exc).__name__}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "device": self.device,
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                },
                hint="检查模型缓存是否完整、运行内存是否充足；不会回退 hash 嵌入。",
            ) from exc
        dimension = None
        getter = getattr(encoder, "get_embedding_dimension", None) or getattr(
            encoder, "get_sentence_embedding_dimension", None
        )
        if callable(getter):
            try:
                dimension = getter()
            except Exception:  # noqa: BLE001
                dimension = None
        if dimension is not None and int(dimension) != self.embedding_dim:
            raise CompassError(
                "SEMANTIC_MODEL_INCOMPATIBLE",
                f"语义模型输出维度 {dimension} 与配置维度 {self.embedding_dim} 不一致",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "actual_dimension": int(dimension),
                    "expected_dimension": self.embedding_dim,
                },
                hint="不要把不同模型/维度的向量混入同一索引；确认模型与索引配置一致并重建索引。",
            )
        self._encoder = encoder
        self.model_path = snapshot
        if dimension is not None:
            self.loaded_dimension = int(dimension)
        return encoder

    def _run_with_timeout(self, fn: Callable[[], Any]) -> Any:
        if self.timeout <= 0:
            return fn()
        channel: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

        def target() -> None:
            try:
                channel.put(("ok", fn()))
            except BaseException as exc:  # noqa: BLE001 - 跨线程转发原始异常
                channel.put(("error", exc))

        worker = threading.Thread(target=target, name="semantic-embed", daemon=True)
        worker.start()
        worker.join(self.timeout)
        if worker.is_alive():
            raise CompassError(
                "SEMANTIC_INFERENCE_TIMEOUT",
                f"语义模型推理超时（单次超时 {self.timeout:g} 秒）",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "timeout_seconds": self.timeout,
                    "device": self.device,
                },
                hint=(
                    "CPU 推理较慢时可增大 SEMANTIC_TIMEOUT_SECONDS 或减小批量/并发；"
                    "超时不会回退到 hash 嵌入。"
                ),
            )
        kind, payload = channel.get()
        if kind == "error":
            if isinstance(payload, CompassError):
                raise payload
            raise CompassError(
                "SEMANTIC_INFERENCE_FAILED",
                f"语义模型推理失败：{type(payload).__name__}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "error_type": type(payload).__name__,
                    "error": str(payload)[:300],
                },
                hint="检查输入与模型状态；不会回退到 hash 嵌入。",
            ) from payload
        return payload

    def _encode(self, texts: Sequence[str], instruction: str) -> list[list[float]]:
        if not texts:
            return []
        prefixed = [f"{instruction}{text}" for text in texts]

        def _call() -> Any:
            encoder = self._load_encoder()
            return encoder.encode(
                prefixed,
                batch_size=self.batch_size,
                normalize_embeddings=self.normalize,
                convert_to_numpy=True,
                show_progress_bar=False,
            )

        raw = self._run_with_timeout(_call)
        try:
            if hasattr(raw, "tolist"):
                raw = raw.tolist()
            vectors = [[float(value) for value in row] for row in raw]
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "SEMANTIC_INFERENCE_FAILED",
                f"语义模型输出无法转换为向量列表：{type(exc).__name__}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "error_type": type(exc).__name__,
                },
                hint="检查语义模型输出格式；不会回退到 hash 嵌入。",
            ) from exc
        if len(vectors) != len(texts):
            raise CompassError(
                "SEMANTIC_INFERENCE_FAILED",
                f"语义模型返回向量数 {len(vectors)} 与输入文本数 {len(texts)} 不一致",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "inputs": len(texts),
                    "outputs": len(vectors),
                },
                hint="检查批量输入与模型输出；不会静默丢弃/补齐。",
            )
        for vector in vectors:
            if len(vector) != self.embedding_dim:
                raise CompassError(
                    "SEMANTIC_MODEL_INCOMPATIBLE",
                    f"语义模型输出维度 {len(vector)} 与配置维度 {self.embedding_dim} 不一致",
                    details={
                        "model": self.model_id,
                        "revision": self.revision,
                        "actual_dimension": len(vector),
                        "expected_dimension": self.embedding_dim,
                    },
                    hint="确认模型与索引维度一致；不同模型向量不可混用。",
                )
        return vectors

    # ------------------------------------------------------------------
    # LangChain Embeddings 接口
    # ------------------------------------------------------------------
    def embed_documents(self, texts: Iterable[str]) -> list[list[float]]:
        return self._encode(list(texts), self.doc_instruction)

    def embed_query(self, text: str) -> list[float]:
        return self._encode([text], self.query_instruction)[0]

    def model_info(self) -> dict[str, Any]:
        info = semantic_model_spec()
        info.update(
            {
                "model_id": self.model_id,
                "revision": self.revision,
                "query_instruction": self.query_instruction,
                "document_instruction": self.doc_instruction,
                "normalize_embeddings": self.normalize,
                "device": self.device,
                "batch_size": self.batch_size,
                "timeout_seconds": self.timeout,
                "local_files_only": self.local_files_only,
                "embedding_dimension": self.embedding_dim,
                "loaded_dimension": self.loaded_dimension,
                "dependency_versions": semantic_runtime_versions(),
            }
        )
        return info


def build_semantic_embeddings(settings: Settings) -> LocalSemanticEmbeddings:
    return LocalSemanticEmbeddings.from_settings(settings)


__all__ = [
    "LocalSemanticEmbeddings",
    "build_semantic_embeddings",
    "semantic_model_spec",
    "semantic_runtime_versions",
]
