"""下载并校验固定 revision 的语义模型到用户缓存（不写入工作树）。

用法：
    python eval/download_semantic_model.py
    python eval/download_semantic_model.py --cache-dir D:/hf-cache
    python eval/download_semantic_model.py --local-files-only  # 只验证缓存

模型：BAAI/bge-small-zh-v1.5 @ 7999e1d3359715c523056ef9478215996d62a620（MIT）。
失败会给出明确错误并返回非零退出码，不会回退到 hash 嵌入。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import (  # noqa: E402
    DEFAULT_SEMANTIC_MODEL_ID,
    DEFAULT_SEMANTIC_MODEL_REVISION,
)
from llm_compass.errors import CompassError  # noqa: E402
from llm_compass.semantic import (  # noqa: E402
    SEMANTIC_MODEL_WEIGHTS_FILE,
    SEMANTIC_MODEL_WEIGHTS_SHA256,
    SEMANTIC_MODEL_WEIGHTS_SIZE_BYTES,
    _default_snapshot_download,
)


def download(
    *,
    model_id: str = DEFAULT_SEMANTIC_MODEL_ID,
    revision: str = DEFAULT_SEMANTIC_MODEL_REVISION,
    cache_dir: str | None = None,
    local_files_only: bool = False,
) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "repo_id": model_id,
        "revision": revision,
        "local_files_only": local_files_only,
    }
    if cache_dir:
        kwargs["cache_dir"] = cache_dir
    try:
        snapshot = _default_snapshot_download(**kwargs)
    except CompassError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CompassError(
            "SEMANTIC_MODEL_DOWNLOAD_FAILED",
            f"无法获取语义模型 {model_id}@{revision}：{type(exc).__name__}",
            details={
                "model": model_id,
                "revision": revision,
                "cache_dir": cache_dir or "huggingface default cache",
                "local_files_only": local_files_only,
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            },
            hint="检查网络/Hugging Face 访问或缓存目录权限；不会回退 hash 嵌入。",
        ) from exc
    path = Path(snapshot)
    weights = path / SEMANTIC_MODEL_WEIGHTS_FILE
    if not weights.is_file() or not (path / "config.json").is_file():
        raise CompassError(
            "SEMANTIC_MODEL_LOAD_FAILED",
            f"模型快照不完整：{path}",
            details={
                "model": model_id,
                "revision": revision,
                "snapshot": str(path),
                "weights_exists": weights.is_file(),
                "config_exists": (path / "config.json").is_file(),
            },
            hint="删除不完整缓存后重新下载固定 revision。",
        )
    size = weights.stat().st_size
    if size != SEMANTIC_MODEL_WEIGHTS_SIZE_BYTES:
        raise CompassError(
            "SEMANTIC_MODEL_INCOMPATIBLE",
            f"模型权重大小 {size} 与固定规格 {SEMANTIC_MODEL_WEIGHTS_SIZE_BYTES} 不一致",
            details={
                "model": model_id,
                "revision": revision,
                "actual_size": size,
                "expected_size": SEMANTIC_MODEL_WEIGHTS_SIZE_BYTES,
            },
            hint="检查模型 revision 是否被篡改；不要使用不同版本权重。",
        )
    digest = hashlib.sha256(weights.read_bytes()).hexdigest()
    if digest != SEMANTIC_MODEL_WEIGHTS_SHA256:
        raise CompassError(
            "SEMANTIC_MODEL_INCOMPATIBLE",
            "模型权重 SHA-256 与固定规格不一致",
            details={
                "model": model_id,
                "revision": revision,
                "actual_sha256": digest,
                "expected_sha256": SEMANTIC_MODEL_WEIGHTS_SHA256,
            },
            hint="检查缓存是否被篡改；不要使用不同版本/来源权重。",
        )
    files = {
        file.name: file.stat().st_size
        for file in sorted(path.iterdir())
        if file.is_file()
    }
    return {
        "model_id": model_id,
        "revision": revision,
        "snapshot_path": str(path),
        "cache_dir": str(path.parent.parent),
        "weights_file": SEMANTIC_MODEL_WEIGHTS_FILE,
        "weights_size_bytes": size,
        "weights_sha256": digest,
        "snapshot_total_bytes": sum(files.values()),
        "files": files,
        "local_files_only": local_files_only,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载/校验固定语义嵌入模型")
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--local-files-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        info = download(
            cache_dir=args.cache_dir, local_files_only=args.local_files_only
        )
    except CompassError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"提示: {exc.hint}", file=sys.stderr)
        return exc.exit_code
    print(
        f"模型 {info['model_id']}@{info['revision']} 已就绪\n"
        f"缓存快照: {info['snapshot_path']}\n"
        f"权重: {info['weights_file']} ({info['weights_size_bytes']} bytes, "
        f"sha256={info['weights_sha256']})\n"
        f"快照总大小: {info['snapshot_total_bytes']} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
