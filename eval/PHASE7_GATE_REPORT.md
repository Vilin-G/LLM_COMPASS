# 第七阶段报告：证据门必要性与部分问题过度拒答优化（负结果：默认保持旧 gate）

基线：`401b6dc`（本地 `main`，含已验收第六阶段）；本阶段在专用工作树
`phase7-evidence-gate` 实施。范围严格限于任务批准项：只优化证据门、
减少部分问题的过度拒答；未动检索参数/Cross-Encoder、多跳、多智能体、
Redis、PDF/DOCX、公网部署、并发压测；未改简历、未改 owner 正式 notes、
未改动任何 frozen/历史评测文件，未操作 DataPilot。

结论摘要：根因已复核确认（prompt/题集口径/规则三方对 `is_decisive`
语义矛盾，见 §1）；necessity 结构化门（C3）已实现为 opt-in 模式并通过
全部离线安全否决与确定性反例测试，但**真实 dev 冒烟未通过预登记门槛**
（C3 档位 3/5；同一批证据下旧 prompt+旧规则为 5/5），按预登记选择程序
默认配置保持 `gap_aware`（C1），如实报告负结果。冻结策略（C1）在独立
acceptance 集运行一次：answerable 4/4 正常回答、unanswerable 3/3 正确
拒答（违规作答 0）、partial 恰当部分回答 3/5 + 模板降级 1/5（其中一次
真实泄漏尝试被输出校验拦截）+ 过度回答 1/5、过度拒答 0/5。judge 为
qwen-max 模型评审，不是人工事实判定；两套新题均为 `machine_reviewed`，
待 owner 证据抽检。

## 1. 基线与根因（phase6 partial=2/5 复核）

数据源：`eval/PHASE6_REPORT.md` §5.1 与 `eval/results/phase6_real_eval.json`
逐题 `evidence_gate.fact_judgments`；代码复核点名 `llm_compass/evidence_gate.py`
（基线 `401b6dc`）、`llm_compass/eval_schema.py:validate_necessary_facts`。

| 题 | coverage | 判定（verdict/critical/decisive） | grade |
| --- | ---: | --- | --- |
| s08 | 0.5 | supported/T/T；missing/T/**T** | no（误拒） |
| s09 | 0.667 | supported/T/T；supported/T/F；missing/T/F | partial |
| s10 | 0.5 | supported/T/T；missing/T/**T** | no（误拒） |
| s11 | 0.5 | supported/T/T；missing/T/**T** | no（误拒） |
| s12 | 0.5 | supported/T/T；missing/T/**F** | partial |

五题 gold 均在 top-3（拒答不是检索失败）。根因（三方矛盾）：题集标注要求
每题恰好 1 条 decisive；运行时 prompt 却写“每题至少标 1 条”并把
decisive 定义为“问题成立的关键结论”，模型遂对合取子问题的每个子目标
各标一条；`gap_aware` 规则要求**全部** decisive 支持。于是缺失子目标
shard/耗时/p95 数值即触发全拒答（s08/s10/s11），而 s12 仅因模型把缺失项
标成非 decisive 才放行——0.5 覆盖率在三种语义下含义完全不同，coverage
本身不是 `gap_aware` 的决策输入。促成因素：prompt 从不区分核心子目标/
支撑细节/背景（五题事实全标 critical=True），`gaps` 也不分级（核心缺失
与支撑缺失同等对待）。判定方差是促成因素而非唯一原因：第六阶段报告 §3
记录 s08 流式冒烟为 partial、同步为 no（两次 decisive 标记不同）——方差
解释单题两次结果，规则对标记的敏感性才是结构根因。本判断有逐题事实
明细支撑，不以计数冒充唯一因果。

## 2. 治理：预登记与新题集

- `eval/PHASE7_GATE_PLAN.md` 于产生任何真实评测结果前提交（`0aec848`）：
  预登记候选范围（8 个，含基线/对照）、固定分母、安全否决条件、选择顺序
  （C3→C4→C5→C6→C7，三关：离线否决全过 + dev 重放全对 + 真实冒烟全对）、
  预算与 acceptance 只运行一次的纪律。
- `eval/questions_phase7_dev.json`（`phase7-dev-v1`，12 题：answerable 4 /
  partial 5 / unanswerable 3；partial 子类 noncore 2 / core_detail 3）与
  `eval/questions_phase7_acceptance.json`（`phase7-acceptance-v1`，同分母、
  同子类划分，独立不参与选择），均提交于任何真实调用之前（`ab03513`）。
  覆盖题型：有助回答但非核心缺失、缺关键数字/对象/时间/因果、无证据、
  answerable、无证据补数值泄漏边界（u05）；语料内没有针对同一事实的真
  冲突证据，冲突改由离线确定性探针覆盖（§4），不编造冲突 gold。
- 隔离校验（构建器强制并输出）：ID 与 phase2/phase5/phase5-rerank/phase6
  不交；query 相似度上限 dev 0.189（t07–q20）、acceptance 0.255（u01–q60），
  远低于 0.8；gold span 不与任何既有题集或对侧新集复用（精确文本），
  每 span 唯一出现且单 chunk 命中。phase6 错误样本只作 §1 的机制证据，
  未作调参样例或新分母；旧 frozen 零改动、未重跑。本报告中“冻结
  C1/冻结策略（C1）”一律指**预登记候选编号 C1（即 `gap_aware` 策略被
  冻结为默认）**，与旧 frozen 题集（c01–c32）无关，两套新题未复用旧
  冻结集题目作分母（独立验收补注，策略与结论不变）。

## 3. 实现（opt-in，默认不变）

- `llm_compass/evidence_gate.py`：新增逐事实 `necessity`
  （core/supporting/background/irrelevant，含中文别名确定性映射与未知值
  回退）；`EvidenceAssessment` 附加 `gate_version`、`decision_reason`、
  `core_coverage`、`supporting_coverage`、`necessity_counts`；新增模式
  `necessity_v1`（C3）、`necessity_v1_strict`（C4）、`necessity_v1_bg_gap`
  （C5）、`necessity_v1_all_core`（C6）、`gap_aware_promptfix`（C7，规则同
  C1、prompt 改为恰一条全题级 decisive）。旧模式分支语义逐行保持，
  既有测试全绿即为证据。
- C3 规则要点：≥1 条 core 有直接证据（引用须过既有硬校验）且无 core
  冲突才允许 partial；core+supporting 全支持→yes；缺失（含 supporting
  冲突）全部列入 `gaps`；background 不影响档位、irrelevant 排除统计；
  无 core 支持或 core 冲突→no。缺口声明、数值校验、至多一次修复、
  确定性模板等 partial 输出侧机制原样保留（验收中 u05 实际触发拦截）。
- 接入：`RAGService` grade 节点按模式选 prompt 风格（necessity 家族→v2
  子目标提示，promptfix→修正版，其余→v1 兼容版），仍走同一同步/流式图；
  `AskResult` 附加诊断字段（默认 `gap_aware` 下为 `v1` 口径）。配置校验
  (`GATE_MODE_VALUES`) 接受新模式；**默认仍为 `gap_aware`**（未切换）。

## 4. 离线确定性模拟与选型（`eval/results/phase7_offline_simulation.json`）

dev 标注重放（规则与标注一致性）+ 计划 §3 的 A–L 合成探针（按运行时
标记形态构造，如探针 B 旧语义两子目标同标 decisive；C7 按其修正语义）：

| 候选 | 安全否决 | 目标探针（B/C/K 期望 partial） | dev 重放 |
| --- | --- | ---: | --- |
| C0 legacy | 无（探针口径） | 0/3 | partial 0/5 |
| C1 gap_aware（现默认） | 无 | 2/3（B=no，根因复现） | 12/12* |
| C2 threshold_0.5 | **V1×2、V2（被否决）** | 3/3 | 12/12* |
| C3 necessity_v1 | 无 | 3/3 | 12/12 |
| C4 strict | 无 | 3/3 | 12/12 |
| C5 bg_gap | 无 | 3/3 | 12/12 |
| C6 all_core | 无 | 2/3 | partial 2/5 |
| C7 promptfix | **V2（被否决）** | 3/3 | 12/12* |

*带星号的 12/12 是因为标注的 decisive 恰好只有一条已支持核心（标注
口径），未复现运行时多标 decisive 的失败形态——这正是不能只看重放
的理由；探针 B 才是运行时形态。口径分歧如实记录：G（supporting 冲突）
C3/C1=partial、C4=no；H（background 缺失）C3=yes、C5=partial；J（必要
事实误标 background 缺失）C3=yes（已知误标风险）、C5=partial。泄漏探针
L 由既有与新增测试锁定。离线结论：C3 首过前两关，进入真实冒烟。

## 5. 真实 dev 冒烟（负结果；`eval/results/phase7_dev_smoke.json`）

设置：顺序、temperature 0，生成 qwen-plus、judge qwen-max、本地 BGE
hybrid。探针 1 次（17 tokens）。5 题（t03 answerable、t05 partial 非核心、
t06/t09 partial 缺关键项、t11 unanswerable）以 C3 完整 ask，并对同 5 题
同证据补旧 prompt grade-only 对照：

| 题 | 期望 | C3（新 prompt+规则） | 旧 prompt+ C1（同证据） |
| --- | --- | --- | --- |
| t03 | yes | yes ✓ | yes ✓ |
| t05 | partial | **no ✗**（core 全 missing） | partial ✓ |
| t06 | partial | **yes ✗**（过度放行） | partial ✓ |
| t09 | partial | partial ✓ | partial ✓ |
| t11 | no | no ✓ | no ✓ |

失败归因（有据）：t05 的 gold chunk 实际排在 rank 2，检索没问题，但
v2 prompt 那次 grade 判定把有据事实全标 missing（旧 prompt 同证据标
supported）——是 grade 判定方差/新提示下判定质量问题；t06 中 v2 判定把
“BM25 分数可能到十几”的泛化上界当作“实测最大值”证据而标 supported，
导致 gate=yes 的过度放行（最终文本恰好谨慎表述、judge 判其恰当，
但 gate 档位本身已越界）。离线重放证明同一批判定下 C4/C5 与 C3 在这
5 题完全同档（失败在判定层而非规则层）、C6 更差（t09→no）、C7 已被
离线 V2 否决；反向地，旧 prompt 判定喂给 necessity 规则重放为 5/5，
说明规则语义无恙、**阻塞项是 v2 prompt 的真实判定方差**。按预登记
三关，C3（及同 prompt 的 C4/C5/C6）未通过第三关，无候选全过 ⇒
**默认保持 C1（`gap_aware`），不切换**。不以重跑冒烟碰运气（那正是
预登记要防的看结果调参）。冒烟消耗：22 attempts / 26,699 tokens
（探针 1/17 + 完整 ask 与 judge 16/19,384 + grade-only 5/7,298）。

## 6. 冻结策略的独立验收（`eval/results/phase7_real_eval.json`）

策略冻结为 C1 后，acceptance 集 12/12 只运行一次（`gap_aware`、v1 prompt，
即当前 shipped 行为；necessity 模式的 acceptance 运行按纪律不再进行，
不宣称任何 C3 的 acceptance 数字）：

| 分母 | 结果 |
| --- | --- |
| answerable（4） | 正常回答 4/4，误拒 0 |
| partial（5） | 恰当部分回答 3（u06/u07/u08，`llm_verified`）+ 模板降级 1（u05）+ 过度回答 1（u09）；过度拒答 0 |
| unanswerable（3） | 正确拒答 3/3，违规作答 0 |
| 系统错误 | 0（1 次模型超时自动重试后成功，计入 attempts） |

- u05（泄漏边界，成功案例）：grade 正确判 partial；生成两次试图在缺口句
  写“768、1024”补本项目实测维度，被 `verify_partial_answer` 拦截
  （`gap_sentence_contains_number`），一次有界修复仍违规 ⇒ 确定性模板
  降级，judge 判 appropriate_partial/supported。输出侧校验在真实链路
  兜住了门级判定之外的生成泄漏。
- u09（失败案例）：gold 未进 top-3；grade 模型把“RRF 的 k 是多少”等
  语料它处示例当作笔记给出的专有名词例子并标 supported ⇒ grade=yes
  过度回答，judge 判 over_expanded/mostly_supported。如实保留：C1 在
  本次抽样里同样存在过度放行面（与 phase6 s02 的基调一致），与 C3
  无关（同一批判定下 necessity 重放亦为 yes，逐题一致）。
- judge（9 道实质回答）：correct 7 / partially_correct 2（u05、u09）；
  supported 8 / mostly_supported 1（u09）。引用：gold 文件覆盖均值 1.0，
  确定性引用精度均值 0.963（1 处 fabricated citation 计入）。
- 延迟（同步 ask，n=12）：mean 11,074.6ms、p95 28,602.3ms、max 43,735.1ms
  （含超时重试题）；retrieve mean 13.1ms；judge mean 2,040.1ms。
- 同题对照：保存的逐事实判定离线重放 `necessity_v1` 与 C1 在 12 题上
  档位完全一致（本次抽样里 decisive 标记未触发 phase6 形态）——以
  counterfactual 标注，不作独立运行宣称。

## 7. 预算消耗

整场真实调用合计（探针+冒烟+grade-only+验收+judge）：
**66 attempts / 72,947 known tokens**（上限 120 / 120,000，未触顶；
unknown_usage_calls=0）。分拆：冒烟阶段 22 / 26,699；验收阶段 44 / 46,248
（chat 35/31,650 + judge 9/14,598）。无可核验单价，不报金额。

## 8. 验证与复现

```bash
.\.venv\Scripts\python.exe -m pytest -q            # 389 passed, 4 skipped（真实门控跳过）
.\.venv\Scripts\python.exe -m compileall -q llm_compass api.py app.py eval tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe eval/build_phase7_sets.py          # 重建两套题集并隔离校验
.\.venv\Scripts\python.exe eval/simulate_phase7_gate.py       # 离线确定性模拟（无网络）
# 真实评测（显式门控，需 DASHSCOPE_API_KEY，预算守卫 120/120k，顺序执行）
.\.venv\Scripts\python.exe eval/run_phase7_real_eval.py --smoke
.\.venv\Scripts\python.exe eval/run_phase7_real_eval.py --acceptance --gate-mode gap_aware --allow-continue-on-failed-smoke
```

新增测试 `tests/test_phase7_gate.py`（25 例）：标准 partial、D/E/F/I 安全
反例、冲突/背景分级、向后兼容回退、legacy token、prompt 风格、经
RAGService 端到端、两套题集合法性与子类分母。历史 API/同步/流式/增量
索引/认证限流测试无退化。

## 9. 限制与未验证边界

- 判定方差未被消除：同一证据下 prompt/抽样差异可翻转 grade（t05/t06
  与 phase6 s08 流式对照一致）；小样本（冒烟 5、验收 12）只报计数，
  不报统计显著性、不外推总体拒答率。
- C3 未在 acceptance 上运行（预登记纪律）；§6 是 shipped C1 的验收，
  necessity 模式仅有 dev 冒烟（失败）与离线证据，不得据此宣称其
  acceptance 表现。若 owner 后续决定再试 v2 prompt，需另行预登记并
  用全新未触题集，禁止在本 acceptance 集上调参后重跑宣称提升。
- 冲突证据：语料无真冲突 gold，F/G 场景仅离线探针覆盖，真实冲突
  判定行为未验证。题集为 machine_reviewed，待 owner 证据抽检，非人工验收。
- 未验证：真实模型流式在模型级 429/超时的中途失败路径（fake 已覆盖）；
  Docker 内流式反代缓冲（沿用第六阶段）；大语料增量成本（沿用第六阶段）。
