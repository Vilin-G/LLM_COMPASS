"""构建第五阶段 Cross-Encoder 重排独立 dev 题集（``eval/questions_phase5_rerank_dev.json``）。

治理边界（见 ``eval/PHASE5_RERANK_REPORT.md`` 第 2 节）：
- 独立 ``dataset_version=phase5-rerank-dev-v1``，不修改既有治理题集
  （legacy 60 / dev 32 / frozen 32 的 sha 不变），也不修改 phase5 证据门 dev；
- 全部条目标 ``split=dev``、``review_status=machine_reviewed``、
  ``review_scope=phase5_rerank_dev_worker_generated``：由 worker 基于 notes 原文
  构造并通过自动校验，**不是 owner 人工审核**，不得冒充 ``human_reviewed``，
  不得进入 frozen。逐题证据对照见 ``eval/audit/PHASE5_RERANK_DEV_REVIEW.md``，
  供 owner 后续抽检；
- 为什么新建而不是复用 phase2 dev（d01-d32）：d01-d32 已用于第二阶段融合参数
  搜索与选型（关键词约束、lexical rerank 改善题号等结论均已观测），再用它在
  lexical 与 Cross-Encoder 之间做选择会复用已观测结果，存在方法污染；新 dev
  在本任务运行任何检索评测之前完成构建与预登记（见
  ``eval/experiments/phase5_rerank_search_space.json``），Cross-Encoder 配置只在
  预登记的有限候选内比较。phase2 dev 只作为次级复现集同口径报告，不参与选择；
- 构建时强制校验：gold 原文唯一命中、单 chunk、与既有治理题集及 phase5 dev
  的 id/query/gold 隔离（含近重复阈值与 gold span 子串重叠）、absence_terms
  确实不在 notes 中、既有 ``validate_governed_questions`` 通过。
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
PHASE5_DEV_PATH = ROOT / "eval" / "questions_phase5_dev.json"
OUT_PATH = ROOT / "eval" / "questions_phase5_rerank_dev.json"
REVIEW_PATH = ROOT / "eval" / "audit" / "PHASE5_RERANK_DEV_REVIEW.md"

DATASET_VERSION = "phase5-rerank-dev-v1"
REVIEW_BASIS = (
    "worker 基于 notes 原文构造并通过自动 schema/gold/chunk/隔离校验；"
    "非 owner 人工审核，逐题证据对照供 owner 后续抽检"
)


def _ev(file: str, span: str) -> dict[str, str]:
    return {"file": file, "span": span}


def _item(
    qid: str,
    query: str,
    answerability: str,
    query_type: str,
    gold: list[dict[str, str]],
    reference_answer: str,
    **extra: Any,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": qid,
        "query": query,
        "answerability": answerability,
        "query_type": query_type,
        "gold": gold,
        "split": "dev",
        "review_status": "machine_reviewed",
        "review_scope": "phase5_rerank_dev_worker_generated",
        "review_basis": REVIEW_BASIS,
        "generated_by": "phase5-rerank-dev-builder (worker, machine_reviewed)",
        "expected_behavior": {
            "answerable": "answer",
            "partial": "partial_answer",
            "unanswerable": "refuse",
        }[answerability],
        "reference_answer": reference_answer,
    }
    item.update(extra)
    return item


RETR = "检索算法.md"
CHROMA = "Chroma与向量库.md"
RAGEVAL = "RAG评估.md"
SUISHO = "随手记.md"
LANGGRAPH = "LangGraph补充.md"

ITEMS: list[dict[str, Any]] = [
    # ---------------- keyword（8，answerable） ----------------
    _item(
        "r01", "为什么笔记说 5000 字的文档命中一次关键词，大概率不如 200 字的文档命中一次来得精准？长文档为什么要被惩罚？",
        "answerable", "keyword",
        [_ev(RETR, "一篇 5000 字的文档命中一次关键词，大概率不如一篇 200 字文档命中一次来得精准")],
        "长文档靠篇幅更容易命中，命中一次的精准度低于短文档命中一次，因此 BM25 要惩罚长文档。",
    ),
    _item(
        "r02", "手工建一个空的 chroma_db 目录为什么不等于向量库已经建好？判断库有没有建好应该看什么？",
        "answerable", "keyword",
        [_ev(CHROMA, "判断“库有没有建好”要看 `collection.count()`，不要看文件夹是否存在")],
        "空目录不是有效的 collection（会认为没有数据、需要重建）；应看 collection.count()，不要看文件夹是否存在。",
    ),
    _item(
        "r03", "评测集只有 15 题时，为什么不要看小数点？多命中 1 道题相当于多少个百分点？",
        "answerable", "keyword",
        [_ev(RAGEVAL, "15 题里多命中 1 道就是 6.7 个百分点，波动很大")],
        "题量少时波动很大：15 题多命中 1 道就是 6.7 个百分点，结论要看命中数不要只看百分比。",
    ),
    _item(
        "r04", "笔记对 try 的自我理解是什么？它怎么保证程序整体不崩溃？",
        "answerable", "keyword",
        [_ev(SUISHO, "把可能错误（报错）的代码，部分封存，保证程序整体不会崩溃")],
        "try 是把可能报错的代码部分封存的试错形式，报错时跳到 except 补救，保证程序整体不崩溃。",
    ),
    _item(
        "r05", "中文 BM25 建索引和查询时的分词逻辑有什么硬性要求？不一致会怎样？",
        "answerable", "keyword",
        [_ev(RETR, "建索引和查询必须用同一套分词逻辑，否则词表对不上")],
        "建索引与查询必须用同一套分词逻辑，否则词表对不上（检索失效）。",
    ),
    _item(
        "r06", "HNSW 参数的默认值应该背死数字吗？不同 Chroma 版本的默认值以什么为准？",
        "answerable", "keyword",
        [_ev(CHROMA, "不同 Chroma 版本的默认值可能不同，以`collection.metadata` 里实际读到的值为准，不要背死数字")],
        "不要背死数字；不同版本默认值可能不同，以 collection.metadata 里实际读到的值为准。",
    ),
    _item(
        "r07", "空向量库、接口超时、限流这类工程问题在评测里会表现成什么特征？错误率如何变化？",
        "answerable", "keyword",
        [_ev(RAGEVAL, "这类问题在评测里表现为“整批全错”，特征是错误率突然变成 100%，很好区分")],
        "表现为整批全错，错误率突然变成 100%，与语义失败很好区分。",
    ),
    _item(
        "r08", "if 函数和 try 用法各自用在什么场景，笔记是怎样区分二者的？",
        "answerable", "keyword",
        [_ev(SUISHO, "if用在可以事先预判代码是否成立处，try则用于无法预测的时候")],
        "if 用在可以事先预判代码是否成立处，try 用于无法预测的时候。",
    ),
    # ---------------- paraphrase（8，answerable） ----------------
    _item(
        "r09", "换一种措辞询问同一件事时，双塔向量检索凭什么仍可能命中相关段落？笔记给了什么例子？",
        "answerable", "paraphrase",
        [_ev(RETR, "用户问“两种检索结果怎么合并”，即使文档里写的是“融合排序”，也能命中")],
        "双塔向量靠语义近似匹配：问句说“两种检索结果怎么合并”、文档写“融合排序”也能命中。",
    ),
    _item(
        "r10", "为了跑得快而接受近似查找，为什么偶尔会漏掉明明相关的内容？这是哪类索引的固有代价？",
        "answerable", "paraphrase",
        [_ev(CHROMA, "ANN 用少量精度换大量速度，理论上存在漏召的可能，这是所有向量库的固有代价")],
        "ANN 用少量精度换速度，理论上可能漏召，是所有向量库的固有代价。",
    ),
    _item(
        "r11", "同样只有一个相关块，为什么排在第一位时上下文精确率评价更高、排在第三位就差很多？",
        "answerable", "paraphrase",
        [_ev(RAGEVAL, "返回 3 个块，只有第 1 个相关，精确率不低；只有第 3 个相关，精确率就低很多。所以它同时惩罚“召回噪声”和“排序靠后”")],
        "上下文精确率顺序敏感，越靠前的相关块贡献越大；它同时惩罚召回噪声与排序靠后。",
    ),
    _item(
        "r12", "代码里 `[... for i, d in enumerate(docs)]` 这种写法为什么能简写循环生成新列表？",
        "answerable", "paraphrase",
        [_ev(SUISHO, "这是一个列表推导式，可以理解为“循环生成新列表”的简写")],
        "这是列表推导式，可理解为循环生成新列表的简写。",
    ),
    _item(
        "r13", "想看清一个长时间运行的智能体内部执行轨迹和状态变化，可以靠笔记生态部分提到的什么能力、看到哪几类信息？",
        "answerable", "paraphrase",
        [_ev(LANGGRAPH, "利用可视化工具深入了解复杂的智能体行为，这些工具可以追踪执行路径、捕获状态转换并提供详细的运行时指标")],
        "用可视化调试工具：可追踪执行路径、捕获状态转换、提供详细运行时指标。",
    ),
    _item(
        "r14", "为什么一个词在单篇文档里出现很多次仍可能不值得高分？`到处都是`的词为什么要降权？",
        "answerable", "paraphrase",
        [_ev(RETR, "一个词在本文档里反复出现，说明它重要；但它如果到处都是，就说明它没有区分度，要降权")],
        "反复出现说明重要，但如果到处都是说明没有区分度，要降权（IDF 低）。",
    ),
    _item(
        "r15", "比较两段文本的向量时，为什么只看夹角不看向量长短？长度本身有没有语义含义？",
        "answerable", "paraphrase",
        [_ev(CHROMA, "只看方向不看长度，是因为文本向量的绝对长度没有语义含义，方向才承载语义")],
        "文本向量绝对长度没有语义含义、方向承载语义，所以只看方向（夹角）不看长度。",
    ),
    _item(
        "r16", "刚起步的小项目为什么先别急着引入 RAGAS？先跑通哪种确定性指标收益更高？",
        "answerable", "paraphrase",
        [_ev(RAGEVAL, "小项目阶段不必急着引入 RAGAS，先把“检索命中率”这种确定性指标跑通，收益更高")],
        "小项目先把检索命中率这类确定性指标跑通收益更高，不必急于引入 RAGAS。",
    ),
    # ---------------- multi_hop（8，answerable，每题 2 个独立 gold） ----------------
    _item(
        "r17", "笔记说什么时候应该调大 BM25 的 k1？HNSW 的 M、construction_ef、search_ef 里哪个是构建期参数、哪个是查询期参数？",
        "answerable", "multi_hop",
        [
            _ev(RETR, "什么时候调大：长文档、关键词重复本身携带信息的场景，比如技术手册"),
            _ev(CHROMA, "构建期参数换质量，查询期参数换速度"),
        ],
        "k1 调大：长文档、关键词重复携带信息的场景（如技术手册）；构建期参数换质量（construction_ef），查询期参数换速度（search_ef）。",
    ),
    _item(
        "r18", "为什么 RAG 应用必须做评估？笔记列出的现实原因里，输出不确定性和知识库动态变化各是怎么说的？",
        "answerable", "multi_hop",
        [
            _ev(RAGEVAL, "大模型输出有不确定性，不测就不知道它的稳定边界在哪里"),
            _ev(RAGEVAL, "知识库是动态的，笔记一改，检索分布就变了，需要回归测试"),
        ],
        "输出有不确定性、不测不知道稳定边界；知识库动态变化使检索分布改变，需要回归测试。",
    ),
    _item(
        "r19", "HNSW 索引本身的两个代价是什么？内存占用和构建速度分别有什么特点？",
        "answerable", "multi_hop",
        [
            _ev(CHROMA, "内存占用高。图结构本身要占内存，数据量大时很可观"),
            _ev(CHROMA, "构建慢。插入越多，维护图的开销越大"),
        ],
        "图结构占内存、数据量大时很可观；插入越多维护图开销越大、构建慢。",
    ),
    _item(
        "r20", "标准两阶段检索里，召回阶段用哪两路各捞多少条候选？重排阶段用 Cross-Encoder 打分后取几条给大模型？",
        "answerable", "multi_hop",
        [
            _ev(RETR, "召回阶段用 Bi-Encoder 和 BM25 快速从全量语料里捞 100 条候选"),
            _ev(RETR, "重排阶段用 Cross-Encoder 对这 100 条逐一打分，取前 3 条给大模型"),
        ],
        "召回阶段 Bi-Encoder+BM25 捞 100 条；重排阶段 Cross-Encoder 逐一打分取前 3 条。",
    ),
    _item(
        "r21", "RAGAS 用 LLM 当裁判有什么代价？它还能给出哪种中间结果来帮助定位问题？",
        "answerable", "multi_hop",
        [
            _ev(RAGEVAL, "需要 LLM 当裁判，因此有成本和网络依赖"),
            _ev(RAGEVAL, "能给出每条样本的中间结果，方便定位失败原因，而不只是一个总分"),
        ],
        "需要 LLM 当裁判，有成本与网络依赖；能给出每条样本的中间结果定位失败原因。",
    ),
    _item(
        "r22", "Self-Ask 模式适合哪些场景？Thinking and Self-Reflection 模式的反思流程分哪三步？",
        "answerable", "multi_hop",
        [
            _ev(SUISHO, "适合场景：事实性问答、多跳推理、比较类问题"),
            _ev(SUISHO, "反思流程：执行、评价、修正"),
        ],
        "Self-Ask 适合事实性问答、多跳推理、比较类问题；反思流程：执行、评价、修正。",
    ),
    _item(
        "r23", "同一份 Chroma 里为什么要建多个 collection？笔记里 Cross-Encoder 重排常用哪两个模型系列？",
        "answerable", "multi_hop",
        [
            _ev(CHROMA, "同一份 Chroma 里可以有多个 collection，比如 `notes_v1`、`notes_v2`、`code_docs`，用来隔离不同来源或不同版本的数据"),
            _ev(RETR, "常用模型：`bge-reranker` 系列、`ms-marco-MiniLM` 系列"),
        ],
        "多 collection 隔离不同来源/版本数据；常用 bge-reranker 与 ms-marco-MiniLM 系列。",
    ),
    _item(
        "r24", "评测集最常见的错误里，照着系统输出写期望值会造成什么问题？只出简单题又会造成什么问题？",
        "answerable", "multi_hop",
        [
            _ev(RAGEVAL, "先跑系统再照着输出写期望值，变成抄答案，测不出问题"),
            _ev(RAGEVAL, "只出简单题，全部命中，看不出改进空间"),
        ],
        "照输出写期望值变成抄答案、测不出问题；只出简单题全部命中、看不出改进空间。",
    ),
    # ---------------- partial（4） ----------------
    _item(
        "r25", "排查 Chroma 检索结果时如果发现分数最大的反而最不相关，通常是什么原因？本项目当前 collection 实际用的是哪种 hnsw:space？",
        "partial", "partial",
        [_ev(CHROMA, "如果发现“分数最大的反而最不相关”，大概率是把 distance 当成了 similarity")],
        "大概率是把 distance 当成了 similarity（Chroma 返回 distance，越小越相似）；本项目当前 hnsw:space 的实际取值笔记未记录。",
        answerability_basis="Chroma与向量库.md 只提醒这一排查口径并说距离函数以当前 collection 配置为准，未记录本项目当前实际使用的 hnsw:space 取值。",
        missing_aspects=["本项目当前 hnsw:space 的实际取值，笔记未记录具体值"],
        absence_terms=["当前 hnsw:space 取值为 l2"],
    ),
    _item(
        "r26", "评测集起步规模建议多少题、keyword/semantic/both 怎样配比？这份配比在本项目正式评测集上验证出的命中率是多少？",
        "partial", "partial",
        [_ev(RAGEVAL, "起步规模 15 题即可跑出趋势，配比 7 / 5 / 3（keyword / semantic / both）")],
        "起步 15 题、配比 7/5/3；本项目正式评测集的实际命中率笔记未记录。",
        answerability_basis="RAG评估.md §7.4 只给出起步规模与配比建议，正文未记录本项目正式评测集跑出的命中率数字。",
        missing_aspects=["本项目正式评测集的命中率数字，笔记未记录"],
        absence_terms=["正式评测集命中率"],
    ),
    _item(
        "r27", "Thinking and Self-Reflection 模式适合哪些场景？中等复杂任务反思几轮？高价值任务的反思轮次上限定死为多少轮？",
        "partial", "partial",
        [
            _ev(SUISHO, "反思场景：代码生成数据分析、规划、文本生成"),
            _ev(SUISHO, "对于中等复杂任务（如写一段代码），反思一轮"),
        ],
        "反思适合代码生成、数据分析、规划、文本生成；中等复杂任务反思一轮；高价值任务的轮次上限笔记未定死。",
        answerability_basis="随手记 Thinking and Self-Reflection 节只说中等复杂任务反思一轮、高价值任务反思多轮，未给出高价值任务的轮次上限数值。",
        missing_aspects=["高价值任务反思轮次上限的数值，笔记未给出"],
        absence_terms=["反思轮次上限"],
    ),
    _item(
        "r28", "IVF 和 PQ 这两种 HNSW 之外的索引分别怎么做、精度与成本如何权衡？本项目实测的 IVF/PQ 召回命中率各是多少？",
        "partial", "partial",
        [_ev(CHROMA, "IVF 先聚类再只搜最近的几个簇，构建快、精度中等。PQ 把向量切段量化压缩，省内存、损失精度")],
        "IVF 先聚类再搜最近的簇（构建快、精度中等）；PQ 切段量化压缩（省内存、损失精度）；本项目实测命中率笔记未记录。",
        answerability_basis="Chroma与向量库.md §4.5 只做粗略对比，未记录本项目对 IVF/PQ 的任何实测命中率。",
        missing_aspects=["本项目 IVF/PQ 的实测召回命中率，笔记未记录"],
        absence_terms=["IVF 实测命中率"],
    ),
    # ---------------- unanswerable（4） ----------------
    _item(
        "r29", "本项目生产 API 的并发上限配置是多少？压测时 fake provider 在哪个端口运行？",
        "unanswerable", "unanswerable",
        [],
        "笔记未记录本项目的 API 并发上限与压测 fake provider 端口，无法回答。",
        answerability_basis="notes 是学习笔记正文，未记录本项目生产 API 并发配置与压测 fake provider 的运行端口。",
        absence_terms=["API_MAX_CONCURRENT_REQUESTS", "fake provider 端口"],
    ),
    _item(
        "r30", "bge-reranker-base 的 model.safetensors 权重文件 sha256 校验值是多少？",
        "unanswerable", "unanswerable",
        [],
        "笔记只提到 bge-reranker 系列，未记录具体模型的权重文件校验值，无法回答。",
        answerability_basis="检索算法.md 只列出 bge-reranker 系列名称，未记录任何具体模型的权重文件 sha256。",
        absence_terms=["ced967c4"],
    ),
    _item(
        "r31", "LangGraph 补充里说的生产就绪部署支持哪种容器编排平台？默认暴露的端口是多少？",
        "unanswerable", "unanswerable",
        [],
        "LangGraph 补充只说提供可扩展基础设施，未提容器编排平台与端口，无法回答。",
        answerability_basis="LangGraph补充.md 只列出部署的抽象优势，未提及任何容器编排平台名称或默认暴露端口。",
        absence_terms=["容器编排平台", "默认暴露端口"],
    ),
    _item(
        "r32", "作者本人的 RAGAS 评测是在哪个云厂商的裁判模型上跑的？单次评测花了多少钱？",
        "unanswerable", "unanswerable",
        [],
        "笔记未记录裁判模型的云厂商与评测金额成本，无法回答。",
        answerability_basis="RAG评估.md 只说明 RAGAS 需要 LLM 裁判，未记录作者实际使用的裁判模型厂商与评测花费金额。",
        absence_terms=["评测花了多少钱", "云厂商的裁判模型"],
    ),
]


def _load_existing() -> list[dict[str, Any]]:
    governed = json.loads(GOVERNED_PATH.read_text(encoding="utf-8"))["questions"]
    phase5 = json.loads(PHASE5_DEV_PATH.read_text(encoding="utf-8"))["questions"]
    return governed + phase5


def _check_isolation(items: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    existing = _load_existing()
    existing_ids = {str(q["id"]) for q in existing}
    existing_queries = {normalize_query_text(str(q.get("query", ""))) for q in existing}
    existing_gold = {
        (str(g.get("file", "")), str(g.get("span", "")))
        for q in existing
        for g in q.get("gold", [])
        if isinstance(g, dict)
    }
    used_spans_by_file: dict[str, list[str]] = {}
    for q in existing:
        for g in q.get("gold", []):
            if isinstance(g, dict):
                used_spans_by_file.setdefault(str(g["file"]), []).append(str(g["span"]))
    max_sim = 0.0
    max_pair: tuple[str, str] | None = None
    own_gold: set[tuple[str, str]] = set()
    for item in items:
        if str(item["id"]) in existing_ids:
            errors.append(f"{item['id']}: id 与既有题集重复")
        if normalize_query_text(str(item["query"])) in existing_queries:
            errors.append(f"{item['id']}: query 与既有题集完全相同")
        for gold in item["gold"]:
            key = (str(gold["file"]), str(gold["span"]))
            if key in existing_gold:
                errors.append(f"{item['id']}: gold 与既有题集重复: {key[0]}:{key[1][:30]}")
            if key in own_gold:
                errors.append(f"{item['id']}: gold 在本集内重复: {key[0]}:{key[1][:30]}")
            own_gold.add(key)
            for used in used_spans_by_file.get(key[0], []):
                if key[1] in used or used in key[1]:
                    errors.append(
                        f"{item['id']}: gold span 与既有 span 子串重叠（{key[0]}）: "
                        f"new={key[1][:40]!r} existing={used[:40]!r}"
                    )
        for other in existing:
            sim = query_similarity(str(item["query"]), str(other.get("query", "")))
            if sim > max_sim:
                max_sim = sim
                max_pair = (str(item["id"]), str(other.get("id", "")))
            if sim >= 0.8:
                errors.append(f"{item['id']}: 与 {other.get('id')} 跨题集近重复 {sim:.3f}")
    print(f"isolation: max_query_similarity={max_sim:.6f} pair={max_pair}")
    return errors


def build_review_markdown(items: list[dict[str, Any]], max_sim: float) -> str:
    notes = {p.name: p.read_text(encoding="utf-8") for p in sorted(NOTES_DIR.glob("*.md"))}
    lines = [
        "# 第五阶段 Cross-Encoder 重排 dev（phase5-rerank-dev-v1）逐题证据对照（供 owner 抽检）",
        "",
        "> 状态：`machine_reviewed`（worker 基于 notes 原文构造 + 自动校验），**非 owner 人工审核**。",
        "> 本文件供 owner 按原文抽检；在此之前不得进入 frozen，不得冒充 `human_reviewed`。",
        "> 本集与既有治理题集（legacy/dev/frozen）及 phase5 证据门 dev 隔离，不进入旧治理题集 sha。",
        "",
        f"- 数据版本：`{DATASET_VERSION}`；题数：{len(items)}（answerable 24 = keyword 8 / paraphrase 8 / multi_hop 8；partial 4；unanswerable 4）",
        f"- 与既有题集最大 query 相似度：{max_sim:.6f}（阈值 0.8）",
        "",
    ]
    for item in items:
        lines.append(f"## {item['id']}（{item['answerability']}/{item['query_type']}）")
        lines.append("")
        lines.append(f"- 问题：{item['query']}")
        lines.append(f"- 参考答案：{item.get('reference_answer', '')}")
        if item.get("answerability_basis"):
            lines.append(f"- 可回答性依据：{item['answerability_basis']}")
        if item.get("missing_aspects"):
            lines.append(f"- 缺失部分：{'；'.join(str(a) for a in item['missing_aspects'])}")
        lines.append("")
        lines.append("| 证据（文件:行号） | span 节选 |")
        lines.append("| --- | --- |")
        if item["gold"]:
            for entry in item["gold"]:
                loc = locate_span_in_note(notes.get(str(entry["file"]), ""), str(entry["span"]))
                lines.append(
                    f"| {entry['file']}:{loc.get('line_start', '?')}-{loc.get('line_end', '?')} | {entry['span'][:60]} |"
                )
        else:
            lines.append("| （无 gold：unanswerable） | — |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    items = ITEMS
    errors: list[str] = []
    errors.extend(validate_governed_questions(items, NOTES_DIR))
    errors.extend(_check_isolation(items))

    if errors:
        print("phase5 rerank dev 校验失败：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    max_sim = 0.0
    for item in items:
        for other in _load_existing():
            max_sim = max(
                max_sim, query_similarity(str(item["query"]), str(other.get("query", "")))
            )

    payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": DATASET_VERSION,
        "description": (
            "第五阶段 Cross-Encoder 重排独立 dev：机器审核的检索 dev 题集（32 题，"
            "answerable 分母 24）；与 phase2 治理题集及 phase5 证据门 dev 隔离，"
            "不用于冒充人工审核或 frozen 验收。"
        ),
        "freeze_policy": (
            "split=dev、review_status=machine_reviewed；仅用于第五阶段 Cross-Encoder "
            "重排的预登记比较；不得用 frozen 调参，不得将本集冒充 human_reviewed 或独立验收集。"
        ),
        "phase": "phase5_cross_encoder_rerank",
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
