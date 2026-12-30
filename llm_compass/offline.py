"""离线、确定性的特征哈希嵌入。

它不是语义模型，只用于：
- pytest 中可控、无需网络/密钥的检索与索引测试；
- 离线可复现的检索对照评测（与真实 provider 结果严格区分）。

特征 = jieba 词 + 字符二元组，经 blake2b 稳定哈希到固定维度并做 L2 归一化。
同一文本在不同进程、不同机器上输出一致。
"""

from __future__ import annotations

import hashlib
import re
from typing import Iterable

import jieba
from langchain_core.embeddings import Embeddings

_WORD_RE = re.compile(r"[0-9A-Za-z_\u4e00-\u9fff]+")


class DeterministicHashEmbeddings(Embeddings):
    def __init__(self, dimension: int = 256, model_id: str = "hash-embed-v1") -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self.dimension = int(dimension)
        self.model_id = model_id

    def _features(self, text: str) -> list[tuple[str, float]]:
        lowered = (text or "").lower()
        words = [token for token in jieba.lcut(lowered) if _WORD_RE.search(token)]
        features: list[tuple[str, float]] = [(f"w:{word}", 1.0) for word in words]
        stream = "".join(words)
        if len(stream) >= 2:
            for index in range(len(stream) - 1):
                features.append((f"c2:{stream[index:index + 2]}", 0.25))
        if not features:
            features.append(("__empty__", 1.0))
        return features

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for feature, weight in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            number = int.from_bytes(digest, "big")
            bucket = number % self.dimension
            sign = 1.0 if (digest[0] & 1) == 0 else -1.0
            vector[bucket] += sign * weight
        norm = sum(value * value for value in vector) ** 0.5
        if norm == 0.0:
            return vector
        return [value / norm for value in vector]

    def embed_documents(self, texts: Iterable[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)
