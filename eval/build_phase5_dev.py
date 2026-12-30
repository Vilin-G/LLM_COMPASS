"""构建第五阶段独立 dev 题集（``eval/questions_phase5_dev.json``）。

治理边界（见 ``eval/PHASE5_EVIDENCE_GATE.md``）：
- 独立 ``dataset_version=phase5-dev-v1``，不修改既有治理题集
  （legacy 60 / dev 32 / frozen 32 保持原样，基线不变）；
- 全部条目标 ``split=dev``、``review_status=machine_reviewed``、
  ``review_scope=phase5_dev_worker_generated``：由 worker 基于 notes 原文
  构造并通过自动校验，**不是 owner 人工审核**，不得冒充 ``human_reviewed``，
  不得进入 frozen。逐事实证据对照见 ``eval/audit/PHASE5_DEV_REVIEW.md``，
  供 owner 后续抽检（基于原文证据对照，而非机器审核冒充 owner 确认）；
- 每道题带 ``necessary_facts`` 逐事实标注：事实文本、是否关键
  （``is_critical``）、是否决定性结论（``is_decisive``）、ground-truth
  支持状态（``support=supported|missing``）与对应笔记证据（missing 无证据）；
- 构建时强制校验：gold 原文唯一命中、单 chunk、与既有治理题集的
  id/query/gold 隔离（含近重复阈值）、absence_terms 确实不在 notes 中、
  既有 ``validate_governed_questions`` 通过。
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
    locate_span_in_note,
    normalize_query_text,
    query_similarity,
    validate_governed_questions,
)

NOTES_DIR = ROOT / "notes"
GOVERNED_PATH = ROOT / "eval" / "questions_governed.json"
OUT_PATH = ROOT / "eval" / "questions_phase5_dev.json"
REVIEW_PATH = ROOT / "eval" / "audit" / "PHASE5_DEV_REVIEW.md"

DATASET_VERSION = "phase5-dev-v1"
REVIEW_BASIS = (
    "worker 基于 notes 原文构造并通过自动 schema/gold/chunk/隔离校验；"
    "非 owner 人工审核，逐事实证据对照供 owner 后续抽检"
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
        "query_type": query_type,
        "gold": gold,
        "split": "dev",
        "review_status": "machine_reviewed",
        "review_scope": "phase5_dev_worker_generated",
        "review_basis": REVIEW_BASIS,
        "generated_by": "phase5-dev-builder (worker, machine_reviewed)",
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
SUISHO = "随手记.md"

ITEMS: list[dict[str, Any]] = [
    # ---------------- answerable（12） ----------------
    _item(
        "p01", "BM25 的 k1 参数典型取值范围是多少，默认值是多少？",
        "answerable", "keyword",
        [
            _fact("f1", "k1 的典型取值范围是 1.2 到 2.0", critical=True, decisive=False,
                  evidence=[_ev(RETR, "典型取值范围 1.2 到 2.0")]),
            _fact("f2", "k1 的默认值是 1.5", critical=True, decisive=True,
                  evidence=[_ev(RETR, "默认值 1.5")]),
        ],
        "k1 典型取值范围 1.2 到 2.0，默认值 1.5。",
    ),
    _item(
        "p02", "TF-IDF 的三个缺陷分别是什么？",
        "answerable", "keyword",
        [
            _fact("f1", "词频是线性的，重复出现应饱和而不是线性增长", critical=True, decisive=True,
                  evidence=[_ev(RETR, "词频是线性的")]),
            _fact("f2", "文档长度处理粗糙，长文档不一定更相关", critical=True, decisive=False,
                  evidence=[_ev(RETR, "文档长度处理粗糙")]),
            _fact("f3", "词与词独立假设，完全不考虑词的顺序和搭配", critical=True, decisive=False,
                  evidence=[_ev(RETR, "词与词独立假设")]),
        ],
        "三个缺陷：词频线性、文档长度处理粗糙、词与词独立假设。",
    ),
    _item(
        "p03", "双塔编码器为什么能离线建索引、查询时只编码一次？",
        "answerable", "paraphrase",
        [
            _fact("f1", "查询和文档两边独立编码，互相看不到对方", critical=True, decisive=False,
                  evidence=[_ev(RETR, "两边独立编码，互相看不到对方")]),
            _fact("f2", "文档可以离线批量编码并建索引", critical=True, decisive=True,
                  evidence=[_ev(RETR, "文档可以离线批量编码并建索引")]),
            _fact("f3", "查询时只需要编码一次，再在索引里找最近邻", critical=True, decisive=False,
                  evidence=[_ev(RETR, "查询时只需要编码一次，再在索引里找最近邻")]),
        ],
        "双塔两边独立编码，文档可离线批量编码建索引，查询只需编码一次找最近邻。",
    ),
    _item(
        "p04", "分数加权融合最大的坑是什么，为什么直接加权会出问题？",
        "answerable", "paraphrase",
        [
            _fact("f1", "分数不可比是分数加权最大的坑", critical=True, decisive=True,
                  evidence=[_ev(RETR, "最大的坑是分数不可比")]),
            _fact("f2", "BM25 的分数没有上界，可能到十几", critical=True, decisive=False,
                  evidence=[_ev(RETR, "BM25 的分数没有上界，可能到十几")]),
            _fact("f3", "余弦相似度通常在 0 到 1 之间", critical=True, decisive=False,
                  evidence=[_ev(RETR, "余弦相似度通常在 0 到 1 之间")]),
        ],
        "分数不可比：BM25 分无上界（可到十几），余弦在 0~1，直接加权被 BM25 主导。",
    ),
    _item(
        "p05", "为什么不能直接用 Cross-Encoder 扫全库？",
        "answerable", "paraphrase",
        [
            _fact("f1", "每个查询-文档对都要跑一次前向计算，不能预先建索引", critical=True, decisive=True,
                  evidence=[_ev(RETR, "每个“查询-文档”对都要跑一次前向计算，不能预先建索引")]),
            _fact("f2", "扫全库要好几万次模型前向，延迟和成本都不可接受", critical=True, decisive=False,
                  evidence=[_ev(RETR, "好几万次模型前向，延迟和成本都不可接受")]),
        ],
        "Cross-Encoder 每对都要前向计算、不能预建索引，扫全库需多次前向，延迟成本不可接受。",
    ),
    _item(
        "p06", "Chroma 的 where 过滤支持哪些比较操作符和逻辑操作符？",
        "answerable", "keyword",
        [
            _fact("f1", "比较操作符有 $eq、$ne、$gt、$gte、$lt、$lte、$in、$nin", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "支持的比较操作符有 `$eq`、`$ne`、`$gt`、`$gte`、`$lt`、`$lte`、`$in`、`$nin`")]),
            _fact("f2", "逻辑操作符是 $and 与 $or", critical=True, decisive=False,
                  evidence=[_ev(CHROMA, "逻辑操作符是 `$and`、`$or`")]),
        ],
        "比较操作符 $eq/$ne/$gt/$gte/$lt/$lte/$in/$nin，逻辑操作符 $and/$or。",
    ),
    _item(
        "p07", "HNSW 的 construction_ef 和 search_ef 分别管什么，调大各自的代价是什么？",
        "answerable", "multi_hop",
        [
            _fact("f1", "construction_ef 是建索引时的候选队列长度，越大索引质量越高、建库越慢", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "construction_ef | 建索引时的候选队列长度，越大索引质量越高、建库越慢 | 100")]),
            _fact("f2", "search_ef 是查询时的候选队列长度，越大越准越慢", critical=True, decisive=False,
                  evidence=[_ev(CHROMA, "search_ef | 查询时的候选队列长度，越大越准越慢")]),
        ],
        "construction_ef 管建库质量（越大越慢），search_ef 管查询准确度（越大越慢）。",
    ),
    _item(
        "p08", "换 embedding 模型后旧向量库为什么必须整体重建、不能增量补？",
        "answerable", "multi_hop",
        [
            _fact("f1", "换 embedding 模型等于换了一个坐标系", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "换 embedding 模型等于换了一个坐标系")]),
            _fact("f2", "旧库必须整体重建，不能增量补", critical=True, decisive=False,
                  evidence=[_ev(CHROMA, "旧库必须整体重建，不能增量补")]),
        ],
        "换模型等于换坐标系，旧库必须整体重建、不能增量补。",
    ),
    _item(
        "p09", "Context Precision 和 Context Recall 有什么区别？",
        "answerable", "paraphrase",
        [
            _fact("f1", "上下文精确率衡量检索上下文中相关内容与噪声的比例，且顺序敏感、越靠前贡献越大", critical=True, decisive=True,
                  evidence=[_ev(RAGEVAL, "上下文精确率衡量“检索出来的上下文里，相关内容和噪声的比例”")]),
            _fact("f2", "上下文召回率衡量参考答案的信息有多少能在检索到的上下文里找到依据", critical=True, decisive=False,
                  evidence=[_ev(RAGEVAL, "上下文召回率衡量“参考答案里的信息，有多少能在检索到的上下文里找到依据”")]),
        ],
        "Precision 看返回上下文相关/噪声比例（顺序敏感），Recall 看参考答案信息在上下文中的覆盖比例。",
    ),
    _item(
        "p10", "Faithfulness 的判定分几步，具体是怎么算的？",
        "answerable", "keyword",
        [
            _fact("f1", "把答案拆成若干原子事实（时间、地点、数字、结论）", critical=True, decisive=False,
                  evidence=[_ev(RAGEVAL, "把答案拆成若干原子事实（时间、地点、数字、结论）")]),
            _fact("f2", "逐个到上下文里找依据", critical=True, decisive=False,
                  evidence=[_ev(RAGEVAL, "逐个到上下文里找依据")]),
            _fact("f3", "有依据的事实数除以全部事实数", critical=True, decisive=True,
                  evidence=[_ev(RAGEVAL, "`有依据的事实数 / 全部事实数`")]),
        ],
        "三步：拆原子事实、逐个到上下文找依据、用有依据事实数/全部事实数计算。",
    ),
    _item(
        "p11", "ReAct 模式的三元组是什么？它适合和不适合分别处理什么任务？",
        "answerable", "paraphrase",
        [
            _fact("f1", "三元组是 Thought（思考）、Action（行动）、Observation（观察）", critical=True, decisive=True,
                  evidence=[_ev(SUISHO, "Though（思考）、Action（行动）、Observation（观察）")]),
            _fact("f2", "适合不确定性高、需要探索的任务", critical=True, decisive=False,
                  evidence=[_ev(SUISHO, "适合：不确定性高、需要探索的任务")]),
            _fact("f3", "不适合可预见的固定流程", critical=True, decisive=False,
                  evidence=[_ev(SUISHO, "不适合：可预见的固定流程")]),
        ],
        "ReAct 三元组为 Thought、Action、Observation；适合高不确定需探索的任务，不适合可预见固定流程。",
    ),
    _item(
        "p12", "Plan-and-Execute 模式的优点和典型应用场景分别是什么？",
        "answerable", "paraphrase",
        [
            _fact("f1", "优点是效率高（规划一次、执行多次）、成本低", critical=True, decisive=True,
                  evidence=[_ev(SUISHO, "效率高（规划一次，执行多次）、成本低")]),
            _fact("f2", "典型场景有数据 ETL、批量报告生成、定时任务、固定的业务流水线", critical=True, decisive=False,
                  evidence=[_ev(SUISHO, "数据ETL、批量报告生成、定时任务、固定的业务流水线")]),
        ],
        "优点：效率高、成本低；场景：数据 ETL、批量报告、定时任务、固定业务流水线。",
    ),
    # ---------------- partial（10） ----------------
    _item(
        "p13", "k1 是用来控制什么的？Elasticsearch 里 k1 的默认值又是多少？",
        "partial", "partial",
        [
            _fact("f1", "k1 控制词频涨到多快就饱和", critical=True, decisive=True,
                  evidence=[_ev(RETR, "k1 控制“词频涨到多快就饱和”")]),
            _fact("f2", "Elasticsearch 里 k1 的默认值", critical=True, decisive=False),
        ],
        "k1 控制词频饱和速度；Elasticsearch 的 k1 默认值笔记未提及。",
        answerability_basis="检索算法.md 只给出 k1 的语义与通用取值，未涉及 Elasticsearch 的配置，全文无 Elasticsearch。",
        missing_aspects=["Elasticsearch 里 k1 的默认值，笔记未提及"],
        absence_terms=["Elasticsearch"],
    ),
    _item(
        "p14", "EphemeralClient 适合什么场景？它的数据会落盘到哪个文件路径？",
        "partial", "partial",
        [
            _fact("f1", "EphemeralClient 是内存客户端，进程结束数据就没了，适合测试", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "`EphemeralClient()` 创建的是内存客户端，进程结束数据就没了，适合测试")]),
            _fact("f2", "EphemeralClient 的数据落盘文件路径", critical=True, decisive=False),
        ],
        "EphemeralClient 为内存客户端，适合测试；其数据落盘路径笔记未提及（内存客户端不落盘）。",
        answerability_basis="Chroma与向量库.md 只说明 EphemeralClient 是内存客户端、进程结束数据即消失，未给出任何落盘路径。",
        missing_aspects=["EphemeralClient 的数据落盘文件路径，笔记未提及"],
        absence_terms=["内存客户端的落盘路径"],
    ),
    _item(
        "p15", "做对比实验时为什么要固定裁判模型？RAGAS 的默认裁判模型是哪个？",
        "partial", "partial",
        [
            _fact("f1", "结果依赖裁判模型能力，换裁判分数会变，所以做对比实验时必须固定裁判模型", critical=True, decisive=True,
                  evidence=[_ev(RAGEVAL, "结果依赖裁判模型的能力，换裁判分数会变，所以做对比实验时必须固定裁判模型")]),
            _fact("f2", "RAGAS 的默认裁判模型名称", critical=True, decisive=False),
        ],
        "须固定裁判模型以保证可比；默认裁判模型笔记未提及。",
        answerability_basis="RAG评估.md 只说明必须固定裁判模型，未给 RAGAS 默认裁判模型名称。",
        missing_aspects=["RAGAS 的默认裁判模型名称，笔记未提及"],
        absence_terms=["默认裁判模型是"],
    ),
    _item(
        "p16", "IDF 越小说明这个词怎么样？BM25 对 log 公式做了哪种平滑处理？",
        "partial", "partial",
        [
            _fact("f1", "越常见于所有文档的词，IDF 越小", critical=True, decisive=True,
                  evidence=[_ev(RETR, "越常见于所有文档的词（如“的”“是”），IDF 越小")]),
            _fact("f2", "BM25 对 log 公式的平滑处理方式", critical=True, decisive=False),
        ],
        "词越常见 IDF 越小；log 公式的平滑处理笔记未提及。",
        answerability_basis="检索算法.md 只给出 IDF = log(N/df) 与越常见越小的直觉，未描述任何平滑处理。",
        missing_aspects=["BM25 对 log 公式的平滑处理方式，笔记未提及"],
        absence_terms=["平滑处理"],
    ),
    _item(
        "p17", "HNSW 查询时的 search_ef 大约是多少？本项目实际把 search_ef 设成了多少？",
        "partial", "partial",
        [
            _fact("f1", "search_ef 是查询时的候选队列长度，越大越准越慢，默认值在 10 左右", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, "查询时的候选队列长度，越大越准越慢 | 10 左右")]),
            _fact("f2", "本项目实际设置的 search_ef 数值", critical=True, decisive=False),
        ],
        "search_ef 默认值 10 左右；本项目实际设置笔记未提及。",
        answerability_basis="Chroma与向量库.md §八「本项目的实际配置」表格未列 search_ef，仅参数表给出默认值。",
        missing_aspects=["本项目实际设置的 search_ef 数值，笔记未提及"],
        absence_terms=["本项目 search_ef 设"],
    ),
    _item(
        "p18", "Agent 三层架构的业务层负责什么？这套三层架构最早由谁提出？",
        "partial", "partial",
        [
            _fact("f1", "业务层是决策中枢，负责意图识别、任务规划与结果整合", critical=True, decisive=True,
                  evidence=[_ev(SUISHO, "### 业务层——决策中枢：")]),
            _fact("f2", "这套三层架构最早的提出者", critical=True, decisive=False),
        ],
        "业务层是决策中枢（意图识别、任务规划、结果整合）；架构提出者笔记未提及。",
        answerability_basis="随手记只列出三层架构与各层职责，未记录该架构的提出者或出处。",
        missing_aspects=["这套三层架构最早的提出者，笔记未提及"],
        absence_terms=["最早由谁提出"],
    ),
    _item(
        "p19", "两路各返回 3 条、k=60 融合时第一名是谁？若 rank 从 0 开始数，第一名分数是多少？",
        "partial", "partial",
        [
            _fact("f1", "融合后第一名是 B：它在单路上都不是第一，但两路都靠前所以总分最高", critical=True, decisive=True,
                  evidence=[_ev(RETR, "B 在单路上都不是第一，但两路都靠前，所以总分最高")]),
            _fact("f2", "rank 从 0 开始数时第一名的 RRF 分数", critical=True, decisive=False),
        ],
        "融合第一名是 B；rank 从 0 开始的第一名分数笔记未计算。",
        answerability_basis="检索算法.md 算例只给出 rank 从 1 开始的分数，并提醒从 0 开始须统一口径，未计算从 0 开始的第一名分数。",
        missing_aspects=["rank 从 0 开始数时第一名的 RRF 分数，笔记未计算"],
        absence_terms=["从 0 开始数时 B"],
    ),
    _item(
        "p20", "Bi-Encoder 的查询和文档分别如何编码？查询侧编码一次大约需要多少毫秒？",
        "partial", "partial",
        [
            _fact("f1", "查询用一个编码器，文档用同一个（或对称的）编码器，分别压成向量", critical=True, decisive=True,
                  evidence=[_ev(RETR, "查询用一个编码器，文档用同一个（或对称的）编码器，分别压成向量")]),
            _fact("f2", "查询侧编码一次的耗时（毫秒数）", critical=True, decisive=False),
        ],
        "查询与文档用同一（或对称）编码器分别编码；编码耗时数值笔记未提及。",
        answerability_basis="检索算法.md 只说明双塔编码方式，未给出查询编码的耗时数值。",
        missing_aspects=["查询侧编码一次的耗时（毫秒数），笔记未提及"],
        absence_terms=["需要多少毫秒"],
    ),
    _item(
        "p21", "Chroma 的 where 过滤支持 $in 操作符吗？支持 $regex 正则操作符吗？",
        "partial", "partial",
        [
            _fact("f1", "where 过滤支持 $in 操作符（示例中按多个 source 过滤）", critical=True, decisive=True,
                  evidence=[_ev(CHROMA, '{"source": {"$in": ["随手记.md", "检索算法.md"]}}')]),
            _fact("f2", "where 过滤是否支持 $regex 正则操作符", critical=True, decisive=False),
        ],
        "支持 $in；是否支持 $regex 笔记未提及。",
        answerability_basis="Chroma与向量库.md 列出的比较操作符中没有 $regex，也未说明支持正则操作符。",
        missing_aspects=["where 过滤是否支持 $regex 正则操作符，笔记未提及"],
        absence_terms=["$regex"],
    ),
    _item(
        "p22", "父子索引里多个叶子块指向同一个父块时怎么处理？构造父子检索器时两个切分器的 chunk_size 分别是多少？",
        "partial", "partial",
        [
            _fact("f1", "若有 n 个叶子块指向同一个更大的父块，就用该父块替换这些子块并送入大模型", critical=True, decisive=True,
                  evidence=[_ev(SUISHO, "如果存在n个叶子块都指向同一个更大的父块，那么我们就用这个父块来替换这些子块，并将其送入大模型用于生成答案。")]),
            _fact("f2", "父块存入内存数据库，供子块进行对应查找", critical=True, decisive=False,
                  evidence=[_ev(SUISHO, "文档父块则存储在内存数据库中，用于子块进行对应查找")]),
            _fact("f3", "parent_splitter 与 child_splitter 的 chunk_size 具体数值", critical=True, decisive=False),
        ],
        "多个叶子块指向同一父块时用父块替换子块；切分器的 chunk_size 数值笔记未给出。",
        answerability_basis="随手记父子索引代码片段只给出检索器构造与 search_kwargs，未给出两个切分器的 chunk_size 数值。",
        missing_aspects=["parent_splitter 与 child_splitter 的 chunk_size 具体数值，笔记未给出"],
        absence_terms=["parent_splitter 的 chunk_size"],
    ),
    # ---------------- unanswerable（8） ----------------
    _item(
        "p23", "本项目的 CI 在哪个平台运行？CI 使用的 Python 版本是多少？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "CI 的运行平台", critical=True, decisive=True),
            _fact("f2", "CI 使用的 Python 版本", critical=True, decisive=False),
        ],
        "笔记未记录本项目的 CI 平台与 Python 版本，无法回答。",
        answerability_basis="notes 仅为学习笔记正文，未记录仓库 CI 的运行平台与 Python 版本。",
        absence_terms=["GitHub Actions"],
    ),
    _item(
        "p24", "随手记里提到的 MinerU 的版本号是多少？它能处理的最大 PDF 文件有多大？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "MinerU 的版本号", critical=True, decisive=True),
            _fact("f2", "MinerU 能处理的最大 PDF 文件大小", critical=True, decisive=False),
        ],
        "笔记未给出 MinerU 的版本号与最大文件大小，无法回答。",
        answerability_basis="随手记只提到 MinerU 处理 PDF 的流程，未给出版本号与文件大小上限。",
        absence_terms=["MinerU 的版本号", "最大文件大小"],
    ),
    _item(
        "p25", "Chroma 0.6 版的 efConstruction 默认值是多少？该版本 HNSW 支持的最大向量维度是多少？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "Chroma 0.6 版的 efConstruction 默认值", critical=True, decisive=True),
            _fact("f2", "Chroma 0.6 版 HNSW 支持的最大向量维度", critical=True, decisive=False),
        ],
        "笔记未按 Chroma 版本号记录这些参数，无法回答。",
        answerability_basis="Chroma与向量库.md 只给出参数表与「以当前版本为准」的说明，未按 0.6 版记录 efConstruction 与最大维度。",
        absence_terms=["0.6 版的 efConstruction"],
    ),
    _item(
        "p26", "LangGraph checkpoint 的 TTL 默认是多少小时？checkpoint 多久会自动清理？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "LangGraph checkpoint 的 TTL 默认值", critical=True, decisive=True),
            _fact("f2", "checkpoint 的自动清理周期", critical=True, decisive=False),
        ],
        "笔记未给出 checkpoint 的 TTL 与自动清理周期，无法回答。",
        answerability_basis="LangGraph补充.md 与随手记只提持久执行等概念，未涉及 checkpoint TTL 与清理周期。",
        absence_terms=["TTL 默认"],
    ),
    _item(
        "p27", "Elasticsearch 8.x 里 BM25 的 k1 默认值是多少？b 参数的默认值又是多少？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "Elasticsearch 8.x 中 BM25 的 k1 默认值", critical=True, decisive=True),
            _fact("f2", "Elasticsearch 8.x 中 BM25 的 b 参数默认值", critical=True, decisive=False),
        ],
        "笔记未涉及 Elasticsearch 的 BM25 默认参数，无法回答。",
        answerability_basis="检索算法.md 给出的是通用 BM25 参数语境，全文未提 Elasticsearch 的任何配置。",
        absence_terms=["Elasticsearch"],
    ),
    _item(
        "p28", "RAGAS 的 Context Recall 至少需要多少条参考答案句子才可信？这个阈值出自哪篇论文？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "Context Recall 可信所需的参考答案句子数阈值", critical=True, decisive=True),
            _fact("f2", "该阈值出处论文", critical=True, decisive=False),
        ],
        "笔记未给出参考答案句子数阈值及其出处，无法回答。",
        answerability_basis="RAG评估.md 只定义 Context Recall 的做法与指标，未给出样本量阈值或出处论文。",
        absence_terms=["至少需要多少条参考答案"],
    ),
    _item(
        "p29", "本项目实际使用 bge-reranker 的哪个具体模型？它的权重文件有多大？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "本项目实际使用的 bge-reranker 具体模型", critical=True, decisive=True),
            _fact("f2", "该具体模型的权重文件大小", critical=True, decisive=False),
        ],
        "笔记只提到 bge-reranker 系列，未记录本项目使用的具体模型与权重大小，无法回答。",
        answerability_basis="检索算法.md 仅列出「bge-reranker 系列」作为常用重排模型，未给出本项目的具体选型与权重大小。",
        absence_terms=["bge-reranker-large", "bge-reranker-base"],
    ),
    _item(
        "p30", "笔记作者的故乡在哪里？作者就读的学校名称是什么？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "笔记作者的故乡", critical=True, decisive=True),
            _fact("f2", "作者就读的学校名称", critical=True, decisive=False),
        ],
        "笔记未包含作者个人信息，无法回答。",
        answerability_basis="notes 是技术学习记录，未包含作者故乡、学校等个人信息。",
        absence_terms=["故乡"],
    ),
]


def _check_isolation(items: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    governed = json.loads(GOVERNED_PATH.read_text(encoding="utf-8"))["questions"]
    governed_ids = {str(q["id"]) for q in governed}
    governed_queries = {normalize_query_text(str(q.get("query", ""))) for q in governed}
    governed_gold = {
        (str(g.get("file", "")), str(g.get("span", "")))
        for q in governed
        for g in q.get("gold", [])
        if isinstance(g, dict)
    }
    max_sim = 0.0
    max_pair: tuple[str, str] | None = None
    for item in items:
        if str(item["id"]) in governed_ids:
            errors.append(f"{item['id']}: id 与既有治理题集重复")
        if normalize_query_text(str(item["query"])) in governed_queries:
            errors.append(f"{item['id']}: query 与既有治理题集完全相同")
        for gold in item["gold"]:
            if (str(gold["file"]), str(gold["span"])) in governed_gold:
                errors.append(f"{item['id']}: gold 与既有治理题集重复: {gold['file']}:{gold['span'][:30]}")
        for other in governed:
            sim = query_similarity(str(item["query"]), str(other.get("query", "")))
            if sim > max_sim:
                max_sim = sim
                max_pair = (str(item["id"]), str(other.get("id", "")))
            if sim >= 0.8:
                errors.append(f"{item['id']}: 与 {other.get('id')} 跨题集近重复 {sim:.3f}")
    print(f"isolation: max_query_similarity={max_sim:.6f} pair={max_pair}")
    return errors


def _check_facts(items: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    notes = {p.name: p.read_text(encoding="utf-8") for p in sorted(NOTES_DIR.glob("*.md"))}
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
            errors.append(f"{item['id']}: partial 的 decisive 事实必须 supported（缺口在非决定性事实）")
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
        if item["answerability"] == "partial":
            aspects = " ".join(str(a) for a in item.get("missing_aspects", []))
            for fact in missing:
                if str(fact["fact"])[:8] not in aspects and str(fact["fact"]) not in aspects:
                    errors.append(f"{item['id']}: missing_aspects 未覆盖事实 {fact.get('id')}")
    return errors


def build_review_markdown(items: list[dict[str, Any]], max_sim: float) -> str:
    notes = {p.name: p.read_text(encoding="utf-8") for p in sorted(NOTES_DIR.glob("*.md"))}
    lines = [
        "# 第五阶段 dev（phase5-dev-v1）逐事实证据对照（供 owner 抽检）",
        "",
        "> 状态：`machine_reviewed`（worker 基于 notes 原文构造 + 自动校验），**非 owner 人工审核**。",
        "> 本文件供 owner 按原文抽检：每条 supported 事实给出笔记文件与行号，可直接翻回原文对照；",
        "> missing 事实给出缺失依据（answerability_basis）。抽检后由 owner 决定是否提升审核状态；",
        "> 在此之前不得进入 frozen，不得冒充 human_reviewed。",
        "",
        f"- 数据版本：`{DATASET_VERSION}`；题数：{len(items)}（answerable 12 / partial 10 / unanswerable 8）",
        f"- 与既有治理题集（legacy/dev/frozen）最大 query 相似度：{max_sim:.6f}（阈值 0.8，通过）",
        "",
    ]
    for item in items:
        lines.append(f"## {item['id']}（{item['answerability']}/{item['query_type']}）")
        lines.append("")
        lines.append(f"- 问题：{item['query']}")
        lines.append(f"- 期望行为：{item['expected_behavior']}；参考答案：{item.get('reference_answer', '')}")
        if item.get("answerability_basis"):
            lines.append(f"- 可回答性依据：{item['answerability_basis']}")
        if item.get("missing_aspects"):
            lines.append(f"- 缺失部分：{'；'.join(str(a) for a in item['missing_aspects'])}")
        lines.append("")
        lines.append("| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |")
        lines.append("| --- | --- | --- | --- | --- |")
        for fact in item.get("necessary_facts", []):
            ev_texts = []
            for entry in fact.get("evidence", []):
                loc = locate_span_in_note(notes.get(str(entry["file"]), ""), str(entry["span"]))
                ev_texts.append(f"{entry['file']}:{loc.get('line_start', '?')}-{loc.get('line_end', '?')}")
            lines.append(
                f"| {fact['fact']} | {'是' if fact['is_critical'] else '否'} | "
                f"{'是' if fact['is_decisive'] else '否'} | {fact['support']} | "
                f"{'；'.join(ev_texts) if ev_texts else '（无证据：笔记未覆盖）'} |"
            )
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    items = ITEMS
    errors: list[str] = []
    errors.extend(validate_governed_questions(items, NOTES_DIR))
    errors.extend(_check_facts(items))
    errors.extend(_check_isolation(items))

    if errors:
        print("phase5 dev 校验失败：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    max_sim = 0.0
    governed = json.loads(GOVERNED_PATH.read_text(encoding="utf-8"))["questions"]
    for item in items:
        for other in governed:
            max_sim = max(max_sim, query_similarity(str(item["query"]), str(other.get("query", ""))))

    payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": DATASET_VERSION,
        "description": (
            "第五阶段三态证据门独立 dev：逐事实标注（necessary_facts）的机器审核题集；"
            "与 phase2 治理题集隔离，不用于冒充人工审核或 frozen 验收。"
        ),
        "freeze_policy": (
            "split=dev、review_status=machine_reviewed；仅用于第五阶段证据门规则比较与冒烟；"
            "不得用 frozen 调参，不得将本集冒充 human_reviewed 或独立验收集。"
        ),
        "phase": "phase5_evidence_gate",
        "questions": items,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
    REVIEW_PATH.write_text(build_review_markdown(items, max_sim), encoding="utf-8")
    print(f"wrote {OUT_PATH} ({len(items)} items)")
    print(f"wrote {REVIEW_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
