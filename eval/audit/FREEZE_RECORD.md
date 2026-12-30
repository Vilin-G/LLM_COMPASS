# 题集冻结记录（Freeze Record）

- 数据版本：`phase2-frozen-v1`
- dataset_sha256：`dbbe56d7c0a0603d184963976426b8c4489005ba431a9a4a4f536c91be4d5cd1`
- 冻结题数：**32**（c01, c02, c03, c04, c05, c06, c07, c08, c09, c10, c11, c12, c13, c14, c15, c16, c17, c18, c19, c20, c21, c22, c23, c24, c25, c26, c27, c28, c29, c30, c31, c32）
- 可回答标签分布：{'answerable': 16, 'partial': 8, 'unanswerable': 8}
- 题型分布：{'keyword': 0, 'paraphrase': 8, 'multi_hop': 8, 'mixed': 0, 'partial': 8, 'unanswerable': 8}
- review_status 分布：{'human_reviewed': 32}
- reviewed_by：['Vilin-G']
- reviewed_at：['2026-12-30']
- review_scope：['holistic_32_candidates']
- 整体确认依据：owner 整体确认：『我大致看过了，没什么问题感觉』；协调者记录为 owner 对 32 道新候选（冻结前为待复核候选）的整体确认，不包括对 legacy 60 的逐题重审。
- 确认范围：仅 `c01`–`c32` 新候选，属于 owner 整体确认（holistic confirmation），不等同于逐题逐字段人工重审；不包含 legacy 60 的逐题重审。
- 自动校验证据：schema/gold 原文/chunk 校验错误数 0，split 隔离校验错误数 0；自动校验只作冻结前技术前置，不替代 owner 人工确认。
- legacy 状态：60 条全部保持 `split=legacy`、`review_status=legacy_unreviewed`，未标 `human_reviewed`。
- dev 状态：当前 0 条（为空）；后续参数/策略调优需另建新的开发集，不得拿 frozen 调参。
- 冻结后使用规则：frozen 只用于最终验收；每次验收报告记录 commit、dataset_sha256、嵌入后端/模型版本与固定参数；不得根据 frozen 结果反复改题或调参。
- 指标口径边界：当前离线基线仅覆盖检索静态规则（`hash-embed-v1`），不运行 LLM grade/生成；partial/unanswerable 的生成式拒答结果标注“未评测”，不伪造。
- 相关产物：`eval/audit/REVIEW_CHECKLIST.md`、`eval/audit/review_checklist.json`、`eval/audit/per_question.json`、`eval/audit/STRATIFIED_BASELINE.md`、`eval/audit/stratified_baseline.json`。
