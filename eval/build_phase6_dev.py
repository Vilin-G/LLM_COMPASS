"""构建第六阶段独立 dev 题集（``eval/questions_phase6_dev.json``）。

治理边界（与第五阶段一致、版本独立）：
- 独立 ``dataset_version=phase6-dev-v1``（18 题：answerable 7 / partial 5 /
  unanswerable 6）；不修改 legacy/dev/frozen 治理题集与 phase5-dev，
  不进入 frozen，不冒充人工验收；
- 全部条目标 ``split=dev``、``review_status=machine_reviewed``、
  ``review_scope=phase6_dev_worker_generated``：由 worker 基于 notes
  原文构造并通过自动校验（gold 唯一命中/单 chunk/absence_terms 不在
  语料/与既有题集 query 隔离/既有 governed 校验），不是 owner 人工审核；
- 每题带 ``necessary_facts`` 逐事实标注（沿用 phase5-dev 口径：恰好一个
  decisive 事实；partial 的 decisive 必须 supported；missing 无证据）。

与 phase5-dev 的关系：题面与考查事实刻意避开 phase5-dev 的 30 题
（如 b 参数、归一化与余弦关系、Hit@K 与 Recall@K 关系、RRF 的 k、
top_k 两阶段思路等均为本集新角度），隔离校验同时对治理题集与
phase5-dev 计算最大 query 相似度并要求 < 0.8。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.eval_schema import (  # noqa: E402
    normalize_query_text,
    query_similarity,
    validate_governed_questions,
)
from llm_compass.indexing import load_and_split  # noqa: E402
from llm_compass.config import Settings  # noqa: E402

NOTES_DIR = ROOT / "notes"
GOVERNED_PATH = ROOT / "eval" / "questions_governed.json"
PHASE5_PATH = ROOT / "eval" / "questions_phase5_dev.json"
OUT_PATH = ROOT / "eval" / "questions_phase6_dev.json"

DATASET_VERSION = "phase6-dev-v1"
REVIEW_BASIS = (
    "worker 基于 notes 原文构造并通过自动 schema/gold/chunk/隔离校验；"
    "非 owner 人工审核（owner 本轮尚未确认新题），不得冒充人工验收或进入 frozen"
)


def _fact(fid: str, text: str, *, critical: bool, decisive: bool,
          evidence: list[dict[str, str]] | None = None) -> dict[str, Any]:
    ev = evidence or []
    return {
        "id": fid,
        "fact": text,
        "is_critical": critical,
        "is_decisive": decisive,
        "support": "supported" if ev else "missing",
        "evidence": ev,
    }


def _ev(file: str, span: str) -> dict[str, str]:
    return {"file": file, "span": span}


def _item(qid: str, query: str, answerability: str, query_type: str,
          facts: list[dict[str, Any]], reference_answer: str, **extra: Any) -> dict[str, Any]:
    gold: list[dict[str, str]] = []
    for fact in facts:
        gold.extend(dict(entry) for entry in fact["evidence"])
    item: dict[str, Any] = {
        "id": qid,
        "query": query,
        "answerability": answerability,
        # governed schema 规则：partial/unanswerable 题的 query_type 必须
        # 与 answerability 一致（validate_governed_questions 强制）。
        "query_type": query_type if answerability == "answerable" else answerability,
        "gold": gold,
        "split": "dev",
        "review_status": "machine_reviewed",
        "review_scope": "phase6_dev_worker_generated",
        "review_basis": REVIEW_BASIS,
        "generated_by": "phase6-dev-builder (worker, machine_reviewed)",
        "expected_behavior": {
            "answerable": "answer",
            "partial": "partial_answer",
            "unanswerable": "refuse",
        }[answerability],
        "reference_answer": reference_answer,
        "necessary_facts": facts,
    }
    item.update(extra)
    return item


RETR = "检索算法.md"
CHROMA = "Chroma与向量库.md"
RAGEVAL = "RAG评估.md"

ITEMS: list[dict[str, Any]] = [
    # ---------------- answerable（7） ----------------
    _item(
        "s01", "BM25 的 b 参数取值范围是什么，默认值是多少，它控制什么？",
        "answerable", "keyword",
        [
            _fact("f1", "b 控制文档长短对得分的影响有多大", critical=True, decisive=False,
                  evidence=[_ev(RETR, "b 控制“文档长短对得分的影响有多大”")]),
            _fact("f2", "b 的取值范围是 0 到 1，默认值是 0.75", critical=True, decisive=True,
                  evidence=[_ev(RETR, "取值范围 0 到 1，默认值 0.75")]),
        ],
        "b 控制文档长短对得分的影响，取值范围 0 到 1，默认值 0.75。",
    ),
    _item(
        "s02", "向量都做了 L2 归一化后，用欧氏距离找最近和用余弦相似度找最大结果为什么一致？",
        "answerable", "paraphrase",
        [
            _fact("f1", "归一化后余弦相似度与欧氏距离是单调对应的", critical=True, decisive=False,
                  evidence=[_ev(CHROMA, "两个向量都做过 L2 归一化之后，余弦相似度和欧氏距离是单调对应的")]),
            _fact("f2", "找最近欧氏距离与找最大余弦相似度结果完全一致，只是换算关系", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "“找最近欧氏距离”和“找最大余弦相似度”结果完全一致")]),
        ],
        "归一化后两者单调对应（d² = 2 - 2cos），找最近欧氏与找最大余弦结果完全一致。",
    ),
    _item(
        "s03", "只有一个标准答案文档时，Hit@K 和 Recall@K 的数值为什么相同？",
        "answerable", "keyword",
        [
            _fact("f1", "Hit@K 回答有没有找到，Recall@K 回答找到的比例", critical=True, decisive=True,
                  evidence=[_ev(RAGEVAL, "Hit@K 回答“有没有找到”，Recall@K 回答“找到的比例”")]),
            _fact("f2", "只有一个标准答案时两者数值相同", critical=True, decisive=False,
                  evidence=[_ev(RAGEVAL, "只有一个标准答案时两者数值相同")]),
        ],
        "单标准答案时 Recall@K 退化为 0/1 与 Hit@K 相同；Hit@K 回答有没有找到，Recall@K 回答找到的比例。",
    ),
    _item(
        "s04", "RRF 中 k 从 0 调到 60 时，名次第一和第二的分数差距如何变化，对融合有什么影响？",
        "answerable", "paraphrase",
        [
            _fact("f1", "k=0 时第一名得 1 分、第二名得 0.5 分，差距悬殊，单一检索器第一名会压倒性主导", critical=True, decisive=False,
                  evidence=[_ev(RETR, "k = 0 时，第 1 名得 1 分，第 2 名得 0.5 分，差距很悬殊")]),
            _fact("f2", "k=60 时第一名得 1/61、第二名得 1/62，差距很小，融合更看重被多路共同认可", critical=True, decisive=True,
                  evidence=[_ev(RETR, "k = 60 时，第 1 名得 1/61，第 2 名得 1/62，差距很小")]),
        ],
        "k=0 差距悬殊、单一检索器主导；k=60 差距很小（1/61 对 1/62），融合更看重多路共同认可。",
    ),
    _item(
        "s05", "Chroma 的一条记录由哪四个部分组成？collection 相当于什么？",
        "answerable", "keyword",
        [
            _fact("f1", "collection 相当于一张表", critical=True, decisive=False,
                  evidence=[_ev(CHROMA, "collection 相当于一张表")]),
            _fact("f2", "每条记录由 id、document、embedding、metadata 四部分组成", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "每条记录由 id、document、embedding、metadata 四部分组成")]),
        ],
        "collection 相当于一张表；每条记录由 id、document、embedding、metadata 四部分组成。",
    ),
    _item(
        "s06", "为什么 BM25 要惩罚长文档？b=0.75 的折中含义是什么？",
        "answerable", "mixed",
        [
            _fact("f1", "5000 字文档命中一次关键词大概率不如 200 字文档命中一次精准", critical=True, decisive=True,
                  evidence=[_ev(RETR, "一篇 5000 字的文档命中一次关键词，大概率不如一篇 200 字文档命中一次来得精准")]),
            _fact("f2", "b=0.75 是折中：承认长文档更容易命中，但对它做惩罚", critical=True, decisive=False,
                  evidence=[_ev(RETR, "b = 0.75 是折中：承认长文档更容易命中，但对它做惩罚")]),
        ],
        "长文档命中一次不必然精准，故惩罚长文档；b=0.75 承认长文档更易命中但对其惩罚，居中折中。",
    ),
    _item(
        "s07", "正确内容排在第 4 位被直接丢掉，可能与哪个参数有关？召回阶段与最终喂给模型阶段的 top_k 思路有何不同？",
        "answerable", "mixed",
        [
            _fact("f1", "top_k 太小会让正确内容排在第 4 位被直接丢掉", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "top_k 太小：正确内容可能排在第 4 位，直接被丢掉")]),
            _fact("f2", "召回阶段 top_k 可以大（20 到 50）目的是别漏，最终喂模型阶段 top_k 应小（3 到 5）目的是别脏", critical=True, decisive=False,
                  evidence=[
                      _ev(CHROMA, "召回阶段的 top_k 可以大，比如 20 到 50，目的是“别漏”"),
                      _ev(CHROMA, "最终喂给模型的 top_k 应该小，比如 3 到 5，目的是“别脏”"),
                  ]),
        ],
        "与 top_k 太小有关；召回阶段 top_k 大（20~50）为别漏，最终喂模型 top_k 小（3~5）为别脏。",
    ),
    # ---------------- partial（5） ----------------
    _item(
        "s08", "b=0 时 BM25 完全不考虑什么因素？Elasticsearch 集群默认分片副本数是多少？",
        "partial", "keyword",
        [
            _fact("f1", "b=0 时完全不考虑文档长度", critical=True, decisive=True,
                  evidence=[_ev(RETR, "b = 0 时完全不考虑长度，长文档靠篇幅占便宜")]),
            _fact("f2", "Elasticsearch 集群默认分片副本数", critical=True, decisive=False),
        ],
        "b=0 时完全不考虑长度；Elasticsearch 集群默认分片副本数笔记未覆盖，无法确定。",
        answerability_basis=(
            "笔记只说明 b=0 时完全不考虑长度、长文档靠篇幅占便宜；全语料未出现 "
            "Elasticsearch 与分片副本数（builder 校验 absence_terms 不在语料中），后半无据，故整题 partial。"
        ),
        missing_aspects=["Elasticsearch 集群默认分片副本数（笔记未覆盖）"],
        absence_terms=["Elasticsearch", "分片副本"],
    ),
    _item(
        "s09", "rank_bm25 按空格切词直接处理中文会出什么问题？笔记推荐的建索引分词写法是什么？英文停用词覆盖率是多少？",
        "partial", "paraphrase",
        [
            _fact("f1", "中文没有空格，整句会被当成一个 token，导致检索完全失效", critical=True, decisive=True,
                  evidence=[_ev(RETR, "中文句子没有空格，整句会被当成一个 token，导致检索完全失效")]),
            _fact("f2", "正确做法是先分词再建索引，用 jieba.lcut 得到 corpus_tokens", critical=True, decisive=False,
                  evidence=[_ev(RETR, "corpus_tokens = [jieba.lcut(text) for text in corpus_texts]")]),
            _fact("f3", "英文停用词覆盖率", critical=False, decisive=False),
        ],
        "整句被当成一个 token 使检索完全失效；应先用 jieba.lcut 分词建索引。英文停用词覆盖率笔记未覆盖。",
        answerability_basis=(
            "笔记 3.4 节说明了空格切词对中文的失效后果与 jieba 分词建索引写法；"
            "全语料未出现停用词与覆盖率相关内容（builder 校验），第三问无据，故整题 partial。"
        ),
        missing_aspects=["英文停用词覆盖率（笔记未覆盖）"],
        absence_terms=["停用词", "覆盖率"],
    ),
    _item(
        "s10", "Chroma 本地版 HNSW 的 construction_ef 默认值是多少？作者本机实测建库耗时是多少秒？",
        "partial", "keyword",
        [
            _fact("f1", "construction_ef 是建索引时的候选队列长度，本地版默认值为 100", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "construction_ef | 建索引时的候选队列长度，越大索引质量越高、建库越慢 | 100")]),
            _fact("f2", "作者本机实测建库耗时是多少秒", critical=True, decisive=False),
        ],
        "construction_ef 默认 100（以本地 Chroma 版本为准）；本机实测建库耗时笔记未记录。",
        answerability_basis=(
            "笔记 HNSW 参数表给出 construction_ef 的本地默认值 100 并提醒以实际版本为准；"
            "全语料未出现实测与建库耗时数值（builder 校验），后半无据，故整题 partial。"
        ),
        missing_aspects=["作者本机实测建库耗时是多少秒（笔记未记录）"],
        absence_terms=["实测", "建库耗时"],
    ),
    _item(
        "s11", "Context Recall 与 Recall@K 的区别是什么？本项目评测中的 p95 延迟实测值是多少毫秒？",
        "partial", "mixed",
        [
            _fact("f1", "Context Recall 是语义层判断需 LLM 参与，Recall@K 是文档层计数、便宜且稳定", critical=True, decisive=True,
                  evidence=[_ev(RAGEVAL, "Context Recall 是语义层的判断，需要 LLM 参与；Recall@K 是文档层的计数")]),
            _fact("f2", "本项目评测 p95 延迟实测值是多少毫秒", critical=True, decisive=False),
        ],
        "Context Recall 为语义层判断（需 LLM），Recall@K 为文档层计数（便宜稳定）；p95 延迟实测值笔记未给出。",
        answerability_basis=(
            "笔记 4.4 节明确两者区别（语义层需 LLM 对文档层计数）；全语料未出现 p95 "
            "（builder 校验），具体毫秒数值无据，故整题 partial。"
        ),
        missing_aspects=["本项目评测 p95 延迟实测值是多少毫秒（笔记未给出）"],
        absence_terms=["p95"],
    ),
    _item(
        "s12", "换 embedding 模型后为什么旧向量库必须整体重建？作者实际对比测试过的候选模型有哪几个？",
        "partial", "paraphrase",
        [
            _fact("f1", "换 embedding 模型等于换了一个坐标系，旧库必须整体重建，不能增量补", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "换 embedding 模型等于换了一个坐标系，旧库必须整体重建，不能增量补")]),
            _fact("f2", "作者实际对比测试过的候选模型列表", critical=True, decisive=False),
        ],
        "换模型等于换坐标系，旧库必须整体重建不能增量补；作者对比测试过的候选模型列表笔记未给出。",
        answerability_basis=(
            "笔记 embedding 维度一节给出四条规则（含换坐标系须整体重建）；全语料未出现候选模型与"
            "对比测试（builder 校验），候选列表无据，故整题 partial。"
        ),
        missing_aspects=["作者实际对比测试过的候选模型列表（笔记未给出）"],
        absence_terms=["候选模型", "对比测试"],
    ),
    # ---------------- unanswerable（6） ----------------
    _item(
        "s13", "笔记作者 2024 年发表的论文发表在哪个期刊上？",
        "unanswerable", "keyword",
        [_fact("f1", "论文发表期刊名称", critical=True, decisive=True)],
        "笔记未覆盖，无法确定。",
        answerability_basis="全语料未出现期刊与发表相关内容（builder 校验 absence_terms 不在语料中），无据可答。",
        missing_aspects=["论文发表期刊名称（笔记未覆盖）"],
        absence_terms=["期刊", "发表"],
    ),
    _item(
        "s14", "本项目生产服务器部署在哪个云厂商的哪个区域？",
        "unanswerable", "keyword",
        [_fact("f1", "生产服务器云厂商与区域", critical=True, decisive=True)],
        "笔记未覆盖，无法确定。",
        answerability_basis="笔记为个人学习笔记，未记录生产部署的云厂商与服务器信息（builder 校验 absence_terms 不在语料中）。",
        missing_aspects=["生产服务器云厂商与区域（笔记未覆盖）"],
        absence_terms=["云厂商", "服务器"],
    ),
    _item(
        "s15", "Chroma 的作者是谁，其个人博客地址是什么？",
        "unanswerable", "keyword",
        [_fact("f1", "Chroma 作者姓名与博客地址", critical=True, decisive=True)],
        "笔记未覆盖，无法确定。",
        answerability_basis="笔记只介绍 Chroma 的概念与用法，未提作者与博客（builder 校验 absence_terms 不在语料中）。",
        missing_aspects=["Chroma 作者姓名与博客地址（笔记未覆盖）"],
        absence_terms=["博客", "作者是谁"],
    ),
    _item(
        "s16", "BM25 原始论文 1994 年版本中 b 参数的推荐值由哪位审稿人提出？",
        "unanswerable", "keyword",
        [_fact("f1", "提出 b 参数推荐值的审稿人姓名", critical=True, decisive=True)],
        "笔记未覆盖，无法确定。",
        answerability_basis="笔记给出 b 的取值范围与默认值，但未涉及原始论文的审稿人信息（builder 校验 absence_terms 不在语料中）。",
        missing_aspects=["提出 b 参数推荐值的审稿人姓名（笔记未覆盖）"],
        absence_terms=["审稿人"],
    ),
    _item(
        "s17", "qwen3.7-text-embedding 模型输出的向量维度具体是多少？",
        "unanswerable", "keyword",
        [_fact("f1", "该模型的向量维度数值", critical=True, decisive=True)],
        "笔记未覆盖，无法确定。",
        answerability_basis=(
            "笔记只列出常见维度（如 768/1024/1536/3072）并说明维度由模型固定，未给出该具体模型的维度；"
            "全语料未出现模型名（builder 校验 absence_terms 不在语料中）。"
        ),
        missing_aspects=["该模型的向量维度数值（笔记未给出）"],
        absence_terms=["qwen3.7-text-embedding"],
    ),
    _item(
        "s18", "RAGAS 最新版本新增了哪三个评估指标？",
        "unanswerable", "keyword",
        [_fact("f1", "RAGAS 最新版本新增指标列表", critical=True, decisive=True)],
        "笔记未覆盖，无法确定。",
        answerability_basis="笔记第六节只介绍 RAGAS 的四个既有指标，未提最新版本新增指标（builder 校验 absence_terms 不在语料中）。",
        missing_aspects=["RAGAS 最新版本新增指标列表（笔记未覆盖）"],
        absence_terms=["最新版本"],
    ),
]


def _check_facts(items: list[dict[str, Any]], chunks: list) -> list[str]:
    errors: list[str] = []
    notes = {p.name: p.read_text(encoding="utf-8") for p in sorted(NOTES_DIR.glob("*.md"))}
    corpus = "\n".join(notes.values())
    for item in items:
        facts = item.get("necessary_facts") or []
        if not facts:
            errors.append(f"{item['id']}: 缺少 necessary_facts")
            continue
        decisive = [f for f in facts if f.get("is_decisive")]
        if len(decisive) != 1:
            errors.append(f"{item['id']}: decisive 事实数应为 1，实际 {len(decisive)}")
        supported = [f for f in facts if f.get("support") == "supported"]
        missing = [f for f in facts if f.get("support") == "missing"]
        if item["answerability"] == "answerable" and missing:
            errors.append(f"{item['id']}: answerable 不应有 missing 事实")
        if item["answerability"] == "partial" and not missing:
            errors.append(f"{item['id']}: partial 必须有 missing 事实")
        if item["answerability"] == "partial" and decisive and decisive[0].get("support") != "supported":
            errors.append(f"{item['id']}: partial 的 decisive 事实必须 supported")
        if item["answerability"] == "unanswerable" and supported:
            errors.append(f"{item['id']}: unanswerable 不应有 supported 事实")
        gold_from_facts = [e for f in supported for e in f["evidence"]]
        if gold_from_facts != item["gold"]:
            errors.append(f"{item['id']}: item.gold 与 supported facts 证据不一致")
        for fact in facts:
            if fact.get("support") == "supported" and not fact.get("evidence"):
                errors.append(f"{item['id']}/{fact.get('id')}: supported 必须有 evidence")
            if fact.get("support") == "missing" and fact.get("evidence"):
                errors.append(f"{item['id']}/{fact.get('id')}: missing 不应有 evidence")
            for entry in fact.get("evidence", []):
                span = str(entry.get("span", ""))
                file = str(entry.get("file", ""))
                if file not in notes or span not in notes.get(file, ""):
                    errors.append(f"{item['id']}/{fact.get('id')}: span 不在 {file} 中")
                elif notes[file].count(span) != 1:
                    errors.append(f"{item['id']}/{fact.get('id')}: span 在 {file} 中出现 {notes[file].count(span)} 次")
                hits = sum(
                    1 for doc in chunks
                    if doc.metadata.get("source") == file and span in doc.page_content
                )
                if hits != 1:
                    errors.append(f"{item['id']}/{fact.get('id')}: span 单 chunk 命中应为 1，实际 {hits}")
        if item["answerability"] == "partial":
            aspects = " ".join(str(a) for a in item.get("missing_aspects", []))
            for fact in missing:
                if str(fact["fact"]) not in aspects:
                    errors.append(f"{item['id']}: missing_aspects 未覆盖事实 {fact.get('id')}")
        for term in item.get("absence_terms", []):
            if str(term) in corpus:
                errors.append(f"{item['id']}: absence_term {term!r} 实际出现在语料中")
    return errors


def _check_isolation(items: list[dict[str, Any]]) -> tuple[list[str], float, tuple[str, str]]:
    errors: list[str] = []
    others: list[dict[str, Any]] = []
    governed = json.loads(GOVERNED_PATH.read_text(encoding="utf-8"))["questions"]
    others.extend(governed)
    phase5 = json.loads(PHASE5_PATH.read_text(encoding="utf-8"))["questions"]
    others.extend(phase5)
    governed_ids = {str(q.get("id", "")) for q in governed}
    phase5_ids = {str(q.get("id", "")) for q in phase5}
    max_sim = 0.0
    max_pair: tuple[str, str] = ("", "")
    seen_queries: set[str] = set()
    for item in items:
        if str(item["id"]) in governed_ids or str(item["id"]) in phase5_ids:
            errors.append(f"{item['id']}: id 与既有题集冲突")
        normalized = normalize_query_text(str(item["query"]))
        if normalized in seen_queries:
            errors.append(f"{item['id']}: 与本集内其他题 query 重复")
        seen_queries.add(normalized)
        for other in others:
            sim = query_similarity(str(item["query"]), str(other.get("query", "")))
            if sim > max_sim:
                max_sim = sim
                max_pair = (str(item["id"]), str(other.get("id", "")))
            if sim >= 0.8:
                errors.append(f"{item['id']}: 与 {other.get('id')} 跨题集近重复 {sim:.3f}")
    return errors, max_sim, max_pair


def main() -> int:
    items = ITEMS
    errors: list[str] = []
    errors.extend(validate_governed_questions(items, NOTES_DIR))
    chunks = load_and_split(Settings.offline())
    errors.extend(_check_facts(items, chunks))
    isolation_errors, max_sim, max_pair = _check_isolation(items)
    errors.extend(isolation_errors)
    print(f"isolation: max_query_similarity={max_sim:.6f} pair={max_pair}")

    if errors:
        print("phase6 dev 校验失败：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": DATASET_VERSION,
        "description": (
            "第六阶段独立 dev（phase6-dev-v1，18 题）：worker 基于 notes 原文构造的"
            "机器审核题集（machine_reviewed，非人工验收）；与治理题集及 phase5-dev 隔离。"
            "分母：answerable 7 / partial 5 / unanswerable 6。"
        ),
        "freeze_policy": (
            "split=dev、review_status=machine_reviewed；仅用于第六阶段实现验证与真实评测；"
            "owner 本轮尚未确认新题，不得冒充人工验收、不得进入 frozen、不得反向改写构成调参依据。"
        ),
        "phase": "phase6_streaming_incremental_eval",
        "questions": items,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_PATH} ({len(items)} items)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
