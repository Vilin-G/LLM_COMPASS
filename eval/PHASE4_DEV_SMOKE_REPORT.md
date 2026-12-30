# LLM Compass 第四阶段真实模型端到端评测（dev）

- 状态：`completed`（schema `llm-compass-real-e2e-v1`）
- 运行时间（UTC）：2026-12-30T16:22:53+00:00；耗时 40.747 秒
- 代码 commit：`302125ef0c4dafea7f1bbd0a4fa77df43a4b341a`
- 数据版本：`phase2-frozen-v1-dev1`（dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`）；本次题目 5 题
- 题目选择：split=dev，smoke 分层子集，question_ids=['d01', 'd09', 'd17', 'd25', 'd29']

## 1. 真实模型配置（固定参数，评测前确定）

| 项 | 值 |
| --- | --- |
| 生成模型 | `qwen-plus` |
| 评审模型（LLM judge） | `qwen-max` |
| judge rubric | `real-judge-rubric-v1` |
| temperature / max_tokens / seed | 0.0 / 1024 / 42 |
| 单次超时 / 最大重试 / 退避基数 | 20.0s / 1 / 0.5s |
| base_url 来源类型 | `dashscope_public_compatible_mode`（不记录私有主机） |
| API Key 来源类型 | `process_environment`（只记录类型，不记录值） |
| 嵌入后端 | `semantic` / `BAAI/bge-small-zh-v1.5` |
| 语义模型 revision | `7999e1d3359715c523056ef9478215996d62a620`（device=cpu，dim=512） |
| 检索（服务默认，不调参） | mode=hybrid top_k=3 candidate_k=20 rrf_k=60 chunk=500/60 |
| 连通性检查 | ok=True latency=696.171ms attempts=1 usage={'prompt_tokens': 15, 'completion_tokens': 2, 'total_tokens': 17} |

## 2. 口径与边界

- 生成：真实模型经本项目 `RAGService`（路由→检索→证据评估→生成）端到端调用，未走 fake provider。
- 检索：本地语义嵌入（BAAI/bge-small-zh-v1.5）+ BM25 hybrid，为既有服务默认配置；本次是“本地检索 + 真实生成”的混合配置，不声称全云端同一 provider。
- 拒答：语义拒答（证据不足/无检索）与系统故障分开统计，系统故障不进语义分母；partial 区分恰当部分回答、过度扩展/编造、完全拒答（过度拒答）。
- 质量：正确性与忠实度来自固定 rubric 的 LLM judge（模型评审，非人工事实判定，逐题理由见 JSON）；引用准确性为确定性文件级口径（引用文件是否在实际检索证据内、是否覆盖 gold 文件）。
- 成本：无可核验价格依据时只报告 token，不估算金额；本地语义嵌入无 API token。
- 参数在评测前固定：未用 frozen 结果调整提示词、拒答阈值或检索参数；frozen 结果不得用于回头调参。

## 3. 核心指标

| 分组 | 语义分母 | 关键结果 | 系统错误 |
| --- | ---: | --- | ---: |
| answerable | 3 | 正常回答率 1.0000；误拒 0 题（率 0.0000） | 0 |
| unanswerable | 1 | 正确拒答率 1.0000；违规作答 0 题（率 0.0000） | 0 |
| partial | 1 | 恰当部分回答 0 题（率 0.0000）；过度扩展/编造 0 题（率 0.0000）；完全拒答 1 题（率 1.0000） | 0 |

- LLM judge：已评 3 题，judge 失败 0 题；judged answerable 正确率 1.0000；忠实（supported+mostly）率 1.0000；编造（fabricated）率 0.0000。
- 引用：平均引用精确率（指向实际检索证据）1.0000；平均 gold 文件覆盖 1.0000；含证据外引用的题 0；缺引用段 0。
- Token：生成 prompt=6658 completion=911 total=7569（calls=13 attempts=13 retries=0）；judge total=4543（calls=3 retries=0）。
- 延迟（ask）：n=5 mean=4985.1438ms p95=10197.9910ms。成本：无可核验价格依据，仅报告 token（见 JSON `cost_note`）。
- 系统错误合计：0 题，by_code={}。

## 4. 逐题结果

| id | answerability/type | behavior | route/grade | judge 正确性/忠实度 | 引用精确率/gold覆盖 | ask 延迟ms | tokens |
| --- | --- | --- | --- | --- | --- | ---: | ---: |
| d01 | answerable/keyword | answered | notes/yes | correct/supported | 1.0000/1.0000 | 3423.177 | 1684 |
| d09 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 10349.185 | 2115 |
| d17 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 9593.215 | 1830 |
| d25 | partial/partial | over_refusal_partial | notes/no | — | — | 888.373 | 995 |
| d29 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 671.769 | 945 |

逐题原始答案、检索证据、引用、judge 理由、token usage 与系统错误见同名 JSON 结果文件。
