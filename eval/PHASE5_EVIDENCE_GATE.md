# LLM Compass 第五阶段 A：三态证据门与覆盖率验证

- 状态：离线实现与规则对照、全量测试均完成；**真实模型冒烟已运行**（phase5 dev 分层 5 题，见第 7 节，结果文件 `eval/results/phase5_dev_smoke_real_eval.json`）；独立验收仍停在 dev（无独立验收集）。
- 基线 commit：`d4d06df`（本地 main）；本任务只在本工作树提交，不合并 main、不推送、不开 PR。
- 结论：选中 **`gap_aware`（必要事实 + 关键缺口，不依赖固定数值阈值）** 为默认门禁模式
  （`EVIDENCE_GATE_MODE=gap_aware`）；纯覆盖率候选 0.4/0.5/0.6 与二元 legacy 仅作对照保留，
  **不宣称任何固定阈值最优**。

## 1. 背景：为什么要三态门

第四阶段真实评测的核心负结果（`eval/PHASE4_REAL_EVAL.md`）：

- frozen partial 8 题中 **7 题的支持证据已进入 top-3，仍被完全拒答**，恰当部分回答 0/8。
  原因不是检索失败，而是原二元 `grade`（yes/no）无法表达“只能部分回答”：
  证据不足以完整回答时直接整体拒答。
- 同期 answerable 误拒 2 题（c04/c06，gold 未进 top-3，属检索失败）、
  unanswerable 正确拒答 8/8、系统错误（生成超时）2 题单独计数。

第五阶段 A 的目标：把二元门扩展为 **yes / partial / no**，用逐事实证据覆盖决定
“完整回答 / 只答有据部分并声明缺口 / 拒答”，且不降低拒答与系统错误分离的既有边界。

## 2. 题集治理解释：为什么新建独立 phase5 dev（先审计，后建集）

对既有题集的审计结论（审计对象：`eval/questions_governed.json`，`phase2-frozen-v1-dev1`）：

| 集合 | 数量 | 状态 | 本阶段可用性 |
| --- | --- | --- | --- |
| legacy | 60 | `legacy_unreviewed` | 历史基线，只读保留 |
| dev（d01–d32） | 32（answerable 24 / partial 4 / unanswerable 4） | `machine_reviewed` | **不直接用于本阶段详细调参** |
| frozen（c01–c32） | 32（answerable 16 / partial 8 / unanswerable 8） | `human_reviewed`（owner 整体确认） | **零触碰**：不调参、不复评、不改题/gold/标签 |

既有 dev 不适合本阶段详细调参的原因（治理问题，非质量问题）：

1. 它已在第二阶段用于检索融合调参与第四阶段冒烟，分布与结论已被“看过”；
2. partial 仅 4 题、unanswerable 仅 4 题，不足以区分部分回答策略；
3. 没有逐事实标注（`necessary_facts`），无法按“必要事实覆盖率”计算与归因。

处置：新建 **独立 `dataset_version=phase5-dev-v1`**（`eval/questions_phase5_dev.json`，
由 `eval/build_phase5_dev.py` 可复现生成）：

- 30 题（answerable 12 / partial 10 / unanswerable 8），每题逐事实标注
  （事实文本、`is_critical`、`is_decisive`、ground-truth `support`、笔记证据）；
- 全部 `split=dev`、`review_status=machine_reviewed`、`review_scope=phase5_dev_worker_generated`：
  worker 基于 notes 原文构造并通过自动校验，**不是 owner 人工审核，不冒充已重新人工评审，
  不得进入 frozen**；
- 隔离强制校验：与既有治理题集无共享 id/query/gold，跨题集最大 query 相似度
  0.535714 < 0.8；gold 逐字唯一、单 chunk；`absence_terms` 确认不在 notes 中；
  既有基线文件（`questions_governed.json`）逐字节未改（测试断言其 `dataset_sha256`
  与 `eval/audit/FREEZE_RECORD.md` 记录一致）；
- 供 owner 抽检的逐事实/句级证据对照：`eval/audit/PHASE5_DEV_REVIEW.md`
  （含笔记文件与行号）。owner 不熟悉全部文档时应基于原文证据对照抽检，
  机器审核不冒充 owner 确认；本阶段不为此设置虚假前置条件，但指标结论的
  人工确认效力以 owner 抽检为准（见第 8 节边界）。

## 3. 三态证据门设计（`llm_compass/evidence_gate.py`）

### 3.1 覆盖率与逐事实判定

- **覆盖率 = 有直接证据支持的必要事实数 / 必要事实总数**（supported / total；
  missing 与 conflict 计为不支持）。0.5 只是初始候选（可能进入部分回答的下限），
  不是通用真理；完整回答要求覆盖率 1.0 且无冲突。
- 模型（grade 节点，提示词含 `检索质量评估员` 标记，与既有调用分类/替身兼容）
  先把问题拆解为必要事实，再逐条给出 `supported|missing|conflict`、`is_critical`、
  `is_decisive`（决定性结论）、证据引用（证据编号或来源文件）与一句话理由。
  证据块带编号【证据1·来源：…】，模型引用的必须是本次实际检索到的证据。
- **代码侧硬校验**（不信任模型自报）：`supported` 必须有非空引用且引用能映射到
  本次检索证据，否则降级为 `missing` 并记录原因
  （`supported_without_evidence` / `evidence_not_in_retrieved`）——
  仅主题相似/背景信息不得算支持，编造引用不得放行。
- 决策由确定性规则对判定结果计算，**不采信模型自报的总体 grade**。

### 3.2 决策规则（候选与选中规则）

| 模式 | 规则 |
| --- | --- |
| `gap_aware`（**选中默认**） | 决定性事实有冲突或任一决定性事实未支持 → `no`（覆盖率 0.5 且缺决定性结论同样拒答）；全部支持且无冲突 → `yes`；决定性全部支持、至少一项支持、其余缺口声明 → `partial`；零支持或空事实 → `no` |
| `threshold_0.4/0.5/0.6`（对照） | 覆盖率 1.0 → `yes`；达到阈值 → `partial`；否则 `no`。不看决定性/冲突 |
| `legacy`（对照） | 覆盖率 1.0 → `yes`，否则 `no`（二元基线，不产生 partial） |

生效决定性集合：显式 `is_decisive` 优先；模型未标注时退回 `is_critical` 集合；
再退回全部事实（保守方向：缺失即阻断）。

### 3.3 异常与兼容处理

- 模型未返回合法结构（非 JSON、空事实、非法 verdict 等）：
  verdict 非法逐条降级 missing；整体不可解析时，纯标记 `yes/no/partial`
  按旧式 token 兼容（合成最小事实集，`coverage_source=legacy_token` 显式标记），
  其余一律 **fail-closed 拒答**（`grade=no`、记录 `parse_error`）。
  旧实现 `"yes" in raw` 子串放行缺陷已消除（测试覆盖）。
- 空证据：检索为空仍走既有 `EMPTY_KNOWLEDGE_BASE` / `NO_RETRIEVAL_RESULT` 分支，
  不进入 grade；grade 内空事实列表同样拒答。
- 语义拒答与系统错误严格分离不变：partial 是 HTTP 200 的正常结构化结果
  （`outcome=partial_answer`），模型超时/限流等仍为系统错误码，不进入语义分母。

### 3.4 对外结构（向后兼容）

`AskResult` / `POST /ask` 在旧字段（`answer/code/outcome/route/grade/sources/
retrieved_count/request_id`）基础上**附加**：

- `answerability`：`answerable` / `partially_answerable` / `not_answerable`
  （chat 路由为 `null`）；
- `evidence_coverage`：覆盖率数值（旧 token 合成时亦有值但来源标记在内部判定中；
  不可解析拒答时为 `null`）；
- `evidence_gaps`：missing/conflict 的必要事实文本列表（用户可理解的缺口说明，
  不含密钥或内部系统提示）；
- `fact_judgments`：逐事实判定明细（事实、verdict、关键/决定性、证据来源、理由、降级标记）。

CLI `--json` 自动包含新字段；CLI 人读模式对 partial 额外打印覆盖说明与缺口；
Web 对 partial 显示“部分回答（证据覆盖 X%）”徽章与缺口列表。
配置：`EVIDENCE_GATE_MODE` 环境变量（默认 `gap_aware`，非法值 `CONFIG_INVALID`）。

### 3.5 partial 行为

- 只回答有直接证据支持的部分；提示词强制要求在回答中明确指出已知缺口
  （笔记未覆盖、无法确定），**不得将未知内容补成推测**；
- `sources` 收窄为 supported 事实实际引用的来源文件（无逐事实明细的旧 token
  回退路径使用检索来源），避免用未支撑来源充数；
- 完整回答路径（`yes`）提示词、引用与来源口径与既有实现保持不变。

## 4. 预登记、选择规则与为什么不选固定 0.5

运行前登记 `eval/experiments/phase5_gate_search_space.json`：候选集合
（legacy、0.4、0.5、0.6、gap_aware）、指标定义与字典序选择规则；
登记后未修改。选择顺序：

1. `decisive_missing_answered_count` 升序（决定性结论缺失仍作答最少）；
2. `retrieval_expected_accuracy` 降序（与按检索真值算的理想 grade 一致率）；
3. unanswerable 违规数升序；
4. answerable 规则误拒数升序（与检索失败误拒分开计）；
5. partial 标签恰当率降序；
6. 平局优先 `gap_aware`，其次数值阈值更低者。

**不选固定 0.5 的理由**（基于本次 dev 实测 + 规则层构造验证）：

1. **结构性盲区**：纯覆盖率不看决定性事实。构造判定覆盖率 0.5 且决定性事实
   missing 时，`threshold_0.5` 给出 partial，而按任务口径必须拒答
   （`tests/test_evidence_gate.py::test_coverage_half_but_decisive_missing_cannot_answer`
   双向断言）。本次离线检索分布恰未实例化该组合（决定性未召回的三题覆盖率同为 0），
   故该缺陷由规则层测试证明、非 dev 检索样本实测——两者都如实记录，不混淆。
2. **粒度依赖**：2 事实题覆盖率只能取 {0, 0.5, 1}，3 事实题只能取 {0, .33, .67, 1}；
   固定数值下限的实际含义随拆解粒度漂移（p22 覆盖率 1/3、决定性有据，
   0.4/0.5 都误拒，gap_aware 正确 partial）。
3. **本次实测不占优**：0.4 与 0.5 在本集同为 29/30（差异仅 p22 的规则误拒），
   0.6 退化为全拒答（21/30）；gap_aware 30/30 且无需调一个无普适依据的常数。
4. **阈值不可外推**：事实拆解数量与重要性权重由问题决定，
   “何种缺口可声明、何种缺口致误导”本质是结构判断而非比例判断；
   gap_aware 把该判断显式化为决定性/冲突规则并逐项留痕。

## 5. 离线对照结果（phase5 dev，n=30，确定性规则模拟）

方法（`eval/run_phase5_gate_eval.py`，结果 `eval/results/phase5_gate_offline_simulation.json`，
报告 `eval/PHASE5_GATE_EVAL_REPORT.md`）：离线 `hash-embed-v1` hybrid 检索（服务默认
top_k=3），逐事实判定为“标注 gold 证据是否在 top-3 命中”的确定性对照（不调用 LLM）。
本层比较**决策规则**，不测量 LLM 逐事实判定准确率；grounded 率在该口径下恒 1.0，不作区分。

| 候选 | yes/partial/no | retrieval_expected 准确率 | 决定性缺失仍作答 | unans 违规 | answerable 规则误拒 | partial 标签恰当率 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| legacy | 10/0/20 | 0.7000（21/30） | 0 | 0 | 0 | 0.0（0/10） |
| threshold_0.4 | 10/8/12 | 0.9667（29/30） | 0 | 0 | 0 | 0.8（8/10） |
| threshold_0.5 | 10/8/12 | 0.9667（29/30） | 0 | 0 | 0 | 0.8（8/10） |
| threshold_0.6 | 10/0/20 | 0.7000（21/30） | 0 | 0 | 0 | 0.0（0/10） |
| **gap_aware（选中）** | 10/9/11 | **1.0000（30/30）** | 0 | 0 | 0 | **0.9（9/10）** |

失败例与归因：

- **p22**（partial，覆盖率 1/3：决定性事实有据、次要事实未进 top-3、一条按标注缺失）：
  gap_aware 正确 partial（声明缺口）；0.4/0.5/0.6 与 legacy 全部误拒。
- **p13–p18、p20、p21**（partial，覆盖率 0.5）：gap_aware 与 0.4/0.5 正确 partial；
  0.6 与 legacy 过度拒答（0.6 的下限恰好卡掉全部 0.5 覆盖题）。
- **p06、p09**（answerable）与 **p19**（partial）：决定性事实未进 top-3、覆盖率 0，
  五个候选一致 `no`。这是**检索失败**而非规则误拒：标签口径 answerable 正常回答率
  10/12、partial 恰当率 9/10 的差额全部来自这三题（已单独归因，不计规则错）。
- 决定性缺失仍作答：本次检索分布下五个候选均为 0（未出现“决定性未召回但其余事实
  召回使覆盖率达标”的题）；该风险由规则层构造测试覆盖（见第 4 节第 1 点）。

## 6. 适用边界（选中规则的局限）

- **判定质量边界**：gap_aware 的输入是模型逐事实判定；模型若把背景信息误标
  supported、或漏标决定性事实，代码硬校验只能拦“无引用/假引用”，不能纠正
  “有引用但引用不支持该事实”的语义错误。真实冒烟（第 7 节，n=5）中判定与标注一致，
  但样本极小且生成层出现缺口声明下的数值泄露（p13），大样本判定准确率仍待后续阶段测量。
- **拆解粒度边界**：必要事实拆得越细，覆盖率数值越不稳定；gap_aware 不用数值，
  但对“拆出几条、哪条决定性”的判断敏感。审计靠 `fact_judgments` 逐项留痕复核。
- **partial 误导边界**：当非决定性关键事实缺失而声明缺口不足以避免误导时，
  本规则仍允许 partial（仅决定性缺失/冲突阻断）。这是显式取舍：
  partial 的推测填充由回答提示词与来源收窄约束，生成质量需真实评测验证。
- **离线绝对值不可外推**：hash 嵌入检索分布与语义后端不同；只读相对比较。
- **抽检边界**：phase5 dev 为 machine_reviewed，指标的人工确认效力待 owner
  基于 `PHASE5_DEV_REVIEW.md` 抽检后才成立；此前不得称独立验收结论。

## 7. 真实模型冒烟（已运行：phase5 dev 分层 5 题）

密钥说明：worker 进程未继承用户级环境变量，探针曾返回 `CONFIG_MISSING`；
经协调者确认后由本机 User 环境变量仅注入当前进程（运行结束即失效，
未打印、未写 `.env`、未提交）。连通性检查通过（679ms，usage 17 tokens）。
冒烟参数运行前固定：生成 `qwen-plus`、评审 `qwen-max`（rubric
`real-judge-rubric-v1`）、temperature 0 / max_tokens 1024 / seed 42、超时 20s/重试 1；
检索为服务默认 hybrid（本地语义嵌入固定 revision + BM25，top_k=3）；
门模式 `gap_aware`（已选方案）。结果：
`eval/results/phase5_dev_smoke_real_eval.json`、`eval/PHASE5_DEV_SMOKE_REPORT.md`
（由第四阶段评测脚本生成，标题已更正为第五阶段冒烟）。
系统错误 0、重试 0；生成 13 calls / 11,195 tokens，judge 3 calls / 5,548 tokens
（probe 17 tokens 另计）；ask 延迟 mean 11,773ms / p95 24,248ms（n=5，含慢首问）；
无可核验价格，只报 token。逐题事实判定质量与失败归因：

| 题 | 行为 | 门判定 vs ground truth | 说明 |
| --- | --- | --- | --- |
| p01（answerable） | false_refusal | grade=no，coverage=0 | **检索失败**：语义 top-3 未召回含 k1 数值的 chunk（证据1 为“用默认值，不调”的工程约束段）；模型对两条事实均判 missing 与实际证据相符，无背景冒充支持。离线 hash 检索中本题覆盖，语义后端此次漏召——后端差异如实记录。 |
| p03（answerable） | answered | yes，coverage=1.0 | 模型 3 条事实全 supported 且引用准确；judge correct/supported，引用精确率/gold 覆盖 1.0。 |
| p07（answerable） | answered | yes，coverage=1.0 | 模型细拆为 6 条事实（标注 2 条）全部 supported，粒度差异未影响结论；judge correct/supported。 |
| p13（partial） | appropriate_partial（旧口径，已修正见下） | partial，coverage=0.5 | 门判定 2/2 与标注一致（决定性 supported、Elasticsearch 默认值 missing），缺口已声明；**生成缺陷**：答案在声明缺口的同句中仍给出“Elasticsearch 中 k1 默认值是 1.5”（把通用默认值迁移归属），judge 判 partially_correct / mostly_supported / appropriate_partial。是“声明缺口但数值泄露”，不是沉默编造，但不合“只答有据部分”的严格口径，须如实计为生成层瑕疵（gate 层无错）。**验收修正后严格口径复评：旧“恰当部分回答 1”不成立**——修复（含输出校验）重跑 p13 时模型两次生成仍泄露（自由生成与一次约束修复均检出 `gap_sentence_contains_number:1.5`），最终确定性模板降级，行为记 `partial_template_fallback`（judge 对模板：faithfulness=supported），不再冒充自由生成恰当。详见第 7.1 节。 |
| p23（unanswerable） | correct_refusal | no，coverage=0 | 两条事实 missing 判定正确，明确拒答。 |

冒烟小结（n=5，方向性而非率值结论）：

- 逐事实判定在“给定检索证据”下 5/5 与标注支持状态一致（含 p01 的证据相对正确），
  代码硬校验未触发降级（模型引用均真实）；拆解粒度可变（p07 的 6 条）不影响三态结论。
- partial 改善的**两种口径不可混用**：离线规则模拟（n=30，partial 标签恰当率 9/10，
  余 1 为检索未召回）证明决策规则本身；真实冒烟（partial n=1）证明真实模型判定能进入
  partial，但生成层有缺口声明下的数值泄露，旧 judge appropriate_partial 表述已在
  第 7.1 节验收修正中撤回（严格口径记模板降级）。
  与第四阶段二元门 partial 0/8（frozen）/0/1（dev 冒烟）相比，门禁层（“答不答、答哪部分”）
  已改善；已答内容有据率在真实口径下受生成泄露限制（judge mostly_supported），
  不能由离线 1.0 外推。扩大真实样本与修复生成提示后复测留待后续阶段，本阶段不据此调参。
- **独立验收集状态：未建立，按治理停在 dev。** 新独立验收集须经 owner 人工确认
  （对照 `eval/audit/PHASE5_DEV_REVIEW.md` 抽检后另行冻结），本阶段不创建、
  不复用旧 frozen 再评（第四阶段 frozen 生成式验收已完成一次且有 guard）。

复现（有密钥环境；密钥仅从系统环境变量读取）：

```powershell
.\.venv\Scripts\python.exe eval\run_real_eval.py --probe-only
$env:EVIDENCE_GATE_MODE="gap_aware"
.\.venv\Scripts\python.exe eval\run_real_eval.py --dataset eval/questions_phase5_dev.json --split dev --smoke `
  --out eval/results/phase5_dev_smoke_real_eval.json --report eval/PHASE5_DEV_SMOKE_REPORT.md
```

### 7.1 验收修正：p13 生成泄露的输出侧校验与模板降级（dev 冒烟复验）

针对 p13“门判对、生成在缺口声明泄露无依据数值”（迁移归属 1.5）的根因做聚焦修正
（不改三态规则/阈值/模式选择，不碰旧 frozen，不建最终验收）：

1. **结构化 partial 输入**（`build_partial_answer_prompt`）：生成输入只含已判 supported
   的事实（逐条带来源）、其对应证据片段与缺失项标签；明确禁止在缺口声明中补入任何
   数值、解释或背景推测。整段未过滤 context 不再进入 partial 生成。
2. **输出侧证据支持检查**（`verify_partial_answer`，确定性）：缺口声明句中出现数值
   （问题原文已有数字除外）即违规；非缺口句数值必须见于有据文本或问题原文；
   有缺口必须含声明句。保守取舍：与缺口同句的合法数字也会被拦截（误伤走修复/模板，
   漏检放行泄露的代价更高）。
3. **有界单次约束修复**：检出违规后以违规清单重提示一次；仍违规则**确定性模板降级**
   （`build_template_partial_answer`：只列有据事实 + 剥离数值后的缺失项 + 来源，
   不调用模型）。生成方式经 `partial_generation`（`llm_verified` / `llm_repaired` /
   `template_fallback`）对用户与评测留痕；行为分类把模板降级记
   `partial_template_fallback` 单独计数，不冒充自由生成 `appropriate_partial`。
   完整回答与拒答路径未改（测试断言其 `partial_generation=None` 且行为不变）。

极小真实复验（原 dev 的 p13 单题，`--ids p13`；结果
`eval/results/phase5_p13_fix_smoke.json`、`eval/PHASE5_P13_FIX_REPORT.md`）：

- 自由生成与一次约束修复**两次均检出** `gap_sentence_contains_number:1.5`（模型顽固
  地把通用默认值 1.5 归属给 Elasticsearch，修复重提示未纠正）→ 模板降级触发；
- 模板答案无 1.5、含决定性事实与缺失项声明；judge 对模板：correctness=partially_correct、
  **faithfulness=supported**（较修复前 mostly_supported 提升）、行为记
  `partial_template_fallback`。引用精确率/gold 覆盖 1.0/1.0。系统错误 0、重试 0；
- token：chat 4 calls / 3,452 tokens（旧跑法 3 calls / 2,407，增量 +1,045/+43%：
  一次修复调用 + 结构化提示更长；judge 1,370）；ask 延迟 7,140ms。
- **结论修正**：此前真实冒烟“恰当部分回答 1”在严格有据口径下**不成立**——旧结论依赖
  judge 对泄露答案的宽容（mostly_supported）；修复后如实记为模板降级成功
  （fail-closed 生效、生成自由度被诚实收窄）。离线口径（规则层 9/10）不受影响；
  真实口径的 partial“成功”自此分为自由生成通过（`llm_verified/repaired` 且 judge 恰当）
  与模板降级两种，不得混计。单次修复在真实 p13 上成功率 0/1，模板是当前可靠防线；
  扩大真实样本验证修复成功率留待后续阶段（本修正为 dev 冒烟口径，不是预登记新搜索）。

复现：`tests/test_evidence_gate.py` 中 p13 回归组（verify 单元、修复/模板服务集成、
API 输出、行为分类）+ 上述真实单题命令（`--ids p13`，需密钥，有界调用）。

## 8. 测试与复现

```powershell
# 环境（本工作树自有 venv，不改主仓库依赖；Python 3.12）
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-semantic.txt

# 题集生成与校验
.\.venv\Scripts\python.exe eval\build_phase5_dev.py
.\.venv\Scripts\python.exe eval\audit_questions.py --check

# 离线规则对照（确定性，无网络/无 LLM）
.\.venv\Scripts\python.exe eval\run_phase5_gate_eval.py

# 静态检查与全量测试
.\.venv\Scripts\python.exe -m compileall -q app.py api.py llm_compass eval tests scripts
.\.venv\Scripts\python.exe -m json.tool eval\questions_phase5_dev.json > $null
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```

- 新增测试：`tests/test_evidence_gate.py`（解析/规则/降级/fail-closed/服务与 API 集成）、
  `tests/test_phase5_dev.py`（题集治理、隔离、预登记、离线结果与基线 sha 不变）。
- 全量结果（本工作树 Python 3.12 venv，含 semantic 依赖）：**261 passed, 3 skipped**（含验收修正新增 13 项）
  （3 skipped 为 Docker 集成、真实 API、真实语义模型的显式开关测试，与基线一致）；
  `compileall` 通过、`pip check` 无损坏、题集校验与 `audit_questions.py --check` 通过；
  离线 `run_eval` / `run_governance_eval` 复现指标与既有基线一致（legacy 四路 Hit@3
  38/54/48/50，governance split_counts 60/32/32 未被本阶段改变）。

## 9. 产物清单（绝对路径）

- 代码：`llm_compass/evidence_gate.py`、`llm_compass/service.py`、`llm_compass/config.py`、
  `llm_compass/eval_schema.py`、`llm_compass/real_eval.py`、`api.py`、`app.py`、
  `scripts/fake_provider.py`、`static/index.html`、`.env.example`
- 题集与评测：`eval/questions_phase5_dev.json`、`eval/build_phase5_dev.py`、
  `eval/run_phase5_gate_eval.py`、`eval/experiments/phase5_gate_search_space.json`、
  `eval/audit/PHASE5_DEV_REVIEW.md`、`eval/PHASE5_GATE_EVAL_REPORT.md`、
  `eval/results/phase5_gate_offline_simulation.json`、
  `eval/results/phase5_dev_smoke_real_eval.json`、`eval/PHASE5_DEV_SMOKE_REPORT.md`（真实冒烟）
- 测试：`tests/test_evidence_gate.py`、`tests/test_phase5_dev.py`、`tests/conftest.py`
- 未做（按任务边界）：登录/限流、提示注入改造、Cross-Encoder、PDF/DOCX、多轮、流式、Redis、
  多智能体、推送/PR、主仓库合并——后续 B/C/D 另起工作树。
