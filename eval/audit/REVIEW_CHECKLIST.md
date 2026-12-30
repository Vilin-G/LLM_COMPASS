# 题集人工复核清单（Owner Review Checklist）

- 数据版本：`phase2-governance-v1`（dataset_sha256 `958689276704afcf…`）
- 题目总数：92；legacy 60，dev 32，frozen 0
- 待 owner 人工确认（非 `human_reviewed`）：**92** 条（其中新候选 32 条；frozen 当前 0 条）
- **重要**：自动 schema/词面/引用校验只是 worker 自动检查，不等于 owner 人工审核。未经 owner 确认的候选不得标为 `human_reviewed`，也不得进入最终 frozen 指标。
- gold 溯源格式：`文件名:行号 :: 原文片段`；所有片段均已由脚本检查必须逐字出现在 notes 原文中。

## A. 新候选（review_status: `review_pending`，split: `dev`）

| id | query | 建议类型 query_type | 建议 answerability | 建议 gold / 原文溯源 | 依据（partial/unanswerable 必填） | review_status | owner 决定 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| c01 | 把控制重复次数收益的系数调低以后，同一个词出现十次和三次的得分还差很多吗？ | paraphrase | answerable | 检索算法.md:L58 :: 饱和越快，出现两三次之后再加次数几乎不涨分 | — | review_pending | 待填写 |
| c02 | 哪种经典排序方法落地时既不用显卡也不依赖外部向量接口，建索引还快、结果能解释？ | paraphrase | answerable | 检索算法.md:L90 :: 不需要 GPU，不需要 embedding 接口，建索引只要几百毫秒，结果可解释，精确词命中强 | — | review_pending | 待填写 |
| c03 | 把查询和文档拼成一个输入逐对打分的结构，和两边分开编码再比向量相比，准确度如何？ | paraphrase | answerable | 检索算法.md:L169 :: 精度远高于双塔 | — | review_pending | 待填写 |
| c04 | 往向量库记录里附带过滤信息时，能不能塞进字典或列表？ | paraphrase | answerable | Chroma与向量库.md:L76 :: metadata 的值必须是标量（字符串、数字、布尔），不能是嵌套对象或对象数组。 | — | review_pending | 待填写 |
| c05 | 没给某个状态字段声明合并函数时，后来收到的内容会怎样处理原来的内容？ | paraphrase | answerable | 随手记.md:L1235 :: 新的值直接更新/覆盖旧的值。 | — | review_pending | 待填写 |
| c06 | 做分层检索时，小片段和被替换的大段落分别放在哪类存储里？ | paraphrase | answerable | 随手记.md:L344 :: 文档子块存储在向量数据库中用于对用户问题进行对比；文档父块则存储在内存数据库中，用于子块进行对应查找。 | — | review_pending | 待填写 |
| c07 | 评估生成结果是否切题、有没有直截了当回应用户最初那句话时，指的是哪项关注点？ | paraphrase | answerable | RAG评估.md:L94 :: 答案相关性衡量“答案是否直接回答了用户的问题”，它不关心答案对不对，只关心跑题没有。 | — | review_pending | 待填写 |
| c08 | 检查引用是否可靠时，小项目最省事的人工做法遵循哪条核对原则？ | paraphrase | answerable | RAG评估.md:L110 :: 小项目可以人工抽检，规则是“每一条引用，翻回原文必须能找到对应句子”。 | — | review_pending | 待填写 |
| c09 | 把 BM25 的长度归一设为完全按长度归一，同时让 Chroma 使用余弦距离，这两个设置各是什么、分别要在什么时候确定？ | multi_hop | answerable | 检索算法.md:L68 :: b = 1 时完全按长度归一，长文档的优势被彻底抹平。<br>Chroma与向量库.md:L139 :: 如果要用余弦，必须在创建 collection 时指定 `{"hnsw:space": "cosine"}`，之后不能改。 | — | review_pending | 待填写 |
| c10 | 同一个 collection 里的向量有哪些一致性要求，违反时分别会发生什么？ | multi_hop | answerable | Chroma与向量库.md:L171 :: 同一个 collection 内所有向量维度必须一致，否则写入直接报错。<br>Chroma与向量库.md:L172 :: 查询向量和库内向量必须来自同一个模型，混用不同模型的向量，检索结果毫无意义。 | — | review_pending | 待填写 |
| c11 | BM25 的两个旋钮分别解决什么偏差：文档长短影响得分、词频无限线性增长？ | multi_hop | answerable | 检索算法.md:L69 :: b = 0.75 是折中：承认长文档更容易命中，但对它做惩罚。<br>检索算法.md:L56 :: k1 控制“词频涨到多快就饱和”。 | — | review_pending | 待填写 |
| c12 | 检索阶段漏掉必要依据时，会怎样影响生成答案的完整性与忠实度？ | multi_hop | answerable | 随手记.md:L965 :: 检索器是生成器的基础：Context Recall 和 Context Precision 直接决定了输入给生成器的上下文质量。<br>随手记.md:L972 :: 如果上下文不完整（低 Context Recall），生成器可能因缺乏信息而无法给出完整或准确的答案（影响 Answer Relevancy），甚至可能被迫"猜测"（影响 Faithfulness）。 | — | review_pending | 待填写 |
| c13 | 人工评估和自动化评估各依赖什么、主要代价分别是什么？ | multi_hop | answerable | 随手记.md:L879 :: 人工智能是RAG评估的基础方法，通过邀请专家或人工评估员对RAG生成的结果进行质量评估。<br>随手记.md:L887 :: 自动化评估是当前RAG评估的主流和发展方向。通过利用大型语言模型和相关算法，自动化评估工具能够实现对RAG生成文本的质量评分，从而快速评估模型性能。 | — | review_pending | 待填写 |
| c14 | 为什么名次融合里，两路都靠前的中游文档可能比单路冠军更占优势？ | multi_hop | answerable | 检索算法.md:L140 :: k = 0 时，第 1 名得 1 分，第 2 名得 0.5 分，差距很悬殊，单一检索器的第一名会压倒性主导。<br>检索算法.md:L161 :: B 在单路上都不是第一，但两路都靠前，所以总分最高。这就是 RRF 想要的效果。 | — | review_pending | 待填写 |
| c15 | 两种编码结构在能否提前建索引和查询成本上有什么根本差别？ | multi_hop | answerable | 检索算法.md:L98 :: 叫“双塔”是因为两边独立编码，互相看不到对方。好处是文档可以离线批量编码并建索引，查询时只需要编码一次，再在索引里找最近邻。<br>检索算法.md:L188 :: 为什么不能直接用 Cross-Encoder 扫全库：10 万字料 × 500 字文档 = 好几万次模型前向，延迟和成本都不可接受。 | — | review_pending | 待填写 |
| c16 | 项目在落地混合检索时，为什么 BM25 索引放在内存而不是落盘，以及分词结果要和什么一一对应？ | multi_hop | answerable | 检索算法.md:L205 :: BM25 索引不落盘。语料只有几十 KB，启动时用 jieba 切一遍，几百毫秒，放在内存里和 graph 一起传即可。落盘会引入版本同步问题，收益为零。<br>检索算法.md:L206 :: 建 BM25 索引的分词结果要和切块结果一一对应，否则名次映射不到原始 Document。 | — | review_pending | 待填写 |
| c17 | LangGraph 的 checkpoint 持久化支持哪几种存储后端？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只在 LangGraph 补充中提到持久执行/可从上次中断处恢复，没有介绍 checkpoint 概念或任何存储后端选型；缺失部分：checkpoint 持久化支持的具体存储后端列表 | review_pending | 待填写 |
| c18 | 这个项目在 API 层使用的请求限流阈值是多少？ | unanswerable | unanswerable | （无 gold：不可回答） | notes/*.md 是学习笔记，未记录本项目 API 的限流阈值或 QPS 配额；不能从笔记内容推出具体数值；缺失部分：本项目 API 限流阈值/QPS | review_pending | 待填写 |
| c19 | Chroma 的 HNSW 索引支持哪些类型的 metadata 二级索引？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只说明 metadata filter 的 where 语法及 metadata 值必须是标量，没有讨论 metadata 二级索引类型；缺失部分：Chroma HNSW 的 metadata 索引类型列表 | review_pending | 待填写 |
| c20 | RAGAS 的 Faithfulness 评判默认调用哪个裁判模型、temperature 设多少？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只提到 RAGAS 需要 LLM 当裁判且评测时需固定裁判模型，没有给出默认裁判模型名称或 temperature 参数；缺失部分：默认裁判模型名称与 temperature 默认值 | review_pending | 待填写 |
| c21 | LangGraph 的人机协作在等待人工审批时，默认超时时间和重试策略是什么？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只说明人机协作可在执行中检查/修改智能体状态并融入人工监督，没有给出等待审批的超时时间或重试策略；缺失部分：人工审批等待默认超时与重试策略 | review_pending | 待填写 |
| c22 | 这个项目里 Qwen 模型的上下文窗口大小是多少 tokens？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只讨论文本切块常用 token 区间（128-512 等），没有记录本项目 Qwen 模型的上下文窗口大小；缺失部分：Qwen 模型上下文窗口 token 数 | review_pending | 待填写 |
| c23 | Chroma 的分布式部署模式支持哪些节点角色？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只介绍本地持久化客户端与内存客户端，没有提及 Chroma 分布式部署或节点角色；缺失部分：Chroma 分布式部署的节点角色 | review_pending | 待填写 |
| c24 | 这个项目的 Chroma 向量库在生产环境采用的备份与恢复策略是什么？ | unanswerable | unanswerable | （无 gold：不可回答） | 笔记只说明持久化目录位置及不要手动改/提交 git，没有给出生产备份、快照或恢复流程；缺失部分：生产环境 Chroma 备份与恢复策略 | review_pending | 待填写 |
| c25 | BM25 的 b 参数默认值是多少？如果我想在 Elasticsearch 里修改它，对应哪个配置项？ | partial | partial | 检索算法.md:L65 :: b 控制“文档长短对得分的影响有多大”，取值范围 0 到 1，默认值 0.75。 | notes 检索算法.md 明确给出 b 默认值 0.75，但全库没有 Elasticsearch 配置项相关内容；缺失部分：Elasticsearch 中 b 参数对应的配置项名称 | review_pending | 待填写 |
| c26 | Chroma 的 HNSW 索引里 M 参数控制什么、表里给的默认值是多少？如果只想调整已有 collection 的 M 而不重建向量，笔记里有没有操作步骤？ | partial | partial | Chroma与向量库.md:L95 :: M \| 每个节点的邻居数量，越大图越密，召回越高、内存越大 \| 16 | notes Chroma与向量库.md 给出 M 的作用与表格默认值 16，但未提供在线修改已有 collection 的 M 的步骤，且说明默认值随版本变化；缺失部分：不重建向量调整已有 collection M 的操作步骤 | review_pending | 待填写 |
| c27 | RAGAS 的 faithfulness 会把生成答案拆成原子事实逐一核对；如果上下文找不到依据，笔记里给出了计算 faithfulness 的显式公式或 LLM 调用次数吗？ | partial | partial | 随手记.md:L955 :: 将生成答案拆解为原子事实（如时间、地点、事件），逐一检查是否能在上下文中找到直接依据 | notes 随手记.md 描述原子事实拆分与上下文核对方法，但未给出 faithfulness 的显式公式/调用次数；缺失部分：Faithfulness 显式评分公式与 LLM 调用次数 | review_pending | 待填写 |
| c28 | 上下文压缩里第一种和第三种方案在是否调用大模型、成本速度上有什么区别？笔记里有没有给出它们在中文长文档上的实测延迟数据？ | partial | partial | 随手记.md:L556 :: 需要调用大语言模型，计算成本较高，并且处理速度相对较慢。<br>随手记.md:L609 :: 计算成本较低，处理速度较快，因为它主要是基于向量计算，而不需要调用大语言模型。 | notes 随手记.md 说明前两种需调用 LLM、EmbeddingsFilter 不需要且成本低速度快；未提供中文长文档实测延迟数据；缺失部分：中文长文档上各压缩方案的实测延迟/成本数据 | review_pending | 待填写 |
| c29 | 假设性问题索引会为每个块生成几个问题、用什么来检索？它使用的 prompt 模板具体长什么样？ | partial | partial | 随手记.md:L363 :: 让LLM为每个块生成3个假设性问题，并将这些问题以向量形式嵌入 | notes 随手记.md 明确 3 个假设性问题与向量形式嵌入，但没有具体 prompt 模板文本；缺失部分：生成假设性问题的 prompt 模板全文 | review_pending | 待填写 |
| c30 | LangGraph 的生产就绪部署依赖哪类基础设施？官方是否给出了所需的节点数量或资源配额？ | partial | partial | LangGraph补充.md:L9 :: 利用可扩展的基础设施，自信地部署复杂的智能体系统 | notes LangGraph补充.md 说明生产就绪部署使用可扩展基础设施，但没有节点数量/资源配额要求；缺失部分：生产就绪部署所需节点数量/资源配额 | review_pending | 待填写 |
| c31 | 元数据索引里 SelfQueryRetriever 的自查询机制怎么工作？它支持哪些大模型作为底层？ | partial | partial | 随手记.md:L377 :: 通过标签先对文档进行过滤<br>随手记.md:L379 :: 结合向量检索进一步定位到最相关的前 K 个知识块 | notes 随手记.md 说明元数据索引先按标签过滤再向量检索，并提到 SelfQueryRetriever，但没有支持的大模型清单；缺失部分：SelfQueryRetriever 支持的大模型列表 | review_pending | 待填写 |
| c32 | 问题分解（Decomposition）如何处理复杂问题？笔记里是否有它在真实用户请求上的效果对比或延迟数据？ | partial | partial | 随手记.md:L415 :: 问题分解（Decomposition）将复杂问题拆分为多个子问题，依次或同步解决所有子问题从而获取最终答案。 | notes 随手记.md 描述 Decomposition 的拆分与依次/同步解决思路，但未提供真实用户日志上的效果对比或延迟数据；缺失部分：真实用户请求上的效果对比或延迟数据 | review_pending | 待填写 |

## B. Legacy 60 题历史基线（review_status: `legacy_unreviewed`）

| id | query | 旧标签 legacy_type | 审计词面锚点提示 | 建议类型 query_type | 建议 answerability | 建议 gold / 原文溯源 | review_status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| q01 | BM25 里 k1 参数的默认值是多少，常见取值范围是多少？ | keyword | strong_lexical_anchor (coverage=0.38, entity=1) | keyword | answerable | 检索算法.md:L56 :: 典型取值范围 1.2 到 2.0，默认值 1.5 | legacy_unreviewed |
| q02 | BM25 的 b 参数默认值是多少，取值只能在什么范围内？ | keyword | strong_lexical_anchor (coverage=0.33, entity=1) | keyword | answerable | 检索算法.md:L65 :: 取值范围 0 到 1，默认值 0.75 | legacy_unreviewed |
| q03 | LangGraph 里 Reducer 的定义是什么？ | keyword | strong_lexical_anchor (coverage=0.33, entity=1) | keyword | answerable | 随手记.md:L1164 :: Reducer = State 字段的“更新/合并规则”。 | legacy_unreviewed |
| q04 | Chroma 默认使用哪种距离度量？ | keyword | strong_lexical_anchor (coverage=0.29, entity=1) | keyword | answerable | Chroma与向量库.md:L139 :: 默认距离函数是 L2（欧氏距离的平方） | legacy_unreviewed |
| q05 | Chroma 的 HNSW 索引里，M 参数控制什么，调大会带来什么变化？ | keyword | no_lexical_anchor (coverage=0.00, entity=0) | keyword | answerable | Chroma与向量库.md:L95 :: 每个节点的邻居数量，越大图越密，召回越高、内存越大 | legacy_unreviewed |
| q06 | RAGAS 的 Faithfulness（忠实度）是怎么算出来的？ | keyword | no_lexical_anchor (coverage=0.00, entity=0) | keyword | answerable | RAG评估.md:L86 :: 把答案拆成若干原子事实（时间、地点、数字、结论），逐个到上下文里找依据 | legacy_unreviewed |
| q07 | Context Precision（上下文精确率）为什么对检索结果的排序敏感？ | keyword | partial_lexical_anchor (coverage=0.10, entity=0) | keyword | answerable | RAG评估.md:L60 :: RAGAS 的定义是顺序敏感的：越靠前的相关块贡献越大 | legacy_unreviewed |
| q08 | 一种检索靠字面对得上，另一种靠意思接近，两边的结果怎么合成一个排名？ | semantic | no_lexical_anchor (coverage=0.00, entity=0) | paraphrase | answerable | 检索算法.md:L122 :: RRF 完全不用分数，只用名次 | legacy_unreviewed |
| q09 | 文章越长越容易因为凑巧命中关键词而拿到高分，BM25 用哪个旋钮压住这种偏向？ | semantic | no_lexical_anchor (coverage=0.00, entity=0) | paraphrase | answerable | 检索算法.md:L65 :: b 控制“文档长短对得分的影响有多大” | legacy_unreviewed |
| q10 | 换掉嵌入模型之后，为什么库里的旧数据不能继续用，非得重建？ | semantic | strong_lexical_anchor (coverage=0.23, entity=1) | paraphrase | answerable | Chroma与向量库.md:L173 :: 换 embedding 模型等于换了一个坐标系，旧库必须整体重建，不能增量补 | legacy_unreviewed |
| q11 | 怎么证明改了检索以后真的比原来好，而不是凭感觉觉得变好了？ | semantic | strong_lexical_anchor (coverage=0.25, entity=1) | paraphrase | answerable | RAG评估.md:L12 :: 需要一个量化手段判断是变好还是变坏，而不是凭感觉。 | legacy_unreviewed |
| q12 | 答案读起来很顺，但里面有些内容是模型自己编的，该用哪个指标识别出来？ | semantic | strong_lexical_anchor (coverage=0.07, entity=1) | paraphrase | answerable | RAG评估.md:L84 :: 忠实度衡量“答案是否完全由提供的上下文支撑”，也就是有没有幻觉 | legacy_unreviewed |
| q13 | k1 调大以后，同一个关键词反复出现的长文档得分会怎么变？ | both | no_lexical_anchor (coverage=0.00, entity=0) | mixed | answerable | 检索算法.md:L58 :: 词频从 1 次涨到 5 次带来的收益越持续 | legacy_unreviewed |
| q14 | 稀疏检索命中不了同义词，加上向量检索以后，靠什么机制让两路都靠前的文档胜出？ | both | strong_lexical_anchor (coverage=0.07, entity=1) | mixed | answerable | 检索算法.md:L143 :: 多路都排前面的文档，才是真正可靠的文档 | legacy_unreviewed |
| q15 | collection 已经建好了，还能不能把距离函数从 L2 换成余弦？ | both | strong_lexical_anchor (coverage=0.30, entity=3) | mixed | answerable | Chroma与向量库.md:L202 :: 创建 collection 之后才想改距离函数，改不了，只能重建 | legacy_unreviewed |
| q16 | LangGraph 的全面记忆分为哪两种？ | keyword | strong_lexical_anchor (coverage=0.17, entity=1) | keyword | answerable | LangGraph补充.md:L7 :: 既具备用于持续推理的短期工作记忆，也具备跨会话的长期持久记忆 | legacy_unreviewed |
| q17 | ReAct 模式的三元组是哪三个？ | keyword | strong_lexical_anchor (coverage=0.20, entity=1) | keyword | answerable | 随手记.md:L1740 :: 三元组：Though（思考）、Action（行动）、Observation（观察） | legacy_unreviewed |
| q18 | 父子索引里 topK=2、两个子块同属一个父块时，会出现什么问题？ | keyword | no_lexical_anchor (coverage=0.00, entity=0) | keyword | answerable | 随手记.md:L341 :: 父文档块被查询两次，不会去重 | legacy_unreviewed |
| q19 | Chroma 的 HNSW 索引里，search_ef 参数控制什么？ | keyword | no_lexical_anchor (coverage=0.00, entity=0) | keyword | answerable | Chroma与向量库.md:L97 :: 查询时的候选队列长度，越大越准越慢 | legacy_unreviewed |
| q20 | Recall@K 的计算公式是什么？ | keyword | strong_lexical_anchor (coverage=0.67, entity=2) | keyword | answerable | RAG评估.md:L44 :: Recall@K = 命中的相关文档数 / 全部相关文档数 | legacy_unreviewed |
| q21 | LangChain 的 EnsembleRetriever（组合检索器）可以设置什么？ | keyword | strong_lexical_anchor (coverage=0.71, entity=0) | keyword | answerable | 随手记.md:L455 :: 组合检索器可以设置检索器的使用顺序，也可以设置权重 | legacy_unreviewed |
| q22 | Cross-Encoder 是怎么把查询和文档送进模型的？ | keyword | strong_lexical_anchor (coverage=0.71, entity=2) | keyword | answerable | 检索算法.md:L167 :: 把查询和文档拼在一起，作为一个输入送进模型 | legacy_unreviewed |
| q23 | 程序中途崩溃了，智能体还能从上次中断的地方接着跑吗？ | semantic | strong_lexical_anchor (coverage=0.55, entity=3) | paraphrase | answerable | LangGraph补充.md:L5 :: 构建能够抵御故障并长时间运行的智能体，可从上次中断的地方自动恢复 | legacy_unreviewed |
| q24 | 先生成多个不同版本的查询，再把各路检索结果重新排序，这种方案叫什么？ | semantic | strong_lexical_anchor (coverage=0.27, entity=2) | paraphrase | answerable | 随手记.md:L490 :: 通过使用多重查询生成和互惠排名融合（Reciprocal Rank Fusion）对搜索结果进行重新排序 | legacy_unreviewed |
| q25 | 我想让检索只在某一篇笔记里进行，应该用哪个机制？ | semantic | partial_lexical_anchor (coverage=0.08, entity=0) | paraphrase | answerable | Chroma与向量库.md:L56 :: 在向量检索之前先按条件筛一遍，缩小搜索空间 | legacy_unreviewed |
| q26 | 怎么测试系统在没有相关资料时会不会瞎编？ | semantic | partial_lexical_anchor (coverage=0.14, entity=0) | paraphrase | answerable | RAG评估.md:L172 :: 还要准备“笔记里没有”的问题，用来测系统会不会硬编 | legacy_unreviewed |
| q27 | 为什么向量检索可以提前把文档都编码好存起来，查询时只编码一次？ | semantic | strong_lexical_anchor (coverage=0.15, entity=1) | paraphrase | answerable | 检索算法.md:L96 :: 查询用一个编码器，文档用同一个（或对称的）编码器 | legacy_unreviewed |
| q28 | RRF 里的 k 设成 60，第一名和第二名的分数差距会变成什么样？ | both | strong_lexical_anchor (coverage=0.27, entity=3) | mixed | answerable | 检索算法.md:L141 :: k = 60 时，第 1 名得 1/61，第 2 名得 1/62，差距很小 | legacy_unreviewed |
| q29 | 召回阶段的 top_k 和最终喂给模型的 top_k，为什么设置思路不一样？ | both | strong_lexical_anchor (coverage=0.38, entity=3) | mixed | answerable | Chroma与向量库.md:L160 :: 召回阶段的 top_k 可以大，比如 20 到 50 | legacy_unreviewed |
| q30 | 哪个指标衡量参考答案里的信息有多少能在检索到的上下文里找到？ | both | strong_lexical_anchor (coverage=0.40, entity=1) | mixed | answerable | RAG评估.md:L68 :: 把参考答案拆成句子或原子主张，逐条判断能否由检索到的上下文支持 | legacy_unreviewed |
| q31 | TF-IDF 里的 IDF 是怎么计算的，N 和 df 分别代表什么？ | keyword | strong_lexical_anchor (coverage=0.43, entity=3) | keyword | answerable | 检索算法.md:L28 :: `IDF = log(N / df)`，N 是文档总数，df 是包含该词的文档数 | legacy_unreviewed |
| q32 | BM25 的打分公式是什么，k1 和 b 分别出现在哪里？ | keyword | strong_lexical_anchor (coverage=0.25, entity=2) | keyword | answerable | 检索算法.md:L49 :: score(D, Q) = Σ IDF(qi) * [ f(qi,D) * (k1 + 1) ] / [ f(qi,D) + k1 * (1 - b + b * \|D\| / avgdl) ] | legacy_unreviewed |
| q33 | BM25 的 k1 什么时候应该调小？ | both | no_lexical_anchor (coverage=0.00, entity=0) | mixed | answerable | 检索算法.md:L61 :: 短文本、关键词只需要出现一次就够的场景，比如标题检索、标签检索。 | legacy_unreviewed |
| q34 | BM25 的 b 设成 0 以后，文档长度还会影响得分吗？ | semantic | strong_lexical_anchor (coverage=0.36, entity=4) | paraphrase | answerable | 检索算法.md:L67 :: b = 0 时完全不考虑长度，长文档靠篇幅占便宜。 | legacy_unreviewed |
| q35 | rank_bm25 直接处理中文句子会怎样？ | keyword | strong_lexical_anchor (coverage=0.62, entity=4) | keyword | answerable | 检索算法.md:L75 :: `rank_bm25` 库不认中文，它按空格切词。中文句子没有空格，整句会被当成一个 token，导致检索完全失效。 | legacy_unreviewed |
| q36 | 混合检索里直接把两路分数加权为什么会出问题？ | both | strong_lexical_anchor (coverage=0.11, entity=1) | mixed | answerable | 检索算法.md:L118 :: 最大的坑是分数不可比：BM25 的分数没有上界，可能到十几；余弦相似度通常在 0 到 1 之间。 | legacy_unreviewed |
| q37 | Cross-Encoder 为什么不能像 Bi-Encoder 那样提前建索引？ | both | strong_lexical_anchor (coverage=0.30, entity=1) | mixed | answerable | 检索算法.md:L169 :: 每个“查询-文档”对都要跑一次前向计算，不能预先建索引。 | legacy_unreviewed |
| q38 | 暴力扫描的复杂度是多少？ | keyword | strong_lexical_anchor (coverage=0.25, entity=1) | keyword | answerable | Chroma与向量库.md:L7 :: 时间复杂度是 O(N × d) | legacy_unreviewed |
| q39 | Chroma 的 EphemeralClient 和 PersistentClient 有什么区别？ | keyword | strong_lexical_anchor (coverage=0.25, entity=1) | keyword | answerable | Chroma与向量库.md:L23 :: `EphemeralClient()` 创建的是内存客户端，进程结束数据就没了，适合测试。 | legacy_unreviewed |
| q40 | 创建 Chroma collection 时，怎么指定余弦距离？ | keyword | strong_lexical_anchor (coverage=0.14, entity=1) | keyword | answerable | Chroma与向量库.md:L34 :: collection_metadata = {"hnsw:space": "cosine"} | legacy_unreviewed |
| q41 | Chroma 的一条记录由哪四个字段组成？ | keyword | strong_lexical_anchor (coverage=0.33, entity=1) | keyword | answerable | Chroma与向量库.md:L3 :: 每条记录由 id、document、embedding、metadata 四部分组成 | legacy_unreviewed |
| q42 | Chroma 建索引时想提高索引质量、但可以接受建库变慢，应该调哪个参数？ | semantic | strong_lexical_anchor (coverage=0.29, entity=3) | paraphrase | answerable | Chroma与向量库.md:L96 :: 建索引时的候选队列长度，越大索引质量越高、建库越慢 | legacy_unreviewed |
| q43 | Chroma 检索返回的数值越大，说明越相关吗？ | semantic | strong_lexical_anchor (coverage=0.38, entity=2) | paraphrase | answerable | Chroma与向量库.md:L137 :: Chroma 返回的是 distance，不是 similarity，**数值越小越相似**。 | legacy_unreviewed |
| q44 | 向量 L2 归一化后，余弦相似度和欧氏距离怎么换算？ | both | no_lexical_anchor (coverage=0.00, entity=0) | mixed | answerable | Chroma与向量库.md:L131 :: `d² = 2 - 2 * cos` | legacy_unreviewed |
| q45 | Hit@K 和 Recall@K 有什么区别？ | keyword | strong_lexical_anchor (coverage=0.75, entity=3) | keyword | answerable | RAG评估.md:L50 :: Hit@K 回答“有没有找到”，Recall@K 回答“找到的比例”。 | legacy_unreviewed |
| q46 | 为什么 RAG 评估必须先测检索再测生成？ | semantic | partial_lexical_anchor (coverage=0.12, entity=0) | paraphrase | answerable | RAG评估.md:L33 :: 如果正确的知识块根本没被召回，生成模型再强也只能在错误信息上编。 | legacy_unreviewed |
| q47 | Context Recall 和 Recall@K 的区别是什么？ | both | strong_lexical_anchor (coverage=0.75, entity=3) | mixed | answerable | RAG评估.md:L70 :: Context Recall 是语义层的判断，需要 LLM 参与；Recall@K 是文档层的计数 | legacy_unreviewed |
| q48 | 为什么精确率和召回率要用 F1 来衡量，而不是算术平均？ | both | partial_lexical_anchor (coverage=0.18, entity=0) | mixed | answerable | RAG评估.md:L78 :: 选调和平均而不是算术平均，是因为它对短板更敏感 | legacy_unreviewed |
| q49 | 答案本身是事实正确的，但上下文里找不到依据，算不算忠实？ | semantic | strong_lexical_anchor (coverage=0.50, entity=2) | paraphrase | answerable | RAG评估.md:L88 :: 即使答案是事实正确的，只要上下文里没有依据，也算不忠实。 | legacy_unreviewed |
| q50 | RAGAS 的 Answer Relevancy 是怎么用反推问题来打分的？ | keyword | strong_lexical_anchor (coverage=0.25, entity=1) | keyword | answerable | RAG评估.md:L96 :: 用 LLM 根据生成的答案反推出若干个“这个问题可能在问什么” | legacy_unreviewed |
| q51 | 标注标准片段时，为什么不能让它跨两个切块？ | both | strong_lexical_anchor (coverage=0.40, entity=1) | mixed | answerable | RAG评估.md:L160 :: gold_span 必须能落在单个 chunk 内，不能跨两个切块，否则永远命中不了。 | legacy_unreviewed |
| q52 | LangGraph 里多个节点同时更新同一个 State 字段时，由什么机制决定怎么合并？ | semantic | strong_lexical_anchor (coverage=0.38, entity=3) | paraphrase | answerable | 随手记.md:L1647 :: Reducer 是 LangGraph 中用于控制 State 字段“如何接收和合并更新”的机制。 | legacy_unreviewed |
| q53 | 父子索引检索到多个子块后，如果它们属于同一个更大的父块会怎么处理？ | semantic | strong_lexical_anchor (coverage=0.31, entity=2) | paraphrase | answerable | 随手记.md:L299 :: 如果存在n个叶子块都指向同一个更大的父块，那么我们就用这个父块来替换这些子块 | legacy_unreviewed |
| q54 | 用 @wrap_model_call 定义的中间件在什么时候执行？ | keyword | strong_lexical_anchor (coverage=0.56, entity=3) | keyword | answerable | 随手记.md:L213 :: wrap_model_call 环绕，在model调用前后都执行这个函数 | legacy_unreviewed |
| q55 | Advanced RAG 的预检索阶段有哪些索引优化方法？ | keyword | strong_lexical_anchor (coverage=0.22, entity=1) | keyword | answerable | 随手记.md:L267 :: 索引优化：摘要索引、父子索引、假设性问题索引、元数据索引 | legacy_unreviewed |
| q56 | 假设性问题索引在查询时，用问题向量还是文档块向量去检索？ | semantic | strong_lexical_anchor (coverage=0.67, entity=4) | paraphrase | answerable | 随手记.md:L365 :: 在运行时，针对这个问题向量的索引进行查询搜索（用问题向量替换文档的块向量） | legacy_unreviewed |
| q57 | 上下文压缩里哪种方式不需要调用大语言模型？ | keyword | strong_lexical_anchor (coverage=0.50, entity=2) | keyword | answerable | 随手记.md:L589 :: 第三种：EmbeddingsFilter压缩（无需调用大语言模型） | legacy_unreviewed |
| q58 | Plan-and-Execute 模式在效率和灵活性的取舍上有什么特点？ | semantic | strong_lexical_anchor (coverage=0.56, entity=5) | paraphrase | answerable | 随手记.md:L1830 :: Plan-and-Execute 强于效率和成本控制，但牺牲了灵活性和实时纠偏能力 | legacy_unreviewed |
| q59 | LangGraph 的人机协作能力指的是什么？ | keyword | strong_lexical_anchor (coverage=0.40, entity=1) | keyword | answerable | LangGraph补充.md:L6 :: 人机协作：在执行的任何时间点检查和修改智能体状态，无缝地融入人工监督。 | legacy_unreviewed |
| q60 | LangGraph 生态里的 LangSmith 主要用来做什么？ | keyword | strong_lexical_anchor (coverage=0.17, entity=1) | keyword | answerable | LangGraph补充.md:L15 :: LangSmith — 有助于智能体评估和可观察性。 | legacy_unreviewed |

## C. Owner 复核操作约定

1. 复核候选的 query、建议类型、answerability、gold 原文与依据；不可回答/部分可回答必须核对 notes 是否真的缺少相应内容，不能因为检索未命中就判为不可回答。
2. 确认后在 `eval/questions_governed.json` 中把 `review_status` 改为 `human_reviewed`，填写 `reviewed_by`（例如 `owner`），并把确认纳入最终验收的条目 `split` 改为 `frozen`。
3. 参数/检索方案只能在 `dev` 上调整；`frozen` 建立后只用于最终验收，不得根据 frozen 结果反复改题或调参（详见 `eval/FREEZE_RULES.md`）。
