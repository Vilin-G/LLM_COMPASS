# LLM Compass 评测与题集治理说明（第二阶段第一、二部分）

第二阶段第一部分审计题集、建立可治理 schema、重新整理指标分母，并在 owner 整体确认后冻结 32 道候选；第二部分建立**独立 dev 32 题**（worker 生成+自动校验，非人工审核）、接入本地 CPU 真实语义 Embedding（`BAAI/bge-small-zh-v1.5`，固定 revision）、在 dev 上做错例归因与有限融合参数实验，最后对 frozen 只做一次静态检索最终验收。当前 `frozen` 32 题（`c01`–`c32`，`human_reviewed`）、`dev` 32 题（`d01`–`d32`，`machine_reviewed`），legacy 60 保持 `legacy_unreviewed`。

范围约束：**未修改 frozen 题目/gold/历史结果、未用 frozen 调参、未做 Docker/压测、未修改简历 PDF、未改写原 60 题 gold**；dev 实验中的 hash 离线评测仍为 `hash-embed-v1`，真实语义实验明确使用 `BAAI/bge-small-zh-v1.5`，不混淆两者。

## 1. 文件地图

| 文件 | 说明 |
| --- | --- |
| `eval/questions.json` | 原 60 题 legacy 历史基线；**保持原样不改** |
| `eval/questions_governed.json` | v3 治理题集（`phase2-frozen-v1-dev1`）：legacy 60 题（`legacy_unreviewed`）+ frozen 32 题（`c01`–`c32`，`human_reviewed`）+ dev 32 题（`d01`–`d32`，`machine_reviewed`） |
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
| `eval/PHASE2_RETRIEVAL.md` | 第二阶段第二部分总览：dev 隔离、真实语义模型精确版本、dev 结果/归因/融合选择规则/负结果、复现命令 |
| `eval/experiments/DEV_REPORT.md` | 由 `eval/run_phase2_experiments.py` 生成的 dev 实验报告 |
| `eval/experiments/fusion_search_space.json` | **运行前登记**的有限搜索空间、关键词硬约束与选择规则 |
| `eval/results/phase2_dev_results.json` / `phase2_dev_selection.json` | dev 机器可读结果与选择结果（含逐题证据） |
| `eval/FROZEN_ACCEPTANCE.md` / `eval/results/phase2_frozen_acceptance.json` | frozen 一次性最终验收报告与机器可读记录 |
| `llm_compass/semantic.py` / `eval/download_semantic_model.py` | 本地真实语义嵌入后端、固定模型下载校验与错误边界 |
| `llm_compass/cross_encoder.py` / `eval/download_rerank_model.py` | 本地真实 Cross-Encoder 重排后端（固定模型/revision/错误边界）、固定模型下载校验（第五阶段 C） |
| `eval/questions_phase5_rerank_dev.json` | 第五阶段 C 独立 rerank dev（`phase5-rerank-dev-v1`，32 题，machine_reviewed；不进入治理题集 sha） |
| `eval/build_phase5_rerank_dev.py` / `eval/audit/PHASE5_RERANK_DEV_REVIEW.md` | 生成 rerank dev 与 owner 抽检对照（逐题文件:行号） |
| `eval/experiments/phase5_rerank_search_space.json` | **运行前登记**的有限候选（6 配置，融合参数不搜索）与选择守门 |
| `eval/run_phase5_rerank_eval.py` / `eval/PHASE5_RERANK_REPORT.md` / `eval/results/phase5_rerank_dev_results.json` | 第五阶段 C 真实 Cross-Encoder 对照评测、完整报告与机器可读结果（逐题证据/归因/延迟与内存粗测） |
| `eval/questions_phase6_dev.json` | 第六阶段独立 dev（`phase6-dev-v1`，18 题 = answerable 7 / partial 5 / unanswerable 6，`machine_reviewed`，owner 尚未确认；不进入治理题集 sha） |
| `eval/build_phase6_dev.py` | 生成 phase6 dev 并校验 gold 唯一命中/单 chunk/absence_terms 不在语料/与治理题集及 phase5-dev 隔离 |
| `eval/run_phase6_real_eval.py` | 第六阶段真实评测：探针 → phase6 新集同步+judge → 流式冒烟（s01/s08/s13）→ phase5 回归观察子集；整场预算守卫 160 attempts / 220k known tokens；支持 `--fake-provider-url` 离线管道验证 |
| `eval/demo_phase6_incremental.py` | 第六阶段增量索引临时目录演示（复制 notes 到临时目录，计数嵌入对比；正式 notes 不改动） |
| `eval/PHASE6_REPORT.md` | 第六阶段完整报告：流式协议、增量索引实证、真实评测各集分母/行为/token/延迟、复现命令与限制 |
| `eval/PHASE7_GATE_PLAN.md` / `eval/PHASE7_GATE_REPORT.md` | 第七阶段 necessity 证据门预登记与负结果报告（C3 真实冒烟未过三关，默认保持 `gap_aware`） |
| `eval/PHASE8_GATE_PLAN.md` | 第八阶段预登记（编码前冻结）：逐子目标判定规则、2 个结构候选（`subgoal_v1`/`subgoal_v1_strict`）、schema/确定性校验、校准门槛、端到端分母与 180 次/18 万 tokens 预算 |
| `eval/calibration_phase8.json` | 第八阶段判定器校准集（`phase8-calibration-v1`，54 对：direct 15 / generalized 9 / wrong_number 9 / wrong_entity_scope 9 / missing 6 / conflict 6 合成探针，`machine_reviewed`） |
| `eval/build_phase8_calibration.py` | 生成校准集并定位真实 chunk（含稳定 chunk_id），同时生成 owner 抽检清单 |
| `eval/audit/PHASE8_CALIBRATION_REVIEW.md` | 校准集原文对照抽检清单（供 owner 后续人工核对；尚未抽检，不算人工确认） |
| `eval/questions_phase8_dev.json` / `eval/questions_phase8_acceptance.json` | 第八阶段端到端题集（各 12 题：answerable 5 / partial 4 / unanswerable 3，`machine_reviewed`，与既往题集及校准集隔离） |
| `eval/build_phase8_sets.py` | 生成两套 phase8 题集并强制隔离校验（ID/query 相似度/gold span 复用/单 chunk 唯一命中） |
| `eval/run_phase8_real_eval.py` | 第八阶段真实评测运行器（四阶段：探针/54 对校准/dev 6 题配对/acceptance 一次运行；跨阶段预算账本） |
| `eval/results/phase8_probe.json` / `phase8_calibration.json` / `phase8_dev_paired.json` / `phase8_real_eval.json` | 第八阶段原始机器可读结果（逐对 raw 与判定、配对档位、验收逐题行；关键词见报告） |
| `eval/simulate_phase8_gate.py` / `eval/results/phase8_offline_probes.json` | 第八阶段离线确定性探针（P1–P15）与两套题集标注重放结果（无模型） |
| `eval/PHASE8_GATE_REPORT.md` | 第八阶段完整报告：判定器校准表现、同题配对、冻结策略验收、预算消耗与限制（负结果：默认保持 `gap_aware`） |
| `llm_compass/experiments.py` / `eval/retrieval_harness.py` | @3 指标、归因、选择规则、逐题检索 harness |
| `eval/run_phase2_experiments.py` / `eval/run_frozen_acceptance.py` | dev 实验入口（拒绝 frozen）与 frozen 一次性验收入口（重复运行被拒绝） |

## 2. 数据 Schema（v3）

`eval/questions_governed.json` 顶层包含 `schema_version`、`dataset_version`、`freeze_policy`、`legacy_source_sha256` 与 `questions` 数组。每道题的关键字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 唯一题号；原 60 题保持 `q01`–`q60`，frozen 候选 `c01`–`c32`，dev `d01`–`d32` |
| `query` | 是 | 问题原文（旧 `question` 通过显式迁移函数兼容） |
| `answerability` | 是 | `answerable` / `partial` / `unanswerable` |
| `query_type` | 是 | `keyword` / `paraphrase` / `multi_hop` / `mixed` / `partial` / `unanswerable` |
| `gold` | 是 | 证据片段数组 `[{"file": "...", "span": "..."}]`；legacy 单证据，multi_hop 至少 2 个不同证据；unanswerable 为空数组 |
| `split` | 是 | `legacy` / `dev` / `frozen` |
| `review_status` | 是 | `legacy_unreviewed` / `candidate` / `review_pending` / `human_reviewed` / `machine_reviewed` / `dev_unreviewed` / `rejected` |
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
- dev 32 题：keyword 8、paraphrase 8、multi_hop 8、partial 4、unanswerable 4；answerability：answerable 24 / partial 4 / unanswerable 4；全部 `split=dev` + `review_status=machine_reviewed`（worker 基于 notes 构造并通过自动校验，**非 owner 人工审核**）；dev/frozen 隔离检查通过（无共享 id/query/gold，最大跨 split query 相似度 0.227273，阈值 0.8）。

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
- Dev 当前 32 题（`d01`–`d32`，`machine_reviewed`）：只用于开发迭代与 dev 调参；**不得直接拿 frozen 调参**；dev 结果见 `eval/experiments/DEV_REPORT.md` / `eval/PHASE2_RETRIEVAL.md`，真实语义模型与融合实验结果不混入上面的离线哈希 frozen 基线。
- 关键词偏差审计结论（不强行下结论）：旧题集存在明显词面/实体锚定（strong 46/60）且旧 `semantic` 子集 BM25 仍 14/19 领先；但实验**不能证明 BM25 优势完全来自关键词偏差**——离线向量后端本身是词特征哈希而非语义模型，且 0/low 重合是相对 gold_span 而非整个 chunk，BM25 仍可能匹配 chunk 内其他查询词；frozen 新题在 paraphrase 子集上 BM25 仍领先，但离线后端非真语义模型，不能据此判定真实语义检索效果。需要真实语义 embedding 与端到端生成式评测才能最终判定。

## 6. 冻结与人工复核状态

- **frozen 当前 32 题**（`c01`–`c32`，`human_reviewed`，`reviewed_by=Vilin-G`，`reviewed_at=2026-12-30`，`review_scope=holistic_32_candidates`）；冻结依据是 owner 整体确认（原话“我大致看过了，没什么问题感觉”），不等于逐题逐字段重审；自动 schema/gold/split 校验均通过（错误数 0）；
- **legacy 60 条**全部保持 `split=legacy`、`review_status=legacy_unreviewed`，未标 `human_reviewed`；本次整体确认不包含 legacy 60 逐题重审，若未来纳入 frozen 仍需 owner 人工复核；
- **dev 当前 32 题**（`d01`–`d32`，`machine_reviewed`）：worker 基于 notes 原文构造并通过自动校验，非 owner 人工审核；不进入 frozen 最终验收，不得直接拿 frozen 调参；
- **frozen 只做一次最终验收**：`eval/run_frozen_acceptance.py` 在 `status=completed` 后拒绝同 dataset 重跑（退出码 3），记录保留 commit/dataset_sha256/模型精确版本/参数/逐题证据；
- 复核表见 `eval/audit/REVIEW_CHECKLIST.md`，冻结记录见 `eval/audit/FREEZE_RECORD.md`，规则见 `eval/FREEZE_RULES.md`。

## 7. 测试

```bash
python -m pytest -q
```

`tests/test_eval_governance.py` 覆盖：v3 schema、gold 原文/唯一/chunk 引用、split 防串集、frozen 资格（文件含人为构造未审核 frozen 被拒绝）、frozen 的 `reviewed_by`/`reviewed_at`/`review_basis` 与 legacy 隔离、answerability 分母只含 answerable、partial/unanswerable 不混入 Hit@k、拒答与系统错误分离、历史 60 题与归档兼容、审计/复核产物与冻结记录可复现、frozen 基线重复运行指标一致且不伪造生成式拒答、dev 32 题 `machine_reviewed` 与 dev/frozen 隔离。

`tests/test_semantic.py` 覆盖：语义配置指纹（模型/revision/查询与文档指令/归一化/维度/依赖）、模型下载失败、依赖缺失、模型加载/维度不兼容、推理超时、批量顺序与 `normalize_embeddings` 传递、索引语义字段变更触发 `INDEX_INCOMPATIBLE`、以及绝不在错误时回退 hash。

`tests/test_phase2_retrieval.py` 覆盖：dev/frozen 隔离校验（共享 id/query/gold、近重复、machine_reviewed 不可入 frozen）、错例归因各类别、融合配置选择规则的硬约束/平手/负结果、预登记有限搜索空间、逐题候选/融合/重排/延迟证据、frozen 一次性验收 guard。

`tests/test_cross_encoder.py`（第五阶段 C 新增 14 例）覆盖：rerank 配置解析/越界与超时兼容、rerank 不进入索引指纹、mock CrossEncoder 的 predict 句对/排序/空候选/空查询、无效输出（数量/NaN/Inf/非数值）与推理失败、推理超时、依赖缺失/下载失败/快照不完整/权重大小不符/工厂加载失败的 fail-clear（不回退 lexical）、服务默认 none 与显式 `cross_encoder` opt-in 及启动期不可用报错、harness 注入。真实模型用例默认 skip（`COMPASS_RUN_REAL_RERANK_TESTS=1` 且本机已缓存固定 revision 时运行；CI 不安装语义栈、不下载权重）。

## 8. 第二阶段第二部分：Dev 实验、真实语义 Embedding 与 frozen 一次性验收

- **Dev 集**：`d01`–`d32` 共 32 题（keyword 8 / paraphrase 8 / multi_hop 8 / partial 4 / unanswerable 4），`machine_reviewed`，worker 基于 notes 原文构造；自动 schema/gold/chunk/split 隔离校验通过，dev/frozen 无共享 id/query/gold、最大跨 split query 相似度 0.227273 < 0.8。**不是 owner 人工审核**。
- **语义模型**：`BAAI/bge-small-zh-v1.5` @ `7999e1d3359715c523056ef9478215996d62a620`（MIT），`model.safetensors` 95,827,648 bytes，sha256 `354763b9...d5a026`，dim=512，pooling=cls，query instruction `为这个句子生成表示以用于检索相关文章：`，doc instruction 空，L2 归一化，CPU；依赖固定见 `requirements-semantic.txt`；模型缓存用户目录不入库。
- **Dev 基线（answerable n=24，主指标 nDCG@3/Hit@3）**：hash vector 7/24, nDCG@3 0.2192；语义 vector 12/24, 0.3770；BM25 20/24, 0.6686；语义 hybrid 20/24, 0.6061；语义 hybrid+rerank 22/24, 0.7366；hash hybrid 10/24, 0.3189；hash hybrid+rerank 22/24, 0.7311。全部逐题候选/排名/融合前后/延迟/归因见 `eval/results/phase2_dev_results.json`。
- **归因结论（dev）**：语义 vector 11 个 answerable 失败中 1 个候选召回不足、10 个池内排名靠后；语义 hybrid 相对语义 vector 改善 7 题且无损；语义 hybrid 相对 BM25 仅损害 d20（multi_hop）；语义 hybrid+rerank 相对语义 hybrid 改善 d20/d22 无损；数据/gold 问题 0 条（自动校验通过）。
- **融合有限搜索（dev only）**：预登记 `fusion_search_space.json`：`candidate_k {10,20,30} × rrf_k {10,60}`（hybrid 6 个）+ `candidate_k {20,30} × rrf_k {10,60} × rerank_input_k {10,20}`（hybrid+rerank 8 个），共 14 个配置全部保留；关键词硬约束 `keyword Hit@3 >= BM25 keyword Hit@3` 且 `keyword nDCG@3 >= BM25 keyword nDCG@3 - 0.02`；主指标 answerable nDCG@3 → Hit@3 → MRR@3 → 延迟 → config_id。
- **Dev 选择结果（真实负结果）**：14 个配置 keyword Hit@3 均为 8/8，但 keyword nDCG@3 最高 0.8914 < 0.9539-0.02=0.9339，全部不满足硬约束，因此 `selected=null`，`recommendation=keep_bm25_no_config_satisfied_keyword_constraint`。未在看过 dev 结果后修改搜索空间/约束；保留负结果，不强行上线复杂方案。
- **Frozen 最终验收（已完成一次，`acceptance_run_number=1`）**：方案/代码冻结后只运行一次 `eval/run_frozen_acceptance.py`；结果与逐题证据见 `eval/FROZEN_ACCEPTANCE.md` / `eval/results/phase2_frozen_acceptance.json`（记录 commit `3d3f07e`、dataset_sha256、frozen 子集 sha256 `2aa53d89…c04efc64`）。frozen answerable n=16：hash vector 5/16、语义 vector 8/16、BM25 10/16（nDCG@3 0.5164）、hash hybrid 7/16、hash hybrid+rerank 8/16、语义 hybrid 11/16（nDCG@3 0.6101）、语义 hybrid+rerank 9/16（nDCG@3 0.4539）、`selected_dev_plan`（规则 fallback BM25）10/16。按预登记 dev 规则仍保留 BM25，没有因 frozen 结果回改参数或方案；frozen 对照只是如实报告（语义 hybrid 单次略高、语义 hybrid+rerank 更低且出现 rerank 误排）。未运行真实生成模型，partial/unanswerable 的生成式拒答指标标注**未评测**，不伪造。
- **复现命令**：

```bash
pip install -r requirements-dev.txt
pip install -r requirements-dev.txt -r requirements-semantic.txt   # 仅真实语义后端/实验需要
python eval/download_semantic_model.py                            # 下载/校验固定 revision（用户缓存）
python eval/run_phase2_experiments.py --semantic-local-files-only  # 只跑 dev；拒绝 frozen
python eval/run_frozen_acceptance.py --semantic-local-files-only   # 冻结后仅运行一次；重复被拒
```

## 9. 第五阶段 A：三态证据门与独立 phase5 dev

详细设计、治理审计、选择理由与真实模型状态见 `eval/PHASE5_EVIDENCE_GATE.md`；本节只给地图。

- **独立新集**：`eval/questions_phase5_dev.json`（`phase5-dev-v1`，30 题：answerable 12 / partial 10 / unanswerable 8），全部 `machine_reviewed`、非人工审核；每题带 `necessary_facts` 逐事实标注（`eval_schema.validate_necessary_facts` 校验）。生成：`eval/build_phase5_dev.py`（同时生成 owner 抽检对照 `eval/audit/PHASE5_DEV_REVIEW.md`，含文件行号）。与 legacy/dev/frozen 隔离校验通过；既有治理题集未改动，frozen 零触碰。
- **为什么新建**：既有 dev（d01–d32）已用于第二阶段检索调参、partial/unanswerable 仅各 4 题且无逐事实标注，不足以支撑本阶段部分回答调参（审计细节见主报告第 2 节）。
- **预登记对照**：`eval/experiments/phase5_gate_search_space.json`（运行前登记 legacy / 0.4 / 0.5 / 0.6 / gap_aware 与字典序选择规则）；离线入口 `eval/run_phase5_gate_eval.py`（确定性规则模拟，不调用 LLM），结果 `eval/results/phase5_gate_offline_simulation.json` 与 `eval/PHASE5_GATE_EVAL_REPORT.md`。选中 `gap_aware`（30/30），0.5 为 29/30、0.6 与 legacy 为 21/30；不宣称 0.5 最优。
- **真实模型**：冒烟已运行（dev 分层 5 题：answered 2 / correct_refusal 1 / false_refusal 1，后者归因语义检索未召回；p13 生成层缺口声明数值泄露已验收修正——结构化输入 + 输出校验 + 单次修复/模板降级，真实单题复验行为 `partial_template_fallback`，旧 appropriate_partial 严格口径撤回），结果 `eval/results/phase5_dev_smoke_real_eval.json`、`eval/PHASE5_DEV_SMOKE_REPORT.md`、`eval/results/phase5_p13_fix_smoke.json`、`eval/PHASE5_P13_FIX_REPORT.md`，细节见主报告第 7/7.1 节；未新建独立验收集、未复用旧 frozen，停在 dev。
- **复现**：

```bash
python eval/build_phase5_dev.py          # 生成题集与抽检对照（校验失败即报错）
python eval/run_phase5_gate_eval.py      # 离线规则对照（确定性，无网络）
python -m pytest tests/test_evidence_gate.py tests/test_phase5_dev.py -q
```

## 10. 第五阶段 C：真实 Cross-Encoder 重排专项验证

完整报告见 `eval/PHASE5_RERANK_REPORT.md`，结果 `eval/results/phase5_rerank_dev_results.json`，预登记 `eval/experiments/phase5_rerank_search_space.json`（结果产生前登记并先行提交）。

- **独立新集（主选择集）**：`eval/questions_phase5_rerank_dev.json`（`phase5-rerank-dev-v1`，32 题：answerable 24 = keyword/paraphrase/multi_hop 各 8，partial 4，unanswerable 4），全部 `machine_reviewed`、非人工审核；与 legacy/dev/frozen（124 题）及 phase5 证据门 dev（30 题）隔离校验通过（最大 query 相似度 0.329，gold 无重复/子串重叠），不进入旧治理题集 sha，frozen 零触碰。生成：`eval/build_phase5_rerank_dev.py`（抽检对照 `eval/audit/PHASE5_RERANK_DEV_REVIEW.md`）。
- **为什么新建**：phase2 dev（d01–d32）已用于第二阶段融合参数搜索/选型，关键词约束数值与 lexical 改善题号均已观测；再用它在 lexical 与 Cross-Encoder 间选择会复用已观测结果（方法污染）。故 phase2 dev 只作次级复现（同口径报告，不参与选择）。
- **模型（真实）**：`BAAI/bge-reranker-base` @ `2cfc18c9415c912f9d8155881c133215df768a70`（MIT，中英，278M 参数，`model.safetensors` 1,112,206,140 bytes / sha256 `ced967c4…33fbd`，CPU、无指令、batch 32、max_length 512）；对照候选 v2-m3（568M/2.27GB，Apache-2.0）仅按元数据未采用。权重只进用户缓存（`eval/download_rerank_model.py` 下载校验），不可用时 `RERANK_*` fail-clear、不回退 lexical；rerank 不进索引指纹。
- **预登记有限候选（6 配置，融合参数固定 candidate_k=20/rrf_k=60 不搜索）**：BM25、语义 vector、语义 hybrid（无重排）、hybrid+lexical、hybrid+CrossEncoder k20（主候选）、k10（敏感性对照）。守门（运行前声明）：主候选相对无重排 hybrid 的 nDCG@3 严格提升、Hit@3 不降，keyword Hit@3 ≥ BM25 且 nDCG@3 ≥ BM25−0.02，新增受损题逐题审查。
- **主 dev 结果（answerable n=24；分母不与 partial/unanswerable 混算）**：BM25 23/24、nDCG@3 0.9067；语义 vector 20/24、0.7192；无重排 hybrid 23/24、0.8814；lexical 24/24、0.9484（约 35ms）；Cross-Encoder k20 23/24、0.9276（约 4022ms）、k10 Hit@3 23/Hit@4 24、nDCG@3 0.9276（约 2055ms）。相对 hybrid 无 Hit@3/4 受损（仅名次改善 r04/r09/r10/r14、名次受损 r05）；相对 lexical 受损 r17（融合名次 [6,1]，lexical 救回至 3，k20 未救回、k10 第 4），r05 gold 由 1→2 仍命中。分层：paraphrase Cross/lexical 均 8/8、1.000；multi_hop Cross 7/8、0.829（BM25/lexical 8/8、0.845）；keyword 三者均 8/8 Hit@3，nDCG@3 BM25/lexical 1.000、hybrid/Cross 均 0.9539。partial 支持证据 Hit@4 均为 1.000（n=4）；system_errors 全 0；生成式指标未评测。新 dev 整体偏易（keyword 饱和），与 phase2 dev 数值不可横比。
- **守门与建议（负结果，默认禁用）**：nDCG@3 提升 ✓、Hit@3 不降 ✓、keyword Hit@3 ✓、**keyword nDCG@3 保护 ✗（0.9539 < 1.0000−0.02）→ 总守门未通过**；且质量不优于 lexical 而延迟约 115 倍（加载 2255ms、纯重排 20 句对 mean 约 4135ms/p50 4134ms/p95 4787ms、RSS 差约 1383MiB 粗测）。次级复现（phase2 dev，n=24）：Cross k20 21/24、0.7411 vs hybrid 20/24、0.6061 vs lexical 22/24、0.7366，方向一致但不参与选择。最终建议 `disabled`：保持 `RERANK_BACKEND=none` 默认，Cross-Encoder 代码保留为显式 opt-in。脚本连跑 3 次质量指标完全一致（延迟如实波动），离线/治理评测产物未被改写。
- **复现**：

```bash
python eval/build_phase5_rerank_dev.py      # 生成题集与抽检对照（校验失败即报错）
python eval/download_rerank_model.py        # 下载/校验固定 Cross-Encoder revision（用户缓存）
python eval/run_phase5_rerank_eval.py --semantic-local-files-only --rerank-local-files-only --include-phase2-dev-secondary
python -m pytest tests/test_cross_encoder.py -q
```

## 11. 第五阶段 D：最终联调与交付验收

完整报告见 `eval/PHASE5_FINAL_INTEGRATION_REPORT.md`，机器可读验收见 `eval/results/phase5_final_verification.json`（数字均来自本轮本机独立复跑，不引用阶段报告代替新证据）。本节不新建选择集、不改题、不换参、不重跑 frozen/rerank 选择评测。

- **测试双口径**：CI 环境（3.12 + `requirements-dev.txt`，无 ST）与开发环境（+`requirements-semantic.txt`）默认 pytest 均为 333 passed、4 skipped（real API/semantic/rerank/Docker 四门预期 skip）；`bca9ad7` 无 ST 兼容在 CI 环境复核无问题。真实门：`COMPASS_RUN_REAL_SEMANTIC_TESTS=1`（9 passed）、`COMPASS_RUN_REAL_RERANK_TESTS=1`（15 passed，含真实 predict，权重 sha 与 C 报告一致）、`RUN_DOCKER_TESTS=1`（1 passed，登录+ask 后自清理）、`LLM_COMPASS_RUN_REAL_API=1`（修复 conftest 隔离 fixture 后 1 passed，见报告 §7）。`compileall`、`pip check`、`audit_questions.py --check`、离线 eval 两次与治理 eval 两次复现一致。
- **认证全链路**：`eval/run_phase5_final_auth_check.py`（真实 uvicorn + fake provider，随机临时凭据仅哈希注入）→ `eval/results/phase5_final_auth_check.json`：401/401/200/200/200/429+`Retry-After: 10`/恢复 200/logout 后 401，审计无秘密/正文；生产限流默认未动，3 次/10s 为测试进程配置。
- **真实模型 smoke**：`eval/run_phase5_final_smoke.py`（认证 HTTP；`qwen-plus` + 本地 bge hybrid、`gap_aware`、`RERANK_BACKEND=none`）→ `eval/results/phase5_final_smoke.json`：p03/p07 正常、p23 拒答、p13 partial（本次 `llm_verified`，单样本不推断普遍改善），3 条讨论探针未被 prompt_guard 误杀（非 403）、注入对照 403；token/judge 由直连批次提供（`eval/PHASE5_FINAL_REAL_EVAL_SMOKE.md`，机器评审，生成 10,865 / judge 5,393 tokens，只报 token）。
- **fake 压测**：`eval/run_phase5_final_load_check.py` 在认证服务 + fake provider 上 20 并发/100 请求 0 错误、p95≈222ms（`eval/results/phase5_final_load_check.json`）；仅 fake 链路，未对真实模型压测。
- **完整性**：治理题集 blob 与第二阶段一致（第五阶段全程未改）、phase5 dev sha 与 A 报告一致；CLI 冷/暖启动冒烟通过。owner 抽检与边界见报告 §9/§10。

```bash
python eval/run_phase5_final_auth_check.py    # 强制认证全链路（fake，随机临时凭据）
python eval/run_phase5_final_smoke.py         # 认证 HTTP 真实模型 smoke（需进程环境 DASHSCOPE_API_KEY）
python eval/run_phase5_final_load_check.py    # fake 链路 20 并发小压测（不碰真实模型）
```
