"""LLM Compass 命令行入口。

核心逻辑在 ``llm_compass`` 包中，CLI / API / Web 共用 ``RAGService``，
错误码、重试边界与索引校验保持一致。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import uuid
from typing import Any

from llm_compass.config import Settings
from llm_compass.errors import CompassError, redact_secrets
from llm_compass.indexing import (
    IndexInfo,
    IndexManager,
    close_vector_store,
    load_and_split as _load_and_split,
)
from llm_compass.providers import (
    build_chat_model,
    build_embeddings as _build_embeddings,
)
from llm_compass.retrieval import (
    build_bm25,
    build_retriever,
)
from llm_compass.service import RAGService

logger = logging.getLogger("llm_compass.cli")


def _configure_logging() -> None:
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _secrets(settings: Settings | None = None) -> list[str]:
    secrets: list[str] = []
    if settings is not None and settings.api_key:
        secrets.append(settings.api_key)
    env_key = os.getenv("DASHSCOPE_API_KEY", "")
    if env_key:
        secrets.append(env_key)
    return secrets


def _print_error(
    exc: CompassError,
    request_id: str,
    *,
    settings: Settings | None = None,
    as_json: bool = False,
) -> None:
    if as_json:
        print(
            json.dumps(
                exc.to_dict(request_id, _secrets(settings)),
                ensure_ascii=False,
            )
        )
        return
    message = redact_secrets(exc.message, _secrets(settings))
    print(f"[{exc.code}] {message} (request_id={request_id})", file=sys.stderr)
    if exc.hint:
        print(f"提示: {redact_secrets(exc.hint, _secrets(settings))}", file=sys.stderr)


def rebuild_index(settings: Settings) -> IndexInfo:
    embeddings = _build_embeddings(settings)
    split_docs = _load_and_split(settings)
    store, info = IndexManager(settings, embeddings).ensure_index(
        split_docs, rebuild=True
    )
    close_vector_store(store)
    return info


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LLM Compass 学习笔记智能问答 CLI",
    )
    parser.add_argument(
        "-q",
        "--question",
        default=None,
        help="一次性提问并输出答案；不传则进入交互模式",
    )
    parser.add_argument(
        "--rebuild-index",
        action="store_true",
        help="安全重建 Chroma 索引（可单独使用，也可与 --question 同用）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="一次性模式输出机器可读 JSON（错误也输出同一套错误字段）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _configure_logging()
    request_id = uuid.uuid4().hex
    need_chat = not (args.rebuild_index and args.question is None)

    try:
        settings = Settings.from_env(require_chat=need_chat)
    except CompassError as exc:
        _print_error(exc, request_id, as_json=args.json)
        return exc.exit_code

    if args.rebuild_index and args.question is None:
        try:
            info = rebuild_index(settings)
        except CompassError as exc:
            _print_error(exc, request_id, settings=settings, as_json=args.json)
            return exc.exit_code
        if args.json:
            print(json.dumps(info.as_dict(), ensure_ascii=False))
        else:
            print(
                f"索引重建完成：chunks={info.chunk_count} "
                f"embedding_backend={info.embedding_backend} "
                f"embedding_model={info.embedding_model}"
            )
        return 0

    try:
        service = RAGService.create(settings, rebuild_index=args.rebuild_index)
    except CompassError as exc:
        _print_error(exc, request_id, settings=settings, as_json=args.json)
        return exc.exit_code

    if args.question is not None:
        request_id = uuid.uuid4().hex
        try:
            result = service.ask(args.question, request_id=request_id)
        except CompassError as exc:
            _print_error(exc, request_id, settings=settings, as_json=args.json)
            return exc.exit_code
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False))
        else:
            print(result.answer)
            if result.outcome == "partial_answer":
                coverage_note = "（部分回答）"
                if result.evidence_coverage is not None:
                    coverage_note += f" 证据覆盖 {result.evidence_coverage:.0%}"
                print(coverage_note)
                if result.evidence_gaps:
                    print("缺失/不确定的内容: " + "；".join(result.evidence_gaps))
            if result.sources and result.outcome in {"answered", "partial_answer"}:
                print("\n来源: " + "、".join(result.sources))
        return 0

    print("请输入您的困扰喵~！我在听喵（输入 quit / q / exit / 退出 结束）：")
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            print("\n好的喵！感谢使用")
            return 0
        if line.strip().lower() in {"quit", "q", "exit", "退出"}:
            print("好的喵！感谢使用")
            return 0
        if not line.strip():
            continue
        request_id = uuid.uuid4().hex
        print("~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~")
        try:
            result = service.ask(line, request_id=request_id)
        except CompassError as exc:
            _print_error(exc, request_id, settings=settings)
            continue
        print(result.answer)
        if result.outcome == "partial_answer" and result.evidence_gaps:
            print("缺失/不确定的内容: " + "；".join(result.evidence_gaps))
        if result.sources and result.outcome in {"answered", "partial_answer"}:
            print("来源: " + "、".join(result.sources))


# ---- 兼容旧调用方的薄封装（内部仍调用同一套核心实现） ----

def build_llm():
    return build_chat_model(Settings.from_env(require_chat=True))


def build_embeddings():
    return _build_embeddings(Settings.from_env(require_chat=False))


def load_and_split():
    return _load_and_split(Settings())


def retrieve_documents(
    question: str,
    split_docs,
    bm25,
    vector_store,
    k: int = 3,
    rank_trace: dict[str, Any] | None = None,
):
    settings = Settings()
    retriever = build_retriever(
        "hybrid",
        vector_store=vector_store,
        split_docs=split_docs,
        bm25=bm25,
        candidate_k=settings.candidate_k,
        rrf_k=settings.rrf_k,
    )
    return retriever.retrieve(question, k, trace=rank_trace)


def build_graph(vector_store, llm, bm25=None, split_docs=None, settings=None):
    """兼容旧签名：构造绑定到给定组件的 RAGService 并返回其 LangGraph。"""

    settings = settings or Settings()
    split_docs = list(split_docs or [])
    bm25 = bm25 if bm25 is not None else build_bm25(split_docs)
    retriever = build_retriever(
        "hybrid",
        vector_store=vector_store,
        split_docs=split_docs,
        bm25=bm25,
        candidate_k=settings.candidate_k,
        rrf_k=settings.rrf_k,
    )
    index_info = IndexInfo(
        chunk_count=len(split_docs),
        notes_fingerprint="",
        config_fingerprint=settings.config_fingerprint(),
        embedding_backend=settings.embedding_backend,
        embedding_model=settings.embedding_model,
        distance_space=settings.distance_space,
        rebuilt=False,
        rebuild_reason=None,
    )
    service = RAGService(
        settings=settings,
        llm=llm,
        embeddings=None,
        vector_store=vector_store,
        split_docs=split_docs,
        bm25=bm25,
        retriever=retriever,
        index_info=index_info,
    )
    return service.graph


if __name__ == "__main__":
    raise SystemExit(main())
