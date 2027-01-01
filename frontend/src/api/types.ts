/** 冻结 API 契约（llm-compass-conversation-api-spec.md v1）的数据类型。 */

export interface ConversationSummary {
  id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
}

/**
 * 引用对象沿用 /ask 返回结构里的引用字段（不破坏原有字段，可原样保留）。
 * 常见字段：source / file / content / score 等；展示层统一通过 utils/format.ts 读取。
 */
export interface Citation {
  source?: string
  file?: string
  content?: string
  score?: number
  [key: string]: unknown
}

export interface ConversationMessage {
  id: string
  role: 'user' | 'assistant' | string
  content: string
  created_at: string
  outcome?: string | null
  partial_mode?: string | null
  code?: string | null
  citations?: Citation[]
  metadata?: Record<string, unknown> | null
}

export interface ConversationDetail {
  id: string
  title: string
  created_at: string
  updated_at: string
  messages: ConversationMessage[]
}

export type HealthStatus = 'unknown' | 'ok' | 'degraded' | 'offline'

export interface HealthInfo {
  status: HealthStatus
  live: boolean
  ready: boolean
  code?: string | null
  requestId?: string | null
  checkedAt: number
  /** 已登录/免登录时由 /readyz 返回的已索引 chunks 数；未登录最小就绪响应中为 null。 */
  chunkCount?: number | null
  retrievalMode?: string | null
}

export type AuthRole = 'admin' | 'guest'

/** GET /auth/status 最小认证状态（公开，不占问答限流额度）。 */
export interface AuthStatus {
  authRequired: boolean
  authenticated: boolean
  username: string | null
  role: AuthRole | null
  subjectId: string | null
  guestAccessEnabled: boolean
}

/** GET /sources/preview 只读来源片段预览（仅内存已索引 chunks 的真实片段）。 */
export interface SourcePreviewChunk {
  index: number
  text: string
  truncated: boolean
}

export interface SourcePreview {
  source: string
  chunks: SourcePreviewChunk[]
  total_chunks: number
  returned_chunks: number
  max_chunks: number
  max_chars: number
}

/* ------------------------------ 双角色 / 反馈 / 资料库 / 管理端 ------------------------------ */

export type FeedbackRating = 'up' | 'down'

export type FeedbackReason =
  | 'off_topic'
  | 'wrong_refusal'
  | 'wrong_citation'
  | 'incomplete'
  | 'other'

export interface FeedbackEntry {
  messageId: string
  rating: FeedbackRating
  reason: string | null
  comment: string | null
}

export interface KnowledgeSource {
  source: string
  title: string
  chunk_count: number
  preview: string
}

export interface KnowledgeSources {
  chunkCount: number
  notesFingerprint: string
  sources: KnowledgeSource[]
}

export interface MetricsSnapshot {
  uptimeSeconds: number | null
  requestsTotal: number | null
  errorsTotal: number | null
  inFlight: number | null
  peakInFlight: number | null
  byCode: Record<string, number>
  byHttpStatus: Record<string, number>
  latencyCount: number | null
  latencyAvgMs: number | null
  latencyMaxMs: number | null
}

export interface AdminLimits {
  askRateLimit: number | null
  askRateWindowSeconds: number | null
  guestAskRateLimit: number | null
  guestAskRateWindowSeconds: number | null
  guestAccessEnabled: boolean | null
}

export interface AdminHealthSummary {
  raw: Record<string, unknown>
  indexChunkCount: number | null
  indexNotesFingerprint: string
  retrieval: Record<string, unknown>
  config: Record<string, unknown>
  concurrency: Record<string, unknown>
}

export interface AdminOverview {
  health: AdminHealthSummary
  diskNotesFingerprint: string
  indexDirty: boolean
  metrics: MetricsSnapshot
  limits: AdminLimits
}

export interface IndexRefreshResult {
  chunkCount: number | null
  notesFingerprint: string
  rebuilt: boolean
  incremental: boolean
  chunksAdded: number
  chunksUpdated: number
  chunksDeleted: number
  chunksUnchanged: number
  durationMs: number | null
  rebuildReason: string | null
}

export interface AdminNoteResult {
  filename: string
  bytes: number | null
  action: string
  syncNow: boolean
  refresh: IndexRefreshResult | null
}

export interface AdminSessionItem {
  sessionId: string
  username: string
  subjectId: string
  role: AuthRole | string
  /** 归一化为 Unix 毫秒时间戳（兼容秒浮点数与 ISO 字符串）。 */
  createdAt: number | null
  lastSeenAt: number | null
  idleExpiresAt: number | null
  absoluteExpiresAt: number | null
  current: boolean
}

export interface AdminFeedbackItem {
  id: string
  owner: string
  messageId: string
  conversationId: string
  outcome: string
  rating: FeedbackRating | string
  reason: string | null
  comment: string | null
  questionSnapshot: string
  createdAt: string
}

export interface AdminFeedbackList {
  total: number
  items: AdminFeedbackItem[]
}

export interface AdminAuditRecord {
  ts: string | number | null
  event: string
  result: string
  ip: string
  subjectFp: string
  raw: Record<string, unknown>
}
