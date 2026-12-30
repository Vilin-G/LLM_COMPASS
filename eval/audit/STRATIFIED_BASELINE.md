# LLM Compass 阶段二分层检索基线

- 数据版本：`phase2-governance-v1`（dataset_sha256 `958689276704afcf166e6c0ca5960cbb13c3e92964b9850b785876e4850dfdf0`）
- 嵌入后端：`offline` / `hash-embed-v1`（维度 256）
- 后端说明：确定性特征哈希嵌入（词 + 字符二元组），不是语义模型；不能代表真实 provider 语义效果
- 固定参数：chunk_size=500, chunk_overlap=60, candidate_k=20, rrf_k=60, cutoff=4；未调 RRF、未换 Embedding
- 历史 60 题文件：`eval/questions.json`；治理 legacy 投影与历史题集一致：是
- 与归档离线结果指标一致：是

## 1. 分母与口径

- **Hit@k / MRR / nDCG 只统计 `answerability=answerable` 且检索未发生系统故障的题；**
  `partial` 与 `unanswerable` 不进入 Hit@k 分母。
- 多跳题要求所有 gold 证据均出现在 top-k；complete rank 取各证据首次命中名次的最大值，同时单独报告 evidence recall@k。
- 语义拒答（证据不足/无检索结果/空库）与系统故障（索引/模型/嵌入/配置错误等）分开统计；系统故障不进入检索分母，也不进入语义拒答分母。
- 本脚本只跑检索，不运行 LLM grade/生成；因此不声明 unanswerable 的“正确拒答率”，outcome 指标函数已在 `llm_compass/evaluation.py` 实现并由测试覆盖。
- `frozen` 当前 0 条，无 frozen 指标；新候选为 `dev` + `review_pending`，未经 owner 人工确认，不纳入最终冻结验收。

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

## 3. Dev 新候选（review_pending，未冻结，非最终验收）

- 数量：32；可回答标签：{'answerable': 16, 'partial': 8, 'unanswerable': 8}；题型：{'multi_hop': 8, 'paraphrase': 8, 'partial': 8, 'unanswerable': 8}；审核状态：{'review_pending': 32}
- 这些数字只用于阶段二开发审计；所有候选未经 owner 人工复核，**不得当作最终冻结指标或对外宣称完成验收**。

### 3.1 Answerable 检索题（paraphrase + multi_hop）Hit@k（分母仅 answerable）

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | evidence recall@4 | answerable / 检索分母 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vector | 5/16 (31.2%) | 7/16 (43.8%) | 0.3438 | 0.3663 | 0.438 | 16 / 16 |
| bm25 | 10/16 (62.5%) | 11/16 (68.8%) | 0.4948 | 0.5433 | 0.719 | 16 / 16 |
| hybrid | 7/16 (43.8%) | 9/16 (56.2%) | 0.3958 | 0.4370 | 0.594 | 16 / 16 |
| hybrid+rerank | 8/16 (50.0%) | 11/16 (68.8%) | 0.4427 | 0.5034 | 0.719 | 16 / 16 |

### 3.2 Dev 按题型分层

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

### 3.3 Dev 按词面重合桶与实体锚点分层

| 检索组 | 重合桶 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | zero | 2 | 1 | 1 | 0.5000 | 0.5000 |
| vector | low | 12 | 2 | 4 | 0.2083 | 0.2384 |
| vector | medium | 2 | 2 | 2 | 1.0000 | 1.0000 |
| bm25 | zero | 2 | 2 | 2 | 0.7500 | 0.8155 |
| bm25 | low | 12 | 6 | 7 | 0.3681 | 0.4218 |
| bm25 | medium | 2 | 2 | 2 | 1.0000 | 1.0000 |
| hybrid | zero | 2 | 1 | 1 | 0.5000 | 0.5000 |
| hybrid | low | 12 | 4 | 6 | 0.2778 | 0.3327 |
| hybrid | medium | 2 | 2 | 2 | 1.0000 | 1.0000 |
| hybrid+rerank | zero | 2 | 2 | 2 | 0.7500 | 0.8155 |
| hybrid+rerank | low | 12 | 4 | 7 | 0.2986 | 0.3686 |
| hybrid+rerank | medium | 2 | 2 | 2 | 1.0000 | 1.0000 |

| 检索组 | 实体锚点 | n | Hit@3 | Hit@4 | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| vector | entity_anchor | 11 | 4 | 6 | 0.4091 | 0.4419 |
| vector | no_entity_anchor | 5 | 1 | 1 | 0.2000 | 0.2000 |
| bm25 | entity_anchor | 11 | 8 | 8 | 0.5606 | 0.6028 |
| bm25 | no_entity_anchor | 5 | 2 | 3 | 0.3500 | 0.4123 |
| hybrid | entity_anchor | 11 | 6 | 8 | 0.4848 | 0.5448 |
| hybrid | no_entity_anchor | 5 | 1 | 1 | 0.2000 | 0.2000 |
| hybrid+rerank | entity_anchor | 11 | 6 | 8 | 0.4848 | 0.5448 |
| hybrid+rerank | no_entity_anchor | 5 | 2 | 3 | 0.3500 | 0.4123 |

### 3.4 Partial / Unanswerable 单列（不进入 Hit@k）

| 检索组 | partial 数 | 支持证据 Hit@4 | 支持证据 recall@4 | unanswerable 数 | 正确拒答率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| vector | 8 | 0.750 | 0.750 | 8 | 未评测（离线检索无 grade/生成） |
| bm25 | 8 | 0.875 | 0.875 | 8 | 未评测（离线检索无 grade/生成） |
| hybrid | 8 | 0.875 | 0.875 | 8 | 未评测（离线检索无 grade/生成） |
| hybrid+rerank | 8 | 0.875 | 0.938 | 8 | 未评测（离线检索无 grade/生成） |
- Partial 的“支持证据 Hit@4”只是已覆盖部分 gold 的检索统计，**不是 Hit@k**；它也不能替代对 partial 完整回答质量的评估。
- Unanswerable 题全部不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成评测。当前离线基线只确认了分母与标签，未伪造拒答结果。

## 4. BM25 关键词偏差审计结论（以数据为准）

- Legacy 60 题词面/实体锚点分布：strong=46，partial=5，none=9；query_token_coverage 均值 0.291。
- Legacy 60 题 Hit@3：vector 38/60，BM25 54/60，hybrid 48/60；BM25 在这份旧题集上占优。
- 旧 `semantic` 子集 Hit@3：vector 10/19，BM25 14/19；旧标签名为 semantic 并不等于低词面重合。
- 无关键实体锚点子集 Hit@3：vector 9/15，BM25 12/15；low 重合桶 Hit@3：vector 15/30，BM25 25/30；zero 重合桶 Hit@3：vector 6/9，BM25 8/9。
- Dev 低词面重合 paraphrase 子集（pending review）Hit@3：vector 2/8，BM25 6/8，hybrid 3/8。
- 词面审计事实：旧题集平均仍有明显问题词/实体重合，且 BM25 在旧 semantic 子集同样领先；这支持“仅靠旧题集难以区分语义能力，keyword 锚定可能放大 BM25 优势”的怀疑，但**不能据此断言 BM25 优势完全来自关键词偏差**。
- 需要注意：这里的 0/low 重合是 query 与 gold_span 的重合，不是与整个相关 chunk/来源文件的重合；即使 gold_span 很短不含问题词，目标 chunk 或同篇笔记仍可能包含查询词，BM25 依然有词面信号。这也解释了为何 zero/low 分层下 BM25 仍可能领先。
- 反方向证据/限制：本评测向量后端是确定性特征哈希（词 + 字符二元组），不是真实语义模型；旧 semantic 题也有部分标注意义接近但词面不完全重合的题；Dev 低重合 paraphrase 上 BM25 仍领先（且新题未经人工复核）；上述分层仍需 owner 人工复核。
- Dev 新候选（pending review）在低词面重合 paraphrase 与多跳题上的结果见第 3 节；由于未冻结且后端非真语义模型，不用于最终验收，也不能单独证明/否定真实语义检索效果。

## 5. 待 owner 决定

- 新候选 32 条仍未人工复核（`review_pending`），需逐条确认 query_type、answerability、gold 与不可回答/部分可回答依据后，才能决定哪些进入 frozen。
- Legacy 60 题是否保持仅作历史基线、还是人工重审后冻结；若冻结需要逐题人工确认。
- 是否需要真实 provider embedding 重跑与更严格的分层验收；本阶段未更换 embedding，未调 RRF。
