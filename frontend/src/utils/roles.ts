/** 双角色工作台的展示文案与格式化辅助（反馈原因、outcome、审计事件、时间/耗时）。 */

import dayjs from 'dayjs'

export const FEEDBACK_REASON_LABELS: Record<string, string> = {
  off_topic: '答非所问',
  wrong_refusal: '不该拒答',
  wrong_citation: '引用不准确',
  incomplete: '回答不完整',
  other: '其他',
}

export const FEEDBACK_REASON_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'off_topic', label: '答非所问' },
  { value: 'wrong_refusal', label: '不该拒答' },
  { value: 'wrong_citation', label: '引用不准确' },
  { value: 'incomplete', label: '回答不完整' },
  { value: 'other', label: '其他' },
]

export function feedbackReasonLabel(reason?: string | null): string {
  const key = (reason ?? '').trim()
  if (!key) return ''
  return FEEDBACK_REASON_LABELS[key] ?? key
}

export function outcomeLabel(outcome?: string | null): string {
  switch ((outcome ?? '').trim().toLowerCase()) {
    case 'answered':
      return '已回答'
    case 'partial_answer':
    case 'partial':
      return '部分回答'
    case 'no_answer':
    case 'refusal':
    case 'refused':
      return '已拒答'
    case 'chat':
      return '闲聊回答'
    case '':
      return '未记录'
    default:
      return outcome ?? ''
  }
}

const AUDIT_EVENT_LABELS: Record<string, string> = {
  login_success: '登录成功',
  login_failed: '登录失败',
  'auth.guest_login': '访客进入',
  guest_login: '访客进入',
  rate_limited: '触发限流',
  auth_failed: '未认证访问',
  prompt_guard_blocked: '注入护栏拦截',
}

/** 已知事件返回中文简述；未知事件返回空字符串（界面会原样显示英文事件名）。 */
export function auditEventLabel(event?: string | null): string {
  return AUDIT_EVENT_LABELS[(event ?? '').trim()] ?? ''
}

export function formatUptime(seconds?: number | null): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '—'
  const total = Math.floor(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  if (minutes > 0) return `${minutes} 分 ${secs} 秒`
  return `${secs} 秒`
}

export function formatMsRounded(ms?: number | null): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return '—'
  return `${Math.round(ms)} ms`
}

function toEpochMs(value: number | string | null | undefined): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value > 1e12 ? value : value * 1000
  }
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!trimmed) return null
    const numeric = Number(trimmed)
    if (Number.isFinite(numeric)) return numeric > 1e12 ? numeric : numeric * 1000
    const parsed = Date.parse(trimmed)
    return Number.isNaN(parsed) ? null : parsed
  }
  return null
}

export function formatClockTime(value: number | string | null | undefined): string {
  const ms = toEpochMs(value)
  if (ms === null) return '—'
  const date = dayjs(ms)
  return date.isValid() ? date.format('HH:mm:ss') : '—'
}

export function formatDateTime(value: number | string | null | undefined): string {
  const ms = toEpochMs(value)
  if (ms === null) return '—'
  const date = dayjs(ms)
  return date.isValid() ? date.format('YYYY-MM-DD HH:mm') : '—'
}

export function formatRemaining(remainingMs: number): string {
  if (!Number.isFinite(remainingMs) || remainingMs <= 0) return '已过期'
  const total = Math.floor(remainingMs / 1000)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  if (minutes > 0) return `${minutes} 分 ${secs} 秒`
  return `${secs} 秒`
}

export function shortCode(value?: string | null, length = 8): string {
  const text = (value ?? '').trim()
  if (!text) return '—'
  return text.length > length ? text.slice(0, length) : text
}
