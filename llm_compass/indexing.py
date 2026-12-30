"""笔记加载、切分与 Chroma 索引版本/指纹管理。"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .config import (
    COLLECTION_NAME,
    INDEX_SCHEMA_VERSION,
    Settings,
)
from .errors import CompassError

logger = logging.getLogger("llm_compass.indexing")

BATCH_SIZE = 20

KEY_SCHEMA = "compass_schema_version"
KEY_STATUS = "compass_status"
KEY_CONFIG_FP = "compass_config_fingerprint"
KEY_NOTES_FP = "compass_notes_fingerprint"
KEY_CHUNK_COUNT = "compass_chunk_count"
KEY_BACKEND = "compass_embedding_backend"
KEY_MODEL = "compass_embedding_model"
KEY_CHUNK_SIZE = "compass_chunk_size"
KEY_CHUNK_OVERLAP = "compass_chunk_overlap"
KEY_DISTANCE = "compass_distance_space"
KEY_SEMANTIC_REVISION = "compass_semantic_model_revision"
KEY_SEMANTIC_QUERY = "compass_semantic_query_instruction"
KEY_SEMANTIC_DOC = "compass_semantic_doc_instruction"
KEY_SEMANTIC_NORMALIZE = "compass_semantic_normalize"
KEY_SEMANTIC_DIM = "compass_semantic_embedding_dim"
KEY_SEMANTIC_DEPS = "compass_semantic_dependencies"


@dataclass(frozen=True)
class IndexInfo:
    chunk_count: int
    notes_fingerprint: str
    config_fingerprint: str
    embedding_backend: str
    embedding_model: str
    distance_space: str
    rebuilt: bool
    rebuild_reason: str | None
    semantic_model_revision: str = ""
    semantic_query_instruction: str = ""
    semantic_doc_instruction: str = ""
    semantic_normalize: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _note_files(notes_dir: Path) -> list[Path]:
    target = Path(notes_dir)
    if not target.exists() or not target.is_dir():
        return []
    return sorted(target.glob("*.md"))


def _read_note(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CompassError(
            "INDEX_READ_FAILED",
            f"读取笔记文件失败：{path.name}（{type(exc).__name__}）",
            details={"path": str(path), "error_type": type(exc).__name__},
            hint="检查 notes 目录权限与文件编码（需 UTF-8），或运行时有文件被占用。",
        ) from exc


def notes_fingerprint(notes_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in _note_files(notes_dir):
        content = _read_note(path)
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(content.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def load_note_documents(notes_dir: Path) -> list[Document]:
    documents: list[Document] = []
    for path in _note_files(notes_dir):
        documents.append(
            Document(page_content=_read_note(path), metadata={"source": path.name})
        )
    return documents


def load_and_split(settings: Settings) -> list[Document]:
    documents = load_note_documents(settings.notes_dir)
    if not documents:
        return []
    try:
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
        )
        return splitter.split_documents(documents)
    except Exception as exc:  # noqa: BLE001 - 统一转为可解释的索引读取错误
        raise CompassError(
            "INDEX_READ_FAILED",
            f"切分笔记失败：{type(exc).__name__}",
            details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
            hint="检查 notes 目录内容与 chunk_size / chunk_overlap 配置。",
        ) from exc


def _metadata_for(
    settings: Settings,
    *,
    status: str,
    notes_fp: str,
    chunk_count: int,
) -> dict[str, Any]:
    # 注意：Chroma 不允许在 modify(metadata=...) 中再次传入 hnsw:space，
    # 距离函数由 collection 创建时的 configuration 固定保存；这里用
    # compass_distance_space 记录并与 config fingerprint 绑定。
    metadata: dict[str, Any] = {
        KEY_SCHEMA: INDEX_SCHEMA_VERSION,
        KEY_STATUS: status,
        KEY_CONFIG_FP: settings.config_fingerprint(),
        KEY_NOTES_FP: notes_fp,
        KEY_CHUNK_COUNT: int(chunk_count),
        KEY_BACKEND: settings.embedding_backend,
        KEY_MODEL: settings.embedding_model or "",
        KEY_CHUNK_SIZE: int(settings.chunk_size),
        KEY_CHUNK_OVERLAP: int(settings.chunk_overlap),
        KEY_DISTANCE: settings.distance_space,
    }
    if settings.embedding_backend == "semantic":
        metadata.update(
            {
                KEY_SEMANTIC_REVISION: settings.semantic_model_revision,
                KEY_SEMANTIC_QUERY: settings.semantic_query_instruction,
                KEY_SEMANTIC_DOC: settings.semantic_doc_instruction,
                KEY_SEMANTIC_NORMALIZE: bool(settings.semantic_normalize),
                KEY_SEMANTIC_DIM: int(settings.semantic_embedding_dim),
                KEY_SEMANTIC_DEPS: json.dumps(
                    settings.index_config().get("semantic_dependencies", {}),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            }
        )
    return metadata


def _stored_summary(meta: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "schema_version": meta.get(KEY_SCHEMA),
        "status": meta.get(KEY_STATUS),
        "embedding_backend": meta.get(KEY_BACKEND),
        "embedding_model": meta.get(KEY_MODEL),
        "chunk_size": meta.get(KEY_CHUNK_SIZE),
        "chunk_overlap": meta.get(KEY_CHUNK_OVERLAP),
        "distance_space": meta.get(KEY_DISTANCE),
        "chunk_count": meta.get(KEY_CHUNK_COUNT),
    }
    if meta.get(KEY_BACKEND) == "semantic":
        summary.update(
            {
                "semantic_model_revision": meta.get(KEY_SEMANTIC_REVISION),
                "semantic_query_instruction": meta.get(KEY_SEMANTIC_QUERY),
                "semantic_doc_instruction": meta.get(KEY_SEMANTIC_DOC),
                "semantic_normalize": meta.get(KEY_SEMANTIC_NORMALIZE),
                "semantic_embedding_dim": meta.get(KEY_SEMANTIC_DIM),
                "semantic_dependencies": meta.get(KEY_SEMANTIC_DEPS),
            }
        )
    return summary


def _current_summary(settings: Settings) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "status": "ready",
        "embedding_backend": settings.embedding_backend,
        "embedding_model": settings.embedding_model,
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "distance_space": settings.distance_space,
    }
    if settings.embedding_backend == "semantic":
        summary.update(
            {
                "semantic_model_revision": settings.semantic_model_revision,
                "semantic_query_instruction": settings.semantic_query_instruction,
                "semantic_doc_instruction": settings.semantic_doc_instruction,
                "semantic_normalize": settings.semantic_normalize,
                "semantic_embedding_dim": settings.semantic_embedding_dim,
                "semantic_dependencies": json.dumps(
                    settings.index_config().get("semantic_dependencies", {}),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            }
        )
    return summary


def _changed_fields(meta: dict[str, Any], settings: Settings) -> list[str]:
    current = _current_summary(settings)
    stored = _stored_summary(meta)
    changed: list[str] = []
    for key in (
        "schema_version",
        "embedding_backend",
        "embedding_model",
        "chunk_size",
        "chunk_overlap",
        "distance_space",
        "semantic_model_revision",
        "semantic_query_instruction",
        "semantic_doc_instruction",
        "semantic_normalize",
        "semantic_embedding_dim",
        "semantic_dependencies",
    ):
        if key not in stored and key not in current:
            continue
        stored_value = stored.get(key)
        current_value = current.get(key)
        if key in {"chunk_size", "chunk_overlap"}:
            try:
                stored_value = int(stored_value) if stored_value is not None else None
            except (TypeError, ValueError):
                pass
        if stored_value != current_value:
            changed.append(key)
    return changed


class IndexManager:
    def __init__(self, settings: Settings, embeddings: Embeddings) -> None:
        self.settings = settings
        self.embeddings = embeddings

    def _open(self) -> Chroma:
        path = Path(self.settings.chroma_dir)
        try:
            return Chroma(
                embedding_function=self.embeddings,
                persist_directory=str(path),
                collection_name=COLLECTION_NAME,
                collection_metadata={"hnsw:space": self.settings.distance_space},
            )
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "INDEX_READ_FAILED",
                f"无法打开 Chroma 索引目录：{path}（{type(exc).__name__}）",
                details={
                    "path": str(path),
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                },
                hint="检查 CHROMA_DIR 是否存在且可写；如索引损坏，可删除该目录后运行 --rebuild-index。",
            ) from exc

    def ensure_index(
        self,
        split_docs: list[Document],
        *,
        rebuild: bool = False,
    ) -> tuple[Chroma, IndexInfo]:
        settings = self.settings
        notes_fp = notes_fingerprint(settings.notes_dir)
        config_fp = settings.config_fingerprint()
        store = self._open()
        try:
            meta = dict(store._collection.metadata or {})
            count = int(store._collection.count())
        except Exception as exc:  # noqa: BLE001
            close_vector_store(store)
            raise CompassError(
                "INDEX_READ_FAILED",
                f"读取 Chroma collection 元数据失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="索引可能损坏；检查 CHROMA_DIR 或运行 --rebuild-index。",
            ) from exc

        try:
            reason = self._decide_rebuild(
                meta=meta,
                count=count,
                expected_count=len(split_docs),
                notes_fp=notes_fp,
                rebuild=rebuild,
            )
        except CompassError:
            close_vector_store(store)
            raise
        if reason is None:
            logger.info("加载已有 Chroma 向量库 chunks=%d", count)
            return store, IndexInfo(
                chunk_count=count,
                notes_fingerprint=notes_fp,
                config_fingerprint=config_fp,
                embedding_backend=settings.embedding_backend,
                embedding_model=settings.embedding_model,
                distance_space=settings.distance_space,
                rebuilt=False,
                rebuild_reason=None,
                semantic_model_revision=(
                    settings.semantic_model_revision
                    if settings.embedding_backend == "semantic"
                    else ""
                ),
                semantic_query_instruction=(
                    settings.semantic_query_instruction
                    if settings.embedding_backend == "semantic"
                    else ""
                ),
                semantic_doc_instruction=(
                    settings.semantic_doc_instruction
                    if settings.embedding_backend == "semantic"
                    else ""
                ),
                semantic_normalize=(
                    settings.semantic_normalize
                    if settings.embedding_backend == "semantic"
                    else False
                ),
            )
        return self._rebuild(
            store=store,
            split_docs=split_docs,
            notes_fp=notes_fp,
            config_fp=config_fp,
            reason=reason,
        )

    def _incompatible(self, meta: dict[str, Any], reason: str) -> CompassError:
        settings = self.settings
        changed = _changed_fields(meta, settings)
        hint = (
            "运行 `python app.py --rebuild-index` 安全重建索引，"
            "或在 .env 设置 INDEX_REBUILD_ON_CONFIG_CHANGE=1 允许启动时自动重建。"
        )
        return CompassError(
            "INDEX_INCOMPATIBLE",
            "检测到索引配置变化（"
            + (", ".join(changed) if changed else reason)
            + "），为避免复用不兼容的旧向量索引，已停止加载。",
            details={
                "reason": reason,
                "changed_fields": changed,
                "stored": _stored_summary(meta),
                "current": _current_summary(settings),
            },
            hint=hint,
        )

    def _decide_rebuild(
        self,
        *,
        meta: dict[str, Any],
        count: int,
        expected_count: int,
        notes_fp: str,
        rebuild: bool,
    ) -> str | None:
        settings = self.settings
        if rebuild:
            return "requested"
        schema = meta.get(KEY_SCHEMA)
        if schema is None:
            if count > 0:
                return self._raise_incompatible(meta, "legacy_index_without_schema")
            return "new_index"
        if str(schema) != INDEX_SCHEMA_VERSION:
            if count > 0:
                return self._raise_incompatible(meta, "schema_version_changed")
            return "schema_upgrade"
        if meta.get(KEY_CONFIG_FP) != settings.config_fingerprint():
            if settings.auto_rebuild_on_config_change:
                return "config_changed"
            return self._raise_incompatible(meta, "index_config_changed")
        if meta.get(KEY_STATUS) != "ready":
            return "incomplete_index"
        if meta.get(KEY_NOTES_FP) != notes_fp:
            return "notes_changed"
        try:
            recorded_count = int(meta.get(KEY_CHUNK_COUNT, -1))
        except (TypeError, ValueError):
            recorded_count = -1
        if recorded_count != expected_count or count != expected_count:
            return "chunk_count_mismatch"
        return None

    def _raise_incompatible(self, meta: dict[str, Any], reason: str) -> CompassError:
        raise self._incompatible(meta, reason)

    def _mark_incomplete(self, store: Chroma, building_meta: dict[str, Any]) -> None:
        try:
            incomplete = dict(building_meta)
            incomplete[KEY_STATUS] = "incomplete"
            store._collection.modify(metadata=incomplete)
        except Exception:  # pragma: no cover - 保留原始错误，不掩盖
            logger.warning("标记索引 incomplete 失败，下次启动仍会因状态/数量不一致重建")

    def _rebuild(
        self,
        *,
        store: Chroma,
        split_docs: list[Document],
        notes_fp: str,
        config_fp: str,
        reason: str,
    ) -> tuple[Chroma, IndexInfo]:
        settings = self.settings
        try:
            store.delete_collection()
        except Exception as exc:  # noqa: BLE001
            close_vector_store(store)
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"清理旧 Chroma collection 失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="检查 CHROMA_DIR 权限或索引文件是否被占用；必要时手动删除 CHROMA_DIR 后重建。",
            ) from exc

        try:
            store = Chroma(
                embedding_function=self.embeddings,
                persist_directory=str(settings.chroma_dir),
                collection_name=COLLECTION_NAME,
                collection_metadata={"hnsw:space": settings.distance_space},
            )
        except Exception as exc:  # noqa: BLE001
            close_vector_store(store)
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"创建 Chroma collection 失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="检查 CHROMA_DIR 是否可写、磁盘空间是否充足。",
            ) from exc

        building_meta = _metadata_for(
            settings,
            status="building",
            notes_fp=notes_fp,
            chunk_count=len(split_docs),
        )
        try:
            store._collection.modify(metadata=building_meta)
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"写入索引元数据失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="检查 CHROMA_DIR 是否可写。",
            ) from exc

        logger.info(
            "开始重建索引 reason=%s chunks=%d embedding_backend=%s embedding_model=%s",
            reason,
            len(split_docs),
            settings.embedding_backend,
            settings.embedding_model,
        )
        for start in range(0, len(split_docs), BATCH_SIZE):
            batch = split_docs[start:start + BATCH_SIZE]
            logger.info(
                "正在处理第 %d ~ %d 个 chunk", start + 1, start + len(batch)
            )
            try:
                store.add_documents(batch)
            except CompassError:
                self._mark_incomplete(store, building_meta)
                close_vector_store(store)
                raise
            except Exception as exc:  # noqa: BLE001
                self._mark_incomplete(store, building_meta)
                close_vector_store(store)
                raise CompassError(
                    "INDEX_WRITE_FAILED",
                    f"写入 Chroma 索引失败（chunk {start + 1}~{start + len(batch)}）：{type(exc).__name__}",
                    details={
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:300],
                        "batch_start": start + 1,
                        "batch_end": start + len(batch),
                        "total_chunks": len(split_docs),
                    },
                    hint="索引不会被标记为 ready；修复权限/磁盘问题后重新启动或运行 --rebuild-index。",
                ) from exc

        try:
            actual_count = int(store._collection.count())
        except Exception as exc:  # noqa: BLE001
            self._mark_incomplete(store, building_meta)
            close_vector_store(store)
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"校验索引写入数量失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__},
                hint="检查 CHROMA_DIR 后重新运行 --rebuild-index。",
            ) from exc
        if actual_count != len(split_docs):
            self._mark_incomplete(store, building_meta)
            close_vector_store(store)
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"索引写入数量不一致：期望 {len(split_docs)} 个 chunk，实际 {actual_count} 个",
                details={
                    "expected": len(split_docs),
                    "actual": actual_count,
                },
                hint="索引不会被标记为 ready；请重新运行 --rebuild-index 并检查嵌入服务是否完整返回。",
            )

        ready_meta = _metadata_for(
            settings,
            status="ready",
            notes_fp=notes_fp,
            chunk_count=actual_count,
        )
        try:
            store._collection.modify(metadata=ready_meta)
        except Exception as exc:  # noqa: BLE001
            close_vector_store(store)
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"写入索引完成标记失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="检查 CHROMA_DIR 是否可写后重新运行 --rebuild-index。",
            ) from exc

        logger.info("索引构建完成 chunks=%d reason=%s", actual_count, reason)
        return store, IndexInfo(
            chunk_count=actual_count,
            notes_fingerprint=notes_fp,
            config_fingerprint=config_fp,
            embedding_backend=settings.embedding_backend,
            embedding_model=settings.embedding_model,
            distance_space=settings.distance_space,
            rebuilt=True,
            rebuild_reason=reason,
            semantic_model_revision=(
                settings.semantic_model_revision
                if settings.embedding_backend == "semantic"
                else ""
            ),
            semantic_query_instruction=(
                settings.semantic_query_instruction
                if settings.embedding_backend == "semantic"
                else ""
            ),
            semantic_doc_instruction=(
                settings.semantic_doc_instruction
                if settings.embedding_backend == "semantic"
                else ""
            ),
            semantic_normalize=(
                settings.semantic_normalize
                if settings.embedding_backend == "semantic"
                else False
            ),
        )


def close_vector_store(store: Any) -> None:
    """尽力关闭 Chroma 持久化客户端，释放 Windows 下 SQLite 文件锁。"""

    try:
        client = getattr(store, "_client", None)
        close = getattr(client, "close", None)
        if callable(close):
            close()
    except Exception:  # pragma: no cover - 清理失败不影响主流程
        pass
