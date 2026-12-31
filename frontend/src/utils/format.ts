import dayjs from 'dayjs'
import type { Citation } from '@/api/types'
import { asNumber } from '@/api/normalize'

export function formatConversationTime(iso?: string | null): string {
  if (!iso) return ''
  const date = dayjs(iso)
  if (!date.isValid()) return ''
  const now = dayjs()
  if (date.isSame(now, 'day')) return date.format('HH:mm')
  if (date.isSame(now.subtract(1, 'day'), 'day')) return '昨天'
  if (date.isSame(now, 'year')) return date.format('M月D日')
  return date.format('YYYY-MM-DD')
}

export function formatDurationMs(ms?: number | null): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

function firstCitationString(citation: Citation, keys: string[]): string | null {
  for (const key of keys) {
    const value = citation[key]
    if (typeof value === 'string' && value.trim() !== '') return value.trim()
  }
  return null
}

export function citationFileName(citation: Citation): string {
  return (
    firstCitationString(citation, [
      'file',
      'source',
      'filename',
      'file_name',
      'path',
      'title',
      'note',
      'document',
      'doc',
      'doc_name',
    ]) ?? '未命名来源'
  )
}

export function citationSnippet(citation: Citation): string {
  return (
    firstCitationString(citation, [
      'snippet',
      'content',
      'excerpt',
      'text',
      'chunk',
      'quote',
      'summary',
      'description',
    ]) ?? ''
  )
}

export function citationScore(citation: Citation): number | null {
  for (const key of ['score', 'similarity', 'relevance', 'rerank_score', 'distance']) {
    const value = asNumber(citation[key])
    if (value !== null) return value
  }
  return null
}

export function formatCitationScore(citation: Citation): string {
  const score = citationScore(citation)
  if (score === null) return ''
  return Number(score.toFixed(4)).toString()
}

const CANONICAL_CITATION_KEYS = new Set([
  'file',
  'source',
  'filename',
  'file_name',
  'path',
  'title',
  'note',
  'document',
  'doc',
  'doc_name',
  'snippet',
  'content',
  'excerpt',
  'text',
  'chunk',
  'quote',
  'summary',
  'description',
  'score',
  'similarity',
  'relevance',
  'rerank_score',
  'distance',
])

export interface CitationExtraEntry {
  key: string
  value: string
}

export function citationExtraEntries(citation: Citation): CitationExtraEntry[] {
  const entries: CitationExtraEntry[] = []
  for (const [key, value] of Object.entries(citation)) {
    if (CANONICAL_CITATION_KEYS.has(key)) continue
    if (value === null || value === undefined) continue
    let text: string
    if (typeof value === 'string') text = value
    else if (typeof value === 'number' || typeof value === 'boolean') text = String(value)
    else {
      try {
        text = JSON.stringify(value)
      } catch {
        text = String(value)
      }
    }
    if (text.length > 600) text = `${text.slice(0, 600)}…`
    entries.push({ key, value: text })
  }
  return entries
}
