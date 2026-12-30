"""本地真实 Cross-Encoder 重排后端（BAAI/bge-reranker-base，固定 revision）。

设计边界（与 ``llm_compass/semantic.py`` 同口径）：
- 模型来自 Hugging Face（MIT 许可，中文/英文），固定精确 revision，默认缓存在
  用户缓存目录（``~/.cache/huggingface`` 或 ``RERANK_CACHE_DIR``），工作树不提交权重；
- 输入是 (query, passage) 句对，没有查询/文档指令前缀；输出是标量相关性分数
  （sentence-transformers 对单标签模型默认 sigmoid，为单调变换，不影响排序）；
- 依赖缺失、模型下载/加载失败、模型不兼容、推理超时/无效输出都抛出明确的
  ``RERANK_*`` CompassError，**绝不静默回退到 lexical 词面重排或 hash**；
- 只有显式配置 ``RERANK_BACKEND=cross_encoder`` 时才会构造本类；默认
  ``none`` 时服务不加载任何重排模型（见 ``llm_compass/config.py``）。
"""

from __future__ import annotations

import math
import queue
import threading
from pathlib import Path
from typing import Any, Callable, Sequence

from langchain_core.documents import Document

from .config import (
    DEFAULT_RERANK_BATCH_SIZE,
    DEFAULT_RERANK_DEVICE,
    DEFAULT_RERANK_MAX_LENGTH,
    DEFAULT_RERANK_MODEL_ID,
    DEFAULT_RERANK_MODEL_REVISION,
    DEFAULT_RERANK_TIMEOUT_SECONDS,
    RERANK_BACKENDS,
    RERANK_DEVICES,
    Settings,
    validate_provider_fields,
)
from .errors import CompassError
from .semantic import semantic_runtime_versions

RERANK_MODEL_REPO_URL = "https://huggingface.co/BAAI/bge-reranker-base"
RERANK_MODEL_LICENSE = "MIT"
RERANK_MODEL_WEIGHTS_FILE = "model.safetensors"
RERANK_MODEL_WEIGHTS_SIZE_BYTES = 1112206140
RERANK_MODEL_WEIGHTS_SHA256 = (
    "ced967c45fd1902eb92716c9ceeca7c95a936770ea9db611f5a841b926e33fbd"
)
RERANK_MODEL_ARCHITECTURE = "XLMRobertaForSequenceClassification"
RERANK_MODEL_MAX_LENGTH = 512
RERANK_MODEL_LANGUAGES = ("zh", "en")
RERANK_SCORE_ACTIVATION = (
    "sentence-transformers 对 num_labels=1 默认使用 sigmoid（模型默认 activation_fn）；"
    "为单调变换，不影响排序；apply_softmax=False"
)
# snapshot 只下载推理必需文件（排除 onnx/model.onnx 与 pytorch_model.bin
# 两份重复权重，各约 1.1GB）：避免本地磁盘被冗余副本占满。
RERANK_SNAPSHOT_ALLOW_PATTERNS = [
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "sentencepiece.bpe.model",
]


def rerank_model_spec() -> dict[str, Any]:
    """可写入报告/机器可读结果的固定 Cross-Encoder 模型规格与许可证信息。"""

    return {
        "backend": "cross_encoder",
        "model_id": DEFAULT_RERANK_MODEL_ID,
        "revision": DEFAULT_RERANK_MODEL_REVISION,
        "source_url": RERANK_MODEL_REPO_URL,
        "license": RERANK_MODEL_LICENSE,
        "languages": list(RERANK_MODEL_LANGUAGES),
        "architecture": RERANK_MODEL_ARCHITECTURE,
        "weights_file": RERANK_MODEL_WEIGHTS_FILE,
        "weights_size_bytes": RERANK_MODEL_WEIGHTS_SIZE_BYTES,
        "weights_sha256": RERANK_MODEL_WEIGHTS_SHA256,
        "max_length": RERANK_MODEL_MAX_LENGTH,
        "instruction": "无指令前缀：(query, passage) 句对直接送入 CrossEncoder.predict",
        "normalize_embeddings": None,
        "score_activation": RERANK_SCORE_ACTIVATION,
        "device": DEFAULT_RERANK_DEVICE,
        "batch_size": DEFAULT_RERANK_BATCH_SIZE,
        "timeout_seconds": DEFAULT_RERANK_TIMEOUT_SECONDS,
        "dependency_versions": semantic_runtime_versions(),
        "cache_policy": (
            "模型权重缓存于用户缓存目录（~/.cache/huggingface 或 RERANK_CACHE_DIR），"
            "不提交到工作树；snapshot 只下载 config/model.safetensors/tokenizer 等必需文件。"
        ),
        "note": (
            "真实 Cross-Encoder 模型 BAAI/bge-reranker-base（中英），固定 Hugging Face "
            "revision；不是确定性词面重排。模型不可用时报错，不回退 lexical。"
        ),
    }


def _import_cross_encoder() -> Any:
    try:
        from sentence_transformers import CrossEncoder  # type: ignore
    except Exception as exc:  # noqa: BLE001 - 依赖缺失需转为稳定错误码
        raise CompassError(
            "RERANK_DEPENDENCY_MISSING",
            f"缺少 Cross-Encoder 重排依赖 sentence-transformers：{type(exc).__name__}",
            details={
                "missing": "sentence-transformers",
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            },
            hint="运行 `pip install -r requirements-rerank.txt` 安装固定版本依赖；不会回退词面重排。",
        ) from exc
    return CrossEncoder


def _default_snapshot_download(**kwargs: Any) -> str:
    try:
        from huggingface_hub import snapshot_download  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise CompassError(
            "RERANK_DEPENDENCY_MISSING",
            f"缺少 Cross-Encoder 模型下载依赖 huggingface_hub：{type(exc).__name__}",
            details={"missing": "huggingface-hub", "error_type": type(exc).__name__},
            hint="运行 `pip install -r requirements-rerank.txt` 安装固定版本依赖。",
        ) from exc
    return str(snapshot_download(**kwargs))


def _to_float_list(raw: Any, expected: int) -> list[float]:
    """把 predict 输出归一化为长度校验后的 float 列表（无效输出显式报错）。"""

    def _failed(detail: str) -> CompassError:
        return CompassError(
            "RERANK_INFERENCE_FAILED",
            f"Cross-Encoder 重排推理输出无效：{detail}",
            details={"inputs": expected, "detail": detail},
            hint="检查模型输出格式；不会静默补齐/丢弃，重排失败不会回退词面重排。",
        )

    # 单句对时某些客户端可能返回标量而非序列。
    if isinstance(raw, (int, float)) and expected == 1:
        values = [raw]
    else:
        try:
            values = list(raw)
        except TypeError as exc:
            raise _failed(f"输出不可迭代（{type(raw).__name__}）") from exc
    if len(values) != expected:
        raise _failed(f"返回分数数 {len(values)} 与输入句对数 {expected} 不一致")
    scores: list[float] = []
    for index, value in enumerate(values):
        candidate = value
        # 每个元素本身可能是长度 1 的序列（单标签输出的常见形态）。
        if not isinstance(candidate, (int, float)):
            try:
                seq = list(candidate)  # type: ignore[arg-type]
            except TypeError:
                seq = []
            if len(seq) == 1:
                candidate = seq[0]
        try:
            score = float(candidate)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise _failed(f"第 {index} 个分数不是数值（{type(value).__name__}）") from exc
        if not math.isfinite(score):
            raise _failed(f"第 {index} 个分数不是有限数值（{score!r}）")
        scores.append(score)
    return scores


class CrossEncoderReranker:
    """基于 sentence-transformers CrossEncoder 的本地 CPU 重排器。

    实现 ``llm_compass.retrieval.Reranker`` 协议。参数固定记录在对象上并通过
    ``model_info()`` 输出；模型可急切 ``load()``（服务启动时 fail-clear），
    也可懒加载（首次 ``score_pairs`` 时在超时内加载，与语义嵌入同口径）。
    """

    def __init__(
        self,
        *,
        model_id: str = DEFAULT_RERANK_MODEL_ID,
        revision: str = DEFAULT_RERANK_MODEL_REVISION,
        device: str = DEFAULT_RERANK_DEVICE,
        batch_size: int = DEFAULT_RERANK_BATCH_SIZE,
        max_length: int = DEFAULT_RERANK_MAX_LENGTH,
        timeout: float = DEFAULT_RERANK_TIMEOUT_SECONDS,
        cache_dir: str = "",
        local_files_only: bool = False,
        snapshot_download_fn: Callable[..., str] | None = None,
        model_factory: Callable[..., Any] | None = None,
        encoder: Any | None = None,
    ) -> None:
        if not str(model_id).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "cross_encoder 后端需要非空的模型 ID",
                details={"field": "RERANK_MODEL_ID"},
            )
        if not str(revision).strip():
            raise CompassError(
                "CONFIG_INVALID",
                "cross_encoder 后端必须固定模型 revision",
                details={"field": "RERANK_MODEL_REVISION"},
            )
        if device not in RERANK_DEVICES:
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_device={device!r} 不受支持",
                details={"field": "RERANK_DEVICE", "allowed": list(RERANK_DEVICES)},
            )
        if not (0.1 <= float(timeout) <= 300.0):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_timeout={timeout} 超出允许范围 [0.1, 300]",
                details={"field": "RERANK_TIMEOUT_SECONDS"},
            )
        if not (1 <= int(batch_size) <= 128):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_batch_size={batch_size} 超出允许范围 [1, 128]",
                details={"field": "RERANK_BATCH_SIZE"},
            )
        if not (16 <= int(max_length) <= RERANK_MODEL_MAX_LENGTH):
            raise CompassError(
                "CONFIG_INVALID",
                f"rerank_max_length={max_length} 超出允许范围 [16, {RERANK_MODEL_MAX_LENGTH}]",
                details={"field": "RERANK_MAX_LENGTH"},
                hint="固定模型最大序列长度为 512。",
            )
        self.model_id = model_id
        self.revision = revision
        self.device = device
        self.batch_size = int(batch_size)
        self.max_length = int(max_length)
        self.timeout = float(timeout)
        self.cache_dir = cache_dir or ""
        self.local_files_only = bool(local_files_only)
        self._snapshot_download_fn = snapshot_download_fn
        self._model_factory = model_factory
        self._encoder = encoder
        self.model_path: str | None = None
        self.loaded_max_length: int | None = None
        self.name = f"cross-encoder:{model_id}"

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        snapshot_download_fn: Callable[..., str] | None = None,
        model_factory: Callable[..., Any] | None = None,
        encoder: Any | None = None,
    ) -> "CrossEncoderReranker":
        validate_provider_fields(settings, need_chat=False, need_embedding=False)
        return cls(
            model_id=settings.rerank_model_id,
            revision=settings.rerank_model_revision,
            device=settings.rerank_device,
            batch_size=settings.rerank_batch_size,
            max_length=settings.rerank_max_length,
            timeout=settings.rerank_timeout,
            cache_dir=settings.rerank_cache_dir,
            local_files_only=settings.rerank_local_files_only,
            snapshot_download_fn=snapshot_download_fn,
            model_factory=model_factory,
            encoder=encoder,
        )

    # ------------------------------------------------------------------
    # 模型加载
    # ------------------------------------------------------------------
    def _resolve_model_path(self) -> str:
        downloader = self._snapshot_download_fn or _default_snapshot_download
        kwargs: dict[str, Any] = {
            "repo_id": self.model_id,
            "revision": self.revision,
            "local_files_only": self.local_files_only,
            "allow_patterns": list(RERANK_SNAPSHOT_ALLOW_PATTERNS),
        }
        if self.cache_dir:
            kwargs["cache_dir"] = self.cache_dir
        try:
            snapshot = downloader(**kwargs)
        except CompassError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "RERANK_MODEL_DOWNLOAD_FAILED",
                f"无法获取 Cross-Encoder 模型 {self.model_id}@{self.revision}：{type(exc).__name__}",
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
                    "`python eval/download_rerank_model.py` 预下载固定 revision。"
                    "下载失败不会回退到词面重排。"
                ),
            ) from exc
        path = Path(str(snapshot))
        if not path.is_dir():
            raise CompassError(
                "RERANK_MODEL_LOAD_FAILED",
                f"Cross-Encoder 模型快照路径无效：{path}",
                details={"model": self.model_id, "revision": self.revision},
                hint="删除损坏的模型缓存后重新下载固定 revision。",
            )
        has_weights = (path / RERANK_MODEL_WEIGHTS_FILE).is_file() or (
            path / "pytorch_model.bin"
        ).is_file()
        if not (path / "config.json").is_file() or not has_weights:
            raise CompassError(
                "RERANK_MODEL_LOAD_FAILED",
                f"Cross-Encoder 模型快照缺少权重或 config.json：{path}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "has_config": (path / "config.json").is_file(),
                    "has_weights": has_weights,
                },
                hint="缓存可能不完整；删除对应缓存后重新运行下载脚本。",
            )
        # 固定规格的默认模型在运行期再核一次权重大小（廉价 stat）；
        # sha256 全量校验在下载脚本中执行（与语义后端同分工）。
        weights = path / RERANK_MODEL_WEIGHTS_FILE
        if (
            weights.is_file()
            and self.model_id == DEFAULT_RERANK_MODEL_ID
            and self.revision == DEFAULT_RERANK_MODEL_REVISION
        ):
            actual_size = weights.stat().st_size
            if actual_size != RERANK_MODEL_WEIGHTS_SIZE_BYTES:
                raise CompassError(
                    "RERANK_MODEL_INCOMPATIBLE",
                    f"Cross-Encoder 模型权重大小 {actual_size} 与固定规格 "
                    f"{RERANK_MODEL_WEIGHTS_SIZE_BYTES} 不一致",
                    details={
                        "model": self.model_id,
                        "revision": self.revision,
                        "actual_size": actual_size,
                        "expected_size": RERANK_MODEL_WEIGHTS_SIZE_BYTES,
                    },
                    hint="检查模型 revision 是否被篡改；不要使用不同版本权重。",
                )
        return str(path)

    def _load_encoder(self) -> Any:
        if self._encoder is not None:
            return self._encoder
        # 注入了 model_factory（测试替身）时不导入 sentence-transformers，
        # 使离线 CI（仅 requirements-dev）也能覆盖加载参数/失败路径；
        # 无工厂时才导入真实类，缺失依赖以 RERANK_DEPENDENCY_MISSING fail-clear。
        if self._model_factory is not None:
            factory = self._model_factory
        else:
            factory = _import_cross_encoder()
        snapshot = self._resolve_model_path()
        device_arg = None if self.device == "auto" else self.device
        try:
            encoder = factory(
                snapshot,
                device=device_arg,
                local_files_only=True,
                max_length=self.max_length,
            )
        except CompassError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "RERANK_MODEL_LOAD_FAILED",
                f"加载 Cross-Encoder 模型失败 {self.model_id}@{self.revision}：{type(exc).__name__}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "device": self.device,
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                },
                hint="检查模型缓存是否完整、运行内存是否充足；不会回退词面重排。",
            ) from exc
        self._encoder = encoder
        self.model_path = snapshot
        loaded_max = getattr(encoder, "max_seq_length", None)
        if loaded_max is None:
            # 旧版 sentence-transformers 只有 max_length 属性；避免触发新版弃用警告
            # 时才回退读取（本项目固定依赖版本见 requirements-semantic.txt）。
            try:
                loaded_max = getattr(encoder, "max_length", None)
            except Exception:  # noqa: BLE001
                loaded_max = None
        if loaded_max is not None:
            try:
                self.loaded_max_length = int(loaded_max)
            except (TypeError, ValueError):
                self.loaded_max_length = None
        return encoder

    def load(self) -> Any:
        """急切加载模型（服务启动路径使用；失败即 fail-clear，不占用运行时超时）。"""

        return self._load_encoder()

    # ------------------------------------------------------------------
    # 推理
    # ------------------------------------------------------------------
    def _run_with_timeout(self, fn: Callable[[], Any]) -> Any:
        if self.timeout <= 0:
            return fn()
        channel: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

        def target() -> None:
            try:
                channel.put(("ok", fn()))
            except BaseException as exc:  # noqa: BLE001 - 跨线程转发原始异常
                channel.put(("error", exc))

        worker = threading.Thread(target=target, name="rerank-cross-encoder", daemon=True)
        worker.start()
        worker.join(self.timeout)
        if worker.is_alive():
            raise CompassError(
                "RERANK_INFERENCE_TIMEOUT",
                f"Cross-Encoder 重排推理超时（单次超时 {self.timeout:g} 秒）",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "timeout_seconds": self.timeout,
                    "device": self.device,
                },
                hint=(
                    "CPU 推理较慢时可增大 RERANK_TIMEOUT_SECONDS（须小于端到端超时）、"
                    "减小候选数或批量；超时不会回退词面重排。"
                ),
            )
        kind, payload = channel.get()
        if kind == "error":
            if isinstance(payload, CompassError):
                raise payload
            raise CompassError(
                "RERANK_INFERENCE_FAILED",
                f"Cross-Encoder 重排推理失败：{type(payload).__name__}",
                details={
                    "model": self.model_id,
                    "revision": self.revision,
                    "error_type": type(payload).__name__,
                    "error": str(payload)[:300],
                },
                hint="检查输入与模型状态；不会回退词面重排。",
            ) from payload
        return payload

    def score_pairs(self, query: str, texts: Sequence[str]) -> list[float]:
        """对 (query, text) 句对批量打分；空输入直接返回 []（不触发模型加载）。"""

        passages = list(texts)
        if not passages:
            return []
        pairs = [[query, passage] for passage in passages]

        def _call() -> Any:
            encoder = self._load_encoder()
            return encoder.predict(
                pairs,
                batch_size=self.batch_size,
                show_progress_bar=False,
            )

        raw = self._run_with_timeout(_call)
        return _to_float_list(raw, expected=len(passages))

    def rerank(
        self, query: str, docs: Sequence[Document], top_k: int
    ) -> list[Document]:
        if top_k <= 0:
            return []
        candidates = list(docs)
        if not candidates:
            return []
        if not str(query).strip():
            # 与词面重排一致的空查询口径：保持原顺序返回前 top_k，不加载模型。
            return candidates[:top_k]
        scores = self.score_pairs(query, [doc.page_content for doc in candidates])
        order = sorted(range(len(candidates)), key=lambda i: (-scores[i], i))
        return [candidates[i] for i in order[:top_k]]

    def model_info(self) -> dict[str, Any]:
        info = rerank_model_spec()
        info.update(
            {
                "model_id": self.model_id,
                "revision": self.revision,
                "device": self.device,
                "batch_size": self.batch_size,
                "max_length": self.max_length,
                "timeout_seconds": self.timeout,
                "local_files_only": self.local_files_only,
                "loaded_max_length": self.loaded_max_length,
                "model_path": self.model_path,
                "dependency_versions": semantic_runtime_versions(),
            }
        )
        return info


def build_reranker(settings: Settings) -> Any | None:
    """按配置构造重排器：none→None（不重排）、lexical→词面、cross_encoder→真实模型。

    cross_encoder 路径只构造对象、不急切加载（调用方决定是否 ``load()``）；
    但配置本身（revision/超时兼容等）在此校验并 fail-clear。
    """

    backend = str(settings.rerank_backend).lower()
    if backend not in RERANK_BACKENDS:
        raise CompassError(
            "CONFIG_INVALID",
            f"rerank_backend={settings.rerank_backend!r} 不受支持",
            details={"field": "RERANK_BACKEND", "allowed": list(RERANK_BACKENDS)},
        )
    if backend == "none":
        return None
    if backend == "lexical":
        from .retrieval import LexicalOverlapReranker

        return LexicalOverlapReranker()
    return CrossEncoderReranker.from_settings(settings)


__all__ = [
    "CrossEncoderReranker",
    "build_reranker",
    "rerank_model_spec",
]
