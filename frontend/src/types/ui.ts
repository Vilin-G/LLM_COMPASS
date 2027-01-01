import type { Citation } from '@/api/types'

export type UiRole = 'user' | 'assistant'

export type UiMessageStatus = 'streaming' | 'done' | 'error' | 'cancelled'

export type StageItemStatus = 'started' | 'finished' | 'error' | 'aborted'

export interface StageProgressItem {
  stage: string
  label: string
  status: StageItemStatus
  durationMs?: number | null
  elapsedMs?: number | null
}

export interface UiErrorInfo {
  code: string
  message: string
  hint?: string | null
  requestId?: string | null
  status?: number | null
  retryable?: boolean | null
  retryAfterSeconds?: number | null
  details?: Record<string, unknown> | null
}

export interface UiMessage {
  id: string
  serverId?: string | null
  role: UiRole
  content: string
  createdAt: string
  status: UiMessageStatus
  outcome?: string | null
  code?: string | null
  partialMode?: string | null
  route?: string | null
  grade?: string | null
  answerability?: string | null
  evidenceCoverage?: number | null
  evidenceGaps?: string[]
  /** 证据门控说明（metadata.decision_reason / final.result.decision_reason）。 */
  decisionReason?: string | null
  /** 逐事实判定原始记录（metadata.fact_judgments / final.result.fact_judgments，展示层防御性解析）。 */
  factJudgments?: Array<Record<string, unknown>>
  partialGeneration?: Record<string, unknown> | null
  /** 服务端最终结果里的候选片段数（metadata.retrieved_count / final.retrievedCount），缺失为 null。 */
  retrievedCount?: number | null
  /** 本轮 token 的真实 stream_mode（live / verified_buffered / fallback_single_chunk / buffered_final）。 */
  streamMode?: string | null
  citations: Citation[]
  stages: StageProgressItem[]
  requestId?: string | null
  conversationId?: string | null
  userMessageId?: string | null
  assistantMessageId?: string | null
  timing?: Record<string, unknown> | null
  error?: UiErrorInfo | null
  /** 助手消息对应的提问，用于失败/停止后的“重新提问”。 */
  question?: string | null
  /** 兼容模式（/ask/stream）本轮，不写入会话历史。 */
  legacy?: boolean
}

export interface RateLimitState {
  code: string
  message: string
  requestId?: string | null
  until: number
  retryAfterSeconds: number
}
