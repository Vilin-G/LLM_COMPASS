import { describe, expect, it } from 'vitest'
import {
  answerKind,
  answerabilityLabel,
  cardOutcomeBadge,
  isPartialOutcome,
  isRefusalCode,
  isRefusalOutcome,
  outcomeBadge,
  partialGenerationNote,
  refusalCopy,
  refusalTitle,
  streamModeInfo,
} from '@/utils/outcome'
import {
  abortActiveStages,
  applyStageEvent,
  failActiveStages,
  finishActiveStages,
  stageLabel,
  stagesFromMetadata,
} from '@/utils/stages'
import {
  isAuthErrorInfo,
  isCompatEligibleError,
  isRateLimitInfo,
  toUiError,
} from '@/utils/errors'
import { ApiError } from '@/api/http'
import type { StageProgressItem } from '@/types/ui'

describe('回答语义分类（outcome / partial / 语义拒答）', () => {
  it('区分 answered / chat / partial / refusal', () => {
    expect(answerKind({ outcome: 'answered', code: 'OK', route: 'notes' })).toBe('answered')
    expect(answerKind({ outcome: 'chat', code: 'OK', route: 'chat' })).toBe('chat')
    expect(answerKind({ outcome: 'partial_answer', code: 'OK' })).toBe('partial')
    expect(answerKind({ outcome: 'answered', code: 'OK', partialMode: 'llm_verified' })).toBe(
      'partial',
    )
    expect(
      answerKind({ outcome: 'partial_answer', partialGeneration: { mode: 'template_fallback' } }),
    ).toBe('partial')
    expect(answerKind({ outcome: 'no_answer', code: 'INSUFFICIENT_EVIDENCE' })).toBe('refusal')
    expect(answerKind({ code: 'EMPTY_KNOWLEDGE_BASE' })).toBe('refusal')
    expect(answerKind({ outcome: 'refused' })).toBe('refusal')
    expect(answerKind({})).toBe('unknown')
  })

  it('语义拒答文案与中性标签', () => {
    expect(isRefusalCode('insufficient_evidence')).toBe(true)
    expect(isRefusalCode('EMPTY_KNOWLEDGE_BASE')).toBe(true)
    expect(isRefusalCode('MODEL_TIMEOUT')).toBe(false)
    expect(isRefusalOutcome('no_answer')).toBe(true)
    expect(refusalTitle('INSUFFICIENT_EVIDENCE')).toBe('证据不足，未强行作答')
    expect(refusalTitle('EMPTY_KNOWLEDGE_BASE')).toBe('知识库为空，未强行作答')
    expect(refusalTitle('NO_RETRIEVAL_RESULT')).toBe('未检索到相关笔记，未强行作答')
    expect(outcomeBadge({ outcome: 'no_answer', code: 'INSUFFICIENT_EVIDENCE' })).toEqual({
      text: '判定：笔记证据不足，已拒答',
      tone: 'neutral',
    })
    expect(outcomeBadge({ outcome: 'chat', route: 'chat' })).toEqual({
      text: '闲聊路由，未检索笔记',
      tone: 'info',
    })
    expect(outcomeBadge({ outcome: 'answered', code: 'OK' })).toEqual({
      text: '笔记证据足够，已生成回答',
      tone: 'ok',
    })
    // 语义拒答不能被 partial 判定覆盖
    expect(isPartialOutcome({ outcome: 'partial_answer', code: 'INSUFFICIENT_EVIDENCE' })).toBe(
      false,
    )
    expect(
      answerKind({ outcome: 'partial_answer', code: 'INSUFFICIENT_EVIDENCE' }),
    ).toBe('refusal')
  })

  it('partial 标签包含证据覆盖与缺口声明，模板降级有说明', () => {
    expect(
      outcomeBadge({
        outcome: 'partial_answer',
        code: 'OK',
        evidenceCoverage: 0.5,
      }),
    ).toEqual({ text: '部分回答（证据覆盖 50%）：仅回答有据部分', tone: 'warn' })
    expect(partialGenerationNote({ mode: 'template_fallback' })).toContain('模板生成')
    expect(partialGenerationNote({ mode: 'llm_repaired' })).toContain('约束修复')
    expect(partialGenerationNote({ mode: 'llm_verified' })).toContain('通过证据校验')
    expect(partialGenerationNote(null)).toBe('')
  })
})

describe('阶段进度（SSE stage → 证据链步骤）', () => {
  it('applyStageEvent 维护 started/finished/error 与时长', () => {
    let stages: StageProgressItem[] = []
    expect(stageLabel('router')).toBe('理解问题')
    expect(stageLabel('retrieve')).toBe('检索笔记')
    expect(stageLabel('grade')).toBe('核对证据')
    expect(stageLabel('generation')).toBe('组织回答')
    expect(stageLabel('rewrite')).toBe('改写问题')
    expect(stageLabel('custom_stage')).toBe('custom_stage')

    stages = applyStageEvent(stages, {
      stage: 'router',
      status: 'started',
      durationMs: null,
      elapsedMs: 0,
    })
    expect(stages).toHaveLength(1)
    expect(stages[0]).toMatchObject({ stage: 'router', label: '理解问题', status: 'started' })

    stages = applyStageEvent(stages, {
      stage: 'router',
      status: 'finished',
      durationMs: 12,
      elapsedMs: 12,
    })
    expect(stages[0]).toMatchObject({ status: 'finished', durationMs: 12 })

    stages = applyStageEvent(stages, {
      stage: 'retrieve',
      status: 'started',
      durationMs: null,
      elapsedMs: 13,
    })
    stages = applyStageEvent(stages, {
      stage: 'retrieve',
      status: 'error',
      durationMs: null,
      elapsedMs: null,
    })
    expect(stages[1]).toMatchObject({ stage: 'retrieve', status: 'error' })

    // finished 没有对应 started 时也补一条，避免丢阶段
    const orphan = applyStageEvent([], {
      stage: 'grade',
      status: 'finished',
      durationMs: 5,
      elapsedMs: null,
    })
    expect(orphan).toEqual([
      {
        stage: 'grade',
        label: '核对证据',
        status: 'finished',
        durationMs: 5,
        elapsedMs: null,
      },
    ])
  })

  it('finish/fail/abort 只收敛进行中的阶段；metadata.stages 尽力还原', () => {
    const base: StageProgressItem[] = [
      { stage: 'router', label: '路由判断', status: 'finished', durationMs: 5 },
      { stage: 'retrieve', label: '检索笔记', status: 'started' },
    ]
    expect(finishActiveStages(base)[1]!.status).toBe('finished')
    expect(failActiveStages(base)[1]!.status).toBe('error')
    expect(abortActiveStages(base)[1]!.status).toBe('aborted')
    expect(base[1]!.status).toBe('started')

    expect(
      stagesFromMetadata({
        stages: [
          { stage: 'router', status: 'finished', duration_ms: 4 },
          'retrieve',
          { name: 'grade', status: 'error' },
        ],
      }),
    ).toEqual([
      { stage: 'router', label: '理解问题', status: 'finished', durationMs: 4 },
      { stage: 'retrieve', label: '检索笔记', status: 'finished', durationMs: null },
      { stage: 'grade', label: '核对证据', status: 'error', durationMs: null },
    ])
    expect(stagesFromMetadata(null)).toEqual([])
    expect(stagesFromMetadata({ stages: 'bad' })).toEqual([])
  })
})

describe('错误分类辅助', () => {
  it('认证 / 限流 / 兼容模式资格 / toUiError', () => {
    expect(isAuthErrorInfo({ code: 'AUTH_REQUIRED' })).toBe(true)
    expect(isAuthErrorInfo({ status: 401 })).toBe(true)
    expect(isAuthErrorInfo({ code: 'MODEL_TIMEOUT', status: 504 })).toBe(false)
    expect(isRateLimitInfo({ code: 'REQUEST_RATE_LIMITED' })).toBe(true)
    expect(isRateLimitInfo({ status: 429 })).toBe(true)
    expect(isRateLimitInfo({ code: 'MODEL_TIMEOUT', status: 504 })).toBe(false)

    expect(isCompatEligibleError({ code: 'HTTP_404', status: 404 })).toBe(true)
    expect(isCompatEligibleError({ code: 'NETWORK_ERROR', status: 0 })).toBe(true)
    expect(isCompatEligibleError({ code: 'CONVERSATION_NOT_FOUND', status: 404 })).toBe(false)
    expect(isCompatEligibleError({ code: 'AUTH_REQUIRED', status: 401 })).toBe(false)
    expect(isCompatEligibleError({ code: 'INTERNAL_ERROR', status: 500 })).toBe(false)
    expect(isCompatEligibleError({})).toBe(false)

    const info = toUiError(
      new ApiError({
        status: 429,
        code: 'REQUEST_RATE_LIMITED',
        message: '请求过于频繁',
        requestId: 'req-1',
        hint: '稍后重试',
        retryAfterSeconds: 9,
        retryable: true,
      }),
    )
    expect(info).toMatchObject({
      code: 'REQUEST_RATE_LIMITED',
      message: '请求过于频繁',
      requestId: 'req-1',
      hint: '稍后重试',
      retryAfterSeconds: 9,
      retryable: true,
      status: 429,
    })
    expect(toUiError(new Error('boom'))).toMatchObject({
      code: 'UNKNOWN_ERROR',
      message: 'boom',
    })
  })
})

describe('阅读卡专用文案（outcome 徽标 / stream_mode / 拒答 / 可答程度）', () => {
  it('cardOutcomeBadge 输出克制徽标，不改变原有分类语义', () => {
    expect(cardOutcomeBadge({ outcome: 'answered', code: 'OK', route: 'notes' })).toEqual({
      text: '完整回答',
      tone: 'ok',
    })
    expect(cardOutcomeBadge({ outcome: 'chat', code: 'OK', route: 'chat' })).toEqual({
      text: '完整回答',
      tone: 'ok',
    })
    expect(cardOutcomeBadge({ outcome: 'partial_answer', code: 'OK' })).toEqual({
      text: '部分回答 · 含证据缺口',
      tone: 'warn',
    })
    expect(cardOutcomeBadge({ outcome: 'no_answer', code: 'INSUFFICIENT_EVIDENCE' })).toEqual({
      text: '证据不足 · 已拒答',
      tone: 'neutral',
    })
    expect(cardOutcomeBadge({})).toBeNull()
  })

  it('streamModeInfo 如实区分实时流式 / 已校验缓冲 / 降级单块 / 完整结果缓冲', () => {
    expect(streamModeInfo('live')).toMatchObject({ text: '实时流式', tone: 'live' })
    expect(streamModeInfo('verified_buffered')).toMatchObject({
      text: '已校验缓冲输出',
      tone: 'buffered',
    })
    expect(streamModeInfo('fallback_single_chunk')).toMatchObject({
      text: '降级单块输出',
      tone: 'degraded',
    })
    expect(streamModeInfo('buffered_final')).toMatchObject({
      text: '完整结果缓冲输出',
      tone: 'buffered',
    })
    expect(streamModeInfo(null)).toBeNull()
    expect(streamModeInfo('unknown_mode')).toBeNull()
  })

  it('refusalCopy 文案沉静可信，只在有真实 retrievedCount 时展示候选数', () => {
    const insufficient = refusalCopy('INSUFFICIENT_EVIDENCE', 3)
    expect(insufficient.heading).toBe('书房查无实据')
    expect(insufficient.explanation).toContain('当前学习笔记中未找到足够证据支撑回答')
    expect(insufficient.countLine).toBe('已核对候选片段：3 条')

    expect(refusalCopy('INSUFFICIENT_EVIDENCE', null).countLine).toBeNull()
    expect(refusalCopy('NO_RETRIEVAL_RESULT', 0)).toMatchObject({
      explanation: expect.stringContaining('没有检索到相关的笔记片段'),
      countLine: '已检索候选片段：0 条',
    })
    expect(refusalCopy('EMPTY_KNOWLEDGE_BASE', 0)).toMatchObject({
      explanation: expect.stringContaining('当前学习笔记索引为空'),
      countLine: '已检索候选片段：0 条',
    })
    expect(refusalCopy('EMPTY_KNOWLEDGE_BASE', null).countLine).toBeNull()
    expect(refusalCopy('UNKNOWN', 2).countLine).toBe('已核对候选片段：2 条')
  })

  it('answerabilityLabel 中文映射', () => {
    expect(answerabilityLabel('answerable')).toBe('可回答')
    expect(answerabilityLabel('partially_answerable')).toBe('部分可答')
    expect(answerabilityLabel('not_answerable')).toBe('不可回答')
    expect(answerabilityLabel(null)).toBe('')
  })
})
