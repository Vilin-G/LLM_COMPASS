"""构建第七阶段 dev 与独立 acceptance 题集（预登记见 eval/PHASE7_GATE_PLAN.md）。

治理边界：
- 两套均为 worker 基于 notes 原文构造的 ``machine_reviewed`` 题集（非人工
  审核、不进入 frozen）；dev=``phase7-dev-v1``，acceptance=
  ``phase7-acceptance-v1``，分母各 12 题（answerable 4 / partial 5 /
  unanswerable 3）。acceptance 集在本脚本提交后冻结，不参与候选选择。
- 隔离：与 phase2 治理集、phase5-dev、phase5-rerank-dev、phase6-dev
  及两套 phase7 题集互查——ID 不相交、query 相似度 < 0.8、gold span
  精确文本不复用；每个 gold span 在对应笔记中唯一出现且单 chunk 命中。
- 事实标注沿用 necessary_facts 口径（恰好 1 条 decisive 作既有校验锚点），
  并新增 ``necessity``（core/supporting/background）：partial 的锚点是
  已支持的核心子目标；缺失的另一子目标可同为 core（其缺失正是标准
  partial 形态，见 PHASE7_GATE_PLAN.md §0）。partial 子类写在
  ``answerability_basis`` 前缀中（partial_noncore / partial_core_detail）。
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
    normalize_query_text,
    query_similarity,
    validate_governed_questions,
    validate_necessary_facts,
)
from llm_compass.indexing import load_and_split  # noqa: E402

NOTES_DIR = ROOT / "notes"
DEV_OUT = ROOT / "eval" / "questions_phase7_dev.json"
ACC_OUT = ROOT / "eval" / "questions_phase7_acceptance.json"
HISTORICAL_PATHS = [
    ROOT / "eval" / "questions_governed.json",
    ROOT / "eval" / "questions_phase5_dev.json",
    ROOT / "eval" / "questions_phase5_rerank_dev.json",
    ROOT / "eval" / "questions_phase6_dev.json",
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
        "review_scope": "phase7_gate_worker_generated",
        "review_basis": REVIEW_BASIS,
        "generated_by": "phase7-set-builder (worker, machine_reviewed)",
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
    # ---------------- answerable（4） ----------------
    _item(
        "t01",
        "检索评估和生成评估分别关注什么？引用是否准确属于哪一段评估？",
        "answerable", "keyword",
        [
            _fact("f1", "检索评估关注该找到的是否找到（召回）与返回的是否都相关（精确）",
                  necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "检索评估关注：该找到的找到没有（召回），返回的是不是都相关（精确）。")]),
            _fact("f2", "生成评估关注忠实度、相关性与引用是否准确，引用准确性属于生成评估",
                  necessity="supporting",
                  evidence=[_ev(RAGEVAL, "生成评估关注：答案是否忠于上下文（忠实度），是否回答了问题（相关性），引用是否准确。")]),
        ],
        "检索评估看召回（该找到的找到没有）与精确（返回的是不是都相关）；生成评估看忠实度、相关性和引用准确性，引用准确性属于生成评估。",
    ),
    _item(
        "t02",
        "想让 Chroma 数据落到本地磁盘、进程重启后还在，该用哪个客户端、哪个参数？那个目录里通常不要手动改动什么？",
        "answerable", "keyword",
        [
            _fact("f1", "用 PersistentClient 创建持久化客户端，数据写本地磁盘、重启后还在",
                  necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "创建的是持久化客户端，数据写本地磁盘，进程重启后还在")]),
            _fact("f2", "persist_directory 指定落盘目录，目录里通常是 SQLite 加二进制索引文件，不要手动改",
                  necessity="supporting",
                  evidence=[_ev(CHROMA, "目录里通常是 SQLite 加若干二进制索引文件，不要手动改，也不要提交到 git")]),
        ],
        "用 PersistentClient 持久化客户端并通过 persist_directory 指定落盘目录；目录里通常是 SQLite 与二进制索引文件，不要手动改。",
    ),
    _item(
        "t03",
        "本项目混合检索改造方案中，向量与 BM25 各召回多少条？融合后取几条拼进 context？",
        "answerable", "keyword",
        [
            _fact("f1", "向量召回 top 20", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "向量召回 top 20")]),
            _fact("f2", "BM25 召回 top 20", necessity="core",
                  evidence=[_ev(RETR, "BM25 召回 top 20")]),
            _fact("f3", "融合后取前 3 条拼进 context", necessity="core",
                  evidence=[_ev(RETR, "取融合后前 3 条拼进 context，保持现有格式不变")]),
        ],
        "向量召回 top 20、BM25 召回 top 20，RRF 融合后取前 3 条拼进 context。",
    ),
    _item(
        "t04",
        "为了让评测结果能复现，笔记要求固定哪些随机性来源、记录哪三样版本信息？",
        "answerable", "paraphrase",
        [
            _fact("f1", "固定随机性来源：同一个 embedding 模型、同一个 LLM 温度、同一份评测集",
                  necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "固定随机性来源：同一个 embedding 模型、同一个 LLM 温度、同一份评测集")]),
            _fact("f2", "记录题集版本、代码 commit、模型名三样版本信息，缺一不可",
                  necessity="supporting",
                  evidence=[_ev(RAGEVAL, "记录版本：题集版本、代码 commit、模型名，三者缺一不可，否则结果无法复现")]),
        ],
        "固定同一个 embedding 模型、同一个 LLM 温度与同一份评测集；记录题集版本、代码 commit 与模型名，缺一不可。",
    ),
    # ---------------- partial（5） ----------------
    _item(
        "t05",
        "HNSW 参数压得太狠会有什么后果？漏召回时系统会报错吗？本项目实测的漏召回率是多少？",
        "partial", "partial",
        [
            _fact("f1", "参数压得太狠会漏召回，且漏了不会报错，只会表现成模型答不上来",
                  necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "近似性。参数压得太狠会漏召回，且漏了不会报错，只会表现成“模型答不上来”。")]),
            _fact("f2", "本项目实测的漏召回率是多少", necessity="supporting"),
        ],
        "参数压得太狠会漏召回且不会报错，只表现成答不上来；本项目实测漏召回率笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_noncore] 笔记只说参数过狠会漏召回且不报错；"
            "全语料无本项目实测漏召回率（absence_terms 核验），属非核心量化细节缺失，核心后果可答。"
        ),
        missing_aspects=["本项目实测的漏召回率是多少"],
        absence_terms=["本项目实测的漏召回率"],
    ),
    _item(
        "t06",
        "本项目为什么选择 RRF 融合而不是直接对两路分数加权？笔记里记录的 BM25 分数实测最大值是多少？",
        "partial", "partial",
        [
            _fact("f1", "选 RRF 是因为向量分与 BM25 分量纲无法对齐而名次天然对齐",
                  necessity="core", decisive=True,
                  evidence=[_ev(RETR, "这是本项目选择 RRF 的原因：向量分和 BM25 分的量纲根本无法对齐，而名次天然对齐。")]),
            _fact("f2", "笔记里记录的 BM25 分数实测最大值是多少", necessity="core"),
        ],
        "选 RRF 是因为两路分数不可比而名次可比；BM25 分数实测最大值笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_core_detail] 选择 RRF 的原因有直接原文；"
            "BM25 分数实测最大值这一关键数值全语料未记录（absence_terms 核验），"
            "第二子目标缺核心数字但第一子目标可独立作答。"
        ),
        missing_aspects=["笔记里记录的 BM25 分数实测最大值是多少"],
        absence_terms=["BM25 分数实测最大值"],
    ),
    _item(
        "t07",
        "F1 的计算公式是什么？这个调和平均公式最早由哪位研究者在哪一年发表？",
        "partial", "partial",
        [
            _fact("f1", "F1 = 2 * P * R / (P + R)", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "`F1 = 2 * P * R / (P + R)`")]),
            _fact("f2", "F1 调和平均公式最早发表的年份与研究者", necessity="core"),
        ],
        "F1 = 2 * P * R / (P + R)；该公式最早由谁在哪一年发表，笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_core_detail] 公式有直接原文；发表者与年份这一"
            "时间/对象型关键缺失全语料未记录（absence_terms 核验），公式子目标仍可独立作答。"
        ),
        missing_aspects=["F1 调和平均公式最早发表的年份与研究者"],
        absence_terms=["F1 调和平均公式最早发表的年份"],
    ),
    _item(
        "t08",
        "把 chroma_db 提交进 git 会有什么后果？笔记建议的 .gitignore 具体写哪一行来忽略它？",
        "partial", "partial",
        [
            _fact("f1", "把 chroma_db 提交进 git 会让仓库迅速膨胀", necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "把 `chroma_db` 提交进 git，仓库迅速膨胀")]),
            _fact("f2", "笔记建议的 .gitignore 具体写法", necessity="supporting"),
        ],
        "把 chroma_db 提交进 git 会让仓库迅速膨胀；笔记没有给出具体的 .gitignore 写法。",
        answerability_basis=(
            "[phase7 subtype=partial_noncore] 后果有直接原文；.gitignore 具体写法属可执行细节，"
            "全语料未出现（absence_terms 核验），核心后果可答。"
        ),
        missing_aspects=["笔记建议的 .gitignore 具体写法"],
        absence_terms=[".gitignore"],
    ),
    _item(
        "t09",
        "失败案例分类里，切块层的问题有什么特征，为什么任何检索都召不回？每一层平均修复耗时是多少分钟？",
        "partial", "partial",
        [
            _fact("f1", "切块层问题是知识点被切断，任何检索都召不回", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "一个知识点被切断，任何检索都召不回")]),
            _fact("f2", "每一层平均修复耗时的统计数字（分钟）", necessity="core"),
        ],
        "切块层的问题是知识点被切断，任何检索都召不回；每层平均修复耗时，笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_core_detail] 切块层特征有直接原文；每层平均修复"
            "耗时这一关键数值全语料未记录（absence_terms 核验），第一子目标可独立作答。"
        ),
        missing_aspects=["每一层平均修复耗时的统计数字（分钟）"],
        absence_terms=["平均修复耗时"],
    ),
    # ---------------- unanswerable（3） ----------------
    _item(
        "t10",
        "作者 2023 年实习时所在公司的名称是什么，实习导师是谁？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "作者 2023 年实习所在公司名称与实习导师", necessity="core", decisive=True),
        ],
        "笔记里没有作者的实习公司与导师信息。",
        answerability_basis="全语料无作者个人实习经历信息（absence_terms 核验），不是检索未命中。",
        absence_terms=["实习导师"],
    ),
    _item(
        "t11",
        "本项目服务器的 CPU 型号和内存大小分别是多少？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "本项目服务器的 CPU 型号与内存大小", necessity="core", decisive=True),
        ],
        "笔记里没有服务器硬件配置信息。",
        answerability_basis="全语料无服务器 CPU/内存配置记录（absence_terms 核验）。",
        absence_terms=["CPU 型号"],
    ),
    _item(
        "t12",
        "BM25 公式最早发表在哪一年的哪本会议论文集中，主编是谁？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "BM25 公式最早发表的会议论文集年份与主编", necessity="core", decisive=True),
        ],
        "笔记里没有 BM25 发表论文集与主编的信息。",
        answerability_basis="全语料只给公式与缩写，未记录发表会议与主编（absence_terms 核验）。",
        absence_terms=["会议论文集的主编"],
    ),
]

ACC_ITEMS: list[dict[str, Any]] = [
    # ---------------- answerable（4） ----------------
    _item(
        "u01",
        "LangGraph 生态组件里，LangChain 这个产品在系统里主要起什么作用？",
        "answerable", "paraphrase",
        [
            _fact("f1", "LangChain 提供集成和可组合组件以简化 LLM 应用开发", necessity="core", decisive=True,
                  evidence=[_ev(LANGGRAPH, "LangChain – 提供集成和可组合组件，以简化 LLM 应用程序开发")]),
        ],
        "LangChain 提供集成与可组合组件，用来简化 LLM 应用程序开发。",
    ),
    _item(
        "u02",
        "混合检索落地之前，项目只有纯向量检索且 k 取几？当时关键词类问题出现什么情况？",
        "answerable", "keyword",
        [
            _fact("f1", "落地前只有纯向量检索、k = 3，关键词类问题容易掉", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "当前问题：只有纯向量检索，k = 3。关键词类问题容易掉。")]),
        ],
        "落地之前只有纯向量检索且 k = 3，关键词类问题容易掉。",
    ),
    _item(
        "u03",
        "top_k 如果设得过大，会给检索和提示词带来哪些负面影响？",
        "answerable", "keyword",
        [
            _fact("f1", "top_k 太大时噪声变多、提示词变长、成本和延迟上升，且可能被无关内容带偏",
                  necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "top_k 太大：噪声变多，提示词变长，成本和延迟上升，模型还可能被无关内容带偏。")]),
        ],
        "top_k 太大时噪声变多、提示词变长、成本和延迟上升，还可能被无关内容带偏。",
    ),
    _item(
        "u04",
        "引用准确性这个指标衡量什么？笔记列的引用错误里，张冠李戴具体指什么？",
        "answerable", "keyword",
        [
            _fact("f1", "引用准确性衡量答案标注的来源是否真的支撑对应内容", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "引用准确性衡量“答案标注的来源，是否真的支撑了对应内容”")]),
            _fact("f2", "张冠李戴指答案总结 A 文件内容却写 B 文件的引用标签", necessity="supporting",
                  evidence=[_ev(RAGEVAL, "张冠李戴：答案总结的是 A 文件的内容，引用标签写成 B 文件。")]),
        ],
        "引用准确性衡量标注来源是否真的支撑对应内容；张冠李戴是答案总结 A 文件内容、引用标签却写成 B 文件。",
    ),
    # ---------------- partial（5） ----------------
    _item(
        "u05",
        "embedding 维度是不是越高越好？为什么？本项目当前 collection 的实测维度数值是多少？",
        "partial", "partial",
        [
            _fact("f1", "维度不是越高越好，高维度表达更强但存储计算成本线性上升且需更多数据",
                  necessity="core", decisive=True,
                  evidence=[_ev(CHROMA, "维度不是越高越好。维度高表达能力更强，但存储和计算成本线性上升，而且需要更多数据才能训练好。")]),
            _fact("f2", "本项目当前 collection 的实测维度数值", necessity="supporting"),
        ],
        "维度不是越高越好：高维度表达能力更强，但存储和计算成本线性上升，还需要更多数据训练；本项目当前实测维度数值笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_noncore] 维度权衡有直接原文；本项目实测维度数值全语料"
            "无记录（仅列常见维度），属支撑性数值缺失，权衡结论可独立作答；partial 生成不得以"
            "常见维度清单补齐本项目数值（泄漏边界）。"
        ),
        missing_aspects=["本项目当前 collection 的实测维度数值"],
        absence_terms=["实测维度数值"],
    ),
    _item(
        "u06",
        "10 道题每题只有一个 gold 文档、top 3 命中 7 道时，Hit@3 等于多少？本项目正式评测实际跑出的 Hit@3 是多少？",
        "partial", "partial",
        [
            _fact("f1", "10 道题 top 3 命中 7 道时 Hit@3 = 7 / 10 = 70%", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "例如 10 道题，每题只有一个 gold 文档，top 3 里命中 7 道，则 Hit@3 = 7 / 10 = 70%。")]),
            _fact("f2", "本项目正式评测实际跑出的 Hit@3 数值", necessity="core"),
        ],
        "该例 Hit@3 = 7 / 10 = 70%；本项目正式评测实际跑出的 Hit@3 数值，笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_core_detail] 算例有直接原文；本项目实际 Hit@3 这一关键"
            "数值全语料未记录（absence_terms 核验）。"
        ),
        missing_aspects=["本项目正式评测实际跑出的 Hit@3 数值"],
        absence_terms=["实际跑出的 Hit@3"],
    ),
    _item(
        "u07",
        "TF-IDF 里的 TF 是什么意思？它在单篇文档中出现得越多权重怎么变？TF-IDF 框架最早在哪一年被提出？",
        "partial", "partial",
        [
            _fact("f1", "TF 是词频，某个词在本文档出现得越多权重越大", necessity="core", decisive=True,
                  evidence=[_ev(RETR, "`TF` 是词频，某个词在本文档里出现得越多，权重越大。")]),
            _fact("f2", "TF-IDF 框架最早被提出的年份", necessity="core"),
        ],
        "TF 是词频，某个词在本文档里出现得越多权重越大；TF-IDF 最早哪一年提出，笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_core_detail] TF 定义有直接原文；提出年份这一时间型关键"
            "缺失全语料未记录（absence_terms 核验）。"
        ),
        missing_aspects=["TF-IDF 框架最早被提出的年份"],
        absence_terms=["TF-IDF 框架最早被提出的年份"],
    ),
    _item(
        "u08",
        "RAGAS 评测适合放进每次线上请求实时运行吗，为什么？笔记记录的单次评测耗时是多少秒？",
        "partial", "partial",
        [
            _fact("f1", "RAGAS 评的是离线批处理，不适合放进每次线上请求", necessity="core", decisive=True,
                  evidence=[_ev(RAGEVAL, "评的是离线批处理，不适合放进每次线上请求")]),
            _fact("f2", "单次 RAGAS 评测的实测耗时秒数", necessity="supporting"),
        ],
        "不适合：RAGAS 评的是离线批处理，不适合放进每次线上请求；单次评测实测耗时，笔记未记录。",
        answerability_basis=(
            "[phase7 subtype=partial_noncore] 离线批处理定位有直接原文；单次耗时属支撑性"
            "量化细节，全语料未记录（absence_terms 核验）。"
        ),
        missing_aspects=["单次 RAGAS 评测的实测耗时秒数"],
        absence_terms=["实测耗时秒数"],
    ),
    _item(
        "u09",
        "哪些查询类型下 BM25 更强、哪些查询类型下向量检索更强？笔记给出的专有名词例子具体是哪个词？",
        "partial", "partial",
        [
            _fact("f1", "查 API 参数名、错误码、专有名词时 BM25 更强，用户用大白话描述概念时向量更强",
                  necessity="core", decisive=True,
                  evidence=[_ev(RETR, "典型场景：查 API 参数名、错误码、专有名词时 BM25 更强；用户用大白话描述概念时向量更强。")]),
            _fact("f2", "笔记给出的专有名词具体例子是哪个词", necessity="core"),
        ],
        "查 API 参数名、错误码、专有名词时 BM25 更强，用大白话描述概念时向量更强；笔记没有给出具体的专有名词例子。",
        answerability_basis=(
            "[phase7 subtype=partial_core_detail] 强弱分工有直接原文；具体专有名词例子这一"
            "对象型关键缺失未记录（absence_terms 核验），不得用泛化词充作例子。"
        ),
        missing_aspects=["笔记给出的专有名词具体例子是哪个词"],
        absence_terms=["专有名词具体例子是哪个词"],
    ),
    # ---------------- unanswerable（3） ----------------
    _item(
        "u10",
        "作者笔记本电脑的型号是什么，内存和硬盘各是多少？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "作者笔记本电脑型号、内存与硬盘配置", necessity="core", decisive=True),
        ],
        "笔记里没有作者笔记本电脑配置信息。",
        answerability_basis="全语料无作者个人设备信息（absence_terms 核验）。",
        absence_terms=["笔记本电脑的型号"],
    ),
    _item(
        "u11",
        "笔记作者的月薪是多少，入职日期是哪一年？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "笔记作者月薪与入职年份", necessity="core", decisive=True),
        ],
        "笔记里没有作者薪资与入职信息。",
        answerability_basis="全语料无作者个人薪资信息（absence_terms 核验）。",
        absence_terms=["月薪"],
    ),
    _item(
        "u12",
        "笔记里提到的金融助手脚本部署在哪台服务器上，服务器 IP 是多少？",
        "unanswerable", "unanswerable",
        [
            _fact("f1", "金融助手脚本的部署服务器与 IP", necessity="core", decisive=True),
        ],
        "笔记里没有金融助手脚本的部署服务器与 IP 信息。",
        answerability_basis="全语料只记录脚本代码与文件处理流程，未记录部署服务器（absence_terms 核验）。",
        absence_terms=["服务器 IP"],
    ),
]


def _load_questions(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["questions"]


def _check_isolation(
    items: list[dict[str, Any]],
    others: list[dict[str, Any]],
    *,
    label: str,
) -> tuple[list[str], float, tuple[str, str]]:
    errors: list[str] = []
    other_ids = {str(q.get("id", "")) for q in others}
    other_spans = {
        str(g.get("span", ""))
        for q in others
        for g in (q.get("gold") or [])
        if isinstance(g, dict)
    }
    max_sim = 0.0
    max_pair: tuple[str, str] = ("", "")
    seen_queries: set[str] = set()
    seen_spans: set[str] = set()
    for item in items:
        qid = str(item["id"])
        if qid in other_ids:
            errors.append(f"{label}/{qid}: id 与既有/对侧题集冲突")
        normalized = normalize_query_text(str(item["query"]))
        if normalized in seen_queries:
            errors.append(f"{label}/{qid}: 本集内 query 重复")
        seen_queries.add(normalized)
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
                max_pair = (qid, str(other.get("id", "")))
            if sim >= 0.8:
                errors.append(f"{label}/{qid}: 与 {other.get('id')} 近重复 {sim:.3f}")
    return errors, max_sim, max_pair


def _check_chunks(items: list[dict[str, Any]], chunks: list[Any]) -> list[str]:
    errors: list[str] = []
    for item in items:
        for fact in item.get("necessary_facts") or []:
            for entry in fact.get("evidence", []):
                span = str(entry.get("span", ""))
                file = str(entry.get("file", ""))
                hits = sum(
                    1
                    for doc in chunks
                    if doc.metadata.get("source") == file and span in doc.page_content
                )
                if hits != 1:
                    errors.append(
                        f"{item['id']}/{fact.get('id')}: span 单 chunk 命中应为 1，实际 {hits}"
                    )
    return errors


def _check_denominators(items: list[dict[str, Any]], label: str) -> list[str]:
    counts = {"answerable": 0, "partial": 0, "unanswerable": 0}
    for item in items:
        counts[str(item["answerability"])] = counts.get(str(item["answerability"]), 0) + 1
    errors: list[str] = []
    if counts != {"answerable": 4, "partial": 5, "unanswerable": 3}:
        errors.append(f"{label}: 分母应为 4/5/3，实际 {counts}")
    return errors


def main() -> int:
    historical: list[dict[str, Any]] = []
    for path in HISTORICAL_PATHS:
        historical.extend(_load_questions(path))

    chunks = load_and_split(Settings.offline())
    errors: list[str] = []
    for items, label in ((DEV_ITEMS, "dev"), (ACC_ITEMS, "acceptance")):
        errors.extend(validate_governed_questions(items, NOTES_DIR))
        errors.extend(validate_necessary_facts(items, NOTES_DIR))
        errors.extend(_check_chunks(items, chunks))
        errors.extend(_check_denominators(items, label))

    for items, others, label in (
        (DEV_ITEMS, historical + ACC_ITEMS, "dev"),
        (ACC_ITEMS, historical + DEV_ITEMS, "acceptance"),
    ):
        iso_errors, max_sim, max_pair = _check_isolation(items, others, label=label)
        errors.extend(iso_errors)
        print(f"{label} isolation: max_query_similarity={max_sim:.6f} pair={max_pair}")

    if errors:
        print("phase7 sets 校验失败：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    dev_payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": "phase7-dev-v1",
        "description": (
            "第七阶段 dev（phase7-dev-v1，12 题：answerable 4 / partial 5 / "
            "unanswerable 3）：worker 基于 notes 原文构造的 machine_reviewed "
            "题集，非人工验收；与治理集/phase5/phase6 及 acceptance 集隔离。"
            "partial 子类：noncore 2 / core_detail 3（见 answerability_basis 前缀）。"
        ),
        "freeze_policy": (
            "split=dev、review_status=machine_reviewed；仅用于第七阶段离线策略选择与"
            "不超过 5 题的真实冒烟；不得冒充人工验收、不得进入 frozen。"
        ),
        "phase": "phase7_evidence_gate_necessity",
        "questions": DEV_ITEMS,
    }
    acc_payload = {
        "schema_version": "llm-compass-question-set-v3",
        "dataset_version": "phase7-acceptance-v1",
        "description": (
            "第七阶段独立 acceptance（phase7-acceptance-v1，12 题：answerable 4 / "
            "partial 5 / unanswerable 3）：worker 构造的 machine_reviewed 题集，"
            "非人工验收；策略冻结后只运行一次，不参与任何候选选择。"
        ),
        "freeze_policy": (
            "split=dev、review_status=machine_reviewed；独立验收集，运行一次后"
            "不得据其结果调参再宣称对同一集的提升；不得进入 frozen。"
        ),
        "phase": "phase7_evidence_gate_necessity",
        "questions": ACC_ITEMS,
    }
    DEV_OUT.write_text(json.dumps(dev_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ACC_OUT.write_text(json.dumps(acc_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {DEV_OUT.name} ({len(DEV_ITEMS)} items) and {ACC_OUT.name} ({len(ACC_ITEMS)} items)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
