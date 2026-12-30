# LLM Compass 阶段二第二部分：Frozen 32 题一次性最终验收

- 验收状态：`completed`；验收次数标记：`acceptance_run_number=1`（frozen 只允许一次最终验收）
- 完成时间（UTC）：`2026-12-30T14:06:37+00:00`；耗时 16.45 秒
- 代码 commit：`3d3f07eb73389ea64db28db1ec4c7a2e2b149d8b`
- 数据版本：`phase2-frozen-v1-dev1`（dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`）
- frozen 子集 sha256：`2aa53d8976cc24cbf635993f4088ff1f4f515e9b0cdb3d4a532e81b1c04efc64`（32 题）
- frozen 审核状态：{'human_reviewed': 32}；answerability：{'answerable': 16, 'partial': 8, 'unanswerable': 8}；query_type：{'multi_hop': 8, 'paraphrase': 8, 'partial': 8, 'unanswerable': 8}
- dev/frozen 隔离检查：isolated=True，shared_gold=0，最大跨 split query 相似度=0.227273

## 1. 验收口径与边界

- 本次是 frozen 32 题的**一次性静态检索最终验收**；方案/参数来自冻结前的 dev 结果（`eval/results/phase2_dev_selection.json`），未用 frozen 调参。
- dev 选出的方案：`无（回退 BM25）`；参数：`None`。
- 只评测检索（Hit@3/4、MRR、nDCG、支持证据 recall、延迟）；**不运行 LLM grade/生成，partial/unanswerable 的生成式拒答/处理结果未评测，不伪造。**
- `hybrid+rerank` 使用本地确定性词面重排示例，不是 Cross-Encoder 语义重排模型。

## 2. 语义模型配置（精确版本）

- 模型：`BAAI/bge-small-zh-v1.5` @ `7999e1d3359715c523056ef9478215996d62a620`
- 来源/许可：https://huggingface.co/BAAI/bge-small-zh-v1.5 / MIT
- 权重：model.safetensors (95827648 bytes, sha256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`)
- 查询/文档指令：`为这个句子生成表示以用于检索相关文章：` / `''`；归一化=True
- 依赖：{'sentence-transformers': '6.3.0', 'torch': '2.16.0', 'transformers': '5.27.1', 'tokenizers': '0.23.3', 'huggingface-hub': '2.8.0', 'safetensors': '0.8.0', 'numpy': '2.6.0', 'scikit-learn': '1.10.0', 'scipy': '1.18.1'}

## 3. Frozen answerable 16 题检索结果（分母仅 answerable，系统错误单独排除）

| 配置 | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | 延迟均值 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `hash_vector` / offline/vector | 5/16 | 7/16 | 0.3125 | 0.3125 | 0.3663 | 1.67 |
| `semantic_vector` / semantic/vector | 8/16 | 9/16 | 0.3542 | 0.3914 | 0.4183 | 13.27 |
| `bm25` / none/bm25 | 10/16 | 11/16 | 0.4792 | 0.5164 | 0.5433 | 0.70 |
| `hash_hybrid_default` / offline/hybrid | 7/16 | 9/16 | 0.3646 | 0.3832 | 0.4370 | 2.68 |
| `hash_hybrid_rerank_default` / offline/hybrid+rerank | 8/16 | 11/16 | 0.3958 | 0.4226 | 0.5034 | 17.31 |
| `semantic_hybrid_default` / semantic/hybrid | 11/16 | 11/16 | 0.5833 | 0.6101 | 0.6101 | 14.07 |
| `semantic_hybrid_rerank_default` / semantic/hybrid+rerank | 9/16 | 11/16 | 0.4167 | 0.4539 | 0.5077 | 34.29 |
| `selected_dev_plan` / none/bm25 | 10/16 | 11/16 | 0.4792 | 0.5164 | 0.5433 | 0.73 |

## 4. Frozen 按题型分层（answerable：paraphrase 8、multi_hop 8）

| 配置 | paraphrase Hit@3 / nDCG@3 | multi_hop Hit@3 / nDCG@3 | partial 支持证据 Hit@4 / recall@4 |
| --- | --- | --- | --- |
| `hash_vector` | 2/8, 0.250 | 3/8, 0.375 | 0.750 / 0.750 |
| `semantic_vector` | 5/8, 0.454 | 3/8, 0.329 | 0.625 / 0.688 |
| `bm25` | 6/8, 0.579 | 4/8, 0.454 | 0.875 / 0.875 |
| `hash_hybrid_default` | 3/8, 0.312 | 4/8, 0.454 | 0.875 / 0.875 |
| `hash_hybrid_rerank_default` | 5/8, 0.470 | 3/8, 0.375 | 0.875 / 0.938 |
| `semantic_hybrid_default` | 6/8, 0.704 | 5/8, 0.516 | 0.750 / 0.812 |
| `semantic_hybrid_rerank_default` | 5/8, 0.470 | 4/8, 0.438 | 0.875 / 0.938 |
| `selected_dev_plan` | 6/8, 0.579 | 4/8, 0.454 | 0.875 / 0.875 |

## 5. Partial / Unanswerable 与系统错误

- Partial 8 题：只报告已覆盖部分的 gold 支持证据检索（Hit@4 / recall@4，**不是 Hit@k**）；未运行生成模型，部分回答质量未评测。
- Unanswerable 8 题：不进入 Hit@k；正确拒答率需要端到端 LLM grade/生成，本次**未评测**，不伪造。
- `hash_vector`：partial 支持 Hit@4=0.750，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `semantic_vector`：partial 支持 Hit@4=0.625，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `bm25`：partial 支持 Hit@4=0.875，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `hash_hybrid_default`：partial 支持 Hit@4=0.875，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `hash_hybrid_rerank_default`：partial 支持 Hit@4=0.875，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `semantic_hybrid_default`：partial 支持 Hit@4=0.750，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `semantic_hybrid_rerank_default`：partial 支持 Hit@4=0.875，unanswerable 生成式拒答=未评测（8 题），system_errors=0
- `selected_dev_plan`：partial 支持 Hit@4=0.875，unanswerable 生成式拒答=未评测（8 题），system_errors=0

## 6. 错例归因（frozen 失败样本）

| 配置 | hit | candidate_recall_shortage | rrf_ranking_degradation | rerank_misranking | ranking_shortfall | data_or_gold_issue | system_error |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `hash_vector` | 7 | 6 | 0 | 0 | 3 | 0 | 0 |
| `semantic_vector` | 9 | 1 | 0 | 0 | 6 | 0 | 0 |
| `bm25` | 11 | 3 | 0 | 0 | 2 | 0 | 0 |
| `hash_hybrid_default` | 9 | 1 | 4 | 0 | 2 | 0 | 0 |
| `hash_hybrid_rerank_default` | 11 | 2 | 0 | 1 | 2 | 0 | 0 |
| `semantic_hybrid_default` | 11 | 1 | 1 | 0 | 3 | 0 | 0 |
| `semantic_hybrid_rerank_default` | 11 | 0 | 0 | 2 | 3 | 0 | 0 |
| `selected_dev_plan` | 11 | 3 | 0 | 0 | 2 | 0 | 0 |

- `hash_vector` 失败明细：
  - c01（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)
  - c02（paraphrase, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 11 超出 top-4
  - c04（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)
  - c05（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)
  - c06（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)
  - c07（paraphrase, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 5 超出 top-4
  - c12（multi_hop, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 13 超出 top-4；证据 1 在 vector 候选池 top-20 内但排名 19 超出 top-4
  - c14（multi_hop, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)；证据 1 在 vector 候选池 top-20 内但排名 11 超出 top-4
  - c15（multi_hop, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)；证据 1 不在 vector 候选池 top-20 (rank=None)

- `semantic_vector` 失败明细：
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 17 超出 top-4
  - c06（paraphrase, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 7 超出 top-4
  - c09（multi_hop, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 11 超出 top-4
  - c10（multi_hop, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 7 超出 top-4；证据 1 在 vector 候选池 top-20 内但排名 7 超出 top-4
  - c12（multi_hop, rank=None, candidate_recall_shortage）：证据 0 不在 vector 候选池 top-20 (rank=None)
  - c14（multi_hop, rank=None, ranking_shortfall）：证据 0 在 vector 候选池 top-20 内但排名 7 超出 top-4
  - c15（multi_hop, rank=None, ranking_shortfall）：证据 1 在 vector 候选池 top-20 内但排名 12 超出 top-4

- `bm25` 失败明细：
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在 bm25 候选池 top-20 内但排名 11 超出 top-4
  - c06（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 bm25 候选池 top-20 (rank=None)
  - c10（multi_hop, rank=None, ranking_shortfall）：证据 0 在 bm25 候选池 top-20 内但排名 6 超出 top-4；证据 1 在 bm25 候选池 top-20 内但排名 6 超出 top-4
  - c12（multi_hop, rank=None, candidate_recall_shortage）：证据 0 不在 bm25 候选池 top-20 (rank=None)；证据 1 在 bm25 候选池 top-20 内但排名 8 超出 top-4
  - c15（multi_hop, rank=None, candidate_recall_shortage）：证据 1 不在 bm25 候选池 top-20 (rank=None)

- `hash_hybrid_default` 失败明细：
  - c01（paraphrase, rank=None, rrf_ranking_degradation）：证据 0 在单路 top-4 (vector=None, bm25=1)，但融合后名次为 None
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在候选池内 (vector=None, bm25=11) 但各路均未进 top-4，融合后名次 None
  - c05（paraphrase, rank=None, rrf_ranking_degradation）：证据 0 在单路 top-4 (vector=None, bm25=1)，但融合后名次为 None
  - c06（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 vector(top-20) 也不在 BM25(top-20) 候选池中
  - c12（multi_hop, rank=None, ranking_shortfall）：证据 0 在候选池内 (vector=13, bm25=None) 但各路均未进 top-4，融合后名次 None；证据 1 在候选池内 (vector=19, bm25=8) 但各路均未进 top-4，融合后名次 None
  - c14（multi_hop, rank=None, rrf_ranking_degradation）：证据 0 在单路 top-4 (vector=None, bm25=3)，但融合后名次为 None
  - c15（multi_hop, rank=None, rrf_ranking_degradation）：证据 0 在单路 top-4 (vector=None, bm25=2)，但融合后名次为 None；证据 1 不在 vector(top-20) 也不在 BM25(top-20) 候选池中

- `hash_hybrid_rerank_default` 失败明细：
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在候选池内但融合与重排后名次仍为 None
  - c06（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 vector/BM25 候选池 top-20 中
  - c07（paraphrase, rank=None, rerank_misranking）：证据 0 重排前第 4 名进入 top-4，重排后变为 None
  - c12（multi_hop, rank=None, ranking_shortfall）：证据 0 在候选池内但融合与重排后名次仍为 None；证据 1 在候选池内但融合与重排后名次仍为 None
  - c15（multi_hop, rank=None, candidate_recall_shortage）：证据 1 不在 vector/BM25 候选池 top-20 中

- `semantic_hybrid_default` 失败明细：
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在候选池内 (vector=17, bm25=11) 但各路均未进 top-4，融合后名次 None
  - c06（paraphrase, rank=None, ranking_shortfall）：证据 0 在候选池内 (vector=7, bm25=None) 但各路均未进 top-4，融合后名次 None
  - c09（multi_hop, rank=None, rrf_ranking_degradation）：证据 0 在单路 top-4 (vector=11, bm25=1)，但融合后名次为 None
  - c12（multi_hop, rank=None, candidate_recall_shortage）：证据 0 不在 vector(top-20) 也不在 BM25(top-20) 候选池中
  - c15（multi_hop, rank=None, ranking_shortfall）：证据 1 在候选池内 (vector=12, bm25=None) 但各路均未进 top-4，融合后名次 None

- `semantic_hybrid_rerank_default` 失败明细：
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在候选池内但融合与重排后名次仍为 None
  - c06（paraphrase, rank=None, ranking_shortfall）：证据 0 在候选池内但融合与重排后名次仍为 None
  - c07（paraphrase, rank=None, rerank_misranking）：证据 0 重排前第 2 名进入 top-4，重排后变为 None
  - c12（multi_hop, rank=None, rerank_misranking）：证据 0 不在 vector/BM25 候选池 top-20 中；证据 1 重排前第 4 名进入 top-4，重排后变为 None
  - c15（multi_hop, rank=None, ranking_shortfall）：证据 1 在候选池内但融合与重排后名次仍为 None

- `selected_dev_plan` 失败明细：
  - c04（paraphrase, rank=None, ranking_shortfall）：证据 0 在 bm25 候选池 top-20 内但排名 11 超出 top-4
  - c06（paraphrase, rank=None, candidate_recall_shortage）：证据 0 不在 bm25 候选池 top-20 (rank=None)
  - c10（multi_hop, rank=None, ranking_shortfall）：证据 0 在 bm25 候选池 top-20 内但排名 6 超出 top-4；证据 1 在 bm25 候选池 top-20 内但排名 6 超出 top-4
  - c12（multi_hop, rank=None, candidate_recall_shortage）：证据 0 不在 bm25 候选池 top-20 (rank=None)；证据 1 在 bm25 候选池 top-20 内但排名 8 超出 top-4
  - c15（multi_hop, rank=None, candidate_recall_shortage）：证据 1 不在 bm25 候选池 top-20 (rank=None)

## 7. 逐题证据（compact；完整候选来源/融合前后位置/延迟见 JSON）

- 机器可读逐题证据：`eval/results/phase2_frozen_acceptance.json` 的 `results.<config>.per_question[*].candidate_pools` 与 `attribution`；
- 下列为各配置的 complete rank（`–` = 未在 top-4 完整命中）；`partial` 题 rank 为支持证据 complete rank，unanswerable 无 gold。

| id | type | answerability | `hash_vector` | `semantic_vector` | `bm25` | `hash_hybrid_default` | `hash_hybrid_rerank_default` | `semantic_hybrid_default` | `semantic_hybrid_rerank_default` | `selected_dev_plan` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| c01 | paraphrase | answerable | – | 1 | 1 | – | 1 | 1 | 1 | 1 |
| c02 | paraphrase | answerable | – | 3 | 1 | 3 | 2 | 1 | 2 | 1 |
| c03 | paraphrase | answerable | 1 | 3 | 2 | 1 | 2 | 1 | 2 | 2 |
| c04 | paraphrase | answerable | – | – | – | – | – | – | – | – |
| c05 | paraphrase | answerable | – | 2 | 1 | – | 1 | 1 | 1 | 1 |
| c06 | paraphrase | answerable | – | – | – | – | – | – | – | – |
| c07 | paraphrase | answerable | – | 4 | 3 | 4 | – | 2 | – | 3 |
| c08 | paraphrase | answerable | 1 | 1 | 3 | 1 | 3 | 1 | 3 | 3 |
| c09 | multi_hop | answerable | 4 | – | 2 | 2 | 4 | – | 4 | 2 |
| c10 | multi_hop | answerable | 4 | – | – | 4 | 4 | 2 | 4 | – |
| c11 | multi_hop | answerable | 1 | 2 | 1 | 1 | 1 | 1 | 1 | 1 |
| c12 | multi_hop | answerable | – | – | – | – | – | – | – | – |
| c13 | multi_hop | answerable | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| c14 | multi_hop | answerable | – | – | 4 | – | 4 | 3 | 3 | 4 |
| c15 | multi_hop | answerable | – | – | – | – | – | – | – | – |
| c16 | multi_hop | answerable | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| c17 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c18 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c19 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c20 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c21 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c22 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c23 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c24 | unanswerable | unanswerable | – | – | – | – | – | – | – | – |
| c25 | partial | partial | – | – | 1 | 4 | 1 | – | 1 | 1 |
| c26 | partial | partial | 2 | – | 1 | 1 | 3 | 2 | 3 | 1 |
| c27 | partial | partial | 3 | 3 | 3 | 4 | 2 | 2 | 2 | 3 |
| c28 | partial | partial | – | – | – | – | – | – | – | – |
| c29 | partial | partial | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| c30 | partial | partial | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| c31 | partial | partial | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| c32 | partial | partial | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |

## 8. 结论（如实报告，包括负结果）

- Dev 选定方案在 frozen answerable（n=16）上：Hit@3 10/16、Hit@4 11/16、nDCG@3 0.5164、MRR@3 0.4792；BM25：Hit@3 10/16、Hit@4 11/16、nDCG@3 0.5164、MRR@3 0.4792。
- 全部语义配置在 frozen 上 answerable nDCG@3 最佳：`semantic_hybrid_default` (0.6101, Hit@3 11/16)；BM25 为 nDCG@3 0.5164、Hit@3 10/16；该比较仅用于如实报告验收结果，**不得据此回到 dev/frozen 调参**。
- 结论：dev 选定方案是否优于 BM25：**否**；无论结果好坏均已如实记录，后续若需调整必须递增 dataset_version 并另建 dev。

- 说明：本报告只记录一次 frozen 最终验收；未根据 frozen 结果修改题目、gold、模型或参数。
- 生成式拒答/部分回答质量：**未评测**（未运行真实生成模型）。

