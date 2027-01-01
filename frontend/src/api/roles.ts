/**
 * 双角色 / 用户反馈 / 知识资料库 / 管理端接口（严格按 roles 契约实现）。
 *
 * 所有调用都走 http.ts 的同源相对路径与统一错误解析（ApiError.status / code 为主判定依据）。
 * 响应解析全部防御性收窄：字段缺失时降级为空值，绝不编造数值。
 */

import { ApiError, requestJson } from './http'
import {
  asBoolean,
  asNumber,
  asRecord,
  asString,
  type UnknownRecord,
} from './normalize'
import type {
  AdminAuditRecord,
  AdminFeedbackItem,
  AdminFeedbackList,
  AdminLimits,
  AdminNoteResult,
  AdminOverview,
  AdminSessionItem,
  AuthRole,
  FeedbackEntry,
  FeedbackRating,
  FeedbackReason,
  IndexRefreshResult,
  KnowledgeSource,
  KnowledgeSources,
  MetricsSnapshot,
} from './types'

function invalidShape(message: string, raw?: unknown): ApiError {
  return new ApiError({
    status: 200,
    code: 'INVALID_RESPONSE',
    message,
    raw,
  })
}

function recordOf(body: unknown, message: string): UnknownRecord {
  const record = asRecord(body)
  if (!record) throw invalidShape(message, body)
  return record
}

function parseRole(value: unknown): AuthRole | null {
  return value === 'admin' || value === 'guest' ? value : null
}

function parseFeedbackRating(value: unknown): FeedbackRating | null {
  return value === 'up' || value === 'down' ? value : null
}

function nullableString(value: unknown): string | null {
  if (typeof value !== 'string') return null
  return value
}

function parseNumberRecord(value: unknown): Record<string, number> {
  const record = asRecord(value)
  if (!record) return {}
  const out: Record<string, number> = {}
  for (const [key, raw] of Object.entries(record)) {
    const num = asNumber(raw)
    if (num !== null) out[key] = num
  }
  return out
}

/** 把 Unix 秒（浮点/整数）、毫秒或 ISO 字符串容错归一化为 Unix 毫秒时间戳。 */
export function parseTimestampToMs(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value > 1e12 ? value : value * 1000
  }
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!trimmed) return null
    const numeric = Number(trimmed)
    if (Number.isFinite(numeric)) {
      return numeric > 1e12 ? numeric : numeric * 1000
    }
    const parsed = Date.parse(trimmed)
    return Number.isNaN(parsed) ? null : parsed
  }
  return null
}

/* ------------------------------ 访客进入 ------------------------------ */

export interface GuestLoginResult {
  username: string
  role: 'guest'
  subjectId: string | null
}

export async function loginAsGuest(): Promise<GuestLoginResult> {
  const body = await requestJson<unknown>('/auth/guest', {
    method: 'POST',
    json: {},
  })
  const record = recordOf(body, '访客登录响应格式异常')
  return {
    username: asString(record.username) ?? 'guest',
    role: 'guest',
    subjectId: asString(record.subject_id) ?? asString(record.subjectId) ?? null,
  }
}

/* ------------------------------ 反馈 ------------------------------ */

function parseFeedbackEntry(record: UnknownRecord): FeedbackEntry | null {
  const messageId = asString(record.message_id) ?? asString(record.messageId)
  const rating = parseFeedbackRating(record.rating)
  if (!messageId || !rating) return null
  return {
    messageId,
    rating,
    reason: nullableString(record.reason),
    comment: nullableString(record.comment),
  }
}

export interface SubmitFeedbackInput {
  message_id: string
  rating: FeedbackRating
  reason?: FeedbackReason
  comment?: string | null
}

export async function submitFeedback(input: SubmitFeedbackInput): Promise<FeedbackEntry> {
  const payload: Record<string, unknown> = {
    message_id: input.message_id,
    rating: input.rating,
  }
  if (input.rating === 'down' && input.reason) payload.reason = input.reason
  if (typeof input.comment === 'string' && input.comment.trim() !== '') {
    payload.comment = input.comment.trim()
  }
  const body = await requestJson<unknown>('/feedback', {
    method: 'POST',
    json: payload,
  })
  const record = recordOf(body, '反馈提交响应格式异常')
  const item = asRecord(record.item)
  const entry = item ? parseFeedbackEntry(item) : null
  if (!entry) throw invalidShape('反馈提交响应缺少 item', body)
  return entry
}

export async function getMyFeedback(): Promise<FeedbackEntry[]> {
  const body = await requestJson<unknown>('/feedback/mine', { method: 'GET' })
  const record = asRecord(body)
  const rawItems = Array.isArray(record?.items)
    ? (record.items as unknown[])
    : Array.isArray(body)
      ? (body as unknown[])
      : []
  const out: FeedbackEntry[] = []
  for (const raw of rawItems) {
    const rec = asRecord(raw)
    if (!rec) continue
    const entry = parseFeedbackEntry(rec)
    if (entry) out.push(entry)
  }
  return out
}

/* ------------------------------ 知识资料库 ------------------------------ */

function sourceStem(source: string): string {
  const base = source.split(/[\\/]/).pop() ?? source
  const dot = base.lastIndexOf('.')
  return dot > 0 ? base.slice(0, dot) : base
}

export async function getKnowledgeSources(): Promise<KnowledgeSources> {
  const body = await requestJson<unknown>('/knowledge/sources', { method: 'GET' })
  const record = recordOf(body, '知识资料库响应格式异常')
  const rawSources = Array.isArray(record.sources) ? record.sources : []
  const sources: KnowledgeSource[] = []
  for (const raw of rawSources) {
    const rec = asRecord(raw)
    if (!rec) continue
    const source = asString(rec.source)
    if (!source) continue
    sources.push({
      source,
      title: asString(rec.title) ?? sourceStem(source),
      chunk_count: asNumber(rec.chunk_count) ?? 0,
      preview: asString(rec.preview) ?? '',
    })
  }
  return {
    chunkCount: asNumber(record.chunk_count) ?? 0,
    notesFingerprint:
      asString(record.notes_fingerprint) ?? asString(record.notesFingerprint) ?? '',
    sources,
  }
}

/* ------------------------------ 管理端：概览 / 索引 / 笔记 ------------------------------ */

function parseMetrics(value: unknown): MetricsSnapshot {
  const record = asRecord(value) ?? {}
  const latency = asRecord(record.latency_ms) ?? {}
  return {
    uptimeSeconds: asNumber(record.uptime_seconds),
    requestsTotal: asNumber(record.requests_total),
    errorsTotal: asNumber(record.errors_total),
    inFlight: asNumber(record.in_flight),
    peakInFlight: asNumber(record.peak_in_flight),
    byCode: parseNumberRecord(record.by_code),
    byHttpStatus: parseNumberRecord(record.by_http_status),
    latencyCount: asNumber(latency.count),
    latencyAvgMs: asNumber(latency.avg),
    latencyMaxMs: asNumber(latency.max),
  }
}

function parseLimits(value: unknown): AdminLimits {
  const record = asRecord(value) ?? {}
  const guestEnabled = asBoolean(record.guest_access_enabled)
  return {
    askRateLimit: asNumber(record.ask_rate_limit),
    askRateWindowSeconds: asNumber(record.ask_rate_window_seconds),
    guestAskRateLimit: asNumber(record.guest_ask_rate_limit),
    guestAskRateWindowSeconds: asNumber(record.guest_ask_rate_window_seconds),
    guestAccessEnabled: guestEnabled,
  }
}

export async function getAdminOverview(): Promise<AdminOverview> {
  const body = await requestJson<unknown>('/admin/overview', { method: 'GET' })
  const record = recordOf(body, '管理概览响应格式异常')
  const health = asRecord(record.health) ?? {}
  const index = asRecord(health.index) ?? {}
  return {
    health: {
      raw: health,
      indexChunkCount: asNumber(index.chunk_count),
      indexNotesFingerprint: asString(index.notes_fingerprint) ?? '',
      retrieval: asRecord(health.retrieval) ?? {},
      config: asRecord(health.config) ?? {},
      concurrency: asRecord(health.concurrency) ?? {},
    },
    diskNotesFingerprint:
      asString(record.disk_notes_fingerprint) ??
      asString(record.diskNotesFingerprint) ??
      '',
    indexDirty: record.index_dirty === true || record.indexDirty === true,
    metrics: parseMetrics(record.metrics),
    limits: parseLimits(record.limits),
  }
}

export function parseIndexRefresh(raw: unknown): IndexRefreshResult {
  const record = asRecord(raw) ?? {}
  const incrementalRaw = record.incremental
  return {
    chunkCount: asNumber(record.chunk_count),
    notesFingerprint:
      asString(record.notes_fingerprint) ?? asString(record.notesFingerprint) ?? '',
    rebuilt: record.rebuilt === true,
    // 契约保证 incremental 字段；旧响应缺失时不误报“全量重建”。
    incremental: incrementalRaw === undefined ? true : incrementalRaw === true,
    chunksAdded: asNumber(record.chunks_added) ?? 0,
    chunksUpdated: asNumber(record.chunks_updated) ?? 0,
    chunksDeleted: asNumber(record.chunks_deleted) ?? 0,
    chunksUnchanged: asNumber(record.chunks_unchanged) ?? 0,
    durationMs: asNumber(record.duration_ms) ?? asNumber(record.durationMs),
    rebuildReason: asString(record.rebuild_reason) ?? asString(record.rebuildReason),
  }
}

export async function refreshAdminIndex(): Promise<IndexRefreshResult> {
  const body = await requestJson<unknown>('/admin/index/refresh', {
    method: 'POST',
    json: {},
  })
  return parseIndexRefresh(body)
}

export interface CreateNoteInput {
  filename: string
  content: string
  overwrite: boolean
  sync_now: boolean
}

export async function createAdminNote(input: CreateNoteInput): Promise<AdminNoteResult> {
  const body = await requestJson<unknown>('/admin/notes', {
    method: 'POST',
    json: {
      filename: input.filename,
      content: input.content,
      overwrite: input.overwrite,
      sync_now: input.sync_now,
    },
  })
  const record = recordOf(body, '笔记写入响应格式异常')
  const refresh = asRecord(record.refresh)
  return {
    filename: asString(record.filename) ?? input.filename,
    bytes: asNumber(record.bytes),
    action: asString(record.action) ?? '',
    syncNow: record.sync_now === true,
    refresh: refresh ? parseIndexRefresh(refresh) : null,
  }
}

/* ------------------------------ 管理端：会话 / 主体吊销 ------------------------------ */

function parseSession(raw: unknown): AdminSessionItem | null {
  const record = asRecord(raw)
  if (!record) return null
  const sessionId = asString(record.session_id) ?? asString(record.sessionId)
  if (!sessionId) return null
  const username = asString(record.username) ?? ''
  const subjectId = asString(record.subject_id) ?? asString(record.subjectId) ?? username
  return {
    sessionId,
    username,
    subjectId,
    role: parseRole(record.role) ?? asString(record.role) ?? 'admin',
    createdAt: parseTimestampToMs(record.created_at ?? record.createdAt),
    lastSeenAt: parseTimestampToMs(record.last_seen_at ?? record.lastSeenAt),
    idleExpiresAt: parseTimestampToMs(record.idle_expires_at ?? record.idleExpiresAt),
    absoluteExpiresAt: parseTimestampToMs(
      record.absolute_expires_at ?? record.absoluteExpiresAt,
    ),
    current: record.current === true,
  }
}

export async function listAdminSessions(): Promise<AdminSessionItem[]> {
  const body = await requestJson<unknown>('/admin/sessions', { method: 'GET' })
  const record = asRecord(body)
  const rawItems = Array.isArray(record?.items)
    ? (record.items as unknown[])
    : Array.isArray(body)
      ? (body as unknown[])
      : []
  return rawItems
    .map(parseSession)
    .filter((item): item is AdminSessionItem => item !== null)
}

export async function revokeAdminSession(
  sessionId: string,
): Promise<{ sessionId: string; revoked: boolean }> {
  const id = encodeURIComponent(sessionId)
  const body = await requestJson<unknown>(`/admin/sessions/${id}`, { method: 'DELETE' })
  const record = asRecord(body)
  return {
    sessionId: asString(record?.session_id) ?? sessionId,
    revoked: record?.revoked !== false,
  }
}

export async function revokeAdminSubject(
  subjectId: string,
): Promise<{ subjectId: string; revokedCount: number }> {
  const body = await requestJson<unknown>('/admin/subjects/revoke', {
    method: 'POST',
    json: { subject_id: subjectId },
  })
  const record = asRecord(body)
  return {
    subjectId: asString(record?.subject_id) ?? subjectId,
    revokedCount: asNumber(record?.revoked_count) ?? 0,
  }
}

/* ------------------------------ 管理端：反馈收件箱 / 审计流 ------------------------------ */

function parseAdminFeedbackItem(raw: unknown): AdminFeedbackItem | null {
  const record = asRecord(raw)
  if (!record) return null
  const id = asString(record.id)
  const messageId = asString(record.message_id) ?? asString(record.messageId)
  const rating = parseFeedbackRating(record.rating)
  if (!id || !messageId || !rating) return null
  return {
    id,
    owner: asString(record.owner) ?? '',
    messageId,
    conversationId:
      asString(record.conversation_id) ?? asString(record.conversationId) ?? '',
    outcome: asString(record.outcome) ?? '',
    rating,
    reason: nullableString(record.reason),
    comment: nullableString(record.comment),
    questionSnapshot:
      asString(record.question_snapshot) ?? asString(record.questionSnapshot) ?? '',
    createdAt: asString(record.created_at) ?? asString(record.createdAt) ?? '',
  }
}

export interface AdminFeedbackQuery {
  rating?: FeedbackRating
  limit?: number
}

export async function listAdminFeedback(
  query: AdminFeedbackQuery = {},
): Promise<AdminFeedbackList> {
  const params = new URLSearchParams()
  if (query.rating === 'up' || query.rating === 'down') params.set('rating', query.rating)
  if (typeof query.limit === 'number' && Number.isFinite(query.limit)) {
    params.set('limit', String(Math.trunc(query.limit)))
  }
  const qs = params.toString()
  const body = await requestJson<unknown>(
    `/admin/feedback${qs ? `?${qs}` : ''}`,
    { method: 'GET' },
  )
  const record = asRecord(body) ?? {}
  const rawItems = Array.isArray(record.items) ? record.items : []
  const items: AdminFeedbackItem[] = []
  for (const raw of rawItems) {
    const parsed = parseAdminFeedbackItem(raw)
    if (parsed) items.push(parsed)
  }
  return {
    total: asNumber(record.total) ?? items.length,
    items,
  }
}

export async function listAdminAudit(limit = 50): Promise<AdminAuditRecord[]> {
  const safeLimit = Number.isFinite(limit) ? Math.min(Math.max(Math.trunc(limit), 1), 200) : 50
  const body = await requestJson<unknown>(`/admin/audit?limit=${safeLimit}`, {
    method: 'GET',
  })
  const record = asRecord(body)
  const rawItems = Array.isArray(record?.items)
    ? (record.items as unknown[])
    : Array.isArray(body)
      ? (body as unknown[])
      : []
  const out: AdminAuditRecord[] = []
  for (const raw of rawItems) {
    const rec = asRecord(raw)
    if (!rec) continue
    const event = asString(rec.event)
    if (!event) continue
    const tsValue = rec.ts
    out.push({
      ts:
        typeof tsValue === 'number' || typeof tsValue === 'string' ? tsValue : null,
      event,
      result: asString(rec.result) ?? '',
      ip: asString(rec.ip) ?? '',
      subjectFp: asString(rec.subject_fp) ?? asString(rec.subjectFp) ?? '',
      raw: rec,
    })
  }
  return out
}
