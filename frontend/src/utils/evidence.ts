/**
 * 证据详情（阅读卡可折叠面板）的数据提取与文案映射。
 *
 * 只展示后端真实存在的字段；fact_judgments 的键名做防御性兼容，
 * 提取不到可读文本的项直接跳过，绝不把对象渲染成 [object Object]。
 */

import type { UiMessage } from '@/types/ui'

export interface FactJudgmentView {
  statement: string
  verdict: string
  verdictLabel: string
  tone: 'ok' | 'warn' | 'danger' | 'neutral'
  reason: string | null
  critical: boolean
}

const STATEMENT_KEYS = [
  'fact',
  'statement',
  'claim',
  'subgoal',
  'text',
  'description',
] as const

const VERDICT_KEYS = ['verdict', 'status', 'grade', 'supported', 'label'] as const

function primitiveText(value: unknown): string | null {
  if (typeof value === 'string') {
    const trimmed = value.trim()
    return trimmed ? trimmed : null
  }
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return null
}

export function truncateText(text: string, limit: number): string {
  const normalized = text.replace(/\s+/g, ' ').trim()
  if (normalized.length <= limit) return normalized
  return `${normalized.slice(0, limit)}…`
}

function mapVerdict(
  raw: unknown,
): { verdict: string; label: string; tone: FactJudgmentView['tone'] } | null {
  if (typeof raw === 'boolean') {
    return raw
      ? { verdict: 'supported', label: '有据支持', tone: 'ok' }
      : { verdict: 'missing', label: '缺少证据', tone: 'warn' }
  }
  if (typeof raw !== 'string') return null
  const value = raw.trim()
  if (!value) return null
  const lower = value.toLowerCase()
  if (
    ['supported', 'support', 'yes', 'true', 'pass', 'passed', 'ok', 'grounded', 'verified'].includes(
      lower,
    )
  ) {
    return { verdict: lower, label: '有据支持', tone: 'ok' }
  }
  if (
    [
      'missing',
      'no',
      'false',
      'unsupported',
      'fail',
      'failed',
      'missing_evidence',
      'not_supported',
      'absent',
    ].includes(lower)
  ) {
    return { verdict: lower, label: '缺少证据', tone: 'warn' }
  }
  if (['conflict', 'conflicting', 'contradicted', 'contradiction'].includes(lower)) {
    return { verdict: lower, label: '证据冲突', tone: 'danger' }
  }
  if (['partial', 'partially_supported', 'uncertain', 'unknown'].includes(lower)) {
    return { verdict: lower, label: '部分支持', tone: 'neutral' }
  }
  return { verdict: value, label: value, tone: 'neutral' }
}

export function parseFactJudgments(raw: unknown, maxItems = 12): FactJudgmentView[] {
  if (!Array.isArray(raw)) return []
  const out: FactJudgmentView[] = []
  for (const item of raw) {
    if (out.length >= maxItems) break
    let record: Record<string, unknown> | null = null
    if (typeof item === 'string') {
      record = { fact: item }
    } else if (item !== null && typeof item === 'object' && !Array.isArray(item)) {
      record = item as Record<string, unknown>
    }
    if (!record) continue

    let statement: string | null = null
    for (const key of STATEMENT_KEYS) {
      // 精确读取真实键名（fact）+ 常见别名；非字符串/数字/布尔对象一律跳过。
      const value = record[key]
      if (typeof value === 'boolean') continue
      const text = primitiveText(value)
      if (text) {
        statement = text
        break
      }
    }
    if (!statement) continue

    let mapped: ReturnType<typeof mapVerdict> = null
    for (const key of VERDICT_KEYS) {
      if (!(key in record)) continue
      mapped = mapVerdict(record[key])
      if (mapped) break
    }

    const reasonText =
      primitiveText(record.reason) ??
      primitiveText(record.explanation) ??
      primitiveText(record.note)
    const critical =
      record.is_critical === true ||
      record.critical === true ||
      record.is_decisive === true

    out.push({
      statement: truncateText(statement, 160),
      verdict: mapped?.verdict ?? '',
      verdictLabel: mapped?.label ?? '未判定',
      tone: mapped?.tone ?? 'neutral',
      reason: reasonText ? truncateText(reasonText, 120) : null,
      critical,
    })
  }
  return out
}

const DECISION_REASON_LABELS: Record<string, string> = {
  subgoal_all_supported: '全部子目标有证据支持',
  subgoal_partial_supported: '部分子目标有证据支持',
  subgoal_no_supported: '子目标均缺少证据支持',
  subgoal_whole_invalid: '子目标判定整体无效，按保守策略处理',
  gate_output_parse_failed: '门控输出解析失败，按保守策略处理',
  empty_facts: '未提取到可核对的事实',
}

export function decisionReasonLabel(reason?: string | null): string {
  const key = (reason ?? '').trim()
  if (!key) return ''
  return DECISION_REASON_LABELS[key] ?? key
}

export function coveragePercent(value?: number | null): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return ''
  return `${Math.round(value * 100)}%`
}

export function outputModeLabel(message: UiMessage): string {
  const partialMode =
    message.partialMode ??
    (typeof message.partialGeneration?.mode === 'string'
      ? message.partialGeneration.mode
      : null)
  if (partialMode) return partialMode
  return message.streamMode ?? ''
}

/** 是否存在任何可如实展示的证据字段（无字段的旧历史消息不显示空入口）。 */
export function hasEvidenceDetails(message: UiMessage): boolean {
  return (
    (typeof message.evidenceCoverage === 'number' &&
      Number.isFinite(message.evidenceCoverage)) ||
    (Array.isArray(message.evidenceGaps) && message.evidenceGaps.length > 0) ||
    Boolean(message.decisionReason && message.decisionReason.trim()) ||
    Boolean(message.streamMode && message.streamMode.trim()) ||
    Boolean(message.partialMode && message.partialMode.trim()) ||
    Boolean(
      message.partialGeneration &&
        typeof message.partialGeneration.mode === 'string' &&
        message.partialGeneration.mode.trim(),
    ) ||
    parseFactJudgments(message.factJudgments).length > 0
  )
}
