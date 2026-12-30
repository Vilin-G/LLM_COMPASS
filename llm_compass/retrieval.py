"""检索层：向量 / BM25 / RRF 混合 / 可插拔 rerank。"""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping, Protocol, Sequence

import jieba
from langchain_core.documents import Document
from rank_bm25 import BM25Okapi

from .config import (
    DEFAULT_CANDIDATE_K,
    DEFAULT_RRF_K,
)
from .errors import CompassError

jieba.setLogLevel(logging.WARNING)

_WORD_RE = re.compile(r"[0-9A-Za-z_\u4e00-\u9fff]+")
_STOPWORDS = {
    "的", "了", "是", "在", "和", "与", "及", "或", "一个", "什么", "怎么", "如何",
    "吗", "呢", "啊", "把", "被", "对", "中", "里", "有", "没有", "这个", "那个",
    "我们", "你", "我", "他", "它", "能", "会", "要", "就", "都", "也", "还", "很",
    "更", "最", "以", "为", "于", "之", "而", "并", "但", "如果", "因为", "所以",
}


def tokenize(text: str) -> list[str]:
    """与旧实现保持一致：jieba.lcut 直接分词，供 BM25 建索引与查询共用。"""

    return jieba.lcut(text)


def build_bm25(split_docs: Sequence[Document]) -> BM25Okapi | None:
    if not split_docs:
        return None
    corpus_tokens = [tokenize(doc.page_content) for doc in split_docs]
    return BM25Okapi(corpus_tokens)


def match_gold(doc: Document, item: Mapping[str, Any]) -> bool:
    """统一命中定义：同一来源文件且 chunk 文本包含 gold_span。"""

    return (
        doc.metadata.get("source") == item["gold_file"]
        and item["gold_span"] in doc.page_content
    )


class Retriever(Protocol):
    name: str

    def retrieve(
        self, question: str, k: int, trace: dict[str, Any] | None = None
    ) -> list[Document]: ...


class BM25Retriever:
    name = "bm25"

    def __init__(
        self,
        split_docs: Sequence[Document],
        bm25: BM25Okapi | None = None,
    ) -> None:
        self.docs = list(split_docs)
        self.bm25 = bm25 if bm25 is not None else build_bm25(self.docs)

    def retrieve(
        self, question: str, k: int, trace: dict[str, Any] | None = None
    ) -> list[Document]:
        if k <= 0 or not self.docs or self.bm25 is None:
            if trace is not None:
                trace.setdefault("bm25_docs", [])
                trace.setdefault("bm25_rank", {})
            return []
        scores = self.bm25.get_scores(tokenize(question))
        order = sorted(range(len(scores)), key=lambda i: (-float(scores[i]), i))
        results: list[Document] = []
        for index in order:
            if float(scores[index]) <= 0:
                break
            results.append(self.docs[index])
            if len(results) >= k:
                break
        if trace is not None:
            trace["bm25_docs"] = list(results)
            trace["bm25_rank"] = {
                doc.page_content: rank for rank, doc in enumerate(results, start=1)
            }
        return results


class VectorRetriever:
    name = "vector"

    def __init__(self, vector_store: Any) -> None:
        self.vector_store = vector_store

    def retrieve(
        self, question: str, k: int, trace: dict[str, Any] | None = None
    ) -> list[Document]:
        if k <= 0:
            if trace is not None:
                trace.setdefault("vector_docs", [])
                trace.setdefault("vector_rank", {})
            return []
        try:
            docs = list(self.vector_store.similarity_search(question, k=k))
        except CompassError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CompassError(
                "INDEX_READ_FAILED",
                f"向量检索失败：{type(exc).__name__}",
                details={"error_type": type(exc).__name__, "error": str(exc)[:300]},
                hint="检查 CHROMA_DIR 与嵌入模型配置；必要时运行 --rebuild-index 重建索引。",
            ) from exc
        if trace is not None:
            trace["vector_docs"] = list(docs)
            trace["vector_rank"] = {
                doc.page_content: rank for rank, doc in enumerate(docs, start=1)
            }
        return docs


class HybridRRFRetriever:
    name = "hybrid"

    def __init__(
        self,
        vector_retriever: Retriever,
        bm25_retriever: Retriever,
        *,
        rrf_k: int = DEFAULT_RRF_K,
        candidate_k: int = DEFAULT_CANDIDATE_K,
    ) -> None:
        self.vector_retriever = vector_retriever
        self.bm25_retriever = bm25_retriever
        self.rrf_k = rrf_k
        self.candidate_k = candidate_k

    def retrieve(
        self, question: str, k: int, trace: dict[str, Any] | None = None
    ) -> list[Document]:
        if k <= 0:
            return []
        limit = max(self.candidate_k, k)
        vector_docs = self.vector_retriever.retrieve(question, limit)
        bm25_docs = self.bm25_retriever.retrieve(question, limit)
        if trace is not None:
            trace["vector_docs"] = list(vector_docs)
            trace["bm25_docs"] = list(bm25_docs)
            trace["vector_rank"] = {
                doc.page_content: rank
                for rank, doc in enumerate(vector_docs, start=1)
            }
            trace["bm25_rank"] = {
                doc.page_content: rank for rank, doc in enumerate(bm25_docs, start=1)
            }

        pool: dict[tuple[Any, ...], dict[str, Any]] = {}
        for rank, doc in enumerate(vector_docs, start=1):
            key = (doc.metadata.get("source"), doc.page_content)
            if key not in pool:
                pool[key] = {"doc": doc, "score": 0.0}
            pool[key]["score"] += 1.0 / (self.rrf_k + rank)
        for rank, doc in enumerate(bm25_docs, start=1):
            key = (doc.metadata.get("source"), doc.page_content)
            if key not in pool:
                pool[key] = {"doc": doc, "score": 0.0}
            pool[key]["score"] += 1.0 / (self.rrf_k + rank)
        ranked = sorted(pool.values(), key=lambda item: item["score"], reverse=True)
        if trace is not None:
            trace["fusion_candidates"] = [
                {
                    "document": item["doc"],
                    "score": item["score"],
                    "vector_rank": trace.get("vector_rank", {}).get(
                        item["doc"].page_content
                    ),
                    "bm25_rank": trace.get("bm25_rank", {}).get(
                        item["doc"].page_content
                    ),
                }
                for item in ranked
            ]
        return [item["doc"] for item in ranked[:k]]


class Reranker(Protocol):
    name: str

    def rerank(
        self, query: str, docs: Sequence[Document], top_k: int
    ) -> list[Document]: ...


def content_tokens(text: str) -> list[str]:
    """内容词分词：jieba 小写分词，去标点/空白与停用词，保留技术标识符。

    评测审计（query/gold 词面重合、关键实体）与词面重排共用这一口径，
    避免审计口径与检索口径不一致。停用词见 ``_STOPWORDS``。
    """

    return [
        token.lower()
        for token in jieba.lcut(text.lower())
        if _WORD_RE.search(token) and token not in _STOPWORDS
    ]


def _content_tokens(text: str) -> list[str]:
    return content_tokens(text)


class LexicalOverlapReranker:
    """轻量确定性词面重排，不依赖模型/网络；用于评测中的可插拔 rerank 示例。"""

    name = "deterministic-lexical-overlap"

    def rerank(
        self, query: str, docs: Sequence[Document], top_k: int
    ) -> list[Document]:
        if top_k <= 0:
            return []
        query_tokens = _content_tokens(query)
        if not query_tokens:
            return list(docs[:top_k])
        query_set = set(query_tokens)
        lowered_query = query.strip().lower()
        scored: list[tuple[float, int, Document]] = []
        for index, doc in enumerate(docs):
            doc_tokens = _content_tokens(doc.page_content)
            if doc_tokens:
                doc_set = set(doc_tokens)
                overlap = query_set & doc_set
                coverage = len(overlap) / len(query_set)
                frequency = (
                    sum(min(doc_tokens.count(token), 3) for token in overlap)
                    / max(len(query_set) * 3, 1)
                )
            else:
                coverage = 0.0
                frequency = 0.0
            phrase_bonus = (
                0.2
                if lowered_query and lowered_query in doc.page_content.lower()
                else 0.0
            )
            score = coverage + 0.3 * frequency + phrase_bonus
            scored.append((score, index, doc))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [doc for _, _, doc in scored[:top_k]]


class RerankedRetriever:
    name = "retrieved+rerank"

    def __init__(
        self,
        base_retriever: Retriever,
        reranker: Reranker,
        *,
        candidate_k: int = DEFAULT_CANDIDATE_K,
    ) -> None:
        self.base_retriever = base_retriever
        self.reranker = reranker
        self.candidate_k = candidate_k
        self.name = f"{base_retriever.name}+rerank"

    def retrieve(
        self, question: str, k: int, trace: dict[str, Any] | None = None
    ) -> list[Document]:
        if k <= 0:
            return []
        candidates = self.base_retriever.retrieve(
            question, max(self.candidate_k, k), trace=trace
        )
        reranked = self.reranker.rerank(question, candidates, k)
        if trace is not None:
            trace["pre_rerank_docs"] = list(candidates)
            trace["pre_rerank_rank"] = {
                doc.page_content: rank
                for rank, doc in enumerate(candidates, start=1)
            }
            trace["post_rerank_rank"] = {
                doc.page_content: rank
                for rank, doc in enumerate(reranked, start=1)
            }
        return reranked


def build_retriever(
    mode: str,
    *,
    vector_store: Any | None = None,
    split_docs: Sequence[Document] | None = None,
    bm25: BM25Okapi | None = None,
    candidate_k: int = DEFAULT_CANDIDATE_K,
    rrf_k: int = DEFAULT_RRF_K,
    reranker: Reranker | None = None,
) -> Retriever:
    docs = list(split_docs or [])
    if mode == "vector":
        if vector_store is None:
            raise CompassError(
                "INVALID_PARAMETER", "vector 检索模式需要 vector_store"
            )
        return VectorRetriever(vector_store)
    if mode == "bm25":
        return BM25Retriever(docs, bm25=bm25)
    if mode in {"hybrid", "hybrid+rerank"}:
        if vector_store is None:
            raise CompassError(
                "INVALID_PARAMETER", f"{mode} 检索模式需要 vector_store"
            )
        hybrid = HybridRRFRetriever(
            VectorRetriever(vector_store),
            BM25Retriever(docs, bm25=bm25),
            rrf_k=rrf_k,
            candidate_k=candidate_k,
        )
        if mode == "hybrid+rerank":
            return RerankedRetriever(
                hybrid,
                reranker or LexicalOverlapReranker(),
                candidate_k=candidate_k,
            )
        return hybrid
    raise CompassError(
        "INVALID_PARAMETER",
        f"不支持的检索模式：{mode!r}",
        details={"mode": mode, "allowed": ["vector", "bm25", "hybrid", "hybrid+rerank"]},
        hint="可用模式：vector、bm25、hybrid、hybrid+rerank。",
    )
