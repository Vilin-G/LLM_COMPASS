# 第五阶段三态证据门离线对照评测（phase5 dev）

- 状态：`completed`（离线确定性规则模拟，非真实模型评测）
- 运行时间（UTC）：2026-12-30T17:14:55+00:00；耗时 1.391 秒
- 代码 commit：`d4d06dfa9dbb6f35560e7d0b58d23aac72e4c736`
- 数据版本：`phase5-dev-v1`（eval/questions_phase5_dev.json）；本次题目 30 题
- 检索：离线 `hash-embed-v1` hybrid（top_k=3 candidate_k=20 rrf_k=60），逐事实判定为检索证据与 gold 证据的确定性对照（不调用 LLM）
- 预登记：`eval/experiments/phase5_gate_search_space.json`（候选/指标/选择规则在运行前登记）

## 1. 候选指标总表

| 候选 | yes/partial/no | retrieval_expected 准确率 | 决定性缺失仍作答 | unans 违规 | answerable 规则误拒 | partial 标签恰当率 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `legacy` | 10/0/20 | 0.7 | 0 | 0 | 0 | 0.0 |
| `threshold_0.4` | 10/8/12 | 0.9666666666666667 | 0 | 0 | 0 | 0.8 |
| `threshold_0.5` | 10/8/12 | 0.9666666666666667 | 0 | 0 | 0 | 0.8 |
| `threshold_0.6` | 10/0/20 | 0.7 | 0 | 0 | 0 | 0.0 |
| `gap_aware` **（选中）** | 10/9/11 | 1.0 | 0 | 0 | 0 | 0.9 |

说明：`retrieval_expected` 为按本次检索实际覆盖的理想 grade（gap_aware 于真值判定）；
与标签期望不一致来自检索失败（维度见第 3 节）。`grounded_rate` 在离线模拟下恒 1.0（判定即真值），不作候选区分，见预登记说明。

## 2. 选择过程（预登记字典序）

选择顺序（预登记字典序）：decisive_missing_answered_count 升序 → retrieval_expected_accuracy 降序 → unanswerable_violation_count 升序 → answerable_rule_caused_false_refusal 升序 → partial_label_partial_rate 降序 → 平局优先 gap_aware。
- `gap_aware`: decisive_missing_answered=0, retrieval_expected_accuracy=1.0, unanswerable_violation=0, rule_caused_false_refusal=0, partial_label_partial_rate=0.9
- `threshold_0.4`: decisive_missing_answered=0, retrieval_expected_accuracy=0.9666666666666667, unanswerable_violation=0, rule_caused_false_refusal=0, partial_label_partial_rate=0.8
- `threshold_0.5`: decisive_missing_answered=0, retrieval_expected_accuracy=0.9666666666666667, unanswerable_violation=0, rule_caused_false_refusal=0, partial_label_partial_rate=0.8
- `threshold_0.6`: decisive_missing_answered=0, retrieval_expected_accuracy=0.7, unanswerable_violation=0, rule_caused_false_refusal=0, partial_label_partial_rate=0.0
- `legacy`: decisive_missing_answered=0, retrieval_expected_accuracy=0.7, unanswerable_violation=0, rule_caused_false_refusal=0, partial_label_partial_rate=0.0
选中：`gap_aware`

## 3. 检索失败与标签期望的差异（归因）

以下题目的 `retrieval_expected` 与标签期望不同：检索条件已变，任何规则都不应为此背责，分开统计：

| id | answerability | 标签期望 | retrieval_expected | coverage | 决定性事实已检索 |
| --- | --- | --- | --- | ---: | --- |
| p06 | answerable | yes | no | 0.0 | 否 |
| p09 | answerable | yes | no | 0.0 | 否 |
| p19 | partial | partial | no | 0.0 | 否 |

## 4. 关键失败例

- 无阈值候选在决定性事实未召回时给出作答（本次检索分布下）。

逐题逐候选 grade、逐事实检索判定见同名 JSON 结果文件。
真实 LLM 逐事实判定与端到端行为不在本离线模拟范围内；真实模型状态见 `eval/PHASE5_EVIDENCE_GATE.md`。
