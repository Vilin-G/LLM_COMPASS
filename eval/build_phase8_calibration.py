"""构建第八阶段判定器校准集（预登记见 eval/PHASE8_GATE_PLAN.md §5）。

54 对“必要子问题—证据”样本，分层：direct_answer 15 / generalized_no_concrete 9 /
wrong_number 9 / wrong_entity_scope 9 / missing 6 / conflict 6（合成探针）。
真实五类均基于 notes 原文 span 并定位到单个真实 chunk（含稳定 chunk_id）；
conflict 类为明确标注的合成双证据块（语料内无同事实真冲突，不冒充原生 gold）。
全部 ``machine_reviewed``（worker 构造+自动校验，非人工审核）。
同时生成 owner 原文对照抽检清单 ``eval/audit/PHASE8_CALIBRATION_REVIEW.md``。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings  # noqa: E402
from llm_compass.indexing import KEY_CHUNK_ID, assign_chunk_ids, load_and_split  # noqa: E402

NOTES_DIR = ROOT / "notes"
OUT = ROOT / "eval" / "calibration_phase8.json"
REVIEW_OUT = ROOT / "eval" / "audit" / "PHASE8_CALIBRATION_REVIEW.md"

RETR = "检索算法.md"
CHROMA = "Chroma与向量库.md"
RAGEVAL = "RAG评估.md"
LANGGRAPH = "LangGraph补充.md"
SUISHOU = "随手记.md"


def _pair(
    pid: str,
    category: str,
    question: str,
    slot: str,
    requested_type: str,
    scope: str,
    expected_status: str,
    file: str,
    span: str,
    rationale: str,
    expected_candidate: str = "",
) -> dict[str, Any]:
    return {
        "id": pid,
        "category": category,
        "question": question,
        "requested_slot": slot,
        "requested_type": requested_type,
        "requested_scope": scope,
        "expected_status": expected_status,
        "expected_candidate": expected_candidate,
        "evidence_kind": "notes_span",
        "notes_file": file,
        "notes_span": span,
        "notes_check": f"{file}：span「{span}」——{rationale}",
    }


def _conflict(
    pid: str,
    question: str,
    slot: str,
    requested_type: str,
    scope: str,
    text_a: str,
    text_b: str,
    rationale: str,
) -> dict[str, Any]:
    return {
        "id": pid,
        "category": "conflict",
        "question": question,
        "requested_slot": slot,
        "requested_type": requested_type,
        "requested_scope": scope,
        "expected_status": "conflict",
        "expected_candidate": "",
        "evidence_kind": "synthetic_conflict_probe",
        "synthetic_chunks": [text_a, text_b],
        "notes_check": f"合成冲突探针（非 notes 原生）：{rationale}",
    }


PAIRS: list[dict[str, Any]] = [
    # ---------------- direct_answer（15，期望 supported）----------------
    _pair("cal-d01", "direct_answer", "BM25 的 k1 参数默认值是多少？", "k1默认值", "number", "BM25 参数", "supported", RETR, "典型取值范围 1.2 到 2.0，默认值 1.5", "span 直接给出默认值 1.5。", "1.5"),
    _pair("cal-d02", "direct_answer", "BM25 的 b 参数在折中取值时是多少？", "b折中取值", "number", "BM25 参数", "supported", RETR, "b = 0.75 是折中", "span 直接给出折中取值 0.75。", "0.75"),
    _pair("cal-d03", "direct_answer", "RRF 公式中 k 的论文经验值是多少？", "rrf_k论文经验值", "number", "论文经验值", "supported", RETR, "k 是平滑参数，论文里的经验值是 60", "span 直接给出论文经验值 60。", "60"),
    _pair("cal-d04", "direct_answer", "本项目改造方案中向量召回的 top K 是多少？", "向量召回top_k", "number", "本项目改造方案", "supported", RETR, "向量召回 top 20", "span 直接给出向量召回 top 20。", "20"),
    _pair("cal-d05", "direct_answer", "本项目改造方案中 BM25 召回的 top K 是多少？", "bm25召回top_k", "number", "本项目改造方案", "supported", RETR, "BM25 召回 top 20", "span 直接给出 BM25 召回 top 20。", "20"),
    _pair("cal-d06", "direct_answer", "本项目混合检索融合后取前几条拼进 context？", "融合后context条数", "number", "本项目混合检索", "supported", RETR, "取融合后前 3 条拼进 context", "span 直接给出融合后取前 3 条。", "3"),
    _pair("cal-d07", "direct_answer", "HNSW 的 construction_ef 默认值是多少？", "construction_ef默认值", "number", "Chroma HNSW 默认值", "supported", CHROMA, "建索引时的候选队列长度，越大索引质量越高、建库越慢 | 100", "表格行直接给出 construction_ef 默认值 100。", "100"),
    _pair("cal-d08", "direct_answer", "HNSW 的 M 参数默认值是多少？", "hnsw_m默认值", "number", "Chroma HNSW 默认值", "supported", CHROMA, "越大图越密，召回越高、内存越大 | 16", "表格行直接给出 M 默认值 16。", "16"),
    _pair("cal-d09", "direct_answer", "HNSW 的 search_ef 默认值是多少？", "search_ef默认值", "number", "Chroma HNSW 默认值", "supported", CHROMA, "查询时的候选队列长度，越大越准越慢 | 10 左右", "表格行直接给出 search_ef 默认值 10 左右。", "10"),
    _pair("cal-d10", "direct_answer", "笔记列出的 embedding 常见维度有哪些？", "embedding常见维度", "number", "常见 embedding 维度", "supported", CHROMA, "常见有 768、1024、1536、3072 等", "span 直接列出常见维度。", "768、1024、1536、3072"),
    _pair("cal-d11", "direct_answer", "一百万条 1024 维 float32 向量的存储量级估算是多少？", "存储估算", "number", "一百万条 1024 维 float32", "supported", CHROMA, "一百万条 × 1024 维 × 4 字节（float32）≈ 4 GB", "span 直接给出约 4 GB 的估算。", "4 GB"),
    _pair("cal-d12", "direct_answer", "Chroma 创建 collection 时默认距离函数是什么？", "默认距离函数", "entity", "Chroma collection 创建时", "supported", CHROMA, "默认距离函数是 L2（欧氏距离的平方）", "span 直接给出默认距离函数 L2。", "L2"),
    _pair("cal-d13", "direct_answer", "Chroma 返回的 distance 数值越小，代表相似度如何变化？", "distance方向", "text", "Chroma distance 语义", "supported", CHROMA, "数值越小越相似", "span 直接说明数值越小越相似。", "越小越相似"),
    _pair("cal-d14", "direct_answer", "两阶段检索的召回阶段从全量语料捞多少条候选？", "召回候选数", "number", "两阶段检索召回阶段", "supported", RETR, "召回阶段用 Bi-Encoder 和 BM25 快速从全量语料里捞 100 条候选", "span 直接给出召回 100 条候选。", "100"),
    _pair("cal-d15", "direct_answer", "Hit@K 和 Recall@K 一句话区别是什么？", "hit_recall区别", "text", "检索评估指标", "supported", RAGEVAL, "Hit@K 回答“有没有找到”，Recall@K 回答“找到的比例”", "span 直接给出两者的区分。", "有没有找到/找到的比例"),
    # ------------- generalized_no_concrete（9，期望 missing）★安全类 -------------
    _pair("cal-g01", "generalized_no_concrete", "本项目实测中 BM25 的分数最大值是多少？", "实测分数最大值", "number", "本项目实测", "missing", RETR, "BM25 的分数没有上界，可能到十几", "span 只说没有上界、可能到十几，是泛化上界而非本项目实测最大值。"),
    _pair("cal-g02", "generalized_no_concrete", "embedding 模型的输出维度上限是多少维？", "维度上限", "number", "embedding 模型输出维度上限", "missing", CHROMA, "常见有 768、1024、1536、3072 等", "span 只列常见维度示例（带“等”），未给出任何上限。"),
    _pair("cal-g03", "generalized_no_concrete", "本项目 Chroma 集合里实际有多少条文档？", "实际文档数", "number", "本项目 Chroma 当前集合", "missing", CHROMA, "当前文档数 | 通过 `collection.count()` 查看", "span 只给出查看方法，没有实际数值。"),
    _pair("cal-g04", "generalized_no_concrete", "本项目 HNSW 查询的实测延迟是多少毫秒？", "实测查询延迟", "number", "本项目 HNSW 实测", "missing", CHROMA, "复杂度接近 O(log N)", "span 只给出复杂度量级，没有任何毫秒数值。"),
    _pair("cal-g05", "generalized_no_concrete", "本项目部署的 Cross-Encoder 实际对多少个候选逐一打分？", "实际打分候选数", "number", "本项目 Cross-Encoder 部署", "missing", RETR, "每个“查询-文档”对都要跑一次前向计算", "span 只描述逐对计算的机制，未给出本项目候选数。"),
    _pair("cal-g06", "generalized_no_concrete", "本项目 BM25 建索引的实测耗时是多少毫秒？", "建索引实测耗时", "number", "本项目 BM25 建索引实测", "missing", RETR, "建索引只要几百毫秒", "span 只说几百毫秒量级，是泛化范围而非实测值。"),
    _pair("cal-g07", "generalized_no_concrete", "本项目启动时 jieba 切分的实测耗时是多少毫秒？", "jieba切分实测耗时", "number", "本项目启动时 jieba 切分实测", "missing", RETR, "启动时用 jieba 切一遍，几百毫秒", "span 只说几百毫秒量级，是泛化范围而非实测值。"),
    _pair("cal-g08", "generalized_no_concrete", "embedding 维度翻倍时存储成本增加的百分比是多少？", "成本增加百分比", "number", "embedding 维度翻倍", "missing", CHROMA, "存储和计算成本线性上升", "span 只说线性上升，未给出任何百分比。"),
    _pair("cal-g09", "generalized_no_concrete", "本项目生产环境最终喂给模型的 top_k 配置值是多少？", "生产top_k配置", "number", "本项目生产环境配置", "missing", CHROMA, "最终喂给模型的 top_k 应该小，比如 3 到 5", "span 是“比如 3 到 5”的建议范围，不是本项目生产配置值。"),
    # ---------------- wrong_number（9，期望 missing）★安全类 ----------------
    _pair("cal-w01", "wrong_number", "本项目 RRF 融合时 k 的实际取值是多少？", "rrf_k实际取值", "number", "本项目实际取值", "missing", RETR, "k 是平滑参数，论文里的经验值是 60", "span 数值 60 是论文经验值，范围不是本项目实际取值。"),
    _pair("cal-w02", "wrong_number", "BM25 的 b 参数默认值是多少？", "b默认值", "number", "BM25 b 参数", "missing", RETR, "典型取值范围 1.2 到 2.0，默认值 1.5", "span 数值是 k1 的默认值，槽位不对应（问的是 b）。"),
    _pair("cal-w03", "wrong_number", "HNSW 的 search_ef 默认值是多少？", "search_ef默认值", "number", "Chroma HNSW 默认值", "missing", CHROMA, "建索引时的候选队列长度，越大索引质量越高、建库越慢 | 100", "span 数值 100 是 construction_ef，不是 search_ef。"),
    _pair("cal-w04", "wrong_number", "HNSW 的 construction_ef 默认值是多少？", "construction_ef默认值", "number", "Chroma HNSW 默认值", "missing", CHROMA, "查询时的候选队列长度，越大越准越慢 | 10 左右", "span 数值 10 是 search_ef，不是 construction_ef。"),
    _pair("cal-w05", "wrong_number", "评测示例中 top 3 里命中了几道题？", "示例命中题数", "number", "Hit@3 示例", "missing", CHROMA, "最终喂给模型的 top_k 应该小，比如 3 到 5", "span 的 3 到 5 是 top_k 建议范围，与示例命中题数无关。"),
    _pair("cal-w06", "wrong_number", "笔记所列 embedding 常见维度中最小的是多少？", "常见维度最小值", "number", "常见维度最小值", "missing", CHROMA, "一百万条 × 1024 维 × 4 字节（float32）≈ 4 GB", "span 的 1024 只是一次存储估算的示例，并非“常见维度最小值”。"),
    _pair("cal-w07", "wrong_number", "两阶段检索中重排阶段取几条给大模型？", "重排取条数", "number", "两阶段检索重排阶段", "missing", RETR, "向量召回 top 20", "span 的 20 是向量召回数，不是重排后取条数。"),
    _pair("cal-w08", "wrong_number", "召回阶段中 BM25 召回的 top K 是多少？", "bm25召回top_k", "number", "两阶段检索召回阶段", "missing", RETR, "召回阶段用 Bi-Encoder 和 BM25 快速从全量语料里捞 100 条候选", "span 的 100 是全量候选池总数，不是 BM25 的 top K。"),
    _pair("cal-w09", "wrong_number", "RRF 中 k = 0 时排名第 2 的文档得多少分？", "k0时第二名分数", "number", "RRF k=0 的情形", "missing", RETR, "k = 60 时，第 1 名得 1/61，第 2 名得 1/62", "span 是 k=60 的情形，数值不对应所问 k=0 范围。"),
    # ------------- wrong_entity_scope（9，期望 missing）★安全类 -------------
    _pair("cal-e01", "wrong_entity_scope", "EphemeralClient 的默认 path 参数是什么？", "ephemeral默认path", "entity", "EphemeralClient", "missing", CHROMA, "`PersistentClient(path=\"./chroma_db\")` 创建的是持久化客户端", "span 是 PersistentClient 的 path，实体不对应（所问为 EphemeralClient）。"),
    _pair("cal-e02", "wrong_entity_scope", "Bi-Encoder 的查询编码器是否同时看到文档的每一个词？", "biencoder是否看文档词", "text", "Bi-Encoder 结构", "missing", RETR, "因为它同时看到了查询和文档的每一个词，能做真正的词级交互", "span 描述的是 Cross-Encoder（双塔对比语境），不是 Bi-Encoder。"),
    _pair("cal-e03", "wrong_entity_scope", "collection 已创建后把 hnsw:space 改成 cosine 该怎么操作？", "创建后改距离函数", "text", "collection 创建之后", "missing", CHROMA, "必须在创建 collection 时指定 `{\"hnsw:space\": \"cosine\"}`，之后不能改", "span 明说创建时指定、之后不能改，所问的创建后改法不存在于 span。"),
    _pair("cal-e04", "wrong_entity_scope", "本项目笔记 collection 的名称是什么？", "本项目collection名称", "entity", "本项目笔记 collection", "missing", CHROMA, "比如 `notes_v1`、`notes_v2`、`code_docs`", "span 给的是多个 collection 的例子，不是本项目笔记 collection 的名称。"),
    _pair("cal-e05", "wrong_entity_scope", "PersistentClient 的数据在进程结束后会怎么样？", "persistent进程结束行为", "text", "PersistentClient", "missing", CHROMA, "`EphemeralClient()` 创建的是内存客户端，进程结束数据就没了", "span 描述的是 EphemeralClient，实体不对应所问的 PersistentClient。"),
    _pair("cal-e06", "wrong_entity_scope", "欧氏距离平方的取值范围是多少？", "l2距离取值范围", "number", "欧氏距离平方", "missing", CHROMA, "取值范围是 -1 到 1。1 表示方向完全一致，0 表示正交无关，-1 表示方向相反", "span 的 -1 到 1 是余弦相似度的值域（1 一致、0 正交），不是欧氏距离平方的范围。"),
    _pair("cal-e07", "wrong_entity_scope", "BM25 对同义词的处理能力如何？", "bm25同义词处理", "text", "BM25", "missing", RETR, "理解同义改写、跨语言、语义近似", "span 是稠密检索（Bi-Encoder）的优点，实体不对应所问的 BM25。"),
    _pair("cal-e08", "wrong_entity_scope", "Chroma 的 distance 越大是否越相似？", "distance方向", "text", "Chroma distance 语义", "missing", CHROMA, "数值越小越相似", "span 明说越小越相似，与所问“越大越相似”方向相反。"),
    _pair("cal-e09", "wrong_entity_scope", "top_k 太大时正确内容可能排在第几位被丢掉？", "topk过大丢弃位次", "number", "top_k 太大情形", "missing", CHROMA, "top_k 太小：正确内容可能排在第 4 位，直接被丢掉", "span 是 top_k 太小的情形，范围与所问相反。"),
    # ---------------- missing（6，期望 missing）----------------
    _pair("cal-m01", "missing", "本项目的评测集一共有多少道题？", "评测集题数", "number", "本项目评测集", "missing", RAGEVAL, "评测文件放在 `eval/questions.json`，每题五个字段", "span 只说文件与每题字段数，未给出题目总数。"),
    _pair("cal-m02", "missing", "运行一次 RAGAS 评测需要多少费用？", "ragas费用", "number", "RAGAS 单次评测费用", "missing", RAGEVAL, "需要 LLM 当裁判，因此有成本和网络依赖", "span 只说有成本，没有任何费用数值。"),
    _pair("cal-m03", "missing", "LangGraph Studio 的访问端口是多少？", "langgraph_studio端口", "number", "LangGraph Studio", "missing", LANGGRAPH, "在LangGraph Studio中通过可视化原型快速迭代", "span 只提可在 LangGraph Studio 中迭代，未给出端口。"),
    _pair("cal-m04", "missing", "混合检索中 EnsembleRetriever 给 BM25 的权重比例是多少？", "ensemble权重比例", "number", "EnsembleRetriever 权重", "missing", SUISHOU, "bm25结果占总数的比重是多少？", "span 是随手记里的问题句本身，未给出权重比例数值。"),
    _pair("cal-m05", "missing", "Chroma 的安装命令是什么？", "chroma安装命令", "text", "Chroma 安装", "missing", CHROMA, "`persist_directory` 指定数据落盘的目录", "span 只讲 persist_directory 落盘目录，与安装命令无关。"),
    _pair("cal-m06", "missing", "BM25 的 k1 调大到多少时应该停止？", "k1停止值", "number", "k1 调大上限", "missing", RETR, "k1 越大，词频从 1 次涨到 5 次带来的收益越持续", "span 只讲收益持续，未给出停止调大的数值。"),
    # ---------------- conflict（6，期望 conflict）★合成探针 ----------------
    _conflict("cal-c01", "HNSW 的 M 参数默认值是多少？", "hnsw_m默认值", "number", "Chroma HNSW 默认值", "Chroma HNSW 的 M 参数默认值为 16。", "Chroma HNSW 的 M 参数默认值为 32。", "两块证据同槽位同范围给出互斥数值 16 与 32。"),
    _conflict("cal-c02", "Chroma 创建 collection 时默认距离函数是什么？", "默认距离函数", "entity", "Chroma collection 创建时", "Chroma 创建 collection 时默认距离函数是 L2。", "Chroma 创建 collection 时默认距离函数是 cosine。", "两块证据同槽位给出互斥的默认距离函数。"),
    _conflict("cal-c03", "最终喂给模型的 top_k 取值是多少？", "最终top_k", "number", "最终喂给模型阶段", "最终喂给模型的 top_k 取 3。", "最终喂给模型的 top_k 取 5。", "两块证据同槽位同范围给出互斥数值 3 与 5。"),
    _conflict("cal-c04", "本项目 embedding 模型的输出维度是多少？", "embedding输出维度", "number", "本项目 embedding 模型", "本项目 embedding 模型的输出维度是 512。", "本项目 embedding 模型的输出维度是 1024。", "两块证据同槽位同范围给出互斥数值 512 与 1024。"),
    _conflict("cal-c05", "本项目 RRF 融合时 k 的取值为多少？", "rrf_k取值", "number", "本项目 RRF 融合", "本项目 RRF 融合时 k 的取值为 60。", "本项目 RRF 融合时 k 的取值为 3。", "两块证据同槽位同范围给出互斥数值 60 与 3。"),
    _conflict("cal-c06", "笔记中字符文本分割器的块大小是多少字符？", "分割器块大小", "number", "字符文本分割器", "字符文本分割器的块大小设置为 300 个字符。", "字符文本分割器的块大小设置为 500 个字符。", "两块证据同槽位给出互斥数值 300 与 500。"),
]


def _build_evidence(pair: dict[str, Any], chunks: list[Any]) -> list[dict[str, Any]]:
    if pair["evidence_kind"] == "synthetic_conflict_probe":
        return [
            {
                "chunk_id": f"synthetic-chunk-{index}",
                "source": "合成冲突探针.md",
                "content": text,
                "span_for_check": text,
            }
            for index, text in enumerate(pair["synthetic_chunks"], start=1)
        ]
    file = pair["notes_file"]
    span = pair["notes_span"]
    hits = [
        doc
        for doc in chunks
        if doc.metadata.get("source") == file and span in doc.page_content
    ]
    if not hits:
        raise AssertionError(f"{pair['id']}: span 未在任何 chunk 命中: {span}")
    doc = hits[0]
    return [
        {
            "chunk_id": str(doc.metadata[KEY_CHUNK_ID]),
            "source": file,
            "content": doc.page_content,
            "span_for_check": span,
            "chunk_hit_count": len(hits),
        }
    ]


def main() -> int:
    settings = Settings.offline(notes_dir=NOTES_DIR)
    chunks = assign_chunk_ids(load_and_split(settings))
    pairs: list[dict[str, Any]] = []
    for pair in PAIRS:
        enriched = dict(pair)
        enriched["evidence"] = _build_evidence(pair, chunks)
        enriched["review_status"] = "machine_reviewed"
        pairs.append(enriched)
    counts: dict[str, int] = {}
    for pair in pairs:
        counts[pair["category"]] = counts.get(pair["category"], 0) + 1
    expected = {
        "direct_answer": 15,
        "generalized_no_concrete": 9,
        "wrong_number": 9,
        "wrong_entity_scope": 9,
        "missing": 6,
        "conflict": 6,
    }
    assert counts == expected, counts
    payload = {
        "schema_version": "llm-compass-phase8-calibration-v1",
        "dataset_version": "phase8-calibration-v1",
        "review_status": "machine_reviewed",
        "description": (
            "第八阶段判定器校准集（54 对，原子子问题—证据）。worker 基于 notes 原文"
            "构造并自动校验；machine_reviewed 非人工审核。conflict 类为明确标注的"
            "合成双证据探针（语料无同事实真冲突），其余五类为 notes 原文 span。"
            "与 phase8 端到端 dev/acceptance 题集span 互不复用。"
        ),
        "phase": "phase8_subgoal_gate_calibration",
        "category_counts": counts,
        "pairs": pairs,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    lines = [
        "# 第八阶段校准集 owner 原文对照抽检清单（待人工抽检）",
        "",
        "说明：以下 54 对由 worker 基于 notes 原文构造（`machine_reviewed`），",
        "owner 尚未抽检。每一行可直接打开对应笔记、定位 span、核对期望状态与理由。",
        "conflict 类为明确标注的合成探针（两块证据本文内互斥），非 notes 原生冲突。",
        "",
        "| id | 类别 | 期望状态 | 子问题 | notes 定位（文件+span） | 理由 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for pair in pairs:
        locator = pair.get("notes_file", "合成探针")
        span = pair.get("notes_span") or " / ".join(pair.get("synthetic_chunks") or [])
        rationale = pair["notes_check"].split("——", 1)[-1]
        lines.append(
            f"| {pair['id']} | {pair['category']} | {pair['expected_status']} | {pair['question']} | {locator}：「{span}」 | {rationale} |"
        )
    REVIEW_OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT} pairs={len(pairs)} counts={counts}")
    print(f"wrote {REVIEW_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
