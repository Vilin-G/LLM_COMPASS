# 第三阶段报告：异常注入、Docker 部署与 20 并发压测

基线：`main=83f97be`（分配工作树初始在旧基线 `4310bf9`，实现前已快进到 `main`）。
压测 JSON 记录的 git commit 为 `83f97be…` 且 `dirty=true`（压测于提交前在工作树执行）；
本报告所在提交的最终 hash 以协调者收到的交付为准。检索 frozen 参数未改动。

## 交付概要

- **韧性边界**（`llm_compass/config.py`、`service.py`、`errors.py`）：端到端请求超时
  `API_REQUEST_TIMEOUT_SECONDS`（默认 180，0=禁用，超时返回 `REQUEST_TIMEOUT`/504）、
  并发上限 `API_MAX_CONCURRENT_REQUESTS`（默认 20；固定大小线程池 + 信号量，API 层零等待
  背压，满载返回 `SERVICE_BUSY`/503，不无界排队）、请求体上限 `API_MAX_REQUEST_BODY_BYTES`
  （默认 32768，超过 413 `REQUEST_TOO_LARGE`）。超时工作的槽位由工作线程在真正返回后释放，
  慢依赖不会随超时请求无界增加线程。
- **健康检查与指标**（`api.py`、`llm_compass/metrics.py`）：`/livez`（存活）、`/readyz`
  （就绪：配置合法且索引就绪）、`/health`（兼容就绪语义）、`/metrics`（轻量进程内计数：
  请求/错误总数、业务码与 HTTP 状态分布、延迟汇总、在途与峰值并发）。结构化日志含
  `request_id`/状态/耗时，不记录问题原文与密钥；provider 重试日志经 contextvar 串联同一
  `request_id`，并对密钥脱敏。
- **故障注入**（仅测试与本地 fake）：进程内 fake（`tests/helpers.py`、scripted providers）与
  `scripts/fake_provider.py` 的受控注入（status/delay/drop、有限次数后自动恢复、常态延迟）；
  运行时控制端点 `/__admin/*` 默认 403，仅 `--enable-admin` 的本地 fake 进程开启。
  生产 API（`api.py`/`llm_compass`）没有任何故障开关。
- **Docker**：多阶段 `Dockerfile`（Python 3.12-slim、非 root `appuser`、`/readyz` HEALTHCHECK、
  单 worker）、`.dockerignore`、 `compose.yaml`（真实服务默认无密钥 fail-closed；
  `demo` profile 为 fake provider + app-fake；命名卷持久化 Chroma）。语义依赖默认不装、
  构建不下载模型（`INSTALL_SEMANTIC=1` 只装依赖；模型经宿主机预下载缓存只读挂载 +
  `SEMANTIC_LOCAL_FILES_ONLY=1`，revision 固定不回退）。可选 `PIP_INDEX_URL` 构建参数支持镜像源。
- **压测**：`scripts/load_test.py`（纯标准库，固定 20 并发可配，先预热后测量，输出含场景/
  commit/机器/Docker 版本/吞吐/平均与 p50/p95/p99/错误率/HTTP+业务分布的 JSON）。

## 异常注入矩阵

| 场景 | 注入方式 | 预期 | 验证 |
| --- | --- | --- | --- |
| 模型超时 | fake 延迟 12s（>LLM 超时 10s）；进程内 `TimeoutError` | `MODEL_TIMEOUT`/504，有限重试后返回，`attempts` 有上限 | Docker 实测；`test_providers`、`test_phase3_resilience` |
| Embedding 超时/限流 | fake embedding 状态码、进程内 scripted | `EMBEDDING_TIMEOUT/RATE_LIMITED`，不误判拒答 | `test_fault_injection`、`test_embedding_query_failure_is_system_error_not_refusal` |
| 连接失败 | fake `drop` 断连；进程内 `ConnectionError` | `*_UNAVAILABLE` 可重试，有限次 | `test_drop_fault_disconnects_then_recovers`、`test_providers` |
| 429 | fake chat 状态 429×N | `MODEL_RATE_LIMITED`/429，重试耗尽后错误、次数耗尽恢复 | Docker 压测 fault429 + 恢复校验；E2E fake 用例 |
| 500 | fake/进程内 500 | 重试后成功或 `MODEL_ERROR`/502 | `test_server_5xx_is_retried_then_succeeds`，Docker 故障场景 |
| 401/403 | 进程内状态码 | `*_AUTH_FAILED`，**不重试**（calls==1） | `test_auth_and_bad_request_never_retried_embedding` 等 |
| 400 | 进程内状态码 | `*_ERROR`，**不重试** | 同上 |
| 无效配置 | env 缺失/占位/超时并发越界 | `CONFIG_MISSING/CONFIG_INVALID`，`/ask` 503、`/livez` 仍 200 | `test_invalid_resilience_config_rejected`、Docker fail-closed 实测 |
| 索引读取失败 | `CHROMA_DIR` 指向普通文件 | `INDEX_READ_FAILED` | `test_index_read_failure_when_chroma_dir_is_file` |
| 索引写入失败 | embedding `embed_documents` 抛错 | `INDEX_WRITE_FAILED`，不标记 ready | `test_index_write_failure_when_embedding_documents_fail` |
| 索引不兼容 | 变更 embedding model 后加载旧索引 | `INDEX_INCOMPATIBLE`/409，列 `changed_fields` | `test_index_incompatible_when_embedding_model_changes` |
| 空库 | notes 无 md | 200 `EMPTY_KNOWLEDGE_BASE`（语义结果） | `test_empty_kb_and_no_retrieval_and_insufficient_evidence` |
| 无检索结果 | retriever 返回空 | 200 `NO_RETRIEVAL_RESULT` | 同上 |
| 证据不足 | grade=no | 200 `INSUFFICIENT_EVIDENCE`，且 `/readyz` 仍 200、不计 errors | `test_readyz_ok_and_semantic_refusal_keeps_ready` |
| 重试上限/退避 | 持续超时，`backoff=2,max_retries=3` | attempts==4，sleep=[2,4,5]（退避封顶 5s） | `test_retry_backoff_is_capped_and_bounded` |
| request_id 串联 | API 注入 `X-Request-ID` | 响应头/体、错误日志、provider 重试日志同一 id | `test_retry_warning_log_carries_request_id_and_redacts_secret`、`test_access_log_...` |
| 密钥不泄漏 | 错误信息含 `sk-…` | 响应/日志/健康检查均无明文，显示 `***` | `test_system_error_not_counted_as_semantic_refusal_and_secret_redacted` 等 |
| 部分失败隔离 | 同批含 BOOM 问题 | 正常请求 OK，失败请求 `INTERNAL_ERROR`，不误算拒答 | `test_service_partial_failure_isolation` |
| 并发/线程有界 | 并发上限=2 的慢 LLM ×8、端到端超时后槽位占用 | 峰值并发 ≤2；超时后立即 `SERVICE_BUSY` 而非排队；关闭后线程数回落 | `test_service_backpressure_peak_concurrency_is_bounded`、`test_service_end_to_end_timeout_and_slot_held_by_slow_worker` |
| 请求体过大 | 5000 字节体（上限 2048） | 413 `REQUEST_TOO_LARGE` 且带 request_id | `test_request_body_too_large_returns_413` |

## 容器证据（本机 Docker 实测）

- 环境：Windows 10、AMD64、12 CPU、Python 宿主 3.12.2；Docker Server 29.8.1（Linux 容器）；daemon 可用。
- 构建：`docker compose --profile demo build app-fake fake-provider` 成功，镜像 `llm-compass:phase3` 约 1.02GB。
  本机容器网络到 `files.pythonhosted.org` 读超时，故本地验证构建传入了 `PIP_INDEX_URL` 镜像源参数
  （Dockerfile 默认仍是官方 PyPI；该参数是可选构建开关，见 Dockerfile 注释）。进程内手动 `pip install` 同样复现读超时，镜像源下正常。
- 运行：`app-fake`/`fake-provider` 均为 healthy；`/readyz` 返回 chunk_count=130、新建索引；
  容器内 `uid=10001(appuser)`、Python 3.12.16、`/app` 无 `.env`（`NO_ENV_IN_IMAGE`）。
- fail-closed：单独启动默认 `app`（无任何密钥）时，`/livez`=200、` /readyz`与`/health`=503
  `CONFIG_MISSING`（列出缺失的 4 个配置项），进程存活。
- 手工 API 检查：notes 提问 200 `OK` 且 sources 非空、chat 提问 200、空问题 400、
  超大体 413（单测覆盖）、`/metrics` 计数正确无密钥。
- 门控集成测试 `RUN_DOCKER_TESTS=1` 单独执行通过（build→up→readyz→ask→down -v）。
- 清理：压测后 `docker compose --profile demo down -v` 仅删除本项目容器/网络/2 个命名卷；
  其他既有容器（`llm-compass-api`、`hr_agent_postgres`、`myredis`）未触碰。

## 20 并发压测结果（真实 Docker 服务，fake provider）

被测：`llm-compass-app-fake-1`（`API_MAX_CONCURRENT_REQUESTS=64`，避免把复核用上限误测为吞吐瓶颈；
背压本身由单测以小上限验证）+ `fake-provider`。预热 40 请求另行统计；以下为测量阶段 200 请求。
每条链路：路由 chat 调用 + 查询 embedding 调用 + 检索 + grade + answer（含 fake HTTP 往返）。
**这是 deterministic fake provider 的服务吞吐/韧性结果，不是真实模型端到端性能，也不能推算真实单次成本。**

| 场景 | 并发 | 请求 | 持续 | 吞吐 | 平均 | p50 | p95 | p99 | 最大 | 错误率 | 分布 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| normal | 20 | 200 | 2.196s | 91.07 rps | 215.7ms | 218.0ms | 285.7ms | 290.5ms | 291.5ms | 0% | HTTP 200×200，`OK`×200 |
| fault429（chat 429×40 注入） | 20 | 200 | 2.220s | 90.11 rps | 217.7ms | 217.0ms | 298.3ms | 339.0ms | 343.7ms | 8% | HTTP 200×184/429×16，`OK`×184/`MODEL_RATE_LIMITED`×16 |
| fault429 恢复校验 | 20 | 20 | — | — | — | — | — | — | — | 0% | 清除故障后 20/20 OK |

机器可读结果：`eval/results/phase3_load_test.json`、`eval/results/phase3_load_test_fault429.json`
（含 warmup 分布、git commit+dirty、机器与 Docker 版本、fake provider 状态快照）。

补充手工 Docker 故障证据（同轮验证、指标修正前）：注入 chat `delay=12s×2` 后单次提问
20.1s 返回 504 `MODEL_TIMEOUT`（attempts=2）；注入 `429×30` 且重试耗尽返回 `MODEL_RATE_LIMITED`
（attempts=3，demo 配置）；清除故障后恢复 200 OK。
压测后 `/metrics` 快照（两组压测合计 500 次 ask）：`errors_total=16`、`peak_in_flight=20`、
`by_code={OK:484, MODEL_RATE_LIMITED:16}`。容器空闲快照：app 约 227MiB 内存、fake 约 99MiB。

### 瓶颈分析

- 20 并发下吞吐 ≈ 并发/平均延迟（20/0.216s≈93 rps），属**串行链路延迟主导**：每请求依次
  发起路由、查询嵌入、grade、answer 等多次 HTTP 调用，再叠加容器网络与混合检索；
  本地 fake 很快时这仍放大到 ~210ms/请求。真实 provider 的单次延迟会成为更主要的量级项，
  本结果**不可外推**到真实模型。
- normal 与 fault429 吞吐接近（91 vs 90 rps）：429 只影响注入窗口内少量请求
  （重试吸收了大部分，16/200 以正确业务码失败），服务未被错误流量打垮；
  p99 尾部由重试退避带来（298→339ms 量级），符合预期。
- `peak_in_flight=20` 与并发设置一致、无超额在途；app-fake 配置的并发上限（64）未被触及，
  说明瓶颈不在本机 fake 服务的 CPU（快照 CPU 近空闲），而在每次往返的串行等待。
- 若要优化真实吞吐，优先方向（不在本阶段范围）：减少串行模型调用次数、并行化路由/嵌入、
  连接复用与真实 provider 延迟分布实测；均需以真实密钥环境另行验证。

## 测试与静态检查

- `pytest -q`：**175 passed, 2 skipped**（常规跳过项：Docker 门控集成测试、真实语义模型测试）。
  `RUN_DOCKER_TESTS=1` 时 Docker 集成测试 1 passed（单独执行）。
- `compileall`（app/api/llm_compass/eval/tests/scripts）通过；`pip check` 无损坏依赖。
- 新增测试文件：`tests/test_fault_injection.py`、`tests/test_phase3_resilience.py`、
  `tests/test_api_phase3.py`、`tests/test_docker_assets.py`、`tests/test_load_test_script.py`。

## 未验证边界（不宣称）

- **真实 provider 未验证**：本机无真实 DASHSCOPE 密钥；所有端到端/压测结论基于 deterministic
  fake provider，只证明服务链路、错误分类、重试预算与恢复性，不证明生成质量、真实延迟或成本。
- 真实语义模型未在 Docker 内验证（构建默认不装依赖、不下载模型；离线步骤见 README/compose 注释）。
- 未做超过 20 并发、公网部署、多 worker 扩容、TLS/反向代理/鉴权；单 worker 是刻意设计
  （进程内信号量、指标与索引状态），横向扩容需先外置这些状态。
- 压测机器为单台 Windows 开发机，结果只对该环境与该 commit 可复现，不代表生产容量。
