/** 会话管理 REST、认证与健康检查（全部同源相对路径 + credentials: same-origin）。 */

import {
  ApiError,
  apiFetch,
  getAuthStatus,
  getSourcePreview,
  parseErrorResponse,
  readJsonSafely,
  requestJson,
} from './http'
import type {
  AuthRole,
  ConversationDetail,
  ConversationMessage,
  ConversationSummary,
  Citation,
  HealthInfo,
} from './types'
import {
  asNumber,
  asRecord,
  asString,
  normalizeCitations,
  type UnknownRecord,
} from './normalize'

// 新增的两个最小只读端点实现集中在 http.ts，这里统一从 API 层导出。
export { getAuthStatus, getSourcePreview }

/* ---------------------------- 响应归一化 ---------------------------- */

function unwrapList(body: unknown): unknown[] {
  if (Array.isArray(body)) return body
  const record = asRecord(body)
  if (!record) return []
  for (const key of ['conversations', 'items', 'results', 'data']) {
    const value = record[key]
    if (Array.isArray(value)) return value
    if (key === 'data' && value && typeof value === 'object') {
      const nested = unwrapList(value)
      if (nested.length > 0) return nested
    }
  }
  return []
}

function unwrapItem(body: unknown): UnknownRecord | null {
  const record = asRecord(body)
  if (!record) return null
  if (typeof record.id === 'string' && record.id) return record
  for (const key of ['conversation', 'item', 'data', 'result']) {
    const nested = asRecord(record[key])
    if (nested && (typeof nested.id === 'string' || typeof nested.title === 'string' || Array.isArray(nested.messages))) {
      return nested
    }
  }
  return record
}

function parseSummary(raw: unknown): ConversationSummary | null {
  const record = asRecord(raw)
  if (!record) return null
  const id = asString(record.id)
  if (!id) return null
  return {
    id,
    title: asString(record.title) ?? '新对话',
    created_at: asString(record.created_at) ?? asString(record.createdAt) ?? '',
    updated_at:
      asString(record.updated_at) ??
      asString(record.updatedAt) ??
      asString(record.created_at) ??
      '',
    message_count: asNumber(record.message_count) ?? asNumber(record.messageCount) ?? 0,
  }
}

function parseMessage(raw: unknown, index: number): ConversationMessage | null {
  const record = asRecord(raw)
  if (!record) return null
  const roleRaw = (asString(record.role) ?? '').toLowerCase()
  const role = roleRaw === 'user' ? 'user' : 'assistant'
  const metadata = asRecord(record.metadata)
  const id = asString(record.id) ?? `history-${role}-${index}`
  let citations: Citation[] = normalizeCitations(record.citations)
  if (citations.length === 0 && metadata) {
    citations = normalizeCitations(
      metadata.citations ?? metadata.sources ?? metadata.references,
    )
  }
  return {
    id,
    role,
    content: asString(record.content) ?? '',
    created_at: asString(record.created_at) ?? asString(record.createdAt) ?? '',
    outcome: asString(record.outcome) ?? asString(metadata?.outcome) ?? null,
    partial_mode:
      asString(record.partial_mode) ??
      asString(record.partialMode) ??
      asString(metadata?.partial_mode) ??
      null,
    code: asString(record.code) ?? asString(metadata?.code) ?? null,
    citations,
    metadata,
  }
}

function parseDetail(raw: unknown): ConversationDetail | null {
  const record = unwrapItem(raw)
  if (!record) return null
  const id = asString(record.id)
  if (!id) return null
  const messagesRaw = Array.isArray(record.messages) ? record.messages : []
  const messages: ConversationMessage[] = []
  messagesRaw.forEach((item, index) => {
    const parsed = parseMessage(item, index)
    if (parsed) messages.push(parsed)
  })
  return {
    id,
    title: asString(record.title) ?? '新对话',
    created_at: asString(record.created_at) ?? asString(record.createdAt) ?? '',
    updated_at:
      asString(record.updated_at) ??
      asString(record.updatedAt) ??
      asString(record.created_at) ??
      '',
    messages,
  }
}

function invalidResponse(message: string, raw?: unknown): ApiError {
  return new ApiError({
    status: 200,
    code: 'INVALID_RESPONSE',
    message,
    raw,
  })
}

/* ------------------------------ 会话 CRUD ------------------------------ */

export async function listConversations(): Promise<ConversationSummary[]> {
  const body = await requestJson<unknown>('/conversations', { method: 'GET' })
  return unwrapList(body)
    .map(parseSummary)
    .filter((item): item is ConversationSummary => item !== null)
    .sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0))
}

export async function createConversation(title?: string): Promise<ConversationSummary> {
  const payload = title && title.trim() ? { title: title.trim() } : {}
  const body = await requestJson<unknown>('/conversations', {
    method: 'POST',
    json: payload,
  })
  const summary = parseSummary(unwrapItem(body))
  if (!summary) throw invalidResponse('创建会话的响应缺少会话 ID', body)
  return summary
}

export async function getConversation(conversationId: string): Promise<ConversationDetail> {
  const id = encodeURIComponent(conversationId)
  const body = await requestJson<unknown>(`/conversations/${id}`, { method: 'GET' })
  const detail = parseDetail(body)
  if (!detail) throw invalidResponse('会话详情响应格式异常', body)
  return detail
}

export async function renameConversation(
  conversationId: string,
  title: string,
): Promise<ConversationSummary> {
  const id = encodeURIComponent(conversationId)
  const body = await requestJson<unknown>(`/conversations/${id}`, {
    method: 'PATCH',
    json: { title },
  })
  const summary = parseSummary(unwrapItem(body))
  if (!summary) throw invalidResponse('重命名会话的响应格式异常', body)
  return summary
}

export async function deleteConversation(
  conversationId: string,
): Promise<{ deleted: boolean; id: string }> {
  const id = encodeURIComponent(conversationId)
  const response = await apiFetch(`/conversations/${id}`, { method: 'DELETE' })
  if (!response.ok) throw await parseErrorResponse(response)
  const body = await readJsonSafely(response)
  const record = asRecord(body)
  return {
    deleted: record ? record.deleted !== false : true,
    id: asString(record?.id) ?? conversationId,
  }
}

/* ------------------------------ 认证 ------------------------------ */

export interface LoginResult {
  username: string | null
  role: AuthRole | null
  subjectId: string | null
  requestId?: string | null
}

export async function login(username: string, password: string): Promise<LoginResult> {
  const body = await requestJson<unknown>('/login', {
    method: 'POST',
    json: { username, password },
  })
  const record = asRecord(body)
  const rawRole = asString(record?.role)
  const role: AuthRole | null =
    rawRole === 'admin' || rawRole === 'guest' ? rawRole : null
  const subjectId =
    asString(record?.subject_id) ?? asString(record?.subjectId) ?? null
  return {
    username: asString(record?.username) ?? null,
    role,
    subjectId,
    requestId: asString(record?.request_id) ?? null,
  }
}

export async function logout(): Promise<void> {
  const response = await apiFetch('/logout', { method: 'POST' })
  if (!response.ok) {
    // 已退出/未登录时不阻塞前端清理；仅抛出非认证类错误。
    if (response.status !== 401 && response.status !== 404) {
      throw await parseErrorResponse(response)
    }
  }
}

/* ------------------------------ 健康状态 ------------------------------ */

/**
 * 只调用公开的 /livez 与 /readyz（最小公开状态），绝不请求受保护的 /metrics，
 * 未登录时不触发 401 登录弹窗/错误提示；任何异常都折叠成状态对象。
 */
export async function checkHealth(): Promise<HealthInfo> {
  const checkedAt = Date.now()
  let liveResponse: Response
  try {
    liveResponse = await apiFetch('/livez', { method: 'GET' })
  } catch {
    return {
      status: 'offline',
      live: false,
      ready: false,
      code: 'NETWORK_ERROR',
      checkedAt,
    }
  }
  const liveBody = await readJsonSafely(liveResponse)
  const liveRecord = asRecord(liveBody)
  let liveRequestId = asString(liveRecord?.request_id) ?? null
  if (!liveResponse.ok) {
    return {
      status: 'degraded',
      live: true,
      ready: false,
      code: asString(liveRecord?.code) ?? `HTTP_${liveResponse.status}`,
      requestId: liveRequestId,
      checkedAt,
    }
  }

  let readyResponse: Response
  try {
    readyResponse = await apiFetch('/readyz', { method: 'GET' })
  } catch {
    return {
      status: 'degraded',
      live: true,
      ready: false,
      code: 'NETWORK_ERROR',
      requestId: liveRequestId,
      checkedAt,
    }
  }
  const readyBody = await readJsonSafely(readyResponse)
  const readyRecord = asRecord(readyBody)
  const requestId = asString(readyRecord?.request_id) ?? liveRequestId
  liveRequestId = requestId
  const statusText = (asString(readyRecord?.status) ?? '').toLowerCase()
  const ready = readyResponse.ok && (statusText === 'ready' || statusText === 'ok')
  const indexRecord = asRecord(readyRecord?.index)
  const chunkCount =
    asNumber(indexRecord?.chunk_count) ??
    asNumber(indexRecord?.chunkCount) ??
    asNumber(readyRecord?.chunk_count) ??
    null
  const retrievalRecord = asRecord(readyRecord?.retrieval)
  const retrievalMode = asString(retrievalRecord?.mode) ?? null
  if (ready) {
    return {
      status: 'ok',
      live: true,
      ready: true,
      code: asString(readyRecord?.code) ?? 'OK',
      requestId,
      checkedAt,
      chunkCount,
      retrievalMode,
    }
  }
  return {
    status: 'degraded',
    live: true,
    ready: false,
    code:
      asString(readyRecord?.code) ??
      (readyRecord ? asString(readyRecord?.status) : null) ??
      `HTTP_${readyResponse.status}`,
    requestId,
    checkedAt,
    chunkCount,
    retrievalMode,
  }
}
