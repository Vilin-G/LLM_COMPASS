/** 基础类型收窄与引用归一化（前后端字段防御性兼容的公共工具）。 */

import type { Citation } from './types'

export type UnknownRecord = Record<string, unknown>

export function asRecord(value: unknown): UnknownRecord | null {
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    return value as UnknownRecord
  }
  return null
}

export function asString(value: unknown): string | null {
  if (typeof value === 'string') return value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return null
}

export function asNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

export function asBoolean(value: unknown): boolean | null {
  if (typeof value === 'boolean') return value
  if (value === 'true') return true
  if (value === 'false') return false
  return null
}

export function asStringArray(value: unknown): string[] {
  if (Array.isArray(value)) {
    return value
      .map((item) => (typeof item === 'string' ? item : (asString(item) ?? '')))
      .filter((item) => item.trim() !== '')
  }
  if (typeof value === 'string' && value.trim() !== '') return [value]
  return []
}

/** 按 keys 的优先级依次在各层对象里取第一个非空值。 */
export function pickFirst(
  layers: Array<UnknownRecord | null | undefined>,
  keys: string[],
): unknown {
  for (const key of keys) {
    for (const layer of layers) {
      if (!layer) continue
      const value = layer[key]
      if (value !== undefined && value !== null) return value
    }
  }
  return undefined
}

export function pickString(
  layers: Array<UnknownRecord | null | undefined>,
  keys: string[],
): string | null {
  for (const key of keys) {
    for (const layer of layers) {
      if (!layer) continue
      const value = layer[key]
      if (typeof value === 'string' && value !== '') return value
      if (typeof value === 'number' && Number.isFinite(value)) return String(value)
    }
  }
  return null
}

export function pickNumber(
  layers: Array<UnknownRecord | null | undefined>,
  keys: string[],
): number | null {
  for (const key of keys) {
    for (const layer of layers) {
      if (!layer) continue
      const value = asNumber(layer[key])
      if (value !== null) return value
    }
  }
  return null
}

export function pickBoolean(
  layers: Array<UnknownRecord | null | undefined>,
  keys: string[],
): boolean | null {
  for (const key of keys) {
    for (const layer of layers) {
      if (!layer) continue
      const value = asBoolean(layer[key])
      if (value !== null) return value
    }
  }
  return null
}

export function pickRecord(
  layers: Array<UnknownRecord | null | undefined>,
  keys: string[],
): UnknownRecord | null {
  for (const key of keys) {
    for (const layer of layers) {
      if (!layer) continue
      const value = asRecord(layer[key])
      if (value) return value
    }
  }
  return null
}

/**
 * 把引用数组归一化为对象数组：
 * - 字符串 → `{ source: "notes/xxx.md" }`
 * - 对象 → 保留原字段（不破坏 source/file/content/score 等已有字段）
 * - 单对象 / 单字符串 → 单元素数组
 */
export function normalizeCitations(value: unknown): Citation[] {
  if (value === null || value === undefined) return []
  let items: unknown[]
  if (Array.isArray(value)) items = value
  else if (typeof value === 'string' || typeof value === 'object') items = [value]
  else return []

  const out: Citation[] = []
  for (const item of items) {
    if (typeof item === 'string') {
      const source = item.trim()
      if (source) out.push({ source })
      continue
    }
    const record = asRecord(item)
    if (record) out.push({ ...record } as Citation)
  }
  return out
}

/**
 * 把 metadata.fact_judgments / final.result.fact_judgments 归一化为对象数组：
 * - 对象项原样保留（渲染层再按 fact/statement/claim 等键防御性读取）；
 * - 纯字符串项包装为 `{ fact: str }`；
 * - 其它不可读项丢弃（绝不把对象转成 [object Object] 渲染）。
 */
export function normalizeFactJudgments(value: unknown): UnknownRecord[] {
  if (!Array.isArray(value)) return []
  const out: UnknownRecord[] = []
  for (const item of value) {
    if (typeof item === 'string') {
      const text = item.trim()
      if (text) out.push({ fact: text })
      continue
    }
    const record = asRecord(item)
    if (record) out.push(record)
  }
  return out
}
