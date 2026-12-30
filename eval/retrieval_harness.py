"""阶段二检索实验共享 harness：逐题候选、融合前后位置、延迟与归因输入。

供 dev 实验脚本与 frozen 一次性验收脚本共用。所有检索都复用生产代码中的
``llm_compass.retrieval``；只在 trace 中补充候选/融合/重排前后位置用于证据观测。
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from langchain_core.documents import Document  # noqa: E402

from llm_compass.config import Settings  # noqa: E402
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.evaluation import (  # noqa: E402
    item_evidence,
    rank_governed_item,
)
from llm_compass.experiments import (  # noqa: E402
    attribute_retrieval_question,
    detect_data_gold_issue,
    rank_metrics_extended,
    summarize_experiment_rows,
)
from llm_compass.indexing import (  # noqa: E402
    IndexManager,
    close_vector_store,
    load_and_split,
)
from llm_compass.providers import build_embeddings  # noqa: E402
from llm_compass.retrieval import (  # noqa: E402
    BM25Retriever,
    HybridRRFRetriever,
    LexicalOverlapReranker,
    RerankedRetriever,
    VectorRetriever,
    build_bm25,
    match_gold,
)


def chunk_id_for(doc: Document) -> str:
    source = str(doc.metadata.get("source", ""))
    digest = hashlib.sha1(doc.page_content.encode("utf-8")).hexdigest()[:12]
    return f"{source}#{digest}"


def evidence_match_indices(doc: Document, evidence: Sequence[Mapping[str, str]]) -> list[int]:
    return [
        index
        for index, entry in enumerate(evidence)
        if doc.metadata.get("source") == entry["file"]
        and entry["span"] in doc.page_content
    ]


def _first_evidence_ranks(
    docs: Sequence[Document], evidence: Sequence[Mapping[str, str]]
) -> list[int | None]:
    ranks: list[int | None] = []
    for entry in evidence:
        rank = next(
            (
                index
                for index, doc in enumerate(docs, start=1)
                if doc.metadata.get("source") == entry["file"]
                and entry["span"] in doc.page_content
            ),
            None,
        )
        ranks.append(rank)
    return ranks


def _docs_from_trace(trace: Mapping[str, Any], key: str) -> list[Document]:
    docs = trace.get(key)
    if isinstance(docs, list):
        return list(docs)
    return []


def _candidate_items(
    docs: Sequence[Document],
    evidence: Sequence[Mapping[str, str]],
    *,
    scores: Mapping[str, float] | None = None,
    vector_ranks: Mapping[str, int] | None = None,
    bm25_ranks: Mapping[str, int] | None = None,
    pre_rerank_ranks: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for rank, doc in enumerate(docs, start=1):
        item: dict[str, Any] = {
            "rank": rank,
            "chunk_id": chunk_id_for(doc),
            "source": doc.metadata.get("source"),
            "evidence_indices": evidence_match_indices(doc, evidence),
            "is_gold": bool(evidence_match_indices(doc, evidence)),
        }
        key = doc.page_content
        if scores is not None and key in scores:
            item["score"] = round(float(scores[key]), 8)
        if vector_ranks is not None and key in vector_ranks:
            item["vector_rank"] = int(vector_ranks[key])
        if bm25_ranks is not None and key in bm25_ranks:
            item["bm25_rank"] = int(bm25_ranks[key])
        if pre_rerank_ranks is not None and key in pre_rerank_ranks:
            item["pre_rerank_rank"] = int(pre_rerank_ranks[key])
        items.append(item)
    return items


def make_backend_settings(
    backend: str,
    *,
    notes_dir: Path | str,
    chroma_dir: Path | str,
    semantic_local_files_only: bool = False,
) -> Settings:
    notes = Path(notes_dir)
    chroma = Path(chroma_dir)
    if backend == "offline":
        return Settings.offline(notes_dir=notes, chroma_dir=chroma)
    if backend == "semantic":
        return Settings.semantic(
            notes_dir=notes,
            chroma_dir=chroma,
            semantic_local_files_only=semantic_local_files_only,
        )
    raise ValueError(f"不支持的实验 backend: {backend}")


def build_retriever_for_config(
    mode: str,
    *,
    vector_store: Any,
    split_docs: Sequence[Document],
    bm25: Any,
    params: Mapping[str, Any],
    reranker: Any | None = None,
) -> Any:
    candidate_k = int(params.get("candidate_k", 20))
    rrf_k = int(params.get("rrf_k", 60))
    if mode == "vector":
        return VectorRetriever(vector_store)
    if mode == "bm25":
        return BM25Retriever(split_docs, bm25=bm25)
    if mode in {"hybrid", "hybrid+rerank"}:
        hybrid = HybridRRFRetriever(
            VectorRetriever(vector_store),
            BM25Retriever(split_docs, bm25=bm25),
            rrf_k=rrf_k,
            candidate_k=candidate_k,
        )
        if mode == "hybrid":
            return hybrid
        rerank_input_k = int(params.get("rerank_input_k", candidate_k))
        # reranker 未显式传入时保持既有缺省（确定性词面）；Cross-Encoder
        # 必须由调用方显式注入已加载实例，harness 不做任何静默回退。
        if reranker is not None and not hasattr(reranker, "name"):
            raise ValueError("reranker 必须实现 Reranker 协议（含 name 与 rerank 方法）")
        return RerankedRetriever(
            hybrid,
            reranker or LexicalOverlapReranker(),
            candidate_k=rerank_input_k,
        )
    raise ValueError(f"不支持的检索模式: {mode}")


def evaluate_mode(
    questions: Sequence[Mapping[str, Any]],
    *,
    backend: str,
    mode: str,
    params: Mapping[str, Any],
    vector_store: Any,
    split_docs: Sequence[Document],
    bm25: Any,
    cutoff: int = 4,
    warmup: bool = True,
    reranker: Any | None = None,
) -> dict[str, Any]:
    """对给定问题集运行一种检索配置并返回逐题证据与汇总。"""

    retriever = build_retriever_for_config(
        mode,
        vector_store=vector_store,
        split_docs=split_docs,
        bm25=bm25,
        params=params,
        reranker=reranker,
    )
    resolved_reranker = getattr(retriever, "reranker", None)
    candidate_k = int(params.get("candidate_k", 20))
    if warmup and questions:
        try:
            first_evidence = item_evidence(questions[0])
            if mode == "vector":
                retriever.retrieve(str(questions[0]["query"]), max(cutoff, 1))
            else:
                retriever.retrieve(str(questions[0]["query"]), max(cutoff, 1))
            del first_evidence
        except Exception:  # noqa: BLE001 - warmup 失败留待逐题系统错误记录
            pass

    rows: list[dict[str, Any]] = []
    for item in questions:
        item_norm = dict(item)
        evidence = item_evidence(item_norm)
        data_issue = detect_data_gold_issue(item_norm)
        query = str(item_norm["query"])
        trace: dict[str, Any] = {}
        system_error = False
        error_code: str | None = None
        error_message: str | None = None
        started = time.perf_counter()
        try:
            if mode == "vector":
                pool = retriever.retrieve(query, candidate_k, trace)
                docs = list(pool[:cutoff])
                vector_pool = list(pool)
                bm25_pool: list[Document] = []
            elif mode == "bm25":
                pool = retriever.retrieve(query, candidate_k, trace)
                docs = list(pool[:cutoff])
                bm25_pool = list(pool)
                vector_pool = []
            else:
                docs = retriever.retrieve(query, cutoff, trace)
                vector_pool = _docs_from_trace(trace, "vector_docs")
                bm25_pool = _docs_from_trace(trace, "bm25_docs")
            elapsed_ms = (time.perf_counter() - started) * 1000.0
        except Exception as exc:  # noqa: BLE001 - 系统错误单独记录
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            docs = []
            vector_pool = []
            bm25_pool = []
            system_error = True
            error_code = exc.code if isinstance(exc, CompassError) else "UNEXPECTED_SYSTEM_ERROR"
            error_message = str(exc)[:300]
        rank_info = rank_governed_item(docs, item_norm, cutoff=cutoff)
        metrics = rank_metrics_extended(rank_info["rank"], cutoff=cutoff)
        vector_evidence_ranks = _first_evidence_ranks(vector_pool, evidence)
        bm25_evidence_ranks = _first_evidence_ranks(bm25_pool, evidence)
        pre_rerank_docs = _docs_from_trace(trace, "pre_rerank_docs")
        pre_rerank_evidence_ranks = _first_evidence_ranks(pre_rerank_docs, evidence)
        fusion_docs = [
            entry["document"]
            for entry in trace.get("fusion_candidates", [])
            if isinstance(entry, Mapping) and "document" in entry
        ]
        fusion_evidence_ranks = _first_evidence_ranks(fusion_docs, evidence)
        attribution = attribute_retrieval_question(
            answerability=str(item_norm.get("answerability", "answerable")),
            mode=mode,
            final_evidence_ranks=rank_info["evidence_ranks"],
            vector_evidence_ranks=vector_evidence_ranks,
            bm25_evidence_ranks=bm25_evidence_ranks,
            pre_rerank_evidence_ranks=pre_rerank_evidence_ranks,
            cutoff=cutoff,
            candidate_k=candidate_k,
            data_issue=data_issue,
            system_error=system_error,
        )

        fusion_scores = {
            entry["document"].page_content: float(entry.get("score", 0.0))
            for entry in trace.get("fusion_candidates", [])
            if isinstance(entry, Mapping) and "document" in entry
        }
        vector_rank_map = trace.get("vector_rank", {})
        bm25_rank_map = trace.get("bm25_rank", {})
        pre_rank_map = trace.get("pre_rerank_rank", {})
        candidate_pools: dict[str, Any] = {
            "vector": _candidate_items(
                vector_pool, evidence, vector_ranks=vector_rank_map
            ),
            "bm25": _candidate_items(bm25_pool, evidence, bm25_ranks=bm25_rank_map),
        }
        if mode in {"hybrid", "hybrid+rerank"}:
            candidate_pools["fusion_before_rerank"] = _candidate_items(
                fusion_docs,
                evidence,
                scores=fusion_scores,
                vector_ranks=vector_rank_map,
                bm25_ranks=bm25_rank_map,
            )
        if mode == "hybrid+rerank":
            candidate_pools["rerank_before"] = _candidate_items(
                pre_rerank_docs,
                evidence,
                scores=fusion_scores,
                vector_ranks=vector_rank_map,
                bm25_ranks=bm25_rank_map,
                pre_rerank_ranks=pre_rank_map,
            )
            candidate_pools["rerank_after"] = _candidate_items(
                docs,
                evidence,
                pre_rerank_ranks=pre_rank_map,
            )
        row: dict[str, Any] = {
            "id": str(item_norm["id"]),
            "query": query,
            "split": item_norm.get("split"),
            "query_type": item_norm.get("query_type"),
            "answerability": item_norm.get("answerability"),
            "review_status": item_norm.get("review_status"),
            "gold": evidence,
            "backend": backend,
            "mode": mode,
            "reranker": getattr(resolved_reranker, "name", None),
            "params": {
                key: params[key]
                for key in ("candidate_k", "rrf_k", "rerank_input_k")
                if key in params
            },
            "rank": rank_info["rank"],
            "evidence_ranks": rank_info["evidence_ranks"],
            "vector_evidence_ranks": vector_evidence_ranks,
            "bm25_evidence_ranks": bm25_evidence_ranks,
            "pre_rerank_evidence_ranks": pre_rerank_evidence_ranks,
            "fusion_evidence_ranks": fusion_evidence_ranks,
            "hit_at_3": metrics["hit_at_3"],
            "hit_at_4": metrics["hit_at_4"],
            "mrr_at_3": metrics["mrr_at_3"],
            "mrr_at_4": metrics["mrr_at_4"],
            "ndcg_at_3": metrics["ndcg_at_3"],
            "ndcg_at_4": metrics["ndcg_at_4"],
            "reciprocal_rank": metrics["mrr_at_4"],
            "ndcg": metrics["ndcg_at_4"],
            "evidence_recall_at_3": rank_info["evidence_recall_at_3"],
            "evidence_recall_at_4": rank_info["evidence_recall_at_4"],
            "latency_ms": round(elapsed_ms, 4),
            "candidate_pools": candidate_pools,
            "retrieved_sources": [doc.metadata.get("source") for doc in docs],
            "attribution": attribution,
            "system_error": system_error,
            "error_code": error_code,
            "error_message": error_message,
            "outcome_evaluated": False,
        }
        rows.append(row)

    summary = summarize_experiment_rows(rows, cutoff=cutoff)
    return {
        "backend": backend,
        "mode": mode,
        "params": dict(params),
        "summary": summary,
        "per_question": rows,
    }


def clean_temp_chroma(prefix: str = "llm_compass_phase2_"):
    return tempfile.TemporaryDirectory(prefix=prefix, ignore_cleanup_errors=True)


def open_backend_runtime(
    settings: Settings,
    *,
    rebuild: bool = True,
) -> dict[str, Any]:
    """构建 backend 对应的嵌入、Chroma 索引与 BM25；调用方负责 close。"""

    split_docs = load_and_split(settings)
    embeddings = build_embeddings(settings)
    vector_store, index_info = IndexManager(settings, embeddings).ensure_index(
        split_docs, rebuild=rebuild
    )
    bm25 = build_bm25(split_docs)
    return {
        "settings": settings,
        "split_docs": split_docs,
        "embeddings": embeddings,
        "vector_store": vector_store,
        "index_info": index_info,
        "bm25": bm25,
    }


def close_backend_runtime(runtime: Mapping[str, Any]) -> None:
    store = runtime.get("vector_store")
    if store is not None:
        close_vector_store(store)


__all__ = [
    "build_retriever_for_config",
    "chunk_id_for",
    "clean_temp_chroma",
    "close_backend_runtime",
    "evaluate_mode",
    "make_backend_settings",
    "open_backend_runtime",
]
