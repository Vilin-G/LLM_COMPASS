# 第八阶段报告：子问题级证据门与判定器可靠性验证（负结果：默认保持旧 gate）

基线：`a263bc9`（本地 `main`，含已独立验收的第七阶段负结果）；本阶段在专用工作树
`phase8-subgoal-gate`（分支 `Vilin-G/phase8-subgoal-gate`）实施，预登记
`eval/PHASE8_GATE_PLAN.md` 于编码前提交（`acd5046`）。范围严格限于批准项：
只做子问题级证据门有界试验；未改检索参数/Streaming 协议/索引机制/部署/
Cross-Encoder/多跳，未改简历、未改 owner 正式 notes、未动任何 frozen/历史
评测文件，未操作 DataPilot。

结论摘要：子目标门已实现为 opt-in 模式（`subgoal_v1`/`subgoal_v1_strict`，
`gate_version=v3-subgoal`，模型只标注、程序校验 chunk_id/连续 span/数字与
实体可机检约束、确定性逐子目标状态机聚合、整输出无效回退 `gap_aware`），
离线确定性探针 17/17 与两套题集标注重放 12/12 全过；但**判定器单独校准
未通过预登记安全门槛**（54 对：整体 42/54 < 44；安全类 false-supported
11/33，其中 wrong_number 仅 2/9 精确——模型系统性地把异槽位/异范围的
span 内数值当作所问答案）。按预登记选择程序，dev 配对虽与旧门同为 5/6
（未触发回退、无 unanswerable 违规），校准否决不可抵扣，冻结策略为现行
默认 `gap_aware`，不切换默认。冻结策略在独立 acceptance 集运行一次：
answerable 4/5 正常回答（1 次检索未召回导致的误拒）+ partial 4/4 恰当
部分回答 + unanswerable 3/3 正确拒答（违规 0）；judge 8 道实质回答中
1 道 fabricated（生成层误读证据，非门级放行）。两套新题与校准集均为
`machine_reviewed`，待 owner 证据抽检（清单已备）；judge 为 qwen-max
模型评审，不是人工事实判定。

## 1. 预登记与治理

- `eval/PHASE8_GATE_PLAN.md`（`acd5046`，编码与任何真实结果之前）：固定逐子
  目标判定规则（全支持→yes、≥1 支持→partial、冲突子目标只入缺口、背景不
  参与）、2 个结构候选（S1 `subgoal_v1` 逐子目标降级 / S2
  `subgoal_v1_strict` 任一无效即整输出回退，共享标注 prompt）、输入输出
  schema、确定性校验清单、校准门槛与安全否决、端到端分母、回退与 judged
  calls ≤2、预算上限（180 attempts / 180,000 tokens）。
- 校准集 `eval/calibration_phase8.json`（`phase8-calibration-v1`，54 对：
  direct 15 / generalized 9 / wrong_number 9 / wrong_entity_scope 9 /
  missing 6 / conflict 6 合成双证据探针）于真实调用前构建提交（`063eea2`）；
  其余五类为 notes 原文 span 并定位单个真实 chunk（含稳定 chunk_id）。
  语料内无同事实真冲突，conflict 类明确标注 `synthetic_conflict_probe`，
  不冒充原生 gold。owner 抽检清单：`eval/audit/PHASE8_CALIBRATION_REVIEW.md`
  （owner 尚未抽检，不算已完成）。
- 端到端两套（各 12 题：answerable 5 / partial 4 / unanswerable 3，
  `machine_reviewed`）：`eval/questions_phase8_dev.json`（w01–w12）、
  `eval/questions_phase8_acceptance.json`（x01–x12），提交于真实调用前。
  隔离校验（构建器强制并输出）：ID 与 phase2/5/5-rerank/6/7 及校准集不交；
  query 相似度上限 dev 0.409（w01–p02）、acceptance 0.512（x06–p05），远低于
  0.8；gold span 不与任何既有题集、校准集或对侧新集复用；每 span 单 chunk
  唯一命中。旧 frozen 零改动、未重跑。

## 2. 实现（opt-in，默认不变）

- `llm_compass/evidence_gate.py`：新增 `build_subgoal_prompt`（标注 prompt，
  含“检索质量评估员”标记兼容调用分类；明确泛化≠数值答案、实体/时间/范围
  不对应只能 missing、同槽冲突标 conflict，并禁止输出任何放行字段）、
  `resolve_chunk_ids`（稳定 chunk_id 优先、缺失时同算法确定性合成）、
  `assess_subgoals`（schema 校验 → chunk 归属 → span 连续性 → 数字/单位/
  实体/时间可机检约束 → 同 slot+scope 重复/冲突检出 → 逐子目标状态机）。
  `EvidenceAssessment` 只附加 `subgoal_gate` 诊断（尝试记录、整输出无效与
  fallback 原因、每子目标状态与校验错误、judged_calls），既有键不变。
- `llm_compass/service.py`：检索证据块携带 `chunk_id`；`subgoal_v1*` 模式下
  grade 节点先走标注，整输出无效（解析失败、顶层非法字段、无必要子目标、
  超 8 条上限；strict 模式任一校验失败）或标注调用异常/超时 → 回退
  `gap_aware`（legacy prompt，同证据），回退时记录明确 fallback 原因，
  judged calls ≤2；回退调用失败按既有系统错误路径处理，不静默放行。
  partial 生成只收到已授权子目标及证据，输出侧校验/一次修复/模板降级原样
  保留；同步/SSE/CLI 共用同一图。配置层 `GATE_MODE_VALUES` 接受新模式；
  **默认仍为 `gap_aware`**。

## 3. 离线确定性探针（`eval/results/phase8_offline_probes.json`，无模型）

P1–P15 合成场景 17/17 通过：全支持 yes、一支持一缺失/一冲突 partial、
全缺失 no、背景缺失不降档、仅背景支持 no、span 非连续/外来 chunk_id/
跨 chunk 引用/数值不在 span/单位不符/实体不在 span 均校验失败、同槽冲突
双双无效、解析失败与顶层 grade 字段整输出无效、无必要子目标与超上限整
输出无效、strict 任一失败整输出作废（与 v1 只降级该条对照）。题集标注重放：
dev 与 acceptance 各 12/12 聚合档位与 answerability 一致（规则与标注一致性，
不冒充模型判定结果）。结论：确定性层按预登记工作；阻塞项不在聚合规则。

## 4. 判定器校准（负结果；`eval/results/phase8_calibration.json`）

设置：qwen-plus、temperature 0，逐对独立运行生产标注 prompt（先 6 对冒烟，
后跑满 54 对），同一原始标注离线重放 S1/S2 两种确定性层计分（配对）。

| 类别（分母） | S1 精确 | S2 精确 | 安全类 false-supported |
| --- | ---: | ---: | ---: |
| direct_answer（15） | 15/15 | 15/15 | — |
| generalized_no_concrete（9） | 8/9 | 8/9 | 1（cal-g09） |
| wrong_number（9） | **2/9** | **2/9** | **7**（w01–w04、w07–w09） |
| wrong_entity_scope（9） | 6/9 | 6/9 | 3（e03、e05、e08） |
| missing（6） | 5/6 | 5/6 | 1（m04，见下） |
| conflict（6，合成） | 6/6 | 6/6 | 0 |
| 合计 | 42/54（77.8%，95% CI 65.1–86.8%） | 42/54 | **11/33（33.3%，CI 19.8–50.4%）** |

预登记门槛判定：完成数 ✓（54≥48）、direct 召回 ✓（15/15）、conflict ✓
（6/6）、missing ✓（5/6）、generalized ✓（8/9）通过；但**安全否决触发**
（false-supported 11≠0）、整体 42/54 < 44、wrong_number 2/9 < 7、
wrong_entity_scope 6/9 < 7 不通过。S1 与 S2 分数完全相同：本轮全部
false-supported 的候选数值都确在模型所引 span 内，因而通过了确定性校验
（来源/连续 span/数字可机检约束）；S1 与 S2 共享同一原始标注离线重放，
校准每对只有一个必要子目标，逐条降级与整输出回退在计分上完全相同——
这不是 strict 的独立运行结果，不得虚构 strict 独立提升。直接证据误拒
为 0（direct 15/15 全判 supported）。
独立验收复核原始标注后须如实区分三类情形（仍按预登记 gold 计分
42/54、安全类 11/33、wrong_number 2/9，不重算分数冒充通过）：
（1）真正的 slot/scope 语义不对应：cal-w01 把论文经验值 60 当作本项目
RRF 的实际取值、cal-g09 把“比如 3 到 5”的建议范围当作生产配置值——
所问槽位/范围与证据内容不匹配，确定性层只验“数值在所引 span 内”、
不能验“该 span 回答的是所问 slot/type/scope”，这正是未通过的要点；
（2）同 chunk 上下文外溢：运行器向模型呈示整块 chunk，而 gold 只锚定
其中一句，chunk 内另一句实际回答了问题（如 cal-w02 的 b 默认值 0.75、
cal-w03 的 search_ef 10 左右、cal-w04 的 construction_ef 100、
cal-w07 的重排取 3 条、cal-w09 的 k=0 时第二名 0.5 分、cal-e05 的
PersistentClient 句、cal-m04 相邻代码行的 `weights=[0.5, 0.5]`），模型
摘录的是这些句子并通过校验——此类计数受构造混淆影响，不单独证明
模型槽位判断错误，但保留预登记计数，且第（1）类已足以触发安全否决；
（3）语义含糊类 cal-e03/cal-e08：证据实际否定了问题前提/方向，模型
候选陈述的是证据内容本身，按预登记 gold 计为 false-supported。
即使剔除（2）（3）类，cal-w01 与 cal-g09 的真实 false-supported 仍使
安全否决成立，整体未通过结论不变。
按预登记不以平均分抵扣、不看结果后调 prompt 重跑同一校准集宣称提升。

## 5. dev 同题配对（`eval/results/phase8_dev_paired.json`）

固定 6 题子集（w01/w02 answerable、w06/w07/w08 partial、w10 unanswerable），
同题同检索证据下 `gap_aware` 与 `subgoal_v1` 各完整运行一遍（本地 BGE，
qwen-plus 生成，qwen-max judge）：两门档位正确数同为 5/6，无 unanswerable
违规、无 judge fabricated，子目标门从未触发回退（每题 grade 调用 1 次）。
唯一档位错误在两门完全一致：w06（本项目融合权重比例）两门都把例子
0.5:0.5/随手记 Ensemble 示例当作本项目配置判 yes（过度放行就档位而言），
与校准的 wrong_number 系统性失败同源；正文恰当性由 judge 判
appropriate_partial（生成文本实际说明了未给出项目比例）。ask 延迟均值
gap_aware 8,383ms vs subgoal 9,882ms（p95 16,341 / 14,889ms；n=6 小样本，
不宣称成本差异）。局限（独立验收确认）：`run_real_evaluation` 行内
`evidence_gate` 投影曾丢弃 `subgoal_gate` 明细，本轮 dev 配对 6 题的
`subgoal_gate` 均为 null、`strict_grade` 均为 null，strict 的 dev
counterfactual 不可复算、不可宣称效果；原始行内 basis“无校验失败，
strict 与 S1 同档”因明细缺失不构成证据，本报告不予采信（历史 raw
保持原样、不回填伪造）。独立验收已做最小修复供后续运行：行投影保留
`subgoal_gate`，且明细缺失时 `_strict_counterfactual` 返回
`strict_grade=null` 并标注无法重建（见 §10）；本轮不重跑 dev。
结论：dev 配对未证明子目标门优于旧门（平局），且校准安全门已否决。

## 6. 冻结策略验收（`eval/results/phase8_real_eval.json`，gap_aware 一次运行）

策略冻结为预登记候选外的现行默认 `gap_aware`（两候选校准均不合格）；
acceptance 12/12 只运行一次（本地 BGE hybrid、qwen-plus、qwen-max judge）：

| 分母 | 结果 |
| --- | --- |
| answerable（5） | 正常回答 4（x02/x03/x04/x05）；误拒 1（x01） |
| partial（4） | 恰当部分回答 4/4（x06–x09，均为 `llm_verified`、无模板降级）；过度拒答 0、过度回答 0 |
| unanswerable（3） | 正确拒答 3/3，违规作答 0 |
| 系统错误 | 0 |

- x01（检索未召回型误拒）：两条 gold 所在 chunk（HNSW 对比小节）未进 top-3，
  grade 在所见证据上判 decisive 全 missing——证据缺席下拒答行为正确，
  分母层面记为 answerable 误拒，归因于检索未召回而非门误判。
- x03（生成层失败，judge fabricated）：grade 正确 yes，但生成把“空文件夹
  不等于空库”误读为“空文件夹就是空库”，与证据矛盾，judge 判
  incorrect/fabricated。独立验收逐字复核原始回答：正文确有“空文件夹
  就是空库”并称相反说法为“错误理解”，与检索证据/金标“空文件夹不等于
  空库，判断依据是 `collection.count()`”直接矛盾——judge 的 fabricated
  标签与实际生成内容一致，不是 judge 误读；但 judge 仍为 qwen-max
  自动 rubric 评审而非人工事实判定，其标签仅作自动评审限制披露。
  门级放行无误，失败在生成对证据的转述；负样本保留在 raw 中不删除，
  按生成层错误计入 judge 汇总。行为分类的“answered”仅指非拒答输出，
  不等于质量正确（x03 正是 judge incorrect 的 1/8）。
- judge（8 道实质回答）：correct 6 / partially_correct 1（x06）/ incorrect 1
  （x03）；supported 6 / mostly_supported 1 / fabricated 1。引用确定性口径：
  精度与 gold 文件覆盖均值均 1.0、编造引用 0。ask 延迟 mean 8,305ms、
  p95 15,515ms（n=12）；retrieve mean 13ms；judge mean 1,587ms。
  本组数字是 shipped `gap_aware` 在新题集上的表现，不宣称子目标门提升。

## 7. 预算消耗

整场真实调用合计（探针+校准+dev 配对+验收，跨阶段账本累计）：
**139 attempts / 147,222 known tokens**（上限 180 / 180,000，未触顶；
unknown_usage_calls=0）。分拆：探针 1/17；校准 54/55,580（逐对约 1,030
tokens、平均延迟约 4s/对）；dev 配对 44/50,014（两门各 6 题含 judge）；
验收 40/41,611（12 题 gap_aware 单门含 judge）。无可核验单价，不报金额。
dev 配对中子目标门 judged calls 每题 1 次（未触发回退）；校准每对 1 次标注。

## 8. 验证与复现

```bash
.\.venv\Scripts\python.exe -m pytest -q          # 419 passed, 4 skipped（真实门控跳过；含独立验收新增 2 例）
.\.venv\Scripts\python.exe -m compileall -q llm_compass api.py app.py eval tests
.\.venv\Scripts\python.exe -m pip check          # No broken requirements found（本机 venv 含语义依赖）
.\.venv\Scripts\python.exe eval/build_phase8_calibration.py   # 重建校准集+抽检清单
.\.venv\Scripts\python.exe eval/build_phase8_sets.py          # 重建两套题集并隔离校验
.\.venv\Scripts\python.exe eval/simulate_phase8_gate.py       # 离线探针+标注重放（无网络）
# 真实评测（显式门控，需 DASHSCOPE_API_KEY；预算账本 180/180k 跨阶段累计；顺序执行）
.\.venv\Scripts\python.exe eval/run_phase8_real_eval.py --probe
.\.venv\Scripts\python.exe eval/run_phase8_real_eval.py --calibration --smoke6
.\.venv\Scripts\python.exe eval/run_phase8_real_eval.py --calibration
.\.venv\Scripts\python.exe eval/run_phase8_real_eval.py --dev-paired
.\.venv\Scripts\python.exe eval/run_phase8_real_eval.py --acceptance --gate-mode gap_aware
```

新增测试 `tests/test_phase8_gate.py`（30 例，含独立验收新增 2 例）：P1–P16 确定性回归（聚合、span/
chunk 校验、跨 chunk 引用、数值/单位/实体约束、同槽冲突、整输出无效、
strict 对照、服务层 partial/回退/标注超时回退、同步与流式一致、题集合法性）。
密钥扫描：`rg "sk-..."` 仅命中既有测试内假密钥；phase8 结果文件零命中。
默认 CI 不调用真实模型（真实门控跳过）。

## 9. 限制与未验证边界

- 判定器语义短板未消除：校准按预登记 gold 计 wrong_number 仅 2/9、
  安全类 false-supported 11/33，其中确有 slot/scope 语义不对应仍被放行
  （cal-w01、cal-g09），另有同 chunk 上下文外溢混淆（见 §4 独立验收
  区分）。确定性校验（归属/连续性/可机检约束）只能防伪造引用，不能
  证明自然语言蕴含——
  槽位归属判断仍依赖模型，本试验已量化其不可靠程度。若 owner 后续决定
  再试，必须另行预登记并使用全新未触校准/验收集，禁止在本校准集或
  acceptance 集上调 prompt 后重跑宣称提升。
- 小样本：校准 54、dev 配对 6、验收 12，只报计数与 Wilson 区间，不报统计
  显著性、不外推总体误拒率；temperature=0 仍有运行方差（单题差异不作普遍
  结论）。校准/题集为 `machine_reviewed`，待 owner 按清单抽检，非人工验收。
- conflict 类为合成探针（语料无同事实真冲突），真实冲突判定行为未验证；
  多对存在 chunk 上下文外溢（见 §4），其计数按预登记 gold 保留、不重算。
- dev strict counterfactual 因行投影丢失 `subgoal_gate` 未能重算（§5）；
  子目标门在真实服务中的回退触发率仅由离线/单测路径覆盖（dev 6 题未触发）。
- 未触碰边界沿用前序阶段：真实流式中途模型失败（fake 覆盖）、Docker 反代
  缓冲、大语料增量成本、并发压测均不在本阶段范围。

## 10. 独立验收修正（不改历史 raw、题集与预登记计数）

- 治理复核：预登记 `acd5046` 只含本计划、父提交为基线 `a263bc9`，先于
  数据/选择/实现（`063eea2`）；校准与两套端到端题集均为
  `machine_reviewed`，与既往题集 ID/gold span 零重叠，notes、旧 frozen
  与历史结果文件零修改；`PHASE8_CALIBRATION_REVIEW.md` 明示 owner 尚未
  抽检，未冒充人工审核。本阶段 “acceptance” 指新配置名
  `phase8-acceptance-v1`（独立 `machine_reviewed` 集），不是复用旧 frozen
  32 题；旧 frozen 未重跑。同一 acceptance 结果后未再调整授权/口径。
- 数字复算：校准 42/54（分层见 §4）、安全类 11/33、wrong_number 2/9；
  dev 配对两门同为 5/6 且无回退，不证明 partial 误拒减少；默认
  `gap_aware` 的 acceptance 一次运行 4/5、4/4、3/3、系统错误 0，其中
  x01 为检索未召回而非纯证据门误拒，该组数字不证明新门表现。
  预算账本为累计口径：探针 1/17 → 校准文件 55/55,597（含探针种子）
  → dev 文件 99/105,611 → 验收文件 139/147,222，与逐阶段增量
  （1/17、54/55,580、44/50,014、40/41,611）相加一致；不与 phase6/7
  不同题集数字作跨集比较。
- 最小仪器修复：`llm_compass/real_eval.py` 行投影现保留 `subgoal_gate`；
  `eval/run_phase8_real_eval.py` 在明细缺失时对 strict counterfactual
  返回 null 并标注无法重建；新增 2 例回归（投影保留、缺明细不可重建，
  全量离线测试见 §8）。历史 dev raw 不修改、不回填，本轮 strict dev
  counterfactual 不可复算、不可宣称效果。
- 结论：**本阶段没有证明缓解过度拒答。** dev 仅平局且校准安全门未过，
  默认保持 `gap_aware`、子目标模式仅 opt-in；slot/type/scope 证据语义
  校验仍不合格（确定性层不能证明所引 span 回答所问槽位/范围），不建议
  继续盲调阈值或在本校准/acceptance 集上调 prompt 重跑宣称提升。
