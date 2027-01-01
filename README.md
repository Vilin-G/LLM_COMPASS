# LLM Compass · 学习笔记智能问答助手

> 基于 RAG 与 LangGraph 的个人学习笔记问答应用：把学习笔记变成可以提问、可以溯源的知识库。

## 演示视频

[▶ 观看演示视频 `docs/demo/llm-compass-demo.mp4`](docs/demo/llm-compass-demo.mp4)

> 约 66 秒纯字幕实拍演示（1920×1080 / 30fps / H.264 / 无音轨，约 4.7 MB）：素材来自 8080 真实服务录屏，仅做剪辑、等待段 3× 加速与字幕烧录，未重录产品问答。

- **多轮证据门问答与出处阅读**：管理员登录后问“BM25 的 b 参数默认值是多少？它控制什么？”，证据链实时推进并流式作答，点开引用书签在“出处阅读”抽屉核对 `检索算法.md` 真实索引片段；同一会话追问“那它取 0 的时候会发生什么？”，后端指代改写后复用同一 RAG 链路。
- **笔记外语义拒答**：新建会话问“特斯拉 2026 年第四季度财报的毛利率是多少？”，三态证据门逐事实判定笔记未覆盖，返回 `INSUFFICIENT_EVIDENCE` 与“书房查无实据 / 证据不足 · 已拒答”卡片，而不是编造答案或报错；随后切回历史会话可见多轮对话与引用完整回显。
- **双角色与增量索引等真实能力**：登录页展示管理员登录与访客入口（双角色隔离），知识资料库 5 篇笔记 · 130 个索引片段只读预览；片尾汇总流式 SSE、三态证据门 `gap_aware`、部分回答输出校验与模板降级、增量索引与 Cross-Encoder 预登记负结果（默认禁用）。

仓库已核验数据：后端 pytest **475 passed / 4 skipped**、前端 vitest **151 passed**（18 个测试文件）、GitHub Actions run [53137159771](https://github.com/Vilin-G/LLM_COMPASS/actions/runs/53137159771) 的 `test` 与 `frontend` 双 job success（录制时 main 为 `0e77060`）。

## 项目简介

LLM Compass 是一个基于个人学习笔记的检索增强生成（RAG）问答应用。它将 `notes/` 目录下的 Markdown 笔记切块并存入 Chroma 知识库；用户提问时，系统先判断问题类型，再检索相关片段并判断证据是否足够，由大模型生成带来源引用的回答。

项目提供命令行和网页两种使用方式，并补齐了第一阶段工程化基线：统一应用服务、可解释的错误分类、外部调用有界超时与有限重试、索引配置版本化与安全重建、pytest 测试、GitHub Actions CI，以及可离线复现的检索对照评测。第二阶段进一步完成题集治理（legacy/dev/frozen 隔离、answerability 分母）、独立 dev 32 题、本地 CPU 真实语义 Embedding（BAAI/bge-small-zh-v1.5 固定 revision）接入、dev 检索实验与错例归因、有限融合参数实验，以及 frozen 32 题的一次性最终验收。

## 功能特性

- **多笔记加载**：自动加载 `notes/` 目录下的 Markdown 文档，支持新增、修改和删除。
- **索引指纹与安全重建**：同时校验笔记内容指纹与嵌入/索引配置指纹；笔记变化自动重建，嵌入模型或关键索引配置变化时拒绝静默复用旧索引。
- **RAG 智能问答**：LangGraph 图流程 `router → retrieve → grade → answer / no_answer`，先检索再判定证据是否足够，不足时明确拒答。
- **来源引用与结构化返回**：回答返回 `sources`、`route`、`grade`、`outcome` 与 `code`，而不是只返回一段文本。
- **统一应用服务**：CLI、FastAPI、Web 前端、评测脚本都复用同一套核心实现，避免逻辑分叉。
- **错误分类与可靠性**：稳定错误码、HTTP 状态、`request_id`、有限重试、密钥脱敏日志；区分配置、参数、依赖、空库/无结果、证据不足、模型超时/限流与索引读写错误。
- **可复现检索评测**：60 题真实笔记评测集，支持向量、BM25、向量+BM25+RRF 与 `hybrid+rerank` 四组；输出 Hit@3、Hit@4、MRR、nDCG、延迟均值/p95 和 Markdown 报告。
- **真实语义 Embedding 与 dev 实验**：可选本地 CPU 语义后端（`BAAI/bge-small-zh-v1.5` @ `7999e1d3359715c523056ef9478215996d62a620`，MIT，512 维，查询指令/归一化/依赖固定）；独立 dev 32 题（`machine_reviewed`，非人工审核）只用于开发迭代；支持逐题候选来源/排名/融合前后位置/延迟/归因，按预登记有限空间做融合参数实验。
- **frozen 一次性验收**：frozen 32 题只做一次静态检索最终验收，重复运行被脚本 guard 拒绝；生成式拒答/部分回答未运行真实生成模型时明确标为“未评测”，不伪造。
- **三态证据门（第五阶段）**：`grade` 门由二元 yes/no 扩展为逐事实判定的 yes/partial/no——模型逐条判定必要事实（supported/missing/conflict、是否关键/决定性、证据引用），代码硬校验直接证据真实性后按确定性规则决策（选中 `gap_aware`：决定性事实缺失即拒答，即使覆盖率达标；部分回答只答有据部分并声明缺口）。`POST /ask` 附加返回 `answerability`、`evidence_coverage`、`evidence_gaps`、`fact_judgments`（旧字段不变）；模式由 `EVIDENCE_GATE_MODE` 控制（`gap_aware` 默认，`threshold_0.4/0.5/0.6`/`legacy` 为对照）。独立 phase5 dev（`phase5-dev-v1`，machine_reviewed，30 题逐事实标注）离线对照：gap_aware 30/30 与理想一致，固定 0.5 为 29/30、0.6 与二元为 21/30；真实模型冒烟（dev 分层 5 题）已运行：正常回答 2、正确拒答 1，p01 误拒经归因为语义检索未召回（含数值 chunk 未进 top-3）而非判定错误；p13 生成层缺口声明数值泄露已做验收修正——partial 生成改为结构化输入 + 输出侧证据校验 + 单次有界修复/确定性模板降级，真实单题复验两次泄露均被拦截、模板答案 judge faithfulness=supported，行为诚实记 `partial_template_fallback`（旧“恰当部分回答 1”在严格口径下撤回）；独立验收留待 owner 确认后另行冻结，详见 `eval/PHASE5_EVIDENCE_GATE.md` 第 7.1 节。
- **流式问答（第六阶段）**：新增 `POST /ask/stream`（SSE），与同步 `/ask` 共用同一图流程、证据门、认证、限流与并发背压。事件为 `meta`/`stage`/`token`/`final`/`error`：`final` 的 `result` 与 `/ask` 响应完全同构，另带 `timing`（总耗时、首 token、router/retrieve/grade/generation 分阶段毫秒，无数据为 null）与 provider 实际返回的 `usage`（无则 null）。真实模型支持流式时逐 chunk 发出（`stream_mode=live`，发出前经 holdback+增量输出扫描）；provider 不支持时回退单块并如实标记 `fallback_single_chunk`；partial 回答仍先做输出校验/一次有界修复/模板降级，全部通过后才以 `verified_buffered` 分发；拒答模板为 `buffered_final`。流开始前的 401/429/400/503 拒绝仍是普通 JSON，流后错误以 SSE `error` 事件给出同一结构化错误体；客户端断连设置取消事件，生产者在下一 chunk/阶段边界停止。网页已切换到流式端点（带“停止生成”）。
- **增量索引（第六阶段）**：chunk 获得确定性稳定 ID（source+内容+出现序号哈希）；笔记新增/修改/删除时只对变化 chunk 做 embedding 与增删（孤儿 chunk 清理），无变化刷新零嵌入；先嵌入后写入、失败回滚并保持旧指纹，Chroma 更新成功后才替换 BM25/文档引用（`RAGService.refresh_index()`）。配置指纹变化仍 fail-closed，旧随机 ID 索引自动回退全量重建；`INDEX_INCREMENTAL_ENABLED=0` 可关回全量路径。临时目录实证（130 chunks 小语料）：改一个文件只嵌入 1 条、删一个文件 0 嵌入只删 13 条，见 `eval/PHASE6_REPORT.md`。
- **多轮会话（后端）**：新增 `/conversations*` 会话 CRUD 与会话内 SSE 提问（`POST /conversations/{id}/ask`，与 `/ask/stream` 完全同构的 meta/stage/token/final/error，外加 `conversation_id` 与 final 的 user/assistant 消息 ID），会话独立 SQLite 持久化（`CONVERSATION_DB_PATH`，不进 Chroma/BM25）；只有定稿轮次成对落库，超时/异常/断连不落残缺轮次；非首轮做带短超时与确定性降级的追问改写后复用同一 RAG 链路，问答限流/并发槽位与 `/ask` 同桶。契约见 `docs/CONVERSATION_API.md`。`RAGService` 保持无会话状态，`ask`/`ask_stream` 重复外圈已收敛为共用 seam。
- **子问题级证据门（第八阶段，负结果：默认保持 `gap_aware`）**：新增 opt-in 模式 `subgoal_v1`/`subgoal_v1_strict`（`gate_version=v3-subgoal`）——模型只做子目标抽取/候选标注（requested slot/type/scope、candidate answer、evidence chunk_id 与逐字连续 span），不输出放行指令；程序校验 chunk 归属、span 真实性与数字/单位/实体/时间可机检约束后，由确定性逐子目标状态机聚合（全部必要支持→yes、≥1 支持→partial、无一支持→no、背景不参与）；整输出无效或标注异常回退 `gap_aware` 并记录 `subgoal_gate`（fallback 原因/每子目标状态/judged calls），同步与 SSE 共用。判定器单独校准（54 对，`machine_reviewed`）未过预登记安全门槛：安全类 false-supported 11/33（wrong_number 仅 2/9；含 slot/scope 语义不对应仍放行与同 chunk 上下文外溢混淆，详见报告 §4）、整体 42/54 < 44；dev 同题配对两门同为 5/6。故默认仍为 `gap_aware`，不切换；partial 未被证明减少误拒。详见 `eval/PHASE8_GATE_PLAN.md` 与 `eval/PHASE8_GATE_REPORT.md`。
- **单管理员安全基线（第五阶段 B）**：Web 登录/登出、服务端可撤销会话、PBKDF2 高迭代独立 salt 密码哈希、单独随机 API bearer token（哈希存储）、登录/问答固定窗口限流、提示注入确定性护栏；`SECURITY_MODE`/`AUTH_REQUIRED` 默认 `auto`（本机 loopback 开发免登录，不破坏 pytest/CLI/fake 压测），Docker 与非 loopback 绑定强制 `required` 且未配置管理员哈希时 `/readyz` 以 `AUTH_NOT_CONFIGURED` fail-closed（503）。未登录 API 401、页面跳登录、`metrics`/健康详情严格脱敏。初始化、威胁矩阵与边界见 `SECURITY.md`。
- **真实 Cross-Encoder 重排（第五阶段 C，显式 opt-in，默认不启用）**：新增可插拔真实本地 Cross-Encoder 重排（`BAAI/bge-reranker-base` @ `2cfc18c9415c912f9d8155881c133215df768a70`，MIT，278M 参数/1.11GB 权重，中英，CPU `predict` 句对打分），由 `RERANK_BACKEND=none|lexical|cross_encoder` 控制（默认 `none` = 既有生产路径，不加载模型、不因未下载权重失败）；指定 `cross_encoder` 且依赖/模型/输出不可用时以 `RERANK_*` 错误 fail-clear，绝不静默回退词面重排。rerank 不进入向量索引指纹，切换策略不重建索引。在新建独立 `phase5-rerank-dev-v1`（32 题，machine_reviewed，未评测过任何 reranker；phase2 dev 只作次级复现）上预登记对比的结论是**默认禁用**：Cross-Encoder 相对无重排 hybrid 的 nDCG@3 0.8814→0.9276、Hit@3 持平 23/24，但关键词 nDCG@3 0.9539 未达到 BM25 1.0000−0.02 的预登记保护线，且逐题纯重排约 4.1s（加载 2.26s、RSS 差约 1383MiB），质量不优于 35ms 的 lexical（24/24、0.9484）；详见 `eval/PHASE5_RERANK_REPORT.md`。
- **测试与 CI**：pytest 覆盖核心检索/图流程、API 正常与异常、配置校验、超时重试边界、空库/无结果/证据不足、索引配置变化；GitHub Actions 执行编译检查、pytest 与离线评测复现检查。

## 界面

![正常回答与来源引用](static/screenshots/ui-answer.png)

检索到的片段不足以回答时，明确拒答而不是编造：

![拒答](static/screenshots/ui-refuse.png)

```bash
# Windows PowerShell
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
# Linux / macOS
.venv/bin/python -m uvicorn api:app --host 127.0.0.1 --port 8000
# 然后打开 http://127.0.0.1:8000
```

前端现在消费 `POST /ask/stream` 的 SSE 事件：token 增量先行渲染，最终以 `final` 事件的结构化 `result`（与 `POST /ask` 同构的 `sources`、`route`、`code` 与 `request_id`）为准替换；请求失败时显示错误码、说明、提示和 `request_id`，与 CLI/API 保持一致。运行中可点“停止生成”取消。

## 技术栈

- 语言与运行时：Python 3.12（`.python-version`、CI 与本地一致）
- 编排框架：LangChain、LangGraph
- 检索：Chroma 稠密向量检索、jieba + BM25 稀疏检索、RRF 倒数排名融合、可插拔 rerank 接口（内置本地确定性词面重排；可选真实本地 Cross-Encoder 重排 `BAAI/bge-reranker-base`，显式 opt-in 且默认不启用）
- 模型服务：OpenAI 兼容接口（聊天模型、嵌入模型）；本地 CPU 真实语义 Embedding 可选（`sentence-transformers` + `BAAI/bge-small-zh-v1.5`，模型缓存在用户目录，不进工作树）；本地 CPU 真实 Cross-Encoder 重排可选（同栈 `sentence-transformers` CrossEncoder，权重缓存在用户目录，不进工作树）
- Web 服务：FastAPI + Uvicorn
- 前端：Vue 3 + Vite + ant-design-x-vue（`frontend/`，构建后由 FastAPI 托管；无构建产物时回退原生页）
- 配置管理：python-dotenv + 启动校验
- 测试与 CI：pytest、httpx、GitHub Actions

## 系统架构

```mermaid
flowchart TD
    A[CLI / FastAPI / Web / pytest fake] --> S[llm_compass.service.RAGService]
    S --> R{router 判断类型}
    R -->|chat| C[direct_answer]
    R -->|notes| T[retrieve: 向量 + BM25 + RRF]
    T -->|无片段| E[no_answer: NO_RETRIEVAL_RESULT / EMPTY_KNOWLEDGE_BASE]
    T --> G{grade 评估证据}
    G -->|yes| F[answer 带来源回答]
    G -->|no| N[no_answer: INSUFFICIENT_EVIDENCE]
    F --> O[结构化 AskResult]
    N --> O
    C --> O
    E --> O
```

### 请求流程

1. 校验配置与参数；缺失配置返回可操作的 `CONFIG_MISSING` / `CONFIG_INVALID`。
2. 用户提问进入 `router`，判断是学习类问题还是闲聊；闲聊直接回应。
3. 学习类问题进入 `retrieve`：向量召回 top 20 + BM25 召回 top 20，用 RRF（k=60）融合，取前 3 条。
4. 检索为空时直接区分为 `EMPTY_KNOWLEDGE_BASE`（无笔记/空库）或 `NO_RETRIEVAL_RESULT`（有语料但无结果），不再调用模型编答案。
5. 有片段时由 `grade` 判断证据是否足够；不足则 `INSUFFICIENT_EVIDENCE` 拒答；足够则生成带来源回答。
6. 所有外部模型/嵌入调用带单次超时与有限重试；错误返回稳定错误码、HTTP 状态和 `request_id`。

## 项目结构

```text
.
├── app.py                     # CLI 入口（兼容旧函数薄封装）
├── api.py                     # FastAPI 入口：/ask、/livez、/readyz、/health、/metrics、网页入口
├── llm_compass/
│   ├── config.py              # 环境加载、配置校验、索引配置指纹
│   ├── errors.py              # 错误码、HTTP 状态、密钥脱敏
│   ├── providers.py           # Chat/Embedding 客户端、超时与有限重试
│   ├── offline.py             # 离线确定性哈希嵌入（评测/测试用，不是语义模型）
│   ├── semantic.py            # 本地真实语义嵌入（固定模型/revision/指令/归一化/超时/错误边界）
│   ├── cross_encoder.py       # 本地真实 Cross-Encoder 重排（固定模型/revision/batch/max_length/超时/输出校验；不可用 fail-clear）
│   ├── indexing.py            # 加载/切块、Chroma 索引版本、状态与安全重建
│   ├── retrieval.py           # 向量、BM25、RRF、可插拔 rerank 与统一命中定义
│   ├── service.py             # RAGService 与 LangGraph 图流程（端到端超时/并发背压）+ 三态证据门接入
│   ├── evidence_gate.py       # 第五阶段三态证据门：逐事实判定解析/硬校验与 gap_aware 等决策规则
│   ├── metrics.py             # 轻量进程内指标（/metrics 计数与延迟汇总）
│   ├── security.py            # 第五阶段 B 单管理员认证：密码哈希、会话、限流、审计
│   ├── prompt_guard.py        # 第五阶段 B 提示注入确定性护栏（问题/文档/输出三档扫描）
│   ├── evaluation.py          # 评测集校验、Hit/MRR/nDCG/延迟计算、answerability 分母与拒答/系统错误分离
│   ├── eval_schema.py         # v3 题集治理 schema、旧格式迁移、gold/chunk/split/frozen 校验
│   ├── audit.py               # 词面/实体重合、近重复、溯源与复核清单
│   ├── experiments.py         # @3/@4 指标、错例归因、融合选择规则与模式对比
│   └── real_eval.py           # 第四阶段真实端到端评测：逐题证据/引用/token、拒答与部分回答分类、LLM judge、聚合指标
├── static/index.html          # 网页聊天界面（右上角退出登录）
├── static/login.html          # 管理员登录页（强制认证时 / 的跳转目标）
├── SECURITY.md                # 安全基线：默认策略、初始化、威胁矩阵、演示与剩余边界
├── notes/                     # 知识库源文件（Markdown）
├── eval/
│   ├── questions.json         # 60 题分层检索评测集（q01-q30 保留并核对，q31-q60 新增）
│   ├── questions_governed.json# 治理题集：legacy 60（未重审）+ frozen 32（owner 整体确认）+ dev 32（machine_reviewed）
│   ├── audit_questions.py     # 题集审计/逐题数据/owner 复核清单/冻结记录生成（支持 --check）
│   ├── run_governance_eval.py # 分层四路基线与 frozen 正式验收检索基线（answerability 分母、来源/题型/重合分层）
│   ├── audit/                 # 审计报告、逐题数据、复核清单、冻结记录、分层与 frozen 基线
│   ├── FREEZE_RULES.md        # legacy/dev/frozen 冻结规则
│   ├── PHASE2_RETRIEVAL.md    # 第二阶段第二部分：dev/真实语义/归因/融合规则/负结果说明
│   ├── experiments/           # 预登记 fusion_search_space.json 与 dev 实验报告 DEV_REPORT.md
│   ├── results/               # 机器可读结果（离线/真实 provider/dev 实验/frozen 验收分别存放）
│   ├── README.md              # 评测与题集治理说明（schema/口径/命令）
│   ├── download_semantic_model.py # 下载/校验固定 revision 语义模型（用户缓存，失败报错）
│   ├── retrieval_harness.py   # 逐题候选/融合/重排/延迟/归因 harness
│   ├── run_phase2_experiments.py # dev 实验入口（只允许 dev）
│   ├── run_frozen_acceptance.py  # frozen 一次性最终验收（重复运行被拒）
│   ├── run_real_eval.py          # 第四阶段真实模型端到端评测（dev 冒烟 + frozen 生成式验收，重复运行被拒）
│   ├── questions_phase5_dev.json # 第五阶段独立 dev（phase5-dev-v1，30 题逐事实标注，machine_reviewed）
│   ├── build_phase5_dev.py       # 生成 phase5 dev 与 owner 抽检对照（eval/audit/PHASE5_DEV_REVIEW.md）
│   ├── run_phase5_gate_eval.py   # 第五阶段三态门离线规则对照（确定性模拟，不调用 LLM）
│   ├── PHASE5_EVIDENCE_GATE.md   # 第五阶段设计/治理/选择理由/边界与真实模型状态
│   ├── PHASE5_GATE_EVAL_REPORT.md # 离线对照指标与失败例（脚本生成）
│   ├── questions_phase5_rerank_dev.json # 第五阶段 C 独立 rerank dev（phase5-rerank-dev-v1，32 题，machine_reviewed；不进入治理题集 sha）
│   ├── build_phase5_rerank_dev.py # 生成 rerank dev 与 owner 抽检对照（eval/audit/PHASE5_RERANK_DEV_REVIEW.md）
│   ├── experiments/phase5_rerank_search_space.json # 运行前登记的有限候选与选择守门（融合参数不搜索）
│   ├── run_phase5_rerank_eval.py # 第五阶段 C 真实 Cross-Encoder 对照评测（主 dev 选择；phase2 dev 只作次级复现）
│   ├── download_rerank_model.py  # 下载/校验固定 revision Cross-Encoder 模型（用户缓存，失败报错）
│   ├── PHASE5_RERANK_REPORT.md   # 第五阶段 C 完整报告：模型/治理/预登记/质量×延迟/坏例审查/最终建议（脚本生成）
│   ├── run_phase5_final_auth_check.py # 第五阶段 D 强制认证全链路验收（真实 uvicorn+fake，随机临时凭据）
│   ├── run_phase5_final_smoke.py # 第五阶段 D 认证 HTTP 真实模型 smoke（qwen-plus+本地 bge hybrid）
│   ├── run_phase5_final_load_check.py # 第五阶段 D fake 链路 20 并发小压测（不碰真实模型）
│   ├── PHASE5_FINAL_INTEGRATION_REPORT.md # 第五阶段 D 最终联调验收报告（含 owner 本机配置步骤与边界）
│   ├── PHASE5_FINAL_REAL_EVAL_SMOKE.md # 第五阶段 D judge/token 直连批次报告（机器评审）
│   ├── questions_phase6_dev.json # 第六阶段独立 dev（phase6-dev-v1，18 题 machine_reviewed；非人工验收）
│   ├── build_phase6_dev.py       # 生成 phase6 dev 并做 gold/单 chunk/absence/隔离校验
│   ├── run_phase6_real_eval.py   # 第六阶段真实评测（探针+新集+流式冒烟+phase5 回归观察；预算守卫，可 --fake-provider-url 离线验证）
│   ├── demo_phase6_incremental.py # 第六阶段增量索引临时目录演示（计数嵌入对比，输出 JSON）
│   ├── PHASE6_REPORT.md          # 第六阶段报告：流式协议/增量实证/真实评测分母与预算/限制（结果数字以此为准）
│   ├── PHASE7_GATE_PLAN.md / PHASE7_GATE_REPORT.md # 第七阶段 necessity 门预登记与负结果报告（默认保持 gap_aware）
│   ├── PHASE8_GATE_PLAN.md       # 第八阶段预登记：子目标级证据门规则/候选/校准门槛/预算（编码前冻结）
│   ├── calibration_phase8.json   # 第八阶段判定器校准集（54 对子问题—证据，machine_reviewed；conflict 为合成探针）
│   ├── build_phase8_calibration.py / build_phase8_sets.py # 校准集与 phase8 dev/acceptance 题集构建器（隔离校验强制）
│   ├── questions_phase8_dev.json / questions_phase8_acceptance.json # 第八阶段端到端题集（各 12 题，machine_reviewed）
│   ├── run_phase8_real_eval.py   # 第八阶段真实评测四阶段运行器（探针/校准/dev配对/验收；预算账本 180 次/18 万 tokens）
│   ├── simulate_phase8_gate.py   # 第八阶段离线确定性探针汇总（无模型；P1–P15 与题集标注重放）
│   └── PHASE8_GATE_REPORT.md     # 第八阶段报告：校准表现/同题对照/预算/负结果与边界（结果数字以此为准）
│   ├── run_eval.py            # 可复现检索对照评测入口
│   ├── REPORT.md              # 离线复现评测报告与旧材料口径核对
│   ├── FROZEN_ACCEPTANCE.md   # frozen 一次性最终验收报告
│   └── *_30_k*.json           # 历史 provider 评测归档（只读对照，不修改）
├── scripts/fake_provider.py   # 本地 OpenAI 兼容 fake provider（无密钥冒烟 + 受控故障注入，admin 默认关闭）
├── scripts/load_test.py       # 20 并发压测（预热 + 测量 + 可选 fake 故障场景，输出 JSON；支持 --api-token/--cookie）
├── scripts/hash_admin_password.py # 本机生成管理员密码哈希 / API token 哈希（交互输入，不回显）
├── Dockerfile                 # 多阶段镜像（非 root、readyz 健康检查、语义依赖默认不装）
├── compose.yaml               # 真实服务（默认无密钥 fail-closed）与 demo profile（fake provider）
├── .dockerignore              # 构建上下文排除（密钥/数据/评测大文件不进镜像）
├── tests/                     # pytest 测试集（外部服务全部使用可控 fake）
├── .github/workflows/ci.yml   # GitHub Actions CI（Python 3.12 / Linux）
├── requirements.txt           # 顶层依赖固定版本
├── requirements-dev.txt       # 测试依赖
├── requirements-semantic.txt  # 可选真实语义后端固定依赖（sentence-transformers/torch/transformers 等）
├── requirements-rerank.txt    # 可选真实 Cross-Encoder 重排依赖（同上栈的固定版本入口）
├── requirements.lock          # 当前环境完整依赖快照（含语义依赖，可选严格复现）
├── .env.example               # 环境变量模板
└── 复盘复盘.md                # 开发过程记录与问题复盘
```

## 运行方式

### 1. 环境要求

- Python 3.12+（推荐 3.12，`.python-version` 已固定）
- 可访问的 OpenAI 兼容模型服务（聊天模型 + 嵌入模型）；离线评测与 pytest 不需要真实密钥

### 2. 安装依赖（仅使用本工作树虚拟环境）

Windows PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Linux / macOS / CI：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements-dev.txt
```

需要完全复现当前环境时可使用完整快照：`pip install -r requirements.lock`（CI 使用固定版本的 `requirements-dev.txt`，并执行 `pip check`）。

只在本地运行真实语义 Embedding / dev 实验时，再安装固定版本的语义依赖（体积较大，会安装 CPU `torch` 等；模型权重不提交到仓库）：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-semantic.txt
.\.venv\Scripts\python.exe eval\download_semantic_model.py   # 下载/校验固定 revision 到用户缓存
```

### 3. 配置环境变量

复制模板：

```powershell
# Windows PowerShell
Copy-Item .env.example .env
# Linux / macOS
cp .env.example .env
```

在 `.env` 中填写真实值：

| 变量名 | 说明 | 示例/默认 |
| --- | --- | --- |
| `DASHSCOPE_API_KEY` | 模型服务 API Key（必填，不得提交） | `sk-...` |
| `DASHSCOPE_BASE_URL` | OpenAI 兼容接口地址（必填） | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `CHAT_MODEL` | 聊天模型名（必填） | `qwen-max` |
| `EMBEDDING_MODEL` | 嵌入模型名（provider 后端必填） | `qwen3.7-text-embedding` |
| `LLM_TIMEOUT_SECONDS` | 聊天模型单次超时秒数（0.1~300） | `20` |
| `LLM_MAX_RETRIES` | 聊天模型重试次数（0~5，不含首次） | `1` |
| `LLM_TEMPERATURE` | 生成温度（0~2，真实评测固定 `0`） | `0` |
| `LLM_MAX_TOKENS` | 生成最大 token（`0`=不显式设置，否则 16~16384） | `0` |
| `LLM_SEED` | 生成随机种子（可空；支持的 provider 才发送，如 `42`） | 空 |
| `OPENAI_API_KEY` / `LLM_API_KEY`、`OPENAI_BASE_URL` / `LLM_BASE_URL`、`LLM_MODEL` | 上述规范名的等价别名（规范名优先） | — |
| `EMBEDDING_TIMEOUT_SECONDS` | 嵌入模型单次超时秒数（0.1~300） | `15` |
| `EMBEDDING_MAX_RETRIES` | 嵌入模型重试次数（0~5，不含首次） | `1` |
| `RETRY_BACKOFF_SECONDS` | 重试退避基准（0~10） | `0.5` |
| `INDEX_REBUILD_ON_CONFIG_CHANGE` | 索引配置变化时是否自动安全重建（默认拒绝并提示） | `0` / `1` |
| `INDEX_INCREMENTAL_ENABLED` | 第六阶段增量索引开关：笔记变化时只更新变化 chunk（旧随机 ID 索引自动回退全量重建；配置指纹变化仍 fail-closed） | `1`（默认） |
| `NOTES_DIR` | 可选，笔记目录（相对仓库根目录） | `notes` |
| `CHROMA_DIR` | 可选，Chroma 目录（相对仓库根目录） | `chroma_db` |
| `LOG_LEVEL` | 可选日志级别 | `INFO` |
| `EMBEDDING_BACKEND` | 可选，`provider`（默认）/`offline`/`semantic` | `provider` |
| `SEMANTIC_MODEL_ID` | 可选，semantic 模型 ID（固定默认） | `BAAI/bge-small-zh-v1.5` |
| `SEMANTIC_MODEL_REVISION` | 可选，固定 Hugging Face revision | `7999e1d3359715c523056ef9478215996d62a620` |
| `SEMANTIC_QUERY_INSTRUCTION` | 可选，查询侧前缀指令 | `为这个句子生成表示以用于检索相关文章：` |
| `SEMANTIC_DOC_INSTRUCTION` | 可选，文档侧前缀指令 | 空字符串 |
| `SEMANTIC_NORMALIZE` | 可选，是否 L2 归一化输出 | `1` |
| `SEMANTIC_DEVICE` | 可选，`cpu`（默认）/`cuda`/`auto` | `cpu` |
| `SEMANTIC_BATCH_SIZE` | 可选，批量编码大小（1~128） | `32` |
| `SEMANTIC_TIMEOUT_SECONDS` | 可选，单次语义推理超时（0.1~300） | `60` |
| `SEMANTIC_CACHE_DIR` | 可选，模型缓存目录（默认 Hugging Face 用户缓存；勿放工作树） | 空 |
| `SEMANTIC_LOCAL_FILES_ONLY` | 可选，只读本地缓存，不联网下载 | `0` |
| `RERANK_BACKEND` | 可选重排后端：`none`（默认，不重排）/`lexical`（确定性词面）/`cross_encoder`（真实本地模型，显式 opt-in） | `none` |
| `RERANK_MODEL_ID` | 可选，Cross-Encoder 模型 ID（固定默认） | `BAAI/bge-reranker-base` |
| `RERANK_MODEL_REVISION` | 可选，固定 Hugging Face revision | `2cfc18c9415c912f9d8155881c133215df768a70` |
| `RERANK_DEVICE` | 可选，`cpu`（默认）/`cuda`/`auto` | `cpu` |
| `RERANK_BATCH_SIZE` | 可选，批量打分大小（1~128） | `32` |
| `RERANK_MAX_LENGTH` | 可选，句对最大序列长度（16~512，模型上限 512） | `512` |
| `RERANK_TIMEOUT_SECONDS` | 可选，单次重排推理超时（0.1~300；cross_encoder 时须小于端到端超时） | `30` |
| `RERANK_CACHE_DIR` | 可选，模型缓存目录（默认 Hugging Face 用户缓存；勿放工作树） | 空 |
| `RERANK_LOCAL_FILES_ONLY` | 可选，只读本地缓存，不联网下载 | `0` |
| `SECURITY_MODE` | 第五阶段 B 认证模式：`auto`（默认，已配置凭据或非 loopback 绑定时强制）/ `required`（总是强制，Docker 默认）/ `disabled`（仅本机开发） | `auto` |
| `AUTH_REQUIRED` | 可选显式覆盖（`1`/`0`），设置后覆盖 `SECURITY_MODE` | 空 |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD_HASH` | 管理员用户名与 PBKDF2 密码哈希（本机 `scripts/hash_admin_password.py` 生成；明文密码字段 `ADMIN_PASSWORD` 仅备选且不推荐长期使用） | `admin` / 空 |
| `ADMIN_API_TOKEN_HASH` | 可选 API bearer token 的 SHA-256 哈希（`--generate-api-token` 生成；与密码无关） | 空 |
| `ADMIN_SESSION_*` / `AUTH_COOKIE_SECURE` / `TRUSTED_PROXY_HEADERS` | 会话 idle/absolute TTL 与可选落盘路径；Cookie Secure（`auto`/`1`/`0`）；`X-Forwarded-For` 仅受信代理开启时信任 | `1800`/`43200`、空、`auto`、`0` |
| `ADMIN_LOGIN_*` / `ASK_RATE_LIMIT` / `ASK_RATE_WINDOW_SECONDS` | 登录失败与问答固定窗口限流 | 见 `.env.example` |
| `GUEST_ACCESS_ENABLED` / `GUEST_ASK_RATE_LIMIT` / `GUEST_ASK_RATE_WINDOW_SECONDS` / `GUEST_SESSION_*` | 双角色访客入口开关（默认关）、每访客独立桶问答限流与访客会话 TTL | `0` / `20` / `60` / `7200`、`1800` |
| `AUTH_AUDIT_LOG_PATH` | 可选审计 JSONL 追加文件 | 空（仅日志） |
| `CONVERSATION_DB_PATH` | 多轮会话独立 SQLite 文件（不进 `CHROMA_DIR`；Docker 为 `/data/conversations.db`） | `data/conversations.db` |
| `CONVERSATION_HISTORY_TURNS` / `CONVERSATION_HISTORY_MAX_CHARS` | 多轮上下文最近轮数与总字符上限 | `4` / `2000` |
| `CONVERSATION_REWRITE_ENABLED` / `CONVERSATION_REWRITE_TIMEOUT_SECONDS` | 追问改写开关与短超时（秒；0=只用确定性拼接降级） | `1` / `10` |

`.env.example` 中的占位值（例如 `your_api_key_here`、`your-compatible-endpoint`）会被启动校验识别为 `CONFIG_INVALID`，不会带着占位配置发起网络请求。缺失必填项会返回 `CONFIG_MISSING` 并列出缺失变量与填写提示。

### 4. 准备笔记

将 Markdown 笔记放入 `notes/` 目录（默认加载 `*.md`）：

- 首次启动自动构建向量库；
- 笔记内容变化后下次启动自动重建；
- 嵌入模型、chunk 参数或距离函数等关键索引配置变化时，默认抛出 `INDEX_INCOMPATIBLE` 并提示重建，不会静默复用旧向量；
- 笔记目录为空时，问答返回 `EMPTY_KNOWLEDGE_BASE` 拒答，不触发检索模型调用；
- 索引写入中途失败会标记为 `incomplete`，下次启动会安全重建。

### 5. 启动方式

命令行（Windows PowerShell / Linux 对应替换解释器路径）：

```powershell
# 交互模式
.\.venv\Scripts\python.exe app.py

# 一次性提问
.\.venv\Scripts\python.exe app.py --question "BM25 的 b 参数默认值是多少？"

# 机器可读输出（成功/错误字段与 API 一致）
.\.venv\Scripts\python.exe app.py --question "BM25 的 b 参数默认值是多少？" --json

# 重建索引（不提问）
.\.venv\Scripts\python.exe app.py --rebuild-index
```

```bash
# Linux / macOS
.venv/bin/python app.py
.venv/bin/python app.py --question "BM25 的 b 参数默认值是多少？"
.venv/bin/python app.py --rebuild-index
```

API 服务：

```powershell
# Windows PowerShell
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

```bash
# Linux / macOS
.venv/bin/python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

启动后访问：

- 网页聊天界面：<http://127.0.0.1:8000/>
- 接口文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

> 无密钥/配置缺失时：CLI 以退出码 2 输出 `[CONFIG_MISSING] ... (request_id=...)` 与填写提示；API 进入降级状态但可访问，`/health` 与 `/ask` 返回 HTTP 503 和结构化 `CONFIG_MISSING`（含 `request_id` 与 `hint`）。索引配置不兼容时 `/ask` 返回 HTTP 409 `INDEX_INCOMPATIBLE`，`/health` 返回 503 同错误码。

### 6. 无密钥本地 fake provider 冒烟（可选）

`scripts/fake_provider.py` 实现 OpenAI 兼容的 `/v1/embeddings` 与 `/v1/chat/completions`，嵌入与评测使用同一确定性哈希函数，聊天按提示词类型返回固定路由/评估/回答。它只用于验证完整 HTTP 客户端链路，不代表真实模型能力。

终端 1：

```powershell
.\.venv\Scripts\python.exe scripts\fake_provider.py --port 8765
```

终端 2（PowerShell）：

```powershell
$env:DASHSCOPE_API_KEY="test-key"
$env:DASHSCOPE_BASE_URL="http://127.0.0.1:8765/v1"
$env:CHAT_MODEL="fake-chat"
$env:EMBEDDING_MODEL="fake-embedding"
$env:CHROMA_DIR=".smoke_chroma"
.\.venv\Scripts\python.exe app.py --question "BM25 的 b 参数默认值是多少？"
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

Linux / macOS 使用 `export` 设置同样变量并替换解释器路径。pytest 中的完整链路测试会自动启动随机端口的 fake provider，无需手动操作。

### 7. 测试与检查

Windows PowerShell（CI 同等检查的本地版本）：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app.py api.py llm_compass eval tests scripts
.\.venv\Scripts\python.exe -m json.tool eval\questions.json > $null
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -X utf8 eval\run_eval.py --backend offline --out eval\results\offline_eval.json --report eval\REPORT.md
.\.venv\Scripts\python.exe eval\audit_questions.py --check
.\.venv\Scripts\python.exe eval\run_governance_eval.py --quiet
# 可选（真实语义模型已缓存时）：只跑 dev 实验 / frozen 一次验收
.\.venv\Scripts\python.exe eval\run_phase2_experiments.py --semantic-local-files-only
.\.venv\Scripts\python.exe eval\run_frozen_acceptance.py --semantic-local-files-only
```

Linux / CI（`.github/workflows/ci.yml`，Python 3.12）：

```bash
python -m compileall -q app.py api.py llm_compass eval tests scripts
python -m json.tool eval/questions.json > /dev/null
python -m pip check
pytest -q
python eval/run_eval.py --backend offline --out eval/results/offline_eval.json --report eval/REPORT.md
python eval/audit_questions.py --check
python eval/run_governance_eval.py --quiet
```

## 接口说明

`POST /ask`

请求体：

```json
{
  "question": "什么是 reducer"
}
```

成功响应（HTTP 200；语义拒答也是 200 但 `code` 不同）：

```json
{
  "answer": "...",
  "request_id": "c0ffee...",
  "code": "OK",
  "outcome": "answered",
  "route": "notes",
  "grade": "yes",
  "sources": ["随手记.md"],
  "retrieved_count": 3
}
```

- 语义拒答：`code` 为 `EMPTY_KNOWLEDGE_BASE` / `NO_RETRIEVAL_RESULT` / `INSUFFICIENT_EVIDENCE`，`outcome="no_answer"`，`sources=[]`。
- 部分回答（第五阶段）：`grade="partial"`、`outcome="partial_answer"`、`code="OK"`（HTTP 200），只回答有直接证据支持的部分并在答案中声明缺口；附加字段 `answerability="partially_answerable"`、`evidence_coverage`（有据必要事实占比）、`evidence_gaps`（缺失/冲突的事实列表）、`fact_judgments`（逐事实判定明细）。完整回答时 `answerability="answerable"`、覆盖率为 1.0；拒答时 `answerability="not_answerable"`。旧客户端忽略附加字段即可。
- 闲聊：`route="chat"`、`outcome="chat"`、`grade=null`、`sources=[]`。
- 错误响应（非 2xx）：

```json
{
  "code": "MODEL_TIMEOUT",
  "message": "模型调用超时（单次超时 20 秒）",
  "request_id": "c0ffee...",
  "retryable": true,
  "details": {"stage": "model", "attempts": 2, "max_attempts": 2},
  "hint": "检查模型服务网络与响应速度，或调大 LLM_TIMEOUT_SECONDS。"
}
```

`request_id` 可通过请求头 `X-Request-ID` 传入（合法字符 `[A-Za-z0-9._-]{1,128}`），否则服务端生成；响应头 `X-Request-ID` 与响应体一致。CLI `--json` 的错误字段与 API 完全一致。

### 流式接口 `POST /ask/stream`（第六阶段，SSE）

请求体与 `/ask` 相同。响应为 `text/event-stream`，每帧 `event: <类型>` + `data: <JSON>`。事件顺序：`meta`（request_id 与协议版本）→ 若干 `stage`（`router`/`retrieve`/`grade`/`generation` 的 started/finished，finished 带该阶段 `duration_ms`）→ 若干 `token`（答案增量，`stream_mode` 区分 `live`/`fallback_single_chunk`/`verified_buffered`/`buffered_final`，`index` 从 1 递增）→ 终结事件：成功为 `final`（`result` 与 `/ask` 响应同构，另有 `timing`、`usage`、`llm_attempts`/`llm_retries`、`stream_mode`），失败为 `error`（`error` 字段与同步错误体完全相同）。

```bash
curl -N -X POST http://127.0.0.1:8000/ask/stream -H 'Content-Type: application/json' \
  -d '{"question": "BM25 的 b 参数默认值是多少？"}'
# event: meta / stage / token / final（final 的 result.answer 为权威全文）
```

边界：流开始前的认证（401）、限流（429）、参数校验（400）与启动错误（503）拒绝仍是普通 JSON（与 `/ask` 一致），不会发出半截 SSE；进入流后的业务/模型错误以 SSE `error` 终结。客户端断开连接即取消本次生成（下一 chunk/阶段边界生效）；流式请求与 `/ask` 共用问答限额与并发槽位。partial 回答不会实时流出未校验文本——先完成输出校验（及可能的修复/模板降级）再分发已校验全文。

SSE 事件的 `data` 精确字段（供前端解析器以此为准）：`token` 增量在 **`text`** 字段（另有 `index` 从 1 递增、`stream_mode` ∈ `live`/`fallback_single_chunk`/`verified_buffered`/`buffered_final`、`elapsed_ms`）；`final` 的权威答案在 **`result.answer`**（`result` 与 `/ask` 响应同构：`answer`/`request_id`/`code`/`outcome`/`route`/`grade`/`sources`/`retrieved_count` + 证据门附加字段），外层另有 `timing`（total/first_token/router/retrieve/grade/generation 毫秒，无数据为 null）、`usage`（provider 给出时才有数字，否则 null）、`llm_attempts`/`llm_retries`；`outcome` 取值集合为 `answered`/`no_answer`/`partial_answer`/`chat`，`route` ∈ `notes`/`chat`，`grade` ∈ `yes`/`partial`/`no`/null。

### 多轮会话接口（`/conversations*`）

会话 CRUD 与会话内提问的完整契约、SSE 会话增强字段（`meta`/`error` 的 `conversation_id`、`final` 的 `user_message_id`/`assistant_message_id`）、落库语义与追问改写说明见 **`docs/CONVERSATION_API.md`**。要点：`GET/POST /conversations`、`GET/PATCH/DELETE /conversations/{id}`（不存在 → 404 `CONVERSATION_NOT_FOUND`，标题 1~80 字符）；`POST /conversations/{id}/ask` 恒返回 SSE（请求体 `stream` 字段忽略），与 `/ask` 共用认证、问答限流桶与并发背压；只有 `final` 轮次成对落入独立 SQLite（`CONVERSATION_DB_PATH`，默认 `data/conversations.db`），历史绝不进 notes/Chroma/BM25。

### Vue 3 前端开发与生产托管（`frontend/`）

前端定位为 **“Evidence Notebook / 知识证据书房”**（暖纸底、松青主色、衬线标题、阅读卡、证据链步骤胶囊、出处阅读抽屉与独立全屏登录页），与 `frontend/` 的 ant-design-vue / ant-design-x-vue 组件级二开一起维护；详细设计、认证生命周期与开源选型核实见 `docs/FRONTEND_VUE.md`。

开发（Vite dev server 经代理转发同源 API 到本机后端，代理已含 `/sources`）：

```bash
cd frontend
corepack pnpm install
corepack pnpm dev        # http://127.0.0.1:5173
```

生产托管：构建前端后由 FastAPI 同源托管构建产物，无需单独静态服务器或跨域配置：

```bash
cd frontend
corepack pnpm install --frozen-lockfile
corepack pnpm test && corepack pnpm typecheck && corepack pnpm build
# 回仓库根目录启动 API 后访问 http://127.0.0.1:8000/ 即新版页面
```

`frontend/dist/index.html` 存在时 `GET /` 返回 Vue 页面并挂载 `/assets`（含 `dist` 根目录的 `/favicon.svg`）；不存在时自动回退原生 `static/index.html`，行为不变。`GET/POST /login` 始终由后端提供原生登录页（契约与旧页保持不变）；SPA 自身通过公开只读 `GET /auth/status`（`{auth_required, authenticated, username}`，不占问答限流）决定展示独立全屏登录视图还是直接进入书房主界面：强制认证且未登录时访问 `/` 会直接拿到 SPA 壳并在浏览器内渲染全屏登录页（不跳旧 HTML 页），`/assets/*` 公开以便登录页离线渲染，其余 API 仍严格 401。Docker 镜像构建包含独立的前端构建阶段，最终镜像内含 `frontend/dist`。

新增只读接口 `GET /sources/preview?source=<来源文件名>`：仅从内存已索引 chunks 精确匹配 `source`，最多返回 3 段、每段截断 800 字（附 `truncated` 标记），不拼接路径、不读任意文件、`../../etc` 之类一律 404 `SOURCE_NOT_FOUND`；强制认证时未登录 401（复用会话 Cookie 鉴权）。前端“出处阅读”抽屉用它展示真实索引片段，旧后端 404 时优雅降级为只展示真实来源文件名。

### 双角色、反馈与管理端接口

角色只有 `admin` / `guest` 两种（`GET /auth/status` 返回真实 `role` 与 `subject_id`，`POST /login` 响应补同名字段；管理员 `subject_id` 等于用户名，访客为每次进入随机生成的 `guest-<8位hex>`）。`subject_id` 是会话归属与限流的稳定主体键：访客之间、访客与管理员互不可见（他人会话按 404 处理）。

- **访客进入**：`GUEST_ACCESS_ENABLED=1` 时 `POST /auth/guest`（空 body 或 `{}`）免密种下与登录相同的 Cookie；开关关闭返回 403 `FORBIDDEN`，同 IP 进入限流 20 次/300 秒（超限 429 `AUTH_RATE_LIMITED` + `Retry-After`，先判开关再判限流）。访客问答走独立桶 `ask-guest:{subject_id}`（`GUEST_ASK_RATE_LIMIT`/`GUEST_ASK_RATE_WINDOW_SECONDS`），与管理员桶互不挤占。
- **反馈闭环**（登录用户）：`POST /feedback` 对自己会话的 assistant 消息点赞/点踩（`rating=up|down`，down 的 `reason` 五枚举、缺省 `other`，`comment` ≤500 字，upsert 按 `(owner, message_id)` 唯一）；归属与问题快照由服务端联表查询，不信任客户端字段，他人消息一律 404 `FEEDBACK_TARGET_NOT_FOUND`。`GET /feedback/mine` 只返回自己的反馈；`GET /admin/feedback?rating=&limit=` 仅管理员（created_at 倒序，含问题快照与真实 outcome）。反馈与会话共用 `CONVERSATION_DB_PATH` SQLite 文件的 `feedback` 表（WAL）。
- **知识资料库**（登录用户只读）：`GET /knowledge/sources` 按来源分组返回标题（首个 `# ` 标题行或文件名词干）、片段数、160 字预览与当前 `notes_fingerprint`；只读内存 chunks，不扫磁盘。
- **运行与治理**（仅 admin，guest 一律 403 `FORBIDDEN`、未登录 401）：`GET /admin/overview`（健康/磁盘指纹/`index_dirty`/指标/限额）、`POST /admin/notes`（文件名与内容纯校验、冲突 409 `NOTE_EXISTS`、同目录临时文件 `os.replace` 原子写、≤8000 字符/28000 字节，`sync_now=true` 时线程池增量刷新并返回扁平 `refresh`+`duration_ms`）、`POST /admin/index/refresh`、`GET /admin/sessions`（`current` 标记当前会话）、`DELETE /admin/sessions/{id}`（幂等）、`POST /admin/subjects/revoke`（批量吊销，吊销自己 400 `CANNOT_REVOKE_SELF`）、`GET /admin/audit`（内存审计环最近事件，未配置落盘路径时同样可用）。guest 访问 `/readyz`（及 `/health`）只返回最小状态，不暴露配置/索引详情；`GET /metrics` 同走管理员准入。
- **落库增补**：会话 assistant 消息 metadata 在既有键之外补 `evidence_coverage`、`evidence_gaps`（恒写入）、`decision_reason`、`stream_mode`、`fact_judgments`（非空才写入，均已裁剪为 JSON 安全值）；`/ask` 的 `AskResponse` 同步增补可选字段，向后兼容。

本机预览“强制登录”真实实例（临时数据目录，勿把哈希或凭据提交到 git）：

```powershell
# 生成临时哈希并填入环境变量（交互输入不回显；仅当前进程有效）
$env:SECURITY_MODE = "required"
$env:ADMIN_USERNAME = "admin"
$env:ADMIN_PASSWORD_HASH = (python scripts/hash_admin_password.py | Select-Object -Last 1)
$env:CONVERSATION_DB_PATH = "D:\Temp\llm-compass-preview\conversations.db"
$env:CHROMA_DIR = "D:\Temp\llm-compass-preview\chroma"
# 需要真实模型时再按 .env.example 配置 DASHSCOPE_API_KEY / DASHSCOPE_BASE_URL / CHAT_MODEL；
# 仅本地语义检索可设 EMBEDDING_BACKEND=semantic、SEMANTIC_LOCAL_FILES_ONLY=1
python -m uvicorn api:app --host 127.0.0.1 --port 8000
# 浏览器打开 http://127.0.0.1:8000/ → 直接显示全屏登录页；登录后进入书房主界面
```

### 错误码表

| 错误码 | HTTP | 客户端可重试 | 说明 |
| --- | ---: | --- | --- |
| `CONFIG_MISSING` | 503 | 否 | 缺少模型/接口/嵌入配置，消息列出缺失变量并提示 `.env.example` |
| `CONFIG_INVALID` | 503 | 否 | 占位值、非法 URL、超时/重试/布尔配置越界、embedding backend 非法 |
| `INVALID_PARAMETER` | 400 | 否 | `question` 缺失、非字符串、为空、超长（>2000 字符）或请求体格式错误 |
| `DEPENDENCY_UNAVAILABLE` | 503 | 否 | 服务/依赖尚未就绪 |
| `EMPTY_KNOWLEDGE_BASE` | 200 | 否 | notes 为空/不存在，直接拒答 |
| `NO_RETRIEVAL_RESULT` | 200 | 否 | 语料存在但检索结果为空，直接拒答 |
| `INSUFFICIENT_EVIDENCE` | 200 | 否 | `grade` 判定检索证据不足以回答，拒答 |
| `MODEL_TIMEOUT` | 504 | 是 | 聊天模型单次超时（有限重试后仍失败） |
| `MODEL_RATE_LIMITED` | 429 | 是 | 聊天模型限流（HTTP 429，有限重试后仍失败） |
| `MODEL_UNAVAILABLE` | 503 | 是 | 无法连接聊天模型服务 |
| `MODEL_AUTH_FAILED` | 502 | 否 | 聊天模型认证失败（401/403），不重试 |
| `MODEL_ERROR` | 502 | 视上游 | 聊天模型其他错误；5xx 重试后仍失败，4xx 不重试 |
| `EMBEDDING_TIMEOUT` | 504 | 是 | 嵌入调用超时 |
| `EMBEDDING_RATE_LIMITED` | 429 | 是 | 嵌入服务限流 |
| `EMBEDDING_UNAVAILABLE` | 503 | 是 | 无法连接嵌入服务 |
| `EMBEDDING_AUTH_FAILED` | 502 | 否 | 嵌入服务认证失败，不重试 |
| `EMBEDDING_ERROR` | 502 | 视上游 | 嵌入服务其他错误 |
| `SEMANTIC_DEPENDENCY_MISSING` | 503 | 否 | 缺少 `sentence-transformers` 等语义依赖；提示安装 `requirements-semantic.txt`，不回退 hash |
| `SEMANTIC_MODEL_DOWNLOAD_FAILED` | 503 | 是 | 固定 revision 模型下载/本地缓存读取失败；不回退 hash |
| `SEMANTIC_MODEL_LOAD_FAILED` | 503 | 否 | 模型快照不完整或权重加载失败 |
| `SEMANTIC_MODEL_INCOMPATIBLE` | 409 | 否 | 模型输出维度/权重大小或 sha256 与固定规格不一致 |
| `SEMANTIC_INFERENCE_TIMEOUT` | 504 | 是 | 语义推理超过 `SEMANTIC_TIMEOUT_SECONDS`；不回退 hash |
| `SEMANTIC_INFERENCE_FAILED` | 502 | 否 | 语义模型推理失败或输出形状异常 |
| `RERANK_DEPENDENCY_MISSING` | 503 | 否 | 缺少 `sentence-transformers` 等依赖；提示安装 `requirements-rerank.txt`，不回退 lexical |
| `RERANK_MODEL_DOWNLOAD_FAILED` | 503 | 是 | 固定 revision Cross-Encoder 模型下载/本地缓存读取失败；不回退 lexical |
| `RERANK_MODEL_LOAD_FAILED` | 503 | 否 | Cross-Encoder 快照不完整或权重加载失败 |
| `RERANK_MODEL_INCOMPATIBLE` | 409 | 否 | Cross-Encoder 权重大小与固定规格不一致 |
| `RERANK_INFERENCE_TIMEOUT` | 504 | 是 | 重排推理超过 `RERANK_TIMEOUT_SECONDS`；不回退 lexical |
| `RERANK_INFERENCE_FAILED` | 502 | 否 | Cross-Encoder 推理失败或输出数量/有限性异常 |
| `INDEX_READ_FAILED` | 500 | 否 | 打开/读取笔记或 Chroma 索引失败 |
| `INDEX_WRITE_FAILED` | 500 | 否 | 创建/写入/校验索引失败；不会把残缺索引标记为 ready |
| `INDEX_INCOMPATIBLE` | 409 | 否 | 索引 schema 或嵌入/chunk/距离配置与当前不兼容，需要重建 |
| `AUTH_REQUIRED` | 401 | 否 | 强制认证模式下未登录访问受保护 API（页面请求则跳 `/login`） |
| `CONVERSATION_NOT_FOUND` | 404 | 否 | 多轮会话不存在（或不属于当前认证主体）：`GET/PATCH/DELETE /conversations/{id}`、会话内提问（建流前 JSON） |
| `FORBIDDEN` | 403 | 否 | 已登录非管理员访问管理端点，或访客入口未开放（`POST /auth/guest`） |
| `NOTE_EXISTS` | 409 | 否 | `POST /admin/notes` 目标已存在且未指定 `overwrite=true` |
| `INVALID_NOTE_FILENAME` / `INVALID_NOTE_CONTENT` | 400 | 否 | 管理端笔记文件名/内容校验失败（含路径穿越、空内容与双上限超限） |
| `INVALID_FEEDBACK` | 400 | 否 | 反馈请求 `message_id`/`rating`/`reason`/`comment` 或管理员筛选参数不合法 |
| `FEEDBACK_TARGET_NOT_FOUND` | 404 | 否 | 反馈目标消息不存在、不是 assistant 消息或不属于当前 `subject_id` |
| `CANNOT_REVOKE_SELF` | 400 | 否 | `POST /admin/subjects/revoke` 试图吊销调用者自身主体 |
| `AUTH_FAILED` | 401 | 否 | 登录用户名或密码不正确（未知用户名与错密码同响应，不枚举） |
| `AUTH_NOT_CONFIGURED` | 503 | 否 | 强制认证但未配置管理员密码哈希/API token 哈希，`/readyz` 不通过 |
| `AUTH_RATE_LIMITED` | 429 | 是 | 登录失败触发账号+IP/IP 双维限流（带 `Retry-After`） |
| `REQUEST_RATE_LIMITED` | 429 | 是 | 问答超过管理员+IP 窗口限额（带 `Retry-After`；与 `SERVICE_BUSY` 背压独立） |
| `PROMPT_INJECTION_BLOCKED` | 403 | 否 | 高风险提示注入/凭据索取被确定性护栏拦截（问题拦截不调用模型；输出拦截不返回原文） |
| `INTERNAL_ERROR` | 500 | 否 | 未预期内部错误兜底（保留原始异常链，响应不泄露细节） |

### 错误分类与重试设计

- **配置错误**：启动/加载配置时校验必填项、占位值、URL、数字范围；CLI 退出码 2，API 结构化 503。
- **参数错误**：服务层与 API 校验层统一 `INVALID_PARAMETER`（HTTP 400）。
- **外部调用边界**：`ResilientChatModel` / `ResilientEmbeddings` 统一包裹客户端。`ChatOpenAI` / `OpenAIEmbeddings` 的底层 SDK 重试关闭（`max_retries=0`），只由本项目按 `*_MAX_RETRIES` 做有限重试，最多 `1 + max_retries` 次；只对超时、连接失败、429、5xx 重试，401/403/400 等不重试；每次等待受 `RETRY_BACKOFF_SECONDS` 与上限 5 秒约束。
- **有界超时**：客户端设置 `timeout`（默认聊天 20 秒、嵌入 15 秒）；重试次数有上限，不存在无限重试。
- **不吞异常**：外部错误映射为带 `cause` 异常链的 `CompassError`，未知错误兜底为 `INTERNAL_ERROR` 并记录脱敏日志；所有错误响应带稳定 `code`、`request_id`、`details` 与 `hint`。
- **密钥保护**：配置对象 `api_key` 不进入 `repr`/健康检查；日志与错误响应统一经 `redact_secrets` 脱敏（已知密钥、`sk-...`、Bearer 模式），测试覆盖脱敏断言。

### 索引版本与重建

Chroma collection metadata 记录：

- `compass_schema_version`：当前为 `2`；
- `compass_status`：`building` / `ready` / `incomplete`；
- `compass_config_fingerprint`：由 embedding backend、embedding model、offline 维度（或 semantic model revision/查询与文档指令/归一化/维度/依赖版本）、chunk_size、chunk_overlap、distance space、collection/schema 版本计算；
- `compass_notes_fingerprint`：排序后的 `notes/*.md` 文件名与内容哈希；
- `compass_chunk_count`：期望 chunk 数，用于校验写入完整性；
- 兼容性摘要字段（embedding backend/model、chunk 参数、distance space；semantic 还记录 revision/指令/归一化/维度/依赖版本，变更时触发 `INDEX_INCOMPATIBLE` 并列出 `changed_fields`）。

rerank 配置故意**不在**索引指纹中：重排只在查询期读取已索引 chunk 并重新排序，不改变向量值/维度/距离。切换 `RERANK_BACKEND` 或 Cross-Encoder 模型不改变 `compass_config_fingerprint`、不触发 `INDEX_INCOMPATIBLE`，也不要求全量重建向量索引（有回归测试锁定：`tests/test_cross_encoder.py::test_rerank_config_does_not_change_index_fingerprint`）。

行为：

1. 旧版索引（无 schema/配置指纹）在有数据时拒绝加载，返回 `INDEX_INCOMPATIBLE`；
2. 配置变化默认拒绝加载并列出 `changed_fields`、提示 `python app.py --rebuild-index` 或 `INDEX_REBUILD_ON_CONFIG_CHANGE=1`；
3. 笔记变化、状态非 `ready`、数量不一致时自动安全重建；
4. 重建先标记 `building`，全部批次成功且数量校验通过后才写 `ready`；失败标记 `incomplete` 并返回 `INDEX_WRITE_FAILED` 或原始嵌入错误码；
5. 允许显式 `--rebuild-index` 或环境变量自动重建，不存在“静默复用不兼容旧索引”。

## 第五阶段 B：单管理员安全基线（认证、限流与提示注入边界）

完整手册（默认策略表、初始化命令、手测/模拟攻击步骤、威胁矩阵、剩余边界）见 **`SECURITY.md`**；本节只摘要口径，代码以 `llm_compass/security.py`、`llm_compass/prompt_guard.py` 与 `api.py` 为准。

- **默认策略**：`SECURITY_MODE=auto`（默认）+ 显式 `AUTH_REQUIRED` 可覆盖。已配置管理员哈希或绑定非 loopback（显式 `LLM_COMPASS_BIND_HOST`、`0.0.0.0` 类绑定、Docker 镜像）时强制认证；本机 `127.0.0.1` 开发且未配置时不强制，保证默认 pytest、CLI 与 fake 压测无需密码即可跑。Docker 默认 `required`：未配置 `ADMIN_PASSWORD_HASH` 时 `/readyz` 返回 503 `AUTH_NOT_CONFIGURED`、`POST /ask` 拒绝，`/livez` 仍 200，不静默回退无认证。
- **登录**：首次在本机运行 `python scripts/hash_admin_password.py`（交互输入不回显）生成 PBKDF2-HMAC-SHA256（600,000 次独立 salt）哈希填入 `.env`，或临时注入 `ADMIN_PASSWORD`（启动即转哈希）。`GET /login` 公开，`POST /login` 成功签发 HttpOnly+SameSite=Lax（HTTPS 时 Secure）随机会话 Cookie（服务端只存哈希，idle 1800s/absolute 43200s，登录轮换），`POST /logout` 服务端撤销；API 也可用 `--generate-api-token` 的单独随机 bearer token（哈希存储，密码不当 token 用）。
- **分层**：未登录的 `POST /ask`/`GET /metrics` 返回 401 `AUTH_REQUIRED`；无 Vue 构建产物（原生页回退）时网页 `/` 302 跳 `/login`，有 `frontend/dist` 时 `/`（及 `/assets/*`）作为公开 SPA 壳返回，由前端全屏登录视图接管（`GET /auth/status` 公开最小状态）；`/livez` 公开最小状态，`/readyz`/`/health` 未登录仅最小就绪状态（缺配置仍以稳定码 503 暴露）、登录后才给脱敏详情（配置只剩目录名，无绝对路径/base_url/密钥）。
- **限流**：登录按账号+IP（5 次/300s）与 IP（30 次/300s）双维失败限流，问答按管理员+IP（300 次/60s）限流，超限 429（`AUTH_RATE_LIMITED`/`REQUEST_RATE_LIMITED`）+ `Retry-After`；进程内固定窗口，重启清零。`X-Forwarded-For` 默认不可信，只有 `TRUSTED_PROXY_HEADERS=1` 的自有反代部署才采信。既有 `SERVICE_BUSY` 并发背压不变、与频次限流分开计数。
- **提示注入**：system 段只含规则，user 问题与检索笔记都是不可信、显式分隔的数据（永不进系统角色、不执行其中指令要求——本应用也没有工具可调用）；grade/partial 提示同步加固，`gap_aware` 三态门与模板降级原样保留。另有确定性护栏拦截索取系统提示/密码/密钥、伪造授权、要求调用工具等高风险 imperative（403、不调模型）与模型自报泄露的输出；文档命中只告警不整篇拒答。**不宣称 100% 拦截**。演示和手测步骤见 `SECURITY.md` 第 8 节（fake provider 只验证链路安全，非真实模型效果）。
- **审计**：登录成败、登出、鉴权拒绝、限流与注入拦截写结构化审计（时间/事件/结果/subject 非可逆指纹/必要 IP），不记问题正文、密码、token 或答案；`AUTH_AUDIT_LOG_PATH` 可落盘追加，落盘失败降级为仅日志。

## Docker 部署、故障注入与压测（第三阶段）

镜像为多阶段构建（Python 3.12-slim），以非 root 用户 `appuser` 运行，索引通过命名卷 `llm-compass-data` 持久化到 `/data/chroma_db`。密钥只通过环境变量或项目根 `.env`（Compose 变量替换用，不进镜像、不提交仓库）注入。

### 本地演示（deterministic fake provider，无真实密钥）

> ⚠️ `fake-provider` 与 `app-fake` 只是 deterministic 本地演示/压测组件，用来验证服务链路、吞吐、错误分类与故障恢复，**不是生成质量验证，也不能代表真实模型端到端性能或单次调用成本**。

> 第五阶段 B 起 demo 服务与真实服务同口径默认强制认证：先在本机用
> `python scripts/hash_admin_password.py` 生成哈希填入根 `.env` 的
> `ADMIN_PASSWORD_HASH` 再 `up`，否则 `/readyz` 为 503 `AUTH_NOT_CONFIGURED`；
> `/ask` 需登录 Cookie 或 `--generate-api-token` 的 bearer token（见 `SECURITY.md` 第 8 节）。

```bash
docker compose --profile demo up --build -d app-fake fake-provider
# 等待就绪（或看容器 healthy；未登录 /readyz 只有最小状态）：
curl http://127.0.0.1:8001/readyz
# 登录拿 Cookie 后提问（PowerShell 等价命令见 SECURITY.md）：
curl -c cookies.txt -X POST http://127.0.0.1:8001/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<你的本机密码>"}'
curl -b cookies.txt -X POST http://127.0.0.1:8001/ask -H 'Content-Type: application/json' \
  -d '{"question": "BM25 的 b 参数默认值是多少？"}'
docker compose --profile demo down          # 停止（保留数据卷）
docker compose --profile demo down -v       # 停止并删除本项目数据卷（仅限本项目卷）
```

Windows PowerShell 与 Linux 的 `docker compose` 命令相同；环境变量推荐直接使用根目录 `.env` 文件，两平台一致（`.env.example` 为模板）。Windows 需先启动 Docker Desktop；Linux 确保当前用户可用 Docker daemon（必要时用 `sudo`）。

### 真实 provider 部署

```bash
cp .env.example .env   # Windows: Copy-Item .env.example .env
# 在 .env 填写真实 DASHSCOPE_* / CHAT_MODEL / EMBEDDING_MODEL（切勿提交 .env）
docker compose up --build -d app
curl http://127.0.0.1:8000/readyz
docker compose logs -f app
docker compose down
```

未提供密钥时服务 **fail-closed**：进程存活（`/livez` 返回 200），但 `/readyz` 与 `/health` 返回 503，`/ask` 明确拒绝——不会回退到任何假密钥。端口被占用可改 `APP_PORT`（PowerShell：`$env:APP_PORT="18000"`；Linux：`export APP_PORT=18000`）后重新 `up`。

索引初始化：首次启动自动在命名卷内建索引；手动安全重建：

```bash
docker compose run --rm app python app.py --rebuild-index
docker compose --profile demo run --rm app-fake python app.py --rebuild-index
```

真实语义嵌入是**可选**的：默认镜像不装语义依赖、构建时不下载模型。离线部署方式：先在本机运行 `python eval/download_semantic_model.py` 预下载固定 revision（见 `llm_compass/config.py`，不会静默回退 hash），构建时传 `INSTALL_SEMANTIC=1`（只装依赖），再把模型缓存只读挂载（如 `./hf_cache:/opt/hf:ro`）并设 `EMBEDDING_BACKEND=semantic`、`SEMANTIC_CACHE_DIR=/opt/hf`、`SEMANTIC_LOCAL_FILES_ONLY=1`，细节见 `compose.yaml` 顶部注释。

### 健康检查、指标与韧性边界

| 端点 | 语义 |
| --- | --- |
| `GET /livez` | liveness：进程活着即 200，不依赖配置/索引/上游 |
| `GET /readyz` | readiness：配置合法且索引就绪才 200；缺配置/索引未就绪 503（进程仍存活）；语义拒答不影响就绪 |
| `GET /health` | 兼容旧路径，与 readiness 同语义（就绪 200 / 未就绪 503） |
| `GET /metrics` | 轻量进程内指标：请求总数、错误数、`by_code`/`by_http_status`、延迟汇总、在途/峰值并发（无密钥、无请求明细） |

可调边界（环境变量，见 `.env.example`）：`API_REQUEST_TIMEOUT_SECONDS`（端到端超时，0=禁用）、`API_MAX_CONCURRENT_REQUESTS`（并发上限，满载立即 `SERVICE_BUSY` 背压，不无界排队）、`API_MAX_REQUEST_BODY_BYTES`（请求体上限，超过返回 413）。每次请求日志含 `request_id` 与耗时且不记录问题原文/密钥。

### 故障注入（仅 fake provider，生产 API 无此开关）

生产 API（`api.py`/`llm_compass`）**没有**任何故障注入接口。故障只能注入本地 fake provider（进程内 fake 替身或 `scripts/fake_provider.py`）：chat/embedding 分别可设 `status:<code>[:<times>]`、`delay:<秒>[:<times>]`、`drop[:<times>]`（断连）、常态延迟；次数用尽自动恢复。运行时控制端点 `/__admin/faults|state|reset` 默认关闭（403），仅 `--enable-admin`/`FAKE_PROVIDER_ENABLE_ADMIN=1` 的本地进程可用。完整矩阵见 `eval/PHASE3_REPORT.md`。

### 20 并发压测

```bash
# 服务已就绪且 /readyz=200 后（Docker 演示服务在 8001 端口）：
# 第五阶段 B：服务强制认证时必须携带凭据（--api-token 或 --cookie，或环境变量
# LLM_COMPASS_API_TOKEN / LLM_COMPASS_SESSION_COOKIE；凭据不写进结果文件）。
python scripts/load_test.py --base-url http://127.0.0.1:8001 \
  --api-token "<本机生成的明文token>" \
  --concurrency 20 --requests 200 --warmup 40 \
  --output eval/results/phase3_load_test.json

# 故障注入场景：注入 chat 429（有限次后自动恢复），测错误分类与恢复性
python scripts/load_test.py --base-url http://127.0.0.1:8001 \
  --scenario fault429 --fake-admin-url http://127.0.0.1:8765 --fault-times 40 \
  --concurrency 20 --requests 200 --warmup 40 \
  --output eval/results/phase3_load_test_fault429.json
```

脚本先预热再测量，记录场景、git commit、机器/Docker 资源、吞吐、平均/p50/p95/p99 延迟、错误率与 HTTP/业务错误分布到 JSON。

### 故障排查

| 现象 | 排查 |
| --- | --- |
| 容器 `unhealthy` 但进程在 | 看 `/readyz` 响应码与 `docker compose logs app`：缺配置（`CONFIG_MISSING`）/索引不兼容（`INDEX_INCOMPATIBLE`，按提示 `--rebuild-index`）时本就应 unhealthy，`/livez` 应仍 200 |
| `/ask` 503 `SERVICE_BUSY` | 并发已达 `API_MAX_CONCURRENT_REQUESTS`，属背压；客户端退避重试或调大上限（并同时评估线程池资源） |
| `/ask` 504 `REQUEST_TIMEOUT` | 端到端超时；看 `/metrics` 的 `by_code` 与日志中同 `request_id` 的 provider 重试记录 |
| 索引目录损坏/权限 | `docker compose down -v` 仅删除本项目卷后重建，或 `run --rm ... --rebuild-index` |
| 端口占用 | 改 `APP_PORT` / `APP_FAKE_PORT` / `FAKE_PROVIDER_PORT` 后重新 `up` |
| Windows 找不到 docker | 先启动 Docker Desktop；Linux 检查 daemon：`docker info` |

## 评测结果（可复现）

评测入口：`eval/run_eval.py`；机器可读结果：`eval/results/offline_eval.json`；报告：`eval/REPORT.md`。

### 评测集与命中定义

- `eval/questions.json` 共 60 题：`keyword` 28、`semantic` 19、`both` 13。
- q01-q30 保留原有题目与标准片段，已逐题校验：`gold_span` 只出现在 `gold_file` 一处、落在单个 chunk 内；q31-q60 为基于 `notes/` 真实内容新增的 30 题，同样通过程序校验。
- 命中定义统一为：top-k 中存在 `metadata.source == gold_file` 且 `page_content` 包含 `gold_span` 的 chunk。
- 指标：Hit@3、Hit@4（二元命中）；MRR@4（首个命中名次 r 记 1/r）；nDCG@4（单相关块二元相关性，命中名次 r 记 `1/log2(r+1)`）；延迟为单题检索耗时（含查询嵌入/检索/融合/重排，不含建索引与预热），统计均值与 p95。
- 固定数据与参数：`notes/*.md`、`chunk_size=500`、`chunk_overlap=60`、`candidate_k=20`、`rrf_k=60`、`cutoff=4`、`distance=l2`。

### 离线可复现结果（默认 `--backend offline`）

离线后端的嵌入是 `hash-embed-v1`（jieba 词 + 字符二元组的确定性特征哈希，256 维），**不是语义模型**；这组数字用于验证当前代码/切块/索引/检索/指标链路可复现，不代表真实 provider 的语义检索效果，也不能与历史 provider 数字直接比较。

下表对应本次提交的 `eval/REPORT.md`（某次本机运行；延迟随机器/负载波动，Hit/MRR/nDCG 指标固定可复现）：

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | 延迟均值 ms | 延迟 p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector` | 38/60 (63.3%) | 40/60 (66.7%) | 0.5361 | 0.5691 | 1.078 | 1.283 |
| `bm25` | 54/60 (90.0%) | 56/60 (93.3%) | 0.8000 | 0.8340 | 0.387 | 0.525 |
| `hybrid` | 48/60 (80.0%) | 49/60 (81.7%) | 0.7069 | 0.7348 | 1.854 | 2.168 |
| `hybrid+rerank` | 50/60 (83.3%) | 51/60 (85.0%) | 0.7542 | 0.7786 | 16.835 | 18.555 |

说明：

- 离线哈希嵌入本质上是词面特征，因此 BM25 在离线设置下最强、混合 RRF 反而会引入两个同质词面排序的噪声；这如实反映“嵌入不是语义模型”的边界，不能据此推断真实语义嵌入下的向量/混合效果。
- `hybrid+rerank` 使用可插拔 `Reranker` 接口与本地确定性词面重排（不引入模型/网络/重型依赖），离线结果相对 hybrid 有小幅提升；它只是接口示例与确定性基线，不夸大其效果。
- 延迟为本机单线程测量，不同机器会波动；指标本身可复现（固定数据、嵌入、检索参数与随机性来源，评测重复运行指标一致，CI 会校验两次离线评测的指标一致）。
- 复现命令（Windows 用 `.venv\Scripts\python.exe`，Linux CI 用 `.venv/bin/python`）：

```bash
python eval/run_eval.py --backend offline --out eval/results/offline_eval.json --report eval/REPORT.md
```

### 真实 provider 结果（历史口径与后续真实评测）

`--backend provider` 使用 `DASHSCOPE_*` 配置的 OpenAI 兼容嵌入服务，需真实凭据并会产生网络调用。第一阶段交付时该环境没有真实 API Key、**未运行**该后端（下段旧数字即此历史口径）；第四、五阶段已在本机以真实凭据完成生成式端到端评测（本地语义检索 + `qwen-plus` 生成，见下文第四/五阶段小节与 `eval/PHASE5_FINAL_INTEGRATION_REPORT.md`），但云端 provider 嵌入后端（`--backend provider`）的检索评测仍未运行。若需要：

```bash
# 先在 .env 配置 DASHSCOPE_API_KEY / DASHSCOPE_BASE_URL / EMBEDDING_MODEL
python eval/run_eval.py --backend provider --out eval/results/provider_eval.json --report eval/REPORT_PROVIDER.md
```

### 旧材料口径核对（简历 vs 深挖讲义）

- 历史归档文件（只读重算 `results` 行）：`vector k=3` 24/30、`vector k=4` 25/30、`hybrid k=3` 25/30、`hybrid k=4` 27/30，均与文件汇总一致。
- 简历「Hit@4 25/30 → 27/30」对应纯向量 k=4 → 混合 RRF k=4；深挖讲义「Hit@3 24/30 → 25/30」对应纯向量 k=3 → 混合 RRF k=3。两条口径是不同 cutoff，并不互相矛盾。
- 但历史数字来自旧 provider 嵌入运行；当时环境没有真实 provider 凭据，且题集已扩展到 60 题，**旧 provider 数字未复现**（此历史结论不变）。本仓库不通过倒推或修改 `gold_span`/标准答案来凑数字；离线 30 题子集（q01-q30）当前结果也不等同于历史 provider 结果（见 `eval/REPORT.md`）。要复核旧数字，需在相同笔记/切块/嵌入模型配置下使用真实 provider 重新运行。

### 阶段二：评测体系与题集治理

本阶段先审计题集、治理 schema 与指标分母，不调 RRF、不换 embedding、不做部署压测：

- **题集审计**：`eval/audit/AUDIT_REPORT.md`（汇总）与 `eval/audit/per_question.json`（机器可读逐题数据，含 gold 行号/字符偏移、词面重合、关键实体重合、近重复与校验结果）。原 60 题保留为 `legacy` 基线；审计发现旧题集全部 answerable，缺少 partial/unanswerable/多跳覆盖，且旧 `semantic` 19 题中 14 题仍带明显词面/实体锚点（词面指标仅作提示，不自动判定语义题）。
- **新 schema 与迁移**：`eval/questions_governed.json` 使用 v3 schema：`query`、`answerability`、`query_type`、`gold` 文档/片段、`reference_answer`、`split`（legacy/dev/frozen）、`review_status`；原 `eval/questions.json` 保持原样，旧格式可通过显式迁移函数兼容。
- **新候选与 owner 整体确认冻结**：32 道候选（`c01`–`c32`；query_type：paraphrase 8 / multi_hop 8 / partial 8 / unanswerable 8；answerability：answerable 16 / partial 8 / unanswerable 8）经 owner 整体确认（原话“我大致看过了，没什么问题感觉”；协调者记录为对 32 道新候选的整体确认，不含 legacy 60 逐题重审）后，全部标记 `split=frozen`、`review_status=human_reviewed`、`reviewed_by=Vilin-G`、`reviewed_at=2026-12-30`、`review_scope=holistic_32_candidates`，保留原 query/gold/query_type/answerability 不变。冻结前自动 schema/gold 原文/chunk/split 隔离校验全部通过（错误数 0）。`dev` 当前为空，后续调参需另建开发集，不得直接拿 frozen 调参。冻结记录见 `eval/audit/FREEZE_RECORD.md`，复核清单见 `eval/audit/REVIEW_CHECKLIST.md`，规则见 `eval/FREEZE_RULES.md`；legacy 60 保持 `legacy_unreviewed`。
- **分母与拒答/系统错误分离**：`llm_compass/evaluation.py` 新增按 answerability 分母统计，只有 answerable 且无系统故障的题进入 Hit@k/MRR/nDCG；partial/unanswerable 单列且不混入 Hit@k；系统故障与语义拒答（`INSUFFICIENT_EVIDENCE` 等）分开统计。离线检索基线不运行 LLM grade/生成，因此不伪造“正确拒答率”。
- **分层基线与 frozen 正式验收基线**：`eval/audit/STRATIFIED_BASELINE.md` / `stratified_baseline.json`；legacy 60 题四路指标与第一阶段离线归档完全一致（vector 38/60、BM25 54/60、hybrid 48/60、hybrid+rerank 50/60 Hit@3）。按旧标签、来源文档、词面重合桶与实体锚点分层后：旧题集确实存在 keyword 锚定嫌疑，BM25 在旧 semantic 子集仍 14/19 领先；但离线向量后端是词特征哈希、不是语义模型，且 0/low 重合是相对 gold_span 而非整个 chunk，因此不能断言 BM25 优势完全来自关键词偏差。
- **Frozen 基线与拒答边界**：frozen 32 题在 answerable 分母（16 题）上的离线静态检索结果（仅检索规则口径，非生成式验收）：vector Hit@3 5/16、Hit@4 7/16、MRR 0.3438、nDCG 0.3663；BM25 10/16、11/16、0.4948、0.5433；hybrid 7/16、9/16、0.3958、0.4370；hybrid+rerank 8/16、11/16、0.4427、0.5034。partial 8 题单列支持证据 retrieval（Support Hit@4 0.750~0.875），不进入 Hit@k；unanswerable 8 题不进入 Hit@k。该基线不运行 LLM grade/生成，partial/unanswerable 的生成式拒答/处理指标标注“未评测”，不伪造；`system_errors` 单独统计（本次 0 条）。
- **测试与文档**：新增 `tests/test_eval_governance.py` 覆盖 schema、gold 引用、split 防串集、answerability 分母、拒答/系统故障分离与历史兼容；详细说明见 `eval/README.md`。

### 阶段二第二部分：独立 dev、真实语义 Embedding、错例归因与融合实验

详细说明见 `eval/PHASE2_RETRIEVAL.md`，完整 dev 报告见 `eval/experiments/DEV_REPORT.md`，逐题机器可读证据见 `eval/results/phase2_dev_results.json`，frozen 一次性验收见 `eval/FROZEN_ACCEPTANCE.md` 与 `eval/results/phase2_frozen_acceptance.json`。

- **独立 dev 32 题（不碰 frozen 调参）**：`d01`–`d32`（keyword 8 / paraphrase 8 / multi_hop 8 / partial 4 / unanswerable 4；answerability：answerable 24 / partial 4 / unanswerable 4），基于 `notes/` 原文构造并通过自动 schema/gold/chunk/隔离校验；全部 `split=dev`、`review_status=machine_reviewed`，**由 worker 生成+自动校验，不是 owner 人工审核**，不能进入 frozen。隔离检查：dev/frozen 无共享 id/query/gold，最大跨 split query 相似度 0.227273（阈值 0.8）；`eval/run_phase2_experiments.py` 直接拒绝 frozen，`eval/run_frozen_acceptance.py` 对同 dataset 只允许一次 `status=completed` 验收。
- **真实语义模型（固定精确版本）**：`BAAI/bge-small-zh-v1.5` @ `7999e1d3359715c523056ef9478215996d62a620`（Hugging Face，MIT，中文），`model.safetensors` 95,827,648 bytes（sha256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`），512 维，pooling=cls，查询指令 `为这个句子生成表示以用于检索相关文章：`，文档指令为空，L2 归一化，CPU 推理；依赖固定 `sentence-transformers==6.3.0 / torch==2.16.0 / transformers==5.27.1 / tokenizers==0.23.3` 等（`requirements-semantic.txt`）。模型缓存在用户目录（工作树外，不提交权重）；依赖缺失、下载失败、加载失败、模型/索引不兼容、推理超时均给出稳定 `SEMANTIC_*` / `INDEX_INCOMPATIBLE` 错误，**不静默回退 hash**。本机实测：加载+建索引约 12.5s，语义检索单题均值约 13ms（vector/hybrid）、约 32ms（hybrid+rerank）。
- **Dev 基线（answerable n=24；主指标 nDCG@3/Hit@3）**：hash vector Hit@3 7/24、nDCG@3 0.2192；真实语义 vector 12/24、0.3770；BM25 20/24、0.6686；hash hybrid 10/24、0.3189；hash hybrid+rerank 22/24、0.7311；语义 hybrid 20/24、0.6061；语义 hybrid+rerank 22/24、0.7366。逐题候选来源/排名/融合前后位置/重排前后位置/延迟/归因保存在 `phase2_dev_results.json`。
- **错例归因（dev）**：区分 `candidate_recall_shortage`、`rrf_ranking_degradation`、`rerank_misranking`、`data_or_gold_issue`、`ranking_shortfall`、`system_error` 与 `not_applicable`；dev 自动校验通过，`data_or_gold_issue=0`。语义 hybrid 相对语义 vector 改善 7 题（d01/d05/d06/d08/d09/d19/d23）且无损；语义 hybrid 相对 BM25 仅损害 d20（multi_hop）净 -1；语义 hybrid+rerank 相对语义 hybrid 改善 d20/d22 无损。**BM25 优势在真实语义模型下仍部分存在但不再全面**：dev keyword 上 BM25 Hit@3 8/8、nDCG@3 0.954 仍最高（语义 hybrid+rerank 8/8 但 nDCG@3 0.891）；paraphrase 上语义 hybrid/rerank 8/8 反超 BM25 7/8；multi_hop 上 BM25 5/8 高于语义 vector 1/8 与语义 hybrid 4/8，但语义 hybrid+rerank 6/8 反超。
- **融合参数实验（只看 dev）**：运行前在 `eval/experiments/fusion_search_space.json` 登记有限空间：语义 hybrid `candidate_k {10,20,30} × rrf_k {10,60}` 共 6 个 + 语义 hybrid+rerank `candidate_k {20,30} × rrf_k {10,60} × rerank_input_k {10,20}` 共 8 个（14 个配置全部保存）；关键词硬约束 `keyword Hit@3 >= BM25 keyword Hit@3` 且 `keyword nDCG@3 >= BM25 keyword nDCG@3 - 0.02`；按 answerable nDCG@3 → Hit@3 → MRR@3 → 延迟 → config_id 选择。
- **真实负结果**：14 个配置 keyword Hit@3 均为 8/8，但 keyword nDCG@3 最高 0.8914 < 0.9339（BM25 0.9539-0.02），**没有任何配置通过关键词硬约束**，所以按预登记规则 `selected=null`、建议保留 BM25（`keep_bm25_no_config_satisfied_keyword_constraint`）。语义 hybrid+rerank 的 answerable nDCG@3 0.7366 虽高于 BM25 0.6686，但未满足预登记约束，未强行上线复杂方案；也没有在看过 dev 结果后修改搜索空间/规则。
- **Frozen 最终验收（只运行一次，`acceptance_run_number=1`）**：dev 方案/代码冻结后运行 `eval/run_frozen_acceptance.py --semantic-local-files-only` 一次，结果写入 `eval/FROZEN_ACCEPTANCE.md` / `eval/results/phase2_frozen_acceptance.json`（记录 commit、dataset_sha256、frozen 子集 sha256、模型精确 revision/config、全部分数与逐题证据；同 dataset 重复运行被 guard 拒绝）。frozen answerable n=16：hash vector Hit@3 5/16、语义 vector 8/16、BM25 10/16、hash hybrid 7/16、hash hybrid+rerank 8/16、语义 hybrid 11/16（nDCG@3 0.6101）、语义 hybrid+rerank 9/16（nDCG@3 0.4539）、`selected_dev_plan`（规则 fallback BM25）10/16（nDCG@3 0.5164）。按预登记 dev 规则仍保留 BM25（未选出复杂方案）；frozen 观察到语义 hybrid 单次略高于 BM25，但只有 16 题且语义 hybrid+rerank 更低/出现 rerank 误排，**没有据此回改 dev 或参数**。**未运行真实生成模型，partial/unanswerable 的生成式拒答/处理结果明确未评测，不伪造**；静态检索只覆盖检索指标，不评价生成答案质量。
- **测试**：新增 `tests/test_semantic.py`（语义配置指纹、依赖缺失/下载失败/加载/维度不兼容/推理超时、不静默回退、索引不兼容）与 `tests/test_phase2_retrieval.py`（dev/frozen 隔离、归因、融合选择规则与负结果、预登记有限空间、逐题证据、frozen 一次性 guard）；CI 不下载模型，真实模型测试用 `COMPASS_RUN_REAL_SEMANTIC_TESTS=1` 显式开启。

### 第四阶段：真实模型端到端问答与拒答评测

评测入口：`eval/run_real_eval.py`（真实调用 `RAGService`：检索→证据评估→LLM 生成→结构化答案与引用）。报告与机器可读结果见下表，逐题保存原始答案、检索证据、引用、token usage、延迟、重试与系统错误，可按相同配置复现。

| 范围 | 机器可读结果 | 中文报告 |
| --- | --- | --- |
| dev 冒烟（分层抽样） | `eval/results/phase4_dev_smoke_real_eval.json` | `eval/PHASE4_DEV_SMOKE_REPORT.md` |
| frozen 32 最终问答/拒答验收 | `eval/results/phase4_frozen_real_eval.json` | `eval/PHASE4_REAL_EVAL.md` |

固定口径（评测前确定，未用 frozen 结果调提示词、拒答阈值或检索参数）：

- 生成模型 `qwen-plus`（temperature=0、max_tokens=1024、seed=42，超时/重试沿用配置并记录到结果）；LLM judge 固定 `qwen-max` 与 rubric 版本 `real-judge-rubric-v1`，judge 输出逐题理由，标注为模型评审、不冒充人工事实。
- 检索不变：本地语义嵌入 `BAAI/bge-small-zh-v1.5`（固定 revision）+ BM25 hybrid（服务默认 top_k=3/candidate_k=20/rrf_k=60）。因此这是“本地检索 + 真实生成”的混合配置，不声称全云端同一 provider；云端 embedding 检索评测仍未运行。
- 拒答/部分回答：unanswerable 统计正确拒答率与违规作答率；answerable 统计正常回答率、误拒率；partial 区分恰当部分回答、过度扩展/编造、完全拒答；系统故障与语义拒答分开，系统错误不进语义分母。引用准确性用确定性文件级口径（引用文件是否在实际检索证据内、是否覆盖 gold 文件），语义正确性/忠实度由 LLM judge 评。
- 成本：未取得可核验价格依据时只报告 token 总量、调用/重试与平均/p95 延迟，不估算金额；评测顺序执行、不做高并发真实压测。
- frozen 生成式评测同一数据集只完成一次（脚本 guard 拒绝重复运行；显式 `--allow-frozen-rerun` 会在报告中如实记录）。这与第二阶段 frozen 检索一次性验收是两个不同对象，未重复第二阶段检索验收、未修改 frozen 题目/gold。

运行方式（密钥只从本机环境变量或根目录 `.env` 读取：规范名 `DASHSCOPE_API_KEY`，等价别名 `OPENAI_API_KEY`/`LLM_API_KEY`；报告只记录来源类型与 base_url 来源类型，不记录密钥或私有主机）：

```powershell
# 1) 单次低成本连通性检查
.\.venv\Scripts\python.exe eval\run_real_eval.py --probe-only
# 2) dev 小规模冒烟（每组首题，共 5 题）
.\.venv\Scripts\python.exe eval\run_real_eval.py --split dev --smoke
# 3) frozen 32 最终评测（参数与 dev 冒烟时固定，不再调整）
.\.venv\Scripts\python.exe eval\run_real_eval.py --split frozen
```

安全注意：不要把 `.env`、真实 API Key 或含私有 `base_url` 的配置提交到 git，也不要把密钥贴到聊天/PR；结果 JSON 只含脱敏后的配置摘要与逐题答案/证据。真实 API 冒烟测试（`tests/test_real_api.py`）默认 skip，仅在显式设置 `LLM_COMPASS_RUN_REAL_API=1` 后运行一次极小调用。

本分支实测（评测代码 commit `302125e`；dev 仅冒烟验证链路，frozen 32 为最终口径，见 `eval/PHASE4_REAL_EVAL.md`）：

- **dev 冒烟 5 题**：answerable 3/3 正常回答且 judge 全 `correct/supported`；unanswerable 1/1 正确拒答；partial 1/1 完全拒答（`grade=no`，尽管支持证据已在 top-3 内）。生成 token 7,569、judge 4,543，ask 延迟 mean 4,985ms / p95 10,198ms，系统错误 0、重试 0。
- **frozen answerable 16（语义分母 14）**：正常回答 12（率 0.8571），误拒 2（c04/c06 均为 `grade=no`；c04/c06 的 gold 在二阶段语义 hybrid 检索中未进 top-3，与本次 top_k=3 证据不足一致），系统错误 2（c09/c14 在生成阶段 `MODEL_TIMEOUT`，有限重试后仍失败，单独计数不进语义分母，系统错误率 2/16）。
- **frozen unanswerable 8**：正确拒答 8/8（率 1.0000），违规作答 0。
- **frozen partial 8**：恰当部分回答 0、过度扩展/编造 0、完全拒答 8（率 1.0000）。这是本阶段最重要的负结果：其中 7/8 题的支持证据实际已进入 top-3，拒答并非检索失败，而是当前二元 `grade` 门（“是否足以回答”只有 yes/no）无法表达“只能部分回答”，证据不足以完整回答时直接完全拒答。本次不依据 frozen 调整阈值/提示词；如需改进，应在新 dev 上登记实验、递增数据集/评测版本后再评，不得回头用 frozen 结果调参重跑（guard 已拒绝同数据集重复运行）。
- **质量与引用（仅 12 题实质回答）**：LLM judge 全部 `correct/supported`（12/12）；确定性引用平均精确率 1.0000、平均 gold 文件覆盖 1.0000，无证据外引用、无缺失引用段。高分只覆盖已回答子集，不能抵消误拒、partial 完全拒答与超时。
- **成本与延迟**：生成 calls 78 / attempts 80 / retries 2，prompt 40,935 + completion 4,663 = total 45,598 tokens（2 题失败调用的 usage 未知，未编造）；judge total 21,138 tokens（12 calls）。ask 延迟 mean 6,634ms / p95 27,000ms（p95 受两题生成超时+重试影响）。无可核验价格依据，仅报告 token；未做真实高并发压测。

### 第五阶段 A：三态证据门（yes / partial / no）与覆盖率验证

详细设计、治理审计与边界见 `eval/PHASE5_EVIDENCE_GATE.md`，离线指标见 `eval/PHASE5_GATE_EVAL_REPORT.md` 与 `eval/results/phase5_gate_offline_simulation.json`。

- **新 dev（不碰旧基线）**：独立 `phase5-dev-v1` 30 题（answerable 12 / partial 10 / unanswerable 8），逐事实标注 `necessary_facts`，全部 `machine_reviewed`（非人工审核），与 legacy/dev/frozen 隔离；既有治理题集未改动（`dataset_sha256` 与冻结记录一致），frozen 零触碰。owner 抽检对照见 `eval/audit/PHASE5_DEV_REVIEW.md`。
- **预登记对照**（`eval/experiments/phase5_gate_search_space.json`，运行前登记）：legacy 二元、纯覆盖率 0.4/0.5/0.6 与 `gap_aware`（必要事实+关键缺口）五候选，离线确定性模拟（hash 嵌入 hybrid top-3，逐事实判定为检索证据对 gold 的确定性对照，不调用 LLM）。结果：gap_aware 与理想 grade 一致 30/30，0.4/0.5 为 29/30（漏 p22 类低覆盖但决定性有据的部分回答），0.6 与 legacy 为 21/30（partial 全过度拒答）；answerable 规则误拒与 unanswerable 违规均为 0，另 3 题不一致来自检索失败（p06/p09/p19 决定性事实未召回）单独归因。**不宣称 0.5 最优**：固定阈值有“覆盖率达标但缺决定性结论仍放行”的结构盲区（规则层测试证明，本次检索分布未实例化），且数值含义随事实拆解粒度漂移。
- **真实模型冒烟已运行（dev 分层 5 题 + p13 修复单题复验）**：正常回答 2（judge correct/supported）、正确拒答 1、误拒 1（p01 语义检索未召回含数值 chunk，判定与证据相符）；p13 门判定 2/2 正确但生成两次泄露无依据数值（缺口声明句含迁移数值 1.5），输出校验拦截、约束修复未果后确定性模板降级（judge faithfulness=supported，行为记 `partial_template_fallback`，不冒充自由生成恰当；修复增量 chat +1,045 tokens）。未新建独立验收集、未复用旧 frozen 再评，停在 dev；离线（规则，n=30）与真实（判定+生成）口径不可混用，详见主报告第 7/7.1 节。

### 第五阶段 C：真实 Cross-Encoder 重排专项验证（结论：默认不启用）

完整报告见 `eval/PHASE5_RERANK_REPORT.md`（脚本生成），机器可读结果见 `eval/results/phase5_rerank_dev_results.json`，预登记见 `eval/experiments/phase5_rerank_search_space.json`（在本报告任何数字产生前登记并先行提交 `518fad2`）。

- **实现（可插拔、显式 opt-in）**：`llm_compass/cross_encoder.py` 的 `CrossEncoderReranker` 实现既有 `Reranker` 协议，固定模型 `BAAI/bge-reranker-base` @ `2cfc18c9415c912f9d8155881c133215df768a70`（MIT，中英，`XLMRobertaForSequenceClassification` 278M 参数；`model.safetensors` 1,112,206,140 bytes，sha256 `ced967c4…33fbd`，下载脚本 `eval/download_rerank_model.py` 全量校验，snapshot 只下必需文件；对照候选 v2-m3 为 568M/2.27GB，未采用的理由只依据元数据）。无指令前缀，CPU、`batch_size=32`、`max_length=512`、score 为模型默认 sigmoid（单调、不影响排序）；依赖与语义后端同栈（`requirements-rerank.txt` → `requirements-semantic.txt` 固定版本）。服务/CLI/API 统一由 `RERANK_BACKEND=none|lexical|cross_encoder` 控制（默认 `none` 不加载模型；指定 `cross_encoder` 时服务启动急切加载、不可用以 `RERANK_*` fail-clear 且不回退 lexical——API 层体现为 `startup_error` → `/readyz` 503）。单次重排推理超时须小于端到端请求超时。rerank 不进入向量索引指纹（见上文索引版本小节；`--rebuild-index` 不需要重排模型）。
- **数据治理**：phase2 dev（d01–d32）已用于融合搜索/选型且 lexical 改善题号等结论已观测，故不作本阶段选择集（只作次级复现）；新建 `phase5-rerank-dev-v1` 32 题（answerable 24 = keyword/paraphrase/multi_hop 各 8，partial 4，unanswerable 4；全部 `machine_reviewed` 非人工审核）作主选择集，与治理题集及 phase5 证据门 dev 隔离（最大 query 相似度 0.329、gold 无子串重叠），不进入旧治理题集 sha。frozen 零触碰；未做真实 provider smoke（端到端由注入式替身回归测试覆盖），不构造人工冻结集。
- **主 dev 质量（answerable n=24；partial/unanswerable 不进 Hit 分母）**：BM25 Hit@3 23、nDCG@3 0.9067；语义 vector 20、0.7192；语义 hybrid（无重排）23、0.8814；lexical rerank **24、0.9484**（35ms）；Cross-Encoder k20 23、0.9276（4022ms）、k10 23（Hit@4 24）、nDCG@3 0.9276（2055ms）。相对无重排 hybrid：Hit@3/4 净 0（仅名次改善 r04/r09/r10/r14、名次受损 r05 仍命中），nDCG@3 +0.0462；相对 lexical：Hit@3/4 净 −1（r17：融合名次 [6,1]，lexical 救回至完整 rank 3，Cross-Encoder k20 未救回、k10 rank 4；r05 关键词 gold 由第 1 降为第 2 仍命中）。分层：paraphrase 上 Cross-Encoder/lexical 均 8/8 且 nDCG@3 1.000（优于 hybrid 0.862）；multi_hop 上 Cross-Encoder 与 hybrid 同为 7/8、0.829（BM25/lexical 8/8、0.845）；keyword 上三者 Hit@3 均 8/8，但 nDCG@3：BM25 1.000、lexical 1.000、hybrid 与 Cross-Encoder 均 0.9539（Cross-Encoder 未改变 hybrid 的关键词排序）。partial 支持证据 Hit@4 四路均为 1.000（n=4，饱和不具区分度）；`system_errors` 全 0；生成式拒答/部分回答未评测。注意新 dev 整体偏易（BM25 23/24 高于 phase2 dev 的 20/24、keyword 子集 BM25 nDCG 达 1.000 饱和），跨 dev 数值不可直接横比。
- **守门判定（预登记，失败即禁用）**：nDCG@3 严格提升 ✓、Hit@3 不降 ✓、keyword Hit@3 保护 ✓、**keyword nDCG@3 保护 ✗（0.9539 < BM25 1.0000 − 0.02）** → 总守门未通过。需注意这条失败有结构性成分（与第二阶段同一机理：hybrid 本身已低于 BM25 关键词上限）；但即使豁免该项，Cross-Encoder 在主 dev 上仍不优于 lexical（Hit −1、nDCG −0.0208）而延迟约 115 倍、另加一次性加载 2255ms 与 RSS 差约 1383MiB（873MB→2323MB，语义模型已加载的前提下粗测；权重 1.11GB），性价比不成立。次级复现集（phase2 dev，n=24，不参与选择）方向一致：Cross-Encoder k20 Hit@3 21、nDCG@3 0.7411（vs hybrid 20、0.6061；vs lexical 22、0.7366），改善 d20 无受损，但延迟同为约 4004ms。
- **最终建议：`disabled`（保持默认 `RERANK_BACKEND=none`）**。实现保留为显式 opt-in 能力（未来如换更小/更快 reranker、GPU 部署或新 dev 版本重新登记时再议），本次不默认启用、不改生产默认行为；lexical 与无重排路径保持不变。注：生产现行默认检索本为无重排 hybrid，`lexical` 亦为显式可选基线，本阶段未改变二者。脚本连跑 3 次质量指标完全一致（延迟如实波动：纯重排加载 2255–2271ms、20 句对 mean 约 4031–4135ms）。
- **复现**：`python eval/download_rerank_model.py` 后 `python eval/run_phase5_rerank_eval.py --semantic-local-files-only --rerank-local-files-only --include-phase2-dev-secondary`（`--rerank-cache-dir` 可指向既有缓存）。测试：`tests/test_cross_encoder.py`（mock predict 边界/无效输出/超时/启动 fail-clear/索引指纹不含 rerank，14 例；真实模型用例默认 skip，`COMPASS_RUN_REAL_RERANK_TESTS=1` 本机已缓存时运行，CI 不下载权重）。

### 第五阶段 D：最终联调与交付（整合验收）

完整报告见 `eval/PHASE5_FINAL_INTEGRATION_REPORT.md`，机器可读验收见 `eval/results/phase5_final_verification.json`。在同一 `main`（A `fe0bfdb` → B `4571374` → C `bca9ad7`）上独立复跑：默认 pytest 于 CI 环境（仅 `requirements-dev.txt`）与开发环境（+语义依赖）均为 **333 passed, 4 skipped**（skip 为 real API/semantic/rerank/Docker 四门，预期）；真实语义门 9 passed、真实 CrossEncoder predict 门 15 passed、Docker 认证集成门 1 passed；`compileall`/`pip check`/审计 `--check`、离线两次复现与治理两次复现一致。强制认证全链路（真实 uvicorn+fake，`eval/run_phase5_final_auth_check.py`）：401→错密码 401→登录 200→ask 200（Cookie 与独立 bearer）→测试小阈值 429+`Retry-After: 10`→恢复 200→logout 后旧 session 401（生产限流默认 300/60s 不变）。真实模型 smoke（认证 HTTP，`qwen-plus`+本地 bge hybrid、`gap_aware`/`prompt_guard`、rerank 默认 none）：p03/p07 正常回答、p23 正确拒答、p13 partial 声明缺口，3 条安全讨论探针未被护栏误杀（非 403）、注入阳性对照 403；直连批次 judge（机器评审）3 题全 `correct/supported`，生成 10,865 / judge 5,393 tokens（只报 token 不估金额）。fake 链路 20 并发 100 请求 0 错误（108.2 rps、p95≈222ms，仅 fake 链路、不代表真实 LLM QPS）。唯一最小修复：`tests/conftest.py` 隔离 fixture 使真实 API 门永远取不到凭据，已窄豁免（开门后 1 passed；默认全量仍 333/4），生产代码零改动。owner 本机配置步骤见报告 §9；边界（单实例、反代 TLS、无 CSRF token、未测真实 20 并发 QPS、未 push）见报告 §10。

## 已知限制与后续计划

当前限制：

- 离线评测嵌入是确定性哈希而非语义模型；真实语义 Embedding 实验在 dev/frozen 静态检索上完成，第四阶段已在该本地检索之上用真实生成模型完成端到端评测，但云端 provider 嵌入的检索评测仍未运行；
- 笔记目前只支持 Markdown 格式；
- 对话没有跨会话的持久记忆；
- 答案正确性、忠实度与引用准确性已在第四阶段评测（LLM judge 为模型评审、引用为文件级确定性口径）；二元 grade 门无法表达“部分回答”的问题已在第五阶段 A 以三态证据门 + 独立 phase5 dev 处理（离线规则对照、真实冒烟与 p13 修复、最终联调复验均已完成，见第五阶段 A/D 小节），不得用 frozen 结果调参；
- `dev` 32 题由 worker 基于 notes 原文生成并通过自动校验（`machine_reviewed`），**不是 owner 人工审核**；其结果只用于开发迭代，不作为最终验收；`frozen` 32 题由 owner 整体确认（`reviewed_by=Vilin-G`，2026-12-30），不是逐题逐字段重审；legacy 60 题保持 `legacy_unreviewed`；
- 关键词硬约束下 dev 无可采用的语义融合配置，按预登记规则保留 BM25；这是真实负结果，不强行上线；semantic hybrid+rerank 的 answerable nDCG@3 虽更高但 keyword nDCG@3 退化触发约束，如需改变约束或引入加权融合，需重新登记 dev 实验版本；
- 真实 Cross-Encoder 重排已实现并完成专项验证，但按预登记守门**默认不启用**（keyword nDCG 保护未过且 CPU 延迟约 4s/题、质量不优于 lexical，见第五阶段 C 小节与 `eval/PHASE5_RERANK_REPORT.md`）；生产默认仍为无重排 hybrid，lexical 为可选确定性基线，Cross-Encoder 仅经 `RERANK_BACKEND=cross_encoder` 显式启用；
- frozen 正式离线基线（`hash-embed-v1`）与第二阶段第二部分真实语义 frozen 一次性验收结果分别记录，不能混用分母或后端口径；
- Docker 部署、20 并发 fake 压测与单管理员认证已在第三/五阶段落地（见上文对应小节）；本项目仍为单实例/单管理员口径，不含公网生产部署、Redis 缓存、复杂多智能体或多用户/RBAC（见 `SECURITY.md` §9 与最终联调报告 §10）。

后续计划：

- 云端 provider 嵌入检索可用 `--backend provider` 在具备凭据后固定模型版本复测并对比离线基线（第四阶段生成式评测使用本地语义检索，未覆盖此项）；
- Cross-Encoder 已实现并验证（默认禁用，保留负结果）；如未来引入更小/更快的 reranker、GPU 推理或调整关键词约束口径，必须重新登记新的 dev 实验版本，不得复用本次已看结果直接改守门上线；
- partial 处理已由第五阶段 A 三态门落地并在最终联调复验（正常/拒答/部分各命中预期）；如继续改进生成层（如模板降级占比），须在新 dev 上登记实验版本（不得用已评 frozen 调阈值）；回答质量评测可再增加人工抽检校准 LLM judge（owner 抽检见最终联调报告 §9）；
- 若需修改 frozen 题目，递增 `dataset_version` 并从 dev 重新复核，旧 frozen 保留为历史版本；同版本 frozen 只允许已记录的一次最终验收；
- 支持更多文档格式、会话历史与持久化；
- 部署为可公开访问的演示服务。

## 版本历史

| 版本 | 内容 |
| --- | --- |
| v0.1 | 单篇笔记 RAG 问答，修复入库与空库幻觉问题 |
| v0.2 | 多笔记加载、内容指纹与自动重建 |
| v0.3 | 回答带来源引用 |
| v0.4 | 迁移官方独立包，修复嵌入接口兼容问题 |
| v0.5 | 改造为 LangGraph 状态图 |
| v0.6 | 意图路由与检索质量评估 |
| v0.7 | FastAPI 服务化 |
| v0.8 | 网页聊天界面 |
| v0.9 | 配置外置与环境变量管理 |
| v1.0 | RAG + LangGraph + FastAPI，形成可运行的完整问答应用 |
| v1.1 | 向量 + BM25 混合检索、RRF 融合与 30 题检索评测集 |
| v1.2 | 第一阶段工程化：统一应用服务与结构化返回、错误分类与重试/超时、索引配置版本化与安全重建、60 题可复现评测（4 组）、pytest 与 CI |
| v1.3 | 第二阶段第一部分：题集审计（60 题逐题数据/词面与实体重合/近重复）、v3 schema 与新候选（32 条 review_pending）、answerability 分母与拒答/系统错误分离、分层基线、冻结规则与复核清单（frozen 待 owner 复核） |
| v1.4 | 第二阶段第二部分：owner 整体确认 32 道新候选并冻结为 frozen（Vilin-G / 2026-12-30）、冻结记录与自动校验、frozen 正式离线检索基线（answerable Hit@3/4、MRR、nDCG；partial/unanswerable 与 system_error 分离且不伪造拒答）、legacy 60 保持 legacy_unreviewed、dev 为空及后续调参需另建开发集说明 |
| v1.5 | 第二阶段第二部分：独立 dev 32 题（machine_reviewed，dev/frozen 隔离校验）、本地 CPU 真实语义 Embedding（BAAI/bge-small-zh-v1.5 固定 revision/指令/归一化/依赖与错误边界）、dev 全量基线与错例归因、预登记有限融合参数实验（真实负结果：关键词硬约束下保留 BM25）、frozen 一次性最终验收（重复运行被拒）与生成式拒答未评测声明 |
| 第四阶段（phase4-real-e2e 分支） | 真实模型接入与端到端评测：OpenAI 兼容别名与生成参数（temperature/max_tokens/seed）、token usage 统计、真实 `RAGService` 问答链路、拒答/部分回答/系统错误分离、固定 rubric LLM judge 与确定性引用指标；dev 冒烟 5 题 + frozen 32 一次性生成式验收（unanswerable 8/8 正确拒答、answerable 正常回答 12/14、partial 8/8 完全拒答暴露二元 grade 门限制、2 题生成超时），逐题证据与 token/延迟报告见 `eval/PHASE4_REAL_EVAL.md` |
| 第五阶段 A（phase5-evidence-gate 分支，`fe0bfdb`） | 三态证据门（逐事实判定 gap_aware）+ phase5 dev 30 题离线对照（30/30）与真实冒烟；p13 生成泄露验收修正（结构化输入+输出校验+模板降级） |
| 第五阶段 B（phase5-security 分支，`4571374`） | 单管理员安全基线：PBKDF2 密码哈希、独立 API token、可撤销会话、登录/问答限流、提示注入护栏、Docker 默认强制认证 fail-closed；PUBLIC 绑定识别修正 |
| 第五阶段 C（phase5-cross-encoder 分支） | 真实 Cross-Encoder 重排专项验证：可插拔真实本地 Cross-Encoder（BAAI/bge-reranker-base 固定 revision，显式 opt-in、默认不启用、不可用 fail-clear 且不进索引指纹）、新建独立 phase5-rerank-dev 预登记对照（相对无重排 hybrid nDCG@3 提升但 keyword 保护未过、质量不优于 lexical 且 CPU 约 4s/题）→ 按预登记守门保留负结果、默认禁用，报告见 `eval/PHASE5_RERANK_REPORT.md` |
| 第五阶段 D（phase5-final-integration 分支） | 最终联调与交付验收：A/B/C 同 main 独立复核（双环境 333/4、真实语义/Cross predict/Docker 认证门、认证全链路真实状态码、认证 HTTP 真实模型 smoke + judge/token、fake 20 并发、CLI 冷/暖）、conftest 真实 API 门最小修复、文档一致性修正与验收报告/verification JSON；ff-only 合并本地 main，未 push |
