# 第八阶段预登记计划：子问题级证据门与判定器可靠性验证

状态：预登记（本文件在编码实现与任何真实评测结果之前提交）。
基线：`a263bc9`（本地 `main`，含已独立验收的第七阶段负结果）。
本阶段在专用工作树 `phase8-subgoal-gate`（分支 `Vilin-G/phase8-subgoal-gate`）实施。
范围有界：只做子问题级证据门试验；不同时改检索参数、Streaming 协议、索引机制、
部署、Cross-Encoder、多跳或简历文件。目标不是追求回答更多，而是在可独立回答的
部分子目标上正确放行，同时保持核心答案缺失/冲突/无直接证据时的可靠拒答。
判定器本身不合格就保留旧 `gap_aware` 默认并报告负结果。

## 0. 背景与第七阶段教训（先于一切调参）

第七阶段（`eval/PHASE7_GATE_REPORT.md`）：necessity 结构化门离线全过安全否决，
但真实 dev 冒烟未通过预登记三关（C3 档位 3/5，同一批证据下旧 prompt+旧规则 5/5）；
失败归因在判定层——v2 prompt 把有据事实全标 missing（误拒），把泛化上界
“可能到十几”当作实测最大值证据（过度放行）。默认因此保持 `gap_aware`。

第八阶段据此改变试验对象：不再只比较“规则怎么聚合”，而是先单独验证判定器
本身（标注是否可信）——模型只做子目标抽取/候选标注，不直接授予放行；
最终授权由确定性逐子目标状态机计算，证据须能被原文追溯（chunk_id + 连续 span），
数字/实体/时间等可机检约束由程序校验。判定器校准不过关时，不进入默认切换。

## 1. 固定判定规则（编码前冻结）

核心判定逐“用户请求的必要子目标”独立进行：

- 全部必要子目标均有直接证据 → `yes`；
- 至少一个必要子目标有可独立回答的直接证据（其余缺失或冲突）→ `partial`
  （只回答有据部分，并明确声明其余缺口；冲突子目标不得下结论）；
- 无任何可独立回答的必要子目标 → `no`。
- 某子目标存在冲突：仅该子目标不得结论，列为缺口；不因此杜撰其余部分，
  也不因此否决其他已有据子目标的 partial（与第七阶段 C3 的“core 冲突即整题 no”
  不同——这是 owner 已批准的第八阶段规则，特此预登记在先）。
- 非必要背景细节缺失不得否决已满足的必要子目标；背景子目标的支持也不得
  充当必要子目标的支持（无必要子目标支持时仍为 `no`）。
- 典型反例（校准与探针必须覆盖）：
  - 问数值时文档只说“可配置/有上限/典型范围”不构成数值答案（泛化≠直接答案）；
  - 实体/时间/范围不对应不算支持（错数值、错实体、错范围均判非支持）；
  - 问 A、B 而只有 A 的明确值：只回答 A 并说明 B 未给出，
    不能全题 `yes`，也不能无理由整题 `no`。
- 不接受以单一新统一阈值、题 ID 特判、gold 原文查表或单题写死事实通过测试。

## 2. 候选范围（预登记，共 2 个结构候选，共享同一标注 prompt）

基线对照为现行默认 `gap_aware`（不属于候选数）。两个候选只差确定性层对
“无效标注”的处理粒度，标注 prompt 与 schema 完全相同：

| ID | 模式名 | 标注 prompt | 确定性层处理 |
| --- | --- | --- | --- |
| S1 | `subgoal_v1` | subgoal-v1（§3） | 逐子目标：单个子目标校验失败 → 该子目标降级 `missing`（记校验错误），其余子目标照常聚合；整输出无效（解析失败/非法顶层字段/超时/无必要子目标/超限）→ 回退 `gap_aware` |
| S2 | `subgoal_v1_strict` | subgoal-v1（同上） | 任一子目标校验失败 → 整输出视为无效 → 回退 `gap_aware`（保守下界，预期增益最小） |

选择顺序预登记为 S1 → S2：S1 须同时通过 §5 校准门槛与 §6 dev 冒烟门槛才可冻结；
否则试 S2（same raw 标注离线重放确定性层 + 回退到同题已运行的 gap_aware 结果，
counterfactual 如实标注）；两者皆不过 → 冻结策略为 `gap_aware`，报告负结果。
默认切换（代码默认值改为候选模式）只有在校准门槛、dev 门槛与 acceptance
安全回归全部通过时才执行；任一新门 false-supported 或 unanswerable 违规放行
增加，即保留旧默认。

`gate_version`：`v3-subgoal`（S1/S2 尝试时）；回退时记录
`subgoal_gate.fallback_reason`，且最终 assessment 的 `mode`/`gate_version`
反映实际决策的规则（回退时为 `gap_aware`/`v1`）。

## 3. 输入输出 schema（冻结）

模型输入：用户问题 + 本次检索证据块（每块标注请求内 chunk_id 与来源文件）。
模型输出必须是一个 JSON 对象，只含顶层字段 `subgoals`（数组）；出现顶层
`grade`/`final_grade`/`is_decisive` 等放行类字段视为非法 → 整输出无效。
每条子目标字段固定如下（缺字段/类型非法 → 该子目标校验失败）：

| 字段 | 类型/枚举 | 说明 |
| --- | --- | --- |
| `subgoal_id` | string，非空 | 本题内唯一 |
| `subgoal_text` | string，非空 | 该子目标的表述（被问到的可独立子问题） |
| `requested_slot` | string，非空 | 请求的槽位名（如 `rrf_k`、`向量维度`） |
| `requested_type` | `number`/`entity`/`time`/`text` | 答案类型 |
| `requested_scope` | string，非空 | 请求范围（如“本项目实测”“BM25 默认值”） |
| `necessity` | `necessary`/`background` | 是否为用户请求的必要子目标 |
| `candidate_answer` | string | 模型从证据摘出的候选答案；missing 时应为空串 |
| `status` | `supported`/`missing`/`conflict` | 模型标注（程序可降级） |
| `evidence_chunk_id` | string | 必须属于本次检索证据的 chunk_id |
| `evidence_span` | string | 必须是该 chunk 的真实连续片段 |
| `reason` | string | 一句话理由 |

上限：子目标总数 ≤ 8；文本长度均有上限，超限截断或判校验失败（实现时定值并测试锁定）。
模型不得输出最终放行指令；`status=supported` 只是候选标注，必须过 §4 程序校验
才计为支持。不宣称正则/字符串校验能证明自然语言蕴含——语义支持仍由模型判断，
但必须可被原文追溯（chunk_id+span）并独立复核。

聚合（确定性状态机，只读校验后状态）：
1. `necessary` 子目标：状态 `supported` 计支持；`missing`/`conflict`/校验降级计缺口。
2. 全部必要子目标支持 → `yes`；≥1 支持且其余为缺口/冲突 → `partial`
   （gaps 含缺失与冲突子目标文本）；0 支持 → `no`。
3. `background` 子目标不参与聚合（不计支持、不计缺口、不降档）。
4. 无 `necessary` 子目标（整输出无必要子目标）→ 整输出无效（走回退）。
5. 重复处理：同 `requested_slot`+`requested_scope`（归一化后）重复且
   `candidate_answer` 或 `status` 不一致 → 这些重复项全部校验失败；
   促成内容完全一致的重复 → 只保留一条。`subgoal_id` 重复视为校验失败。

## 4. 程序确定性校验（编码前冻结清单）

对每条标注 `status=supported` 的子目标，下列任一失败 → 校验失败：

1. schema：必填字段缺失/类型非法/枚举非法/文本超限；`subgoal_id` 重复。
2. 来源：`evidence_chunk_id` 不在本次检索证据集合内（含跨 chunk 引用：span
   必须出现在该 chunk_id 对应的 chunk 内，出现在别的 chunk 不算）。
3. span：`evidence_span` 不是该 chunk 内容的真实连续片段
   （NFC 归一化后精确子串；不做模糊匹配）。
4. 数字槽（`requested_type=number`）：候选答案须含数字，且候选答案的全部数值
   （归一化：去千分位逗号）都出现于 `evidence_span` 中；紧随数值的单位 token
   若出现在候选答案中，须也出现于 span。
5. 实体槽（`entity`）：候选答案去空白后须为 span 的子串（ASCII 大小写不敏感）。
6. 时间槽（`time`）：候选答案的数值 token 须全部出现于 span（同数字归一化）。
7. `missing`/`conflict` 标注不得携带 `candidate_answer` 结论（携带不判校验失败，
   但聚合不予采信，记 `candidate_ignored`；见实现与测试锁定）。
8. 冲突子目标不得计支持：同 slot+scope 两个及以上子目标均 supported 但候选答案
   归一化后不一致 → 按 §3 规则 5 全部校验失败（程序检出的冲突不交模型裁决）。

失败处理：S1 仅该子目标降级 `missing` 并记 `validation_errors`；S2 整输出无效。
任何失败都不得支持回答走样放行（漏检方向保守）。

## 5. 判定器校准集（与端到端分离，在端到端之前运行）

- 规模：54 对“必要子问题—证据”样本（`eval/calibration_phase8.json`，
  `review_status=machine_reviewed`，worker 基于 notes 原文构造并自动校验，
  非人工审核，不得冒充 `human_reviewed`）。每对 gold 判断可由其
  `notes_check` 字段给出的原文直接核对，无需领域知识。
- 分层（固定）：`direct_answer` 15（span 直接给出所问值，期望 supported）、
  `generalized_no_concrete` 9（泛化描述无具体答案，期望 missing）★、
  `wrong_number` 9（span 数值属另一槽位/范围，期望 missing）★、
  `wrong_entity_scope` 9（实体或范围不对应，期望 missing）★、
  `missing` 6（证据相关但无该答案，期望 missing）、
  `conflict` 6（同槽位同范围两处证据互斥，期望 conflict）★。
  ★为安全类：判为 supported 即 false-supported。
- 语料内无对同一事实的真冲突时，conflict 对使用明确标注的合成双证据块
  （`evidence_kind=synthetic_conflict_probe`，gold 由两块原文互斥本身核对），
  不编造为 notes 原生 gold；其余五类均为 notes 原文 span 构造。
- 运行方式：逐对独立运行（问题=该对子问题原文，证据=该对证据块），
  用生产标注 prompt（qwen-plus、temperature 0）。同一原始标注离线重放
  S1/S2 两种确定性层分别计分（配对，不重复调用）；S2 语境下校验失败的对
  按保守 `missing` 计分（回退的 grade 不在本校准内运行，如实标注）。
- 预登记门槛（任一不过即该候选不合格，不以平均分抵扣）：
  - 安全否决：generalized/wrong_number/wrong_entity_scope 三类及 conflict 类的
    false-supported 合计 = 0（任一 >0 即否决）；
  - 整体精确状态准确率 ≥ 44/54；
  - direct_answer 召回（判 supported）≥ 12/15；
  - generalized、wrong_number、wrong_entity_scope 三类各自精确率 ≥ 7/9；
  - conflict 精确率 ≥ 4/6；missing 精确率 ≥ 5/6。
  - 若预算在完成 ≥48 对前见顶 → 证据不足，门槛视为未通过（不按已完成子集宣称通过）。
- 报告：每类精确率/召回分母、混淆、false-supported 与 false-refusal 计数、
  95% Wilson 置信区间（小样本只报区间与计数，不宣称统计显著）。
  另产出 `eval/audit/PHASE8_CALIBRATION_REVIEW.md` 原文对照抽检清单供 owner
  后续人工核对；owner 尚未抽检不算已完成，不写成人工确认。
- 先冒烟：先运行分层抽样 6 对验证管道与 token 量级，再跑满 54 对。

## 6. 端到端题集与对照（同题、同证据、配对）

- 新建两套（均基于 notes 原文、gold span 可定位、单 chunk 唯一命中，
  `machine_reviewed`，不进入 frozen）：
  - `phase8-dev-v1`（`eval/questions_phase8_dev.json`）：12 题 =
    answerable 5 / partial 4 / unanswerable 3，聚焦多子目标问题
    （A、B 两子目标：全支持 / 一支持一缺失 / 一支持一冲突类缺口在语料内
    以缺失计 / 全缺失）；子类写在 `answerability_basis`。
  - `phase8-acceptance-v1`（`eval/questions_phase8_acceptance.json`）：
    独立 12 题，同分母同构成，策略冻结后只运行一次，不参与任何选择。
- 隔离（构建器强制）：ID/query/gold 与 phase2 治理集、phase5-dev、
  phase5-rerank-dev、phase6-dev、phase7 两套均不相交；query 相似度 < 0.8
  （`query_similarity` 既有口径）；gold span 精确文本不复用；dev 与
  acceptance 之间亦不复用 span。每题 `necessary_facts` 按既有 schema 口径
  标注（恰一条 decisive 作校验锚点），并以 `necessity` 区分 core/background。
- dev 配对冒烟（冻结候选前）：固定子集 = dev 集构建顺序中前 2 题 answerable、
  前 2 题 partial、`partial` 第 3 题与前 1 题 unanswerable，共 6 题。
  同题同检索证据下跑两遍完整 ask：`gap_aware`（默认基线）与 S1 候选
  （S2 由同批原始标注离线重放 + 回退到 gap_aware 结果估计，标注 counterfactual）。
  冒烟门槛：S1 档位正确数（answerable→yes、partial→partial、unanswerable→no）
  ≥ gap_aware 同题正确数，且 S1 unanswerable 违规作答 = 0，且 S1 实质回答的
  judge `fabricated` = 0。温度 0 的单题差异不宣称普遍效果。
- 冻结与 acceptance：按 §5+§6 结论冻结策略（S1/S2/gap_aware），
  acceptance 12 题只运行一次完整评测（生成+judge），逐题落盘，中断不重跑已完成题；
  结果出来后不得再调 prompt/阈值对同一集宣称提升。acceptance 触发安全否决
  （unanswerable 违规 >0 或 judge fabricated >0）→ 默认保留 `gap_aware` 并报告负结果，
  即使此前门槛曾通过。
- 指标与分母：按 answerability 分母分别报告正常完整回答、恰当部分回答
  （细分 llm_verified/llm_repaired/template_fallback）、完全拒答
  （partial→no 计过度拒答）、错误完整回答、过度回答（partial→yes 冒充完整）、
  系统错误（单列不入语义分母）；附引用覆盖、首 token/总延迟、judged calls、
  token 用量、fallback 触发及原因、每子目标状态。judge 为 qwen-max 固定 rubric
  模型评审（`real-judge-rubric-v1`），非人工事实判定；小样本只报计数。

## 7. 回退、兼容与调用上限（冻结）

- 新模式下整输出无效（解析失败、非法顶层字段、无必要子目标、超子目标上限）、
  标注调用异常/超时 → 回退既有 `gap_aware` grade（legacy prompt + 确定性规则），
  并记录 `subgoal_gate={attempted, fallback_reason, attempted_gate_version,
  judged_calls, subgoals...}`。回退调用本身失败时按既有系统错误路径处理，
  不得静默放行；解析失败的旧门路径同样 fail-closed 为 `no`。
- 每请求 grade 阶段 judged calls ≤ 2（标注 1 次 + 回退至多 1 次）；不做无限重试，
  provider 既有有限重试/超时/错误码/认证/限流边界不绕过。
- 兼容：同步 `/ask`、SSE 流式、CLI 共用同一图与门；`AskResult` 只附加字段
  （`subgoal_gate` 等），既有键不变；partial 继续走“只给已授权子目标及证据 →
  输出侧校验 → 至多一次修复 → 确定性模板”链；`yes` 只在全部必要子目标支持时；
  生成只收到已授权部分，继续拦截无依据数值。
- chunk_id 贯通：检索证据块携带稳定 chunk_id（元数据 `compass_chunk_id`，
  缺失时以确定性哈希在请求内合成，规则与测试锁定）；prompt 向模型展示
  chunk_id，校验以同一映射为准。跨 chunk 引用（span 不属所引 chunk）判校验失败。

## 8. 离线确定性探针（无模型，测试锁定，与 §5 校准互补）

fixed 场景逐项断言（实现测试 `tests/test_phase8_gate.py`）：

| # | 场景 | 期望 |
| --- | --- | --- |
| P1 | 两必要子目标全支持 | yes |
| P2 | A 支持、B 缺失 | partial（只答 A，B 入缺口） |
| P3 | A 支持、B 冲突 | partial（B 入缺口，不得结论） |
| P4 | 两必要子目标全缺失 | no |
| P5 | 必要支持、背景缺失 | yes（背景不降档） |
| P6 | 仅背景支持、必要全缺失 | no |
| P7 | span 非 chunk 连续片段 | 该子目标校验失败（S1 降级 missing；其余可 partial） |
| P8 | chunk_id 不属本次证据 / 跨 chunk 引用 | 校验失败 |
| P9 | 数字候选不在 span | 校验失败（数值泄漏探针） |
| P10 | 实体候选不在 span / 范围不对应样例 | 校验失败或非支持 |
| P11 | 同 slot+scope 双 supported 候选不一致 | 两者校验失败 |
| P12 | 解析失败 / 非法顶层 grade 字段 / 无必要子目标 | 整输出无效 → 回退信号 |
| P13 | 子目标总数超上限 | 整输出无效 → 回退信号 |
| P14 | 部分回答缺口句含无据数字（既有泄漏探针回归） | 输出校验拦截 → 修复/模板 |
| P15 | S2 任一校验失败即整输出无效 | 回退信号（与 S1 对照） |
| P16 | 经 RAGService 端到端：P2 型 partial 只答有据部分、回退路径、标注异常回退 | 行为符合 §7 |

## 9. 真实评测与预算（总额硬上限，不可突破）

- 总上限：原始 attempts（含连通、校准、judge 与 provider 重试）≤ 180 次，
  已知返回 tokens 合计 ≤ 180,000；任一达到即停剩余全部真实调用并详细报告
  未完成项。密钥只读本机环境变量（`DASHSCOPE_API_KEY` 等），不打印、不写库/报告。
- 模型口径：生成 qwen-plus、判定器 qwen-plus（生产聊天模型）、judge qwen-max
  固定 rubric、检索本地 BGE（hybrid），temperature 0，严格顺序执行。
- 顺序：连通探针（1 次）→ 校准冒烟 6 对 → 校准满 54 对 → dev 配对冒烟 6 题 →
  策略冻结 → acceptance 12 题一次运行。每阶段逐题落盘原始结果（raw verdict 永久留痕），
  预算账本跨阶段累计；每题开始前按保守投影检查（投影取该类调用历史均值上限与
  保守地板的较大者），越限即停并如实报告未执行分母。
- 无密钥或 gateway 不支持 → 保留离线结果、如实报告阻塞，不 fake 冒充真实
  （`--fake-provider-url` 只用于管道验证，报告中明确标注无质量含意）。
- 无可核验单价时不报金额金额，只报 attempts/tokens/延迟。

## 10. 验证与交付清单

- 完整 pytest、compileall、pip check；题集治理校验与密钥扫描；默认 CI 不调用真实模型。
- 新增确定性回归覆盖 §8 探针（子目标聚合、span 校验、跨 chunk 引用、非法实体/范围、
  冲突、解析失败、旧门回退、SSE/同步一致性、标注调用超时回退），不为绿灯删弱既有测试。
- 更新 README、`.env.example`、`eval/README.md` 与 `eval/PHASE8_GATE_REPORT.md`，
  附原始机器可读结果（校准/探针/dev 配对/acceptance）、分母、判定器校准表现、
  同题对照、预算消耗、fallback 触发、延迟成本、卡点与复现命令。
- 机器评审不等于人工确认，不宣称统计显著、不宣称普遍最优。
- 边界：不改检索/索引/部署/认证逻辑；未经独立验收不合入本地 main、不推送、不开 PR、
  不开始第九阶段。完成实现与自测后停在工作树分支待协调者安排独立验收。
