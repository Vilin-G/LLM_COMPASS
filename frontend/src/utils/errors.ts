import { ApiError } from '@/api/http'
import type { UiErrorInfo } from '@/types/ui'

export function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false
  return (err as { name?: unknown }).name === 'AbortError'
}

export function isAuthErrorInfo(err: {
  code?: string | null
  status?: number | null
  requestId?: string | null
}): boolean {
  return (
    err.code === 'AUTH_REQUIRED' ||
    err.code === 'AUTH_FAILED' ||
    err.status === 401
  )
}

export function isRateLimitInfo(err: {
  code?: string | null
  status?: number | null
  retryAfterSeconds?: number | null
}): boolean {
  return (
    err.code === 'REQUEST_RATE_LIMITED' ||
    err.code === 'AUTH_RATE_LIMITED' ||
    err.code === 'MODEL_RATE_LIMITED' ||
    err.code === 'EMBEDDING_RATE_LIMITED' ||
    err.status === 429 ||
    (typeof err.retryAfterSeconds === 'number' &&
      err.retryAfterSeconds > 0 &&
      (err.code === undefined || err.code === null))
  )
}

/**
 * 会话接口不可达/未部署（旧后端只有 /ask/stream）时，允许用户显式选择兼容模式。
 * 注意 CONVERSATION_NOT_FOUND 属于业务 404（会话被删），不算接口不可达。
 */
export function isCompatEligibleError(err: {
  code?: string | null
  status?: number | null
}): boolean {
  if (!err.code && !err.status) return false
  if (err.code === 'CONVERSATION_NOT_FOUND') return false
  if (isAuthErrorInfo(err)) return false
  if (err.code === 'NETWORK_ERROR' || err.status === 0) return true
  if (
    err.code &&
    ['HTTP_404', 'HTTP_405', 'HTTP_501', 'NOT_FOUND', 'METHOD_NOT_ALLOWED', 'NOT_IMPLEMENTED'].includes(
      err.code,
    )
  ) {
    return true
  }
  return err.status === 404 || err.status === 405 || err.status === 501
}

export function toUiError(err: unknown): UiErrorInfo {
  if (err instanceof ApiError) {
    return {
      code: err.code,
      message: err.message,
      hint: err.hint,
      requestId: err.requestId,
      status: err.status,
      retryable: err.retryable,
      retryAfterSeconds: err.retryAfterSeconds,
      details: err.details,
    }
  }
  if (err && typeof err === 'object') {
    const record = err as Record<string, unknown>
    if (typeof record.code === 'string' || typeof record.message === 'string') {
      return {
        code: typeof record.code === 'string' ? record.code : 'UNKNOWN_ERROR',
        message:
          typeof record.message === 'string'
            ? record.message
            : err instanceof Error
              ? err.message
              : '请求失败',
        hint: typeof record.hint === 'string' ? record.hint : null,
        requestId: typeof record.requestId === 'string' ? record.requestId : null,
        status: typeof record.status === 'number' ? record.status : null,
        retryable: typeof record.retryable === 'boolean' ? record.retryable : null,
        retryAfterSeconds:
          typeof record.retryAfterSeconds === 'number' ? record.retryAfterSeconds : null,
        details:
          record.details && typeof record.details === 'object'
            ? (record.details as Record<string, unknown>)
            : null,
      }
    }
  }
  return {
    code: 'UNKNOWN_ERROR',
    message: err instanceof Error ? err.message : String(err ?? '未知错误'),
  }
}

/** 把任意异常收敛成用于展示的简短文本（列表操作失败等）。 */
export function errorMessage(err: unknown): string {
  const info = toUiError(err)
  return info.message || info.code
}
