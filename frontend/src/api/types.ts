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

/** GET /auth/status 最小认证状态（公开，不占问答限流额度）。 */
export interface AuthStatus {
  authRequired: boolean
  authenticated: boolean
  username: string | null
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
