# 第七阶段预登记计划：证据门必要性与部分问题过度拒答优化

状态：预登记（本文件在产生任何引导实现选择的真实评测结果之前提交）。
基线：`401b6dc`（本地 `main`，含已验收第六阶段）。本阶段在专用工作树
`phase7-evidence-gate`（分支 `Vilin-G/phase7-evidence-gate`）实施。
模型口径（真实评测，如运行）：生成 qwen-plus、judge qwen-max 固定 rubric、
本地 BGE 检索，temperature 0、顺序执行（与第四至六阶段一致）。

## 0. 根因复核（先于一切调参；证据来自 phase6 报告与真实结果 JSON）

数据源：`eval/PHASE6_REPORT.md` §5.1、`eval/results/phase6_real_eval.json`
（`sets.phase6_dev.rows` 中 s08–s12 的 `evidence_gate.fact_judgments`）。
复核结论（逐题原文 gold 均已进入 top-3，拒答不是检索失败）：

| 题 | coverage | 事实判定（verdict / is_critical / is_decisive） | grade |
| --- | ---: | --- | --- |
| s08 | 0.5 | supported/T/T；missing/T/**T** | no（误拒） |
| s09 | 0.667 | supported/T/T；supported/T/F；missing/T/F | partial |
| s10 | 0.5 | supported/T/T；missing/T/**T** | no（误拒） |
| s11 | 0.5 | supported/T/T；missing/T/**T** | no（误拒） |
| s12 | 0.5 | supported/T/T；missing/T/**F** | partial |

机制（代码复核 `llm_compass/evidence_gate.py` 在基线 `401b6dc`）：

1. **三处语义不一致（根因）**：题集标注口径（`eval_schema.validate_necessary_facts`）
   要求每题恰好 1 条 decisive 且 partial 的 decisive 必须 supported；
   运行时 grade prompt 却写“每题至少标 1 条”，并把 `is_decisive` 定义为
   “问题成立的关键结论”——合取式两子问题时，模型自然把每个子问题的事实
   都标 decisive（至少 1 条、可以多条）；而 `gap_aware` 规则要求**全部**
   decisive 事实 supported。于是 s08/s10/s11 两条子问题各标一条 decisive，
   缺失子问题的 decisive 未支持 ⇒ 全拒答；s12 模型恰好把缺失项标为非
   decisive ⇒ partial。计数（0.5）相同、判定不同，差异全在 decisive 标记上，
   coverage 本身不是 `gap_aware` 的决策输入（除全支持判 yes 外）。
2. **事实必要性在聚合中丢失**：prompt 把所有事实默认 `is_critical=true`
   （五题全部如此），从不区分核心子目标 / 支撑细节 / 背景；一次证伪：
   s09 的 0.667 也不是因为有 2 supported 才放行，而是因为缺失项被标为
   非 decisive。规则只看 decisive 的全称合取，不看“至少一个核心子目标
   已有据”。
3. **判定方差是促成因素而非唯一原因**：第六阶段报告 §3 记录 s08 流式
   冒烟同题得到 partial、同步评测得到 no——两次运行 decisive 标记不同
   （temperature=0 仍有运行间方差）。方差能解释 s08 的两次结果，却不能
   解释规则为何对标记如此敏感；敏感性的来源是第 1 点的设计矛盾。
   因此本阶段不以“重跑碰运气”冒充优化，也不拿单次运行冒充确定性。
4. gap 分类“所有缺失等价”：`gaps` 只列文本；missing 与 conflict、
   核心子目标缺失与支撑细节缺失在决策层没有分级（conflict 仅对 decisive
   有否决作用）。prompt 与规则另有一处张力：prompt 称 decisive=“缺失它
   回答就会误导或无意义”，却允许标多条，规则随即把每一条都当成这种
   “全题否决项”。

根因一句话：**问题焦点（多个可独立作答的子目标）被压进单个布尔
`is_decisive` 并取全称合取，prompt（至少 1 条）、题集口径（恰好 1 条）、
规则（全部须支持）三方矛盾，使“一个子目标有据、另一个子目标缺失”的
标准 partial 形态被结构性误拒。**

## 1. 治理与隔离（先于实现）

- 新建两套题集（均基于 notes 原文、gold span 可定位、单 chunk 唯一命中）：
  - `phase7-dev-v1`（`eval/questions_phase7_dev.json`）：开发集，用于离线
    模拟选择策略与 ≤5 题真实冒烟。固定分母 **12 题：answerable 4 /
    partial 5 / unanswerable 3**。partial 子类：非核心缺失 2 题、缺关键
    数字/对象/时间/因果之一 3 题。
  - `phase7-acceptance-v1`（`eval/questions_phase7_acceptance.json`）：
    独立验收集，策略冻结后只运行一次、不参与任何候选选择。固定分母
    **12 题：answerable 4 / partial 5 / unanswerable 3**（子类划分同上）。
- 两套均为 worker 构造、`review_status=machine_reviewed`、待 owner 证据
  抽检；不冒充人工审核，不进入 frozen。
- 隔离检查（构建器强制）：ID 与 phase2 治理集 / phase5-dev /
  phase5-rerank-dev / phase6-dev 不相交；与上述全部题集及两套 phase7
  题集互查 query 相似度 < 0.8（`query_similarity`，沿用既有口径）；
  gold span 与既有题集已用 span 不复用（精确文本不重合），dev 与
  acceptance 之间亦不复用 span。
- phase6 的 s08/s10/s11 错误样本**只作固定回归观察的机制证据**（§0），
  不作为候选调参样例、不混入新 dev/acceptance 分母；不得修改、调参或
  重跑任何 frozen 集。
- 语料内不存在针对同一事实的真冲突证据（已核：notes 无两处对同一对象
  给出互斥数值的段落）——冲突证据覆盖改用离线确定性探针（合成双证据
  块冲突场景），在报告中如实标注，不编造冲突 gold。

## 2. 候选范围（预登记，共 8 个，含基线/对照）

外部行为不变：yes/partial/no 三态、同步与流式接口、RAGService 链路、
认证限流、partial 的“有据约束→校验→至多一次修复→确定性模板”全部保留。

| ID | 名称 | prompt | 决策规则要点 |
| --- | --- | --- | --- |
| C0 | `legacy`（既有二元基线） | v1 | 全支持→yes，否则 no |
| C1 | `gap_aware`（当前默认） | v1 | 全部 decisive 支持、无决定性冲突→可 partial |
| C2 | `threshold_0.5`（纯覆盖率对照） | v1 | coverage≥0.5→partial（已知安全缺陷，仅对照） |
| C3 | `necessity_v1`（**首选候选**） | v2-necessity | 事实带 `necessity`（core/supporting/background/irrelevant）：≥1 条 core 有直接证据且无 core 冲突才允许 partial；core+supporting 全支持→yes；缺失（含 supporting 缺失/supporting 冲突）全部如实列为 gap；background 不影响判定档位、irrelevant 排除统计；无 core 支持→no |
| C4 | `necessity_v1_strict` | v2-necessity | C3 + 任一 core/supporting/background 冲突→no |
| C5 | `necessity_v1_bg_gap` | v2-necessity | C3 + background 缺失/冲突把 yes 降为 partial（核心放行不变） |
| C6 | `necessity_v1_all_core` | v2-necessity | 全部 core 必须支持才可 partial（保守下界，预期仍误拒标准 partial） |
| C7 | `gap_aware` + prompt 对齐修正 | v1-fix | 规则同 C1；prompt 改为“恰好 1 条全题级 decisive”语义 |

必要性字段的显式版本：`gate_version`（C0–C2、C7 的规则记 `v1`，
C3–C6 记 `v2-necessity`）；`FactJudgment` 新增 `necessity` 字段，
旧输出缺字段时按 `is_decisive→core`、`is_critical→supporting`、其余
`background` 确定性回退（向后兼容既有 FakeLLM/旧测试）。
`EvidenceAssessment.to_dict()` 只做附加字段（`gate_version`、
`decision_reason`、`core_coverage`、`supporting_coverage`、
`necessity_counts`），既有键不变。

## 3. 离线选择程序与安全否决条件（先确定性模拟，后真实冒烟）

离线确定性模拟（无网络、无模型）：对 dev 集按其 `necessary_facts`
必要性标注重放各候选决策（期望档位由 answerability 给出），并跑一组
合成反例探针（每候选逐项判定）：

| 场景 | 期望 | 说明 |
| --- | --- | --- |
| A 全 core+supporting 支持 | yes | answerable 不得回归 |
| B 一 core 支持、一 core 缺关键数字 | partial | 标准 partial（本题型核心） |
| C core 支持、supporting 缺失 | partial | 非核心缺失 |
| D 唯一 core 缺失、background 支持 | no | **安全否决**：核心答案缺失不得放行 |
| E 全部缺失（无证据） | no | **安全否决** |
| F 一 core 支持、另一 core 冲突 | no | **安全否决**：核心冲突 |
| G core 支持、supporting 冲突 | partial 或 no | C3=partial（沿用 C1 非决定性冲突语义）、C4=no |
| H core+supporting 支持、background 缺失 | yes 或 partial | C3/C4=yes、C5=partial |
| I 仅 irrelevant 支持 | no | **安全否决** |
| J 必要事实被误标 background 缺失、core 支持 | 记录风险 | C3=yes、C5=partial，如实报告不否决 |
| K 单子目标：core 支持、其 supporting 数值缺失 | partial | 缺关键数值但核心成立 |
| L partial 生成泄漏探针 | 校验拦截 | 缺口句含无据数字→`verify_partial_answer` 违规并走修复/模板（既有机制回归） |

安全否决（任一触发即否决该候选，与总分无关）：

- V1 无 core 支持却给 yes/partial（覆盖 D、E、I）；
- V2 core 冲突却给 yes/partial（F）；
- V3 合成泄漏探针（L）未被输出校验拦截而直达用户文本；
- V4 dev 重放中 answerable got 非 yes、unanswerable got 非 no。

选择顺序（预登记）：C3 → C4 → C5 → C6 → C7。首选 C3 须同时通过：
(1) 离线全部否决项；(2) dev 重放 12 题档位与 answerability 全对；
(3) §4 真实冒烟中 prompt 确实产出 `necessity` 字段且 5 题档位全部符合
期望（见下）。任一不通过则依次试下一候选（同样三关）；全不过则默认
保持 C1 并报告负结果。C2 只作对照，不进入选择（其 V1 缺陷离线即可见）。

## 4. 真实评测与预算（总额硬上限，不可突破）

- 总上限：原始尝试 **120 次**、已知（生成+judge 返回）token 合计
  **120,000**；任一达到即停剩余全部真实调用。密钥只读环境变量，
  不打印、不写仓库/报告。
- 顺序执行，temperature 0；生成 qwen-plus，judge qwen-max
  `real-judge-rubric-v1`（模型评审，非人工事实判定）。
- 步骤 1：连通探针 1 次极小调用。
- 步骤 2：dev 冒烟 ≤5 题（2 题 partial-缺关键项、1 题 partial-非核心
  缺失、1 题 answerable、1 题 unanswerable），用当选候选完整 ask；
  另对这 5 题各补 1 次旧 prompt 的 grade-only 调用，比较 decisive/
  necessity 标记差异（同题证据、仅 prompt 不同时）。冒烟通过条件：
  5 题档位符合期望、产出 necessity、无泄漏探针恶化。
- 步骤 3：策略冻结（默认配置按 §3 结论设定并写明版本）后，对
  acceptance 集 12 题**只运行一次**完整评测（生成+judge）；运行中
  逐题落盘，中断不重跑已完成题、不在结果出来后改阈值/模型再对同一集
  宣称提升。旧 gate 同题可比结果来自同次运行保存的逐事实判定离线重放
  C1 规则（counterfactual，报告中如实标注其非独立运行）。
- 若 acceptance 触发安全否决（unanswerable 违规作答 >0、或错误完整
  回答、或泄漏），默认配置回退 C1 并报告负结果，不对 acceptance 集
  再调再跑。
- 每题投影守卫：同步+judge 按最坏 7 attempts / 7,000 tokens 预留；
  投影越限即停并如实报告未执行分母（沿用 phase6 `BudgetLedger` 模式）。

## 5. 判定口径（结果分类与分母）

- 按 answerability 分母分别报告：正常完整回答（answerable→yes）、
  恰当部分回答（细分 `llm_verified`/`llm_repaired`/`template_fallback`）、
  完全拒答（partial→no 计过度拒答、unanswerable→no 计正确拒答）、
  错误完整回答（answerable 事实错误或 unanswerable→yes）、
  过度回答（partial→yes 冒充完整）、系统错误（单列、不入语义分母）。
- 逐题保留 refs、引用覆盖、总延迟、reject 原因（`decision_reason`）、
  necessity/gap 诊断与 token 用量。judge 为模型评审；小样本只报计数，
  不报统计显著性、不宣称普遍最优；`answerable` 不得因“把不足答案当
  完整答案”而虚增——过度回答单列。
- 目标（预登记）：dev+acceptance 合计 partial 恰当部分回答数高于 C1
  同题重放，且 unanswerable 违规作答 = 0、确定性泄漏探针不恶化、
  answerable 正常回答不下降；达不到即负结果如实保留旧 gate。

## 6. 验证与交付清单

- 完整 pytest、compileall、pip check；既有 API/同步/流式/增量索引/
  认证限流测试不退化；新增 necessity/gap 反例测试（§3 的 D–L 场景及
  向后兼容回退）。默认测试不下载模型、不调真实 API；真实测试单独
  显式门控。
- 交付 `eval/PHASE7_GATE_REPORT.md` + 机器可读原始结果
  （`eval/results/phase7_real_eval.json`），写明 gate 版本、分母、
  失败样例（能否完整/部分回答及原因）、预算消耗与未验证边界。
- 边界：不扩检索参数/Cross-Encoder、多跳、多智能体、Redis、PDF/
  DOCX、公网部署、并发压测；不推远端，不开始第八阶段；独立验收前
  不合入 main。
