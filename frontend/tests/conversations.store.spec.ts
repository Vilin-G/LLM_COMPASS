import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import type { ConversationDetail, ConversationSummary } from '@/api/types'
import type {
  SseErrorEvent,
  SseFinalEvent,
  SseMetaEvent,
  SseStageEvent,
  SseTokenEvent,
  StreamHandlers,
  StreamResult,
} from '@/api/sse'

const apiMocks = vi.hoisted(() => ({
  listConversations: vi.fn(),
  createConversation: vi.fn(),
  getConversation: vi.fn(),
  renameConversation: vi.fn(),
  deleteConversation: vi.fn(),
  getAuthStatus: vi.fn(),
  getSourcePreview: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  checkHealth: vi.fn(),
}))

const streamMocks = vi.hoisted(() => ({
  askConversationStream: vi.fn(),
  askLegacyStream: vi.fn(),
}))

vi.mock('@/api/conversations', () => apiMocks)
vi.mock('@/api/sse', () => streamMocks)

import { ApiError } from '@/api/http'
import { useConversationsStore } from '@/stores/conversations'

/* ------------------------------ 测试数据工厂 ------------------------------ */

function summary(
  id: string,
  overrides: Partial<ConversationSummary> = {},
): ConversationSummary {
  return {
    id,
    title: `会话 ${id}`,
    created_at: '2026-01-01T00:00:00.000Z',
    updated_at: '2026-01-01T00:00:00.000Z',
    message_count: 0,
    ...overrides,
  }
}

function detail(
  id: string,
  messages: ConversationDetail['messages'] = [],
  overrides: Partial<ConversationDetail> = {},
): ConversationDetail {
  return {
    id,
    title: `会话 ${id}`,
    created_at: '2026-01-01T00:00:00.000Z',
    updated_at: '2026-01-01T00:00:00.000Z',
    messages,
    ...overrides,
  }
}

function metaEvent(overrides: Partial<SseMetaEvent> = {}): SseMetaEvent {
  return {
    type: 'meta',
    requestId: 'req-1',
    conversationId: null,
    protocolVersion: 1,
    elapsedMs: 0,
    payload: {},
    raw: {},
    ...overrides,
  }
}

function stageEvent(
  stage: string,
  status: SseStageEvent['status'],
  overrides: Partial<SseStageEvent> = {},
): SseStageEvent {
  return {
    type: 'stage',
    stage,
    status,
    rawStatus: status,
    durationMs: null,
    elapsedMs: null,
    payload: {},
    raw: {},
    ...overrides,
  }
}

function tokenEvent(text: string): SseTokenEvent {
  return {
    type: 'token',
    text,
    index: null,
    streamMode: 'live',
    elapsedMs: null,
    payload: {},
    raw: {},
  }
}

function finalEvent(overrides: Partial<SseFinalEvent> = {}): SseFinalEvent {
  return {
    type: 'final',
    answer: '答案',
    answerFound: true,
    citations: [],
    outcome: 'answered',
    code: 'OK',
    partialMode: null,
    partialGeneration: null,
    conversationId: null,
    userMessageId: null,
    assistantMessageId: null,
    requestId: 'req-1',
    route: 'notes',
    grade: 'yes',
    answerability: null,
    evidenceCoverage: null,
    evidenceGaps: [],
    decisionReason: null,
    factJudgments: [],
    retrievedCount: 1,
    timing: null,
    usage: null,
    streamMode: null,
    payload: {},
    result: null,
    raw: null,
    ...overrides,
  }
}

function errorEvent(overrides: Partial<SseErrorEvent> = {}): SseErrorEvent {
  return {
    type: 'error',
    code: 'MODEL_TIMEOUT',
    message: '模型调用超时',
    hint: '稍后重试',
    requestId: 'req-err',
    retryable: true,
    details: null,
    retryAfterSeconds: null,
    conversationId: null,
    payload: {},
    raw: {},
    ...overrides,
  }
}

function streamResult(overrides: Partial<StreamResult> = {}): StreamResult {
  return {
    aborted: false,
    final: null,
    error: null,
    meta: null,
    stages: [],
    tokens: '',
    unknown: [],
    ...overrides,
  }
}

/** 让 mock 的流式请求按给定脚本依次触发回调并返回结果。 */
function mockConversationStream(
  script: (options: { handlers?: StreamHandlers; signal?: AbortSignal }) => StreamResult | Promise<StreamResult>,
): void {
  streamMocks.askConversationStream.mockImplementation(
    async (_id: string, options: { handlers?: StreamHandlers; signal?: AbortSignal }) =>
      script(options),
  )
}

async function preparedStore() {
  apiMocks.listConversations.mockResolvedValue([summary('c1')])
  apiMocks.getConversation.mockResolvedValue(detail('c1'))
  const store = useConversationsStore()
  await store.initialize()
  return store
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

/* ------------------------------ 测试生命周期 ------------------------------ */

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  apiMocks.checkHealth.mockResolvedValue({
    status: 'ok',
    live: true,
    ready: true,
    code: 'OK',
    requestId: 'r-health',
    checkedAt: 1,
  })
  apiMocks.listConversations.mockResolvedValue([])
  apiMocks.getAuthStatus.mockResolvedValue({
    authRequired: false,
    authenticated: false,
    username: null,
  })
  apiMocks.getSourcePreview.mockRejectedValue(
    new ApiError({ status: 404, code: 'SOURCE_NOT_FOUND', message: '未找到该来源的已索引片段' }),
  )
  apiMocks.createConversation.mockImplementation(async (title?: string) =>
    summary('c-new', { title: title?.trim() || '新对话' }),
  )
  apiMocks.getConversation.mockImplementation(async (id: string) => detail(id))
  apiMocks.renameConversation.mockImplementation(async (id: string, title: string) =>
    summary(id, { title, updated_at: '2026-02-01T00:00:00.000Z' }),
  )
  apiMocks.deleteConversation.mockImplementation(async (id: string) => ({
    deleted: true,
    id,
  }))
  apiMocks.logout.mockResolvedValue(undefined)
  mockConversationStream(() =>
    streamResult({ final: finalEvent({ answer: '默认回答' }) }),
  )
})

afterEach(() => {
  vi.useRealTimers()
})

/* ------------------------------ 会话 CRUD / 初始化 ------------------------------ */

describe('会话加载、切换与 CRUD', () => {
  it('首次进入无会话时自动创建并选中；有会话时选中最近一条并加载历史', async () => {
    const store = useConversationsStore()
    await store.initialize()
    expect(apiMocks.createConversation).toHaveBeenCalledTimes(1)
    expect(store.activeId).toBe('c-new')
    expect(store.conversations.map((item) => item.id)).toEqual(['c-new'])
    expect(store.messages).toEqual([])
    expect(store.initialized).toBe(true)

    // 第二次进入：有会话 → 选 updated_at 最新的一条并加载详情
    setActivePinia(createPinia())
    apiMocks.listConversations.mockResolvedValue([
      summary('c-old', { updated_at: '2026-01-01T00:00:00.000Z' }),
      summary('c-newest', { updated_at: '2026-03-01T00:00:00.000Z' }),
    ])
    apiMocks.getConversation.mockResolvedValueOnce(
      detail('c-newest', [
        {
          id: 'm1',
          role: 'user',
          content: '部分问题',
          created_at: '2026-03-01T00:01:00.000Z',
        },
        {
          id: 'm2',
          role: 'assistant',
          content: '部分回答正文',
          created_at: '2026-03-01T00:01:05.000Z',
          outcome: 'partial_answer',
          partial_mode: 'llm_verified',
          code: 'OK',
          citations: [{ source: 'notes/rrf.md', content: 'RRF 片段', score: 0.91 }],
          metadata: {
            route: 'notes',
            grade: 'partial',
            evidence_coverage: 0.5,
            evidence_gaps: ['缺少 rerank 说明'],
            partial_generation: { mode: 'llm_verified' },
            request_id: 'req-history',
          },
        },
      ]),
    )
    const store2 = useConversationsStore()
    await store2.initialize()
    expect(apiMocks.getConversation).toHaveBeenCalledWith('c-newest')
    expect(store2.activeId).toBe('c-newest')
    expect(store2.conversations.map((item) => item.id)).toEqual(['c-newest', 'c-old'])
    expect(store2.messages).toHaveLength(2)
    const assistant = store2.messages[1]!
    expect(assistant.role).toBe('assistant')
    expect(assistant.content).toBe('部分回答正文')
    expect(assistant.outcome).toBe('partial_answer')
    expect(assistant.partialMode).toBe('llm_verified')
    expect(assistant.route).toBe('notes')
    expect(assistant.grade).toBe('partial')
    expect(assistant.evidenceCoverage).toBe(0.5)
    expect(assistant.evidenceGaps).toEqual(['缺少 rerank 说明'])
    expect(assistant.citations).toEqual([
      { source: 'notes/rrf.md', content: 'RRF 片段', score: 0.91 },
    ])
    expect(assistant.requestId).toBe('req-history')
    expect(assistant.status).toBe('done')
    expect(store2.conversations[0]!.message_count).toBe(2)
  })

  it('切换会话加载历史；快速切换时较早的过期响应不会覆盖当前会话', async () => {
    const store = await preparedStore()
    apiMocks.getConversation.mockImplementation(async (id: string) =>
      detail(id, [
        { id: `u-${id}`, role: 'user', content: `问题 ${id}`, created_at: '' },
      ]),
    )
    const ok = await store.selectConversation('c2')
    expect(ok).toBe(true)
    expect(store.activeId).toBe('c2')
    expect(store.messages.map((m) => m.content)).toEqual(['问题 c2'])

    // 过期响应测试：c1 慢返回，c2 快返回
    const slow = deferred<ConversationDetail>()
    const fast = deferred<ConversationDetail>()
    apiMocks.getConversation.mockImplementation((id: string) =>
      id === 'c1' ? slow.promise : fast.promise,
    )
    const p1 = store.selectConversation('c1')
    const p2 = store.selectConversation('c2')
    fast.resolve(
      detail('c2', [{ id: 'u2', role: 'user', content: '快响应', created_at: '' }]),
    )
    await p2
    slow.resolve(
      detail('c1', [{ id: 'u1', role: 'user', content: '慢响应', created_at: '' }]),
    )
    expect(await p1).toBe(false)
    expect(store.activeId).toBe('c2')
    expect(store.messages.map((m) => m.content)).toEqual(['快响应'])
    expect(store.loadingDetail).toBe(false)
  })

  it('新建会话、重命名（校验 1~80 字符）、删除活动会话后自动切换下一条', async () => {
    apiMocks.listConversations.mockResolvedValue([
      summary('c1', { updated_at: '2026-01-02T00:00:00.000Z' }),
      summary('c2', { updated_at: '2026-01-01T00:00:00.000Z' }),
    ])
    const store = useConversationsStore()
    await store.initialize()
    expect(store.activeId).toBe('c1')

    // 新建
    apiMocks.createConversation.mockResolvedValueOnce(
      summary('c3', { title: '新对话', updated_at: '2026-02-01T00:00:00.000Z' }),
    )
    const created = await store.newConversation()
    expect(created?.id).toBe('c3')
    expect(store.activeId).toBe('c3')
    expect(store.messages).toEqual([])
    expect(store.conversations[0]!.id).toBe('c3')

    // 重命名：trim 后提交，更新并置顶
    apiMocks.renameConversation.mockResolvedValueOnce(
      summary('c1', {
        title: '重命名后的标题',
        updated_at: '2026-03-01T00:00:00.000Z',
      }),
    )
    const renamed = await store.renameConversation('c1', '  重命名后的标题  ')
    expect(renamed).toBe(true)
    expect(apiMocks.renameConversation).toHaveBeenCalledWith('c1', '重命名后的标题')
    expect(store.conversations.find((c) => c.id === 'c1')?.title).toBe('重命名后的标题')
    expect(store.conversations[0]!.id).toBe('c1')

    // 校验：空标题 / 超过 80 字符不调用 API
    expect(await store.renameConversation('c1', '   ')).toBe(false)
    expect(await store.renameConversation('c1', 'x'.repeat(81))).toBe(false)
    expect(store.actionError?.code).toBe('INVALID_PARAMETER')
    expect(apiMocks.renameConversation).toHaveBeenCalledTimes(1)

    // 删除活动会话 c3 → 自动切到下一条（c1 最新）
    apiMocks.getConversation.mockResolvedValueOnce(detail('c1', []))
    const removed = await store.deleteConversation('c3')
    expect(removed).toBe(true)
    expect(apiMocks.deleteConversation).toHaveBeenCalledWith('c3')
    expect(store.conversations.map((c) => c.id)).toEqual(['c1', 'c2'])
    expect(store.activeId).toBe('c1')
    expect(apiMocks.getConversation).toHaveBeenCalledWith('c1')

    // 删除非活动会话不影响当前会话
    await store.deleteConversation('c2')
    expect(store.activeId).toBe('c1')
    expect(store.conversations.map((c) => c.id)).toEqual(['c1'])
  })

  it('删除最后一个会话后清空当前会话；删除失败保留状态并记录 actionError', async () => {
    const store = await preparedStore()
    const ok = await store.deleteConversation('c1')
    expect(ok).toBe(true)
    expect(store.conversations).toEqual([])
    expect(store.activeId).toBeNull()
    expect(store.messages).toEqual([])

    setActivePinia(createPinia())
    const store2 = await preparedStore()
    apiMocks.deleteConversation.mockRejectedValueOnce(
      new ApiError({ status: 500, code: 'INTERNAL_ERROR', message: '服务内部错误' }),
    )
    expect(await store2.deleteConversation('c1')).toBe(false)
    expect(store2.conversations.map((c) => c.id)).toEqual(['c1'])
    expect(store2.activeId).toBe('c1')
    expect(store2.actionError?.code).toBe('INTERNAL_ERROR')
  })

  it('404 CONVERSATION_NOT_FOUND 切换时移除会话并提示；401 触发登录；429 设置限流', async () => {
    apiMocks.listConversations.mockResolvedValue([summary('c1'), summary('c2')])
    apiMocks.getConversation.mockImplementation(async (id: string) => {
      if (id === 'c1') {
        throw new ApiError({
          status: 404,
          code: 'CONVERSATION_NOT_FOUND',
          message: '会话不存在',
          requestId: 'req-404',
        })
      }
      return detail(id)
    })
    const store = useConversationsStore()
    await store.initialize()
    expect(store.activeId).toBeNull()
    expect(store.detailError?.code).toBe('CONVERSATION_NOT_FOUND')
    expect(store.conversations.map((c) => c.id)).toEqual(['c2'])

    // 登录错误：initialize 失败不再创建会话
    setActivePinia(createPinia())
    apiMocks.listConversations.mockRejectedValueOnce(
      new ApiError({ status: 401, code: 'AUTH_REQUIRED', message: '需要登录后访问' }),
    )
    apiMocks.createConversation.mockClear()
    const store2 = useConversationsStore()
    await store2.initialize()
    expect(store2.authRequired).toBe(true)
    expect(store2.authMessage).toBe('需要登录后访问')
    expect(apiMocks.createConversation).not.toHaveBeenCalled()
    expect(store2.listError).toBeNull()

    // 列表 429：设置倒计时
    setActivePinia(createPinia())
    apiMocks.listConversations.mockRejectedValueOnce(
      new ApiError({
        status: 429,
        code: 'REQUEST_RATE_LIMITED',
        message: '请求过于频繁，请稍后再试',
        retryAfterSeconds: 12,
        requestId: 'req-429',
      }),
    )
    const store3 = useConversationsStore()
    await store3.initialize()
    expect(store3.rateLimit?.code).toBe('REQUEST_RATE_LIMITED')
    expect(store3.rateLimit?.retryAfterSeconds).toBe(12)
    expect(store3.rateLimit?.requestId).toBe('req-429')
    expect(store3.isRateLimitedNow()).toBe(true)
  })
})

/* ------------------------------ 提问：流式 / 拒答 / partial / 错误 ------------------------------ */

describe('提问流式状态', () => {
  it('正常回答：先建会话（无会话时）→ SSE 阶段/token/final → 更新回答、阶段、引用与列表', async () => {
    const store = useConversationsStore()
    mockConversationStream(({ handlers }) => {
      handlers?.onMeta?.(metaEvent({ requestId: 'req-9', conversationId: 'c-new' }))
      handlers?.onStage?.(stageEvent('router', 'started'))
      handlers?.onStage?.(stageEvent('router', 'finished', { durationMs: 8 }))
      handlers?.onStage?.(stageEvent('retrieve', 'started'))
      handlers?.onToken?.(tokenEvent('你好'))
      handlers?.onToken?.(tokenEvent('，世界'))
      handlers?.onStage?.(stageEvent('retrieve', 'finished', { durationMs: 20 }))
      const final = finalEvent({
        answer: '你好，世界。',
        citations: [{ source: 'notes/a.md', content: '证据片段', score: 0.9 }],
        conversationId: 'c-new',
        userMessageId: 'srv-u1',
        assistantMessageId: 'srv-a1',
        requestId: 'req-9',
        timing: { total_ms: 88 },
      })
      handlers?.onFinal?.(final)
      return streamResult({ final, tokens: '你好，世界' })
    })

    await store.ask('  什么是 RRF？  ')

    expect(apiMocks.createConversation).toHaveBeenCalledTimes(1)
    expect(apiMocks.createConversation.mock.invocationCallOrder[0]).toBeLessThan(
      streamMocks.askConversationStream.mock.invocationCallOrder[0]!,
    )
    expect(streamMocks.askConversationStream).toHaveBeenCalledWith(
      'c-new',
      expect.objectContaining({ question: '什么是 RRF？' }),
    )
    expect(store.messages).toHaveLength(2)
    expect(store.messages[0]).toMatchObject({
      role: 'user',
      content: '什么是 RRF？',
      serverId: 'srv-u1',
    })
    const assistant = store.messages[1]!
    expect(assistant.role).toBe('assistant')
    expect(assistant.status).toBe('done')
    expect(assistant.content).toBe('你好，世界。')
    expect(assistant.outcome).toBe('answered')
    expect(assistant.code).toBe('OK')
    expect(assistant.requestId).toBe('req-9')
    expect(assistant.conversationId).toBe('c-new')
    expect(assistant.serverId).toBe('srv-a1')
    expect(assistant.citations).toEqual([
      { source: 'notes/a.md', content: '证据片段', score: 0.9 },
    ])
    expect(assistant.timing).toEqual({ total_ms: 88 })
    expect(assistant.stages.map((s) => [s.stage, s.status])).toEqual([
      ['router', 'finished'],
      ['retrieve', 'finished'],
    ])
    expect(assistant.stages[0]!.durationMs).toBe(8)
    expect(store.sending).toBe(false)
    expect(store.activeId).toBe('c-new')
    expect(store.conversations[0]!.message_count).toBe(2)
    expect(streamMocks.askLegacyStream).not.toHaveBeenCalled()
  })

  it('语义拒答 final（无 token）完整展示且不是系统错误；partial 保留标签与缺口', async () => {
    const store = await preparedStore()
    mockConversationStream(({ handlers }) => {
      const final = finalEvent({
        answer: '笔记中没有足够证据回答这个问题，未强行作答。',
        outcome: 'no_answer',
        code: 'INSUFFICIENT_EVIDENCE',
        citations: [],
      })
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    await store.ask('笔记里没写过的问题')
    const refusal = store.messages[1]!
    expect(refusal.status).toBe('done')
    expect(refusal.error).toBeNull()
    expect(refusal.outcome).toBe('no_answer')
    expect(refusal.code).toBe('INSUFFICIENT_EVIDENCE')
    expect(refusal.content).toBe('笔记中没有足够证据回答这个问题，未强行作答。')

    // 即使语义拒答以 error 事件到达，也按中性拒答展示
    setActivePinia(createPinia())
    const store2 = await preparedStore()
    mockConversationStream(({ handlers }) => {
      const err = errorEvent({
        code: 'EMPTY_KNOWLEDGE_BASE',
        message: '知识库为空，无法检索笔记',
        requestId: 'req-empty',
      })
      handlers?.onError?.(err)
      return streamResult({ error: err })
    })
    await store2.ask('知识库空了吗')
    const refusal2 = store2.messages[1]!
    expect(refusal2.status).toBe('done')
    expect(refusal2.error).toBeNull()
    expect(refusal2.outcome).toBe('no_answer')
    expect(refusal2.code).toBe('EMPTY_KNOWLEDGE_BASE')
    expect(refusal2.content).toBe('知识库为空，无法检索笔记')

    // partial
    setActivePinia(createPinia())
    const store3 = await preparedStore()
    mockConversationStream(({ handlers }) => {
      const final = finalEvent({
        answer: '部分有据答案',
        outcome: 'partial_answer',
        code: 'OK',
        partialMode: 'verified_buffered',
        partialGeneration: { mode: 'template_fallback' },
        evidenceCoverage: 0.5,
        evidenceGaps: ['缺少 rerank 细节'],
        citations: [{ source: 'notes/rrf.md', content: '片段' }],
      })
      handlers?.onToken?.(tokenEvent('部分有据答案'))
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    await store3.ask('部分可答的问题')
    const partial = store3.messages[1]!
    expect(partial.status).toBe('done')
    expect(partial.outcome).toBe('partial_answer')
    expect(partial.partialMode).toBe('verified_buffered')
    expect(partial.partialGeneration).toEqual({ mode: 'template_fallback' })
    expect(partial.evidenceCoverage).toBe(0.5)
    expect(partial.evidenceGaps).toEqual(['缺少 rerank 细节'])
    expect(partial.citations).toHaveLength(1)
    expect(partial.content).toBe('部分有据答案')
  })

  it('流内 error 事件 → 系统错误（错误码/request_id/阶段失败），丢弃未落库的乐观文本且不更新会话消息数', async () => {
    const store = await preparedStore()
    mockConversationStream(({ handlers }) => {
      handlers?.onStage?.(stageEvent('retrieve', 'started'))
      handlers?.onToken?.(tokenEvent('未落库的乐观文本'))
      const err = errorEvent({
        code: 'MODEL_TIMEOUT',
        message: '模型调用超时',
        hint: '稍后重试',
        requestId: 'req-timeout',
      })
      handlers?.onError?.(err)
      return streamResult({ error: err })
    })
    await store.ask('会超时的问题')
    const assistant = store.messages[1]!
    expect(assistant.status).toBe('error')
    expect(assistant.content).toBe('')
    expect(assistant.error).toMatchObject({
      code: 'MODEL_TIMEOUT',
      message: '模型调用超时',
      hint: '稍后重试',
      requestId: 'req-timeout',
    })
    expect(assistant.requestId).toBe('req-timeout')
    expect(assistant.stages[0]!.status).toBe('error')
    expect(store.sending).toBe(false)
    expect(store.conversations[0]!.message_count).toBe(0)

    // 流提前结束（既无 final 也无 error）
    setActivePinia(createPinia())
    const store2 = await preparedStore()
    mockConversationStream(({ handlers }) => {
      handlers?.onToken?.(tokenEvent('半截回答'))
      return streamResult({ tokens: '半截回答' })
    })
    await store2.ask('流断了')
    const broken = store2.messages[1]!
    expect(broken.status).toBe('error')
    expect(broken.error?.code).toBe('STREAM_INCOMPLETE')
    expect(broken.content).toBe('半截回答')
    expect(broken.error?.message).toContain('已保留已接收内容')
  })

  it('HTTP 429 读取 Retry-After 展示倒计时并阻止再次提问；倒计时结束后恢复', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'))
    const store = await preparedStore()
    streamMocks.askConversationStream.mockRejectedValueOnce(
      new ApiError({
        status: 429,
        code: 'REQUEST_RATE_LIMITED',
        message: '请求过于频繁，请稍后再试',
        requestId: 'req-429',
        retryAfterSeconds: 7,
      }),
    )
    await store.ask('被限流的问题')
    expect(store.messages[1]!.status).toBe('error')
    expect(store.messages[1]!.error?.code).toBe('REQUEST_RATE_LIMITED')
    expect(store.rateLimit).toMatchObject({
      code: 'REQUEST_RATE_LIMITED',
      retryAfterSeconds: 7,
      requestId: 'req-429',
    })
    expect(store.rateLimit!.until).toBe(Date.now() + 7000)
    expect(store.isRateLimitedNow()).toBe(true)

    await store.ask('限流期间再问')
    expect(streamMocks.askConversationStream).toHaveBeenCalledTimes(1)
    expect(store.messages).toHaveLength(2)

    vi.advanceTimersByTime(7000)
    expect(store.isRateLimitedNow()).toBe(false)
    await store.ask('恢复后提问')
    expect(streamMocks.askConversationStream).toHaveBeenCalledTimes(2)
    expect(store.messages).toHaveLength(4)
  })

  it('流内 429 error 事件设置限流；缺省 Retry-After 使用 10 秒兜底', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'))
    const store = await preparedStore()
    mockConversationStream(({ handlers }) => {
      const err = errorEvent({
        code: 'REQUEST_RATE_LIMITED',
        message: '请求过于频繁',
        requestId: 'req-stream-429',
        retryAfterSeconds: null,
      })
      handlers?.onError?.(err)
      return streamResult({ error: err })
    })
    await store.ask('流内限流')
    expect(store.messages[1]!.status).toBe('error')
    expect(store.rateLimit?.until).toBe(Date.now() + 10_000)
    expect(store.rateLimit?.retryAfterSeconds).toBe(10)
    expect(store.rateLimit?.requestId).toBe('req-stream-429')
  })

  it('HTTP 401 触发登录状态；会话创建失败时给出明确错误且不静默调用 /ask/stream', async () => {
    apiMocks.listConversations.mockResolvedValue([summary('c1')])
    apiMocks.getConversation.mockResolvedValue(detail('c1'))
    const store = useConversationsStore()
    await store.initialize()
    streamMocks.askConversationStream.mockRejectedValueOnce(
      new ApiError({ status: 401, code: 'AUTH_REQUIRED', message: '需要登录后访问' }),
    )
    await store.ask('需要登录的问题')
    expect(store.authRequired).toBe(true)
    expect(store.authMessage).toBe('需要登录后访问')
    expect(store.messages[1]!.status).toBe('error')
    expect(store.messages[1]!.error?.code).toBe('AUTH_REQUIRED')
    expect(streamMocks.askLegacyStream).not.toHaveBeenCalled()

    // 在弹窗内登录成功后自动重试此前因 401 失败的那一轮提问
    apiMocks.login.mockResolvedValueOnce({ username: 'admin', requestId: 'r-login' })
    apiMocks.listConversations.mockResolvedValue([summary('c1')])
    apiMocks.getConversation.mockResolvedValue(detail('c1'))
    await store.login('admin', 'correct')
    expect(store.authRequired).toBe(false)
    expect(streamMocks.askConversationStream).toHaveBeenCalledTimes(2)
    expect(streamMocks.askConversationStream.mock.calls[1]![1]).toMatchObject({
      question: '需要登录的问题',
    })
    expect(store.messages).toHaveLength(2)
    expect(store.messages[0]!.content).toBe('需要登录的问题')
    expect(store.messages[1]!.status).toBe('done')
    expect(store.messages[1]!.content).toBe('默认回答')

    // 创建会话接口不可达：明确报错，不静默降级丢掉会话 ID
    setActivePinia(createPinia())
    streamMocks.askConversationStream.mockClear()
    streamMocks.askLegacyStream.mockClear()
    apiMocks.createConversation.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: 'HTTP_404',
        message: 'Not Found',
        requestId: 'req-create',
      }),
    )
    const store2 = useConversationsStore()
    await store2.ask('创建会话失败的问题')
    expect(apiMocks.createConversation).toHaveBeenCalledTimes(1)
    expect(streamMocks.askConversationStream).not.toHaveBeenCalled()
    expect(streamMocks.askLegacyStream).not.toHaveBeenCalled()
    expect(store2.activeId).toBeNull()
    expect(store2.messages).toHaveLength(2)
    expect(store2.messages[1]!.status).toBe('error')
    expect(store2.messages[1]!.error).toMatchObject({
      code: 'HTTP_404',
      message: 'Not Found',
      requestId: 'req-create',
    })
    expect(store2.messages[1]!.question).toBe('创建会话失败的问题')
  })

  it('取消生成：AbortController 中断、UI 立即结束、之后到达的事件被忽略', async () => {
    const store = await preparedStore()
    let capturedOptions: { handlers?: StreamHandlers; signal?: AbortSignal } | null = null
    let resolveStream: ((result: StreamResult) => void) | null = null
    streamMocks.askConversationStream.mockImplementation(
      (_id: string, options: { handlers?: StreamHandlers; signal?: AbortSignal }) => {
        capturedOptions = options
        return new Promise<StreamResult>((resolve) => {
          resolveStream = resolve
          options.signal?.addEventListener('abort', () =>
            resolve(streamResult({ aborted: true })),
          )
        })
      },
    )

    const askPromise = store.ask('会被停止的问题')
    await vi.waitFor(() =>
      expect(streamMocks.askConversationStream).toHaveBeenCalledTimes(1),
    )
    expect(store.sending).toBe(true)
    const assistant = store.messages[1]!
    expect(assistant.status).toBe('streaming')
    capturedOptions!.handlers?.onStage?.(stageEvent('retrieve', 'started'))
    capturedOptions!.handlers?.onToken?.(tokenEvent('已接收部分'))
    expect(assistant.content).toBe('已接收部分')

    store.cancelAsk()
    expect(store.sending).toBe(false)
    expect(assistant.status).toBe('cancelled')
    expect(assistant.stages[0]!.status).toBe('aborted')
    expect(capturedOptions!.signal?.aborted).toBe(true)

    // 迟到事件与取消后 resolve 都不能污染状态
    capturedOptions!.handlers?.onToken?.(tokenEvent('迟到内容'))
    capturedOptions!.handlers?.onFinal?.(finalEvent({ answer: '不该出现' }))
    expect(assistant.content).toBe('已接收部分')
    expect(assistant.status).toBe('cancelled')

    resolveStream!(streamResult({ aborted: true }))
    await askPromise
    expect(store.sending).toBe(false)
    expect(assistant.status).toBe('cancelled')
    expect(store.messages).toHaveLength(2)
  })

  it('失败/取消轮次“重新提问”复用问题且不重复插入用户消息', async () => {
    const store = await preparedStore()
    mockConversationStream(({ handlers }) => {
      const err = errorEvent({ code: 'MODEL_ERROR', message: '模型调用失败', requestId: 'req-fail' })
      handlers?.onError?.(err)
      return streamResult({ error: err })
    })
    await store.ask('需要重试的问题')
    expect(store.messages).toHaveLength(2)
    const failedId = store.messages[1]!.id
    expect(store.messages[1]!.status).toBe('error')

    mockConversationStream(({ handlers }) => {
      const final = finalEvent({ answer: '重试成功的答案' })
      handlers?.onToken?.(tokenEvent('重试成功'))
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    await store.retryMessage(failedId)
    expect(streamMocks.askConversationStream).toHaveBeenCalledTimes(2)
    expect(streamMocks.askConversationStream.mock.calls[1]![1]).toMatchObject({
      question: '需要重试的问题',
    })
    expect(store.messages).toHaveLength(2)
    expect(store.messages[0]!.content).toBe('需要重试的问题')
    expect(store.messages[1]!.content).toBe('重试成功的答案')
    expect(store.messages[1]!.status).toBe('done')
  })

  it('CONVERSATION_NOT_FOUND：移除失效会话，重新提问时自动新建会话', async () => {
    const store = await preparedStore()
    streamMocks.askConversationStream.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: 'CONVERSATION_NOT_FOUND',
        message: '会话不存在',
        requestId: 'req-missing',
      }),
    )
    await store.ask('会话被删了')
    expect(store.activeId).toBeNull()
    expect(store.conversations).toEqual([])
    expect(store.messages[1]!.error?.code).toBe('CONVERSATION_NOT_FOUND')

    mockConversationStream(({ handlers }) => {
      const final = finalEvent({ answer: '新会话回答', conversationId: 'c-new' })
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    await store.retryMessage(store.messages[1]!.id)
    expect(apiMocks.createConversation).toHaveBeenCalledTimes(1)
    expect(store.activeId).toBe('c-new')
    expect(store.messages).toHaveLength(2)
    expect(store.messages[1]!.content).toBe('新会话回答')
  })

  it('新会话首问落库后自动以问题派生标题 PATCH；后续轮次不再重复改名', async () => {
    apiMocks.renameConversation.mockResolvedValueOnce(
      summary('c-new', {
        title: '什么是 RRF？请解释混合检索中的排名融合算法…',
        updated_at: '2026-04-01T00:00:00.000Z',
      }),
    )
    mockConversationStream(({ handlers }) => {
      const final = finalEvent({ answer: '首轮回答', conversationId: 'c-new' })
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    const store = useConversationsStore()
    await store.ask('什么是 RRF？请解释混合检索中的排名融合算法以及它为什么比加权求和更稳定')
    await vi.waitFor(() => expect(apiMocks.renameConversation).toHaveBeenCalledTimes(1))
    const [calledId, calledTitle] = apiMocks.renameConversation.mock.calls[0] as [
      string,
      string,
    ]
    expect(calledId).toBe('c-new')
    expect(calledTitle.endsWith('…')).toBe(true)
    expect(calledTitle).toHaveLength(25)
    expect(calledTitle.startsWith('什么是 RRF？')).toBe(true)
    await vi.waitFor(() =>
      expect(store.conversations[0]!.title).toBe(
        '什么是 RRF？请解释混合检索中的排名融合算法…',
      ),
    )

    await store.ask('第二个问题')
    await Promise.resolve()
    expect(apiMocks.renameConversation).toHaveBeenCalledTimes(1)
  })
})

/* ------------------------------ 兼容模式 / 登录 / 健康 ------------------------------ */

describe('兼容模式（/ask/stream）、登录与健康状态', () => {
  it('会话接口不可达时提供显式兼容模式：不创建会话、明确标记 legacy、不写入会话列表', async () => {
    apiMocks.listConversations.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: 'HTTP_404',
        message: 'Not Found',
        requestId: 'req-list-404',
      }),
    )
    const store = useConversationsStore()
    await store.initialize()
    expect(store.listError?.code).toBe('HTTP_404')
    expect(store.initialized).toBe(true)
    expect(store.compatMode).toBe(false)

    const legacyFinal = finalEvent({ answer: '旧接口回答', outcome: 'answered' })
    streamMocks.askLegacyStream.mockImplementationOnce(
      async (options: { handlers?: StreamHandlers }) => {
        options.handlers?.onFinal?.(legacyFinal)
        return streamResult({ final: legacyFinal })
      },
    )

    store.enableCompatMode()
    expect(store.compatMode).toBe(true)
    expect(store.listError).toBeNull()
    await store.ask('兼容模式问题')

    expect(apiMocks.createConversation).not.toHaveBeenCalled()
    expect(streamMocks.askConversationStream).not.toHaveBeenCalled()
    expect(streamMocks.askLegacyStream).toHaveBeenCalledTimes(1)
    expect(streamMocks.askLegacyStream.mock.calls[0]![0]).toMatchObject({
      question: '兼容模式问题',
    })
    expect(store.messages).toHaveLength(2)
    const assistant = store.messages[1]!
    expect(assistant.status).toBe('done')
    expect(assistant.legacy).toBe(true)
    expect(assistant.content).toBe('旧接口回答')
    expect(store.conversations).toEqual([])
    expect(store.activeId).toBeNull()
  })

  it('创建会话失败后的错误卡片可显式“改用兼容接口临时提问”（替换该轮，不重复）', async () => {
    apiMocks.createConversation.mockRejectedValueOnce(
      new ApiError({ status: 404, code: 'HTTP_404', message: 'Not Found' }),
    )
    const store = useConversationsStore()
    await store.ask('旧后端也能问')
    const failedId = store.messages[1]!.id
    expect(store.messages[1]!.error?.code).toBe('HTTP_404')

    streamMocks.askLegacyStream.mockImplementationOnce(
      async (options: { handlers?: StreamHandlers }) => {
        const final = finalEvent({ answer: '兼容回答' })
        options.handlers?.onFinal?.(final)
        return streamResult({ final })
      },
    )
    await store.retryWithLegacy(failedId)
    expect(streamMocks.askLegacyStream).toHaveBeenCalledTimes(1)
    expect(store.messages).toHaveLength(2)
    expect(store.messages[1]!.legacy).toBe(true)
    expect(store.messages[1]!.status).toBe('done')
    expect(store.messages[1]!.content).toBe('兼容回答')
  })

  it('登录成功清理 authRequired 并加载会话；失败向上抛出 ApiError；退出后清理工作区', async () => {
    apiMocks.listConversations.mockRejectedValueOnce(
      new ApiError({ status: 401, code: 'AUTH_REQUIRED', message: '需要登录后访问' }),
    )
    const store = useConversationsStore()
    await store.initialize()
    expect(store.authRequired).toBe(true)

    apiMocks.login.mockRejectedValueOnce(
      new ApiError({ status: 401, code: 'AUTH_FAILED', message: '用户名或密码不正确' }),
    )
    await expect(store.login('admin', 'wrong')).rejects.toMatchObject({
      code: 'AUTH_FAILED',
      status: 401,
    })
    expect(store.authRequired).toBe(true)

    apiMocks.login.mockResolvedValueOnce({ username: 'admin', requestId: 'r-login' })
    apiMocks.listConversations.mockResolvedValueOnce([])
    apiMocks.createConversation.mockResolvedValueOnce(summary('c-after-login'))
    await store.login('admin', 'correct')
    expect(apiMocks.login).toHaveBeenLastCalledWith('admin', 'correct')
    expect(store.authRequired).toBe(false)
    expect(store.authMessage).toBeNull()
    expect(store.activeId).toBe('c-after-login')
    expect(store.conversations.map((c) => c.id)).toEqual(['c-after-login'])

    // 退出：调用 /logout，清空状态并直接回到全屏登录视图（不重新拉取会话列表）
    await store.logout()
    expect(apiMocks.logout).toHaveBeenCalledTimes(1)
    expect(store.activeId).toBeNull()
    expect(store.messages).toEqual([])
    expect(store.conversations).toEqual([])
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
  })

  it('健康状态走公开 /livez + /readyz；异常折叠为 offline 而非触发认证', async () => {
    const store = useConversationsStore()
    await store.refreshHealth()
    expect(store.health.status).toBe('ok')
    expect(store.health.live).toBe(true)
    expect(store.health.ready).toBe(true)
    expect(store.authRequired).toBe(false)

    apiMocks.checkHealth.mockRejectedValueOnce(new Error('boom'))
    await store.refreshHealth()
    expect(store.health.status).toBe('offline')
    expect(store.health.live).toBe(false)
    expect(store.authRequired).toBe(false)
  })
})

/* ------------------------------ 全屏登录生命周期 / 流式模式诚实字段 ------------------------------ */

describe('登录生命周期（/auth/status 引导、会话失效与恢复）', () => {
  it('bootstrap：required 且未登录时停在登录视图，不预拉会话列表', async () => {
    apiMocks.getAuthStatus.mockResolvedValueOnce({
      authRequired: true,
      authenticated: false,
      username: null,
    })
    const store = useConversationsStore()
    await store.bootstrap()
    expect(store.authStatusLoaded).toBe(true)
    expect(store.booting).toBe(false)
    expect(store.authRequired).toBe(true)
    expect(store.authEnforced).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.username).toBeNull()
    expect(apiMocks.listConversations).not.toHaveBeenCalled()
    expect(store.conversations).toEqual([])
  })

  it('bootstrap：已认证或 auto 免登录模式直接进入主界面', async () => {
    apiMocks.getAuthStatus.mockResolvedValueOnce({
      authRequired: true,
      authenticated: true,
      username: 'admin',
    })
    apiMocks.listConversations.mockResolvedValueOnce([summary('c1')])
    apiMocks.getConversation.mockResolvedValueOnce(detail('c1'))
    const store = useConversationsStore()
    await store.bootstrap()
    expect(store.authRequired).toBe(false)
    expect(store.authenticated).toBe(true)
    expect(store.username).toBe('admin')
    expect(store.activeId).toBe('c1')
    expect(store.booting).toBe(false)

    // auto 未配置凭据：auth_required=false → 免登录兼容直接进入主界面。
    setActivePinia(createPinia())
    apiMocks.getAuthStatus.mockResolvedValueOnce({
      authRequired: false,
      authenticated: false,
      username: null,
    })
    apiMocks.listConversations.mockResolvedValueOnce([])
    apiMocks.createConversation.mockResolvedValueOnce(summary('c-auto'))
    const store2 = useConversationsStore()
    await store2.bootstrap()
    expect(store2.authRequired).toBe(false)
    expect(store2.authEnforced).toBe(false)
    expect(store2.authenticated).toBe(false)
    expect(store2.activeId).toBe('c-auto')
    expect(store2.booting).toBe(false)
  })

  it('bootstrap：登录成功后自动恢复此前因 401 失败的草稿提问', async () => {
    apiMocks.getAuthStatus.mockResolvedValueOnce({
      authRequired: true,
      authenticated: false,
      username: null,
    })
    const store = useConversationsStore()
    await store.bootstrap()
    expect(store.authRequired).toBe(true)

    // 模拟会话在提问中途失效：401 触发全屏登录并记录待恢复问题。
    apiMocks.listConversations.mockResolvedValueOnce([summary('c1')])
    apiMocks.getConversation.mockResolvedValueOnce(detail('c1'))
    apiMocks.login.mockResolvedValueOnce({ username: 'admin', requestId: 'r-login' })
    apiMocks.listConversations.mockResolvedValueOnce([summary('c1')])
    apiMocks.getConversation.mockResolvedValueOnce(detail('c1'))
    mockConversationStream(({ handlers }) => {
      const final = finalEvent({ answer: '恢复后的回答', conversationId: 'c1' })
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })

    // 直接调用 store 的失败路径：先让一次 ask 在 401 下失败（authRequired 阻止了直接发送，
    // 因此通过 markAuthLost 模拟抽屉等外围接口 401），再写入 pending。
    store.markAuthLost('需要登录后访问')
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.username).toBeNull()
    expect(store.authMessage).toBe('需要登录后访问')

    await store.login('admin', 'correct')
    expect(store.authRequired).toBe(false)
    expect(store.authenticated).toBe(true)
    expect(store.username).toBe('admin')
    expect(store.activeId).toBe('c1')

    // 待恢复问题：登录成功后自动 runAsk
    setActivePinia(createPinia())
    const store2 = await preparedStore()
    mockConversationStream(() => {
      const err = errorEvent({
        code: 'AUTH_REQUIRED',
        message: '需要登录后访问',
        requestId: 'req-401',
      })
      return streamResult({ error: err })
    })
    await store2.ask('登录后要接着问的问题')
    expect(store2.authRequired).toBe(true)
    expect(store2.authenticated).toBe(false)
    expect(store2.pendingAuthQuestion).toBe('登录后要接着问的问题')
    expect(store2.messages[1]!.status).toBe('error')

    apiMocks.login.mockResolvedValueOnce({ username: 'admin', requestId: 'r-login-2' })
    apiMocks.listConversations.mockResolvedValueOnce([summary('c1')])
    apiMocks.getConversation.mockResolvedValueOnce(detail('c1'))
    mockConversationStream(({ handlers }) => {
      const final = finalEvent({ answer: '登录后恢复的回答' })
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    await store2.login('admin', 'correct')
    expect(store2.authRequired).toBe(false)
    expect(store2.authenticated).toBe(true)
    expect(store2.username).toBe('admin')
    expect(store2.pendingAuthQuestion).toBeNull()
    expect(store2.messages[0]!.content).toBe('登录后要接着问的问题')
    expect(store2.messages[1]!.status).toBe('done')
    expect(store2.messages[1]!.content).toBe('登录后恢复的回答')
  })

  it('退出登录回到登录视图：清空工作区、标记未认证且不重新拉取会话', async () => {
    apiMocks.getAuthStatus.mockResolvedValueOnce({
      authRequired: true,
      authenticated: true,
      username: 'admin',
    })
    apiMocks.listConversations.mockResolvedValueOnce([summary('c1')])
    apiMocks.getConversation.mockResolvedValueOnce(detail('c1'))
    const store = useConversationsStore()
    await store.bootstrap()
    expect(store.authenticated).toBe(true)
    apiMocks.listConversations.mockClear()
    await store.logout()
    expect(apiMocks.logout).toHaveBeenCalledTimes(1)
    expect(store.authRequired).toBe(true)
    expect(store.authEnforced).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.username).toBeNull()
    expect(store.conversations).toEqual([])
    expect(store.messages).toEqual([])
    expect(store.activeId).toBeNull()
    expect(apiMocks.listConversations).not.toHaveBeenCalled()
  })

  it('bootstrap：/auth/status 网络异常时不锁死登录页，进入主界面并显示列表错误', async () => {
    apiMocks.getAuthStatus.mockRejectedValueOnce(
      new ApiError({ status: 0, code: 'NETWORK_ERROR', message: '网络异常' }),
    )
    apiMocks.listConversations.mockRejectedValueOnce(
      new ApiError({ status: 0, code: 'NETWORK_ERROR', message: '网络异常' }),
    )
    const store = useConversationsStore()
    await store.bootstrap()
    expect(store.authStatusLoaded).toBe(true)
    expect(store.authRequired).toBe(false)
    expect(store.booting).toBe(false)
    expect(store.initialized).toBe(true)
    expect(store.listError?.code).toBe('NETWORK_ERROR')
  })
})

describe('阅读卡诚实字段（stream_mode / retrieved_count / 历史追问）', () => {
  it('流式 token/final 捕获真实 stream_mode 与 retrieved_count，并在历史回显时保留', async () => {
    const store = await preparedStore()
    mockConversationStream(({ handlers }) => {
      handlers?.onToken?.({
        ...tokenEvent('部分'),
        streamMode: 'verified_buffered',
      })
      const final = finalEvent({
        answer: '部分有据答案',
        outcome: 'partial_answer',
        code: 'OK',
        partialGeneration: { mode: 'llm_verified' },
        retrievedCount: 2,
        streamMode: 'verified_buffered',
      })
      handlers?.onFinal?.(final)
      return streamResult({ final })
    })
    await store.ask('部分可答的问题')
    const assistant = store.messages[1]!
    expect(assistant.streamMode).toBe('verified_buffered')
    expect(assistant.retrievedCount).toBe(2)

    setActivePinia(createPinia())
    apiMocks.listConversations.mockResolvedValue([summary('c-h')])
    apiMocks.getConversation.mockResolvedValueOnce(
      detail('c-h', [
        { id: 'u1', role: 'user', content: '历史追问', created_at: '' },
        {
          id: 'a1',
          role: 'assistant',
          content: '历史拒答',
          created_at: '',
          outcome: 'no_answer',
          code: 'INSUFFICIENT_EVIDENCE',
          citations: [],
          metadata: { route: 'notes', grade: 'no', retrieved_count: 3, request_id: 'req-h' },
        },
      ]),
    )
    const store2 = useConversationsStore()
    await store2.initialize()
    const history = store2.messages[1]!
    expect(history.retrievedCount).toBe(3)
    expect(history.question).toBe('历史追问')
    expect(history.streamMode).toBeNull()
  })
})
