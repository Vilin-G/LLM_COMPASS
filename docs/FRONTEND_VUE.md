# LLM Compass Vue 3 前端说明（Evidence Notebook · 知识证据书房）

本文说明 `frontend/` 独立前端工程的技术选型、开发/构建/测试方式、与 FastAPI 合并托管
的步骤、认证/限流/兼容行为、SSE 字段对齐情况，以及联调前仍需确认的清单。

> **当前版本（本工作树）已升级为“Evidence Notebook / 知识证据书房”**：独立全屏登录页、暖纸设计体系、
> 阅读卡 / 证据链步骤胶囊 / 出处阅读抽屉与两个最小只读后端接口组成的新交互体系，详见 §0。
> §1–§11 保留为历史联调记录与仍有效的 SSE/兼容语义说明；与当前实现的差异以 §0 为准。
>
> **最新升级（双角色三页工作台）**：在 Evidence Notebook 基础上新增“书房问答 / 知识资料库 / 运行与治理”三页、
> 管理员与访客双角色（登录页访客入口、顶栏真实角色徽章、路由守卫）、阅读卡证据详情与 👍/👎 反馈闭环；
> 架构、页面、接口与开发方式详见本文件开头的“双角色三页工作台（本轮升级）”章节。

## 双角色三页工作台（本轮升级 · 当前实现）

### A. 角色、路由与登录体验

- **角色**：`GET /auth/status` 返回 `role`（`"admin" | "guest" | null`）、`subject_id`、`guest_access_enabled`；
  前端 `http.ts::getAuthStatus` 兼容旧响应（缺失新字段时 `role/subjectId=null`、`guestAccessEnabled=false`）。
  `POST /login` 响应补充 `role/subject_id` 并写入 store；`POST /auth/guest` 返回访客独立主体（如 `guest-3fa9c21b`）。
- **轻量 hash 路由**：`src/composables/useHashRoute.ts`（约 100 行，零依赖，不引入 `vue-router`）：
  `#/chat`（默认）、`#/library`、`#/admin`；未知/空 hash 规范化为 `#/chat`；监听 `hashchange` 并防御性监听 `popstate`。
- **角色守卫**：`App.vue` 监听路由与角色；当工作区已显示（已登录或本机免登录模式）且非
  `role === 'admin'` / `!authEnforced` 的用户访问 `#/admin` 时，`navigate('chat', { replace: true })`
  并调用 `ant-design-vue` 的 `message.info('运行与治理仅管理员可见')`。未登录时 hash 可保持；访客登录成功后自动被守卫弹回 `#/chat`。
- **登录页访客入口**：`LoginView.vue` 在管理员表单下方新增“其他方式进入”分隔线与“以访客身份体验”纸卡按钮
  （副文案“免密进入独立空间 · 会话与配额互相隔离”），仅当 `guestAccessEnabled=true` 时渲染；`false` 时页面与原有
  70 项测试中的管理员登录页完全一致。点击调用 `store.loginAsGuest()`（`POST /auth/guest`，body `{}`），loading 防重复；
  成功设置 `role='guest'`、`subjectId`、`username='guest'`、`authenticated=true`、`authRequired=false`、
  `authStatusLoaded=true`，清空 `authMessage`，`resetWorkspace()` + `initialize()` 并把路由切到 `#/chat`；
  403 内联提示“访客体验暂未开放，请使用管理员账号登录或联系管理员”；429 复用 `Retry-After` 倒计时并提示
  “当前进入体验较频繁，请 X 秒后再试”。
- **顶栏角色徽章**：`AppHeader.vue` 根据真实 `store.role` 渲染：admin 松青“管理员”，guest 暖琥珀“访客”
  （头像“客”，title “访客身份（会话独立隔离）”），本机免登录模式仍为“本机模式”。退出登录沿用 `store.logout()`，
  同时清空 `role` / `subjectId` / `feedbackMap`。
- **store 扩展**（继续使用单一 `conversations` store，不新建全局大 store）：新增 `role`、`subjectId`、
  `guestAccessEnabled`、`feedbackMap` 状态，`loginAsGuest()`、`submitFeedback()`、`loadMyFeedback()` 方法；
  `bootstrap()` / `login()` / `logout()` / `markAuthLost()` / `applyErrorEffects()` 同步维护角色与反馈缓存。

### B. 三页结构与文件清单

| 路由 | 页面/组件 | 可见角色 | 说明 |
| --- | --- | --- | --- |
| `#/chat` | `ChatPanel.vue` + `MessageItem.vue` + `EvidenceDetailPanel.vue` + `MessageFeedback.vue` | admin / guest | 保留原书房问答；阅读卡新增“证据详情”折叠面板与 👍/👎 反馈闭环 |
| `#/library` | `LibraryPanel.vue` | admin / guest | 调 `GET /knowledge/sources` 渲染纸感索引卡片网格；点击调 `GET /sources/preview` 在右侧抽屉展示真实片段（复用 `source-drawer` 视觉类） |
| `#/admin` | `AdminConsolePanel.vue` + `admin/AdminKnowledgePanel.vue` / `AdminMetricsPanel.vue` / `AdminSecurityPanel.vue` + `admin/IndexRefreshCard.vue` | 仅 admin（或本机免登录） | 同一页三个 Tab：① 知识库与索引 ② 指标与运行 ③ 用户与安全；切 Tab 留在 `#/admin`，每个 Tab 独立组件内拉取数据 + 手动刷新，无全局轮询 |

- **侧栏导航**：`ConversationSidebar.vue` 顶部新增“书房导航”（书房问答 / 知识资料库 / 运行与治理），
  admin 或 `!authEnforced && !authRequired` 时渲染第三项，guest 完全不渲染；激活态为松青淡底 + 左侧色条；
  折叠态退化为图标轨；`route !== 'chat'` 时隐藏会话列表并显示“当前身份”纸卡（角色徽章、用途说明、访客配额隔离说明）。
- **问答证据详情**（`EvidenceDetailPanel.vue` + `utils/evidence.ts`）：字段全缺失（旧历史消息）时不显示入口；
  展示真实 `evidenceCoverage`（如 75%）、`evidenceGaps`（`outcome=partial_answer` 但列表为空时仅显示通用说明，不编造缺口）、
  `decisionReason`（常见门控码中文映射 + 原始码）、`streamMode`（复用 `outcome.ts::streamModeInfo`）与 `partialMode`
  （`llm_verified` → 经输出校验、`llm_repaired` → 修复后通过校验、`template_fallback` → 已降级为模板回答）、
  `factJudgments`（真实键 `fact`/`verdict` 优先，防御性兼容 `statement/claim/subgoal/text/description` 与
  `verdict/status/grade/supported/label`；不可读项跳过、单条截断 160 字、最多 12 条，绝不渲染 `[object Object]`）。
- **反馈闭环**（`MessageFeedback.vue`）：仅对 `role=assistant`、`status=done`、非 `legacy`、且有真实
  `serverId`（SSE `final` 顶层 `assistant_message_id`，或历史消息 `id`）的消息显示；无 `serverId` 不显示也不发请求，
  兼容模式明确提示“兼容模式不落库，暂不支持反馈”。👍 直接提交 `{message_id, rating:'up'}`；👎 展开内联纸卡
  选择五个原因（`off_topic` / `wrong_refusal` / `wrong_citation` / `incomplete` / `other`，默认 `other`）+
  最多 500 字备注（`x/500` 统计）+ 提交/取消，loading 防重复。进入会话详情加载完成后调用一次
  `GET /feedback/mine` 缓存到 `feedbackMap`（重复调用走缓存；提交成功立即更新本地映射）。404
  `FEEDBACK_TARGET_NOT_FOUND` 提示“该回答尚未持久化或已被删除，无法提交反馈”；401 走 `markAuthLost` 回登录；
  429/网络错误温和提示可重试，不触发全局限流倒计时、不把问答阅读卡标成失败。
- **知识资料库**：卡片展示 `title`、`source` 等宽徽标、`chunk_count`、`preview`（3 行截断）；抽屉展示
  `total_chunks` / `returned_chunks` / 真实 `chunks` 文本，`truncated=true` 标注“片段预览已截断”，固定说明
  “此处仅展示索引内前 N 段样本（只读预览保护），非全文导出。”；空库 admin 可跳转 `#/admin`，guest 提示联系管理员。
- **运行与治理 · 知识库与索引**：`GET /admin/overview` 展示 `chunk_count`、fingerprint 前 12 位、
  `health.config` 的 `chat_model` / `embedding_backend` / `embedding_model`；`index_dirty=true` 暖琥珀提示
  “磁盘上的笔记文件与当前内存索引不一致（可能有外部修改尚未同步）”并给“立即增量同步”；`false` 松青“索引与磁盘笔记一致”。
  `POST /admin/index/refresh` 展示真实 `chunks_added/updated/deleted/unchanged/chunk_count/duration_ms`；全 0 显示
  “本次无内容变化，未产生额外嵌入计算”；`rebuilt=true || incremental=false` 如实标注“本次执行了全量重建”及 `rebuild_reason`；
  完成后刷新 overview 与 `store.refreshHealth()`。笔记表单实时校验 `.md` / 路径分隔符 / `..` / `.` 开头 / 8000 字与
  28000 UTF-8 字节上限；“选择本地 .md 文件”使用 `File.text()` 纯本地读取（超 8000 字只提示不静默截断）；
  `sync_now` 默认 true；`POST /admin/notes` 遇 409 `NOTE_EXISTS` 用 `Modal.confirm` 确认后才带 `overwrite:true`
  与相同 `sync_now` 重发；400/413 内联后端 message；成功显示“已新建/已覆盖《xxx》”并复用 `IndexRefreshCard` 展示真实同步数字。
- **运行与治理 · 指标与运行**：只读 `GET /admin/overview` 的 `metrics` / `health.concurrency` / `limits`；
  展示运行时长（`uptime_seconds`）、累计请求/错误、在途/峰值在途、平均/最大延迟（`latency_ms.avg/max`，ms 四舍五入）与
  固定脚注“进程内内存统计，服务重启归零；仅含均值与最大值，不含 P95”（**不展示也不编造任何 P95 数值**）、
  状态码与业务码分布条、管理员/访客问答限流与 `guest_access_enabled`、访客配额隔离说明；提供“刷新指标”与最近刷新时间。
- **运行与治理 · 用户与安全**：三个纵向纸面卡片：
  ① 在线会话：`GET /admin/sessions`，Unix 秒浮点数（并兼容 ISO 字符串）由 `parseTimestampToMs` 归一化为毫秒再展示；
     展示角色、主体（管理员显示用户名）、`session_id` 短码、最后活跃 `HH:mm:ss`、剩余有效期（`idle_expires_at` 与
     `absolute_expires_at` 取更早值）、当前会话标签；单会话吊销 `DELETE /admin/sessions/{id}`，吊销当前会话调用
     `store.markAuthLost('当前会话已被吊销')`；非自身主体行提供 `POST /admin/subjects/revoke` 批量吊销并展示
     `revoked_count`，自身主体行禁用批量按钮并显示“防自锁：不能批量吊销自身主体”。
  ② 反馈收件箱：`GET /admin/feedback`，Segmented 筛选 全部/只看差评/只看好评（对应 `rating` query，全部不传），
     展示 `total`、rating 标签、原因中文映射、服务端问题快照 `question_snapshot`（标签“对应问题（服务端快照）”）、
     `outcome` 中文、`comment`（有才显示）、`owner`；空状态“暂无用户反馈，书房静候读者批注”。
  ③ 脱敏审计流：`GET /admin/audit?limit=50`，时间线展示时间、`event` 英文码 + 中文简述映射（未知原样显示）、
     `result` 着色标签（ok/denied/blocked）、`ip`、`subject_fp` 短码与固定脱敏说明。

### C. API / 解析层变更

- `src/api/types.ts`：新增 `AuthRole`、`AuthStatus.role/subjectId/guestAccessEnabled`、`FeedbackEntry`、
  `KnowledgeSource(s)`、`AdminOverview`、`MetricsSnapshot`、`AdminLimits`、`IndexRefreshResult`、
  `AdminNoteResult`、`AdminSessionItem`、`AdminFeedbackItem/List`、`AdminAuditRecord` 等类型。
- `src/api/roles.ts`（新文件，集中本轮新增接口调用，保持 `http.ts` 干净）：
  `loginAsGuest`、`submitFeedback`、`getMyFeedback`、`getKnowledgeSources`、`getAdminOverview`、`refreshAdminIndex`、
  `createAdminNote`、`listAdminSessions`、`revokeAdminSession`、`revokeAdminSubject`、`listAdminFeedback`、
  `listAdminAudit`、`parseTimestampToMs`、`parseIndexRefresh`。错误统一用 `http.ts::parseErrorResponse`（优先 HTTP
  `err.status`，`err.code` 辅助文案）。
- `src/api/conversations.ts`：`LoginResult` 增加 `role`、`subjectId`。
- `src/api/sse.ts`：`SseFinalEvent` 新增 `decisionReason`（`final.result.decision_reason`）与 `factJudgments`
  （`final.result.fact_judgments`，经 `normalizeFactJudgments` 归一化）；`streamMode` / `assistantMessageId` 沿用既有解析，
  `applyFinalToMessage` 将 `assistant_message_id` 写入 `serverId` 并合并证据字段。
- `src/stores/conversations.ts`：`historyToUiMessage` 映射 `metadata.decision_reason/fact_judgments/stream_mode`；
  新增反馈与角色状态/方法（见 A）。
- `vite.config.ts`：`PROXY_PREFIXES` 增加 `/feedback`、`/admin`、`/knowledge`、`/metrics`。

### D. 样式与响应式

- 新增 `src/styles/roles.css`（在 `main.ts` 于 `main.css`/`login.css` 之后引入），延续暖纸 `#FAF8F4`、松青 `#0F766E`、
  琥珀 `#B45309`、衬线标题、10–14px 圆角与纸面投影；不引入任何外部字体/CDN/图片（全部内联 SVG）。
- 390px 移动端：三页均无 body 级横向滚动（宽表格以卡片/纵向列表替代，网格降为单列，Segmented/Tabs 在容器内滚动），
  顶栏保留角色徽章；侧栏在 ≤900px 为抽屉式。

### E. 测试、构建与开发方式

- **测试**：`frontend/tests/` 共 **18 个文件 / 151 个用例**（原有 7 文件 70 用例全部保留，仅 `conversations.store.spec.ts`
  的 `finalEvent` 测试工厂补充 `decisionReason: null` 与 `factJudgments: []` 两个字段以匹配 `SseFinalEvent` 类型扩展，
  未删除或弱化任何原有断言）。新增文件：`roles-api.spec.ts`（18）、`guest-login.spec.ts`（7）、`route-guard.spec.ts`（4）、
  `sidebar-header.spec.ts`（9）、`evidence-detail.spec.ts`（5）、`feedback.spec.ts`（7）、`library-panel.spec.ts`（7）、
  `admin-knowledge.spec.ts`（11）、`admin-metrics.spec.ts`（3）、`admin-security.spec.ts`（8）、`admin-console.spec.ts`（2），
  覆盖角色解析、访客入口（显示/隐藏/403/429/loading）、路由守卫、角色徽章、证据详情、反馈提交/回显/错误处理、
  资料库卡片与抽屉、三 Tab 管理端（dirty 横幅、同步真实数字、全量重建、409 覆盖确认、指标无 P95 虚构、会话吊销/批量吊销/防自锁、
  反馈筛选、审计脱敏说明）。
- **依赖**：未新增任何 npm 依赖（未装 `vue-router`、未加图标库/UI 框架），`package.json` / `pnpm-lock.yaml` 未改动。
- **命令**（`frontend/` 下）：

```powershell
$env:TEMP="D:\Temp\llm-compass-fe-test"; $env:TMP=$env:TEMP
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
corepack pnpm install --frozen-lockfile --store-dir D:\pnpm-store
corepack pnpm exec vitest run   # 18 files / 151 tests
corepack pnpm typecheck         # vue-tsc --noEmit
corepack pnpm build             # vue-tsc --noEmit && vite build -> dist/
```

- **生产构建大小**（`frontend/dist/`，本轮实测）：`assets/index-*.js` 1,064,049 B / 1,064.04 kB（Vite gzip 349.13 kB）+
  `assets/index-*.css` 94,893 B / 94.89 kB（Vite gzip 17.93 kB）+ `index.html` 739 B（Vite gzip 0.51 kB）+
  `favicon.svg` 635 B（gzip 385 B）；**gzip 合计约 368.0 kB**（Vite 报告值；gzip -9 复算约 355.2 kB），低于 480 kB 目标。
- **开发代理**：`corepack pnpm dev` 默认转发到 `VITE_API_TARGET`（默认 `http://127.0.0.1:8000`），前缀为
  `/conversations`、`/ask`、`/auth`、`/sources`、`/feedback`、`/admin`、`/knowledge`、`/metrics`、`/login`、`/logout`、
  `/livez`、`/readyz`、`/health`；SSE 仍不缓冲。
- **真实后端联调注意**：新接口全部依赖后端按 `llm-compass-roles-contract.md` 实现；前端只做展示/交互/调用，不做本地假权限；
  `/admin` 守卫只是体验优化，接口本身仍由后端 401/403 兜底。反馈必须使用真实 `assistant_message_id`；若流式模式返回
  `legacy` 或缺少 `assistant_message_id` 则不显示反馈入口。

## 0. 当前实现：Evidence Notebook / 知识证据书房（本轮改版）

### 0.1 开源选型核实（npm / GitHub）

| 候选 | 核实结果 | 决策 |
| --- | --- | --- |
| `ant-design-x-vue` | npm `2.10.0`，MIT，`wzc520pyfm/ant-design-x-vue` | **保留并二开**：`XProvider`、`Bubble.List`（自定义 `#content` 阅读卡/用户气泡）、`Sender`（自定义 `suffix` 发送/停止按钮与 `footer` 提示/字数）继续使用；不再使用 `ThoughtChain` / `Sources` / `Conversations`（改为自研证据链胶囊、书签式引用胶囊与可搜索/可折叠会话栏） |
| `ant-design-vue` | npm `4.2.6`，MIT | **保留并深度主题定制**：`ConfigProvider` 全局 `theme.token` + 组件 token（`colorPrimary #0F766E`、`borderRadius 12`、暖纸容器/边框/字体）；`Button` / `Input` / `Drawer` / `Tooltip` / `Popover` / `Switch` / `Popconfirm` / `Alert` / `Modal` 继续作为成熟基础组件 |
| `naive-ui` | npm `2.45.3`，MIT，`tusen-ai/naive-ui`，约 18.6k stars；解包约 51.9MB、自带大量样式与依赖 | 未引入：与现有 ant-design-vue/ant-design-x-vue 双栈叠加会重复基础样式与体积，对纸面主题收益有限，不符合按需与包体目标 |
| `Element-Plus-X` | GitHub `element-plus-x/Element-Plus-X`（MIT，约 1.5k stars）README 指向的官方 npm 包是 **`vue-element-plus-x`**（最新 `2.0.3`，MIT，解包约 4.2MB）；**裸名 `element-plus-x@1.1.11` 是 `SorrowX/element-plus-x` 的无关包，绝不能装** | 未引入：它绑定 Element Plus 体系，引入需再叠加 Element Plus，与现有 ant 体系冲突且增加包体 |
| 测试开发依赖 | `@vue/test-utils@2.6.0`（MIT）、`happy-dom@21.0.4`（MIT） | 仅 devDependencies，用于组件级 vitest（不进生产 bundle） |

结论：采用**方案 A（低扰动二开）**——保留 `ant-design-x-vue` + `ant-design-vue`，通过 `ConfigProvider`/`XProvider`
token 与设计变量统一纸面主题，用组件插槽与结构化子组件把 Bubble 改造成“阅读卡”，把 Sender 改造成悬浮纸卡输入器，
并新增领域组件（`LoginView.vue`、`EvidenceStepper.vue`）。**不引入任何外部 CDN 字体/图片/脚本**，全部图形为内联 SVG，
断网可完整渲染。

### 0.2 设计定位与结构

- **定位**：Evidence Notebook / 知识证据书房（安静、考究、阅读信任感），与 DataPilot 的 Query Studio 工业查询台形成品类差异：
  暖纸底 `#FAF8F4/#F6F3EC`、墨褐 `#292524/#44403C`、松青 `#0F766E/#115E59`、琥珀 `#B45309` 仅用于缺口/提示、
  拒答用沉静石灰蓝 `#EEF2F7/#475569`；标题系统衬线栈（`Noto Serif SC`/`Source Han Serif SC`/`Songti SC`/Georgia），
  正文无衬线，来源名等宽；10–14px 圆角、柔和纸面投影、1px 暖色细边框、1.7–1.85 行距。
- **布局**：左侧 264px 可折叠“笔记会话”栏（折叠为 68px 图标轨；搜索过滤、时间分组、悬停重命名/删除、内联重命名、
  Popconfirm 删除确认；移动端抽屉式）；中间 840px 宽阅读列（空状态书房封面 + 4 张基于 `notes/*.md` 真实内容的引导卡）；
  底部悬浮圆角输入器（`Sender` 自动增高、Enter 发送 / Shift+Enter 换行、聚焦柔光、`n / 2000` 字数、流式期间琥珀色
  “停止生成”按钮）；顶栏暖纸毛玻璃（品牌、柔和绿点健康胶囊 + tooltip 展示 chunks 数、当前用户徽章、退出登录、
  设置弹层内收起的兼容模式开关）。
- **参考与原创**：布局/交互结构为本项目自研领域组件（不复制 DataPilot 的 50% 黑底宣言 + 终端块 + 白底表单，也不做
  终端命令行/运行栈风格）；开源二开集中在成熟的 ant 组件与 ant-design-x-vue 的 Bubble/Sender。

### 0.3 生成过程、流式模式、拒答与引用反馈

- **证据链形成中**：`EvidenceStepper.vue` 用横向步骤胶囊 + 细线连接展示后端真实 SSE `stage` 事件，映射为
  `router=理解问题 → retrieve=检索笔记 → grade=核对证据 → generation=组织回答`（`rewrite/answer/direct_answer`
  亦兼容）；已完成阶段显示 `已完成 · xxx ms/s`，当前阶段呼吸节点 + `aria-current="step"`，`final/error/取消`
  分别收敛为已形成/中断/停止；未收到 stage 前只显示“正在建立证据链…”不伪造步骤。
- **流式与 buffered 诚实标注**：消费后端 `token.stream_mode`（及 `final.stream_mode`）在阅读卡顶部以小标签如实显示
  `实时流式` / `已校验缓冲输出` / `降级单块输出` / `完整结果缓冲输出`，不把校验后的缓冲输出伪装成打字机；
  token 到达即渲染，不添加人为 sleep 延迟；流式光标仅作呼吸提示。
- **部分回答**：`outcome=partial_answer` 上方渲染温暖琥珀色“证据缺口说明”条，展示真实字段
  `evidence_gaps`、`evidence_coverage`、`answerability` 与 `partial_generation.mode` 的说明；历史回显若只有
  `partial_mode/partial_generation` 而无覆盖率/缺口，则不显示任何编造数值，只展示通用准确说明与真实生成模式。
- **语义拒答**：`outcome=no_answer` 渲染沉静石灰蓝“书房查无实据”卡片（内联线性 SVG 书籍/罗盘 + 清晰解释
  “当前学习笔记中未找到足够证据支撑回答” + 真实 `retrieved_count`：已核对候选片段 N 条 + 后端原文的“服务端说明” +
  “换个问法”聚焦输入框按钮 + “这是严谨的证据保护，并非系统故障”），整体无红色错误样式；系统错误仍单独用错误卡。
- **引用与出处阅读**：引用渲染为 `[1] 检索算法.md` 书签式胶囊；点击打开右侧 `CitationDrawer`（`a-drawer`，暖白纸页），
  展示来源文件、序号、复制来源名按钮，并请求 `GET /sources/preview?source=...` 展示内存已索引 chunks 的真实片段
  （每段标注“索引片段 N”，截断段显示“已截断至 800 字”，底部注明总条数与上限）。旧后端 404 或来源不在索引时只显示真实
  文件名与说明，**绝不返回/渲染假片段**。

### 0.4 登录生命周期（独立全屏登录视图）

- **后端新增公开只读** `GET /auth/status`：返回 `{"auth_required": bool, "authenticated": bool, "username": str|null}`，
  不占问答限流额度、不泄露哈希/配置；强制认证未登录可访问。`_spa_ready`（`frontend/dist/index.html` 与 `assets/` 存在）
  时 `/` 与 `/assets/*` 作为公开 SPA 壳放行，未登录直接加载 Vue 并渲染全屏登录页；无 dist 时原生回退与原 302 跳 `/login` 保持不变。
  `GET /login` 旧 HTML 页与 `POST /login` 契约保持原样。
- **前端启动**：`App.vue` 挂载即调用 `store.bootstrap()` → `GET /auth/status`；`auth_required=true && authenticated=false`
  显示 `LoginView.vue`（不预拉会话列表）；已认证或 `auth_required=false`（auto 免登录兼容）直接进入主界面。登录中保持
  登录页 loading，`POST /login` 成功后再拉取会话列表并 200ms 淡入主界面（`prefers-reduced-motion` 下关闭动画）。
- **登录页**（`LoginView.vue` + `styles/login.css`）：暖纸底 + 顶部细品牌栏（内联 SVG 书页罗盘）+ 非对称编辑排版
  （左侧 52% 标题/宣言/“可信问答如何发生”精致 SVG 图解卡/3 条特性；右侧 48% 柔和浮起登录纸卡）。纸卡含聚合纸感的
  `a-input`（左侧图标）、密码显示/隐藏眼睛按钮、`getModifierState('CapsLock')` 开启提示、提交 loading/禁用、
  内联错误（401 `AUTH_FAILED` 温和提示 + 540ms 轻 shake；429 按真实 `Retry-After` 倒计时并禁点提交；
  `AUTH_NOT_CONFIGURED`/`NETWORK_ERROR` 等中文可读说明 + 请求编号）、底部“单管理员鉴权 · 会话可撤销 · 全局限流保护”。
  390px 下单栏：左侧精简为紧凑品牌 + 一句话（隐藏大图解与特性），纸卡全宽不溢出。
- **顶栏与 401 兜底**：顶栏显示当前登录用户名徽章（auto 未启用认证时显示“本机模式”）、退出登录调用 `POST /logout`、
  设置弹层内保留 `POST /ask/stream` 兼容模式开关。会话中途任何 401（含来源预览抽屉）都会切回全屏登录视图，并保留
  待恢复提问草稿；重新登录成功后自动拉取列表并恢复发送该问题。退出登录后旧 HttpOnly Cookie 已被后端撤销（401）。

### 0.5 后端新增接口与安全边界

| 方法/路径 | 说明 | 安全边界与测试 |
| --- | --- | --- |
| `GET /auth/status` | 最小认证状态，公开 | 不占问答限流、不泄露哈希/用户名（未登录 username=null）与配置；`tests/test_auth_status_and_source_preview.py` 覆盖未登录/登录/退出、限流额度保留、auto/disabled 模式 |
| `GET /sources/preview?source=...` | 只读来源片段预览 | 仅从 `RAGService.split_docs`（内存已索引 chunks）精确字符串相等过滤；不打开文件、不拼接路径；最长来源 256 字符；最多 3 段、每段 800 字并标 `truncated`；未知/空/`../../etc`/`..\\..`/`/etc/passwd`/NUL/超长一律 404 `SOURCE_NOT_FOUND`；强制认证未登录 401 JSON（加入 `_API_PATHS`）；不修改 `RAGService` 图逻辑；删除磁盘笔记后仍只读内存可证明不读盘；测试覆盖 401、特殊文件名精确匹配、条数/字数上限、路径穿越、无副作用 |

代码：辅助函数在 `llm_compass/source_preview.py`（小而有界）；`api.py` 仅新增上述两个路由、`_PUBLIC_PATHS`/`_API_PATHS`
与 SPA 壳公开判定，业务逻辑未塞进 `api.py`；`llm_compass/security.py`、`evidence_gate.py`、`retrieval.py`、`indexing.py` 零改动。

### 0.6 目录与测试现状

```
frontend/src/
├─ App.vue                     # ConfigProvider/XProvider 纸面主题 + bootstrap 登录生命周期 + 侧栏折叠/移动端抽屉 + 健康轮询
├─ api/
│  ├─ types.ts                 # 契约类型 + AuthStatus/SourcePreview/HealthInfo.chunkCount
│  ├─ http.ts                  # 原有 fetch/ApiError/Retry-After/CSRF 兼容 + 新增 getAuthStatus/getSourcePreview（集中在此）
│  ├─ sse.ts                   # 原有唯一 SSE 解析器（未重写）
│  └─ conversations.ts         # 会话 CRUD、/login /logout、/livez /readyz（含 chunkCount 解析）+ re-export 新端点
├─ stores/conversations.ts     # 原有状态 + bootstrap/authEnforced/authenticated/username/booting/markAuthLost/pending 草稿自动恢复
├─ components/
│  ├─ LoginView.vue            # 全屏登录页（SVG 图解、CapsLock、401/429、倒计时、移动端单栏）
│  ├─ EvidenceStepper.vue      # “证据链形成中”横向步骤胶囊/细线步进器
│  ├─ MessageItem.vue          # 证据阅读卡：outcome 徽标/复制打勾/重新提问/缺口说明/书房查无实据/错误卡/书签引用
│  ├─ CitationSources.vue      # 带序号书签式引用胶囊
│  ├─ CitationDrawer.vue       # 出处阅读抽屉（真实索引片段/404 降级/复制来源名/401 联动）
│  ├─ ConversationSidebar.vue  # 264px 可折叠/搜索/时间分组/悬停重命名内联编辑/Popconfirm 删除/移动端抽屉
│  ├─ Composer.vue             # Sender 二开：悬浮纸卡、字数、Enter/Shift+Enter、停止生成
│  ├─ AppHeader.vue            # 毛玻璃顶栏、健康胶囊 + chunks tooltip、用户徽章、退出登录、兼容模式设置弹层
│  └─ ChatPanel.vue            # 引导卡片空状态、Bubble.List 阅读列、限流 Alert、引用抽屉
├─ styles/main.css             # 纸面设计变量与书房主界面样式
└─ styles/login.css            # 独立登录页样式（含 prefers-reduced-motion 与 390px 响应式）
```

测试（`frontend/tests/`，7 个文件 / **70 个用例**，含原有 36 项语义适配保留 + 新增登录视图/步骤胶囊/拒答卡/引用抽屉/流式诚实字段测试）：
`sse.spec.ts`（11）、`conversations.store.spec.ts`（25）、`outcome.spec.ts`（10）、`login-view.spec.ts`（9）、
`evidence-stepper.spec.ts`（3）、`message-item.spec.ts`（7）、`citation-drawer.spec.ts`（5）。
`vitest.config.ts` 增加 `@vitejs/plugin-vue` 以支持 `.vue` 组件测试；`@vue/test-utils` / `happy-dom` 仅为 devDependencies。

构建大小（生产 `vite build`）：`index-*.js` 945.17 KB（**gzip 313.88 KB**）+ `index-*.css` 58.76 KB（**gzip 12.42 KB**）
= **gzip 约 326.3 KB**（目标 ≤450 KB，满足；无外部 CDN 请求）。

真实 18081 预览端到端验证（`SECURITY_MODE=required` + 临时口令哈希 + 本地 BGE 语义索引 + 真实 qwen-plus，独立临时目录
`D:\Temp\llm-compass-ui-test`，测试后关闭 18081）：覆盖未登录全屏登录页、错密码 401 内联提示、正确登录空状态引导卡、
BM25 b 参数真实提问（实时流式 + 证据链 4 阶段耗时 + 引用书签 `[1] 检索算法.md`）、出处阅读抽屉真实索引片段（3 段/共 11 段）、
同会话指代追问（真实返回 partial_answer，诚实标注“已校验缓冲输出”与证据缺口）、超笔记问题 no_answer“书房查无实据”卡片、
退出登录后旧 Cookie 访问 `/conversations` 返回 401、390×844 登录页/主界面/阅读卡/侧栏/抽屉均无横向溢出（`scrollWidth=390`）、
浏览器 console 错误与未捕获异常 0（仅刻意输错密码那一步出现浏览器网络日志 401 `/login`）。
截图与原始 JSON 报告保存在 `D:\Temp\llm-compass-ui-test\screenshots\` 与 `D:\Temp\llm-compass-ui-test\*.json`（未入库）。

### 0.7 本地开发与真实登录预览

- `corepack pnpm install --frozen-lockfile --store-dir D:\pnpm-store`（本机 D 盘 store；`TEMP/TMP=D:\Temp`）。
- `corepack pnpm dev`：Vite 代理已包含 `/conversations`、`/ask`、`/auth`、`/sources`、`/feedback`、`/admin`、`/knowledge`、`/metrics`、`/login`、`/logout`、`/livez`、`/readyz`、`/health`（双角色新增见开头的“双角色三页工作台”章节）。
- 强制登录真实预览：设置 `SECURITY_MODE=required`、`ADMIN_USERNAME`、`ADMIN_PASSWORD_HASH`（用
  `python scripts/hash_admin_password.py` 生成，不写库）、`CONVERSATION_DB_PATH`/`CHROMA_DIR` 到临时目录后
  `python -m uvicorn api:app --host 127.0.0.1 --port 18081`；浏览器打开 `/` 直接看到全屏登录页。
- `SECURITY_MODE=auto` 且本机 loopback 未配置凭据时 `/auth/status` 返回 `auth_required=false`，前端直接进入主界面，保持免登录兼容。

## 1. 选型与版本

| 项 | 选择 | 说明 |
| --- | --- | --- |
| 框架 | Vue 3.5.48 + Vite 8.4.6 + TypeScript 5.9.3 | 组合式 API + `<script setup>`，严格类型检查 |
| 状态 | Pinia 4.1.1（setup store） | 单一 `conversations` store 管理会话、消息、流式、认证、限流与健康状态 |
| 基础组件 | `ant-design-vue` 4.2.6 | ConfigProvider 主题 token + Button / Input / Alert / Drawer / Tooltip / Popover / Switch / Popconfirm / Modal（当前实现见 §0） |
| AI 组件 | **`ant-design-x-vue` 2.10.0**（精确锁定） | MIT；当前使用 `XProvider`、`Bubble.List`（#content 阅读卡插槽）、`Sender`（suffix/footer 定制）做组件级二开（早期使用过 Conversations/ThoughtChain/Sources，已由领域组件替代，见 §0） |
| Markdown | `markdown-it` 15.3.0（`html: false`）+ `dompurify` 3.5.3 | 原始 HTML 全部转义，DOMPurify 二次消毒，外链加 `target=_blank rel="noopener noreferrer nofollow"` |
| 测试 | `vitest` 5.1.2 + `@vue/test-utils` 2.6.0 + `happy-dom` 21.0.4 | 7 个文件 / 70 个用例（Node 单元 + happy-dom 组件；原 36 项语义保留适配，见 §0.6） |
| 包管理 | pnpm 12.31.0（`corepack pnpm`） | 提交 `pnpm-lock.yaml` 与 `pnpm-workspace.yaml`（`allowBuilds: core-js: false`，不运行其 postinstall） |
| Node | 本机验证 v22.23.5 | `engines.node >= 22.12.0`（Vite 8 要求） |

`ant-design-x-vue` 2.10.0 是 npm 上的 `latest`（核实时的最新稳定版），在 `frontend/package.json`
中写成精确版本 `"ant-design-x-vue": "2.10.0"`，并锁定 pnpm lockfile。

## 2. 目录结构

```text
frontend/
├─ index.html
├─ package.json                 # 精确锁定 ant-design-x-vue 2.10.0；scripts: dev/build/typecheck/test
├─ pnpm-lock.yaml               # 可复现依赖
├─ pnpm-workspace.yaml          # pnpm 12 build 策略（拒绝 core-js postinstall）
├─ vite.config.ts               # 开发代理（SSE 不缓冲）+ dist 构建
├─ vitest.config.ts
├─ tsconfig.json / env.d.ts
├─ public/favicon.svg
├─ README.md
├─ src/
│  ├─ main.ts
│  ├─ App.vue                   # XProvider + 布局 + 初始化 + 健康轮询（60s）+ 登录弹窗
│  ├─ api/
│  │  ├─ types.ts               # 契约类型
│  │  ├─ normalize.ts           # asRecord/asString/normalizeCitations 等
│  │  ├─ http.ts                # 同源相对路径、credentials same-origin、ApiError、Retry-After、可选 CSRF 头
│  │  ├─ sse.ts                 # ★ 唯一 SSE 解析与流式请求（SseParser / normalizeSseFrame / askConversationStream / askLegacyStream）
│  │  └─ conversations.ts       # 会话 CRUD、/login /logout、公开 /livez /readyz
│  ├─ stores/conversations.ts   # 会话/消息/流式/取消/重试/限流/认证/第一问自动标题
│  ├─ components/
│  │  ├─ AppHeader.vue          # 标题“LLM Compass · 学习笔记问答”+ 健康/就绪胶囊 + 登录/退出
│  │  ├─ ConversationSidebar.vue# Conversations：列表、新建、切换、重命名、删除确认
│  │  ├─ ChatPanel.vue          # Bubble.List、welcome/sample、错误 Alert、限流倒计时、引用抽屉
│  │  ├─ MessageItem.vue        # ThoughtChain 阶段、partial/拒答/错误/取消、引用、outcome、复制
│  │  ├─ CitationSources.vue    # Sources 组件（本地笔记无 URL，点击开抽屉）
│  │  ├─ CitationDrawer.vue     # 引用详情抽屉（文件名、摘要、score、其他字段）
│  │  ├─ Composer.vue           # Sender + “停止生成”/“发送”
│  │  └─ LoginModal.vue         # 401 后弹窗调用 POST /login，失败重试/限流倒计时/后端登录页链接
│  ├─ utils/
│  │  ├─ outcome.ts             # answered/partial/refusal/chat 分类与中性标签
│  │  ├─ stages.ts              # SSE stage → ThoughtChain 步骤（不伪造思考过程）
│  │  ├─ markdown.ts            # 安全 Markdown 渲染
│  │  ├─ format.ts              # 时间/耗时/引用字段防御性读取
│  │  └─ errors.ts              # ApiError → UiErrorInfo、认证/限流/兼容资格判定
│  ├─ types/ui.ts               # UiMessage/UiErrorInfo/RateLimitState/StageProgressItem
│  └─ styles/main.css           # 设计变量与布局（浅色专业风，响应式 ≤900px 抽屉式侧栏）
└─ tests/
   ├─ sse.spec.ts               # 11 个：帧/多行 data/token/final/partial/拒答/error/HTTP/分块/取消/旧接口/JSON 回退
   ├─ conversations.store.spec.ts # 19 个：CRUD/切换/历史回显/流式/拒答/错误/429/401/取消/重试/兼容模式/登录/健康
   └─ outcome.spec.ts           # 6 个：分类、阶段、错误分类辅助
```

## 3. 本地开发

```powershell
cd frontend
corepack pnpm install --frozen-lockfile
corepack pnpm dev        # http://127.0.0.1:5173
```

- 默认代理目标 `http://127.0.0.1:8000`，可用环境变量 `VITE_API_TARGET` 覆盖（例如 mock 联调用
  `$env:VITE_API_TARGET="http://127.0.0.1:8001"; corepack pnpm dev`）。
- 代理前缀：`/conversations`、`/ask`、`/auth`、`/login`、`/logout`、`/livez`、`/readyz`、`/health`；
  `changeOrigin: true`，`timeout`/`proxyTimeout` 300s。
- SSE 不缓冲：对 `/ask/stream` 与 `/conversations/{id}/ask` 设置 `Accept-Encoding: identity`、
  `Accept: text/event-stream`；对 `text/event-stream` 响应补 `Cache-Control: no-cache` 与
  `X-Accel-Buffering: no`。实测经代理逐帧到达（见 §8）。
- 浏览器始终访问 Vite 源 `http://127.0.0.1:5173`，Cookie 落在该源，`credentials: 'same-origin'` 可携带；
  开发模式下无需 CORS。
- 构建/运行默认 API base 为空字符串（同源相对路径 `/...`），不硬编码 `127.0.0.1:8000`；
  只有前后端分域时才设 `VITE_API_BASE`（此时需后端配合 CORS 与 `SameSite=None; Secure` Cookie）。

## 4. 构建与测试

```powershell
cd frontend
corepack pnpm typecheck  # vue-tsc --noEmit（0 错误）
corepack pnpm test       # vitest run（3 files / 36 tests 全过）
corepack pnpm build      # vue-tsc --noEmit && vite build → dist/
```

本次交付验证结果：

- `typecheck`：通过（exit 0）。
- `vitest run`：3 个测试文件、36 个用例全部通过。
- `vite build`：成功，产物位于 `frontend/dist/`（`index.html`、`assets/index-*.js`、`assets/index-*.css`、
  `favicon.svg`）；`dist/` 与 `node_modules/` 不提交（根 `.gitignore` 已追加两行）。
- 说明：`vite build` 产物 JS 约 1.0 MB（gzip ~336 KB），主要来自 ant-design-vue / ant-design-x-vue
  依赖（含 mermaid/prismjs 等声明依赖）；已把 chunk 警告阈值设为 1200 KB，功能不受影响。若后续需压缩
  首屏体积，可改为按需异步加载 Markdown 高亮/图表相关组件。

## 5. 与 FastAPI 合并托管（对齐契约 §4 与后端 `docs/CONVERSATION_API.md §6`）

后端只需在 `api.py` 的 `create_app` 中、`@app.get("/")` 之前加入（后端 `docs/CONVERSATION_API.md §6`
给出的最小合并片段）：

```python
from fastapi.staticfiles import StaticFiles

_dist = Path(__file__).resolve().parent / "frontend" / "dist"
if (_dist / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=str(_dist / "assets")), name="assets")

@app.get("/")
def index():
    if (_dist / "index.html").is_file():
        return FileResponse(_dist / "index.html")
    return FileResponse(Path(__file__).resolve().parent / "static" / "index.html")
```

要点：

- 生产请求全部走同源相对路径：`/conversations...`、`/ask/stream`、`/login`、`/logout`、`/livez`、`/readyz`；
  没有硬编码主机名，无 CORS / Cookie 跨域问题。
- Vite 默认 `base: '/'`，资源引用 `/assets/...`，与上面的 `app.mount("/assets", ...)` 对齐。
- `/login` 继续由后端提供登录页（`static/login.html`），Vue SPA 不抢占该路径；前端 401 时弹窗调用
  `POST /login`，并提供“改为打开后端登录页 `/login`”链接。
- `frontend/dist/index.html` 不存在时后端保持回退 `static/index.html`，行为不变。
- 前端不使用 `vue-router`，只有单页 `/`；`dist` 中无额外路由，无需 history fallback。

## 6. 认证、CSRF、限流与健康

> 当前实现已由全屏 `LoginView.vue` + `GET /auth/status` 生命周期接管登录视图，`LoginModal.vue` 已移除；
> 以下为初版弹窗时代的历史说明，保留以记录原契约对齐结论（SSE/CSRF/限流/健康语义仍适用），以 §0.4 为准。

### 认证（读 `api.py` 与 `SECURITY.md` 后实现）

- Cookie 名 `llm_compass_session`（HttpOnly、SameSite=Lax、Path=/、HTTPS 时 Secure）。所有请求使用
  `fetch(..., { credentials: 'same-origin' })`。
- `GET /conversations` 等返回 401 `AUTH_REQUIRED`：
  - store 设置 `authRequired = true` / `authMessage`，App 自动打开 `LoginModal`；
  - 弹窗内调用后端现有 `POST /login`（JSON `{username,password}`），显示 `AUTH_FAILED` 或
    `AUTH_RATE_LIMITED`（带 Retry-After 倒计时）；
  - 登录成功后加载会话列表；若之前有一轮提问因 401 失败，会**自动重试该问题**（保留在内存中的
    pending question），对应“弹窗内登录后重试”；
  - 同时提供“改为打开后端登录页 `/login?next=/`”链接，模态框关闭后聊天区/顶栏也有“登录”按钮。
- 顶栏“退出登录”调用 `POST /logout`，清理本地状态并重新初始化；强制认证下重新收到 401 会再次打开登录弹窗。
- **CSRF**：`SECURITY.md §9` 明确“当前无 CSRF token 字段：写操作靠 SameSite=Lax 会话 Cookie + 仅 JSON API 面”。
  因此当前不发送 CSRF 头；`src/api/http.ts` 仍保留可选兼容：若未来后端下发非 HttpOnly 的
  `csrf_token` 或 `XSRF-TOKEN` Cookie，会自动附加 `X-CSRF-Token` 请求头（不改当前行为）。

### 限流

- 429 `REQUEST_RATE_LIMITED`（HTTP 非 2xx 或流内 `error` 事件）：
  - 读取 `Retry-After` 响应头（秒数或 HTTP-date），其次 `details.retry_after_seconds` / 顶层
    `retry_after_seconds`，流内缺省时用 10s 兜底；
  - 聊天区底部显示 warning Alert 倒计时“请求过于频繁（REQUEST_RATE_LIMITED），请在 N 秒后重试”
    并展示 request_id；倒计时期间发送/重试按钮禁用，结束后自动恢复；
  - 对应助手消息同时显示错误卡片（错误码、request_id、重试按钮）。
- `AUTH_RATE_LIMITED`（登录失败限流）在登录弹窗内显示倒计时并禁用登录按钮。

### 健康/就绪

- 顶栏胶囊只调用公开的 `GET /livez` 与 `GET /readyz`（`_PUBLIC_PATHS`），绝不请求受保护的 `/metrics`，
  未登录不会因健康检查弹出 401；状态折叠为 服务就绪 / 服务未就绪 / 后端未连接 / 检查中，tooltip 展示
  code、request_id、最近检查时间；点击可手动刷新，页面挂载后每 60s 自动刷新。

## 7. SSE 字段对齐与防御性解析（`src/api/sse.ts`）

已只读核对后端 `llm-compass-conversation-api` 工作树 `docs/CONVERSATION_API.md` 的精确结构：

| 事件 | 后端精确字段 | 前端归一化 |
| --- | --- | --- |
| `meta` | `{event, conversation_id, request_id, protocol_version, elapsed_ms}` | `type:'meta'`，取 `conversationId/requestId/protocolVersion/elapsedMs` |
| `stage` | `{event, stage, status, elapsed_ms, duration_ms?}`；`stage` 为 `router/retrieve/grade/generation` | `type:'stage'`，`status` 归一 started/finished/error；UI 映射中文标签，未知 stage 原样展示 |
| `token` | `{event, text, index, stream_mode, elapsed_ms}`（增量字段 **`text`**） | `type:'token'`，优先 `text`，兼容 `content/delta/token/message/data` 及 `{delta:{content}}` |
| `final` | `{event, conversation_id, user_message_id, assistant_message_id, request_id, protocol_version, result, timing, usage, llm_attempts, llm_retries, stream_mode}`；`result` 与 `/ask` 同构（`answer/code/outcome/route/grade/sources/retrieved_count/partial_generation/...`），`sources` 为文件名字符串数组 | `type:'final'`：答案优先 `result.answer`，兼容 `answer/content/text/final_answer/output/response`；引用优先 `result.sources`（字符串→`{source}`，对象保留原字段），兼容 `citations/references/citation_list`；`outcome` 支持 `answered/no_answer/partial_answer/chat`；`partial_generation.mode` 作为 `partialMode` 回退；ID 从事件顶层或结果内读取 |
| `error` | `{event, conversation_id, request_id, error:{code,message,request_id,retryable,details,hint}, timing, stream_mode}` | `type:'error'`：支持嵌套 `error.error` 与扁平结构，读取 `details.retry_after_seconds` |

其他防御性行为：

- 帧解析：支持 `event:` 行 + 多行 `data:`（JSON 跨行按 `\n` 连接）、`\r\n`/`\n`/`\r`、注释行、
  `data: [DONE]`、跨 chunk 任意截断（含 `\r` 与 `\n` 被拆到两个 chunk）、流结束时无末尾空行的尾帧
  （`flush()`）；仅发 `data:` 行时按 payload 形状推断事件名。
- 非流式/`stream:false` 的 JSON 成功响应会归一化为 `final`；非法 JSON 抛 `INVALID_RESPONSE`。
- HTTP 非 2xx：解析统一 `CompassError` JSON 或纯文本错误，`request_id` 缺失时回退响应头 `X-Request-ID`。
- 流式正文以后端 `final.result.answer` 为准覆盖增量；若 `final` 没有任何答案字段（`answerFound=false`）
  且无 token，标记 `EMPTY_FINAL_ANSWER` 错误而不是假装成功。
- 流内 `error` 事件按后端约定**丢弃本轮乐观 token**（不渲染未落库文本），展示错误码/`request_id`/重试按钮；
  若 `error` 事件的 `code` 是语义拒答码（`INSUFFICIENT_EVIDENCE` / `EMPTY_KNOWLEDGE_BASE` / `NO_RETRIEVAL_RESULT`），
  前端防御性按中性拒答展示。
- 语义拒答（`outcome=no_answer` 或拒答码，非系统错误）用中性 `Alert(type="info")` 展示
  “证据不足，未强行作答”等标题与完整说明文案；即使后端只发 `final`（无 token）也完整展示。
- `partial`（`outcome=partial_answer` 或 `partial_mode/partial_generation.mode` 存在）展示醒目
  “部分回答（仅包含有据事实，已声明缺失项）”提示、证据覆盖百分比、证据缺口与模板降级说明。
- 阶段进度只用后端真实 `stage` 事件驱动 `ThoughtChain`（router=路由判断、retrieve=检索笔记、
  grade=评估证据、generation=生成回答；兼容 rewrite/answer/direct_answer 与未知 stage），不伪造思维链。

## 8. 本地 mock 联调与无头浏览器验收

mock 服务、验证脚本、截图均放在系统临时目录（`%TEMP%\llm-compass-vue-mock`，**未提交仓库**），
未占用 `127.0.0.1:8000`，未调用任何真实付费模型 API。

### 8.1 Mock FastAPI（127.0.0.1:8001）+ Vite dev（127.0.0.1:5173）

mock 实现契约全部端点，并严格按后端精确 SSE 结构发送（`token.text`、`final.result.answer`、
`final.result.sources` 为文件名数组、`error.error`、`conversation_id/user_message_id/assistant_message_id`、
`partial_generation`、`partial_mode` 等），另带 mock 控制端点（仅本地）模拟 404/401/429。

`verify_proxy.py` 经 Vite 代理（5173 → 8001）实测结果（全部断言通过）：

- SSE 经代理：`200`，`content-type: text/event-stream; charset=utf-8`，`cache-control: no-cache`，
  `x-accel-buffering: no`；总耗时约 2.2s、59 个事件；首事件约 8–14ms，首 token 约 370–383ms，
  末 token 约 2178–2200ms，token 到达跨度约 1794–1830ms —— 证明逐帧透传、未被代理缓冲。
- 阶段事件顺序 `router → retrieve → grade → generation`（started/finished 与 duration_ms）。
- 历史回读 `GET /conversations/{id}` 返回成对消息与 `citations: [{source}]`。
- 语义拒答：事件名 `meta, stage×6, final`（无 token），`outcome=no_answer, code=INSUFFICIENT_EVIDENCE`。
- partial：`outcome=partial_answer, partial_generation.mode=template_fallback, evidence_coverage=0.5, evidence_gaps=[…]`。
- 流内 error：`meta, stage×3, error`，`error.error.code=MODEL_TIMEOUT`，请求后消息数不变（不落库）。
- 429：状态 429，`Retry-After: 5`，`code=REQUEST_RATE_LIMITED`。
- 旧接口 `POST /ask/stream`：200 SSE，含 `final`，`outcome=chat`。
- PATCH 标题 / 非法标题 400 `INVALID_PARAMETER` / 404 `CONVERSATION_NOT_FOUND`（含流前 404 JSON）。
- 强制认证：未登录 `GET /conversations` 401 `AUTH_REQUIRED`；错误密码 401 `AUTH_FAILED`；
  正确密码 200 + `Set-Cookie: llm_compass_session=…; HttpOnly; Path=/; SameSite=lax`；带 Cookie 200；
  `POST /logout` 后旧 Cookie 401。

### 8.2 无头 Chrome CDP 页面验收（Chrome 159 headless，1440×960 与 390×844）

通过 CDP 实际点击/输入/等待流式完成并截图，**67 项断言全部通过，0 条 Vue/运行时 console 警告，0 个未捕获异常**：

- 初始加载标题/健康胶囊/会话列表；切换会话加载历史并回显 Markdown、Sources 引用（无 href）、outcome 标签、
  ThoughtChain 阶段步骤条；点击引用打开详情抽屉（显示文件名、无片段摘要提示）。
- 实时流式：阶段步骤条（含 generation 进行中）、token 增量、光标、**“停止生成”**按钮；完成后完整答案、
  引用、侧栏消息数更新（2 → 4）。
- 停止生成：点击“停止生成”后立即显示“已停止生成（以上为已接收的部分内容，未写入会话历史）”与“重新提问”，
  发送按钮恢复；点击“重新提问”替换失败轮次并正常完成，不重复插入用户消息。
- 流内错误：错误卡片显示 `MODEL_TIMEOUT`、request_id、提示与“重新提问”，未落库乐观 token 被清除，
  侧栏消息数不增加。
- 429：显示 `REQUEST_RATE_LIMITED` Alert 与倒计时，重试按钮禁用；约 5 秒倒计时结束后 Alert 消失、重试恢复可用。
- partial 会话（历史）：醒目“部分回答（仅包含有据事实，已声明缺失项）”、证据覆盖 50%、模板降级说明、缺口 chips、
  outcome 标签；拒答会话：中性 Alert“证据不足，未强行作答”+完整说明文案，无红色错误卡片。
- 新建会话：空状态引导与 4 个示例问题；首问后前端自动 `PATCH` 标题（不再停留在“新对话”）。
- 会话接口 404：明确错误 Alert（“加载会话失败（HTTP_404）”、request_id）+“重试”/“兼容模式继续”；
  显式进入兼容模式后经 `/ask/stream` 回答并带“兼容模式：本轮未保存到会话历史”标签；不静默丢会话 ID。
- 强制认证 401：自动弹登录弹窗；错误密码显示 `AUTH_FAILED`；正确密码登录后弹窗关闭、加载会话列表、
  auth 提示消失；`/login?next=/` 链接存在。
- 侧栏菜单：重命名弹窗保存生效；删除确认弹窗（含“删除后不可恢复”）确认后列表减少并自动切换会话。
- 移动端 390×844：侧栏默认收起，汉堡按钮可打开抽屉侧栏；顶栏标题/健康/退出按钮完成适配。

说明：以上为无头浏览器自动化验收（含截图查看布局），不是人工在真实桌面浏览器逐项点击；
未与后端分支合并运行（后端在并行工作树，本任务遵守白名单未改后端文件）。

## 9. 兼容旧接口 `/ask/stream` 与“不静默丢失会话 ID”

- 正常路径始终先确保有会话 ID（首次进入自动 `POST /conversations` 或提问前创建），再调用
  `POST /conversations/{id}/ask`。
- 若创建/列出会话接口不可达（如旧后端 404/405/501 或网络失败）：显示明确错误（code、message、request_id、
  重试按钮），**不会自动**改走 `/ask/stream`；用户可显式点击“兼容模式继续”或错误卡片上的
  “改用兼容接口临时提问”。兼容模式下有常驻提示条，回答带“兼容模式：本轮未保存到会话历史”标签，
  且保留/不破坏已有会话 ID 与列表。
- `askLegacyStream`（`POST /ask/stream`）与 `askConversationStream` 共用同一 SSE 解析器。

## 10. 与后端联调前需确认的清单

后端已完成精确字段同步（`fa51bc4` + `docs/CONVERSATION_API.md`，本前端已按该文档对接并通过 mock 等价结构验证）。
合并联调时仍需逐项确认：

1. **`result.sources` 与引用粒度**：当前后端 `final.result.sources` 为文件名字符串数组、历史
   `citations: [{source}]`，前端显示文件名、抽屉提示“未提供片段摘要”；若后续加入对象引用
   （`file/content/score` 等）前端已可直接展示摘要与 score，无需改动解析器。
2. **`final.result` 内是否会出现额外会话字段**：前端同时支持事件顶层与 `result` 内的
   `conversation_id / user_message_id / assistant_message_id`；需确认最终以顶层为准（与文档一致）。
3. **首问自动标题**：后端约定“提问不自动改标题”，前端首问落库后若标题仍为“新对话”会自行
   `PATCH /conversations/{id}`（去空白问题前 24 字符 + `…`）；需确认是否保留该行为及标题长度上限（80 内）。
4. **`stage` 事件集合**：文档为 `router/retrieve/grade/generation`；前端另兼容 `rewrite/answer/direct_answer`
   与任意未知 stage 原样展示；若后端新增阶段名，前端无需改动即可显示（中文标签可按需补充）。
5. **历史 `metadata` 可选字段**：前端可选读取 `metadata.stages` 渲染历史步骤条、读取
   `partial_generation/evidence_coverage/evidence_gaps` 增强 partial 提示；当前后端历史 metadata 仅保证
   `route/grade/retrieved_count/request_id/answerability?/partial_generation?`，缺失 `stages` 时不显示步骤条（已有回退）。
6. **429 `Retry-After`**：HTTP 429 读响应头（其次 details.retry_after_seconds）；流内 error 事件无
   `Retry-After` 头，前端按 `error.details.retry_after_seconds` 或 10s 兜底倒计时。
7. **CSRF**：当前后端无 CSRF token（`SECURITY.md §9`）。若合并后新增 CSRF 校验，请确认前端
   `http.ts` 的可选头名 `X-CSRF-Token` 与可读 Cookie 名 `csrf_token`/`XSRF-TOKEN` 是否匹配后端实现。
8. **`/login` 页面路由**：合并静态托管后 `/login` 仍需返回后端登录页（前端登录弹窗的“打开后端登录页”
   链接与未登录整页跳转都依赖它）。
9. **多轮会话改写耗时**：`POST /conversations/{id}/ask` 非首轮含 rewrite（短超时 10s），前端 Vite 代理
   timeout 与 UI 等待状态已兼容长耗时；取消时后端按契约不落库。
10. **真实模型输出与 `template_fallback` 文案**：前端按 `partial_generation.mode` 显示
    `llm_verified/llm_repaired/template_fallback` 说明；如后端新增 mode，按未知 mode 不显示额外说明。

## 11. 已知边界

- 未与后端并行分支合并运行（受文件白名单约束）；所有联调基于冻结契约与后端 `docs/CONVERSATION_API.md`
  的精确结构 + 本地 mock。
- 未调用真实付费模型 API；mock 仅验证链路、字段与 UI 交互，不代表真实模型回答质量。
- 未做人工真实浏览器点击验收，采用无头 Chrome 自动化点击/截图（见 §8.2）；截图与 mock 脚本在临时目录，未入库。
- 前端不处理 `/metrics`、`/docs` 等受保护接口，也不做用户注册/多用户/RBAC（与后端单管理员安全基线一致）。
- 生产构建未拆分路由/组件（无 vue-router），antd 相关依赖使主 chunk 约 1MB（gzip ~336KB）；可后续按需优化。
