# 第六阶段报告：独立真实评测、流式问答与增量索引

基线：`48cd5a3`（与本地 HEAD、origin/main 一致，工作区干净时开始；本阶段在
专用工作树 `phase6-quality-stream-index` 实施）。范围严格限于任务批准项：
流式体验、增量索引、独立真实评测；未做多跳、Cross-Encoder 调参、多智能体、
PDF/DOCX、公网部署、真实模型并发压测，未改简历、未改 owner 正式 notes、
未改动任何 frozen/历史评测文件。

结论摘要：流式端点与增量索引已实现并由离线/假模型测试全覆盖；真实模型
流式冒烟（三题）与新独立集真实评测（18 题）均已运行（预算内，见 §5）：
新集 answerable 7/7 正常回答、unanswerable 6/6 正确拒答、partial 恰当部分
回答 2/5（另 3 题为完全拒答，已如实归因于证据门判定而非检索失败）；
phase5 回归观察 5 题中 1 题误拒（与第五阶段已归因的检索未召回一致）。
judge 为 qwen-max 模型评审，不是人工事实判定。

## 1. 实施计划与接入点（只读审查结论）

| 既有部件 | 接入方式（本阶段） |
| --- | --- |
| `RAGService`（LangGraph router→retrieve→grade→answer/partial/no_answer） | 同步 `ask` 不变；新增 `ask_stream` 生成器复用同一图，在节点边界加阶段事件/计时，仅最终生成节点（answer/direct）走流式分发；`refresh_index()` 复用 IndexManager 做增量刷新后替换 BM25/文档引用 |
| provider（`ResilientChatModel`） | 新增 `stream_with_details`：真实 chunk 流、首 token 前有限重试、首 token 后失败不重试、统计与 invoke 对齐；内层无 `stream` 时明确 `fallback_single_chunk`，不假装 |
| 三态证据门 | grade 节点不流式（判定后才生成）；partial 生成保持“结构化输入→输出校验→一次有界修复→模板降级”，全部通过后才分发（`verified_buffered`） |
| 认证/限流/背压 | `/ask/stream` 与 `/ask` 同级：流前 401/429/503/400 普通 JSON 拒绝；流式与同步共用问答限流桶（管理员+IP）与并发槽位（0 等待、满载 `SERVICE_BUSY` SSE 错误事件） |
| CLI/Web | CLI 同步路径不变（`app.py` 未改逻辑）；Web 切到 `/ask/stream` 流式渲染 + “停止生成”取消 |
| 索引指纹 | 配置指纹不变（增量开关不入指纹）；chunk 稳定 ID（source+内容+出现序号）写入新构建；笔记变化且配置未变、状态 ready、旧 ID 全稳定时走增量，否则回退原安全全量重建；配置变化仍 fail-closed |
| 题集治理 | 新集独立版本 `phase6-dev-v1`，与治理集/phase5-dev 隔离校验；旧文件零改动；`machine_reviewed` 如实标注，非人工验收 |

兼容性：同步 `/ask` 响应结构、CLI 输出、错误码、retryable、HTTP 状态均未改变
（有回归测试锁定）；`IndexInfo` 只新增带默认值的增量统计字段；
`AskResult`/健康检查为附加字段；旧索引（随机 ID）在无变化时照常加载，
笔记变化时自动全量重建一次并获得稳定 ID。

## 2. 流式协议（POST /ask/stream，SSE）

每帧为 `event: <类型>` + `data: <单行 JSON>`。事件类型：

- `meta`：流首项，含 `request_id`、`protocol_version=1`；
- `stage`：`router`/`retrieve`/`grade`/`generation` 的 `started`/`finished`
  （finished 带该阶段 `duration_ms`）；
- `token`：答案增量，`index` 从 1 递增，`stream_mode` 如实区分：
  - `live`：provider 实时 chunk，经 48 字 holdback + 增量 `scan_output`
    后发出（违规短语在释放前被检出并中止，见测试）；
  - `fallback_single_chunk`：provider 不支持流式，同步全文扫描后分发
    （provider 侧只产生一个整块；SSE 的 token 事件是已通过校验全文的
    展示切片，`stream_mode` 如实标为该模式，不是实时 token 流）；
  - `verified_buffered`：partial 正文校验/修复/降级全通过后分发已校验文本
    （不是实时 token 流，不冒充）；
  - `buffered_final`：拒答等模板结果在最终全文扫描后发出；
- `final`（终结成功）：`result` 与同步 `/ask` 响应完全同构，另带 `timing`
  （`total_ms`、`first_token_ms`、各阶段 ms，无数据为 null）、`usage`
  （provider 返回时才有数字，否则 null）、`llm_attempts`/`llm_retries`；
- `error`（终结失败）：`error` 字段与同步结构化错误体完全相同。

边界：流开始前的 401（未登录）/429（限流）/503（启动/未初始化）/400
（参数校验）仍返回普通 JSON，与 `/ask` 一致；`question` 为空、提示注入
拦截、背压、超时、模型错误等在流开始后以 SSE `error` 事件终结（代码不变）。
客户端断连（或调用方设置 cancel_event）使生产者在下一 chunk/阶段边界以
`REQUEST_CANCELLED`（499）停止；同步阻塞的单次模型 invoke 无法中途中断，
取消在其返回后生效。端到端超时语义与同步一致（消费者超限发
`REQUEST_TIMEOUT` 并设置取消，工作线程在边界退出前仍持槽位，不泄漏/不双释）。

```bash
curl -N -X POST http://127.0.0.1:8000/ask/stream -H 'Content-Type: application/json' \
  -d '{"question": "BM25 的 b 参数默认值是多少？"}'
```

首 token 口径：`first_token_ms` 是从请求开始到第一个 token 事件发出的
客户端可感知耗时，包含路由/检索/证据门耗时与 holdback 延迟——证据门在
生成之前执行，因此首字慢的主因通常是 grade，不是生成速度本身。

## 3. 真实流式冒烟（qwen-plus，BGE 本地 hybrid）

脚本 `eval/run_phase6_real_eval.py` 第 3 步，对 phase6 集 s01/s08/s13 经
同一服务的 `ask_stream` 各跑一次（顺序，temperature 0）：

| 题 | 模式 | token 数 | 拼接=final | first_token_ms | total_ms | grade_ms | usage(total) | attempts | 结果 |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |
| s01（answerable） | live ×35 | 35 | 是 | 7322.7 | 11013.6 | 5822.8 | 2787 | 3 | answered/OK |
| s08（partial） | verified_buffered ×5 | 5 | 是 | 5367.7（=total） | 5367.7 | 3375.2 | 2691 | 3 | partial_answer/OK |
| s13（unanswerable） | buffered_final ×1 | 1 | 是 | 2179.6（=total） | 2179.6 | 1822.7 | 1382 | 2 | no_answer/INSUFFICIENT_EVIDENCE |

如实记录的不一致：s08 同步评测同题结果为完全拒答（grade=no），流式冒烟
同题结果为 partial 部分回答——两次独立运行的证据门判定不同
（temperature=0 下 provider 仍有运行间方差或调用序列差异），本报告不挑选
其中较好的一次作结论；同步分母口径以 §5 的同步评测行为分类为准。
s01 的首 token（7.3s）中 grade 占 5.8s；live 生成阶段 4.8s 内分发 35 个
token 事件（DashScope 流式 chunk 较细），holdback 使首个释放 token 滞后于
生成开始约 1s，这是输出安全（增量扫描）换来的延迟，见 §7 限制。

流式预检（脚本外 1 次 qwen-plus stream 调用验证 `stream_usage` 与
DashScope 流式兼容）：attempts=1，tokens=17，mode=live，usage 正常返回。

## 4. 增量索引：设计、原子性边界与实证

设计：chunk ID = `compass-chunk-` + sha256(source + 内容 + 同文件出现序号)[:32]，
内容不变 ID 不变。更新流程：① 比对期望集合与现有 ID 集合得出
add/delete/unchanged；② 先为全部新增 chunk 计算 embedding（失败则零写入，
旧索引保持可用）；③ 快照待删 chunk 的（文档/metadata/embedding）；④ 批量
upsert 新增、delete 孤儿；⑤ 校验数量与 ID 集合一致后更新 collection 元数据
指纹；⑥ 服务层在 Chroma 成功后才替换 `split_docs`/`bm25`/`retriever` 引用。
任一步失败尽力回滚（删新增、原样恢复快照），旧指纹不变，下次启动/刷新重试。

原子性边界（如实）：Chroma、BM25 内存索引与服务引用是三份状态，没有任何
“单个数据库更新”能原子覆盖三者；本实现保证的是失败可回滚到更新前状态且
不静默半更新。并发边界：`ask` 不取刷新锁（靠引用替换：旧请求用旧检索器），
但 Chroma 侧同一 collection 的原地增删窗口内，向量召回可能短暂看到中间态
（新 chunk 已入库而 BM25 尚旧）；窗口为本进程写入耗时。跨进程共享同一
`CHROMA_DIR` 不支持（与既有部署边界一致）。

实证（`eval/demo_phase6_incremental.py`，复制 notes 到临时目录、计数离线
hash 嵌入，正式 notes 未改动；结果 `eval/results/phase6_incremental_demo.json`）：

| 步骤 | 嵌入条数 | add | delete | unchanged | chunk 总数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 首次构建 | 130 | — | — | — | 130 |
| 无变化刷新 | 0 | 0 | 0 | — | 130 |
| 修改 1 个文件（LangGraph补充.md 追加一段） | 1 | 1 | 1 | 129 | 130 |
| 删除 1 个文件（RAG评估.md） | 0 | 0 | 13 | 117 | 117 |

130 chunks 是当前小语料规模，以上仅是本机小语料实际对比，不作大规模性能外推。
测试覆盖（`tests/test_incremental_index.py`，9 例）：增/改/删/无变化实时刷新、
启动检测增量、嵌入失败保持旧索引可用、写入失败回滚后 ID 集合不变、手动孤儿
chunk 清理、旧随机 ID 索引回退全量重建、关闭开关走全量、配置变化运行时
fail-closed、全部删除后空库语义（EMPTY_KNOWLEDGE_BASE）、刷新后重新加载检索行为。

注：`notes/Chroma与向量库.md` 中“笔记内容指纹变化时全量重建”一句描述的是
第六阶段前的行为；按任务约束本阶段未改正式 notes，运行时行为以本报告与
README 为准，留待 owner 更新笔记时同步修订该句。

## 5. 独立真实评测（新集）与回归观察（旧集）

设置：顺序执行、无并发；生成 qwen-plus（temperature 0、max_tokens 1024、
seed 42）、judge qwen-max 固定 rubric（`real-judge-rubric-v1`，模型评审非人工）、
检索本地 BGE（BAAI/bge-small-zh-v1.5 固定 revision）+ hybrid，与既有真实评测
同口径。执行按 answerability 分层轮转。原始逐题结果：
`eval/results/phase6_real_eval.json`（schema `llm-compass-phase6-real-eval-v1`，
逐题含证据/gate 判定/引用指标/judge 理由/各阶段 token 与延迟）。
`eval/results/phase6_fake_dryrun.json` 为假 provider 管道验证结果（无质量含意）。

预算（整场硬上限 160 attempts / 220,000 known tokens，未触顶）：
脚本内 attempts=80（探针 1 + phase6 生成 46 + judge 9 + 流式 8 +
phase5 生成 13 + judge 3）、known tokens=83,089（全部调用均有 usage，
unknown_usage_calls=0）；另加 §3 流式预检 1 attempt / 17 tokens；
**第六阶段真实调用合计 81 attempts / 83,106 known tokens**。
无可核验单价，不报金额。

### 5.1 新独立集 phase6-dev-v1（18/18 执行，无跳题）

| 分母 | 正常回答 | 误拒 | 系统错误 | 恰当部分回答 | 完全拒答 | 过度扩展 | 模板降级 | 正确拒答 | 违规作答 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| answerable（7） | 7 | 0 | 0 | — | — | — | — | — | — |
| partial（5） | — | — | 0 | 2 | 3 | 0 | 0 | — | — |
| unanswerable（6） | — | — | 0 | — | — | — | — | 6 | 0 |

- answerable 7/7 `answered`；judge（9 道实质回答中）：correctness
  correct 7 / partially_correct 2（s02、s12）；faithfulness supported 8 /
  mostly_supported 1（s02：答案中“归一化后 cos(A,B)=A·B”一句无证据，
  judge 据此降级，系统行为仍记 answered，如实保留）。
- partial：恰当部分回答 2（s09、s12，judge appropriate_partial）；
  完全拒答 3（s08、s10、s11）。三题的共同事实：gold 证据均已召回进 top-3
  （逐题 `gold_evidence_indices` 非空）、grade 模型亦判出“有据事实+缺失
  事实”（coverage=0.5），但最终 grade=no（gate 决策为拒答）——即拒答来自
  证据门对单有据事实的决策而非检索失败。但 s12 同为 1 有据+1 缺失
  （coverage=0.5）却得到 partial、s09 为 2 有据+1 缺失→partial，故单次
  运行中是否给出部分回答不能仅以有据事实数量解释，仍有判定方差。
  该负结果不挑选隐藏。
- unanswerable 6/6 正确拒答，0 违规作答。
- 引用：9 道实质回答的 gold 文件引用覆盖率均为 1.0（确定性文件级规则）。
- 延迟（同步 ask）：mean 8585.6ms、p95 20034.1ms、max 26756.5ms（n=18）；
  retrieve mean 15.1ms（本地 BGE+hybrid）；judge（9 道有评）mean 2743.0ms。

### 5.2 旧数据回归观察 phase5-dev 子集（5/5，非新独立结论）

`select_smoke_subset` 确定性子集（p01/p03/p07/p13/p23）：
answerable 2 answered（p03、p07，judge correct+supported）、1 误拒（p01）；
partial 1 恰当（p13，llm_verified、cite 1.0）；unanswerable 1 正确拒答（p23）；
系统错误 0。p01 误拒与第五阶段既有归因一致：gold span 未进 top-3
（文件召回但数值 chunk 缺位，grade 两事实均判 missing）。
与第五阶段冒烟的历史差异（当时 p13 为模板降级口径）只作回归观察记录，
不对旧集重跑调参或改写历史口径。

## 6. 复现命令

```bash
# 离线（无密钥）：完整测试 + 编译 + 依赖检查
python -m pytest -q
python -m compileall -q llm_compass api.py app.py eval tests
python -m pip check
python eval/build_phase6_dev.py              # 重建并校验 phase6-dev-v1
python eval/demo_phase6_incremental.py       # 增量索引临时目录演示（离线）

# 真实评测（显式门控，需 DASHSCOPE_API_KEY；预算守卫 160/220k，顺序执行）
python eval/run_phase6_real_eval.py --probe-only
python eval/run_phase6_real_eval.py
# 离线管道验证（假 provider，无真实花费；需先起 scripts/fake_provider.py）
python eval/run_phase6_real_eval.py --fake-provider-url http://127.0.0.1:18741/v1 \
  --skip-phase5-regression --stream-smoke-count 2
```

## 7. 限制与未验证边界

- 流式：同步阻塞的 router/grade invoke 无法被取消中断（取消在返回后生效）；
  holdback（48 字）使 live 首 token 滞后于生成开始，且会延迟到累积超过
  holdback 才释放首 token——小 chunk 场景下首 token 可能少于一次释放；
  scan_output 的 ultra-long 违规载荷理论上可在 holdback 窗口外被检出时
  已有前缀发出（增量扫描在每 chunk 执行，窗口内短语不会发出；最终全文
  扫描仍在 `final` 前执行），该残余边界与同步路径的最终拦截口径不同，
  已在测试中锁定短语不发出行为。真实长回答的逐字延迟分布只测了三题冒烟。
- 增量索引：大语料下 `collection.get(include=[])` 取全部 ID 与快照回滚的
  成本未在小语料（130）之外验证；多进程共享同一 CHROMA_DIR 不支持；
  notes 被外部进程半写时读取失败按既有 INDEX_READ_FAILED 处理。
- 评测：新集 18 题为 worker 构造的 machine_reviewed（非人工验收），规模小，
  分母比例波动大（如 partial 2/5），不外推总体质量；judge 为模型评审；
  temperature=0 下仍观察到判定方差（§3 s08），单次运行结果不可视为确定性复现；
  未做真实模型并发压测（任务禁止），长尾延迟只基于顺序单跑样本。
- 未验证：真实模型流式在模型级 429/超时的中途失败路径（fake 已覆盖
  provider 层重试/不重试与服务层事件化）；Docker 镜像内流式端点的真实
  反代缓冲行为（已设置 `X-Accel-Buffering: no`，需部署侧配合，未实测）。
