"""笔记加载、切分与 Chroma 索引版本/指纹管理。"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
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
KEY_CHUNK_ID = "compass_chunk_id"

# 第六阶段稳定 chunk ID 前缀：ID = 前缀 + sha256(source + 内容 + 同文件
# 同内容出现序号)[:32]。内容不变则 ID 不变（与文件内位置无关），文件
# 改一处只影响真正变化的 chunk；完全重复的 chunk 靠出现序号区分身份。
CHUNK_ID_PREFIX = "compass-chunk-"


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
    # 第六阶段增量更新统计（非增量路径为默认值，增量路径如实记录）。
    incremental: bool = False
    chunks_added: int = 0
    chunks_deleted: int = 0
    chunks_updated: int = 0
    chunks_unchanged: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def assign_chunk_ids(split_docs: list[Document]) -> list[Document]:
    """给切分后的 chunk 分配确定性稳定 ID（返回新 Document，不改原对象）。"""

    counters: dict[tuple[str, str], int] = {}
    result: list[Document] = []
    for doc in split_docs:
        source = str(doc.metadata.get("source", ""))
        key = (source, doc.page_content)
        occurrence = counters.get(key, 0)
        counters[key] = occurrence + 1
        digest = hashlib.sha256(
            f"{source}\0{doc.page_content}\0{occurrence}".encode("utf-8")
        ).hexdigest()
        metadata = dict(doc.metadata)
        metadata[KEY_CHUNK_ID] = f"{CHUNK_ID_PREFIX}{digest[:32]}"
        result.append(Document(page_content=doc.page_content, metadata=metadata))
    return result


def is_stable_chunk_id(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(CHUNK_ID_PREFIX)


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
        # 进程内更新锁：增量更新/回滚不与另一次更新并发（服务层另有
        # _index_lock 串行化运行时刷新）。跨进程共享同一 CHROMA_DIR
        # 不在支持范围内（与既有全量重建的边界一致）。
        self._lock = threading.Lock()

    def _make_info(
        self,
        *,
        chunk_count: int,
        notes_fp: str,
        config_fp: str,
        rebuilt: bool,
        rebuild_reason: str | None,
        incremental: bool = False,
        chunks_added: int = 0,
        chunks_deleted: int = 0,
        chunks_updated: int = 0,
        chunks_unchanged: int = 0,
    ) -> IndexInfo:
        settings = self.settings
        return IndexInfo(
            chunk_count=chunk_count,
            notes_fingerprint=notes_fp,
            config_fingerprint=config_fp,
            embedding_backend=settings.embedding_backend,
            embedding_model=settings.embedding_model,
            distance_space=settings.distance_space,
            rebuilt=rebuilt,
            rebuild_reason=rebuild_reason,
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
            incremental=incremental,
            chunks_added=chunks_added,
            chunks_deleted=chunks_deleted,
            chunks_updated=chunks_updated,
            chunks_unchanged=chunks_unchanged,
        )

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
        if (
            reason in {"notes_changed", "chunk_count_mismatch"}
            and getattr(settings, "index_incremental_enabled", True)
        ):
            # 第六阶段增量路径：配置指纹已在 _decide_rebuild 中确认未变、
            # 状态为 ready 时，只增删变化的 chunk。旧随机 ID 索引返回 None
            # 表示无法增量（身份不可靠），回退下方原安全全量重建，绝不猜测。
            with self._lock:
                incremental_info = self._try_incremental(
                    store,
                    split_docs,
                    notes_fp=notes_fp,
                    config_fp=config_fp,
                    reason=reason,
                )
            if incremental_info is not None:
                return store, incremental_info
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

    # ---- 第六阶段增量更新 -------------------------------------------------
    #
    # 原子性边界（如实记录，不伪称原子）：Chroma collection、BM25 内存索引
    # 与服务内的 split_docs 引用是三份状态，没有任何单库更新能原子地同时
    # 覆盖三者。本实现保证的是：
    # 1) 先算好全部新增 chunk 的 embedding，嵌入失败时未发生任何写入，
    #    旧索引原封不动；
    # 2) 写入前快照将被删除 chunk 的 (id, document, metadata, embedding)，
    #    任一写入/校验/元数据更新失败都尽力回滚到更新前状态，并保持旧
    #    collection 元数据（旧 notes 指纹）不变，下次启动会再次检测到
    #    笔记变化并重试，fail-closed 而不是静默半更新；
    # 3) 只有校验（数量与 ID 集合与期望一致）通过后才更新元数据指纹；
    # 4) 服务层在 Chroma 更新成功后才替换 BM25/split_docs 引用。
    # 写入窗口内并发查询的向量侧可能看到中间状态（见服务层说明），
    # 这是进程内单实例接受的边界，不声称多进程/跨实例一致。

    def _existing_ids(self, collection: Any) -> list[str]:
        try:
            result = collection.get(include=[])
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "INDEX_READ_FAILED",
                f"读取 Chroma 现有 chunk ID 失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="检查 CHROMA_DIR 与索引完整性；必要时运行 --rebuild-index。",
            ) from exc
        return [str(item) for item in (result.get("ids") or [])]

    def _try_incremental(
        self,
        store: Chroma,
        split_docs: list[Document],
        *,
        notes_fp: str,
        config_fp: str,
        reason: str,
    ) -> IndexInfo | None:
        """旧索引全为稳定 ID 时做增量更新；否则返回 None（调用方回退全量）。"""

        collection = store._collection
        existing_ids = self._existing_ids(collection)
        if any(not is_stable_chunk_id(item) for item in existing_ids):
            logger.info(
                "现有索引含非稳定 chunk ID（旧版本构建），增量更新不可用，回退全量重建"
            )
            return None
        return self._incremental_update(
            store,
            split_docs,
            notes_fp=notes_fp,
            config_fp=config_fp,
            reason=reason,
            existing_ids=existing_ids,
        )

    def _rollback_incremental(
        self, collection: Any, *, added_ids: list[str], snapshot: dict[str, Any] | None
    ) -> None:
        """尽力回滚：删除本轮新增、恢复本轮删除的快照（embedding 原样写回）。"""

        if added_ids:
            try:
                collection.delete(ids=list(added_ids))
            except Exception:  # noqa: BLE001 - 回滚清理失败只记日志，最终错误仍向上抛
                logger.warning("增量更新回滚：删除新增 chunk 失败 ids=%d", len(added_ids))
        if snapshot and snapshot.get("ids"):
            try:
                collection.upsert(
                    ids=list(snapshot["ids"]),
                    embeddings=[list(row) for row in (snapshot.get("embeddings") or [])],
                    documents=list(snapshot.get("documents") or []),
                    metadatas=[dict(m or {}) for m in (snapshot.get("metadatas") or [])],
                )
            except Exception:  # noqa: BLE001
                logger.warning(
                    "增量更新回滚：恢复被删 chunk 快照失败 ids=%d",
                    len(snapshot["ids"]),
                )

    def _incremental_update(
        self,
        store: Chroma,
        split_docs: list[Document],
        *,
        notes_fp: str,
        config_fp: str,
        reason: str,
        existing_ids: list[str] | None = None,
    ) -> IndexInfo:
        settings = self.settings
        collection = store._collection
        desired_docs = assign_chunk_ids(split_docs)
        desired: dict[str, Document] = {
            str(doc.metadata[KEY_CHUNK_ID]): doc for doc in desired_docs
        }
        if existing_ids is None:
            existing_ids = self._existing_ids(collection)
        existing_set = set(existing_ids)
        desired_set = set(desired)
        to_add_ids = [cid for cid in (str(d.metadata[KEY_CHUNK_ID]) for d in desired_docs) if cid not in existing_set]
        to_delete_ids = sorted(existing_set - desired_set)
        unchanged_ids = existing_set & desired_set
        # 稳定 ID 由 (source, 内容, 序号) 决定：同 ID 即同源同内容，无需更新；
        # 内容变化表现为旧 ID 删除 + 新 ID 新增，天然计入 added/deleted。
        logger.info(
            "增量更新计划 reason=%s add=%d delete=%d unchanged=%d total=%d",
            reason,
            len(to_add_ids),
            len(to_delete_ids),
            len(unchanged_ids),
            len(desired_docs),
        )

        # 1) 先嵌入全部新增 chunk（失败时零写入，旧索引保持可用）。
        new_embeddings: list[list[float]] = []
        for start in range(0, len(to_add_ids), BATCH_SIZE):
            batch_ids = to_add_ids[start:start + BATCH_SIZE]
            texts = [desired[cid].page_content for cid in batch_ids]
            try:
                vectors = self.embeddings.embed_documents(texts)
            except CompassError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise CompassError(
                    "INDEX_WRITE_FAILED",
                    f"增量更新嵌入新 chunk 失败（{start + 1}~{start + len(batch_ids)}）：{type(exc).__name__}",
                    details={
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:300],
                        "batch_start": start + 1,
                        "batch_end": start + len(batch_ids),
                        "incremental": True,
                    },
                    hint="旧索引未被改动；修复嵌入服务后重启或再次刷新即可重试。",
                ) from exc
            if len(vectors) != len(texts):
                raise CompassError(
                    "INDEX_WRITE_FAILED",
                    "增量更新嵌入返回数量与请求不一致，旧索引未被改动",
                    details={
                        "expected": len(texts),
                        "actual": len(vectors),
                        "incremental": True,
                    },
                    hint="检查嵌入服务是否完整返回；修复后重试增量更新。",
                )
            new_embeddings.extend([list(map(float, row)) for row in vectors])

        # 2) 快照将被删除的 chunk（含 embedding），供失败回滚原样恢复。
        snapshot: dict[str, Any] | None = None
        if to_delete_ids:
            try:
                raw = collection.get(
                    ids=to_delete_ids,
                    include=["documents", "metadatas", "embeddings"],
                )
                snapshot = {
                    "ids": list(raw.get("ids") or []),
                    "documents": list(raw.get("documents") or []),
                    "metadatas": list(raw.get("metadatas") or []),
                    # 注意：chromadb 返回的 embeddings 是 numpy 数组，
                    # 不能用 `value or []`（数组真值判断会抛 ValueError）。
                    "embeddings": [
                        list(map(float, row))
                        for row in (raw.get("embeddings") if raw.get("embeddings") is not None else [])
                    ],
                }
            except Exception as exc:  # noqa: BLE001 - 快照失败则不开始写入
                raise CompassError(
                    "INDEX_READ_FAILED",
                    f"增量更新前快照待删 chunk 失败：{type(exc).__name__}",
                    details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                    hint="旧索引未被改动；检查 CHROMA_DIR 后重试。",
                ) from exc

        # 3) 写入：先 upsert 新增，再 delete 孤儿；失败即回滚。
        applied_add: list[str] = []
        try:
            for start in range(0, len(to_add_ids), BATCH_SIZE):
                batch_ids = to_add_ids[start:start + BATCH_SIZE]
                collection.upsert(
                    ids=batch_ids,
                    embeddings=new_embeddings[start:start + len(batch_ids)],
                    documents=[desired[cid].page_content for cid in batch_ids],
                    metadatas=[dict(desired[cid].metadata) for cid in batch_ids],
                )
                applied_add.extend(batch_ids)
            for start in range(0, len(to_delete_ids), BATCH_SIZE):
                collection.delete(ids=to_delete_ids[start:start + BATCH_SIZE])
        except Exception as exc:  # noqa: BLE001
            self._rollback_incremental(
                collection, added_ids=applied_add, snapshot=snapshot
            )
            if isinstance(exc, CompassError):
                raise
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"增量更新 Chroma 写入失败：{type(exc).__name__}",
                details={
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                    "incremental": True,
                    "rolled_back_added": len(applied_add),
                },
                hint="已尽力回滚到更新前状态且旧指纹未变；修复 CHROMA_DIR 后重试刷新。",
            ) from exc

        # 4) 校验数量与 ID 集合，再更新元数据指纹（最后一步，随意失败可回滚）。
        rolled_back = False
        try:
            actual_ids = self._existing_ids(collection)
            if len(actual_ids) != len(desired_docs) or set(actual_ids) != desired_set:
                self._rollback_incremental(
                    collection, added_ids=applied_add, snapshot=snapshot
                )
                rolled_back = True
                raise CompassError(
                    "INDEX_WRITE_FAILED",
                    "增量更新后校验不一致（数量或 ID 集合与期望不符）",
                    details={
                        "expected": len(desired_docs),
                        "actual": len(actual_ids),
                        "incremental": True,
                    },
                    hint="已回滚新增并恢复删除快照；请运行 --rebuild-index 全量重建排查。",
                )
            ready_meta = _metadata_for(
                settings,
                status="ready",
                notes_fp=notes_fp,
                chunk_count=len(desired_docs),
            )
            collection.modify(metadata=ready_meta)
        except CompassError:
            # _existing_ids 等以 CompassError 抛出的校验读失败同样必须回滚，
            # 否则 Chroma 已写入新集合而 manifest 仍是旧指纹，留下半更新快照。
            if not rolled_back:
                self._rollback_incremental(
                    collection, added_ids=applied_add, snapshot=snapshot
                )
            raise
        except Exception as exc:  # noqa: BLE001
            self._rollback_incremental(
                collection, added_ids=applied_add, snapshot=snapshot
            )
            raise CompassError(
                "INDEX_WRITE_FAILED",
                f"增量更新校验或写入完成标记失败：{type(exc).__name__}",
                details={
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                    "incremental": True,
                },
                hint="已尽力回滚且旧指纹未变；检查 CHROMA_DIR 后重试刷新。",
            ) from exc

        logger.info(
            "增量更新完成 add=%d delete=%d unchanged=%d chunks=%d",
            len(to_add_ids),
            len(to_delete_ids),
            len(unchanged_ids),
            len(desired_docs),
        )
        return self._make_info(
            chunk_count=len(desired_docs),
            notes_fp=notes_fp,
            config_fp=config_fp,
            rebuilt=False,
            rebuild_reason=reason,
            incremental=True,
            chunks_added=len(to_add_ids),
            chunks_deleted=len(to_delete_ids),
            chunks_updated=0,
            chunks_unchanged=len(unchanged_ids),
        )

    def update_existing(
        self, store: Chroma, split_docs: list[Document]
    ) -> tuple[Chroma, IndexInfo]:
        """运行时刷新：在既有打开的 store 上做增量更新（或安全回退全量）。

        配置指纹不匹配、schema 不兼容、索引非 ready 时 fail-closed 抛出
        ``INDEX_INCOMPATIBLE``，运行时不静默全量重建冒充增量；无变化时
        直接返回现有信息（零嵌入调用）。返回的 store 可能是全量重建的
        新 client（回退路径），调用方必须采用返回值。
        """

        settings = self.settings
        notes_fp = notes_fingerprint(settings.notes_dir)
        config_fp = settings.config_fingerprint()
        with self._lock:
            try:
                meta = dict(store._collection.metadata or {})
                count = int(store._collection.count())
            except Exception as exc:  # noqa: BLE001
                raise CompassError(
                    "INDEX_READ_FAILED",
                    f"运行时刷新读取索引元数据失败：{type(exc).__name__}",
                    details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                    hint="检查 CHROMA_DIR；必要时重启服务或运行 --rebuild-index。",
                ) from exc
            schema = meta.get(KEY_SCHEMA)
            if schema is None and count > 0:
                raise self._incompatible(meta, "legacy_index_without_schema")
            if schema is not None and str(schema) != INDEX_SCHEMA_VERSION and count > 0:
                raise self._incompatible(meta, "schema_version_changed")
            if meta.get(KEY_CONFIG_FP) != config_fp:
                raise self._incompatible(meta, "index_config_changed")
            if count > 0 and meta.get(KEY_STATUS) != "ready":
                raise CompassError(
                    "INDEX_INCOMPATIBLE",
                    "现有索引未处于 ready 状态，运行时拒绝增量更新",
                    details={"reason": "incomplete_index", "status": meta.get(KEY_STATUS)},
                    hint="请重启服务走启动校验，或运行 python app.py --rebuild-index 安全重建。",
                )
            reason = "notes_changed" if meta.get(KEY_NOTES_FP) != notes_fp else "chunk_count_mismatch"
            try:
                recorded_count = int(meta.get(KEY_CHUNK_COUNT, -1))
            except (TypeError, ValueError):
                recorded_count = -1
            if reason == "chunk_count_mismatch" and recorded_count == len(split_docs) and count == len(split_docs):
                return store, self._make_info(
                    chunk_count=count,
                    notes_fp=notes_fp,
                    config_fp=config_fp,
                    rebuilt=False,
                    rebuild_reason=None,
                )
            if getattr(settings, "index_incremental_enabled", True):
                info = self._try_incremental(
                    store,
                    split_docs,
                    notes_fp=notes_fp,
                    config_fp=config_fp,
                    reason=reason,
                )
                if info is not None:
                    return store, info
            logger.info("运行时刷新回退全量重建 reason=%s", reason)
            return self._rebuild(
                store=store,
                split_docs=split_docs,
                notes_fp=notes_fp,
                config_fp=config_fp,
                reason=reason,
            )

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
        # 第六阶段：全量构建即写入稳定 chunk ID，后续笔记变化才能增量更新。
        docs_with_ids = assign_chunk_ids(split_docs)
        for start in range(0, len(docs_with_ids), BATCH_SIZE):
            batch = docs_with_ids[start:start + BATCH_SIZE]
            batch_ids = [str(doc.metadata[KEY_CHUNK_ID]) for doc in batch]
            logger.info(
                "正在处理第 %d ~ %d 个 chunk", start + 1, start + len(batch)
            )
            try:
                store.add_documents(batch, ids=batch_ids)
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
