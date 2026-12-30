# LLM Compass 阶段二分层检索基线（含 frozen 正式验收基线）

- 数据版本：`phase2-frozen-v1-dev1`（dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`）
- 嵌入后端：`offline` / `hash-embed-v1`（维度 256）
- 后端说明：确定性特征哈希嵌入（词 + 字符二元组），不是语义模型；不能代表真实 provider 语义效果
- 口径边界：`offline_retrieval_static_rule_only`；是否运行生成模型：否；partial/unanswerable 的生成式拒答结果未评测，不伪造。
- 固定参数：chunk_size=500, chunk_overlap=60, candidate_k=20, rrf_k=60, cutoff=4；未调 RRF、未换 Embedding
- 历史 60 题文件：`eval/questions.json`；治理 legacy 投影与历史题集一致：是
- 与归档离线结果指标一致：是

## 1. 分母与口径

- **Hit@k / MRR / nDCG 只统计 `answerability=answerable` 且检索未发生系统故障的题；**
  `partial` 与 `unanswerable` 不进入 Hit@k 分母。
- 多跳题要求所有 gold 证据均出现在 top-k；complete rank 取各证据首次命中名次的最大值，同时单独报告 evidence recall@k。
- 语义拒答（证据不足/无检索结果/空库）与系统故障（索引/模型/嵌入/配置错误等）分开统计；系统故障不进入检索分母，也不进入语义拒答分母。
- 本脚本只跑检索，不运行 LLM grade/生成；因此不声明 unanswerable 的“正确拒答率”，outcome 指标函数已在 `llm_compass/evaluation.py` 实现并由测试覆盖。
- `frozen` 当前 32 条；`dev` 当前 32 条。 冻结题全部为 owner 确认（reviewed_by=['Vilin-G']，reviewed_at=['2026-12-30']），frozen 只用于最终验收。
- 开发集 `dev` 只用于阶段二开发审计，不进入最终冻结验收。

## 2. Legacy 60 题历史基线复核（answerable 分母：60）

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vector | 38/60 (63.3%) | 40/60 (66.7%) | 0.5361 | 0.5691 | 0.667 | 60 / 60 |
| bm25 | 54/60 (90.0%) | 56/60 (93.3%) | 0.8000 | 0.8340 | 0.933 | 60 / 60 |
| hybrid | 48/60 (80.0%) | 49/60 (81.7%) | 0.7069 | 0.7348 | 0.817 | 60 / 60 |
| hybrid+rerank | 50/60 (83.3%) | 51/60 (85.0%) | 0.7542 | 0.7786 | 0.850 | 60 / 60 |
- Legacy 可回答标签计数：{'answerable': 60, 'partial': 0, 'unanswerable': 0}；题型计数：{'keyword': 28, 'mixed': 13, 'paraphrase': 19}；审核状态：{'legacy_unreviewed': 60}

### 2.1 按旧标签 legacy_type 分层（Hit@3 / Hit@4 / MRR / nDCG）

| 检索组 | 分层 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | both | 13 | 10 | 10 | 0.6795 | 0.7024 |
| vector | keyword | 28 | 18 | 19 | 0.5268 | 0.5651 |
| vector | semantic | 19 | 10 | 11 | 0.4518 | 0.4838 |
| bm25 | both | 13 | 12 | 12 | 0.8333 | 0.8562 |
| bm25 | keyword | 28 | 28 | 28 | 0.9048 | 0.9294 |
| bm25 | semantic | 19 | 14 | 16 | 0.6228 | 0.6782 |
| hybrid | both | 13 | 12 | 12 | 0.8333 | 0.8562 |
| hybrid | keyword | 28 | 24 | 25 | 0.7589 | 0.7926 |
| hybrid | semantic | 19 | 12 | 12 | 0.5439 | 0.5664 |
| hybrid+rerank | both | 13 | 11 | 12 | 0.8269 | 0.8509 |
| hybrid+rerank | keyword | 28 | 27 | 27 | 0.8631 | 0.8890 |
| hybrid+rerank | semantic | 19 | 12 | 12 | 0.5439 | 0.5664 |

### 2.2 按词面重合桶（query_token_coverage）与实体锚点分层

分桶定义见 `eval/audit/AUDIT_REPORT.md`：zero / low / medium / high；实体锚点 = query 与 gold 至少共享一个关键实体。

| 检索组 | 重合桶 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | zero | 9 | 6 | 6 | 0.6111 | 0.6257 |
| vector | low | 30 | 15 | 16 | 0.3917 | 0.4274 |
| vector | medium | 17 | 14 | 15 | 0.7402 | 0.7760 |
| vector | high | 4 | 3 | 3 | 0.5833 | 0.6250 |
| bm25 | zero | 9 | 8 | 8 | 0.7407 | 0.7778 |
| bm25 | low | 30 | 25 | 27 | 0.7444 | 0.7839 |
| bm25 | medium | 17 | 17 | 17 | 0.9118 | 0.9349 |
| bm25 | high | 4 | 4 | 4 | 0.8750 | 0.9077 |
| hybrid | zero | 9 | 6 | 7 | 0.6944 | 0.7145 |
| hybrid | low | 30 | 22 | 22 | 0.6056 | 0.6385 |
| hybrid | medium | 17 | 16 | 16 | 0.8627 | 0.8824 |
| hybrid | high | 4 | 4 | 4 | 0.8333 | 0.8750 |
| hybrid+rerank | zero | 9 | 6 | 6 | 0.6667 | 0.6667 |
| hybrid+rerank | low | 30 | 24 | 25 | 0.6806 | 0.7195 |
| hybrid+rerank | medium | 17 | 16 | 16 | 0.9020 | 0.9118 |
| hybrid+rerank | high | 4 | 4 | 4 | 0.8750 | 0.9077 |

| 检索组 | 实体锚点 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | entity_anchor | 45 | 29 | 30 | 0.5315 | 0.5657 |
| vector | no_entity_anchor | 15 | 9 | 10 | 0.5500 | 0.5795 |
| bm25 | entity_anchor | 45 | 42 | 43 | 0.8352 | 0.8662 |
| bm25 | no_entity_anchor | 15 | 12 | 13 | 0.6944 | 0.7374 |
| hybrid | entity_anchor | 45 | 38 | 38 | 0.7259 | 0.7561 |
| hybrid | no_entity_anchor | 15 | 10 | 11 | 0.6500 | 0.6708 |
| hybrid+rerank | entity_anchor | 45 | 40 | 41 | 0.7944 | 0.8241 |
| hybrid+rerank | no_entity_anchor | 15 | 10 | 10 | 0.6333 | 0.6421 |

### 2.3 按来源文档分层（legacy）

| 检索组 | 来源文件 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | Chroma与向量库.md | 14 | 10 | 10 | 0.6667 | 0.6786 |
| vector | LangGraph补充.md | 4 | 3 | 3 | 0.5000 | 0.5655 |
| vector | RAG评估.md | 14 | 7 | 9 | 0.4167 | 0.4731 |
| vector | 检索算法.md | 16 | 11 | 11 | 0.6042 | 0.6250 |
| vector | 随手记.md | 12 | 7 | 7 | 0.4444 | 0.4802 |
| bm25 | Chroma与向量库.md | 14 | 12 | 13 | 0.6845 | 0.7467 |
| bm25 | LangGraph补充.md | 4 | 4 | 4 | 1.0000 | 1.0000 |
| bm25 | RAG评估.md | 14 | 12 | 13 | 0.7679 | 0.8088 |
| bm25 | 检索算法.md | 16 | 14 | 14 | 0.8021 | 0.8207 |
| bm25 | 随手记.md | 12 | 12 | 12 | 0.9028 | 0.9276 |
| hybrid | Chroma与向量库.md | 14 | 11 | 11 | 0.7381 | 0.7500 |
| hybrid | LangGraph补充.md | 4 | 3 | 3 | 0.7500 | 0.7500 |
| hybrid | RAG评估.md | 14 | 11 | 11 | 0.7024 | 0.7236 |
| hybrid | 检索算法.md | 16 | 13 | 13 | 0.7083 | 0.7351 |
| hybrid | 随手记.md | 12 | 10 | 11 | 0.6597 | 0.7244 |
| hybrid+rerank | Chroma与向量库.md | 14 | 10 | 11 | 0.6131 | 0.6566 |
| hybrid+rerank | LangGraph补充.md | 4 | 4 | 4 | 0.8333 | 0.8750 |
| hybrid+rerank | RAG评估.md | 14 | 12 | 12 | 0.7024 | 0.7423 |
| hybrid+rerank | 检索算法.md | 16 | 13 | 13 | 0.7812 | 0.7894 |
| hybrid+rerank | 随手记.md | 12 | 11 | 11 | 0.9167 | 0.9167 |

## 3. Frozen 正式验收基线（owner 已确认，只用于最终验收）

- 数量：32；可回答标签：{'answerable': 16, 'partial': 8, 'unanswerable': 8}；题型：{'multi_hop': 8, 'paraphrase': 8, 'partial': 8, 'unanswerable': 8}；审核状态：{'human_reviewed': 32}
- reviewed_by：['Vilin-G']；reviewed_at：['2026-12-30']；review_scope：['holistic_32_candidates']
- 确认依据：owner 整体确认：『我大致看过了，没什么问题感觉』；协调者记录为 owner 对 32 道新候选（冻结前为待复核候选）的整体确认，不包括对 legacy 60 的逐题重审。
- 指标口径：仅离线检索静态规则（hash-embed-v1），不运行 LLM grade/生成；partial/unanswerable 的生成式拒答结果标为“未评测”，不伪造；system_error 单独统计。
- frozen 只用于最终验收，不得根据 frozen 结果反复改题或调参；若需修改题目必须新增 dataset_version 并从 dev 重新复核。

### 3.1 Answerable 检索题 Hit@3/4、MRR、nDCG（分母仅 answerable 且无系统故障）

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vector | 5/16 (31.2%) | 7/16 (43.8%) | 0.3438 | 0.3663 | 0.438 | 16 / 16 |
| bm25 | 10/16 (62.5%) | 11/16 (68.8%) | 0.4948 | 0.5433 | 0.719 | 16 / 16 |
| hybrid | 7/16 (43.8%) | 9/16 (56.2%) | 0.3958 | 0.4370 | 0.594 | 16 / 16 |
| hybrid+rerank | 8/16 (50.0%) | 11/16 (68.8%) | 0.4427 | 0.5034 | 0.719 | 16 / 16 |

### 3.2 Frozen 按题型分层

| 检索组 | query_type | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | multi_hop | 8 | 3 | 5 | 0.4375 | 0.4827 |
| vector | paraphrase | 8 | 2 | 2 | 0.2500 | 0.2500 |
| bm25 | multi_hop | 8 | 4 | 5 | 0.4688 | 0.5077 |
| bm25 | paraphrase | 8 | 6 | 6 | 0.5208 | 0.5789 |
| hybrid | multi_hop | 8 | 4 | 5 | 0.4688 | 0.5077 |
| hybrid | paraphrase | 8 | 3 | 4 | 0.3229 | 0.3663 |
| hybrid+rerank | multi_hop | 8 | 3 | 6 | 0.4688 | 0.5365 |
| hybrid+rerank | paraphrase | 8 | 5 | 5 | 0.4167 | 0.4702 |

### 3.3 Frozen Partial / Unanswerable / 系统错误（分开统计，均不进入 Hit@k）

| 检索组 | partial 数 | 支持证据 Hit@4 | 支持证据 recall@4 | partial 处理结果 | unanswerable 数 | unanswerable 正确拒答率 | system_errors |
| --- | ---: | ---: | ---: | --- | ---: | --- | ---: |
| vector | 8 | 0.750 | 0.750 | 未评测（静态检索无生成） | 8 | 未评测（静态检索无 grade/生成） | 0 |
| bm25 | 8 | 0.875 | 0.875 | 未评测（静态检索无生成） | 8 | 未评测（静态检索无 grade/生成） | 0 |
| hybrid | 8 | 0.875 | 0.875 | 未评测（静态检索无生成） | 8 | 未评测（静态检索无 grade/生成） | 0 |
| hybrid+rerank | 8 | 0.875 | 0.938 | 未评测（静态检索无生成） | 8 | 未评测（静态检索无 grade/生成） | 0 |
- Partial 的“支持证据 Hit@4”只是已覆盖部分 gold 的检索统计，**不是 Hit@k**；它不能替代对 partial 完整回答质量的评估。
- Unanswerable 不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成评测。当前离线基线不伪造生成式拒答结果；系统错误（system_error）单独统计，不混入语义拒答分母或检索分母。

## 4. Dev 集（开发迭代，不用于最终验收）

- 数量：32；可回答标签：{'answerable': 24, 'partial': 4, 'unanswerable': 4}；题型：{'keyword': 8, 'multi_hop': 8, 'paraphrase': 8, 'partial': 4, 'unanswerable': 4}；审核状态：{'machine_reviewed': 32}
- dev 只用于开发迭代，不进入最终验收；未经 owner 人工确认不得进入 frozen。

### 4.1 Answerable 检索题（paraphrase + multi_hop）Hit@k（分母仅 answerable）

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vector | 7/24 (29.2%) | 8/24 (33.3%) | 0.2049 | 0.2372 | 0.375 | 24 / 24 |
| bm25 | 20/24 (83.3%) | 21/24 (87.5%) | 0.6215 | 0.6866 | 0.917 | 24 / 24 |
| hybrid | 10/24 (41.7%) | 12/24 (50.0%) | 0.3056 | 0.3548 | 0.521 | 24 / 24 |
| hybrid+rerank | 22/24 (91.7%) | 22/24 (91.7%) | 0.6667 | 0.7311 | 0.958 | 24 / 24 |

### 4.2 Dev 按题型分层

| 检索组 | query_type | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | keyword | 8 | 2 | 2 | 0.2500 | 0.2500 |
| vector | multi_hop | 8 | 3 | 3 | 0.1667 | 0.2202 |
| vector | paraphrase | 8 | 2 | 3 | 0.1979 | 0.2413 |
| bm25 | keyword | 8 | 8 | 8 | 0.9375 | 0.9539 |
| bm25 | multi_hop | 8 | 5 | 5 | 0.2917 | 0.3780 |
| bm25 | paraphrase | 8 | 7 | 8 | 0.6354 | 0.7279 |
| hybrid | keyword | 8 | 4 | 4 | 0.3542 | 0.3914 |
| hybrid | multi_hop | 8 | 3 | 4 | 0.2188 | 0.2904 |
| hybrid | paraphrase | 8 | 3 | 4 | 0.3438 | 0.3827 |
| hybrid+rerank | keyword | 8 | 8 | 8 | 0.8542 | 0.8914 |
| hybrid+rerank | multi_hop | 8 | 6 | 6 | 0.3333 | 0.4405 |
| hybrid+rerank | paraphrase | 8 | 8 | 8 | 0.8125 | 0.8616 |

### 4.3 Dev 按词面重合桶与实体锚点分层

| 检索组 | 重合桶 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | zero | 3 | 0 | 0 | 0.0000 | 0.0000 |
| vector | low | 10 | 2 | 3 | 0.1583 | 0.1931 |
| vector | medium | 9 | 3 | 3 | 0.2778 | 0.2923 |
| vector | high | 2 | 2 | 2 | 0.4167 | 0.5655 |
| bm25 | zero | 3 | 2 | 2 | 0.2778 | 0.3770 |
| bm25 | low | 10 | 7 | 8 | 0.5750 | 0.6323 |
| bm25 | medium | 9 | 9 | 9 | 0.8148 | 0.8624 |
| bm25 | high | 2 | 2 | 2 | 0.5000 | 0.6309 |
| hybrid | zero | 3 | 0 | 0 | 0.0000 | 0.0000 |
| hybrid | low | 10 | 4 | 5 | 0.3083 | 0.3562 |
| hybrid | medium | 9 | 4 | 5 | 0.3611 | 0.4103 |
| hybrid | high | 2 | 2 | 2 | 0.5000 | 0.6309 |
| hybrid+rerank | zero | 3 | 2 | 2 | 0.3333 | 0.4206 |
| hybrid+rerank | low | 10 | 9 | 9 | 0.7833 | 0.8131 |
| hybrid+rerank | medium | 9 | 9 | 9 | 0.6852 | 0.7659 |
| hybrid+rerank | high | 2 | 2 | 2 | 0.5000 | 0.6309 |

| 检索组 | 实体锚点 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | entity_anchor | 19 | 6 | 7 | 0.2061 | 0.2470 |
| vector | no_entity_anchor | 5 | 1 | 1 | 0.2000 | 0.2000 |
| bm25 | entity_anchor | 19 | 16 | 17 | 0.6360 | 0.7025 |
| bm25 | no_entity_anchor | 5 | 4 | 4 | 0.5667 | 0.6262 |
| hybrid | entity_anchor | 19 | 9 | 11 | 0.3333 | 0.3956 |
| hybrid | no_entity_anchor | 5 | 1 | 1 | 0.2000 | 0.2000 |
| hybrid+rerank | entity_anchor | 19 | 18 | 18 | 0.6842 | 0.7519 |
| hybrid+rerank | no_entity_anchor | 5 | 4 | 4 | 0.6000 | 0.6524 |

### 4.4 Partial / Unanswerable 单列（不进入 Hit@k）

| 检索组 | partial 数 | 支持证据 Hit@4 | 支持证据 recall@4 | unanswerable 数 | 正确拒答率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| vector | 4 | 0.500 | 0.500 | 4 | 未评测（离线检索无 grade/生成） |
| bm25 | 4 | 1.000 | 1.000 | 4 | 未评测（离线检索无 grade/生成） |
| hybrid | 4 | 0.750 | 0.750 | 4 | 未评测（离线检索无 grade/生成） |
| hybrid+rerank | 4 | 0.750 | 0.750 | 4 | 未评测（离线检索无 grade/生成） |
- Partial 的“支持证据 Hit@4”只是已覆盖部分 gold 的检索统计，**不是 Hit@k**；它也不能替代对 partial 完整回答质量的评估。
- Unanswerable 题全部不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成评测。当前离线基线只确认了分母与标签，未伪造拒答结果。

## 5. BM25 关键词偏差审计结论（以数据为准）

- Legacy 60 题词面/实体锚点分布：strong=46，partial=5，none=9；query_token_coverage 均值 0.291。
- Legacy 60 题 Hit@3：vector 38/60，BM25 54/60，hybrid 48/60；BM25 在这份旧题集上占优。
- 旧 `semantic` 子集 Hit@3：vector 10/19，BM25 14/19；旧标签名为 semantic 并不等于低词面重合。
- 无关键实体锚点子集 Hit@3：vector 9/15，BM25 12/15；low 重合桶 Hit@3：vector 15/30，BM25 25/30；zero 重合桶 Hit@3：vector 6/9，BM25 8/9。
- Frozen paraphrase 子集 Hit@3：vector 2/8，BM25 6/8，hybrid 3/8。
- 词面审计事实：旧题集平均仍有明显问题词/实体重合，且 BM25 在旧 semantic 子集同样领先；这支持“仅靠旧题集难以区分语义能力，keyword 锚定可能放大 BM25 优势”的怀疑，但**不能据此断言 BM25 优势完全来自关键词偏差**。
- 需要注意：这里的 0/low 重合是 query 与 gold_span 的重合，不是与整个相关 chunk/来源文件的重合；即使 gold_span 很短不含问题词，目标 chunk 或同篇笔记仍可能包含查询词，BM25 依然有词面信号。这也解释了为何 zero/low 分层下 BM25 仍可能领先。
- 反方向证据/限制：本评测向量后端是确定性特征哈希（词 + 字符二元组），不是真实语义模型；旧 semantic 题也有部分标注意义接近但词面不完全重合的题；Frozen paraphrase 上 BM25 仍领先；但离线向量非语义模型，因此上述分层不能单独证明/否定真实语义检索效果。
- Frozen 32 题已由 owner 整体确认（reviewed_by=Vilin-G，reviewed_at=2026-12-30），其结果见第 3 节；该结果只覆盖离线检索静态规则口径，未运行生成模型。

## 6. 状态与边界

- Frozen 32 条已完成 owner 整体确认并生成正式静态检索基线；该确认不包含 legacy 60 的逐题重审，也不等于逐题逐字段重审。
- Dev 当前 32 条（worker 生成/自动校验，非 owner 人工审核），只用于开发迭代与调参；不得直接拿 frozen 调参。
- Legacy 60 保持 `legacy_unreviewed` 历史基线；若未来冻结需 owner 逐题确认。
- 本阶段未更换 embedding、未调 RRF，也未运行真实生成模型；partial/unanswerable 的生成式拒答/处理结果未评测，不伪造；system_error 单独统计。
- 是否需要真实 provider embedding 重跑与生成式端到端评估，需在具备真实凭据后另行开展。
