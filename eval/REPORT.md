# LLM Compass 检索对照评测报告

- 生成时间（UTC）：`2026-12-30T11:30:29+00:00`
- 数据：`notes/*.md`，共 60 题（问题集哈希 `099e33f2ee07…`）
- 嵌入后端：`offline` / `hash-embed-v1`（维度 256）
- 可离线复现：是（确定性哈希嵌入，不是真实语义模型）
- 固定参数：chunk_size=500, chunk_overlap=60, candidate_k=20, rrf_k=60, cutoff=4, distance=l2
- 索引配置指纹：`c55eebe80fc97ae3…`
- 命中定义：top-k 中存在 source==gold_file 且包含 gold_span 的 chunk 记 1，否则 0

## 结果汇总（60 题）

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 | 延迟均值 ms | 延迟 p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vector | 38/60 (63.3%) | 40/60 (66.7%) | 0.5361 | 0.5691 | 1.078 | 1.283 |
| bm25 | 54/60 (90.0%) | 56/60 (93.3%) | 0.8000 | 0.8340 | 0.387 | 0.525 |
| hybrid | 48/60 (80.0%) | 49/60 (81.7%) | 0.7069 | 0.7348 | 1.854 | 2.168 |
| hybrid+rerank | 50/60 (83.3%) | 51/60 (85.0%) | 0.7542 | 0.7786 | 16.835 | 18.555 |

## 分类型 Hit@4

| 检索组 | keyword | semantic | both |
| --- | ---: | ---: | ---: |
| vector | 19/28 | 11/19 | 10/13 |
| bm25 | 28/28 | 16/19 | 12/13 |
| hybrid | 25/28 | 12/19 | 12/13 |
| hybrid+rerank | 27/28 | 12/19 | 12/13 |

## Hit@4 未命中题号

- `vector`：q08, q09, q11, q12, q14, q17, q18, q25, q26, q28, q36, q38, q41, q43, q45, q50, q53, q54, q55, q60
- `bm25`：q08, q12, q14, q25
- `hybrid`：q08, q09, q11, q12, q14, q25, q26, q38, q43, q55, q60
- `hybrid+rerank`：q08, q09, q10, q12, q14, q18, q25, q26, q43

## 旧材料口径核对（简历 vs 深挖讲义）

历史归档文件逐题重算（仅读取历史结果行，不修改题集/标准答案）：

- `eval/baseline_30_k3.json`：Hit@3 = 24/30，与文件汇总一致：是
- `eval/baseline_30_k4.json`：Hit@4 = 25/30，与文件汇总一致：是
- `eval/hybrid_30_k3.json`：Hit@3 = 25/30，与文件汇总一致：是
- `eval/hybrid_30_k4.json`：Hit@4 = 27/30，与文件汇总一致：是

- 简历「Hit@4 25/30 → 27/30」对应：纯向量 k=4 → 混合 RRF k=4。
- 深挖讲义「Hit@3 24/30 → 25/30」对应：纯向量 k=3 → 混合 RRF k=3。
- 两条口径不是同一 cutoff 下的冲突，历史归档文件内部均可重算一致；但历史数字来自旧 provider 嵌入运行，本次运行为离线确定性哈希嵌入（未调用真实 provider），且题集为 60 题，**旧 provider 数字当前未复现**；未倒推或修改 `gold_span`。

当前后端下旧 30 题子集（仅旧 30 题（q01-q30）子集在当前后端的评测结果，用于口径对照，不是旧 provider 结果复现）：

| 检索组 | Hit@3 | Hit@4 | MRR@4 | nDCG@4 |
| --- | ---: | ---: | ---: | ---: |
| vector | 19/30 | 20/30 | 0.5472 | 0.5774 |
| bm25 | 24/30 | 26/30 | 0.7500 | 0.7787 |
| hybrid | 22/30 | 23/30 | 0.7028 | 0.7187 |
| hybrid+rerank | 21/30 | 22/30 | 0.6917 | 0.7021 |

## 未验证边界与复现说明

- 离线结果仅验证当前代码、切块、索引与检索链路的可复现性；确定性哈希嵌入不是语义模型，不能代表真实 provider 的语义检索强弱。
- 真实 provider 结果需要在具备凭据的环境中运行 `python eval/run_eval.py --backend provider` 复核；本次未验证。
- 延迟是本机单线程、单题查询耗时（不含索引构建与预热）；不同机器/网络/provider 延迟不可直接比较。
- 本评测只评估检索命中与排序指标，不评估生成答案正确性、忠实度、引用准确率或端到端问答质量。
- 复现命令（Windows / Linux 均可，Windows 用 `.venv\Scripts\python.exe`，Linux CI 用 `.venv/bin/python`）：

```bash
python eval/run_eval.py --backend offline --out eval/results/offline_eval.json --report eval/REPORT.md
```
