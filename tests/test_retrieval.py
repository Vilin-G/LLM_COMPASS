from __future__ import annotations

import pytest
from langchain_core.documents import Document

from llm_compass.errors import CompassError
from llm_compass.retrieval import (
    BM25Retriever,
    HybridRRFRetriever,
    LexicalOverlapReranker,
    RerankedRetriever,
    VectorRetriever,
    build_bm25,
    build_retriever,
    match_gold,
)
from tests.helpers import open_service


def _doc(source: str, content: str) -> Document:
    return Document(page_content=content, metadata={"source": source})


class StubRetriever:
    def __init__(self, name: str, docs: list[Document]):
        self.name = name
        self.docs = docs

    def retrieve(self, question: str, k: int, trace=None):
        selected = list(self.docs[:k])
        if trace is not None:
            trace[f"{self.name}_docs"] = selected
            trace[f"{self.name}_rank"] = {
                doc.page_content: index
                for index, doc in enumerate(selected, start=1)
            }
        return selected


def test_bm25_retriever_matches_keyword_and_handles_no_overlap():
    docs = [
        _doc("a.md", "BM25 的 k1 参数控制词频饱和。"),
        _doc("b.md", "Chroma 的 HNSW 索引使用图结构。"),
        _doc("c.md", "RRF 只看名次，不看分数。"),
    ]
    retriever = BM25Retriever(docs)
    results = retriever.retrieve("BM25 k1 词频", 2)
    assert results
    assert results[0].metadata["source"] == "a.md"
    assert retriever.retrieve("完全不存在zzzz", 3) == []

    empty = BM25Retriever([])
    trace: dict = {}
    assert empty.retrieve("BM25", 3, trace=trace) == []
    assert trace["bm25_docs"] == []
    assert build_bm25([]) is None


def test_vector_retriever_with_chroma_and_offline_embeddings(sample_settings):
    with open_service(sample_settings) as service:
        retriever = VectorRetriever(service.vector_store)
        results = retriever.retrieve("BM25 的 b 参数默认值是多少", 2)
        assert results
        assert results[0].metadata["source"] == "alpha.md"


def test_hybrid_rrf_fuses_two_rankings_with_expected_order():
    doc_a = _doc("a.md", "A")
    doc_b = _doc("b.md", "B")
    doc_c = _doc("c.md", "C")
    doc_d = _doc("d.md", "D")
    vector = StubRetriever("vector", [doc_a, doc_b, doc_c])
    bm25 = StubRetriever("bm25", [doc_b, doc_d, doc_a])
    hybrid = HybridRRFRetriever(vector, bm25, rrf_k=60, candidate_k=20)
    trace: dict = {}
    results = hybrid.retrieve("q", 4, trace=trace)
    assert [doc.page_content for doc in results] == ["B", "A", "D", "C"]
    assert trace["vector_rank"]["A"] == 1
    assert trace["bm25_rank"]["B"] == 1
    assert [doc.page_content for doc in hybrid.retrieve("q", 2)] == ["B", "A"]


def test_hybrid_empty_inputs_return_empty():
    hybrid = HybridRRFRetriever(
        StubRetriever("vector", []), StubRetriever("bm25", [])
    )
    assert hybrid.retrieve("q", 3) == []
    assert hybrid.retrieve("q", 0) == []


def test_lexical_overlap_reranker_is_deterministic():
    docs = [
        _doc("noise.md", "Chroma 默认距离函数是 L2。"),
        _doc("answer.md", "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。"),
        _doc("other.md", "Reducer 是 State 字段的更新规则。"),
    ]
    reranker = LexicalOverlapReranker()
    first = reranker.rerank("BM25 的 b 参数默认值是多少", docs, 2)
    second = reranker.rerank("BM25 的 b 参数默认值是多少", docs, 2)
    assert [doc.metadata["source"] for doc in first] == [
        "answer.md",
        "noise.md",
    ]
    assert [doc.page_content for doc in first] == [doc.page_content for doc in second]
    assert [doc.metadata["source"] for doc in reranker.rerank("", docs, 2)] == [
        "noise.md",
        "answer.md",
    ]


def test_reranked_retriever_wraps_base_and_uses_candidate_pool():
    docs = [
        _doc("noise.md", "Chroma 默认距离函数是 L2。"),
        _doc("answer.md", "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。"),
    ]
    base = StubRetriever("hybrid", docs)
    retriever = RerankedRetriever(base, LexicalOverlapReranker(), candidate_k=20)
    assert retriever.name == "hybrid+rerank"
    result = retriever.retrieve("BM25 b 参数默认值", 1)
    assert result[0].metadata["source"] == "answer.md"


def test_build_retriever_modes_and_parameter_errors():
    docs = [_doc("a.md", "BM25 b 参数默认值 0.75")]

    class StubStore:
        def similarity_search(self, question, k):
            return docs[:k]

    store = StubStore()
    assert build_retriever("vector", vector_store=store).name == "vector"
    assert build_retriever("bm25", split_docs=docs).name == "bm25"
    assert build_retriever("hybrid", vector_store=store, split_docs=docs).name == "hybrid"
    assert (
        build_retriever(
            "hybrid+rerank", vector_store=store, split_docs=docs
        ).name
        == "hybrid+rerank"
    )
    with pytest.raises(CompassError) as exc_info:
        build_retriever("unknown", vector_store=store, split_docs=docs)
    assert exc_info.value.code == "INVALID_PARAMETER"
    assert exc_info.value.http_status == 400
    with pytest.raises(CompassError) as exc_info:
        build_retriever("vector")
    assert exc_info.value.code == "INVALID_PARAMETER"


def test_match_gold_requires_matching_source_and_span():
    doc = _doc("alpha.md", "BM25 的 b 参数默认值是 0.75。")
    item = {
        "gold_file": "alpha.md",
        "gold_span": "BM25 的 b 参数默认值是 0.75",
    }
    assert match_gold(doc, item) is True
    assert match_gold(_doc("beta.md", doc.page_content), item) is False
    assert match_gold(doc, {**item, "gold_span": "不存在"}) is False


def test_vector_retriever_classifies_store_errors():
    class BrokenStore:
        def similarity_search(self, question, k):
            raise RuntimeError("sqlite disk error")

    with pytest.raises(CompassError) as exc_info:
        VectorRetriever(BrokenStore()).retrieve("q", 3)
    assert exc_info.value.code == "INDEX_READ_FAILED"
    assert exc_info.value.http_status == 500

    expected = CompassError("EMBEDDING_TIMEOUT", "嵌入调用超时")

    class TimeoutStore:
        def similarity_search(self, question, k):
            raise expected

    with pytest.raises(CompassError) as exc_info:
        VectorRetriever(TimeoutStore()).retrieve("q", 3)
    assert exc_info.value is expected
    assert exc_info.value.code == "EMBEDDING_TIMEOUT"
