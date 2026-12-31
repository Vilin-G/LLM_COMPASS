/** 回答语义分类与展示文案（区分语义拒答 / partial / 正常回答 / 闲聊路由，不把拒答当系统错误）。 */

export const REFUSAL_CODES = new Set([
  'INSUFFICIENT_EVIDENCE',
  'EMPTY_KNOWLEDGE_BASE',
  'NO_RETRIEVAL_RESULT',
])

const REFUSAL_OUTCOMES = new Set([
  'no_answer',
  'refusal',
  'refused',
  'insufficient_evidence',
  'no_evidence',
  'cannot_answer',
])

export type AnswerKind = 'answered' | 'partial' | 'refusal' | 'chat' | 'unknown'

export interface OutcomeInput {
  outcome?: string | null
  code?: string | null
  partialMode?: string | null
  route?: string | null
  partialGeneration?: Record<string, unknown> | null
}

export function isRefusalCode(code?: string | null): boolean {
  return !!code && REFUSAL_CODES.has(code.toUpperCase())
}

export function isRefusalOutcome(outcome?: string | null): boolean {
  return !!outcome && REFUSAL_OUTCOMES.has(outcome.toLowerCase())
}

export function isPartialOutcome(input: OutcomeInput): boolean {
  if (isRefusalCode(input.code)) return false
  const mode = input.partialMode ?? (typeof input.partialGeneration?.mode === 'string' ? input.partialGeneration.mode : null)
  if (mode && mode.trim() !== '') return true
  const outcome = (input.outcome ?? '').toLowerCase()
  return outcome === 'partial_answer' || outcome === 'partial' || outcome.includes('partial')
}

export function answerKind(input: OutcomeInput): AnswerKind {
  if (isPartialOutcome(input) && !isRefusalCode(input.code)) return 'partial'
  if (isRefusalCode(input.code) || isRefusalOutcome(input.outcome)) return 'refusal'
  const outcome = (input.outcome ?? '').toLowerCase()
  if (outcome === 'chat' || input.route === 'chat') return 'chat'
  if (outcome === 'answered' || input.code === 'OK' || input.route === 'notes') return 'answered'
  return 'unknown'
}

export function refusalTitle(code?: string | null): string {
  switch ((code ?? '').toUpperCase()) {
    case 'EMPTY_KNOWLEDGE_BASE':
      return '知识库为空，未强行作答'
    case 'NO_RETRIEVAL_RESULT':
      return '未检索到相关笔记，未强行作答'
    case 'INSUFFICIENT_EVIDENCE':
    default:
      return '证据不足，未强行作答'
  }
}

export type BadgeTone = 'ok' | 'info' | 'warn' | 'neutral'

export interface OutcomeBadge {
  text: string
  tone: BadgeTone
}

export function outcomeBadge(input: OutcomeInput & { evidenceCoverage?: number | null }): OutcomeBadge | null {
  const kind = answerKind(input)
  switch (kind) {
    case 'partial': {
      const coverage =
        typeof input.evidenceCoverage === 'number'
          ? `（证据覆盖 ${Math.round(input.evidenceCoverage * 100)}%）`
          : ''
      return { text: `部分回答${coverage}：仅回答有据部分`, tone: 'warn' }
    }
    case 'refusal': {
      const code = (input.code ?? '').toUpperCase()
      if (code === 'EMPTY_KNOWLEDGE_BASE') return { text: '知识库为空，已拒答', tone: 'neutral' }
      if (code === 'NO_RETRIEVAL_RESULT') return { text: '检索无结果，已拒答', tone: 'neutral' }
      return { text: '判定：笔记证据不足，已拒答', tone: 'neutral' }
    }
    case 'chat':
      return { text: '闲聊路由，未检索笔记', tone: 'info' }
    case 'answered':
      return { text: '笔记证据足够，已生成回答', tone: 'ok' }
    default:
      return null
  }
}

/** partial 生成方式留痕（对齐 service.py 的 llm_verified / llm_repaired / template_fallback）。 */
export function partialGenerationNote(generation?: Record<string, unknown> | null): string {
  const mode = typeof generation?.mode === 'string' ? generation.mode : ''
  if (mode === 'template_fallback') return '自由生成未通过证据校验，已按有据事实模板生成。'
  if (mode === 'llm_repaired') return '自由生成经一次约束修复后通过证据校验。'
  if (mode === 'llm_verified') return '已通过证据校验。'
  return ''
}

export function routeLabel(route?: string | null): string {
  switch ((route ?? '').toLowerCase()) {
    case 'chat':
      return '闲聊'
    case 'notes':
      return '笔记检索'
    default:
      return route ?? ''
  }
}

export function gradeLabel(grade?: string | null): string {
  switch ((grade ?? '').toLowerCase()) {
    case 'yes':
    case 'sufficient':
      return '证据充分'
    case 'partial':
      return '部分充分'
    case 'no':
    case 'insufficient':
      return '证据不足'
    default:
      return grade ?? ''
  }
}
