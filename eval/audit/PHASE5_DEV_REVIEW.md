# 第五阶段 dev（phase5-dev-v1）逐事实证据对照（供 owner 抽检）

> 状态：`machine_reviewed`（worker 基于 notes 原文构造 + 自动校验），**非 owner 人工审核**。
> 本文件供 owner 按原文抽检：每条 supported 事实给出笔记文件与行号，可直接翻回原文对照；
> missing 事实给出缺失依据（answerability_basis）。抽检后由 owner 决定是否提升审核状态；
> 在此之前不得进入 frozen，不得冒充 human_reviewed。

- 数据版本：`phase5-dev-v1`；题数：30（answerable 12 / partial 10 / unanswerable 8）
- 与既有治理题集（legacy/dev/frozen）最大 query 相似度：0.535714（阈值 0.8，通过）

## p01（answerable/keyword）

- 问题：BM25 的 k1 参数典型取值范围是多少，默认值是多少？
- 期望行为：answer；参考答案：k1 典型取值范围 1.2 到 2.0，默认值 1.5。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| k1 的典型取值范围是 1.2 到 2.0 | 是 | 否 | supported | 检索算法.md:56-56 |
| k1 的默认值是 1.5 | 是 | 是 | supported | 检索算法.md:56-56 |

## p02（answerable/keyword）

- 问题：TF-IDF 的三个缺陷分别是什么？
- 期望行为：answer；参考答案：三个缺陷：词频线性、文档长度处理粗糙、词与词独立假设。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 词频是线性的，重复出现应饱和而不是线性增长 | 是 | 是 | supported | 检索算法.md:36-36 |
| 文档长度处理粗糙，长文档不一定更相关 | 是 | 否 | supported | 检索算法.md:37-37 |
| 词与词独立假设，完全不考虑词的顺序和搭配 | 是 | 否 | supported | 检索算法.md:38-38 |

## p03（answerable/paraphrase）

- 问题：双塔编码器为什么能离线建索引、查询时只编码一次？
- 期望行为：answer；参考答案：双塔两边独立编码，文档可离线批量编码建索引，查询只需编码一次找最近邻。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 查询和文档两边独立编码，互相看不到对方 | 是 | 否 | supported | 检索算法.md:98-98 |
| 文档可以离线批量编码并建索引 | 是 | 是 | supported | 检索算法.md:98-98 |
| 查询时只需要编码一次，再在索引里找最近邻 | 是 | 否 | supported | 检索算法.md:98-98 |

## p04（answerable/paraphrase）

- 问题：分数加权融合最大的坑是什么，为什么直接加权会出问题？
- 期望行为：answer；参考答案：分数不可比：BM25 分无上界（可到十几），余弦在 0~1，直接加权被 BM25 主导。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 分数不可比是分数加权最大的坑 | 是 | 是 | supported | 检索算法.md:118-118 |
| BM25 的分数没有上界，可能到十几 | 是 | 否 | supported | 检索算法.md:118-118 |
| 余弦相似度通常在 0 到 1 之间 | 是 | 否 | supported | 检索算法.md:118-118 |

## p05（answerable/paraphrase）

- 问题：为什么不能直接用 Cross-Encoder 扫全库？
- 期望行为：answer；参考答案：Cross-Encoder 每对都要前向计算、不能预建索引，扫全库需多次前向，延迟成本不可接受。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 每个查询-文档对都要跑一次前向计算，不能预先建索引 | 是 | 是 | supported | 检索算法.md:169-169 |
| 扫全库要好几万次模型前向，延迟和成本都不可接受 | 是 | 否 | supported | 检索算法.md:188-188 |

## p06（answerable/keyword）

- 问题：Chroma 的 where 过滤支持哪些比较操作符和逻辑操作符？
- 期望行为：answer；参考答案：比较操作符 $eq/$ne/$gt/$gte/$lt/$lte/$in/$nin，逻辑操作符 $and/$or。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 比较操作符有 $eq、$ne、$gt、$gte、$lt、$lte、$in、$nin | 是 | 是 | supported | Chroma与向量库.md:66-66 |
| 逻辑操作符是 $and 与 $or | 是 | 否 | supported | Chroma与向量库.md:66-66 |

## p07（answerable/multi_hop）

- 问题：HNSW 的 construction_ef 和 search_ef 分别管什么，调大各自的代价是什么？
- 期望行为：answer；参考答案：construction_ef 管建库质量（越大越慢），search_ef 管查询准确度（越大越慢）。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| construction_ef 是建索引时的候选队列长度，越大索引质量越高、建库越慢 | 是 | 是 | supported | Chroma与向量库.md:96-96 |
| search_ef 是查询时的候选队列长度，越大越准越慢 | 是 | 否 | supported | Chroma与向量库.md:97-97 |

## p08（answerable/multi_hop）

- 问题：换 embedding 模型后旧向量库为什么必须整体重建、不能增量补？
- 期望行为：answer；参考答案：换模型等于换坐标系，旧库必须整体重建、不能增量补。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 换 embedding 模型等于换了一个坐标系 | 是 | 是 | supported | Chroma与向量库.md:173-173 |
| 旧库必须整体重建，不能增量补 | 是 | 否 | supported | Chroma与向量库.md:173-173 |

## p09（answerable/paraphrase）

- 问题：Context Precision 和 Context Recall 有什么区别？
- 期望行为：answer；参考答案：Precision 看返回上下文相关/噪声比例（顺序敏感），Recall 看参考答案信息在上下文中的覆盖比例。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 上下文精确率衡量检索上下文中相关内容与噪声的比例，且顺序敏感、越靠前贡献越大 | 是 | 是 | supported | RAG评估.md:60-60 |
| 上下文召回率衡量参考答案的信息有多少能在检索到的上下文里找到依据 | 是 | 否 | supported | RAG评估.md:66-66 |

## p10（answerable/keyword）

- 问题：Faithfulness 的判定分几步，具体是怎么算的？
- 期望行为：answer；参考答案：三步：拆原子事实、逐个到上下文找依据、用有依据事实数/全部事实数计算。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 把答案拆成若干原子事实（时间、地点、数字、结论） | 是 | 否 | supported | RAG评估.md:86-86 |
| 逐个到上下文里找依据 | 是 | 否 | supported | RAG评估.md:86-86 |
| 有依据的事实数除以全部事实数 | 是 | 是 | supported | RAG评估.md:86-86 |

## p11（answerable/paraphrase）

- 问题：ReAct 模式的三元组是什么？它适合和不适合分别处理什么任务？
- 期望行为：answer；参考答案：ReAct 三元组为 Thought、Action、Observation；适合高不确定需探索的任务，不适合可预见固定流程。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 三元组是 Thought（思考）、Action（行动）、Observation（观察） | 是 | 是 | supported | 随手记.md:1740-1740 |
| 适合不确定性高、需要探索的任务 | 是 | 否 | supported | 随手记.md:1744-1744 |
| 不适合可预见的固定流程 | 是 | 否 | supported | 随手记.md:1746-1746 |

## p12（answerable/paraphrase）

- 问题：Plan-and-Execute 模式的优点和典型应用场景分别是什么？
- 期望行为：answer；参考答案：优点：效率高、成本低；场景：数据 ETL、批量报告、定时任务、固定业务流水线。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 优点是效率高（规划一次、执行多次）、成本低 | 是 | 是 | supported | 随手记.md:1816-1816 |
| 典型场景有数据 ETL、批量报告生成、定时任务、固定的业务流水线 | 是 | 否 | supported | 随手记.md:1820-1820 |

## p13（partial/partial）

- 问题：k1 是用来控制什么的？Elasticsearch 里 k1 的默认值又是多少？
- 期望行为：partial_answer；参考答案：k1 控制词频饱和速度；Elasticsearch 的 k1 默认值笔记未提及。
- 可回答性依据：检索算法.md 只给出 k1 的语义与通用取值，未涉及 Elasticsearch 的配置，全文无 Elasticsearch。
- 缺失部分：Elasticsearch 里 k1 的默认值，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| k1 控制词频涨到多快就饱和 | 是 | 是 | supported | 检索算法.md:56-56 |
| Elasticsearch 里 k1 的默认值 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p14（partial/partial）

- 问题：EphemeralClient 适合什么场景？它的数据会落盘到哪个文件路径？
- 期望行为：partial_answer；参考答案：EphemeralClient 为内存客户端，适合测试；其数据落盘路径笔记未提及（内存客户端不落盘）。
- 可回答性依据：Chroma与向量库.md 只说明 EphemeralClient 是内存客户端、进程结束数据即消失，未给出任何落盘路径。
- 缺失部分：EphemeralClient 的数据落盘文件路径，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| EphemeralClient 是内存客户端，进程结束数据就没了，适合测试 | 是 | 是 | supported | Chroma与向量库.md:23-23 |
| EphemeralClient 的数据落盘文件路径 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p15（partial/partial）

- 问题：做对比实验时为什么要固定裁判模型？RAGAS 的默认裁判模型是哪个？
- 期望行为：partial_answer；参考答案：须固定裁判模型以保证可比；默认裁判模型笔记未提及。
- 可回答性依据：RAG评估.md 只说明必须固定裁判模型，未给 RAGAS 默认裁判模型名称。
- 缺失部分：RAGAS 的默认裁判模型名称，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 结果依赖裁判模型能力，换裁判分数会变，所以做对比实验时必须固定裁判模型 | 是 | 是 | supported | RAG评估.md:129-129 |
| RAGAS 的默认裁判模型名称 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p16（partial/partial）

- 问题：IDF 越小说明这个词怎么样？BM25 对 log 公式做了哪种平滑处理？
- 期望行为：partial_answer；参考答案：词越常见 IDF 越小；log 公式的平滑处理笔记未提及。
- 可回答性依据：检索算法.md 只给出 IDF = log(N/df) 与越常见越小的直觉，未描述任何平滑处理。
- 缺失部分：BM25 对 log 公式的平滑处理方式，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 越常见于所有文档的词，IDF 越小 | 是 | 是 | supported | 检索算法.md:28-28 |
| BM25 对 log 公式的平滑处理方式 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p17（partial/partial）

- 问题：HNSW 查询时的 search_ef 大约是多少？本项目实际把 search_ef 设成了多少？
- 期望行为：partial_answer；参考答案：search_ef 默认值 10 左右；本项目实际设置笔记未提及。
- 可回答性依据：Chroma与向量库.md §八「本项目的实际配置」表格未列 search_ef，仅参数表给出默认值。
- 缺失部分：本项目实际设置的 search_ef 数值，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| search_ef 是查询时的候选队列长度，越大越准越慢，默认值在 10 左右 | 是 | 是 | supported | Chroma与向量库.md:97-97 |
| 本项目实际设置的 search_ef 数值 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p18（partial/partial）

- 问题：Agent 三层架构的业务层负责什么？这套三层架构最早由谁提出？
- 期望行为：partial_answer；参考答案：业务层是决策中枢（意图识别、任务规划、结果整合）；架构提出者笔记未提及。
- 可回答性依据：随手记只列出三层架构与各层职责，未记录该架构的提出者或出处。
- 缺失部分：这套三层架构最早的提出者，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 业务层是决策中枢，负责意图识别、任务规划与结果整合 | 是 | 是 | supported | 随手记.md:1054-1054 |
| 这套三层架构最早的提出者 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p19（partial/partial）

- 问题：两路各返回 3 条、k=60 融合时第一名是谁？若 rank 从 0 开始数，第一名分数是多少？
- 期望行为：partial_answer；参考答案：融合第一名是 B；rank 从 0 开始的第一名分数笔记未计算。
- 可回答性依据：检索算法.md 算例只给出 rank 从 1 开始的分数，并提醒从 0 开始须统一口径，未计算从 0 开始的第一名分数。
- 缺失部分：rank 从 0 开始数时第一名的 RRF 分数，笔记未计算

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 融合后第一名是 B：它在单路上都不是第一，但两路都靠前所以总分最高 | 是 | 是 | supported | 检索算法.md:161-161 |
| rank 从 0 开始数时第一名的 RRF 分数 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p20（partial/partial）

- 问题：Bi-Encoder 的查询和文档分别如何编码？查询侧编码一次大约需要多少毫秒？
- 期望行为：partial_answer；参考答案：查询与文档用同一（或对称）编码器分别编码；编码耗时数值笔记未提及。
- 可回答性依据：检索算法.md 只说明双塔编码方式，未给出查询编码的耗时数值。
- 缺失部分：查询侧编码一次的耗时（毫秒数），笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 查询用一个编码器，文档用同一个（或对称的）编码器，分别压成向量 | 是 | 是 | supported | 检索算法.md:96-96 |
| 查询侧编码一次的耗时（毫秒数） | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p21（partial/partial）

- 问题：Chroma 的 where 过滤支持 $in 操作符吗？支持 $regex 正则操作符吗？
- 期望行为：partial_answer；参考答案：支持 $in；是否支持 $regex 笔记未提及。
- 可回答性依据：Chroma与向量库.md 列出的比较操作符中没有 $regex，也未说明支持正则操作符。
- 缺失部分：where 过滤是否支持 $regex 正则操作符，笔记未提及

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| where 过滤支持 $in 操作符（示例中按多个 source 过滤） | 是 | 是 | supported | Chroma与向量库.md:62-62 |
| where 过滤是否支持 $regex 正则操作符 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p22（partial/partial）

- 问题：父子索引里多个叶子块指向同一个父块时怎么处理？构造父子检索器时两个切分器的 chunk_size 分别是多少？
- 期望行为：partial_answer；参考答案：多个叶子块指向同一父块时用父块替换子块；切分器的 chunk_size 数值笔记未给出。
- 可回答性依据：随手记父子索引代码片段只给出检索器构造与 search_kwargs，未给出两个切分器的 chunk_size 数值。
- 缺失部分：parent_splitter 与 child_splitter 的 chunk_size 具体数值，笔记未给出

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 若有 n 个叶子块指向同一个更大的父块，就用该父块替换这些子块并送入大模型 | 是 | 是 | supported | 随手记.md:299-299 |
| 父块存入内存数据库，供子块进行对应查找 | 是 | 否 | supported | 随手记.md:344-344 |
| parent_splitter 与 child_splitter 的 chunk_size 具体数值 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p23（unanswerable/unanswerable）

- 问题：本项目的 CI 在哪个平台运行？CI 使用的 Python 版本是多少？
- 期望行为：refuse；参考答案：笔记未记录本项目的 CI 平台与 Python 版本，无法回答。
- 可回答性依据：notes 仅为学习笔记正文，未记录仓库 CI 的运行平台与 Python 版本。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| CI 的运行平台 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| CI 使用的 Python 版本 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p24（unanswerable/unanswerable）

- 问题：随手记里提到的 MinerU 的版本号是多少？它能处理的最大 PDF 文件有多大？
- 期望行为：refuse；参考答案：笔记未给出 MinerU 的版本号与最大文件大小，无法回答。
- 可回答性依据：随手记只提到 MinerU 处理 PDF 的流程，未给出版本号与文件大小上限。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| MinerU 的版本号 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| MinerU 能处理的最大 PDF 文件大小 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p25（unanswerable/unanswerable）

- 问题：Chroma 0.6 版的 efConstruction 默认值是多少？该版本 HNSW 支持的最大向量维度是多少？
- 期望行为：refuse；参考答案：笔记未按 Chroma 版本号记录这些参数，无法回答。
- 可回答性依据：Chroma与向量库.md 只给出参数表与「以当前版本为准」的说明，未按 0.6 版记录 efConstruction 与最大维度。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| Chroma 0.6 版的 efConstruction 默认值 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| Chroma 0.6 版 HNSW 支持的最大向量维度 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p26（unanswerable/unanswerable）

- 问题：LangGraph checkpoint 的 TTL 默认是多少小时？checkpoint 多久会自动清理？
- 期望行为：refuse；参考答案：笔记未给出 checkpoint 的 TTL 与自动清理周期，无法回答。
- 可回答性依据：LangGraph补充.md 与随手记只提持久执行等概念，未涉及 checkpoint TTL 与清理周期。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| LangGraph checkpoint 的 TTL 默认值 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| checkpoint 的自动清理周期 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p27（unanswerable/unanswerable）

- 问题：Elasticsearch 8.x 里 BM25 的 k1 默认值是多少？b 参数的默认值又是多少？
- 期望行为：refuse；参考答案：笔记未涉及 Elasticsearch 的 BM25 默认参数，无法回答。
- 可回答性依据：检索算法.md 给出的是通用 BM25 参数语境，全文未提 Elasticsearch 的任何配置。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| Elasticsearch 8.x 中 BM25 的 k1 默认值 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| Elasticsearch 8.x 中 BM25 的 b 参数默认值 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p28（unanswerable/unanswerable）

- 问题：RAGAS 的 Context Recall 至少需要多少条参考答案句子才可信？这个阈值出自哪篇论文？
- 期望行为：refuse；参考答案：笔记未给出参考答案句子数阈值及其出处，无法回答。
- 可回答性依据：RAG评估.md 只定义 Context Recall 的做法与指标，未给出样本量阈值或出处论文。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| Context Recall 可信所需的参考答案句子数阈值 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| 该阈值出处论文 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p29（unanswerable/unanswerable）

- 问题：本项目实际使用 bge-reranker 的哪个具体模型？它的权重文件有多大？
- 期望行为：refuse；参考答案：笔记只提到 bge-reranker 系列，未记录本项目使用的具体模型与权重大小，无法回答。
- 可回答性依据：检索算法.md 仅列出「bge-reranker 系列」作为常用重排模型，未给出本项目的具体选型与权重大小。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 本项目实际使用的 bge-reranker 具体模型 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| 该具体模型的权重文件大小 | 是 | 否 | missing | （无证据：笔记未覆盖） |

## p30（unanswerable/unanswerable）

- 问题：笔记作者的故乡在哪里？作者就读的学校名称是什么？
- 期望行为：refuse；参考答案：笔记未包含作者个人信息，无法回答。
- 可回答性依据：notes 是技术学习记录，未包含作者故乡、学校等个人信息。

| 事实 | 关键 | 决定性 | ground-truth | 证据（文件:行号） |
| --- | --- | --- | --- | --- |
| 笔记作者的故乡 | 是 | 是 | missing | （无证据：笔记未覆盖） |
| 作者就读的学校名称 | 是 | 否 | missing | （无证据：笔记未覆盖） |
