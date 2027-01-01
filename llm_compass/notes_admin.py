"""管理端笔记写入与知识库来源汇总的纯 helper（契约 §4/§5）。

- 文件名/内容校验：纯函数，失败抛 ``RoleApiError``（400 + 契约 code）；
- 原子写：同目录临时文件写入后 ``os.replace``，异常清理临时文件；
- ``/knowledge/sources`` 分组：只读内存 ``split_docs``，不扫磁盘内容；
- ``refresh_index`` 结果扁平化：``IndexInfo.as_dict()`` 平铺 + ``duration_ms``。
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from .roles import RoleApiError

MAX_NOTE_CONTENT_CHARS = 8000
MAX_NOTE_CONTENT_BYTES = 28000
MIN_FILENAME_CHARS = 3
MAX_FILENAME_CHARS = 83
MAX_STEM_CHARS = 80
MAX_KNOWLEDGE_PREVIEW_CHARS = 160

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _invalid_filename(message: str) -> RoleApiError:
    return RoleApiError(
        "INVALID_NOTE_FILENAME",
        message,
        http_status=400,
        details={"field": "filename"},
        hint="文件名须为 1~80 字词干 + .md 的单层文件名，不能含路径分隔符、.. 或控制字符。",
    )


def _invalid_content(message: str) -> RoleApiError:
    return RoleApiError(
        "INVALID_NOTE_CONTENT",
        message,
        http_status=400,
        details={"field": "content"},
        hint=f"内容须为非空字符串，且 ≤{MAX_NOTE_CONTENT_CHARS} 字符、≤{MAX_NOTE_CONTENT_BYTES} UTF-8 字节。",
    )


def validate_note_filename(filename: Any) -> str:
    """校验管理端笔记文件名（契约 §5），通过返回原字符串。"""

    if not isinstance(filename, str):
        raise _invalid_filename("filename 必须是字符串")
    if not (MIN_FILENAME_CHARS <= len(filename) <= MAX_FILENAME_CHARS):
        raise _invalid_filename(
            f"filename 长度须在 {MIN_FILENAME_CHARS}~{MAX_FILENAME_CHARS} 字符之间"
        )
    if not filename.lower().endswith(".md"):
        raise _invalid_filename("filename 必须以 .md 结尾（大小写不敏感）")
    stem = filename[:-3]
    if not (1 <= len(stem) <= MAX_STEM_CHARS):
        raise _invalid_filename(f"文件名词干长度须在 1~{MAX_STEM_CHARS} 字符之间")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise _invalid_filename("filename 不得包含路径分隔符或 ..")
    if _CONTROL_RE.search(filename) or any(ord(ch) < 32 for ch in filename):
        raise _invalid_filename("filename 不得包含控制字符")
    if filename != filename.strip() or filename[0].isspace() or filename[0] == ".":
        raise _invalid_filename("filename 不得以空白或 . 开头/结尾")
    if filename[-1].isspace() or filename[-1] == ".":
        raise _invalid_filename("filename 不得以空白或 . 开头/结尾")
    if Path(filename).name != filename:
        raise _invalid_filename("filename 必须是单层文件名（不得含目录部分）")
    return filename


def validate_note_content(content: Any) -> str:
    """校验笔记内容（契约 §5）：非空、字符与 UTF-8 字节双上限。"""

    if not isinstance(content, str):
        raise _invalid_content("content 必须是字符串")
    if not content.strip():
        raise _invalid_content("content 不得为空")
    if len(content) > MAX_NOTE_CONTENT_CHARS:
        raise _invalid_content(
            f"content 超过最大长度 {MAX_NOTE_CONTENT_CHARS} 字符"
        )
    if len(content.encode("utf-8")) > MAX_NOTE_CONTENT_BYTES:
        raise _invalid_content(
            f"content 超过最大 UTF-8 字节数 {MAX_NOTE_CONTENT_BYTES}"
        )
    return content


def resolve_note_target(notes_dir: Path, filename: str) -> Path:
    """解析目标路径并确认其父目录就是 notes_dir（防穿越纵深校验）。"""

    base = Path(notes_dir).resolve()
    target = (base / filename).resolve()
    if target.parent != base:
        raise _invalid_filename("filename 解析后的路径不在笔记目录内")
    return target


def write_note_atomically(
    notes_dir: Path,
    filename: str,
    content: str,
    *,
    overwrite: bool,
) -> tuple[str, int, Path]:
    """原子写笔记文件；返回 (action, 字节数, 目标路径)。

    已存在且 ``overwrite`` 为 False → 409 ``NOTE_EXISTS``。写入走同目录
    临时文件 + ``os.replace``，``finally`` 清理未被替换的临时文件；
    目录本身不存在时先创建（部署时 notes_dir 通常已存在）。
    """

    notes_dir = Path(notes_dir)
    target: Path = notes_dir / filename
    # 调用方已做 resolve 父目录校验；这里再对真实目标做存在性判定。
    existed = target.exists()
    if existed and not overwrite:
        raise RoleApiError(
            "NOTE_EXISTS",
            f"笔记已存在：{filename}",
            http_status=409,
            details={"filename": filename},
            hint="如需覆盖已有笔记，请显式传 overwrite=true。",
        )
    notes_dir.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(notes_dir),
            prefix=".llm-compass-note-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass  # 部分文件系统不支持 fsync：原子替换仍靠 os.replace 保证
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return ("overwritten" if existed else "created"), len(data), target


def _extract_title(first_text: str, source: str) -> str:
    for line in first_text.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            if title:
                return title
            break
    return Path(source).stem


def group_knowledge_sources(
    split_docs: Sequence[Any],
    *,
    notes_fingerprint: str = "",
) -> dict[str, Any]:
    """按 ``metadata["source"]`` 分组内存 chunks（契约 §4）。

    按 source 字典序升序；``chunk_count`` 为片段总数；``title`` 取首个
    chunk 中第一行 ``# `` 标题（没有则文件名词干）；``preview`` 为首个
    chunk 压缩空白后的前 160 字符。
    """

    grouped: dict[str, list[Any]] = {}
    order_texts: dict[str, str] = {}
    for doc in split_docs or ():
        metadata = getattr(doc, "metadata", None) or {}
        source = str(metadata.get("source", "") or "")
        if not source:
            continue
        grouped.setdefault(source, []).append(doc)
        if source not in order_texts:
            order_texts[source] = str(getattr(doc, "page_content", "") or "")

    sources: list[dict[str, Any]] = []
    total = 0
    for source in sorted(grouped):
        docs = grouped[source]
        total += len(docs)
        first_text = order_texts[source]
        preview = re.sub(r"\s+", " ", first_text).strip()[:MAX_KNOWLEDGE_PREVIEW_CHARS]
        sources.append(
            {
                "source": source,
                "title": _extract_title(first_text, source),
                "chunk_count": len(docs),
                "preview": preview,
            }
        )
    return {
        "chunk_count": total,
        "notes_fingerprint": str(notes_fingerprint or ""),
        "sources": sources,
    }


def flatten_refresh(info: Any, duration_ms: float) -> dict[str, Any]:
    """把 ``IndexInfo`` 扁平化为契约的 refresh 对象（平铺 + duration_ms）。"""

    as_dict = getattr(info, "as_dict", None)
    payload: dict[str, Any] = dict(as_dict()) if callable(as_dict) else dict(info or {})
    payload["duration_ms"] = round(float(duration_ms), 3)
    return payload


def run_refresh_flat(refresh_fn: Callable[[], Any]) -> dict[str, Any]:
    """同步执行 ``refresh_index`` 并返回扁平结果（供无 http 层场景复用）。"""

    started = time.perf_counter()
    info = refresh_fn()
    return flatten_refresh(info, (time.perf_counter() - started) * 1000.0)


def safe_notes_fingerprint(notes_dir: Path) -> str:
    """计算磁盘笔记指纹；目录不存在时返回空串不抛错（契约 §5）。"""

    from .indexing import notes_fingerprint

    target = Path(notes_dir)
    if not target.exists() or not target.is_dir():
        return ""
    try:
        return str(notes_fingerprint(target) or "")
    except Exception:  # noqa: BLE001 - 管理总览页降级为空串，绝不 500
        return ""


__all__ = [
    "MAX_KNOWLEDGE_PREVIEW_CHARS",
    "MAX_NOTE_CONTENT_BYTES",
    "MAX_NOTE_CONTENT_CHARS",
    "flatten_refresh",
    "group_knowledge_sources",
    "resolve_note_target",
    "run_refresh_flat",
    "safe_notes_fingerprint",
    "validate_note_content",
    "validate_note_filename",
    "write_note_atomically",
]
