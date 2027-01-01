/**
 * HTTP 基础设施：同源相对路径、Cookie（credentials: same-origin）、统一错误体解析、
 * 429 Retry-After 解析与可选的 CSRF 头读取。
 *
 * 认证/CSRF 结论（读 api.py 与 SECURITY.md 确认）：
 * - 登录 POST /login 成功后发放 HttpOnly Cookie `llm_compass_session`（SameSite=Lax, Path=/）。
 * - 当前后端没有 CSRF token 字段（SECURITY.md §9：写操作靠 SameSite=Lax + 仅 JSON API 面）。
 * - 仍保留可选 CSRF 头：若未来后端引入非 HttpOnly 的 csrf_token / XSRF-TOKEN Cookie，
 *   自动附加 `X-CSRF-Token` 头，不改变当前行为。
 */

const rawBase = (import.meta.env?.VITE_API_BASE as string | undefined) ?? ''

/** 默认空字符串 = 同源相对路径；生产由 FastAPI 托管 dist，不硬编码主机名。 */
export const API_BASE = rawBase.replace(/\/+$/, '')

export function apiUrl(path: string): string {
  const normalized = path.startsWith('/') ? path : `/${path}`
  return API_BASE ? `${API_BASE}${normalized}` : normalized
}

export interface ApiErrorInit {
  status?: number | null
  code?: string
  message?: string
  hint?: string | null
  requestId?: string | null
  retryable?: boolean | null
  details?: Record<string, unknown> | null
  retryAfterSeconds?: number | null
  raw?: unknown
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly hint: string | null
  readonly requestId: string | null
  readonly retryable: boolean
  readonly details: Record<string, unknown> | null
  readonly retryAfterSeconds: number | null
  readonly raw: unknown

  constructor(init: ApiErrorInit) {
    super(init.message || init.code || '请求失败')
    this.name = 'ApiError'
    this.status = init.status ?? 0
    this.code = init.code || 'UNKNOWN_ERROR'
    this.hint = init.hint ?? null
    this.requestId = init.requestId ?? null
    this.retryable = init.retryable ?? false
    this.details = init.details ?? null
    this.retryAfterSeconds = init.retryAfterSeconds ?? null
    this.raw = init.raw ?? null
  }
}

export function isAbortLike(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false
  const name = (err as { name?: unknown }).name
  return name === 'AbortError'
}

export interface ApiRequestInit extends Omit<RequestInit, 'body'> {
  json?: unknown
  body?: BodyInit | null
}

function readCookie(name: string): string | null {
  if (typeof document === 'undefined' || !document.cookie) return null
  for (const part of document.cookie.split(';')) {
    const eq = part.indexOf('=')
    if (eq === -1) continue
    const key = part.slice(0, eq).trim()
    if (key === name) {
      try {
        return decodeURIComponent(part.slice(eq + 1).trim())
      } catch {
        return part.slice(eq + 1).trim()
      }
    }
  }
  return null
}

/** 当前后端未启用 CSRF token；若未来启用（非 HttpOnly cookie），自动附带请求头。 */
export function readCsrfToken(): string | null {
  return readCookie('csrf_token') ?? readCookie('XSRF-TOKEN')
}

export async function apiFetch(path: string, init: ApiRequestInit = {}): Promise<Response> {
  const { headers, body, json, ...rest } = init
  const finalHeaders = new Headers(headers)
  if (!finalHeaders.has('Accept')) finalHeaders.set('Accept', 'application/json')

  let finalBody: BodyInit | null | undefined = body
  if (json !== undefined) {
    if (!finalHeaders.has('Content-Type')) finalHeaders.set('Content-Type', 'application/json')
    finalBody = JSON.stringify(json)
  }
  const csrf = readCsrfToken()
  if (csrf && !finalHeaders.has('X-CSRF-Token')) finalHeaders.set('X-CSRF-Token', csrf)

  try {
    return await fetch(apiUrl(path), {
      ...rest,
      credentials: rest.credentials ?? 'same-origin',
      headers: finalHeaders,
      body: finalBody,
    })
  } catch (err) {
    if (isAbortLike(err)) throw err
    throw new ApiError({
      status: 0,
      code: 'NETWORK_ERROR',
      message: '网络异常，无法连接后端服务',
      hint: '请确认后端服务已启动（或开发代理 VITE_API_TARGET 可访问），然后重试。',
      retryable: true,
      raw: err,
    })
  }
}

export function parseRetryAfter(value: string | null | undefined): number | null {
  if (!value) return null
  const trimmed = value.trim()
  if (!trimmed) return null
  const seconds = Number(trimmed)
  if (Number.isFinite(seconds)) return Math.max(0, Math.ceil(seconds))
  const date = Date.parse(trimmed)
  if (!Number.isNaN(date)) {
    return Math.max(0, Math.ceil((date - Date.now()) / 1000))
  }
  return null
}

function fallbackCodeForStatus(status: number): string {
  if (status === 401) return 'AUTH_REQUIRED'
  if (status === 403) return 'FORBIDDEN'
  if (status === 404) return 'HTTP_404'
  if (status === 405) return 'HTTP_405'
  if (status === 413) return 'REQUEST_TOO_LARGE'
  if (status === 429) return 'REQUEST_RATE_LIMITED'
  if (status >= 500) return `HTTP_${status}`
  return `HTTP_${status}`
}

function extractBodyRecord(body: unknown): Record<string, unknown> | null {
  if (body === null || typeof body !== 'object' || Array.isArray(body)) return null
  const record = body as Record<string, unknown>
  // 兼容 { error: {...} } / { data: {...} } 外层包裹。
  const nestedError = record.error
  if (nestedError && typeof nestedError === 'object' && !Array.isArray(nestedError)) {
    return { ...record, ...(nestedError as Record<string, unknown>) }
  }
  const detail = record.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    return { ...record, ...(detail as Record<string, unknown>) }
  }
  return record
}

/** 把非 2xx 响应解析为统一 ApiError（保留 code / message / request_id / hint / Retry-After）。 */
export async function parseErrorResponse(response: Response): Promise<ApiError> {
  let text = ''
  try {
    text = await response.text()
  } catch {
    text = ''
  }
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = null
    }
  }
  const record = extractBodyRecord(body)
  const rawCode =
    typeof record?.code === 'string' && record.code
      ? record.code
      : typeof record?.error_code === 'string' && record.error_code
        ? record.error_code
        : null
  const code = rawCode ?? fallbackCodeForStatus(response.status)
  const rawMessage =
    typeof record?.message === 'string' && record.message
      ? record.message
      : typeof record?.detail === 'string' && record.detail
        ? record.detail
        : typeof record?.msg === 'string' && record.msg
          ? record.msg
          : null
  let message = rawMessage
  if (!message && text && !body) message = text.slice(0, 300)
  if (!message) message = response.statusText || `请求失败（HTTP ${response.status}）`
  const requestId =
    (typeof record?.request_id === 'string' && record.request_id) ||
    response.headers.get('X-Request-ID') ||
    null
  const hint = typeof record?.hint === 'string' ? record.hint : null
  const retryable = typeof record?.retryable === 'boolean' ? record.retryable : null
  const details =
    record?.details && typeof record.details === 'object' && !Array.isArray(record.details)
      ? (record.details as Record<string, unknown>)
      : null
  const detailRetry =
    typeof details?.retry_after_seconds === 'number'
      ? details.retry_after_seconds
      : typeof record?.retry_after_seconds === 'number'
        ? record.retry_after_seconds
        : null
  const retryAfterSeconds =
    parseRetryAfter(response.headers.get('Retry-After')) ?? detailRetry ?? null

  return new ApiError({
    status: response.status,
    code,
    message: message || `请求失败（HTTP ${response.status}）`,
    hint,
    requestId,
    retryable: retryable ?? [429, 502, 503, 504].includes(response.status),
    details,
    retryAfterSeconds,
    raw: body ?? text,
  })
}

export function readJsonSafely(response: Response): Promise<unknown> {
  return response
    .text()
    .then((text) => {
      if (!text) return null
      try {
        return JSON.parse(text) as unknown
      } catch {
        return text
      }
    })
    .catch(() => null)
}

export async function readJsonResponse<T>(response: Response): Promise<T> {
  if (!response.ok) throw await parseErrorResponse(response)
  const text = await response.text()
  if (!text) return null as T
  try {
    return JSON.parse(text) as T
  } catch {
    throw new ApiError({
      status: response.status,
      code: 'INVALID_RESPONSE',
      message: '接口返回了无法解析的响应内容',
      requestId: response.headers.get('X-Request-ID'),
      raw: text.slice(0, 500),
    })
  }
}

export async function requestJson<T>(
  path: string,
  init: ApiRequestInit = {},
): Promise<T> {
  const response = await apiFetch(path, init)
  return readJsonResponse<T>(response)
}

/* ------------------------------------------------------------------ */
/* 新增最小只读端点（集中放在 http.ts，复用同源 Cookie / 错误解析）      */
/* ------------------------------------------------------------------ */

function invalidJsonShape(message: string, raw: unknown): ApiError {
  return new ApiError({
    status: 200,
    code: 'INVALID_RESPONSE',
    message,
    raw,
  })
}

/**
 * GET /auth/status —— 公开的最小认证状态。
 * 返回 `{auth_required, authenticated, username, role, subject_id, guest_access_enabled}`；
 * 不占问答限流额度。缺失新字段时保持向后兼容（role/subjectId=null，guestAccessEnabled=false）。
 */
export async function getAuthStatus(): Promise<import('./types').AuthStatus> {
  const body = await requestJson<unknown>('/auth/status', { method: 'GET' })
  const record =
    body !== null && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : null
  if (!record) throw invalidJsonShape('认证状态响应格式异常', body)
  const username = record.username
  const rawRole = record.role
  const role = rawRole === 'admin' || rawRole === 'guest' ? rawRole : null
  const rawSubject = record.subject_id ?? record.subjectId
  const subjectId =
    typeof rawSubject === 'string' && rawSubject.trim() !== '' ? rawSubject : null
  const guestAccessEnabled =
    record.guest_access_enabled === true || record.guestAccessEnabled === true
  return {
    authRequired: record.auth_required === true || record.authRequired === true,
    authenticated: record.authenticated === true,
    username: typeof username === 'string' && username ? username : null,
    role,
    subjectId,
    guestAccessEnabled,
  }
}

/**
 * GET /sources/preview?source=... —— 只读来源片段预览。
 * 后端仅精确匹配内存已索引 chunks；404（SOURCE_NOT_FOUND / HTTP_404）由调用方优雅降级。
 */
export async function getSourcePreview(source: string): Promise<import('./types').SourcePreview> {
  const query = encodeURIComponent(source)
  const body = await requestJson<unknown>(`/sources/preview?source=${query}`, {
    method: 'GET',
  })
  const record =
    body !== null && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : null
  if (!record || typeof record.source !== 'string') {
    throw invalidJsonShape('来源预览响应格式异常', body)
  }
  const rawChunks = Array.isArray(record.chunks) ? record.chunks : []
  const chunks = rawChunks
    .map((item, index) => {
      if (item === null || typeof item !== 'object' || Array.isArray(item)) return null
      const chunk = item as Record<string, unknown>
      if (typeof chunk.text !== 'string') return null
      const ordinal =
        typeof chunk.index === 'number' && Number.isFinite(chunk.index)
          ? chunk.index
          : index + 1
      return {
        index: ordinal,
        text: chunk.text,
        truncated: chunk.truncated === true,
      }
    })
    .filter((item): item is { index: number; text: string; truncated: boolean } => item !== null)
  const numberOr = (value: unknown, fallback: number): number =>
    typeof value === 'number' && Number.isFinite(value) ? value : fallback
  return {
    source: record.source,
    chunks,
    total_chunks: numberOr(record.total_chunks, chunks.length),
    returned_chunks: numberOr(record.returned_chunks, chunks.length),
    max_chunks: numberOr(record.max_chunks, chunks.length),
    max_chars: numberOr(record.max_chars, 800),
  }
}
