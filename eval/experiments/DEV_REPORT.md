# LLM Compass 阶段二第二部分：Dev 实验报告（真实语义 Embedding、错例归因、融合参数）

- 生成时间（UTC）：`2026-12-30T13:59:56+00:00`
- 代码 commit（运行时）：`e3237bde4598cdf25177b5bb9ccc78af374191c2`
- 数据版本：`phase2-frozen-v1-dev1`（dataset_sha256 `95a90b188dab1a36043f8a6ac8e9ba5770536d0b0b0070c2a1d1735493917250`）
- 数据范围：**仅 `split=dev` 共 32 题**；frozen 32 题未参与调参/模型选择/参数选择（只在方案冻结后做一次最终验收）。
- dev 审核状态：{'machine_reviewed': 32}（worker 生成+自动校验，**不是 owner 人工审核**，不进入 frozen 指标）。
- dev/frozen 隔离检查：errors=0，shared_id=0，shared_gold=0，shared_query=0，最大跨 split query 相似度 0.227273；isolated=True。

## 1. 语义模型与运行资源

- 模型：`BAAI/bge-small-zh-v1.5`，固定 revision `7999e1d3359715c523056ef9478215996d62a620`（Hugging Face 精确 commit）。
- 来源/许可：https://huggingface.co/BAAI/bge-small-zh-v1.5，许可 MIT；语言 ['zh']。
- 权重：`model.safetensors`，95827648 bytes，sha256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`；pooling=cls，dim=512，max_seq=512。
- 查询指令：`为这个句子生成表示以用于检索相关文章：`；文档指令：`''`；归一化：True；设备：cpu。
- 依赖版本：{'sentence-transformers': '6.3.0', 'torch': '2.16.0', 'transformers': '5.27.1', 'tokenizers': '0.23.3', 'huggingface-hub': '2.8.0', 'safetensors': '0.8.0', 'numpy': '2.6.0', 'scikit-learn': '1.10.0', 'scipy': '1.18.1'}
- 模型缓存策略：模型权重缓存于用户缓存目录（~/.cache/huggingface 或 SEMANTIC_CACHE_DIR），不提交到工作树；运行实验不依赖工作树内权重。
- 语义后端运行时准备耗时（加载模型+建索引）：12679.5 ms；hash 离线后端准备耗时：1021.0 ms。

## 2. Dev 题集构成（自建独立开发集，非 frozen）

- 共 32 题：{'keyword': 8, 'multi_hop': 8, 'paraphrase': 8, 'partial': 4, 'unanswerable': 4}；answerability：{'answerable': 24, 'partial': 4, 'unanswerable': 4}。
- review_status：{'machine_reviewed': 32}；均为 worker 基于 notes 原文构造并通过自动 schema/gold/chunk/split 隔离校验，**未冒充 owner human_reviewed**。
- 生成约束：未复制 frozen/legacy 的 query/gold，未从 frozen 错例反向构造近似题；隔离检查见上及 `eval/audit/per_question.json`。

## 3. Dev 基线对照（hash 向量、真实语义向量、BM25、hybrid、hybrid+rerank）

| 配置 | 后端/模式 | 参数 | n | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | 延迟均值 ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `hash_vector` | offline/vector | candidate_k=20 | 24 | 7/24 | 8/24 | 0.1944 | 0.2192 | 0.2372 | 1.47 |
| `semantic_vector` | semantic/vector | candidate_k=20 | 24 | 12/24 | 13/24 | 0.3333 | 0.3770 | 0.3949 | 13.22 |
| `bm25` | none/bm25 | candidate_k=20 | 24 | 20/24 | 21/24 | 0.6111 | 0.6686 | 0.6866 | 0.68 |
| `hash_hybrid_default` | offline/hybrid | candidate_k=20, rrf_k=60 | 24 | 10/24 | 12/24 | 0.2847 | 0.3189 | 0.3548 | 2.64 |
| `hash_hybrid_rerank_default` | offline/hybrid+rerank | candidate_k=20, rrf_k=60, rerank_input_k=20 | 24 | 22/24 | 22/24 | 0.6667 | 0.7311 | 0.7311 | 16.60 |
| `semantic_hybrid_default` | semantic/hybrid | candidate_k=20, rrf_k=60 | 24 | 20/24 | 20/24 | 0.5278 | 0.6061 | 0.6061 | 13.80 |
| `semantic_hybrid_rerank_default` | semantic/hybrid+rerank | candidate_k=20, rrf_k=60, rerank_input_k=20 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 32.47 |

### 3.1 分题型（answerable n=8/8/8）与 partial 支持证据

| 配置 | keyword | paraphrase | multi_hop | partial 支持证据 Hit@4 / recall@4 |
| --- | --- | --- | --- | --- |
| `hash_vector` | H@3 2/8, nDCG@3 0.250 | H@3 2/8, nDCG@3 0.188 | H@3 3/8, nDCG@3 0.220 | 0.500 / 0.500 |
| `semantic_vector` | H@3 4/8, nDCG@3 0.408 | H@3 7/8, nDCG@3 0.644 | H@3 1/8, nDCG@3 0.079 | 0.750 / 0.750 |
| `bm25` | H@3 8/8, nDCG@3 0.954 | H@3 7/8, nDCG@3 0.674 | H@3 5/8, nDCG@3 0.378 | 1.000 / 1.000 |
| `hash_hybrid_default` | H@3 4/8, nDCG@3 0.391 | H@3 3/8, nDCG@3 0.329 | H@3 3/8, nDCG@3 0.237 | 0.750 / 0.750 |
| `hash_hybrid_rerank_default` | H@3 8/8, nDCG@3 0.891 | H@3 8/8, nDCG@3 0.862 | H@3 6/8, nDCG@3 0.440 | 0.750 / 0.750 |
| `semantic_hybrid_default` | H@3 8/8, nDCG@3 0.766 | H@3 8/8, nDCG@3 0.769 | H@3 4/8, nDCG@3 0.283 | 0.750 / 0.750 |
| `semantic_hybrid_rerank_default` | H@3 8/8, nDCG@3 0.891 | H@3 8/8, nDCG@3 0.862 | H@3 6/8, nDCG@3 0.457 | 0.750 / 0.750 |

### 3.2 错例归因汇总（区分候选召回不足 / RRF 排名退化 / rerank 误排 / 数据/gold 问题）

| 配置 | hit | candidate_recall_shortage | rrf_ranking_degradation | rerank_misranking | ranking_shortfall | data_or_gold_issue | system_error | 失败题号 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `hash_vector` | 8 | 9 | 0 | 0 | 7 | 0 | 0 | d02:candidate_recall_shortage, d04:candidate_recall_shortage, d06:candidate_recall_shortage, d07:candidate_recall_shortage, d10:candidate_recall_shortage, d12:candidate_recall_shortage, d20:candidate_recall_shortage, d22:candidate_recall_shortage, d24:candidate_recall_shortage, d05:ranking_shortfall, d08:ranking_shortfall, d09:ranking_shortfall, d11:ranking_shortfall, d16:ranking_shortfall, d18:ranking_shortfall, d21:ranking_shortfall |
| `semantic_vector` | 13 | 1 | 0 | 0 | 10 | 0 | 0 | d24:candidate_recall_shortage, d01:ranking_shortfall, d05:ranking_shortfall, d06:ranking_shortfall, d08:ranking_shortfall, d09:ranking_shortfall, d18:ranking_shortfall, d19:ranking_shortfall, d20:ranking_shortfall, d22:ranking_shortfall, d23:ranking_shortfall |
| `bm25` | 21 | 1 | 0 | 0 | 2 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall, d22:ranking_shortfall |
| `hash_hybrid_default` | 12 | 1 | 10 | 0 | 1 | 0 | 0 | d02:rrf_ranking_degradation, d04:rrf_ranking_degradation, d06:rrf_ranking_degradation, d07:rrf_ranking_degradation, d09:rrf_ranking_degradation, d10:rrf_ranking_degradation, d11:rrf_ranking_degradation, d12:rrf_ranking_degradation, d20:rrf_ranking_degradation, d22:rrf_ranking_degradation, d24:candidate_recall_shortage, d18:ranking_shortfall |
| `hash_hybrid_rerank_default` | 22 | 1 | 0 | 0 | 1 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_default` | 20 | 1 | 2 | 0 | 1 | 0 | 0 | d20:rrf_ranking_degradation, d22:rrf_ranking_degradation, d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_rerank_default` | 22 | 1 | 0 | 0 | 1 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_ck10_rrf10` | 20 | 1 | 2 | 0 | 1 | 0 | 0 | d20:rrf_ranking_degradation, d22:rrf_ranking_degradation, d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_ck10_rrf60` | 20 | 1 | 2 | 0 | 1 | 0 | 0 | d20:rrf_ranking_degradation, d22:rrf_ranking_degradation, d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_ck20_rrf10` | 21 | 1 | 1 | 0 | 1 | 0 | 0 | d22:rrf_ranking_degradation, d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_ck20_rrf60` | 20 | 1 | 2 | 0 | 1 | 0 | 0 | d20:rrf_ranking_degradation, d22:rrf_ranking_degradation, d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_ck30_rrf10` | 21 | 0 | 1 | 0 | 2 | 0 | 0 | d22:rrf_ranking_degradation, d18:ranking_shortfall, d24:ranking_shortfall |
| `semantic_hybrid_ck30_rrf60` | 20 | 0 | 2 | 0 | 2 | 0 | 0 | d20:rrf_ranking_degradation, d22:rrf_ranking_degradation, d18:ranking_shortfall, d24:ranking_shortfall |
| `semantic_hybrid_rerank_ck20_rrf10_rin10` | 22 | 1 | 0 | 0 | 1 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_rerank_ck20_rrf10_rin20` | 22 | 1 | 0 | 0 | 1 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_rerank_ck20_rrf60_rin10` | 22 | 1 | 0 | 0 | 1 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_rerank_ck20_rrf60_rin20` | 22 | 1 | 0 | 0 | 1 | 0 | 0 | d24:candidate_recall_shortage, d18:ranking_shortfall |
| `semantic_hybrid_rerank_ck30_rrf10_rin10` | 22 | 0 | 0 | 0 | 2 | 0 | 0 | d18:ranking_shortfall, d24:ranking_shortfall |
| `semantic_hybrid_rerank_ck30_rrf10_rin20` | 22 | 0 | 0 | 0 | 2 | 0 | 0 | d18:ranking_shortfall, d24:ranking_shortfall |
| `semantic_hybrid_rerank_ck30_rrf60_rin10` | 22 | 0 | 0 | 0 | 2 | 0 | 0 | d18:ranking_shortfall, d24:ranking_shortfall |
| `semantic_hybrid_rerank_ck30_rrf60_rin20` | 22 | 0 | 0 | 0 | 2 | 0 | 0 | d18:ranking_shortfall, d24:ranking_shortfall |

说明：`hit` 为 answerable 全部 gold 进入 top-4；`not_applicable` 为 partial/unanswerable 不进入 Hit@k；`data_or_gold_issue` 逐题检查并优先报告；`candidate_recall_shortage` 指 gold 不在单路/融合候选池 top-k；`rrf_ranking_degradation` 指单路已进 top-4 但 RRF 融合后掉出；`rerank_misranking` 指重排前已进 top-4 但重排后掉出；`ranking_shortfall` 指在候选池但排名靠后。

### 3.3 融合/重排改善与受损样本

- `semantic_hybrid_vs_semantic_vector`（semantic_vector → semantic_hybrid_default）：Hit@4 改善 d01, d05, d06, d08, d09, d19, d23；受损 无；净变化 +7；仅名次改善 d02(2→1), d03(2→1), d21(4→2)；仅名次受损 无。
- `semantic_hybrid_vs_bm25`（bm25 → semantic_hybrid_default）：Hit@4 改善 无；受损 d20；净变化 -1；仅名次改善 d04(2→1), d10(2→1), d11(3→2), d16(4→2), d21(3→2)；仅名次受损 d01(1→2), d05(1→3), d06(1→3), d08(1→3), d14(1→2), d19(2→3), d23(2→3)。
- `semantic_hybrid_rerank_vs_semantic_hybrid`（semantic_hybrid_default → semantic_hybrid_rerank_default）：Hit@4 改善 d20, d22；受损 无；净变化 +2；仅名次改善 d01(2→1), d05(3→1), d06(3→1), d08(3→1), d12(2→1), d16(2→1), d19(3→2), d23(3→2)；仅名次受损 d04(1→2), d07(1→3)。
- `hash_hybrid_vs_hash_vector`（hash_vector → hash_hybrid_default）：Hit@4 改善 d05, d08, d16, d21；受损 无；净变化 +4；仅名次改善 d13(3→1), d15(4→2), d23(3→2)；仅名次受损 无。
- `hash_hybrid_rerank_vs_hash_hybrid`（hash_hybrid_default → hash_hybrid_rerank_default）：Hit@4 改善 d02, d04, d06, d07, d09, d10, d11, d12, d20, d22；受损 无；净变化 +10；仅名次改善 d05(3→1), d08(2→1), d16(4→1), d21(4→3)；仅名次受损 d14(1→2)。

## 4. 融合参数有限搜索（dev only）

- 预登记配置：`eval/experiments/fusion_search_space.json`；搜索空间版本 `phase2-dev-fusion-space-v1`；共评估 14 个配置（保留全部结果，不只保存最佳）：

| 配置 | 后端/模式 | 参数 | n | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | 延迟均值 ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `semantic_hybrid_ck10_rrf10` | semantic/hybrid | candidate_k=10, rrf_k=10 | 24 | 19/24 | 20/24 | 0.5069 | 0.5799 | 0.5978 | 13.61 |
| `semantic_hybrid_ck10_rrf60` | semantic/hybrid | candidate_k=10, rrf_k=60 | 24 | 19/24 | 20/24 | 0.5069 | 0.5799 | 0.5978 | 13.87 |
| `semantic_hybrid_ck20_rrf10` | semantic/hybrid | candidate_k=20, rrf_k=10 | 24 | 20/24 | 21/24 | 0.5278 | 0.6061 | 0.6241 | 14.46 |
| `semantic_hybrid_ck20_rrf60` | semantic/hybrid | candidate_k=20, rrf_k=60 | 24 | 20/24 | 20/24 | 0.5278 | 0.6061 | 0.6061 | 14.05 |
| `semantic_hybrid_ck30_rrf10` | semantic/hybrid | candidate_k=30, rrf_k=10 | 24 | 20/24 | 21/24 | 0.5278 | 0.6061 | 0.6241 | 14.21 |
| `semantic_hybrid_ck30_rrf60` | semantic/hybrid | candidate_k=30, rrf_k=60 | 24 | 20/24 | 20/24 | 0.5278 | 0.6061 | 0.6061 | 14.28 |
| `semantic_hybrid_rerank_ck20_rrf10_rin10` | semantic/hybrid+rerank | candidate_k=20, rrf_k=10, rerank_input_k=10 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 24.20 |
| `semantic_hybrid_rerank_ck20_rrf10_rin20` | semantic/hybrid+rerank | candidate_k=20, rrf_k=10, rerank_input_k=20 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 32.58 |
| `semantic_hybrid_rerank_ck20_rrf60_rin10` | semantic/hybrid+rerank | candidate_k=20, rrf_k=60, rerank_input_k=10 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 23.68 |
| `semantic_hybrid_rerank_ck20_rrf60_rin20` | semantic/hybrid+rerank | candidate_k=20, rrf_k=60, rerank_input_k=20 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 32.49 |
| `semantic_hybrid_rerank_ck30_rrf10_rin10` | semantic/hybrid+rerank | candidate_k=30, rrf_k=10, rerank_input_k=10 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 24.49 |
| `semantic_hybrid_rerank_ck30_rrf10_rin20` | semantic/hybrid+rerank | candidate_k=30, rrf_k=10, rerank_input_k=20 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 32.96 |
| `semantic_hybrid_rerank_ck30_rrf60_rin10` | semantic/hybrid+rerank | candidate_k=30, rrf_k=60, rerank_input_k=10 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 24.74 |
| `semantic_hybrid_rerank_ck30_rrf60_rin20` | semantic/hybrid+rerank | candidate_k=30, rrf_k=60, rerank_input_k=20 | 24 | 22/24 | 22/24 | 0.6736 | 0.7366 | 0.7366 | 33.70 |

### 4.1 关键词硬约束与选择规则

- 主指标：**dev answerable nDCG@3**；平手依次比较 answerable Hit@3、answerable MRR@3、更低延迟、config_id。
- 关键词硬约束：keyword Hit@3 >= BM25 keyword Hit@3（BM25=8），且 keyword nDCG@3 >= BM25 keyword nDCG@3 - 0.02 （BM25 nDCG@3=0.9539）。
- 满足硬约束的配置：无
- 按预登记规则选出的配置：`无`；beats_bm25=False；建议：`keep_bm25_no_config_satisfied_keyword_constraint`。

| 配置 | 模式/参数 | 满足关键词约束 | keyword Hit@3 | keyword nDCG@3 | answerable nDCG@3 | answerable Hit@3 | answerable MRR@3 | 延迟均值 ms | 约束失败原因 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `semantic_hybrid_ck10_rrf10` | hybrid candidate_k=10, rrf_k=10 | 否 | 8/8 | 0.7500 | 0.5799 | 19/24 | 0.5069 | 13.61 | keyword nDCG@3 0.7500 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_ck10_rrf60` | hybrid candidate_k=10, rrf_k=60 | 否 | 8/8 | 0.7500 | 0.5799 | 19/24 | 0.5069 | 13.87 | keyword nDCG@3 0.7500 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_ck20_rrf10` | hybrid candidate_k=20, rrf_k=10 | 否 | 8/8 | 0.7664 | 0.6061 | 20/24 | 0.5278 | 14.46 | keyword nDCG@3 0.7664 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_ck20_rrf60` | hybrid candidate_k=20, rrf_k=60 | 否 | 8/8 | 0.7664 | 0.6061 | 20/24 | 0.5278 | 14.05 | keyword nDCG@3 0.7664 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_ck30_rrf10` | hybrid candidate_k=30, rrf_k=10 | 否 | 8/8 | 0.7664 | 0.6061 | 20/24 | 0.5278 | 14.21 | keyword nDCG@3 0.7664 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_ck30_rrf60` | hybrid candidate_k=30, rrf_k=60 | 否 | 8/8 | 0.7664 | 0.6061 | 20/24 | 0.5278 | 14.28 | keyword nDCG@3 0.7664 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck20_rrf10_rin10` | hybrid+rerank candidate_k=20, rrf_k=10, rerank_input_k=10 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 24.20 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck20_rrf10_rin20` | hybrid+rerank candidate_k=20, rrf_k=10, rerank_input_k=20 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 32.58 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck20_rrf60_rin10` | hybrid+rerank candidate_k=20, rrf_k=60, rerank_input_k=10 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 23.68 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck20_rrf60_rin20` | hybrid+rerank candidate_k=20, rrf_k=60, rerank_input_k=20 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 32.49 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck30_rrf10_rin10` | hybrid+rerank candidate_k=30, rrf_k=10, rerank_input_k=10 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 24.49 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck30_rrf10_rin20` | hybrid+rerank candidate_k=30, rrf_k=10, rerank_input_k=20 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 32.96 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck30_rrf60_rin10` | hybrid+rerank candidate_k=30, rrf_k=60, rerank_input_k=10 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 24.74 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |
| `semantic_hybrid_rerank_ck30_rrf60_rin20` | hybrid+rerank candidate_k=30, rrf_k=60, rerank_input_k=20 | 否 | 8/8 | 0.8914 | 0.7366 | 22/24 | 0.6736 | 33.70 | keyword nDCG@3 0.8914 < 下限 0.9339 (BM25=0.9539) |

## 5. 结论（以 dev 实测为准，不强行下结论）

- 语义 vector vs BM25（answerable n=24）：Hit@3 12 vs 20，nDCG@3 0.3770 vs 0.6686，Hit@4 13 vs 21。
- 语义 hybrid(默认) vs BM25（answerable n=24）：Hit@3 20 vs 20，nDCG@3 0.6061 vs 0.6686，Hit@4 20 vs 21。
- 语义 hybrid+rerank(默认) vs BM25（answerable n=24）：Hit@3 22 vs 20，nDCG@3 0.7366 vs 0.6686，Hit@4 22 vs 21。
- 题型 `keyword`：BM25 Hit@3 8/8 (nDCG@3 0.954)；语义 vector 4/8 (nDCG@3 0.408)；语义 hybrid 8/8 (nDCG@3 0.766)；语义 hybrid+rerank 8/8 (nDCG@3 0.891)。
- 题型 `paraphrase`：BM25 Hit@3 7/8 (nDCG@3 0.674)；语义 vector 7/8 (nDCG@3 0.644)；语义 hybrid 8/8 (nDCG@3 0.769)；语义 hybrid+rerank 8/8 (nDCG@3 0.862)。
- 题型 `multi_hop`：BM25 Hit@3 5/8 (nDCG@3 0.378)；语义 vector 1/8 (nDCG@3 0.079)；语义 hybrid 4/8 (nDCG@3 0.283)；语义 hybrid+rerank 6/8 (nDCG@3 0.457)。
- 关键词约束结论：没有任何候选配置同时满足关键词硬约束（keyword Hit@3 >= 8，keyword nDCG@3 >= 0.9339）；因此按预登记规则放弃复杂方案，保留 BM25 并如实报告负结果。
- 对“BM25 优势是否仍存在”的谨慎回答：dev 上 keyword 子集 BM25 Hit@3 仍为 8/8，语义混合能追平 Hit@3 但 nDCG@3 仍低于 BM25；paraphrase 上语义 hybrid/rerank 已超过 BM25；multi_hop 上 BM25 仍高于语义 vector/hybrid 默认，但语义 hybrid+rerank 可超过 BM25。结论只针对当前 32 题 dev，不外推到 frozen。
- 预先登记规则下没有任何配置满足关键词硬约束，selected=null；建议：`keep_bm25_no_config_satisfied_keyword_constraint`。

### 边界声明

- 本轮所有数字来自 `split=dev`（32 题，answerable 24 + partial 4 + unanswerable 4）；**未使用 frozen 32 题调参或选择模型/参数**，frozen 只在最终验收时运行一次。
- 只评测静态检索（Hit/MRR/nDCG/延迟与归因），未运行 LLM grade/生成；partial/unanswerable 的生成式拒答/处理结果明确为**未评测**，不伪造。
- `hybrid+rerank` 的 rerank 是仓库内可插拔的本地确定性词面重排示例（`deterministic-lexical-overlap`），不是 Cross-Encoder 模型；本报告不夸大其能力。
- 延迟为当前机器本机单线程逐题检索耗时（不含每轮运行前的模型加载/建索引与 warmup），不同机器/后端不可直接比较绝对值，只用于同机相对参考。
- 复现命令：

```bash
python eval/download_semantic_model.py
python eval/run_phase2_experiments.py --semantic-local-files-only
```

