"""来源片段只读预览：仅过滤内存中已索引的 chunks，不触碰文件系统。

安全边界：
- 只做「索引来源名精确相等」过滤（``doc.metadata["source"] == source``），
  不拼接路径、不打开文件、不做目录遍历或路径规范化，因此 ``../../etc``
  之类的输入与任意未知字符串一样只会得到 404；
- 只读取 ``RAGService.split_docs``（建立索引时切分并驻留内存的文档），
  不重新读盘、不改动检索主链与图逻辑；
- 返回条数与每段长度都有硬上限，避免把整篇笔记一次性回显。
"""

from __future__ import annotations

from typing import Any, Sequence

from .errors import CompassError

MAX_PREVIEW_CHUNKS = 3
MAX_PREVIEW_CHARS = 800
MAX_SOURCE_LENGTH = 256


class SourceNotFoundError(CompassError):
    """来源不在已索引 chunks 中：稳定码 ``SOURCE_NOT_FOUND`` + HTTP 404。"""

    def __init__(self) -> None:
        super().__init__(
            "INVALID_PARAMETER",
            "未找到该来源的已索引片段",
            hint="请从回答的引用书签中选择来源文件名。",
            http_status=404,
            retryable=False,
        )
        self.code = "SOURCE_NOT_FOUND"


def preview_source_chunks(
    documents: Sequence[Any],
    source: Any,
    *,
    max_chunks: int = MAX_PREVIEW_CHUNKS,
    max_chars: int = MAX_PREVIEW_CHARS,
) -> dict[str, Any] | None:
    """按来源文件名精确过滤内存已索引 chunks，返回截断后的真实片段。"""

    if not isinstance(source, str) or not source or len(source) > MAX_SOURCE_LENGTH:
        return None
    matched = [
        doc
        for doc in documents or ()
        if str((getattr(doc, "metadata", None) or {}).get("source", "")) == source
    ]
    if not matched:
        return None
    limit_chunks = max(1, int(max_chunks))
    limit_chars = max(1, int(max_chars))
    chunks: list[dict[str, Any]] = []
    for ordinal, doc in enumerate(matched[:limit_chunks], start=1):
        text = str(getattr(doc, "page_content", "") or "")
        chunks.append(
            {
                "index": ordinal,
                "text": text[:limit_chars],
                "truncated": len(text) > limit_chars,
            }
        )
    return {
        "source": source,
        "chunks": chunks,
        "total_chunks": len(matched),
        "returned_chunks": len(chunks),
        "max_chunks": limit_chunks,
        "max_chars": limit_chars,
    }


__all__ = [
    "MAX_PREVIEW_CHARS",
    "MAX_PREVIEW_CHUNKS",
    "MAX_SOURCE_LENGTH",
    "SourceNotFoundError",
    "preview_source_chunks",
]
