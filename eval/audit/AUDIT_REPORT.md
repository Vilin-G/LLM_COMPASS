# LLM Compass 题集审计报告

- 审计版本：`lexical-audit-v1`
- 数据版本：`phase2-frozen-v1-dev1`（dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`）
- 题目总数：124 (legacy 60, dev 32, frozen 32)
- 自动 schema/gold 校验错误数：0
- split 隔离校验错误数：0

## 1. 审计口径（可复现）

- 中文分词：`jieba.lcut(lowercased text)`；`保留含字母/数字/中文的 token，去掉标点空白与 llm_compass.retrieval._STOPWORDS 停用词；与 retrieval.content_tokens 共用同一口径`。
- 关键实体：在 content_tokens 基础上：ASCII 技术标识符/数字（正则 [a-z][a-z0-9_.+-]* 或数字）全部算关键实体；中文仅保留 jieba.posseg 词性以 n/vn/eng 开头的长度>=2 名词性 token。
- 词面重合定义：`{'query_token_coverage': '|query_tokens ∩ gold_tokens| / |query_tokens|（问题词被 gold 覆盖的比例）', 'gold_token_coverage': '|query_tokens ∩ gold_tokens| / |gold_tokens|', 'token_jaccard': '|query_tokens ∩ gold_tokens| / |query_tokens ∪ gold_tokens|', 'char_bigram_jaccard': '归一化文本字符二元组 Jaccard', 'key_entity_recall': '|query_entities ∩ gold_entities| / |gold_entities|', 'query_entity_coverage': '|query_entities ∩ gold_entities| / |query_entities|'}`。
- 重合分桶：`{'zero': 'query_token_coverage == 0', 'low': '0 < query_token_coverage < 0.34', 'medium': '0.34 <= query_token_coverage < 0.67', 'high': 'query_token_coverage >= 0.67'}`。
- 说明：词面/实体重合与近重复相似度只是提示信号，**不能自动宣称某题是语义题**，也不能替代 owner 人工复核；本报告只提供可复现的审计事实。

## 2. 分布

### 2.1 Legacy 60 题基线分布

- 总数：60；可回答标签：{'answerable': 60, 'partial': 0, 'unanswerable': 0}
- 旧题型分布：{'keyword': 28, 'semantic': 19, 'both': 13}

| 来源文件 | legacy gold 出现题数 |
| --- | ---: |
| 检索算法.md | 16 |
| Chroma与向量库.md | 14 |
| RAG评估.md | 14 |
| 随手记.md | 12 |
| LangGraph补充.md | 4 |

### 2.2 全量治理题集可回答标签分布

| answerability | 数量 |
| --- | ---: |
| answerable | 100 |
| partial | 12 |
| unanswerable | 12 |

### 2.3 题型/拆分/复核状态分布

| 维度 | 分布 |
| --- | --- |
| split | {'legacy': 60, 'dev': 32, 'frozen': 32} |
| query_type | {'keyword': 36, 'paraphrase': 35, 'multi_hop': 16, 'mixed': 13, 'partial': 12, 'unanswerable': 12} |
| legacy_type（原 60 题） | {'keyword': 28, 'semantic': 19, 'both': 13} |
| review_status | {'legacy_unreviewed': 60, 'candidate': 0, 'review_pending': 0, 'human_reviewed': 32, 'machine_reviewed': 32, 'dev_unreviewed': 0, 'rejected': 0} |
| frozen reviewed_by | ['Vilin-G'] |
| frozen reviewed_at | ['2026-12-30'] |
| frozen 复核口径 | ['holistic_32_candidates'] |

### 2.4 来源文档覆盖（治理题集全部 gold）

- 覆盖笔记文档：5/5；未覆盖：无

| 来源文件 | gold 出现题数 |
| --- | ---: |
| 随手记.md | 57 |
| 检索算法.md | 31 |
| Chroma与向量库.md | 21 |
| RAG评估.md | 18 |
| LangGraph补充.md | 5 |

## 3. 词面重合与关键实体审计

### 3.1 按旧标签（legacy_type）分层

| legacy_type | 题数 | query 词覆盖率均值 | 中位数 | zero/low/medium/high | 强/部分/无锚点 | 实体锚点题数 |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| keyword | 28 | 0.322 | 0.268 | 4/14/7/3 | 23/1/4 | 22 (78.6%) |
| semantic | 19 | 0.279 | 0.267 | 2/10/7/0 | 14/3/2 | 14 (73.7%) |
| both | 13 | 0.244 | 0.273 | 3/6/3/1 | 9/1/3 | 9 (69.2%) |

### 3.2 按治理 query_type 分层

| query_type | 题数 | query 词覆盖率均值 | zero/low/medium/high | 强/部分/无锚点 | 实体锚点题数 |
| --- | ---: | ---: | --- | --- | ---: |
| keyword | 36 | 0.328 | 5/16/12/3 | 29/2/5 | 28 |
| paraphrase | 35 | 0.226 | 5/22/8/0 | 24/6/5 | 24 |
| multi_hop | 16 | 0.363 | 1/8/5/2 | 14/1/1 | 14 |
| mixed | 13 | 0.244 | 3/6/3/1 | 9/1/3 | 9 |
| partial | 12 | 0.163 | 2/10/0/0 | 10/0/2 | 10 |
| unanswerable | 12 | 0.000 | 12/0/0/0 | 0/0/12 | 0 |

### 3.3 Legacy 旧标签 × 词面锚点交叉（仅提示）

| legacy_type | strong_lexical_anchor | partial_lexical_anchor | no_lexical_anchor |
| --- | ---: | ---: | ---: |
| keyword | 23 | 1 | 4 |
| semantic | 14 | 3 | 2 |
| both | 9 | 1 | 3 |

- 旧 `semantic` 标签中带强词面锚点的题号（提示，不自动改标签）：q10, q11, q12, q23, q24, q27, q34, q42, q43, q49, q52, q53, q56, q58
- 旧 `semantic` 标签中无词面锚点的题号：q08, q09
- 结论提示：如果旧 `semantic` 题仍大量共享问题词/实体，旧题集对关键词检索存在锚定偏差；但是否语义改写仍需人工判断，且当前离线向量后端本身是词特征哈希，不是语义模型。

## 4. 近重复题审计

- 精确重复 query：未发现
- 近重复阈值：query 字符二元组 Jaccard 或 token Jaccard ≥ `0.6`

| 题号 A | 题号 B | char_bigram_jaccard | token_jaccard | 相似度 |
| --- | --- | ---: | ---: | ---: |
| q45 | q47 | 0.321 | 0.600 | 0.600 |

同模板/同主题相似候选（阈值 `0.4`，低于严格近重复阈值，仅提示 owner 复核）：

| 题号 A | 题号 B | 相似度 |
| --- | --- | ---: |
| q01 | q02 | 0.545 |
| q52 | d14 | 0.529 |
| q05 | q19 | 0.500 |
| q03 | d18 | 0.486 |
| q20 | q45 | 0.400 |
| q20 | q47 | 0.400 |

人工复核关注的主题重叠（非自动判定）：

- `q03, q52`（LangGraph Reducer 定义/合并机制）：两题都围绕 Reducer 的定义与 State 合并机制；词面相似度低，但是否近重复需 owner 结合 gold 判断。
- `q18, q53`（父子索引重复父块处理）：q18 问同属父块的多个子块会出现什么问题，q53 问命中多个子块后如何处理；语义高度相关，需 owner 判断是否保留两题。
- `q01, q02`（BM25 参数默认值/范围模板同构）：仅参数名不同（k1/b），属于同模板近重复候选。
- `q05, q19`（Chroma HNSW 参数作用模板同构）：分别问 M 与 search_ef 的作用，属于同模板近重复候选。
- `q20, q45, q47`（Recall@K / Hit@K / Context Recall 区分）：q45/q47 词面相似度较高；与 q20 共享 Recall@K 主题，需 owner 确认是否合并或保留。
- 说明：近重复检测也是算法提示；低相似度的同主题题（例如同一概念的不同问法）仍需 owner 结合原始 notes 人工判断语义是否重叠。

## 5. 结论与冻结状态

- 原 60 题仍全部保留为 legacy 历史基线（`review_status=legacy_unreviewed`，未重审）；其中可回答标签：{'answerable': 60, 'partial': 0, 'unanswerable': 0}。
- 治理题集全量可回答标签：{'answerable': 100, 'partial': 12, 'unanswerable': 12}（含冻结的新候选）。
- frozen 当前 32 条；review_status：{'human_reviewed': 32}；reviewed_by：['Vilin-G']；reviewed_at：['2026-12-30']；answerability：{'answerable': 16, 'partial': 8, 'unanswerable': 8}。
- owner 确认依据：owner 整体确认：『我大致看过了，没什么问题感觉』；协调者记录为 owner 对 32 道新候选（冻结前为待复核候选）的整体确认，不包括对 legacy 60 的逐题重审。
- dev 当前 32 条（review_status：32 machine_reviewed / 0 dev_unreviewed）；dev 为 worker 基于 notes 构造并通过自动校验的开发集，**不是 owner 人工审核**，只用于迭代与调参，不进入 frozen 最终验收。
- dev/frozen 隔离检查：错误数 0，shared_id=0，shared_gold=0，shared_query=0，最大跨 split query 相似度 0.227273。
- 本次整体确认不包含 legacy 60 的逐题重审；legacy 旧 `semantic` 标签是否需重标仍待 owner 决定。
- 逐题机器可读数据见 `eval/audit/per_question.json`；人工复核表格见 `eval/audit/REVIEW_CHECKLIST.md`；分层检索基线见 `eval/audit/STRATIFIED_BASELINE.md`。
- 冻结后的正式验收基线（离线检索静态规则口径，未运行真实生成模型，不伪造拒答结果）见 `eval/audit/STRATIFIED_BASELINE.md` / `eval/audit/stratified_baseline.json`；冻结记录见 `eval/audit/FREEZE_RECORD.md`。
