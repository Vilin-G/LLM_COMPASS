# LLM Compass 前端（Vue 3 + ant-design-x-vue）

学习笔记 RAG 问答的前端 UI：左侧会话栏 + 中间消息流 + 输入框 + 引用详情抽屉。
聚焦 RAG 特色：SSE 阶段进度、证据门结果（`partial` / 语义拒答）、引用来源与 `outcome` 标签。

## 技术栈

- Vue 3.5 + Vite 8 + TypeScript 5.9 + Pinia 4
- `ant-design-vue` 4.2.6（基础组件）
- `ant-design-x-vue` **2.10.0**（锁定精确版本；使用其 `Conversations`、`Bubble`、`Bubble.List`、`Sender`、`ThoughtChain`、`Sources`、`XProvider` 组件级二开，不 fork 源码）
- `markdown-it` 15（`html: false` 转义原始 HTML）+ `dompurify` 3（二次消毒）
- 测试：`vitest` 5；包管理器：pnpm 12.31.0（`pnpm-lock.yaml` 已提交）

## 快速开始

要求 Node >= 22.12（本机验证 Node v22.23.5），推荐用 `corepack pnpm`：

```powershell
cd frontend
corepack pnpm install --frozen-lockfile
corepack pnpm dev          # http://127.0.0.1:5173，代理到 VITE_API_TARGET（默认 http://127.0.0.1:8000）
corepack pnpm test         # vitest run
corepack pnpm typecheck    # vue-tsc --noEmit
corepack pnpm build        # 类型检查 + 构建到 frontend/dist/
```

> 本机未预装 pnpm 时使用 `corepack pnpm ...` 即可；`corepack enable` 后可直接 `pnpm ...`。
> `frontend/node_modules/` 与 `frontend/dist/` 已被根 `.gitignore` 忽略，不提交。

## 环境变量

| 变量 | 作用域 | 默认 | 说明 |
| --- | --- | --- | --- |
| `VITE_API_TARGET` | 仅开发/预览代理 | `http://127.0.0.1:8000` | Vite dev proxy 转发的 FastAPI 地址（可在 `.env.local` 或 shell 覆盖） |
| `VITE_API_BASE` | 构建/运行 | `''`（空） | API base 覆盖。默认同源相对路径 `/...`；生产由 FastAPI 同源托管 `dist`，不需要也不应硬编码 `http://127.0.0.1:8000` |

Vite 代理路径：`/conversations`、`/ask`、`/auth`、`/login`、`/logout`、`/livez`、`/readyz`、`/health`。
`/ask/stream` 与 `/conversations/{id}/ask` 的 SSE 代理会关闭压缩（`Accept-Encoding: identity`）并透传
`Cache-Control: no-cache` / `X-Accel-Buffering: no`，`timeout`/`proxyTimeout` 设为 300s。

## 目录结构

```text
frontend/
├─ index.html
├─ package.json / pnpm-lock.yaml / pnpm-workspace.yaml
├─ vite.config.ts / vitest.config.ts / tsconfig.json / env.d.ts
├─ public/favicon.svg
├─ src/
│  ├─ main.ts / App.vue
│  ├─ api/
│  │  ├─ types.ts            # 冻结契约类型（ConversationSummary/Detail/Message/Citation…）
│  │  ├─ normalize.ts        # 字段收窄 / 引用归一化
│  │  ├─ http.ts             # 同源 fetch、ApiError、Retry-After、可选 CSRF 头
│  │  ├─ sse.ts              # ★ 全前端唯一 SSE 解析与流式请求文件
│  │  └─ conversations.ts    # 会话 CRUD、/login /logout、/livez /readyz（公开）
│  ├─ stores/conversations.ts# Pinia：会话列表/详情/流式提问/取消/重试/限流/认证
│  ├─ components/            # AppHeader / ConversationSidebar / ChatPanel / MessageItem /
│  │                         # CitationSources / CitationDrawer / Composer / LoginModal
│  ├─ utils/                 # outcome / stages / markdown / format / errors
│  ├─ types/ui.ts            # UI 消息/错误/限流状态
│  └─ styles/main.css
└─ tests/                    # sse.spec.ts / conversations.store.spec.ts / outcome.spec.ts
```

## SSE 解析（集中式）

所有 SSE 文本/字段解析都在 `src/api/sse.ts`，组件与 store 只消费归一化后的 `SseEvent`：

- 帧：`event:` + 一行/多行 `data:`（多行按 `\n` 连接），`\r\n`/`\n`/`\r`，注释行，`[DONE]`，
  跨 chunk 截断（含 `\r` 与 `\n` 被拆开）、流结束时缺末尾空行的尾帧。
- 事件名：JSON `event` 字段优先，其次 `event:` 行；仅 data 行时按 payload 形状推断。
- `token`：`text`（后端精确字段）/ `content` / `delta` / `token` / `message` / `data`，支持 `{delta:{content}}` 嵌套。
- `final`：答案取 `result.answer`（后端精确字段）/ `answer` / `content` / `text` / `final_answer` / `output` / `response`；
  引用取 `result.sources`（字符串或对象数组）/ `citations` / `references` / `citation_list`，字符串归一化为 `{source}`；
  `outcome`（`answered` / `no_answer` / `partial_answer` / `chat`）、`code`、`partial_generation`、
  `evidence_coverage` / `evidence_gaps`、`route` / `grade`、`timing` 等防御性读取；
  顶层 `conversation_id` / `user_message_id` / `assistant_message_id`。
- `error`：嵌套 `error.error`（`code` / `message` / `request_id` / `hint` / `retryable` / `details`）或扁平结构；
  `details.retry_after_seconds` / `retry_after_seconds`。
- `meta`：`conversation_id` / `request_id` / `protocol_version`；`stage`：`stage` / `status` / `duration_ms`。
- HTTP 非 2xx：解析原有 `CompassError` JSON（`code` / `message` / `request_id` / `hint` / `details`）+ `Retry-After` 响应头。
- 取消：`AbortController` 中断 fetch/reader；返回 `{aborted: true}` 且保留已收到 token 供 UI 标注“已停止生成”。
- 流内 `error` 事件：丢弃本轮乐观 token（后端不落库），展示错误码、`request_id` 与重试按钮。

详细说明见仓库根 `docs/FRONTEND_VUE.md`。
