# LLM Compass 评测与题集治理说明（第二阶段第一部分）

本阶段目标不是提升检索分数，而是审计题集、建立可治理的数据 schema、重新整理指标分母，并在 owner 整体确认后冻结 32 道新候选、生成正式验收基线。当前 `frozen` 32 题（`c01`–`c32`），`dev` 为空，legacy 60 保持 `legacy_unreviewed`。

范围约束：**未调整 RRF 参数、未更换 embedding（仍为离线 `hash-embed-v1`）、未做 Docker/压测、未修改简历 PDF、未改写原 60 题 gold**。

## 1. 文件地图

| 文件 | 说明 |
| --- | --- |
| `eval/questions.json` | 原 60 题 legacy 历史基线；**保持原样不改** |
| `eval/questions_governed.json` | v3 治理题集（`phase2-frozen-v1`）：legacy 60 题（`legacy_unreviewed`）+ frozen 32 题（`c01`–`c32`，`human_reviewed`）；`dev` 当前 0 题 |
| `llm_compass/eval_schema.py` | v3 schema 常量、迁移/兼容、gold/chunk 校验、split 防串集、冻结资格校验 |
| `llm_compass/audit.py` | 可复现题集审计：分词口径、词面/实体重合、近重复、溯源、报告渲染 |
| `llm_compass/evaluation.py` | 原 Hit/MRR/nDCG 函数保持兼容；新增 answerability 分母、多证据排名、拒答/系统错误分离指标 |
| `eval/audit_questions.py` | 生成逐题审计数据、审计报告、owner 复核清单（支持 `--check`） |
| `eval/run_governance_eval.py` | 在治理题集上重跑四路离线检索，按题型/来源/词重合/实体分层，输出分层基线 |
| `eval/audit/per_question.json` | 机器可读逐题审计数据（含 gold 行号/字符偏移、词面/实体指标、近重复、校验状态） |
| `eval/audit/AUDIT_REPORT.md` | 题集审计汇总报告 |
| `eval/audit/REVIEW_CHECKLIST.md` | 给 owner 的简明人工复核表格（query/建议类型/建议 answerability/gold 溯源/复核状态） |
| `eval/audit/review_checklist.json` | 复核清单机器可读版本 |
| `eval/audit/FREEZE_RECORD.md` | 冻结记录（数据版本、dataset_sha256、reviewed_by/at、整体确认依据、legacy/dev 状态、指标口径边界；由审计脚本生成并纳入 `--check`） |
| `eval/audit/stratified_baseline.json` | 分层检索基线机器可读结果（含 answerability 分母与 system_error 字段） |
| `eval/audit/STRATIFIED_BASELINE.md` | 分层基线报告与 BM25 关键词偏差审计结论 |
| `eval/FREEZE_RULES.md` | legacy/dev/frozen 拆分、冻结前置条件与冻结后使用规则 |
| `eval/REPORT.md` / `eval/results/offline_eval.json` | 原 `run_eval.py` 的 60 题历史离线基线（保留，新基线与它核对一致） |

## 2. 数据 Schema（v3）

`eval/questions_governed.json` 顶层包含 `schema_version`、`dataset_version`、`freeze_policy`、`legacy_source_sha256` 与 `questions` 数组。每道题的关键字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 唯一题号；原 60 题保持 `q01`–`q60`，新候选 `c01`–`c32` |
| `query` | 是 | 问题原文（旧 `question` 通过显式迁移函数兼容） |
| `answerability` | 是 | `answerable` / `partial` / `unanswerable` |
| `query_type` | 是 | `keyword` / `paraphrase` / `multi_hop` / `mixed` / `partial` / `unanswerable` |
| `gold` | 是 | 证据片段数组 `[{"file": "...", "span": "..."}]`；legacy 单证据，multi_hop 至少 2 个不同证据；unanswerable 为空数组 |
| `split` | 是 | `legacy` / `dev` / `frozen` |
| `review_status` | 是 | `legacy_unreviewed` / `candidate` / `review_pending` / `human_reviewed` / `rejected` |
| `reference_answer` | 否 | 参考答案（候选提供；legacy 未补写） |
| `answerability_basis` | partial/unanswerable 必填 | 基于 notes 原文的内容依据，不能是“检索没命中” |
| `missing_aspects` | partial 必填 | notes 未覆盖、无法回答的部分列表 |
| `absence_terms` | 否 | unanswerable/partial 的缺失证据词列表；校验时要求这些词确实不出现在 notes 中 |
| `expected_behavior` | 否 | `answer` / `partial_answer` / `refuse`，若填写必须与 answerability 一致 |
| `legacy_type` | legacy 必填 | 旧标签 `keyword` / `semantic` / `both`，保留以便历史对比 |
| `reviewed_by` | human_reviewed 必填 | owner 人工确认者；worker 自动检查不得填写伪造值 |
| `reviewed_at` | 本次冻结记录字段 | 复核日期（`YYYY-MM-DD`）；如填写必须是合法日期格式 |
| `review_basis` | 本次冻结记录字段 | 确认依据；本次为 owner 整体确认，并明确不含 legacy 60 逐题重审 |

兼容性说明：

- 旧 `eval/questions.json` 字段（`question` / `gold_file` / `gold_span` / `type`）继续由原 `llm_compass.evaluation.load_questions` 与 `eval/run_eval.py` 使用，行为不变；
- `normalize_governed_item` 可把旧格式显式迁移为 v3（`type`→`legacy_type`，`question`→`query`，`gold_file/span`→`gold`，默认 `answerability=answerable`、`split=legacy`）；
- `project_legacy_questions` 把治理题集中的 legacy 60 题还原为旧格式；分层基线脚本会自动核对它和 `eval/questions.json` 完全一致；
- `legacy` 的旧 `semantic` 标签迁移为 `query_type=paraphrase` 只是字段映射，**不代表已验证其语义属性**；审计报告会明确提示需 owner 复核。

## 3. 可复现审计口径

审计由 `eval/audit_questions.py` 生成，无时间戳等随机因素，支持 `--check` 校验已提交产物：

- **中文分词**：`jieba.lcut(lower(文本))`，保留含字母/数字/中文 token，去掉标点空白与 `llm_compass.retrieval` 共用停用词表；与检索 `content_tokens` 同一口径；
- **关键实体**：在 content tokens 基础上，ASCII 技术标识符/数字（`[a-z][a-z0-9_.+-]*` 或数字）计为实体；中文保留 `jieba.posseg` 词性以 `n/vn/eng` 开头且长度 ≥2 的 token；
- **词面重合**：`query_token_coverage = |query ∩ gold| / |query|`、`gold_token_coverage`、`token_jaccard`、`char_bigram_jaccard`、`key_entity_recall`、`query_entity_coverage`；
- **重合桶**：`zero`（0）、`low`（0~0.34）、`medium`（0.34~0.67）、`high`（≥0.67）；
- **近重复**：归一化 query 的字符二元组 Jaccard 或 token Jaccard ≥ 0.60 报严格近重复；≥0.40 且低于 0.60 报同模板/同主题候选；另附人工关注的主题重叠 (q03/q52、q18/q53、q01/q02、q05/q19、q20/q45/q47)；
- **重要边界**：算法指标只是提示，**不能自动宣称某题是语义题**；是否语义/是否可回答/是否近重复均需 owner 人工复核。审计还发现 0/low 重合是相对 `gold_span` 计算，而非整个 chunk/来源文件。

当前审计摘要：

- 原 60 题：`keyword` 28 / `semantic` 19 / `both` 13；全部 `answerable`；覆盖 5/5 篇笔记（检索算法 16、Chroma 14、RAG评估 14、随手记 12、LangGraph补充 4）；
- 旧 `semantic` 19 题中 14 题仍带强词面锚点（实体重合或 query 词覆盖 ≥0.5），仅 q08/q09 无词面锚点；旧题集整体 `query_token_coverage` 均值约 0.291；
- 严格近重复阈值下发现 q45/q47；同模板/同主题候选与人工关注项见 `AUDIT_REPORT.md`；
- 新候选 32 题：paraphrase 8、multi_hop 8、unanswerable 8、partial 8；全部 `frozen` + `human_reviewed`（`reviewed_by=Vilin-G`、`reviewed_at=2026-12-30`、整体确认）；`dev` 当前 0 题。

## 4. 指标分母与拒答/系统错误分离

`llm_compass/evaluation.py` 保留原 `rank_metrics` / `summarize_rows`（历史 60 题兼容），新增：

- **检索分母**：`summarize_governed_rows` 只把 `answerability=answerable` 且检索未发生系统故障的题计入 Hit@3/Hit@4/MRR/nDCG；`partial` 与 `unanswerable` 不进入 Hit@k 分母。
- **多跳题**：`rank_governed_item` 要求所有 gold 证据都出现在 top-k；complete rank 取各证据首次命中名次的最大值，同时输出 `evidence_recall_at_3/4`；单证据题与旧 `rank_in` 等价。
- **partial**：单独报告支持证据 Hit@4 与 support recall@4（**不是 Hit@k**）；可选 outcome 统计 `partial_answer`（适当回答）、`semantic_refusal`（误拒/过度拒答）、`answered`（可能过度声称）、`system_error`。
- **unanswerable**：不进入 Hit@k；单独统计 `correct_refusal`（语义拒答）、`incorrect_answer`（错误作答）、`system_error`；`correct_refusal_rate` 的分母排除 system_error。
- **answerable 结果**：可选 outcome 统计 `false_refusal`（误拒）并与 `system_error` 分开。
- **系统故障 vs 语义拒答**：`classify_evaluation_outcome` 把 `INSUFFICIENT_EVIDENCE` / `NO_RETRIEVAL_RESULT` / `EMPTY_KNOWLEDGE_BASE` 归为语义拒答；把配置/索引/模型/嵌入错误、超时、限流、未知非 OK code 归为 `system_error`，单独计入 `system_errors.by_code`，排除在检索分母与语义拒答分母之外。
- **未伪造结果**：离线检索基线不运行 LLM grade/生成，所以 unanswerable 的“正确拒答率”显示为“未评测”，不伪造；指标函数已由 pytest 覆盖，未来端到端评测可直接使用。

## 5. 分层基线结果与关键词偏差审计

命令：

```bash
python eval/audit_questions.py
python eval/run_governance_eval.py
```

`STRATIFIED_BASELINE.md` 输出：

- Legacy 60 题在 answerable 分母下的四路结果与第一阶段离线结果完全一致：vector Hit@3 38/60、BM25 54/60、hybrid 48/60、hybrid+rerank 50/60；脚本自动核对 `eval/results/offline_eval.json` 一致。
- 分层维度：旧标签/新题型、来源文档、词面重合桶（zero/low/medium/high）、实体锚点、legacy 类型 × 重合桶。
- Frozen 32 题（owner 整体确认，正式验收静态检索基线）：answerable 16 题（paraphrase 8 + multi_hop 8）参与 Hit@3/4、MRR、nDCG；partial 8 题单独报告支持证据 Hit@4/recall@4（**不是 Hit@k**）；unanswerable 8 题不进入 Hit@k。四路离线结果（answerable 分母 16）：vector Hit@3 5/16、Hit@4 7/16、MRR 0.3438、nDCG 0.3663；BM25 10/16、11/16、0.4948、0.5433；hybrid 7/16、9/16、0.3958、0.4370；hybrid+rerank 8/16、11/16、0.4427、0.5034。
- 拒答/系统错误边界：该基线仅运行离线检索（`hash-embed-v1`），不运行 LLM grade/生成；partial/unanswerable 的生成式拒答/处理结果明确标注“未评测”，**不伪造**；`system_errors` 单独统计（本次 0 条），不混入语义拒答分母或检索分母。
- Dev 当前为空：后续调参/提示词/检索参数优化需另建开发集，**不得直接拿 frozen 调参**。
- 关键词偏差审计结论（不强行下结论）：旧题集存在明显词面/实体锚定（strong 46/60）且旧 `semantic` 子集 BM25 仍 14/19 领先；但实验**不能证明 BM25 优势完全来自关键词偏差**——离线向量后端本身是词特征哈希而非语义模型，且 0/low 重合是相对 gold_span 而非整个 chunk，BM25 仍可能匹配 chunk 内其他查询词；frozen 新题在 paraphrase 子集上 BM25 仍领先，但离线后端非真语义模型，不能据此判定真实语义检索效果。需要真实语义 embedding 与端到端生成式评测才能最终判定。

## 6. 冻结与人工复核状态

- **frozen 当前 32 题**（`c01`–`c32`，`human_reviewed`，`reviewed_by=Vilin-G`，`reviewed_at=2026-12-30`，`review_scope=holistic_32_candidates`）；冻结依据是 owner 整体确认（原话“我大致看过了，没什么问题感觉”），不等于逐题逐字段重审；自动 schema/gold/split 校验均通过（错误数 0）；
- **legacy 60 条**全部保持 `split=legacy`、`review_status=legacy_unreviewed`，未标 `human_reviewed`；本次整体确认不包含 legacy 60 逐题重审，若未来纳入 frozen 仍需 owner 人工复核；
- **dev 当前 0 题**：32 道候选已全部转入 frozen；后续开发迭代必须另建开发集，不得直接拿 frozen 调参；
- 复核表见 `eval/audit/REVIEW_CHECKLIST.md`，冻结记录见 `eval/audit/FREEZE_RECORD.md`，规则见 `eval/FREEZE_RULES.md`。

## 7. 测试

```bash
python -m pytest -q
```

`tests/test_eval_governance.py` 覆盖：v3 schema、gold 原文/唯一/chunk 引用、split 防串集、frozen 资格（文件含人为构造未审核 frozen 被拒绝）、frozen 的 `reviewed_by`/`reviewed_at`/`review_basis` 与 legacy 隔离、answerability 分母只含 answerable、partial/unanswerable 不混入 Hit@k、拒答与系统错误分离、历史 60 题与归档兼容、审计/复核产物与冻结记录可复现、frozen 基线重复运行指标一致且不伪造生成式拒答。
