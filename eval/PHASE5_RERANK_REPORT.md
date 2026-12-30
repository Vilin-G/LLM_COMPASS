# 第五阶段：真实 Cross-Encoder 重排专项验证报告（phase5-rerank-dev）

- 生成时间（UTC）：`2026-12-30T18:57:42+00:00`
- 代码 commit（运行时）：`88d106e8478afd8895d9963d5cfac5eb17ad3489`
- 数据版本：`phase5-rerank-dev-v1`（dataset_sha256 `3ec31d062b87cd357102160b5b6ca743b2682d6d043e7707aa762bcc33bc12cd`，题数 32：answerable 24（分母）/ partial 4 / unanswerable 4）
- 本机环境：Windows 10 (AMD64), Python 3.12.2；CPU 线程数（逻辑核）：12

## 1. 结论先行

- 选型守门（预登记，主候选 `semantic_hybrid_cross_rerank_k20` 相对 `semantic_hybrid_no_rerank`）：nDCG@3 严格提升=True，Hit@3 不降=True，keyword Hit@3 保护=True，keyword nDCG@3 保护=False，**总通过=False**。
- 未通过原因：keyword nDCG@3 0.9539 < BM25 1.0000 - 0.02。
- 建议：`keep_disabled_default_none`。主候选未通过预登记守门，保留负结果并默认不启用 Cross-Encoder；lexical 保持可选现状不变。k10 仅作敏感性对照，不据此启用。
- 主指标（answerable n=24）：主候选 Hit@3 23、nDCG@3 0.9276；无重排 hybrid Hit@3 23、nDCG@3 0.8814。
- 质量×延迟：Cross-Encoder 加载 2255.4 ms（一次性，已缓存时不含下载）；纯重排（20 句对/题）mean 4134.7 ms / p50 4134.4 ms / p95 4786.8 ms；加载前后 RSS 差约 1383 MiB（粗测，见第 3 节）。
- 生产默认仍为 `RERANK_BACKEND=none`（除非上面守门通过且终审决定启用，见 README 的最终建议）；无论结论如何，`lexical` 与无重排路径保持不变，Cross-Encoder 只经显式 opt-in 生效。

## 2. 数据治理与预登记（为什么新建 dev）

- 主 dev：`phase5-rerank-dev-v1`，32 题，全部 `split=dev`、`review_status=machine_reviewed`（worker 构造+自动校验，**非 owner 人工审核**，不得冒充 human_reviewed 或进入 frozen；逐题对照见 `eval/audit/PHASE5_RERANK_DEV_REVIEW.md`）。
- 与既有治理题集（legacy/dev/frozen 124 题）+ phase5 证据门 dev（30 题）隔离：最大 query 相似度 0.328571（对 ['r17', 'p07']），阈值 0.8；id/query/gold 无重复、无子串重叠 gold（构建脚本校验，复现见 `eval/build_phase5_rerank_dev.py`）。
- 为什么不直接复用 phase2 dev（d01–d32）作选择集：它已用于第二阶段融合参数搜索与选型，关键词约束数值与 lexical rerank 改善题号（d20/d22）均已观测；再用它在 lexical 与 Cross-Encoder 间做选择会复用已观测结果（方法污染）。故新建从未评测过任何 reranker 的 dev 作主选择集，phase2 dev 只作次级复现（第 8 节，不参与选择）。
- 预登记：`eval/experiments/phase5_rerank_search_space.json`（`registered_before_results=true`，在本报告任何数字产生之前登记）。候选仅 6 个固定配置（见第 4 节）；融合参数固定生产默认 candidate_k=20/rrf_k=60 不搜索；Cross-Encoder 仅声明 rerank_input_k 20（主）与 10（敏感性）。
- 未触碰 frozen：脚本拒绝非 `phase5-rerank-dev-v1` 数据与任何 frozen 题；frozen 一次性验收记录与治理题集 sha 未改动。

## 3. 真实 Cross-Encoder 模型、依赖与运行资源

- 模型：`BAAI/bge-reranker-base@2cfc18c9415c912f9d8155881c133215df768a70`（https://huggingface.co/BAAI/bge-reranker-base），许可 MIT，语言 ['zh', 'en']，架构 XLMRobertaForSequenceClassification；权重 `model.safetensors` 1112206140 bytes，sha256 `ced967c45fd1902eb92716c9ceeca7c95a936770ea9db611f5a841b926e33fbd`（下载脚本全量校验，运行期另查大小）。
- 选择理由（仅元数据，未看 dev 指标）：中英兼容、MIT、278M 参数/1.11GB 权重，CPU 可行；对照候选 `BAAI/bge-reranker-v2-m3`（568M 参数、2.27GB、Apache-2.0、多语种）体积与延迟约翻倍，本阶段中文笔记语料用 base 已覆盖，未采用。
- 推理口径：device=cpu，batch_size=32，max_length=512，无指令前缀，(query, passage) 句对；激活：sentence-transformers 对 num_labels=1 默认使用 sigmoid（模型默认 activation_fn）；为单调变换，不影响排序；apply_softmax=False。语义嵌入仍为 `BAAI/bge-small-zh-v1.5@7999e1d3359715c523056ef9478215996d62a620`（512 维、查询指令、L2 归一化、CPU）。
- 依赖版本：{'sentence-transformers': '6.3.0', 'torch': '2.16.0', 'transformers': '5.27.1', 'tokenizers': '0.23.3', 'huggingface-hub': '2.8.0', 'safetensors': '0.8.0', 'numpy': '2.6.0', 'scikit-learn': '1.10.0', 'scipy': '1.18.1'}
- 加载耗时：2255.4 ms（本机、权重已缓存、从快照加载到可 predict；不含下载）。纯重排延迟：48 次调用（前 16 题 × 3 轮，每次 20 句对），mean 4134.7 / p50 4134.4 / p95 4786.8 ms。
- 内存（粗测，进程 RSS）：加载前 873091072 bytes → 加载后 2323038208 bytes，差值 1449947136 bytes（约 1383 MiB；含模型权重映射与运行时开销，语义模型已在此之前加载）。
- 缓存策略：权重只存用户缓存（默认 Hugging Face 缓存或 `RERANK_CACHE_DIR` 指定的本机目录），snapshot 只保留 config/safetensors/tokenizer 等必需文件（不下 onnx/pytorch_model.bin 重复权重）；权重不进 git。
- 不可用即 fail-clear：配置 `cross_encoder` 但依赖缺失/下载失败/加载失败/输出无效/超时，分别以 `RERANK_DEPENDENCY_MISSING`/`RERANK_MODEL_DOWNLOAD_FAILED`/`RERANK_MODEL_LOAD_FAILED`/`RERANK_MODEL_INCOMPATIBLE`/`RERANK_INFERENCE_FAILED`/`RERANK_INFERENCE_TIMEOUT` 结构化报错，**不静默回退 lexical/hash**（有回归测试锁定）。

## 4. 预登记候选与守门规则

| 配置 | 模式 | reranker | 参数 | 角色 |
| --- | --- | --- | --- | --- |
| `bm25` | bm25 | — | {'candidate_k': 20} | baseline |
| `semantic_vector` | vector | — | {'candidate_k': 20} | baseline |
| `semantic_hybrid_no_rerank` | hybrid | — | {'candidate_k': 20, 'rrf_k': 60} | baseline |
| `semantic_hybrid_lexical_rerank` | hybrid+rerank | deterministic-lexical-overlap | {'candidate_k': 20, 'rrf_k': 60, 'rerank_input_k': 20} | baseline |
| `semantic_hybrid_cross_rerank_k20` | hybrid+rerank | cross-encoder:BAAI/bge-reranker-base@2cfc18c9415c912f9d8155881c133215df768a70 | {'candidate_k': 20, 'rrf_k': 60, 'rerank_input_k': 20} | primary |
| `semantic_hybrid_cross_rerank_k10` | hybrid+rerank | cross-encoder:BAAI/bge-reranker-base@2cfc18c9415c912f9d8155881c133215df768a70 | {'candidate_k': 20, 'rrf_k': 60, 'rerank_input_k': 10} | sensitivity_only |

- 守门（运行前在预登记中声明）：主候选 k20 相对无重排 hybrid，answerable nDCG@3 严格提升且 Hit@3 不降；keyword Hit@3 ≥ BM25 且 keyword nDCG@3 ≥ BM25 − 0.02（沿用 phase2 约定）；相对无重排新增 Hit@4 受损题必须逐题审查（第 6 节）。k10 只作敏感性对照，不据此启用。

## 5. 质量结果（主 dev；分母严格分离，禁止混成 all-32）

| 配置 | n(answerable) | Hit@3 | Hit@4 | MRR@3 | nDCG@3 | nDCG@4 | gold recall@3 | gold recall@4 | 延迟 mean ms | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `bm25` | 24 | 23 | 23 | 0.8889 | 0.9067 | 0.9067 | 0.9583 | 0.9583 | 0.7 | 0.6 | 0.9 |
| `semantic_vector` | 24 | 20 | 20 | 0.6806 | 0.7192 | 0.7192 | 0.8750 | 0.8750 | 14.2 | 13.9 | 16.3 |
| `semantic_hybrid_no_rerank` | 24 | 23 | 23 | 0.8542 | 0.8814 | 0.8814 | 0.9792 | 0.9792 | 15.4 | 15.2 | 17.8 |
| `semantic_hybrid_lexical_rerank` | 24 | 24 | 24 | 0.9306 | 0.9484 | 0.9484 | 1.0000 | 1.0000 | 34.8 | 35.0 | 37.5 |
| `semantic_hybrid_cross_rerank_k20` | 24 | 23 | 23 | 0.9167 | 0.9276 | 0.9276 | 0.9792 | 0.9792 | 4022.1 | 3960.6 | 4694.8 |
| `semantic_hybrid_cross_rerank_k10` | 24 | 23 | 24 | 0.9167 | 0.9276 | 0.9455 | 0.9792 | 1.0000 | 2055.1 | 2041.8 | 2427.4 |

| 配置 | keyword Hit@3/nDCG@3 (n=8) | paraphrase Hit@3/nDCG@3 (n=8) | multi_hop Hit@3/nDCG@3 (n=8) | partial 支持证据 Hit@4 (n=4) | partial recall@4 |
| --- | --- | --- | --- | ---: | ---: |
| `bm25` | 8/1.000 | 7/0.875 | 8/0.845 | 1.000 | 1.000 |
| `semantic_vector` | 8/0.891 | 6/0.579 | 6/0.688 | 1.000 | 1.000 |
| `semantic_hybrid_no_rerank` | 8/0.954 | 8/0.862 | 7/0.829 | 1.000 | 1.000 |
| `semantic_hybrid_lexical_rerank` | 8/1.000 | 8/1.000 | 8/0.845 | 1.000 | 1.000 |
| `semantic_hybrid_cross_rerank_k20` | 8/0.954 | 8/1.000 | 7/0.829 | 1.000 | 1.000 |
| `semantic_hybrid_cross_rerank_k10` | 8/0.954 | 8/1.000 | 7/0.829 | 1.000 | 1.000 |

- partial（n=4）只报支持证据检索，不进入 Hit@k；unanswerable（n=4）不进入任何检索分母。本报告未运行 LLM grade/生成，partial/unanswerable 的生成式拒答/部分回答指标明确**未评测**。system_errors：bm25=0, semantic_vector=0, semantic_hybrid_no_rerank=0, semantic_hybrid_lexical_rerank=0, semantic_hybrid_cross_rerank_k20=0, semantic_hybrid_cross_rerank_k10=0。

## 6. 改善 / 受损与新坏例审查

- `cross_k20_vs_hybrid_no_rerank`（semantic_hybrid_no_rerank → semantic_hybrid_cross_rerank_k20）：Hit@3 改善 无、受损 无（净 +0）；Hit@4 改善 无、受损 无（净 +0）；仅名次改善 Hit@4 r04, r09, r10, r14；仅名次受损 r05。
- `cross_k20_vs_lexical_rerank`（semantic_hybrid_lexical_rerank → semantic_hybrid_cross_rerank_k20）：Hit@3 改善 无、受损 r17（净 -1）；Hit@4 改善 无、受损 r17（净 -1）；仅名次改善 Hit@4 r22；仅名次受损 r05。
- `cross_k10_vs_hybrid_no_rerank`（semantic_hybrid_no_rerank → semantic_hybrid_cross_rerank_k10）：Hit@3 改善 无、受损 无（净 +0）；Hit@4 改善 r17、受损 无（净 +1）；仅名次改善 Hit@4 r04, r09, r10, r14；仅名次受损 r05。
- `lexical_rerank_vs_hybrid_no_rerank`（semantic_hybrid_no_rerank → semantic_hybrid_lexical_rerank）：Hit@3 改善 r17、受损 无（净 +1）；Hit@4 改善 r17、受损 无（净 +1）；仅名次改善 Hit@4 r04, r09, r10, r14；仅名次受损 r22。

主候选相对无重排 hybrid 没有新增 Hit@4 受损题（`harmed_hit_at_4` 为空）；改善/名次变化见上表。
主候选相对 lexical 重排新增 Hit@4 受损题逐题审查（词面重排能救回、Cross-Encoder 未救回的题）：

| 题号 | 题型 | lexical rank | 主候选 rank | 主候选重排前证据名次 | 主候选归因 | 问题 |
| --- | --- | ---: | ---: | --- | --- | --- |
| r17 | multi_hop | 3 | None | [6, 1] | rrf_ranking_degradation | 笔记说什么时候应该调大 BM25 的 k1？HNSW 的 M、construction_ef、search_ef 里哪个 |

- 审查口径：这类题的证据已在融合候选池内（重排前名次见表），lexical 靠词面覆盖把全部 gold 证据提进 top-k，Cross-Encoder 未能对该题的细粒度相关性给出同样排序；若归因为 `rerank_misranking` 则是重排本身的误排，若重排前已掉出 top-4 则还叠加融合排名问题。启用与否必须结合这类题判断，不能只看平均 nDCG。

## 7. 质量 × 延迟成本（本机单线程口径）

- 一次性加载：2255.4 ms（不含下载；服务启动急切加载时计入启动耗时）。逐题总检索延迟见第 5 节表（含向量+BM25+融合+重排）；纯重排（20 句对）见第 3 节。Lexical 重排为纯函数词面计算（无模型加载），无重排 hybrid 无此项开销——启用 Cross-Encoder 的边际成本主要是逐题重排延迟与常驻内存，须与第 5 节质量增益一并权衡，不得只看质量。

## 8. 次级复现集：phase2 dev（d01–d32，只报告不选择）

- answerable 分母 24（keyword/paraphrase/multi_hop 各 {'keyword': 8, 'paraphrase': 8, 'multi_hop': 8}）；下表与主 dev 同配置同口径，仅作稳健性对照，**不参与第 1 节守门/选择**。

| 配置 | Hit@3 | Hit@4 | nDCG@3 | nDCG@4 | answerable 延迟 mean ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| `bm25` | 20/24 | 21/24 | 0.6686 | 0.6866 | 0.6 |
| `semantic_vector` | 12/24 | 13/24 | 0.3770 | 0.3949 | 15.1 |
| `semantic_hybrid_no_rerank` | 20/24 | 20/24 | 0.6061 | 0.6061 | 15.8 |
| `semantic_hybrid_lexical_rerank` | 22/24 | 22/24 | 0.7366 | 0.7366 | 35.6 |
| `semantic_hybrid_cross_rerank_k20` | 21/24 | 21/24 | 0.7411 | 0.7411 | 4004.0 |
| `semantic_hybrid_cross_rerank_k10` | 21/24 | 21/24 | 0.7411 | 0.7411 | 1929.7 |

- 次级集上主候选 vs 无重排 hybrid：Hit@4 改善 d20、受损 无（净 +1）。

## 9. 边界与复现

- 本报告只评静态检索（Hit/MRR/nDCG/evidence recall/归因/延迟），未运行真实生成问答；未做 1–2 题真实 provider smoke（端到端链路由注入式 CrossEncoder 替身的回归测试覆盖：`tests/test_cross_encoder.py`），不构造人工冻结集，不复用旧 frozen 再评。
- 索引指纹：rerank_* 不进入 `index_config()`（有回归测试锁定），切换重排策略不重建向量索引；离线建索引分数/名次与融合结果（重排前）不受重排模型影响。
- 复现命令（本机已缓存权重时）：

```bash
python eval/download_semantic_model.py    # BAAI/bge-small-zh-v1.5 固定 revision 到用户缓存
python eval/download_rerank_model.py      # BAAI/bge-reranker-base 固定 revision 到用户缓存
python eval/run_phase5_rerank_eval.py --semantic-local-files-only --rerank-local-files-only --include-phase2-dev-secondary
```

---

注：逐题候选/融合前后/重排前后名次、归因与延迟见同名结果 JSON（`per_question` 与 `comparisons`）。延迟随机器/负载波动，质量指标固定可复现（脚本连跑两次应完全一致，见任务验收记录）。
