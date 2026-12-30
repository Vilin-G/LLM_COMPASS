# LLM Compass 阶段二第二部分：独立 Dev、真实语义 Embedding、错例归因与融合参数实验

本阶段在**不修改 frozen 32 题**、不使用 frozen 调参的前提下：
1. 建立 32 题独立 dev 开发集（worker 生成 + 自动校验，`review_status=machine_reviewed`，**非 owner 人工审核**）；
2. 接入本地 CPU 真实语义嵌入 `BAAI/bge-small-zh-v1.5`（固定 Hugging Face revision、查询/文档指令、归一化与依赖版本）；
3. 只在 dev 上比较 hash vector、真实语义 vector、BM25、hybrid、hybrid+rerank，并逐题记录候选来源/排名/融合前后位置/延迟；
4. 对失败样本归因（候选召回不足、RRF 排名退化、rerank 误排、数据/gold 问题、池内排名靠后）；
5. 按预先登记的有限搜索空间与选择规则做融合参数实验，保留全部结果；
6. 方案/代码冻结后，对 frozen 32 题做**一次**最终验收；不根据 frozen 结果回调参数。

## 1. 文件地图

| 文件 | 说明 |
| --- | --- |
| `eval/questions_governed.json` | v3 治理题集：legacy 60 + frozen 32（`c01`–`c32`，owner 整体确认）+ dev 32（`d01`–`d32`，`machine_reviewed`）；`dataset_version=phase2-frozen-v1-dev1` |
| `llm_compass/eval_schema.py` | schema 扩展 `machine_reviewed`/`dev_unreviewed`；`validate_dev_frozen_isolation` 检查 dev/frozen 不串集 |
| `llm_compass/semantic.py` | 本地真实语义嵌入后端：固定模型/revision/指令/归一化/超时/错误码，不静默回退 hash |
| `requirements-semantic.txt` | 语义后端固定依赖（sentence-transformers/torch/transformers/tokenizers 等）；模型权重不入库 |
| `eval/download_semantic_model.py` | 显式下载/校验固定 revision 模型到用户缓存；校验权重大小与 sha256 |
| `eval/retrieval_harness.py` | 逐题检索实验 harness：候选来源/排名/融合/重排位置/延迟/归因输入 |
| `llm_compass/experiments.py` | @3/@4 指标、归因、融合配置选择规则、模式改善/受损对比纯函数 |
| `eval/experiments/fusion_search_space.json` | **运行前登记**的有限搜索空间、关键词硬约束与选择规则 |
| `eval/run_phase2_experiments.py` | 只允许 `dev` 的实验入口；输出 dev 结果/选择结果/report |
| `eval/run_frozen_acceptance.py` | frozen 一次性最终验收入口（同 dataset 完成即拒绝重跑） |
| `eval/experiments/DEV_REPORT.md` | dev 实验报告（所有基线、14 个融合配置、归因、结论、复现命令） |
| `eval/results/phase2_dev_results.json` | dev 机器可读结果（含逐题指标、gold 排名、归因、延迟；基线含完整候选池） |
| `eval/results/phase2_dev_selection.json` | dev 方案选择结果（预登记规则应用记录） |
| `eval/results/phase2_frozen_acceptance.json` | frozen 一次性验收机器可读记录（含逐题证据） |
| `eval/FROZEN_ACCEPTANCE.md` | frozen 一次性验收报告 |
| `tests/test_semantic.py` | 语义模型配置指纹、依赖缺失/下载失败/加载失败/维度不兼容/推理超时、不静默回退测试 |
| `tests/test_phase2_retrieval.py` | dev/frozen 隔离、归因、融合选择规则、harness 证据、frozen 一次性 guard 测试 |

## 2. Dev 开发集（32 题，`machine_reviewed`）

- 规模：32 题：keyword 8 / paraphrase 8 / multi_hop 8 / partial 4 / unanswerable 4；
  answerability：answerable 24 / partial 4 / unanswerable 4。
- 生成方式：worker 基于 `notes/` 原文构造，全部经过自动 schema/gold 原文唯一/chunk 可命中性/split 隔离校验；
  `review_status=machine_reviewed`、`review_scope=dev_worker_generated`，**没有** `reviewed_by`、**不冒充** owner `human_reviewed`，
  也不能通过 `can_enter_frozen`。
- 隔离检查（`validate_dev_frozen_isolation` 与 `eval/audit/per_question.json`，均通过）：
  - dev 与 frozen 无相同 id、无完全相同 query、无相同 gold (file, span)；
  - dev 与 frozen query 字符二元组 Jaccard 最大值 `0.227273`（阈值 `0.8`），无近重复；
  - dev 中不存在 `human_reviewed` 条目；每条 dev 均不可进入 frozen；
  - 未复制 frozen/legacy 的 query/gold，也未从 frozen 错例反向构造近似题。
- **frozen 只能最终验收一次**：`fusion_search_space.json` 声明 `scope=dev_only`；
  `eval/run_phase2_experiments.py --split frozen` 直接拒绝；`eval/run_frozen_acceptance.py` 的完整记录写入后，
  同 dataset 再次运行会被一次性 guard 拒绝（`FrozenAcceptanceAlreadyCompleted`，退出码 3），
  且记录保留 `acceptance_run_number=1` 与 `frozen_only_once=true`。若确需新版本，必须递增 `dataset_version` 并重新走 dev 流程。

## 3. 真实语义 Embedding

- 模型：`BAAI/bge-small-zh-v1.5`（中文，MIT 许可）
- 精确 revision：`7999e1d3359715c523056ef9478215996d62a620`
- 来源：<https://huggingface.co/BAAI/bge-small-zh-v1.5>
- 权重：`model.safetensors`，95,827,648 bytes，sha256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`；
  HF 快照还包含同权重 `pytorch_model.bin` 等文件（快照合计约 183 MB），权重只缓存在用户目录，不入工作树。
- 配置：`query_instruction="为这个句子生成表示以用于检索相关文章："`、`document_instruction=""`、
  `normalize_embeddings=True`、`pooling=cls`、`embedding_dim=512`、`max_sequence_length=512`、`device=cpu`。
- 依赖（固定）：`sentence-transformers==6.3.0`、`torch==2.16.0`、`transformers==5.27.1`、`tokenizers==0.23.3`、
  `safetensors==0.8.0`、`huggingface-hub==2.8.0`、`numpy==2.6.0`、`scikit-learn==1.10.0`、`scipy==1.18.1`。
- 资源成本（本机 CPU 实测）：权重文件 95.8 MB；模型加载+索引构建约 12.5 秒；
  dev 单题检索延迟均值：语义 vector 约 13 ms、语义 hybrid 约 14 ms、语义 hybrid+rerank 约 32 ms
  （不含每轮模型加载/建索引与 warmup；不同机器会波动）。
- 配置指纹：`Settings.index_config()` / `config_fingerprint()` 纳入 `embedding_backend`、模型 ID、固定 revision、
  查询/文档指令、归一化、embedding 维度与语义依赖版本；Chroma 元数据额外记录这些字段，revision/指令/归一化变化会触发
  `INDEX_INCOMPATIBLE`（列出 `changed_fields`）而不是静默复用旧索引。
- 异常边界（均抛 `CompassError`，**绝不静默回退 hash**）：
  `SEMANTIC_DEPENDENCY_MISSING`、`SEMANTIC_MODEL_DOWNLOAD_FAILED`、`SEMANTIC_MODEL_LOAD_FAILED`、
  `SEMANTIC_MODEL_INCOMPATIBLE`、`SEMANTIC_INFERENCE_TIMEOUT`、`SEMANTIC_INFERENCE_FAILED`。

## 4. Dev 基线结果（answerable n=24，主指标 nDCG@3/Hit@3）

完整逐题证据（候选来源、向量/BM25 排名、融合前后位置、rerank 前后位置、归因、延迟）见
`eval/results/phase2_dev_results.json`；汇总见 `eval/experiments/DEV_REPORT.md`。

| 配置 | 后端/模式 | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | 延迟均值 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| hash_vector | offline / hash-embed-v1 vector | 7/24 | 8/24 | 0.1944 | 0.2192 | ~1.5 |
| semantic_vector | semantic / bge-small-zh-v1.5 vector | 12/24 | 13/24 | 0.3333 | 0.3770 | ~13 |
| bm25 | BM25（jieba） | 20/24 | 21/24 | 0.6111 | 0.6686 | ~0.7 |
| hash_hybrid_default | hash + BM25 + RRF(60) | 10/24 | 12/24 | 0.2847 | 0.3189 | ~2.6 |
| hash_hybrid_rerank_default | hash hybrid + lexical rerank | 22/24 | 22/24 | 0.6667 | 0.7311 | ~16.6 |
| semantic_hybrid_default | 语义 + BM25 + RRF(60) | 20/24 | 20/24 | 0.5278 | 0.6061 | ~13.8 |
| semantic_hybrid_rerank_default | 语义 hybrid + lexical rerank | 22/24 | 22/24 | 0.6736 | 0.7366 | ~32.5 |

分层（Hit@3 / nDCG@3）：

| 题型 | BM25 | 语义 vector | 语义 hybrid(默认) | 语义 hybrid+rerank(默认) |
| --- | --- | --- | --- | --- |
| keyword (8) | 8/8, 0.954 | 4/8, 0.408 | 8/8, 0.766 | 8/8, 0.891 |
| paraphrase (8) | 7/8, 0.674 | 7/8, 0.644 | 8/8, 0.769 | 8/8, 0.862 |
| multi_hop (8) | 5/8, 0.378 | 1/8, 0.079 | 4/8, 0.283 | 6/8, 0.457 |

- **BM25 优势在真实语义模型下是否仍存在（仅 dev）**：
  - keyword：BM25 Hit@3 仍为 8/8；语义 hybrid 能追平 Hit@3 但 nDCG@3（0.766/0.891）低于 BM25（0.954），语义 vector 明显落后（4/8）；
  - paraphrase：BM25 优势不再存在，语义 hybrid/rerank 达到 8/8 且 nDCG@3 更高（0.769/0.862 vs 0.674）；
  - multi_hop：BM25 仍高于语义 vector 与语义 hybrid 默认，但语义 hybrid+rerank 超过 BM25（6/8, nDCG@3 0.457 vs 5/8, 0.378）。
- Partial 4 题支持证据 Hit@4/recall@4：BM25 1.000/1.000；语义 vector/hybrid/rerank 0.750/0.750（partial 不进入 Hit@k）；
  unanswerable 4 题不进入 Hit@k，生成式拒答**未评测**。

## 5. 错例归因

逐题归因字段在 `phase2_dev_results.json` 的 `results.<config>.per_question[*].attribution` / `attribution` 汇总：

- `candidate_recall_shortage`：gold 不在对应单路/融合候选池 top-k；
- `rrf_ranking_degradation`：gold 在单路 top-4（或在候选池），但 RRF 融合后掉出 top-4；
- `rerank_misranking`：重排前进入 top-4，重排后掉出；
- `data_or_gold_issue`：逐题数据/gold 自动检查；dev 题集 schema/gold/chunk 校验通过，**本轮 0 条**；
- `ranking_shortfall`：gold 在候选池内但排名靠后（既非召回不足也非上述融合/重排退化）；
- `not_applicable`：partial/unanswerable 不进入 answerable Hit@k 归因；
- `system_error`：检索系统故障单独记录。

关键观察（dev）：
- 语义 vector 的 11 个 answerable 失败中，只有 d24 属于候选召回不足，其余 10 个属于池内排名靠后（`ranking_shortfall`）；
- 语义 hybrid 相对语义 vector 改善 d01/d05/d06/d08/d09/d19/d23（Hit@4 +7，无损），说明融合把语义召回池里的正确块拉回 top-4；
- 语义 hybrid 相对 BM25 在 answerable 上只损害 d20（multi_hop），净 -1；
- 语义 hybrid+rerank 相对语义 hybrid 改善 d20/d22，没有 answerable 受损；
- hash hybrid 相对 hash vector 也改善但整体弱于语义/BM25 组合；hash hybrid+rerank 因词面重排在本组 dev 上达到 22/24，说明词面重排对含精确词的题有效，但这不是 Cross-Encoder 语义重排。
- 具体失败题号、候选排名、融合前后位置、归因理由均在 JSON 中逐题保存。

## 6. 融合参数实验（只看 dev）

- 预登记文件：`eval/experiments/fusion_search_space.json`（`registered_before_results=true`，`scope=dev_only`）。
- 有限搜索空间（语义后端）：
  - hybrid RRF：`candidate_k ∈ {10, 20, 30}` × `rrf_k ∈ {10, 60}` = 6 配置；
  - hybrid+rerank：`candidate_k ∈ {20, 30}` × `rrf_k ∈ {10, 60}` × `rerank_input_k ∈ {10, 20}` = 8 配置；
  - 合计 14 个配置，**全部结果保留**在 `phase2_dev_results.json` 的 `fusion_search.configs`（逐题指标/gold 名次/归因/延迟）。
- 关键词硬约束：`keyword Hit@3 >= BM25 keyword Hit@3` 且 `keyword nDCG@3 >= BM25 keyword nDCG@3 - 0.02`。
- 选择规则：满足硬约束的配置中按 answerable nDCG@3 → Hit@3 → MRR@3 → 更低延迟 → config_id 升序选择；
  若无满足约束者，`selected=null`，**保留 BM25 并如实报告负结果**；
  若选中配置未优于 BM25，也建议保留 BM25，不强行上线复杂方案。
- Dev 结果：**14 个配置全部满足 keyword Hit@3=8/8，但 keyword nDCG@3 最高 0.8914 < 下限 0.9339（BM25 0.9539 - 0.02）**，
  因此按预登记规则 `selected=null`；`recommendation=keep_bm25_no_config_satisfied_keyword_constraint`。
  直接观察：语义 hybrid+rerank 的 answerable nDCG@3 0.7366 高于 BM25 0.6686，但关键词排序质量下降触发了硬约束；
  我们**没有在看过 dev 结果后修改搜索空间/约束**（如需尝试更合理的约束，应重新登记新的 dev 实验版本）。
- 该负结果保留在真实机器可读结果中，未强制选择语义/混合方案。

## 7. 复现命令

```bash
# 1) 核心依赖 + 测试依赖（CI 只需这些；语义相关单测会 mock/在缺依赖时跳过真实模型）
pip install -r requirements-dev.txt

# 2) 语义后端依赖（固定版本；会安装较大 torch 等，仅跑真实语义实验/生产 semantic 后端时需要）
pip install -r requirements-dev.txt -r requirements-semantic.txt

# 3) 下载/校验固定 revision 模型到用户缓存（工作树外；失败报错，不回退 hash）
python eval/download_semantic_model.py

# 4) 只跑 dev（脚本拒绝 frozen）：基线 + 14 配置有限搜索 + 归因/选择/报告
python eval/run_phase2_experiments.py --semantic-local-files-only

# 5) 仅当 dev 方案/代码冻结后，运行一次 frozen 最终验收（重复运行会被 guard 拒绝）
python eval/run_frozen_acceptance.py --semantic-local-files-only
```

Windows PowerShell 将 `python` 替换为 `.\.venv\Scripts\python.exe`。
CI 不下载语义模型，只运行 mock/错误路径测试；真实模型测试可通过
`COMPASS_RUN_REAL_SEMANTIC_TESTS=1 pytest -q tests/test_semantic.py::test_real_semantic_model_if_cached_and_enabled` 显式运行。

## 8. Frozen 一次性最终验收

- 方案/代码冻结后运行 `eval/run_frozen_acceptance.py --semantic-local-files-only` 一次；
  结果记录在 `eval/results/phase2_frozen_acceptance.json` 与 `eval/FROZEN_ACCEPTANCE.md`。
- 只跑 `split=frozen` 32 题；同时对照 hash/semantic 四路基线与 dev 选定方案（本轮 dev 规则选出 `selected=null`，
  故 `selected_dev_plan` 按预登记 fallback 为 BM25；并保留全部语义/混合基线配置以便如实对照）。
- 未运行真实生成模型：partial 8 题只报告支持证据 Hit@4/recall@4，unanswerable 8 题正确拒答率
  明确标注**未评测**，不伪造；system_errors 单独统计。
- 若 frozen 结果不理想：不根据 frozen 调参；后续如需迭代必须以新 dataset_version 重新走 dev 流程。

### 8.1 本次一次性验收结果（`acceptance_run_number=1`，`status=completed`）

- 记录代码 commit：`3d3f07eb73389ea64db28db1ec4c7a2e2b149d8b`；数据版本 `phase2-frozen-v1-dev1`；
  dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`；
  frozen 子集 sha256 `2aa53d8976cc24cbf635993f4088ff1f4f515e9b0cdb3d4a532e81b1c04efc64`。
- frozen answerable n=16（paraphrase 8 + multi_hop 8；partial 8 / unanswerable 8 不进入 Hit@k）：

| 配置 | Hit@3 | Hit@4 | MRR@3 | nDCG@3 |
| --- | ---: | ---: | ---: | ---: |
| hash_vector | 5/16 | 7/16 | 0.3125 | 0.3125 |
| semantic_vector | 8/16 | 9/16 | 0.3542 | 0.3914 |
| bm25 | 10/16 | 11/16 | 0.4792 | 0.5164 |
| hash_hybrid_default | 7/16 | 9/16 | 0.3646 | 0.3832 |
| hash_hybrid_rerank_default | 8/16 | 11/16 | 0.3958 | 0.4226 |
| semantic_hybrid_default | 11/16 | 11/16 | 0.5833 | 0.6101 |
| semantic_hybrid_rerank_default | 9/16 | 11/16 | 0.4167 | 0.4539 |
| selected_dev_plan（规则 fallback = bm25） | 10/16 | 11/16 | 0.4792 | 0.5164 |

- Frozen partial 支持证据：BM25 0.875/0.875；semantic_hybrid_default 0.750/0.812；
  semantic_hybrid_rerank_default 0.875/0.938（支持证据 Hit@4/recall@4，不是 Hit@k）；unanswerable 正确拒答率：**未评测**。
- Frozen 错例归因（answerable 失败）：semantic_hybrid_default 的 5 个失败为 c04/c06/c15 排名靠后、
  c09 RRF 排名退化（BM25 单路 top-1，融合后掉出）、c12 候选召回不足；semantic_hybrid_rerank_default 增加
  c07/c12 的 `rerank_misranking`（重排前分别第 2/第 4，重排后掉出）；data_or_gold_issue=0、system_error=0。
- **对“最佳方案是否优于 BM25”的如实回答**：
  - 按预登记 dev 规则，没有任何配置同时通过关键词硬约束，`selected=null`，规则要求保留 BM25，不强行上线语义/混合复杂方案；
  - frozen 一次性对照观察到：`semantic_hybrid_default` 在 answerable 上 Hit@3 11/16、nDCG@3 0.6101 高于
    BM25 的 10/16、0.5164；但 dev 上 answerable nDCG@3 更高的 `semantic_hybrid_rerank_default` 在 frozen 上反而降至
    9/16、0.4539（低于 BM25），且出现 rerank 误排；hit 仅差 1 题，样本仅 16 题；
  - 这是验收观察，**没有**据此修改 dev 搜索空间/约束或回改方案；结论仍保留“dev 预登记规则下未选出优于 BM25 的复杂方案”
    的真实负结果。
