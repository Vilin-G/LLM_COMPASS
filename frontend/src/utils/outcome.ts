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

/** 部分回答生成方式的中性短标签（与 partialGenerationNote 同源语义）。 */
export function partialModeLabel(mode?: string | null): string {
  switch ((mode ?? '').trim()) {
    case 'llm_verified':
      return '经输出校验'
    case 'llm_repaired':
      return '修复后通过校验'
    case 'template_fallback':
      return '已降级为模板回答'
    default:
      return (mode ?? '').trim()
  }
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

/* ------------------------------------------------------------------ */
/*            阅读卡专用（克制 outcome 徽标 / 流式模式 / 拒答文案）        */
/* ------------------------------------------------------------------ */

export interface CardOutcomeBadge {
  text: string
  tone: BadgeTone
}

/**
 * 回答阅读卡顶部的克制 outcome 徽标：
 * 完整回答 / 部分回答·含证据缺口 / 证据不足·已拒答。
 */
export function cardOutcomeBadge(input: OutcomeInput): CardOutcomeBadge | null {
  switch (answerKind(input)) {
    case 'partial':
      return { text: '部分回答 · 含证据缺口', tone: 'warn' }
    case 'refusal':
      return { text: '证据不足 · 已拒答', tone: 'neutral' }
    case 'answered':
    case 'chat':
      return { text: '完整回答', tone: 'ok' }
    default:
      return null
  }
}

export interface StreamModeInfo {
  text: string
  description: string
  tone: 'live' | 'buffered' | 'degraded'
}

/**
 * 如实标注后端 token/final 事件中的 stream_mode，不把缓冲输出冒充实时打字机：
 * live=实时流式；verified_buffered=已校验后缓冲输出；fallback_single_chunk=降级单块输出；
 * buffered_final=完整结果缓冲输出。
 */
export function streamModeInfo(mode?: string | null): StreamModeInfo | null {
  switch ((mode ?? '').trim()) {
    case 'live':
      return {
        text: '实时流式',
        description: '模型 token 实时到达并经输出安全校验后逐段渲染',
        tone: 'live',
      }
    case 'verified_buffered':
      return {
        text: '已校验缓冲输出',
        description: '部分回答在输出证据校验/修复后按已校验文本分发，并非模型实时 token',
        tone: 'buffered',
      }
    case 'fallback_single_chunk':
      return {
        text: '降级单块输出',
        description: '当前模型不支持流式，全文校验通过后分块发出',
        tone: 'degraded',
      }
    case 'buffered_final':
      return {
        text: '完整结果缓冲输出',
        description: '拒答模板等无需生成的结果在最终扫描后分发',
        tone: 'buffered',
      }
    default:
      return null
  }
}

export interface RefusalCopy {
  heading: string
  explanation: string
  countLine: string | null
}

/**
 * 语义拒答卡片文案（沉静、可信，传达“严谨保护”而非“系统故障”）。
 * 只有后端真实返回 retrieved_count 时才展示候选片段数，绝不编造数值。
 */
export function refusalCopy(
  code?: string | null,
  retrievedCount?: number | null,
): RefusalCopy {
  const normalized = (code ?? '').toUpperCase()
  const hasCount =
    typeof retrievedCount === 'number' && Number.isFinite(retrievedCount)
  let explanation = '当前学习笔记中未找到足够证据支撑回答。'
  if (normalized === 'EMPTY_KNOWLEDGE_BASE') {
    explanation = '当前学习笔记索引为空，没有可用于回答的笔记片段。'
  } else if (normalized === 'NO_RETRIEVAL_RESULT') {
    explanation = '当前学习笔记中未找到足够证据支撑回答——没有检索到相关的笔记片段。'
  } else {
    explanation = '当前学习笔记中未找到足够证据支撑回答——检索到的候选片段未通过证据核对。'
  }
  let countLine: string | null = null
  if (hasCount) {
    const count = Math.max(0, Math.round(retrievedCount as number))
    if (normalized === 'EMPTY_KNOWLEDGE_BASE') {
      countLine = '已检索候选片段：0 条'
    } else if (count > 0) {
      countLine = `已核对候选片段：${count} 条`
    } else {
      countLine = '已检索候选片段：0 条'
    }
  }
  return { heading: '书房查无实据', explanation, countLine }
}

export function answerabilityLabel(value?: string | null): string {
  switch ((value ?? '').toLowerCase()) {
    case 'answerable':
      return '可回答'
    case 'partially_answerable':
      return '部分可答'
    case 'not_answerable':
      return '不可回答'
    default:
      return value ?? ''
  }
}
