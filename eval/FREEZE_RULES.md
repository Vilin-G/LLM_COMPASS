# 题集冻结规则（Frozen Split Policy）

本文件定义 LLM_COMPASS 评测题集在第二阶段“评测体系与题集治理”中的拆分、复核与冻结规则。

## 1. Split 定义

| split | 用途 | 可变性 | 当前内容 |
| --- | --- | --- | --- |
| `legacy` | 原 60 题历史基线，用于与第一阶段离线/归档结果对齐 | **不可改写 gold/query**；只读保留 | `q01`–`q60`，60 题 |
| `dev` | 开发迭代集；检索参数/提示词/融合策略只能在这里试验 | 可迭代；**worker 生成题必须标 `machine_reviewed` 或 `dev_unreviewed`，不得冒充 `human_reviewed`** | **32 题**（`d01`–`d32`，`machine_reviewed`，worker 基于 notes 原文构造+自动校验；非 owner 人工审核） |
| `frozen` | 最终验收集；只在验收时运行，不参与调参 | **冻结后不可改题、改 gold、改标签** | **32 题**（`c01`–`c32`，`phase2-frozen-v1`，owner `Vilin-G` 于 2026-12-30 整体确认） |

## 2. 冻结前置条件

一条题目只有同时满足以下条件才允许进入 `frozen`：

1. `review_status == "human_reviewed"`；
2. `reviewed_by` 为非空字符串（由 owner 填写，例如 `owner`）；
3. `split` 改为 `frozen`；并记录复核日期 `reviewed_at` 与确认依据 `review_basis`（本次为整体确认，非逐题逐字段重审）；
4. 通过 `validate_governed_questions` 与 `validate_split_leakage`：
   - `gold` 片段逐字存在于 notes 原文，且仅出现在一篇笔记、一个 chunk 内；
   - `answerable` 至少有 1 个 gold；`multi_hop` 至少 2 个不同 gold 片段；
   - `partial` 有支持已覆盖部分的 gold、`missing_aspects` 和非空 `answerability_basis`；
   - `unanswerable` 没有 gold、有非空 `answerability_basis`；如填写 `absence_terms`，这些词必须确实不在 notes 中出现；
   - 与其它 split 不存在相同 id/query/gold，也不存在超过阈值的近重复 query。

**未经 owner 人工确认的题（`review_pending` / `candidate` / `legacy_unreviewed`）不得标为 `human_reviewed`，也不得计入 frozen 指标。** worker 自动校验通过不等于 owner 人工审核。

## 3. 冻结后的使用规则

1. **检索参数只能在 `dev` 调**：chunk_size、chunk_overlap、candidate_k、rrf_k、reranker、prompt、embedding 选型等，不得用 frozen 的结果反复调整；`eval/run_phase2_experiments.py` 直接拒绝非 dev split。
2. **`frozen` 只用于最终验收**：冻结后运行一次或有限次正式验收，报告固定版本（commit、dataset_sha256、embedding 后端/模型版本、参数）。
3. **不得根据 frozen 结果反复改题或调参**：若 frozen 暴露了题目问题，记录为失败并记录原因；需要修改时必须创建新的数据集版本（递增 `dataset_version`），从 `dev` 重新走复核流程，旧 frozen 保留为历史版本，不得在原版本上原地改题后继续声称同一验收结果。`eval/run_frozen_acceptance.py` 的 `status=completed` 记录会拒绝同一 dataset 再次运行（退出码 3）。
4. **不得把 frozen 与 dev 混合统计**：报告必须分别列出 split 与分母；`legacy` 继续作为历史基线单独展示。
5. **不可回答/部分可回答的标签不得因检索未命中而改**：必须有基于 notes 原文的内容依据（`answerability_basis` / `absence_terms` / `missing_aspects`）；若检索未命中但 notes 实际有答案，应归为检索失败而不是 unanswerable。
6. **dev/frozen 隔离检查**：`validate_dev_frozen_isolation` 逐项检查无共享 id、无完全相同 query、无共享 gold (file, span)、跨 split query 近重复 < 0.8、dev 不得为 `human_reviewed` 且不可通过 `can_enter_frozen`；结果写入审计/实验报告，并由 pytest 覆盖。

## 4. 数据版本与历史兼容

- `eval/questions.json` 是原 60 题历史文件，**不得修改**；`legacy` 条目在治理题集中的投影必须与它逐字段一致（测试校验）。
- `eval/questions_governed.json` 是 v3 治理数据格式；`dataset_version` 与 `dataset_sha256` 记录在审计报告中。任何修改（包括复核状态、split、gold）都应提交 git 并重新生成审计产物。
- `eval/questions.json` 的 60 题历史结果（`eval/results/offline_eval.json`、`eval/REPORT.md` 与旧 30 题归档）保持只读；新的分层基线输出在 `eval/audit/STRATIFIED_BASELINE.md` / `stratified_baseline.json`，并自动核对 legacy 指标与归档一致。

## 5. 当前状态（诚实声明）

- frozen 题目数：**32** 条（`c01`–`c32`；`answerable` 16、`partial` 8、`unanswerable` 8；`paraphrase` 8、`multi_hop` 8、`partial` 8、`unanswerable` 8）；
- owner 复核记录：`review_status=human_reviewed`、`reviewed_by=Vilin-G`、`reviewed_at=2026-12-30`、`review_scope=holistic_32_candidates`；确认依据为 owner 整体确认（“我大致看过了，没什么问题感觉”），**不等于逐题逐字段重审**，**不包括 legacy 60 的逐题重审**；
- 数据版本：`phase2-frozen-v1`；冻结记录见 `eval/audit/FREEZE_RECORD.md`，正式检索基线见 `eval/audit/STRATIFIED_BASELINE.md` 与 `eval/audit/stratified_baseline.json`；
- `dev` 当前 32 条（`d01`–`d32`，`phase2-frozen-v1-dev1`）：worker 基于 notes 原文构造并通过自动 schema/gold/chunk/split 隔离校验，`review_status=machine_reviewed`、`review_scope=dev_worker_generated`，**不是 owner 人工审核**，不进入 frozen 最终验收；只用于开发迭代与调参（如融合参数实验，见 `eval/experiments/fusion_search_space.json`），**不得直接拿 frozen 调参**；
- legacy 60 条全部保留为历史基线（`split=legacy`、`review_status=legacy_unreviewed`，未标 `human_reviewed`）；如未来要将 legacy 纳入 frozen，同样需要 owner 人工复核并修改复核状态；
- 正式 frozen 基线目前是**离线检索静态规则口径**（`hash-embed-v1`），不运行 LLM grade/生成；partial/unanswerable 的生成式拒答指标标为“未评测”，不伪造；系统错误单独统计；第二阶段第二部分的真实语义 Embedding 只在 dev 上选型/调参，并在方案冻结后对 frozen 做**一次**静态检索最终验收（`eval/FROZEN_ACCEPTANCE.md` / `eval/results/phase2_frozen_acceptance.json`），同样不运行生成模型；
- frozen 一次性最终验收状态：`status=completed`、`acceptance_run_number=1`（记录代码 commit `3d3f07e`、dataset_sha256 `95a90b18…917250`、frozen 子集 sha256 `2aa53d89…c04efc64`）；同 dataset 再次运行 `eval/run_frozen_acceptance.py` 会被 guard 拒绝（退出码 3）；验收结果见 `eval/FROZEN_ACCEPTANCE.md`；
- 除上述 32 条外，不存在其它已人工确认或冻结的题目。

## 6. 复核操作

1. 打开 `eval/audit/REVIEW_CHECKLIST.md` 或 `eval/audit/review_checklist.json`，逐题核对 query、建议 query_type、建议 answerability、建议 gold 与 notes 原文行号、以及 partial/unanswerable 的依据；
2. 与 notes 原文确认后，编辑 `eval/questions_governed.json`：
   - 拒绝：可保留在 `dev` 并标 `rejected`（不参与指标）；
   - 接受进入验收：设置 `review_status="human_reviewed"`、`reviewed_by="<owner>"`、`reviewed_at="YYYY-MM-DD"`、`review_basis`、`split="frozen"`；
3. 运行：

```bash
python eval/audit_questions.py
python eval/run_governance_eval.py
python -m pytest -q
```

4. 提交新的 dataset 版本并记录 commit hash 与 dataset_sha256；之后 frozen 只用于最终验收。
5. 冻结后若发现题目问题，不得在原 `frozen` 上原地改题或调参后继续声称同一验收结果；必须递增 `dataset_version`，从 `dev` 重新复核，旧 frozen 保留为历史版本。
