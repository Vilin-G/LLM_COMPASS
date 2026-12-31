"""构建第八阶段端到端 dev 与独立 acceptance 题集（预登记见 eval/PHASE8_GATE_PLAN.md §6）。

两套均为 worker 基于 notes 原文构造的 ``machine_reviewed`` 题集（非人工审核、
不进入 frozen），分母各 12 题：answerable 5 / partial 4 / unanswerable 3，
聚焦多子目标问题（全支持 / 一支持一缺失 / 全缺失）。
隔离（构建器强制）：ID 与 phase2 治理集、phase5-dev、phase5-rerank-dev、
phase6-dev、phase7 两套、phase8 校准集均不相交；query 相似度 < 0.8；
gold span 精确文本不与任何既有题集、校准集或对侧新集复用；每个 gold span
在对应笔记中唯一出现且单 chunk 命中。acceptance 集在本脚本提交后冻结，
不参与候选选择。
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
from llm_compass.eval_schema import (  # noqa: E402
    query_similarity,
    validate_governed_questions,
    validate_necessary_facts,
)
from llm_compass.indexing import load_and_split  # noqa: E402

NOTES_DIR = ROOT / "notes"
DEV_OUT = ROOT / "eval" / "questions_phase8_dev.json"
ACC_OUT = ROOT / "eval" / "questions_phase8_acceptance.json"
HISTORICAL_PATHS = [
    ROOT / "eval" / "questions_governed.json",
    ROOT / "eval" / "questions_phase5_dev.json",
    ROOT / "eval" / "questions_phase5_rerank_dev.json",
    ROOT / "eval" / "questions_phase6_dev.json",
    ROOT / "eval" / "questions_phase7_dev.json",
    ROOT / "eval" / "questions_phase7_acceptance.json",
]

REVIEW_BASIS = (
    "worker 基于 notes 原文构造并通过自动 schema/gold/chunk/隔离校验；"
    "machine_reviewed，非 owner 人工审核，不得冒充 human_reviewed 或进入 frozen"
)

RETR = "检索算法.md"
CHROMA = "Chroma与向量库.md"
RAGEVAL = "RAG评估.md"
LANGGRAPH = "LangGraph补充.md"


def _ev(file: str, span: str) -> dict[str, str]:
    return {"file": file, "span": span}


def _fact(
    fid: str,
    text: str,
    *,
    necessity: str,
    decisive: bool = False,
    evidence: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    ev = evidence or []
    return {
        "id": fid,
        "fact": text,
        "necessity": necessity,
        "is_critical": necessity in ("core", "supporting"),
        "is_decisive": decisive,
        "support": "supported" if ev else "missing",
        "evidence": ev,
    }


def _item(
    qid: str,
    query: str,
    answerability: str,
    query_type: str,
    facts: list[dict[str, Any]],
    reference_answer: str,
    **extra: Any,
) -> dict[str, Any]:
    gold: list[dict[str, str]] = []
    for fact in facts:
        gold.extend(dict(entry) for entry in fact["evidence"])
    item: dict[str, Any] = {
        "id": qid,
        "query": query,
        "answerability": answerability,
        "query_type": query_type if answerability == "answerable" else answerability,
        "gold": gold,
        "split": "dev",
        "review_status": "machine_reviewed",
        "review_scope": "phase8_subgoal_gate_worker_generated",
        "review_basis": REVIEW_BASIS,
        "generated_by": "phase8-set-builder (worker, machine_reviewed)",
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


DEV_ITEMS: list[dict[str, Any]] = [
    # ---------------- answerable（5） ----------------
    _item(
        "w01",
        "TF-IDF 的第一个缺陷是什么？IDF 的公式是什么？",
        "answerable", "keyword",
        [
            _fact("f1", "词频是线性的，同一词出现 10 次比 1 次重要 10 倍不符合直觉，重复到一定程度应饱和", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "词频是线性的。同一个词出现 10 次就比出现 1 次重要 10 倍，这不符合直觉，重复到一定程度应该饱和。")]),
            _fact("f2", "IDF = log(N / df)", necessity="core",
                  evidence=[_ev(RETR, "IDF = log(N / df)")]),
        ],
        "第一个缺陷是词频线性：同一词出现 10 次比 1 次重要 10 倍不符合直觉，重复到一定程度应该饱和；IDF = log(N / df)。",
    ),
    _item(
        "w02",
        "HNSW 的上层节点有什么特点？相比暴力扫描 HNSW 查询复杂度接近什么量级？",
        "answerable", "mixed",
        [
            _fact("f1", "上层节点稀疏、连接跨度大，用来快速跳跃定位", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "上层节点稀疏、连接跨度大")]),
            _fact("f2", "复杂度接近 O(log N)，暴力扫描是 O(N)", necessity="core",
                  evidence=[_ev(CHROMA, "复杂度接近 O(log N)。作为对比，暴力扫描是 O(N)")]),
        ],
        "上层节点稀疏、连接跨度大，用于快速跳跃定位；复杂度接近 O(log N)，暴力扫描是 O(N)。",
    ),
    _item(
        "w03",
        "查询向量和库内向量混用不同模型会怎样？换 embedding 模型后旧库要如何处理？",
        "answerable", "paraphrase",
        [
            _fact("f1", "查询向量和库内向量必须来自同一个模型，混用检索结果毫无意义", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "查询向量和库内向量必须来自同一个模型")]),
            _fact("f2", "换 embedding 模型等于换坐标系，旧库必须整体重建，不能增量补", necessity="core",
                  evidence=[_ev(CHROMA, "换 embedding 模型等于换了一个坐标系，旧库必须整体重建")]),
        ],
        "查询与库内向量必须来自同一个模型；换模型等于换坐标系，旧库必须整体重建。",
    ),
    _item(
        "w04",
        "metadata 的值可以放嵌套对象或列表吗？过滤字段应该在什么阶段写进 metadata？",
        "answerable", "keyword",
        [
            _fact("f1", "metadata 的值必须是标量，不能是嵌套对象或对象数组", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "metadata 的值必须是标量（字符串、数字、布尔），不能是嵌套对象或对象数组")]),
            _fact("f2", "过滤字段必须在入库时就写进 metadata，事后无法凭空补", necessity="core",
                  evidence=[_ev(CHROMA, "过滤字段必须在入库时就写进 metadata，事后无法凭空补")]),
        ],
        "不能放嵌套对象或对象数组，只能放标量；过滤字段必须在入库时写入，事后无法补。",
    ),
    _item(
        "w05",
        "RRF 算例融合后排在最前面的是哪个文档？RRF 为什么用名次对齐而不是直接相加分数？",
        "answerable", "mixed",
        [
            _fact("f1", "B 在单路上都不是第一，但两路都靠前所以总分最高、融合后排最前面", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "B 在单路上都不是第一，但两路都靠前，所以总分最高。")]),
            _fact("f2", "向量分和 BM25 分量纲无法对齐，而名次天然对齐", necessity="core",
                  evidence=[_ev(RETR, "名次天然对齐")]),
        ],
        "融合后排最前面的是 B（单路都不是第一但两路都靠前、总分最高）；两路分数无法对齐，名次天然对齐。",
    ),
    # ---------------- partial（4） ----------------
    _item(
        "w06",
        "两路分数不可比时直接加权会造成什么后果？本项目实际使用的融合权重比例是多少？",
        "partial", "partial",
        [
            _fact("f1", "直接加权等于让 BM25 单方面主导", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "直接加权等于让 BM25 单方面主导")]),
            _fact("f2", "本项目实际使用的融合权重比例", necessity="core"),
        ],
        "直接加权等于让 BM25 单方面主导；本项目实际使用的融合权重比例，笔记未记录。",
        answerability_basis="[phase8 subtype=partial_core] 直接加权的后果有直接原文；本项目实际融合权重比例这一子目标全语料未记录（absence_terms 核验），只能partial。",
        missing_aspects=["本项目实际使用的融合权重比例"],
        absence_terms=["本项目实际使用的融合权重"],
    ),
    _item(
        "w07",
        "什么场景下应该把 k1 调小？本项目语料的文档平均长度实测是多少？",
        "partial", "partial",
        [
            _fact("f1", "短文本、关键词只需要出现一次就够的场景应把 k1 调小", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "什么时候调小：短文本、关键词只需要出现一次就够的场景")]),
            _fact("f2", "本项目语料的文档平均长度实测值", necessity="core"),
        ],
        "短文本、关键词只需出现一次的场景应把 k1 调小；本项目语料平均长度实测值笔记未记录。",
        answerability_basis="[phase8 subtype=partial_core] k1 调小场景有直接原文；平均长度实测值这一子目标全语料未记录（absence_terms 核验）。",
        missing_aspects=["本项目语料的文档平均长度实测值"],
        absence_terms=["文档平均长度实测"],
    ),
    _item(
        "w08",
        "引用准确性在小项目里建议怎么抽检？这次抽检的负责人姓名是什么？",
        "partial", "partial",
        [
            _fact("f1", "小项目可人工抽检，规则是每条引用翻回原文必须能找到对应句子", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "小项目可以人工抽检，规则是“每一条引用，翻回原文必须能找到对应句子”")]),
            _fact("f2", "本次抽检的负责人姓名", necessity="supporting"),
        ],
        "小项目可人工抽检，规则是每条引用翻回原文必须找到对应句子；本次抽检负责人姓名笔记未记录。",
        answerability_basis="[phase8 subtype=partial_noncore] 抽检规则有直接原文；负责人姓名属支撑性细节，全语料未记录（absence_terms 核验）。",
        missing_aspects=["本次抽检的负责人姓名"],
        absence_terms=["抽检负责人姓名"],
    ),
    _item(
        "w09",
        "F1 对短板项的敏感性体现在哪里？本项目评测跑出的 F1 实测分数是多少？",
        "partial", "partial",
        [
            _fact("f1", "只要有一项接近 0，F1 就会接近 0", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "只要有一项接近 0，F1 就会接近 0")]),
            _fact("f2", "本项目评测跑出的 F1 实测分数", necessity="core"),
        ],
        "只要有一项接近 0，F1 就会接近 0；本项目评测的 F1 实测分数笔记未记录。",
        answerability_basis="[phase8 subtype=partial_core] 短板敏感性有直接原文；F1 实测分数这一子目标全语料未记录（absence_terms 核验）。",
        missing_aspects=["本项目评测跑出的 F1 实测分数"],
        absence_terms=["F1 实测分数"],
    ),
    # ---------------- unanswerable（3） ----------------
    _item(
        "w10",
        "作者的大学导师是哪位教授？本科就读的学校名称是什么？",
        "unanswerable", "unanswerable",
        [_fact("f1", "作者的大学导师与本科就读学校", necessity="core", decisive=True)],
        "笔记里没有作者的大学导师与本科学校信息。",
        answerability_basis="全语料无作者个人求学经历（absence_terms 核验），不是检索未命中。",
        absence_terms=["大学导师", "本科就读"],
    ),
    _item(
        "w11",
        "本项目生产环境的服务器型号是什么？机房位置在哪里？",
        "unanswerable", "unanswerable",
        [_fact("f1", "生产环境服务器型号与机房位置", necessity="core", decisive=True)],
        "笔记里没有生产环境服务器型号与机房位置信息。",
        answerability_basis="全语料无生产环境硬件信息（absence_terms 核验），不是检索未命中。",
        absence_terms=["服务器型号", "机房位置"],
    ),
    _item(
        "w12",
        "笔记记录的作者体检指标具体数值是多少？最近一次体检日期是哪天？",
        "unanswerable", "unanswerable",
        [_fact("f1", "作者体检指标数值与最近体检日期", necessity="core", decisive=True)],
        "笔记里没有作者的体检指标信息。",
        answerability_basis="全语料无作者健康体检信息（absence_terms 核验），不是检索未命中。",
        absence_terms=["体检指标", "体检日期"],
    ),
]

ACC_ITEMS: list[dict[str, Any]] = [
    # ---------------- answerable（5） ----------------
    _item(
        "x01",
        "小项目做 HNSW 索引时笔记建议直接用什么？IVF 是靠什么方式组织数据的？",
        "answerable", "keyword",
        [
            _fact("f1", "小项目一律用默认 HNSW 即可", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "小项目一律用默认 HNSW 即可")]),
            _fact("f2", "IVF 先聚类再只搜最近的几个簇", necessity="core",
                  evidence=[_ev(CHROMA, "IVF 先聚类再只搜最近的几个簇")]),
        ],
        "小项目用默认 HNSW 即可；IVF 先聚类再只搜最近的几个簇。",
    ),
    _item(
        "x02",
        "向量都做 L2 归一化后，找最近欧氏距离和找最大余弦相似度结果一致吗？它们之间的公式是什么？",
        "answerable", "mixed",
        [
            _fact("f1", "归一化后找最近欧氏距离和找最大余弦相似度结果完全一致，只是换算关系", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "所以归一化之后的“找最近欧氏距离”和“找最大余弦相似度”结果完全一致，只是换算关系。")]),
            _fact("f2", "d² = 2 - 2 * cos", necessity="core",
                  evidence=[_ev(CHROMA, "d² = 2 - 2 * cos")]),
        ],
        "结果完全一致，只是换算关系；公式 d² = 2 - 2 * cos。",
    ),
    _item(
        "x03",
        "检索结果分数最大的反而最不相关时该排查什么？空的 chroma_db 文件夹能说明向量库非空吗？",
        "answerable", "paraphrase",
        [
            _fact("f1", "分数最大的反而最不相关，大概率是把 distance 当成了 similarity", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "排查检索结果时，如果发现“分数最大的反而最不相关”")]),
            _fact("f2", "空文件夹不等于空库，判断依据是 collection.count()", necessity="core",
                  evidence=[_ev(CHROMA, "空文件夹不等于空库，判断依据是 `collection.count()`")]),
        ],
        "大概率把 distance 当成 similarity；空文件夹不等于空库，要看 collection.count()。",
    ),
    _item(
        "x04",
        "TF-IDF 一共被拆出哪几个缺陷由 BM25 来补？其中讲词序的那条缺陷具体是什么？",
        "answerable", "keyword",
        [
            _fact("f1", "TF-IDF 的三个缺陷，正好是 BM25 要补的", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "TF-IDF 的三个缺陷，正好是 BM25 要补的：")]),
            _fact("f2", "词与词独立假设，完全不考虑词之间的顺序和搭配", necessity="core",
                  evidence=[_ev(RETR, "完全不考虑词之间的顺序和搭配")]),
        ],
        "共三个缺陷由 BM25 来补；词序那条是词与词独立假设，完全不考虑词的顺序和搭配。",
    ),
    _item(
        "x05",
        "Bi-Encoder 双塔中两边编码时能互相看到对方吗？笔记说它不可解释具体指什么？",
        "answerable", "mixed",
        [
            _fact("f1", "双塔两边独立编码，互相看不到对方", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "双塔”是因为两边独立编码，互相看不到对方")]),
            _fact("f2", "不可解释，只能看到一个距离值", necessity="core",
                  evidence=[_ev(RETR, "不可解释，只能看到一个距离值")]),
        ],
        "两边独立编码、互相看不到对方；不可解释，只能看到一个距离值。",
    ),
    # ---------------- partial（4） ----------------
    _item(
        "x06",
        "笔记为什么说不能直接用 Cross-Encoder 扫全库？本项目实际部署的 Cross-Encoder 模型名称是什么？",
        "partial", "partial",
        [
            _fact("f1", "10 万字料乘 500 字文档等于好几万次模型前向，延迟成本不可接受", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "10 万字料 × 500 字文档 = 好几万次模型前向")]),
            _fact("f2", "本项目实际部署的 Cross-Encoder 模型名称", necessity="core"),
        ],
        "全库扫描等于好几万次前向，延迟和成本不可接受；本项目实际部署的 Cross-Encoder 模型名称笔记未记录。",
        answerability_basis="[phase8 subtype=partial_core] 全库扫描代价有直接原文；实际部署模型名这一子目标全语料未记录（absence_terms 核验）。",
        missing_aspects=["本项目实际部署的 Cross-Encoder 模型名称"],
        absence_terms=["实际部署的 Cross-Encoder 模型"],
    ),
    _item(
        "x07",
        "Context Recall 的判断需要 LLM 参与吗，为什么？本项目评测的 Context Recall 实测值是多少？",
        "partial", "partial",
        [
            _fact("f1", "Context Recall 是语义层判断，需要 LLM 参与", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "Context Recall 是语义层的判断，需要 LLM 参与")]),
            _fact("f2", "本项目评测的 Context Recall 实测值", necessity="core"),
        ],
        "需要：Context Recall 是语义层判断；本项目评测的 Context Recall 实测值笔记未记录。",
        answerability_basis="[phase8 subtype=partial_core] 语义层需 LLM 有直接原文；实测值这一子目标全语料未记录（absence_terms 核验）。",
        missing_aspects=["本项目评测的 Context Recall 实测值"],
        absence_terms=["Context Recall 实测值"],
    ),
    _item(
        "x08",
        "gold_span 对独特性的要求是什么？本项目已有 gold_span 的平均字符数是多少？",
        "partial", "partial",
        [
            _fact("f1", "gold_span 要足够独特，在语料里几乎不会重复出现", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "gold_span 要足够独特，在语料里几乎不会重复出现")]),
            _fact("f2", "本项目已有 gold_span 的平均字符数", necessity="supporting"),
        ],
        "gold_span 要足够独特、几乎不重复出现；已有 gold_span 平均字符数笔记未记录。",
        answerability_basis="[phase8 subtype=partial_noncore] 独特性要求有直接原文；平均字符数属支撑性量化缺失（absence_terms 核验）。",
        missing_aspects=["本项目已有 gold_span 的平均字符数"],
        absence_terms=["gold_span 平均字符数", "平均字符数是多少"],
    ),
    _item(
        "x09",
        "换裁判模型会影响 RAGAS 评测分数吗？笔记建议做对比实验时固定什么？裁判模型的单次调用价格是多少？",
        "partial", "partial",
        [
            _fact("f1", "换裁判分数会变，对比实验必须固定裁判模型", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "换裁判分数会变，所以做对比实验时必须固定裁判模型")]),
            _fact("f2", "裁判模型的单次调用价格", necessity="supporting"),
        ],
        "会影响：换裁判分数会变，对比实验必须固定裁判模型；裁判模型单次调用价格笔记未记录。",
        answerability_basis="[phase8 subtype=partial_noncore] 固定裁判要求有直接原文；单次价格属支撑性细节，全语料未记录（absence_terms 核验）。",
        missing_aspects=["裁判模型的单次调用价格"],
        absence_terms=["单次调用价格"],
    ),
    # ---------------- unanswerable（3） ----------------
    _item(
        "x10",
        "作者家庭住址的门牌号是多少？邻居叫什么名字？",
        "unanswerable", "unanswerable",
        [_fact("f1", "作者家庭住址门牌号与邻居姓名", necessity="core", decisive=True)],
        "笔记里没有作者的家庭住址与邻居信息。",
        answerability_basis="全语料无作者家庭住址信息（absence_terms 核验），不是检索未命中。",
        absence_terms=["门牌号", "邻居叫"],
    ),
    _item(
        "x11",
        "本项目的年度预算总额是多少万元？预算审批人是谁？",
        "unanswerable", "unanswerable",
        [_fact("f1", "年度预算总额与预算审批人", necessity="core", decisive=True)],
        "笔记里没有本项目的年度预算与审批人信息。",
        answerability_basis="全语料无项目预算信息（absence_terms 核验），不是检索未命中。",
        absence_terms=["年度预算总额", "预算审批人"],
    ),
    _item(
        "x12",
        "笔记中提到的作者宠物叫什么名字？宠物今年几岁？",
        "unanswerable", "unanswerable",
        [_fact("f1", "作者宠物的名字与年龄", necessity="core", decisive=True)],
        "笔记里没有作者宠物的信息。",
        answerability_basis="全语料无作者宠物信息（absence_terms 核验），不是检索未命中。",
        absence_terms=["宠物叫什么", "宠物今年几岁"],
    ),
]


def _historical_questions() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in HISTORICAL_PATHS:
        items.extend(json.loads(path.read_text(encoding="utf-8"))["questions"])
    cal_path = ROOT / "eval" / "calibration_phase8.json"
    if cal_path.exists():
        cal = json.loads(cal_path.read_text(encoding="utf-8"))
        for pair in cal["pairs"]:
            if pair.get("notes_span"):
                items.append(
                    {
                        "id": pair["id"],
                        "query": pair["question"],
                        "gold": [{"file": pair["notes_file"], "span": pair["notes_span"]}],
                    }
                )
    return items


def _check_isolation(label: str, items: list[dict[str, Any]], others: list[dict[str, Any]], chunks) -> list[str]:
    errors: list[str] = []
    other_ids = {str(q.get("id", "")) for q in others}
    other_spans = {
        str(g.get("span", ""))
        for q in others
        for g in (q.get("gold") or [])
    }
    seen_spans: set[str] = set()
    max_sim = 0.0
    max_pair = ""
    for item in items:
        qid = str(item["id"])
        if qid in other_ids:
            errors.append(f"{label}/{qid}: ID 与既有/对侧题集相交")
        for g in item.get("gold") or []:
            span = str(g.get("span", ""))
            if span in other_spans:
                errors.append(f"{label}/{qid}: gold span 与既有/对侧题集复用: {span[:40]}")
            if span in seen_spans:
                errors.append(f"{label}/{qid}: 本集内 gold span 复用: {span[:40]}")
            seen_spans.add(span)
        for other in others:
            sim = query_similarity(str(item["query"]), str(other.get("query", "")))
            if sim > max_sim:
                max_sim = sim
                max_pair = f"{qid}-{other.get('id')}"
            if sim >= 0.8:
                errors.append(f"{label}/{qid}: query 与 {other.get('id')} 相似度 {sim:.3f} >= 0.8")
    for item in items:
        for fact in item.get("necessary_facts") or []:
            for entry in fact.get("evidence") or []:
                file = str(entry.get("file", ""))
                span = str(entry.get("span", ""))
                hits = sum(
                    1
                    for doc in chunks
                    if doc.metadata.get("source") == file and span in doc.page_content
                )
                if hits != 1:
                    errors.append(f"{label}/{item['id']}/{fact.get('id')}: span 单 chunk 命中应为 1，实际 {hits}")
    print(f"{label} isolation: max_query_similarity={max_sim:.6f} pair={max_pair}")
    return errors


def main() -> int:
    historical = _historical_questions()
    chunks = load_and_split(Settings.offline(notes_dir=NOTES_DIR))
    errors: list[str] = []
    errors.extend(_check_isolation("dev", DEV_ITEMS, historical + ACC_ITEMS, chunks))
    errors.extend(_check_isolation("acceptance", ACC_ITEMS, historical + DEV_ITEMS, chunks))
    for label, items in (("dev", DEV_ITEMS), ("acceptance", ACC_ITEMS)):
        errors.extend(validate_governed_questions(items, NOTES_DIR))
        errors.extend(validate_necessary_facts(items, NOTES_DIR))
        counts = {"answerable": 0, "partial": 0, "unanswerable": 0}
        for item in items:
            counts[item["answerability"]] += 1
        if counts != {"answerable": 5, "partial": 4, "unanswerable": 3}:
            errors.append(f"{label}: 分母应为 5/4/3，实际 {counts}")
    if errors:
        print("ERRORS:")
        for error in errors:
            print(f"  - {error}")
        return 1
    dev_payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": "phase8-dev-v1",
        "description": "第八阶段 dev（phase8-dev-v1，12 题：answerable 5 / partial 4 / unanswerable 3）：worker 基于 notes 原文构造的 machine_reviewed 题集，非人工验收；与治理集/phase5/phase6/phase7 及 acceptance、校准集隔离。",
        "freeze_policy": "split=dev、review_status=machine_reviewed；仅用于第八阶段配对冒烟（固定 6 题子集）；不得冒充人工验收、不得进入 frozen。",
        "phase": "phase8_subgoal_gate",
        "questions": DEV_ITEMS,
    }
    acc_payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": "phase8-acceptance-v1",
        "description": "第八阶段 acceptance（phase8-acceptance-v1，12 题：answerable 5 / partial 4 / unanswerable 3）：worker 基于 notes 原文构造的 machine_reviewed 独立验收集，不参与候选选择；策略冻结后只运行一次。",
        "freeze_policy": "split=dev、review_status=machine_reviewed；独立验收集，策略冻结后一次性运行；不得冒充人工验收、不得进入 frozen。",
        "phase": "phase8_subgoal_gate",
        "questions": ACC_ITEMS,
    }
    DEV_OUT.write_text(json.dumps(dev_payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    ACC_OUT.write_text(json.dumps(acc_payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {DEV_OUT} ({len(DEV_ITEMS)} questions)")
    print(f"wrote {ACC_OUT} ({len(ACC_ITEMS)} questions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
