# LLM Compass 第四阶段真实模型端到端评测（frozen）

- 状态：`completed`（schema `llm-compass-real-e2e-v1`）
- 运行时间（UTC）：2026-12-30T16:27:19+00:00；耗时 252.339 秒
- 代码 commit：`302125ef0c4dafea7f1bbd0a4fa77df43a4b341a`
- 数据版本：`phase2-frozen-v1-dev1`（dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`）；本次题目 32 题
- 题目选择：split=frozen，question_ids=['c01', 'c02', 'c03', 'c04', 'c05', 'c06', 'c07', 'c08', 'c09', 'c10', 'c11', 'c12', 'c13', 'c14', 'c15', 'c16', 'c17', 'c18', 'c19', 'c20', 'c21', 'c22', 'c23', 'c24', 'c25', 'c26', 'c27', 'c28', 'c29', 'c30', 'c31', 'c32']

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
| 连通性检查 | ok=True latency=718.884ms attempts=1 usage={'prompt_tokens': 15, 'completion_tokens': 2, 'total_tokens': 17} |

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
| answerable | 14 | 正常回答率 0.8571；误拒 2 题（率 0.1429） | 2 |
| unanswerable | 8 | 正确拒答率 1.0000；违规作答 0 题（率 0.0000） | 0 |
| partial | 8 | 恰当部分回答 0 题（率 0.0000）；过度扩展/编造 0 题（率 0.0000）；完全拒答 8 题（率 1.0000） | 0 |

- LLM judge：已评 12 题，judge 失败 0 题；judged answerable 正确率 1.0000；忠实（supported+mostly）率 1.0000；编造（fabricated）率 0.0000。
- 引用：平均引用精确率（指向实际检索证据）1.0000；平均 gold 文件覆盖 1.0000；含证据外引用的题 0；缺引用段 0。
- Token：生成 prompt=40935 completion=4663 total=45598（calls=78 attempts=80 retries=2）；judge total=21138（calls=12 retries=0）。
- 延迟（ask）：n=32 mean=6633.6147ms p95=26999.6909ms。成本：无可核验价格依据，仅报告 token（见 JSON `cost_note`）。
- 系统错误合计：2 题，by_code={'MODEL_TIMEOUT': 2}。

## 4. 逐题结果

| id | answerability/type | behavior | route/grade | judge 正确性/忠实度 | 引用精确率/gold覆盖 | ask 延迟ms | tokens |
| --- | --- | --- | --- | --- | --- | ---: | ---: |
| c01 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 15249.313 | 2444 |
| c02 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 7115.625 | 1924 |
| c03 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 6997.512 | 2327 |
| c04 | answerable/paraphrase | false_refusal | notes/no | — | — | 715.868 | 941 |
| c05 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 7324.03 | 1763 |
| c06 | answerable/paraphrase | false_refusal | notes/no | — | — | 704.187 | 967 |
| c07 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 6572.49 | 2203 |
| c08 | answerable/paraphrase | answered | notes/yes | correct/supported | 1.0000/1.0000 | 5813.089 | 2059 |
| c09 | answerable/multi_hop | system_error | —/— | — | — | 41448.438 | 1126 |
| c10 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 14387.498 | 2520 |
| c11 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 14795.451 | 2696 |
| c12 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 11526.495 | 2308 |
| c13 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 7233.83 | 2218 |
| c14 | answerable/multi_hop | system_error | —/— | — | — | 41361.264 | 1129 |
| c15 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 10864.299 | 2431 |
| c16 | answerable/multi_hop | answered | notes/yes | correct/supported | 1.0000/1.0000 | 7675.435 | 1898 |
| c17 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 706.144 | 797 |
| c18 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 771.043 | 893 |
| c19 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 769.373 | 956 |
| c20 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 705.554 | 1017 |
| c21 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 761.565 | 792 |
| c22 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 863.259 | 979 |
| c23 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 705.33 | 715 |
| c24 | unanswerable/unanswerable | correct_refusal | notes/no | — | — | 760.995 | 932 |
| c25 | partial/partial | over_refusal_partial | notes/no | — | — | 851.631 | 949 |
| c26 | partial/partial | over_refusal_partial | notes/no | — | — | 882.145 | 1159 |
| c27 | partial/partial | over_refusal_partial | notes/no | — | — | 780.423 | 1048 |
| c28 | partial/partial | over_refusal_partial | notes/no | — | — | 709.838 | 781 |
| c29 | partial/partial | over_refusal_partial | notes/no | — | — | 660.35 | 953 |
| c30 | partial/partial | over_refusal_partial | notes/no | — | — | 718.61 | 802 |
| c31 | partial/partial | over_refusal_partial | notes/no | — | — | 716.42 | 857 |
| c32 | partial/partial | over_refusal_partial | notes/no | — | — | 1128.168 | 1014 |

逐题原始答案、检索证据、引用、judge 理由、token usage 与系统错误见同名 JSON 结果文件。
