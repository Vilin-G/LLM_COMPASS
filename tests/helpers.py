from __future__ import annotations

import gc
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from llm_compass.config import Settings
from llm_compass.indexing import close_vector_store
from llm_compass.service import RAGService

SAMPLE_NOTES = {
    "alpha.md": (
        "# BM25 与 RRF\n\n"
        "BM25 的 b 参数默认值是 0.75，用于文档长度归一化。\n"
        "RRF 完全不用分数，只用名次。\n"
    ),
    "beta.md": (
        "# Chroma\n\n"
        "Chroma 默认距离函数是 L2，而 HNSW 的 M 参数控制邻居数量。\n"
    ),
    "gamma.md": (
        "# LangGraph\n\n"
        "Reducer = State 字段的“更新/合并规则”。\n"
        "LangGraph 支持持久执行与人工监督。\n"
    ),
}


class FakeLLM:
    """可控的聊天模型替身：按提示词类型返回路由/评估/回答。"""

    def __init__(
        self,
        *,
        route: str = "notes",
        grade: str = "yes",
        answer: str = "根据笔记内容回答。\n\n参考来源：alpha.md",
        direct_answer: str = "你好，我是学习助手。",
        error: BaseException | None = None,
        error_on: str | None = None,
        error_sequence: list[BaseException | None] | None = None,
        answer_sequence: list[str] | None = None,
    ) -> None:
        self.route = route
        self.grade = grade
        self.answer = answer
        self.direct_answer = direct_answer
        self.error = error
        self.error_on = error_on
        self.error_sequence = list(error_sequence) if error_sequence is not None else None
        # 验收修正：partial 校验修复/模板降级需要逐次返回不同回答。
        self.answer_sequence = list(answer_sequence) if answer_sequence is not None else None
        self.calls: list[str] = []
        self.kinds: list[str] = []

    @staticmethod
    def _kind(prompt: str) -> str:
        if "分支路由决策器" in prompt:
            return "router"
        if "你是用户的学习助手" in prompt:
            return "direct"
        if "检索质量评估员" in prompt:
            return "grade"
        return "answer"

    def invoke(self, prompt: str) -> str:
        kind = self._kind(prompt)
        self.calls.append(prompt)
        self.kinds.append(kind)
        if self.error_sequence:
            error = self.error_sequence.pop(0)
            if error is not None:
                raise error
        if self.error is not None and (
            self.error_on is None or self.error_on in {kind, "any"}
        ):
            raise self.error
        if kind == "router":
            return self.route
        if kind == "direct":
            return self.direct_answer
        if kind == "grade":
            return self.grade
        if self.answer_sequence:
            return self.answer_sequence.pop(0)
        return self.answer


def write_notes(notes_dir: Path, notes: dict[str, str]) -> Path:
    notes_dir.mkdir(parents=True, exist_ok=True)
    for name, content in notes.items():
        (notes_dir / name).write_text(content, encoding="utf-8")
    return notes_dir


def make_test_settings(
    tmp_path: Path,
    *,
    notes_dir: Path | None = None,
    chroma_dir: Path | None = None,
    **overrides: Any,
) -> Settings:
    return Settings.offline(
        notes_dir=notes_dir or (tmp_path / "notes"),
        chroma_dir=chroma_dir or (tmp_path / "chroma"),
        **overrides,
    )


def make_service(
    settings: Settings,
    *,
    llm: Any | None = None,
    embeddings: Any | None = None,
    **kwargs: Any,
) -> RAGService:
    return RAGService.create(
        settings,
        llm=llm if llm is not None else FakeLLM(),
        embeddings=embeddings,
        **kwargs,
    )


def close_service(service: RAGService) -> None:
    close = getattr(service, "close", None)
    if callable(close):
        close()
    close_vector_store(service.vector_store)
    gc.collect()


@contextmanager
def open_service(
    settings: Settings,
    *,
    llm: Any | None = None,
    embeddings: Any | None = None,
    **kwargs: Any,
) -> Iterator[RAGService]:
    service = make_service(settings, llm=llm, embeddings=embeddings, **kwargs)
    try:
        yield service
    finally:
        close_service(service)
