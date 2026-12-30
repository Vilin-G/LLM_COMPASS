"""应用服务：LangGraph 问答流程，供 CLI / API / 测试共同调用。"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from contextvars import copy_context
from dataclasses import asdict, dataclass
from typing import Any, TypedDict

from langchain_core.documents import Document
from langgraph.graph import END, START, StateGraph

from .config import Settings, validate_provider_fields
from .errors import CompassError, redact_secrets, reset_request_id, set_request_id
from .indexing import IndexInfo, IndexManager, load_and_split
from .metrics import MetricsRegistry
from .providers import build_chat_model, build_embeddings
from .retrieval import (
    Retriever,
    build_bm25,
    build_retriever,
)

logger = logging.getLogger("llm_compass.service")

MAX_QUESTION_LENGTH = 2000
EMPTY_ANSWER = "没有找到相关文档捏，无法生成答案喵。"
INSUFFICIENT_ANSWER = "抱歉呐，笔记里暂时没有相关内容喵~"


class RAGState(TypedDict, total=False):
    question: str
    answer: str
    context: str
    grade: str
    router: str
    sources: list[str]
    code: str
    outcome: str
    refusal_code: str
    retrieved_count: int


@dataclass(frozen=True)
class AskResult:
    request_id: str
    answer: str
    code: str
    outcome: str
    route: str
    grade: str | None
    sources: list[str]
    retrieved_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _as_text(value: Any) -> str:
    content = value.content if hasattr(value, "content") else value
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", "")))
            else:
                parts.append(str(item))
        content = "".join(parts)
    if content is None:
        return ""
    return str(content).strip()


def _router_prompt(question: str) -> str:
    return f"""
        你作为一个知识库问答工具的分支路由决策器，根据用户提出的问题，判断用户的问题是需要使用
        知识库的内容来回答。如果是，则返回“notes”，如果用户只是在问候或闲聊则返回“chat”。
        无论是何种情况，你都必须而且只能返回一个单一字符串chat 或者 notes。
        问题：
            {question}
        """


def _direct_prompt(question: str) -> str:
    return f"""
        你是用户的学习助手，友好地回应用户的问题。
        问题：
            {question}
        """


def _grade_prompt(question: str, context: str) -> str:
    return f"""
                你是检索质量评估员，下面是用户问题和检索到的知识内容，判断这些内容是否足以回答问题，
                只准回答 yes 或 no。
                知识内容：
                    {context}
                问题：
                    {question}
                """


def _answer_prompt(question: str, context: str) -> str:
    return f"""
                    请根据下面的内容或者知识,总结性地、详细地回答用户的问题。
                    如果知识内容足以回答，请依据内容回答，并在结束时单独列出"参考来源"，只写你实际引用的文件名。
                    如果知识内容不足以回答这个问题，请直接回答"笔记里没有相关内容"，且不要输出参考来源。
                    绝对不准捏造内容。
                    
                    知识内容：
                    {context}

                    问题：
                    {question}
                    """


class RAGService:
    """应用服务：持有 LLM、嵌入、索引、BM25 与 LangGraph，统一执行问答。"""

    def __init__(
        self,
        *,
        settings: Settings,
        llm: Any,
        embeddings: Any,
        vector_store: Any,
        split_docs: list[Document],
        bm25: Any,
        retriever: Retriever,
        index_info: IndexInfo,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.embeddings = embeddings
        self.vector_store = vector_store
        self.split_docs = split_docs
        self.bm25 = bm25
        self.retriever = retriever
        self.index_info = index_info
        # 韧性边界：并发上限用信号量+固定大小线程池双重约束，慢依赖不会无界占用线程。
        max_concurrent = int(settings.max_concurrent_requests)
        if not (1 <= max_concurrent <= 256):
            raise CompassError(
                "CONFIG_INVALID",
                f"max_concurrent_requests={max_concurrent} 超出允许范围 [1, 256]",
                details={"field": "API_MAX_CONCURRENT_REQUESTS"},
            )
        request_timeout = float(settings.request_timeout_seconds)
        if not (0.0 <= request_timeout <= 600.0) or (0 < request_timeout < 0.1):
            raise CompassError(
                "CONFIG_INVALID",
                f"request_timeout_seconds={request_timeout} 不合法（0=禁用，或 0.1~600）",
                details={"field": "API_REQUEST_TIMEOUT_SECONDS"},
            )
        self.max_concurrent_requests = max_concurrent
        self.request_timeout_seconds = request_timeout
        self.metrics = MetricsRegistry()
        self._slots = threading.BoundedSemaphore(max_concurrent)
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent, thread_name_prefix="rag-ask"
        )
        self._closed = False
        self.graph = self._build_graph()

    def close(self) -> None:
        """关闭问答线程池（不等待在途慢请求；线程池固定大小，退出时由解释器收尾）。"""

        if self._closed:
            return
        self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    @classmethod
    def create(
        cls,
        settings: Settings,
        *,
        llm: Any | None = None,
        embeddings: Any | None = None,
        rebuild_index: bool = False,
        retriever_mode: str = "hybrid",
    ) -> "RAGService":
        # 先做配置校验，避免配置缺失时先写了一半索引再报错。
        if embeddings is None and settings.embedding_backend == "provider":
            validate_provider_fields(settings, need_chat=False, need_embedding=True)
        if llm is None:
            validate_provider_fields(settings, need_chat=True, need_embedding=False)
        if embeddings is None:
            embeddings = build_embeddings(settings)
        if llm is None:
            llm = build_chat_model(settings)

        split_docs = load_and_split(settings)
        vector_store, index_info = IndexManager(settings, embeddings).ensure_index(
            split_docs, rebuild=rebuild_index
        )
        bm25 = build_bm25(split_docs)
        retriever = build_retriever(
            retriever_mode,
            vector_store=vector_store,
            split_docs=split_docs,
            bm25=bm25,
            candidate_k=settings.candidate_k,
            rrf_k=settings.rrf_k,
        )
        return cls(
            settings=settings,
            llm=llm,
            embeddings=embeddings,
            vector_store=vector_store,
            split_docs=split_docs,
            bm25=bm25,
            retriever=retriever,
            index_info=index_info,
        )

    def _invoke_llm(self, prompt: str) -> str:
        return _as_text(self.llm.invoke(prompt))

    def _build_graph(self):
        def router_node(state: RAGState) -> dict[str, Any]:
            raw = self._invoke_llm(_router_prompt(state["question"]))
            route = raw.strip().lower()
            if "notes" in route:
                route = "notes"
            elif "chat" in route:
                route = "chat"
            else:
                route = "chat"
            return {"router": route}

        def direct_answer_node(state: RAGState) -> dict[str, Any]:
            answer = self._invoke_llm(_direct_prompt(state["question"]))
            return {
                "answer": answer,
                "code": "OK",
                "outcome": "chat",
                "sources": [],
                "retrieved_count": 0,
            }

        def retrieve_node(state: RAGState) -> dict[str, Any]:
            question = state["question"]
            if not self.split_docs:
                return {
                    "context": "",
                    "sources": [],
                    "retrieved_count": 0,
                    "refusal_code": "EMPTY_KNOWLEDGE_BASE",
                }
            results = self.retriever.retrieve(question, self.settings.top_k)
            if not results:
                return {
                    "context": "",
                    "sources": [],
                    "retrieved_count": 0,
                    "refusal_code": "NO_RETRIEVAL_RESULT",
                }
            blocks: list[str] = []
            sources: list[str] = []
            for doc in results:
                source = str(doc.metadata.get("source", ""))
                if source and source not in sources:
                    sources.append(source)
                blocks.append(f"【来源】：{source}\n{doc.page_content}")
            return {
                "context": "\n\n".join(blocks),
                "sources": sources,
                "retrieved_count": len(results),
                "refusal_code": "",
            }

        def grade_node(state: RAGState) -> dict[str, Any]:
            raw = self._invoke_llm(
                _grade_prompt(state["question"], state.get("context", ""))
            )
            grade = "yes" if "yes" in raw.strip().lower() else "no"
            return {"grade": grade}

        def answer_node(state: RAGState) -> dict[str, Any]:
            context = state.get("context", "")
            if not context.strip():
                return {
                    "answer": EMPTY_ANSWER,
                    "code": "NO_RETRIEVAL_RESULT",
                    "outcome": "no_answer",
                    "sources": [],
                }
            answer = self._invoke_llm(
                _answer_prompt(state["question"], context)
            )
            return {
                "answer": answer,
                "code": "OK",
                "outcome": "answered",
            }

        def no_answer_node(state: RAGState) -> dict[str, Any]:
            refusal = state.get("refusal_code")
            if refusal == "EMPTY_KNOWLEDGE_BASE":
                return {
                    "answer": EMPTY_ANSWER,
                    "code": "EMPTY_KNOWLEDGE_BASE",
                    "outcome": "no_answer",
                    "sources": [],
                }
            if refusal == "NO_RETRIEVAL_RESULT":
                return {
                    "answer": EMPTY_ANSWER,
                    "code": "NO_RETRIEVAL_RESULT",
                    "outcome": "no_answer",
                    "sources": [],
                }
            return {
                "answer": INSUFFICIENT_ANSWER,
                "code": "INSUFFICIENT_EVIDENCE",
                "outcome": "no_answer",
                "sources": [],
            }

        def route_decision(state: RAGState) -> str:
            return state.get("router", "chat")

        def retrieve_decision(state: RAGState) -> str:
            return "no_answer" if state.get("refusal_code") else "grade"

        def grade_decision(state: RAGState) -> str:
            return state.get("grade", "no")

        builder = StateGraph(RAGState)
        builder.add_node("router", router_node)
        builder.add_node("direct_answer", direct_answer_node)
        builder.add_node("retrieve", retrieve_node)
        builder.add_node("grade", grade_node)
        builder.add_node("answer", answer_node)
        builder.add_node("no_answer", no_answer_node)

        builder.add_edge(START, "router")
        builder.add_conditional_edges(
            "router",
            route_decision,
            {"notes": "retrieve", "chat": "direct_answer"},
        )
        builder.add_conditional_edges(
            "retrieve",
            retrieve_decision,
            {"no_answer": "no_answer", "grade": "grade"},
        )
        builder.add_conditional_edges(
            "grade",
            grade_decision,
            {"yes": "answer", "no": "no_answer"},
        )
        builder.add_edge("answer", END)
        builder.add_edge("no_answer", END)
        builder.add_edge("direct_answer", END)
        return builder.compile()

    def health_info(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "index": self.index_info.as_dict(),
            "retrieval": {
                "mode": self.retriever.name,
                "top_k": self.settings.top_k,
                "candidate_k": self.settings.candidate_k,
                "rrf_k": self.settings.rrf_k,
            },
            "config": self.settings.public_dict(),
            "concurrency": {
                "max_concurrent_requests": self.max_concurrent_requests,
                "in_flight": self.metrics.in_flight(),
                "request_timeout_seconds": self.request_timeout_seconds,
            },
        }

    def retrieve(
        self,
        question: str,
        k: int | None = None,
        trace: dict[str, Any] | None = None,
    ) -> list[Document]:
        if not isinstance(question, str) or not question.strip():
            raise CompassError(
                "INVALID_PARAMETER",
                "question 必须是非空字符串",
                details={"field": "question"},
                hint="请输入一个非空问题。",
            )
        return self.retriever.retrieve(
            question.strip(),
            self.settings.top_k if k is None else k,
            trace=trace,
        )

    def ask(
        self,
        question: str,
        request_id: str | None = None,
        *,
        timeout_seconds: float | None = None,
        slot_wait_seconds: float | None = None,
    ) -> AskResult:
        """执行问答；受并发上限与端到端超时约束。

        ``timeout_seconds`` 为 None 时用配置值（0=禁用）；``slot_wait_seconds``
        为 None 时最多等待可用槽位 timeout 时长，API 层传 0 表示满载立即以
        SERVICE_BUSY 背压拒绝，不在队列里无界堆积。
        """

        request_id = request_id or uuid.uuid4().hex
        started = time.perf_counter()
        code_for_metrics = "INTERNAL_ERROR"
        http_for_metrics: int | None = None
        try:
            if not isinstance(question, str):
                raise CompassError(
                    "INVALID_PARAMETER",
                    "question 必须是字符串",
                    details={"field": "question"},
                    hint="请求体示例：{\"question\": \"什么是 RRF？\"}",
                )
            cleaned = question.strip()
            if not cleaned:
                raise CompassError(
                    "INVALID_PARAMETER",
                    "question 不能为空",
                    details={"field": "question"},
                    hint="请输入一个非空的学习类问题。",
                )
            if len(cleaned) > MAX_QUESTION_LENGTH:
                raise CompassError(
                    "INVALID_PARAMETER",
                    f"question 超过最大长度 {MAX_QUESTION_LENGTH} 字符",
                    details={"field": "question", "max_length": MAX_QUESTION_LENGTH},
                    hint="请缩短问题后重试。",
                )
            effective_timeout = (
                self.request_timeout_seconds if timeout_seconds is None else float(timeout_seconds)
            )
            timeout_value: float | None = None if effective_timeout == 0 else effective_timeout
            if slot_wait_seconds is None:
                slot_wait: float = timeout_value if timeout_value is not None else 30.0
            else:
                slot_wait = float(slot_wait_seconds)
            if not self._slots.acquire(timeout=max(slot_wait, 0.0)):
                raise CompassError(
                    "SERVICE_BUSY",
                    "当前并发请求已达上限，已拒绝新请求（背压）",
                    details={
                        "max_concurrent_requests": self.max_concurrent_requests,
                        "in_flight": self.metrics.in_flight(),
                    },
                    hint="稍后重试；该错误可重试，不会在服务端无限排队。",
                )
            self.metrics.request_started()
            slot_transferred = False
            try:
                def _run() -> AskResult:
                    try:
                        return self._ask_inner(cleaned, request_id)
                    finally:
                        self.metrics.request_finished()
                        self._slots.release()

                token = set_request_id(request_id)
                try:
                    ctx = copy_context()
                finally:
                    reset_request_id(token)
                try:
                    future = self._executor.submit(ctx.run, _run)
                except RuntimeError as exc:
                    raise CompassError(
                        "DEPENDENCY_UNAVAILABLE",
                        "问答服务正在关闭或线程池不可用",
                        details={"error_type": type(exc).__name__},
                        hint="检查服务端日志；重启服务后重试。",
                    ) from exc
                slot_transferred = True
                try:
                    result = future.result(timeout=timeout_value)
                except FuturesTimeoutError as exc:
                    # 工作线程仍在执行且继续持有槽位，直到慢调用真正返回，
                    # 因此线程/协程数量不会随超时请求无界增长。
                    raise CompassError(
                        "REQUEST_TIMEOUT",
                        f"请求处理超时（端到端超时 {timeout_value:g} 秒）",
                        details={
                            "timeout_seconds": timeout_value,
                            "max_concurrent_requests": self.max_concurrent_requests,
                        },
                        hint="上游模型/嵌入可能响应缓慢；可稍后重试，或调大 API_REQUEST_TIMEOUT_SECONDS。",
                    ) from exc
            finally:
                if not slot_transferred:
                    # 提交前失败：槽位所有权仍在本调用方，必须释放。
                    # 提交成功后由工作线程在 _run 的 finally 释放（超时也不例外）。
                    self.metrics.request_finished()
                    self._slots.release()
            code_for_metrics = result.code
            http_for_metrics = 200
            return result
        except CompassError as exc:
            code_for_metrics = exc.code
            http_for_metrics = exc.http_status
            raise
        finally:
            # by_http_status 由 API 中间件统一记录，这里只记业务码避免双计数；
            # CLI 调用无 HTTP 状态时 http_for_metrics 仅用于错误分类展示。
            self.metrics.record_ask(
                code_for_metrics,
                (time.perf_counter() - started) * 1000.0,
                http_status=None,
            )

    def _ask_inner(self, cleaned: str, request_id: str) -> AskResult:
        try:
            state = self.graph.invoke({"question": cleaned})
        except CompassError as exc:
            safe = redact_secrets(exc.message, [self.settings.api_key])
            logger.error(
                "request_id=%s code=%s message=%s", request_id, exc.code, safe
            )
            raise
        except Exception as exc:  # noqa: BLE001 - 统一兜底并保留原因链
            safe = str(redact_secrets(str(exc), [self.settings.api_key]))[:300]
            logger.error(
                "request_id=%s unexpected_error type=%s message=%s",
                request_id,
                type(exc).__name__,
                safe,
            )
            raise CompassError(
                "INTERNAL_ERROR",
                "服务内部错误，请查看服务端日志。",
                details={"error_type": type(exc).__name__, "error": safe},
                hint="使用 response 中的 request_id 在服务端日志中定位问题。",
            ) from exc

        answer = _as_text(state.get("answer"))
        route = state.get("router", "chat")
        code = state.get("code") or "OK"
        outcome = state.get("outcome") or ("answered" if code == "OK" else "no_answer")
        if not answer:
            raise CompassError(
                "MODEL_ERROR",
                "模型返回了空回答",
                details={"route": route, "code": code},
                hint="检查模型服务状态；该错误不会自动重试无限次。",
            )
        result = AskResult(
            request_id=request_id,
            answer=answer,
            code=code,
            outcome=outcome,
            route=route,
            grade=state.get("grade") if route == "notes" else None,
            sources=list(state.get("sources") or []),
            retrieved_count=int(state.get("retrieved_count") or 0),
        )
        logger.info(
            "request_id=%s route=%s code=%s outcome=%s retrieved=%d",
            request_id,
            result.route,
            result.code,
            result.outcome,
            result.retrieved_count,
        )
        return result
