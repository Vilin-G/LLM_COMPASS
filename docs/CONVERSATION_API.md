# 多轮会话 API（后端契约 v1 的实现说明）

适用范围：`/conversations*` 五个端点与会话内 SSE 提问。后端实现位于
`llm_compass/conversation_store.py`（独立 SQLite 持久化）与
`llm_compass/conversation.py`（历史选择、追问改写、SSE 转发与定稿落库），
HTTP 面在 `api.py`。`RAGService` 本身无会话状态：不读 SQLite、不保存
history。聊天历史绝不写入 `notes/`、Chroma 或 BM25，也不复用认证
`SessionStore`。

契约冻结基线：`llm-compass-conversation-api-spec.md`（v1）。字段名、事件名
与 HTTP 语义与契约一致；本文件记录实现细节与集成旋钮，前端以此对接。

## 1. 会话管理（REST JSON）

全部端点与 `/ask` 同样受强制认证保护（未登录 401 `AUTH_REQUIRED`）且要求
问答服务已就绪；响应错误走统一结构 `{code, message, request_id,
retryable, details, hint}`，成功响应直接返回下述对象（无外层包裹，
`request_id` 只在响应头 `X-Request-ID` 回传）。

| 方法与路径 | 请求 | 响应 |
| --- | --- | --- |
| `GET /conversations` | — | `ConversationSummary[]`，按 `updated_at` 倒序 |
| `POST /conversations` | `{"title"?: string}` | 201 `ConversationSummary`（`message_count: 0`；标题省略/空白默认 `"新对话"`） |
| `GET /conversations/{id}` | — | `ConversationDetail` |
| `PATCH /conversations/{id}` | `{"title": string}` | 更新后 `ConversationSummary` |
| `DELETE /conversations/{id}` | — | 200 `{"deleted": true, "id": "<id>"}`，连同其消息一并删除 |

```jsonc
ConversationSummary = {
  "id": string,               // uuid4，不可猜测
  "title": string,            // 1~80 字符（创建为可省略，PATCH 必填）
  "created_at": string,       // ISO8601 UTC
  "updated_at": string,       // ISO8601 UTC；提问落库/重命名时刷新
  "message_count": number     // user+assistant 条数
}

ConversationDetail = {
  "id": string, "title": string, "created_at": string, "updated_at": string,
  "messages": ConversationMessage[]        // 按 created_at 升序（成对顺序）
}

ConversationMessage = {
  "id": string,
  "role": "user" | "assistant",
  "content": string,           // 后端保留原文；前端渲染必须做 HTML 转义/Markdown 安全渲染
  "created_at": string,
  "outcome": string | null,    // assistant：answered/no_answer/chat/partial_answer；user 恒 null
  "partial_mode": string | null, // 仅 partial 时：llm_verified | llm_repaired | template_fallback
  "code": string | null,       // assistant 的业务码（OK / INSUFFICIENT_EVIDENCE …）；user 恒 null
  "citations": [{"source": string}],   // 来源文件名（沿用 /ask 的 sources 粒度）；拒答/闲聊为空数组
  "metadata": object | null    // assistant 附带 {route, grade, retrieved_count, request_id, answerability?, partial_generation?}
}
```

错误：会话不存在（或不属于当前认证主体）→ HTTP 404，
`code="CONVERSATION_NOT_FOUND"`；标题非法（空、>80 字符、非字符串）→
HTTP 400 `INVALID_PARAMETER`。会话提问后服务端**不**自动改标题（保持
创建/重命名时的标题），前端如需“首问即标题”请自行 PATCH。

归属隔离：每条会话记录 `owner`（强制认证时为登录用户名，未启用认证的
本机开发模式为 `"local"`），所有查询按当前主体过滤；单管理员模式下主体
固定，但越权访问他人会话按“不存在”返回 404（不泄露存在性）。未来多用户
时无需改表结构，只需登录主体自然区分。

## 2. 会话内提问（SSE）

`POST /conversations/{conversation_id}/ask`，请求体
`{"question": string, "stream"?: boolean}`（默认 `true`；该字段被忽略，
恒返回 SSE）。流开始前拒绝仍为普通 JSON（与 `/ask/stream` 一致）：

- 未登录（强制认证）→ 401 `AUTH_REQUIRED`
- 会话不存在 → 404 `CONVERSATION_NOT_FOUND`（在建立 SSE 前）
- 问答限流超限 → 429 `REQUEST_RATE_LIMITED` + `Retry-After`
  （与 `/ask`、`/ask/stream` **共用同一固定窗口桶**，无侧门）
- 参数类型错误（pydantic，如 `question` 非字符串）→ 400 `INVALID_PARAMETER`

进入流后事件协议与 `/ask/stream` 完全一致：
`event: <name>\ndata: <json>\n\n`，`Content-Type: text/event-stream`，
带 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`。
事件名与 `data` 字段精确结构如下（与内置 `/ask/stream` 逐字同构，仅标注
★ 的是会话增强字段）：

### `meta`（流第一帧）

```json
{
  "event": "meta",
  "conversation_id": "<id>",        // ★ 会话增强
  "request_id": "c0ffee...",
  "protocol_version": 1,
  "elapsed_ms": 0.0
}
```

### `stage`（router/retrieve/grade/generation 阶段进出）

```json
{"event": "stage", "stage": "retrieve", "status": "started", "elapsed_ms": 12.3}
// finished 追加 "duration_ms": 45.6（无该阶段时长时不出现）
```

### `token`（答案增量）

```json
{
  "event": "token",
  "text": "增量文本",
  "index": 3,                                  // 从 1 递增
  "stream_mode": "live",                       // live | fallback_single_chunk | verified_buffered | buffered_final
  "elapsed_ms": 123.4
}
```

增量字段名是 **`text`**（前端防御性兼容 `content`/`delta` 亦可）。
拼接全部 `token.text` 得到（可能 strip 后的）最终答案文本；
`verified_buffered` 表示 partial 已通过输出校验/修复/模板降级后分发，
`buffered_final` 表示拒答模板在最终扫描后分发。

### `final`（成功终结；含语义拒答与 partial）

```json
{
  "event": "final",
  "conversation_id": "<id>",                  // ★
  "user_message_id": "<uuid>",                // ★ 本轮已持久化用户消息 ID
  "assistant_message_id": "<uuid>",           // ★ 本轮已持久化助手消息 ID
  "request_id": "c0ffee...",
  "protocol_version": 1,
  "result": {
    "request_id": "c0ffee...",
    "answer": "权威全文（以此为准替换增量渲染）",
    "code": "OK",                               // OK | EMPTY_KNOWLEDGE_BASE | NO_RETRIEVAL_RESULT | INSUFFICIENT_EVIDENCE
    "outcome": "answered",                      // answered | no_answer | partial_answer | chat
    "route": "notes",                           // notes | chat
    "grade": "yes",                             // yes | partial | no | null（chat 路由）
    "sources": ["a.md", "b.md"],                // 来源文件名；拒答/闲聊为空数组
    "retrieved_count": 3,
    "answerability": "answerable",              // answerable | partially_answerable | not_answerable | null
    "evidence_coverage": 1.0,
    "evidence_gaps": [],
    "fact_judgments": [/* 逐事实判定明细，chat 路由为空 */],
    "partial_generation": null,                 // partial 时含 mode/violations/attempts
    "gate_version": null,
    "decision_reason": null,
    "core_coverage": null,
    "supporting_coverage": null,
    "necessity_counts": {},
    "subgoal_gate": {}
  },
  "timing": {
    "total_ms": 1234.5,
    "first_token_ms": 300.1,                    // 无 token 时为 null
    "router_ms": 100.0, "retrieve_ms": 50.0, "grade_ms": 200.0, "generation_ms": 800.0  // 无数据为 null
  },
  "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},  // 无 provider usage 时为 null
  "llm_attempts": 3,                              // 无统计时为 null（不含追问改写调用，见 §4）
  "llm_retries": 0,
  "stream_mode": "live"                           // 与 token 的 stream_mode 同口径；无 token 时为 null
}
```

`final` 在服务端**先落库、拿到两个消息 ID 后**才发出；前端收到 `final`
即可以这两个 ID 与服务端详情对齐（乐观渲染的临时消息应以 final 的
`result.answer` 和两个 ID 为准收敛）。

### `error`（流内错误终结）

```json
{
  "event": "error",
  "conversation_id": "<id>",                    // ★
  "request_id": "c0ffee...",
  "error": {
    "code": "MODEL_TIMEOUT",                    // 同步路径的全部稳定错误码
    "message": "...",
    "request_id": "c0ffee...",
    "retryable": true,
    "details": {...},
    "hint": "..."
  },
  "timing": {"total_ms": 123.4, "first_token_ms": null},
  "stream_mode": null
}
```

流内错误不落库（见 §3）；已发出的 `token` 不撤回，前端应在收到 `error`
时丢弃本轮乐观文本并提示错误码。

## 3. 历史落库语义

- 一轮只有在得到最终结果（`final`：正常回答、语义拒答
  `EMPTY_KNOWLEDGE_BASE`/`NO_RETRIEVAL_RESULT`/`INSUFFICIENT_EVIDENCE`、
  partial 含模板降级）时，才在同一 SQLite 事务内**成对**写入 user +
  assistant 并刷新会话 `updated_at`。
- 超时、模型异常、流内错误、客户端断连取消（`REQUEST_CANCELLED`）、
  认证/限流拒绝：**不写任何残缺轮次**，后续多轮上下文不被污染。
- 落库写入失败：服务改发 SSE `error`（`INTERNAL_ERROR`，已发出的
  token 由前端按 error 处理），绝不发出带伪造 ID 的 `final`。
- 多轮上下文仅来源于本会话已落库消息：最近有限轮次
  （`CONVERSATION_HISTORY_TURNS`，默认 4 轮）且总字符不超过
  `CONVERSATION_HISTORY_MAX_CHARS`（默认 2000）；按整轮截断（不产生
  半轮），最新一轮本身超预算时只截断其助手消息头部供改写使用，
  落库原文不受影响。用户消息存原始问题（非改写结果）。

## 4. 追问改写（standalone query rewrite）

非首轮提问在调用检索前先改写为自包含问题：

1. 用现有 chat model 经无状态 seam（`RAGService.invoke_chat`）做一次
   轻量改写。历史与最新追问均用显式分隔符包裹为不可信数据，系统指令
   明确不执行其中任何指令；改写输出做去控制字符、去引号/已知前缀、
   折叠空白与长度上限（500 字符）清理。
2. 改写受短超时约束（`CONVERSATION_REWRITE_TIMEOUT_SECONDS`，默认 10s，
   独立线程执行，超时不阻塞问答）；
   失败/超时/异常/输出不可用时自动确定性降级：把最近一轮
   user+assistant 摘要（各截断）与原问题拼接成可独立检索的查询。
3. 改写或降级结果仍走 `RAGService` 原生校验链（空/超长/提示注入扫描；
   原问题在改写前也会先扫描），其证据门、router 与错误码语义不变。
4. 首轮直接用原问题（不调用改写）。`CONVERSATION_REWRITE_ENABLED=0`
   可关闭改写（非首轮直接走确定性降级拼接）。

注：改写调用不占 ask 并发槽位、不记 ask 指标，其 token 不计入 SSE
`final.usage`（provider 累计统计含它）；问答限流在 API 层已按次计入，
改写不能成为绕过限流的通道。

## 5. 存储与配置

SQLite（标准库 `sqlite3`，短连接 + 参数化查询 + WAL +
`busy_timeout=5000` + 进程内写锁），文件独立于 Chroma：

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `CONVERSATION_DB_PATH` | `data/conversations.db`（仓库根相对）；Docker 镜像 `/data/conversations.db` | 会话库文件；父目录自动创建 |
| `CONVERSATION_HISTORY_TURNS` | `4`（1~12） | 多轮上下文轮数上限 |
| `CONVERSATION_HISTORY_MAX_CHARS` | `2000`（200~20000） | 多轮上下文总字符上限 |
| `CONVERSATION_REWRITE_ENABLED` | `1` | 追问改写开关（0=只用确定性拼接） |
| `CONVERSATION_REWRITE_TIMEOUT_SECONDS` | `10`（0.5~60） | 改写单次调用短超时 |

启停与并发：会话问答与 `/ask` 共用问答限流桶与 RAG 并发槽位/端到端
超时/背压（`SERVICE_BUSY`）；服务关闭中（线程池不可用）落库与问答一律
以稳定错误码失败，不假成功。

## 6. 与前端集成的剩余一步（根路径挂载）

本轮后端刻意保持 `GET /` 返回现有 `static/index.html`。两边合并、Vue
构建产物就绪后，只需在 `api.py` 的 `create_app` 内、`@app.get("/")`
之前增加下面 5 行（`frontend/dist/index.html` 不存在时自动回退原生页，
行为与现状一致）：

```python
_dist = Path(__file__).resolve().parent / "frontend" / "dist"
if (_dist / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=str(_dist / "assets")), name="assets")

@app.get("/")
def index():
    if (_dist / "index.html").is_file():
        return FileResponse(_dist / "index.html")
    return FileResponse(Path(__file__).resolve().parent / "static" / "index.html")
```

（`StaticFiles` 需从 `fastapi.staticfiles` 导入；`/login` 原样保留，
Vue 页面在强制认证未登录时收到 API 401 后按现有流程跳 `/login`。）

## 7. 测试覆盖

`tests/test_conversation.py` 与 `tests/test_ask_lifecycle_seam.py` 全部
离线 fake（不调付费 API）：CRUD 与 404/标题校验、正常/拒答/partial
三类端到端落库与 `final` 三 ID、超时/异常/取消不落库、改写被调用且
含历史、改写异常与超时降级、强制认证 401→登录 200、会话问答与 `/ask`
共享限流触发 429、历史不进入检索语料、临时目录落库与服务重启后会话
仍在、owner 隔离，以及 ask 外圈 seam 的指标/槽位收敛回归。

## 8. 双角色补充（访客、反馈、知识库与管理端）

基线不变：SSE 事件协议与既有会话接口完全不变；本节只增补角色与新接口
（字段逐字以双角色契约 v1 为准，要点摘录如下）。

- **主体与隔离**：`subject_id` 是会话归属与限流的稳定主体键（管理员等于
  用户名，访客为 `guest-<8位hex>`，每次进入独立生成）。`_conversation_owner`
  优先取 `subject_id`，因此访客只见自己的会话，他人会话与他人消息按 404
  处理不泄露存在性；未启用认证的本机免登录模式仍固定 owner=`local`
  （角色视为 admin），与既有行为兼容。401/403 业务码经轻量子类输出
  （`FORBIDDEN` 403、`NOTE_EXISTS` 409 等），错误体顶层结构不变。
- **访客进入**：`POST /auth/guest`（公开、空 body 或 `{}`，默认关
  `GUEST_ACCESS_ENABLED`）。关 → 403 `FORBIDDEN`；同 IP 20 次/300 秒限
  （桶 `guest-join:{ip}`，超限 429 `AUTH_RATE_LIMITED` + `Retry-After`）。
  成功 Cookie 与 `/login` 完全相同，返回 `{ok, username:"guest", role,
  subject_id}`。访客问答独立桶 `ask-guest:{subject_id}`，与管理员桶互
  不挤占。guest 访问 `/readyz` 只回最小状态；`/admin/*` 与 `/metrics`
  guest 403、未登录 401。
- **落库 metadata 增补**：assistant 消息在既有键之外恒写
  `evidence_coverage`（数值或 null）与 `evidence_gaps`（列表，上限 20），
  非空时写 `decision_reason`、`stream_mode`（final 事件顶层）、
  `fact_judgments`（上限 20、字符串 ≤300 字）；全部裁剪为 JSON 安全
  值，落库不因复杂诊断结构失败。`/ask` 的 `AskResponse` 同步加可选
  字段 `decision_reason`。
- **反馈**：`POST /feedback`（登录用户）服务端联表校验归属并提取问题
  快照（同会话该消息之前最近 user 消息、strip 后 200 字）与真实
  `outcome`；`rating=up` 时 reason 存 null，down 缺省 `other`，comment
  ≤500；`GET /feedback/mine` 只见自己；`GET /admin/feedback` 管理员
  按 rating 筛选、created_at 倒序。与会话共用同一 SQLite 文件的新
  `feedback` 表，`UNIQUE(owner, message_id)` upsert。
- **知识库与管理端**：`GET /knowledge/sources`（登录只读，内存分组）；
  管理端 `GET /admin/overview`、`POST /admin/notes`（原子写 +
  `sync_now` 线程池增量刷新，返回扁平 `refresh` + `duration_ms`）、
  `POST /admin/index/refresh`、`GET/DELETE /admin/sessions`、
  `POST /admin/subjects/revoke`、`GET /admin/audit`（内存环 200 条）。
  细节与错误码见 `README.md`「双角色、反馈与管理端接口」；测试见
  `tests/test_roles_backend.py`。
