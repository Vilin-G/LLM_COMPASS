"""第六阶段增量索引演示（离线、临时目录，不触碰正式 notes）。

复制 notes/ 到临时目录，以计数包装的离线确定性嵌入构建服务，依次演示：
首次构建、无变化刷新（0 嵌入）、修改一个文件（仅嵌入变化 chunk）、
删除一个文件（仅删除孤儿 chunk，0 嵌入）。输出机器可读 JSON 到
``eval/results/phase6_incremental_demo.json`` 并打印摘要。

注意：130 chunks 是当前小语料规模，数字只记录本机小语料实测对比，
不外推为大规模性能结论。检索层使用离线 hash 嵌入（非语义模型）。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.offline import DeterministicHashEmbeddings  # noqa: E402
from tests.helpers import FakeLLM, open_service, write_notes  # noqa: E402
from tests.helpers import make_test_settings  # noqa: E402


class CountingEmbeddings:
    def __init__(self) -> None:
        self.inner = DeterministicHashEmbeddings()
        self.document_texts = 0

    def embed_documents(self, texts):
        self.document_texts += len(texts)
        return self.inner.embed_documents(texts)

    def embed_query(self, text):
        return self.inner.embed_query(text)


def main() -> int:
    steps: list[dict] = []
    # Windows 下 Chroma 可能短暂持有文件锁，临时目录清理用容错模式，
    # 不让操作系统回收失败掩盖演示结果（残留仅在系统临时目录）。
    with tempfile.TemporaryDirectory(
        prefix="llm-compass-phase6-demo-", ignore_cleanup_errors=True
    ) as tmp:
        tmp_path = Path(tmp)
        notes_dir = tmp_path / "notes"
        notes_dir.mkdir(parents=True)
        for source in sorted((ROOT / "notes").glob("*.md")):
            shutil.copy2(source, notes_dir / source.name)
        settings = make_test_settings(
            tmp_path, notes_dir=notes_dir, chroma_dir=tmp_path / "chroma"
        )
        counting = CountingEmbeddings()
        with open_service(settings, llm=FakeLLM(), embeddings=counting) as service:
            before = counting.document_texts
            steps.append({
                "step": "initial_build",
                "chunk_count": service.index_info.chunk_count,
                "embedded_documents": before,
                "rebuilt": service.index_info.rebuilt,
                "rebuild_reason": service.index_info.rebuild_reason,
            })

            info = service.refresh_index()
            steps.append({
                "step": "no_change_refresh",
                "embedded_documents_delta": counting.document_texts - before,
                "incremental": info.incremental,
                "chunks_added": info.chunks_added,
                "chunks_deleted": info.chunks_deleted,
                "chunk_count": info.chunk_count,
            })
            before = counting.document_texts

            target = notes_dir / "LangGraph补充.md"
            target.write_text(
                target.read_text(encoding="utf-8")
                + "\n\n第六阶段演示追加段落：增量索引只应处理本文件变化的 chunk。\n",
                encoding="utf-8",
            )
            info = service.refresh_index()
            steps.append({
                "step": "modify_one_file",
                "modified_file": target.name,
                "embedded_documents_delta": counting.document_texts - before,
                "incremental": info.incremental,
                "chunks_added": info.chunks_added,
                "chunks_deleted": info.chunks_deleted,
                "chunks_unchanged": info.chunks_unchanged,
                "chunk_count": info.chunk_count,
            })
            before = counting.document_texts

            removed = notes_dir / "RAG评估.md"
            removed.unlink()
            info = service.refresh_index()
            steps.append({
                "step": "delete_one_file",
                "deleted_file": removed.name,
                "embedded_documents_delta": counting.document_texts - before,
                "incremental": info.incremental,
                "chunks_added": info.chunks_added,
                "chunks_deleted": info.chunks_deleted,
                "chunks_unchanged": info.chunks_unchanged,
                "chunk_count": info.chunk_count,
            })

    payload = {
        "schema_version": "llm-compass-phase6-incremental-demo-v1",
        "embedding_backend": "offline (DeterministicHashEmbeddings, 非语义模型)",
        "notes_source": "复制自仓库 notes/ 到临时目录（正式 notes 未改动）",
        "steps": steps,
        "total_embedded_documents": counting.document_texts,
        "note": "本机小语料（初始 130 chunks 量级）实测对比，不外推大规模性能。",
    }
    out = ROOT / "eval" / "results" / "phase6_incremental_demo.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
