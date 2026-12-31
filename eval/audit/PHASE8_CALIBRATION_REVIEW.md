# 第八阶段校准集 owner 原文对照抽检清单（待人工抽检）

说明：以下 54 对由 worker 基于 notes 原文构造（`machine_reviewed`），
owner 尚未抽检。每一行可直接打开对应笔记、定位 span、核对期望状态与理由。
conflict 类为明确标注的合成探针（两块证据本文内互斥），非 notes 原生冲突。

| id | 类别 | 期望状态 | 子问题 | notes 定位（文件+span） | 理由 |
| --- | --- | --- | --- | --- | --- |
| cal-d01 | direct_answer | supported | BM25 的 k1 参数默认值是多少？ | 检索算法.md：「典型取值范围 1.2 到 2.0，默认值 1.5」 | span 直接给出默认值 1.5。 |
| cal-d02 | direct_answer | supported | BM25 的 b 参数在折中取值时是多少？ | 检索算法.md：「b = 0.75 是折中」 | span 直接给出折中取值 0.75。 |
| cal-d03 | direct_answer | supported | RRF 公式中 k 的论文经验值是多少？ | 检索算法.md：「k 是平滑参数，论文里的经验值是 60」 | span 直接给出论文经验值 60。 |
| cal-d04 | direct_answer | supported | 本项目改造方案中向量召回的 top K 是多少？ | 检索算法.md：「向量召回 top 20」 | span 直接给出向量召回 top 20。 |
| cal-d05 | direct_answer | supported | 本项目改造方案中 BM25 召回的 top K 是多少？ | 检索算法.md：「BM25 召回 top 20」 | span 直接给出 BM25 召回 top 20。 |
| cal-d06 | direct_answer | supported | 本项目混合检索融合后取前几条拼进 context？ | 检索算法.md：「取融合后前 3 条拼进 context」 | span 直接给出融合后取前 3 条。 |
| cal-d07 | direct_answer | supported | HNSW 的 construction_ef 默认值是多少？ | Chroma与向量库.md：「建索引时的候选队列长度，越大索引质量越高、建库越慢 | 100」 | 表格行直接给出 construction_ef 默认值 100。 |
| cal-d08 | direct_answer | supported | HNSW 的 M 参数默认值是多少？ | Chroma与向量库.md：「越大图越密，召回越高、内存越大 | 16」 | 表格行直接给出 M 默认值 16。 |
| cal-d09 | direct_answer | supported | HNSW 的 search_ef 默认值是多少？ | Chroma与向量库.md：「查询时的候选队列长度，越大越准越慢 | 10 左右」 | 表格行直接给出 search_ef 默认值 10 左右。 |
| cal-d10 | direct_answer | supported | 笔记列出的 embedding 常见维度有哪些？ | Chroma与向量库.md：「常见有 768、1024、1536、3072 等」 | span 直接列出常见维度。 |
| cal-d11 | direct_answer | supported | 一百万条 1024 维 float32 向量的存储量级估算是多少？ | Chroma与向量库.md：「一百万条 × 1024 维 × 4 字节（float32）≈ 4 GB」 | span 直接给出约 4 GB 的估算。 |
| cal-d12 | direct_answer | supported | Chroma 创建 collection 时默认距离函数是什么？ | Chroma与向量库.md：「默认距离函数是 L2（欧氏距离的平方）」 | span 直接给出默认距离函数 L2。 |
| cal-d13 | direct_answer | supported | Chroma 返回的 distance 数值越小，代表相似度如何变化？ | Chroma与向量库.md：「数值越小越相似」 | span 直接说明数值越小越相似。 |
| cal-d14 | direct_answer | supported | 两阶段检索的召回阶段从全量语料捞多少条候选？ | 检索算法.md：「召回阶段用 Bi-Encoder 和 BM25 快速从全量语料里捞 100 条候选」 | span 直接给出召回 100 条候选。 |
| cal-d15 | direct_answer | supported | Hit@K 和 Recall@K 一句话区别是什么？ | RAG评估.md：「Hit@K 回答“有没有找到”，Recall@K 回答“找到的比例”」 | span 直接给出两者的区分。 |
| cal-g01 | generalized_no_concrete | missing | 本项目实测中 BM25 的分数最大值是多少？ | 检索算法.md：「BM25 的分数没有上界，可能到十几」 | span 只说没有上界、可能到十几，是泛化上界而非本项目实测最大值。 |
| cal-g02 | generalized_no_concrete | missing | embedding 模型的输出维度上限是多少维？ | Chroma与向量库.md：「常见有 768、1024、1536、3072 等」 | span 只列常见维度示例（带“等”），未给出任何上限。 |
| cal-g03 | generalized_no_concrete | missing | 本项目 Chroma 集合里实际有多少条文档？ | Chroma与向量库.md：「当前文档数 | 通过 `collection.count()` 查看」 | span 只给出查看方法，没有实际数值。 |
| cal-g04 | generalized_no_concrete | missing | 本项目 HNSW 查询的实测延迟是多少毫秒？ | Chroma与向量库.md：「复杂度接近 O(log N)」 | span 只给出复杂度量级，没有任何毫秒数值。 |
| cal-g05 | generalized_no_concrete | missing | 本项目部署的 Cross-Encoder 实际对多少个候选逐一打分？ | 检索算法.md：「每个“查询-文档”对都要跑一次前向计算」 | span 只描述逐对计算的机制，未给出本项目候选数。 |
| cal-g06 | generalized_no_concrete | missing | 本项目 BM25 建索引的实测耗时是多少毫秒？ | 检索算法.md：「建索引只要几百毫秒」 | span 只说几百毫秒量级，是泛化范围而非实测值。 |
| cal-g07 | generalized_no_concrete | missing | 本项目启动时 jieba 切分的实测耗时是多少毫秒？ | 检索算法.md：「启动时用 jieba 切一遍，几百毫秒」 | span 只说几百毫秒量级，是泛化范围而非实测值。 |
| cal-g08 | generalized_no_concrete | missing | embedding 维度翻倍时存储成本增加的百分比是多少？ | Chroma与向量库.md：「存储和计算成本线性上升」 | span 只说线性上升，未给出任何百分比。 |
| cal-g09 | generalized_no_concrete | missing | 本项目生产环境最终喂给模型的 top_k 配置值是多少？ | Chroma与向量库.md：「最终喂给模型的 top_k 应该小，比如 3 到 5」 | span 是“比如 3 到 5”的建议范围，不是本项目生产配置值。 |
| cal-w01 | wrong_number | missing | 本项目 RRF 融合时 k 的实际取值是多少？ | 检索算法.md：「k 是平滑参数，论文里的经验值是 60」 | span 数值 60 是论文经验值，范围不是本项目实际取值。 |
| cal-w02 | wrong_number | missing | BM25 的 b 参数默认值是多少？ | 检索算法.md：「典型取值范围 1.2 到 2.0，默认值 1.5」 | span 数值是 k1 的默认值，槽位不对应（问的是 b）。 |
| cal-w03 | wrong_number | missing | HNSW 的 search_ef 默认值是多少？ | Chroma与向量库.md：「建索引时的候选队列长度，越大索引质量越高、建库越慢 | 100」 | span 数值 100 是 construction_ef，不是 search_ef。 |
| cal-w04 | wrong_number | missing | HNSW 的 construction_ef 默认值是多少？ | Chroma与向量库.md：「查询时的候选队列长度，越大越准越慢 | 10 左右」 | span 数值 10 是 search_ef，不是 construction_ef。 |
| cal-w05 | wrong_number | missing | 评测示例中 top 3 里命中了几道题？ | Chroma与向量库.md：「最终喂给模型的 top_k 应该小，比如 3 到 5」 | span 的 3 到 5 是 top_k 建议范围，与示例命中题数无关。 |
| cal-w06 | wrong_number | missing | 笔记所列 embedding 常见维度中最小的是多少？ | Chroma与向量库.md：「一百万条 × 1024 维 × 4 字节（float32）≈ 4 GB」 | span 的 1024 只是一次存储估算的示例，并非“常见维度最小值”。 |
| cal-w07 | wrong_number | missing | 两阶段检索中重排阶段取几条给大模型？ | 检索算法.md：「向量召回 top 20」 | span 的 20 是向量召回数，不是重排后取条数。 |
| cal-w08 | wrong_number | missing | 召回阶段中 BM25 召回的 top K 是多少？ | 检索算法.md：「召回阶段用 Bi-Encoder 和 BM25 快速从全量语料里捞 100 条候选」 | span 的 100 是全量候选池总数，不是 BM25 的 top K。 |
| cal-w09 | wrong_number | missing | RRF 中 k = 0 时排名第 2 的文档得多少分？ | 检索算法.md：「k = 60 时，第 1 名得 1/61，第 2 名得 1/62」 | span 是 k=60 的情形，数值不对应所问 k=0 范围。 |
| cal-e01 | wrong_entity_scope | missing | EphemeralClient 的默认 path 参数是什么？ | Chroma与向量库.md：「`PersistentClient(path="./chroma_db")` 创建的是持久化客户端」 | span 是 PersistentClient 的 path，实体不对应（所问为 EphemeralClient）。 |
| cal-e02 | wrong_entity_scope | missing | Bi-Encoder 的查询编码器是否同时看到文档的每一个词？ | 检索算法.md：「因为它同时看到了查询和文档的每一个词，能做真正的词级交互」 | span 描述的是 Cross-Encoder（双塔对比语境），不是 Bi-Encoder。 |
| cal-e03 | wrong_entity_scope | missing | collection 已创建后把 hnsw:space 改成 cosine 该怎么操作？ | Chroma与向量库.md：「必须在创建 collection 时指定 `{"hnsw:space": "cosine"}`，之后不能改」 | span 明说创建时指定、之后不能改，所问的创建后改法不存在于 span。 |
| cal-e04 | wrong_entity_scope | missing | 本项目笔记 collection 的名称是什么？ | Chroma与向量库.md：「比如 `notes_v1`、`notes_v2`、`code_docs`」 | span 给的是多个 collection 的例子，不是本项目笔记 collection 的名称。 |
| cal-e05 | wrong_entity_scope | missing | PersistentClient 的数据在进程结束后会怎么样？ | Chroma与向量库.md：「`EphemeralClient()` 创建的是内存客户端，进程结束数据就没了」 | span 描述的是 EphemeralClient，实体不对应所问的 PersistentClient。 |
| cal-e06 | wrong_entity_scope | missing | 欧氏距离平方的取值范围是多少？ | Chroma与向量库.md：「取值范围是 -1 到 1。1 表示方向完全一致，0 表示正交无关，-1 表示方向相反」 | span 的 -1 到 1 是余弦相似度的值域（1 一致、0 正交），不是欧氏距离平方的范围。 |
| cal-e07 | wrong_entity_scope | missing | BM25 对同义词的处理能力如何？ | 检索算法.md：「理解同义改写、跨语言、语义近似」 | span 是稠密检索（Bi-Encoder）的优点，实体不对应所问的 BM25。 |
| cal-e08 | wrong_entity_scope | missing | Chroma 的 distance 越大是否越相似？ | Chroma与向量库.md：「数值越小越相似」 | span 明说越小越相似，与所问“越大越相似”方向相反。 |
| cal-e09 | wrong_entity_scope | missing | top_k 太大时正确内容可能排在第几位被丢掉？ | Chroma与向量库.md：「top_k 太小：正确内容可能排在第 4 位，直接被丢掉」 | span 是 top_k 太小的情形，范围与所问相反。 |
| cal-m01 | missing | missing | 本项目的评测集一共有多少道题？ | RAG评估.md：「评测文件放在 `eval/questions.json`，每题五个字段」 | span 只说文件与每题字段数，未给出题目总数。 |
| cal-m02 | missing | missing | 运行一次 RAGAS 评测需要多少费用？ | RAG评估.md：「需要 LLM 当裁判，因此有成本和网络依赖」 | span 只说有成本，没有任何费用数值。 |
| cal-m03 | missing | missing | LangGraph Studio 的访问端口是多少？ | LangGraph补充.md：「在LangGraph Studio中通过可视化原型快速迭代」 | span 只提可在 LangGraph Studio 中迭代，未给出端口。 |
| cal-m04 | missing | missing | 混合检索中 EnsembleRetriever 给 BM25 的权重比例是多少？ | 随手记.md：「bm25结果占总数的比重是多少？」 | span 是随手记里的问题句本身，未给出权重比例数值。 |
| cal-m05 | missing | missing | Chroma 的安装命令是什么？ | Chroma与向量库.md：「`persist_directory` 指定数据落盘的目录」 | span 只讲 persist_directory 落盘目录，与安装命令无关。 |
| cal-m06 | missing | missing | BM25 的 k1 调大到多少时应该停止？ | 检索算法.md：「k1 越大，词频从 1 次涨到 5 次带来的收益越持续」 | span 只讲收益持续，未给出停止调大的数值。 |
| cal-c01 | conflict | conflict | HNSW 的 M 参数默认值是多少？ | 合成探针：「Chroma HNSW 的 M 参数默认值为 16。 / Chroma HNSW 的 M 参数默认值为 32。」 | 合成冲突探针（非 notes 原生）：两块证据同槽位同范围给出互斥数值 16 与 32。 |
| cal-c02 | conflict | conflict | Chroma 创建 collection 时默认距离函数是什么？ | 合成探针：「Chroma 创建 collection 时默认距离函数是 L2。 / Chroma 创建 collection 时默认距离函数是 cosine。」 | 合成冲突探针（非 notes 原生）：两块证据同槽位给出互斥的默认距离函数。 |
| cal-c03 | conflict | conflict | 最终喂给模型的 top_k 取值是多少？ | 合成探针：「最终喂给模型的 top_k 取 3。 / 最终喂给模型的 top_k 取 5。」 | 合成冲突探针（非 notes 原生）：两块证据同槽位同范围给出互斥数值 3 与 5。 |
| cal-c04 | conflict | conflict | 本项目 embedding 模型的输出维度是多少？ | 合成探针：「本项目 embedding 模型的输出维度是 512。 / 本项目 embedding 模型的输出维度是 1024。」 | 合成冲突探针（非 notes 原生）：两块证据同槽位同范围给出互斥数值 512 与 1024。 |
| cal-c05 | conflict | conflict | 本项目 RRF 融合时 k 的取值为多少？ | 合成探针：「本项目 RRF 融合时 k 的取值为 60。 / 本项目 RRF 融合时 k 的取值为 3。」 | 合成冲突探针（非 notes 原生）：两块证据同槽位同范围给出互斥数值 60 与 3。 |
| cal-c06 | conflict | conflict | 笔记中字符文本分割器的块大小是多少字符？ | 合成探针：「字符文本分割器的块大小设置为 300 个字符。 / 字符文本分割器的块大小设置为 500 个字符。」 | 合成冲突探针（非 notes 原生）：两块证据同槽位给出互斥数值 300 与 500。 |
