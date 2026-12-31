import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  SseParser,
  askConversationStream,
  askLegacyStream,
  finalFromJsonPayload,
  parseSseText,
  type SseErrorEvent,
  type SseEvent,
  type SseFinalEvent,
  type SseMetaEvent,
  type SseStageEvent,
  type SseTokenEvent,
  type StreamHandlers,
  type StreamResult,
} from '@/api/sse'
import { ApiError } from '@/api/http'

function json(value: unknown): string {
  return JSON.stringify(value)
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('SseParser 帧解析与事件归一化', () => {
  it('解析正常多行 data 帧、event 名、token 与 final 引用/outcome', () => {
    const raw = [
      'event: meta',
      `data: ${json({
        event: 'meta',
        request_id: 'req-1',
        conversation_id: 'conv-1',
        protocol_version: 1,
        elapsed_ms: 0,
      })}`,
      '',
      'event: stage',
      `data: ${json({ event: 'stage', stage: 'router', status: 'started', elapsed_ms: 0 })}`,
      '',
      'event: stage',
      `data: ${json({ event: 'stage', stage: 'router', status: 'finished', duration_ms: 12.5 })}`,
      '',
      'event: token',
      `data: ${json({ event: 'token', text: '你', index: 1, stream_mode: 'live' })}`,
      '',
      // 多行 data：JSON 被拆成两行 data 字段，按 SSE 规范用 \n 连接后仍是合法 JSON
      'event: token',
      'data: {"event":"token",',
      'data: "content":"好"}',
      '',
      'event: final',
      `data: ${json({
        event: 'final',
        conversation_id: 'conv-1',
        user_message_id: 'u-1',
        assistant_message_id: 'a-1',
        request_id: 'req-1',
        result: {
          answer: '你好，世界',
          request_id: 'req-1',
          code: 'OK',
          outcome: 'answered',
          route: 'notes',
          grade: 'yes',
          sources: ['notes/a.md'],
          citations: [{ file: 'notes/a.md', content: '相关片段', score: 0.87 }],
        },
        timing: { total_ms: 120, first_token_ms: 30 },
      })}`,
      '',
    ].join('\n')

    const events = parseSseText(raw)
    expect(events.map((event) => event.type)).toEqual([
      'meta',
      'stage',
      'stage',
      'token',
      'token',
      'final',
    ])

    const meta = events[0] as SseMetaEvent
    expect(meta.requestId).toBe('req-1')
    expect(meta.conversationId).toBe('conv-1')
    expect(meta.protocolVersion).toBe(1)

    const started = events[1] as SseStageEvent
    expect(started.stage).toBe('router')
    expect(started.status).toBe('started')
    const finished = events[2] as SseStageEvent
    expect(finished.status).toBe('finished')
    expect(finished.durationMs).toBe(12.5)

    expect((events[3] as SseTokenEvent).text).toBe('你')
    expect((events[4] as SseTokenEvent).text).toBe('好')

    const final = events[5] as SseFinalEvent
    expect(final.answer).toBe('你好，世界')
    expect(final.answerFound).toBe(true)
    expect(final.outcome).toBe('answered')
    expect(final.code).toBe('OK')
    expect(final.route).toBe('notes')
    expect(final.grade).toBe('yes')
    expect(final.conversationId).toBe('conv-1')
    expect(final.userMessageId).toBe('u-1')
    expect(final.assistantMessageId).toBe('a-1')
    expect(final.requestId).toBe('req-1')
    expect(final.citations).toEqual([
      { file: 'notes/a.md', content: '相关片段', score: 0.87 },
    ])
    expect(final.timing).toEqual({ total_ms: 120, first_token_ms: 30 })
  })

  it('token 字段兼容 text/content/delta/token/data 及嵌套 delta', () => {
    const raw = [
      'data: {"event":"token","text":"A"}',
      '',
      'data: {"event":"token","content":"B"}',
      '',
      'data: {"event":"token","delta":"C"}',
      '',
      'data: {"event":"token","delta":{"content":"D"}}',
      '',
      'data: {"event":"token","data":{"text":"E"}}',
      '',
      'data: {"type":"token","token":"F"}',
      '',
      'event: token',
      'data: {"content":"G"}',
      '',
      'event: token',
      'data: plain text token',
      '',
      'data: {"text":"H"}',
      '',
      'event: heartbeat',
      'data: {"event":"heartbeat","ts":1}',
      '',
      'data: [DONE]',
      '',
    ].join('\n')

    const events = parseSseText(raw)
    const tokens = events.filter((event) => event.type === 'token') as SseTokenEvent[]
    expect(tokens.map((token) => token.text)).toEqual([
      'A',
      'B',
      'C',
      'D',
      'E',
      'F',
      'G',
      'plain text token',
      'H',
    ])
    const unknown = events.filter((event) => event.type === 'unknown')
    expect(unknown).toHaveLength(1)
    expect(unknown[0]).toMatchObject({ type: 'unknown', event: 'heartbeat' })
  })

  it('final 字段兼容：扁平 answer/content、sources 字符串、partial 与拒答（无 token）', () => {
    const partialRaw = [
      'event: final',
      `data: ${json({
        event: 'final',
        content: '可见部分答案',
        sources: ['notes/bm25.md', 'notes/rrf.md'],
        outcome: 'partial_answer',
        code: 'OK',
        partial_mode: 'verified_buffered',
        evidence_coverage: 0.5,
        evidence_gaps: ['笔记未覆盖 rerank 细节'],
        partial_generation: { mode: 'template_fallback', attempts: 2 },
        conversation_id: 'c-2',
      })}`,
      '',
    ].join('\n')
    const partialEvents = parseSseText(partialRaw)
    const partial = partialEvents[0] as SseFinalEvent
    expect(partial.answer).toBe('可见部分答案')
    expect(partial.outcome).toBe('partial_answer')
    expect(partial.partialMode).toBe('verified_buffered')
    expect(partial.partialGeneration).toEqual({ mode: 'template_fallback', attempts: 2 })
    expect(partial.evidenceCoverage).toBe(0.5)
    expect(partial.evidenceGaps).toEqual(['笔记未覆盖 rerank 细节'])
    expect(partial.conversationId).toBe('c-2')
    expect(partial.citations).toEqual([
      { source: 'notes/bm25.md' },
      { source: 'notes/rrf.md' },
    ])

    // 语义拒答：只有 final（无 token），答案文本必须完整保留
    const refusalRaw = [
      'event: final',
      `data: ${json({
        event: 'final',
        answer: '笔记中没有足够证据回答这个问题，未强行作答。',
        outcome: 'no_answer',
        code: 'INSUFFICIENT_EVIDENCE',
        sources: [],
        conversation_id: 'c-3',
        request_id: 'req-refuse',
      })}`,
      '',
    ].join('\n')
    const refusal = parseSseText(refusalRaw)[0] as SseFinalEvent
    expect(refusal.answer).toBe('笔记中没有足够证据回答这个问题，未强行作答。')
    expect(refusal.answerFound).toBe(true)
    expect(refusal.outcome).toBe('no_answer')
    expect(refusal.code).toBe('INSUFFICIENT_EVIDENCE')
    expect(refusal.citations).toEqual([])
    expect(refusal.requestId).toBe('req-refuse')

    // 没有任何答案字段的 final：answer 为 null，由 UI/Store 决定回退或报错
    const emptyFinal = parseSseText(
      'event: final\ndata: {"event":"final","outcome":"no_answer","code":"NO_RETRIEVAL_RESULT"}\n\n',
    )[0] as SseFinalEvent
    expect(emptyFinal.answer).toBeNull()
    expect(emptyFinal.answerFound).toBe(false)

    // 顶层 citations 对象优先于 result.sources 字符串
    const mixed = parseSseText(
      `event: final\ndata: ${json({
        event: 'final',
        citations: [{ source: 'notes/top.md', snippet: '顶层片段' }],
        result: { answer: '混合结构', sources: ['notes/result.md'] },
      })}\n\n`,
    )[0] as SseFinalEvent
    expect(mixed.answer).toBe('混合结构')
    expect(mixed.citations).toEqual([{ source: 'notes/top.md', snippet: '顶层片段' }])
  })

  it('error 事件：嵌套 error 对象与扁平结构、request_id、retry_after_seconds、纯文本兜底', () => {
    const nested = parseSseText(
      `event: error\ndata: ${json({
        event: 'error',
        request_id: 'req-e',
        error: {
          code: 'MODEL_TIMEOUT',
          message: '模型调用超时',
          request_id: 'req-e',
          retryable: true,
          hint: '稍后重试',
          details: { retry_after_seconds: 5, timeout_seconds: 30 },
        },
      })}\n\n`,
    )[0] as SseErrorEvent
    expect(nested.type).toBe('error')
    expect(nested.code).toBe('MODEL_TIMEOUT')
    expect(nested.message).toBe('模型调用超时')
    expect(nested.requestId).toBe('req-e')
    expect(nested.retryable).toBe(true)
    expect(nested.hint).toBe('稍后重试')
    expect(nested.details).toEqual({ retry_after_seconds: 5, timeout_seconds: 30 })
    expect(nested.retryAfterSeconds).toBe(5)

    const flat = parseSseText(
      `event: error\ndata: ${json({
        event: 'error',
        code: 'REQUEST_RATE_LIMITED',
        message: '请求过于频繁，请稍后再试',
        request_id: 'req-r',
        retry_after_seconds: 8,
        conversation_id: 'c-9',
      })}\n\n`,
    )[0] as SseErrorEvent
    expect(flat.code).toBe('REQUEST_RATE_LIMITED')
    expect(flat.retryAfterSeconds).toBe(8)
    expect(flat.requestId).toBe('req-r')
    expect(flat.conversationId).toBe('c-9')

    const plain = parseSseText('event: error\ndata: upstream exploded\n\n')[0] as SseErrorEvent
    expect(plain.code).toBe('STREAM_ERROR')
    expect(plain.message).toBe('upstream exploded')
  })

  it('跨 chunk 截断的不完整 SSE 帧（含 \\r\\n 被拆开、逐字符分块、末尾无空行）', () => {
    const raw =
      'event: meta\r\n' +
      'data: {"event":"meta","request_id":"r","conversation_id":"c"}\r\n' +
      '\r\n' +
      'event: stage\r\n' +
      'data: {"event":"stage","stage":"retrieve","status":"started"}\r\n' +
      '\r\n' +
      'event: token\r\n' +
      'data: {"event":"token","text":"你"}\r\n' +
      '\r\n' +
      'event: token\n' +
      'data: {"event":"token","text":"好"}\n' +
      '\n' +
      'event: final\n' +
      'data: {"event":"final","result":{"answer":"你好","outcome":"answered","code":"OK","citations":["notes/a.md"]}}'

    const expected = parseSseText(raw)
    expect(expected.map((event) => event.type)).toEqual([
      'meta',
      'stage',
      'token',
      'token',
      'final',
    ])

    for (const size of [1, 2, 3, 5, 7, 11]) {
      const parser = new SseParser()
      const events: SseEvent[] = []
      for (let index = 0; index < raw.length; index += size) {
        events.push(...parser.feed(raw.slice(index, index + size)))
      }
      events.push(...parser.flush())
      expect(events).toEqual(expected)
    }

    // \\r 与 \\n 恰好落在两个 chunk 的边界
    const parser = new SseParser()
    const events: SseEvent[] = []
    events.push(...parser.feed('event: token\r'))
    events.push(...parser.feed('\ndata: {"event":"token","content":"X"}\r'))
    events.push(...parser.feed('\n\r'))
    events.push(...parser.feed('\n'))
    events.push(...parser.flush())
    expect(events).toHaveLength(1)
    expect((events[0] as SseTokenEvent).text).toBe('X')

    // 流结束时最后一帧没有末尾空行：只有 flush 才产出
    const tailParser = new SseParser()
    expect(tailParser.feed('event: final\ndata: {"event":"final","answer":"尾帧"}')).toEqual([])
    const tail = tailParser.flush()
    expect(tail).toHaveLength(1)
    expect((tail[0] as SseFinalEvent).answer).toBe('尾帧')
  })

  it('finalFromJsonPayload 支持非流式 JSON 成功响应', () => {
    const final = finalFromJsonPayload({
      conversation_id: 'c-json',
      result: {
        answer: 'JSON 回答',
        outcome: 'answered',
        code: 'OK',
        sources: [{ source: 'notes/x.md', score: 0.5 }],
      },
    })
    expect(final).not.toBeNull()
    expect(final!.answer).toBe('JSON 回答')
    expect(final!.conversationId).toBe('c-json')
    expect(final!.citations).toEqual([{ source: 'notes/x.md', score: 0.5 }])
    expect(finalFromJsonPayload({ event: 'meta', request_id: 'r' })).toBeNull()
    expect(finalFromJsonPayload('not an object')).toBeNull()
  })
})

describe('流式请求：HTTP 错误、SSE 消费与取消', () => {
  function headersOf(init: RequestInit | undefined): Headers {
    if (init?.headers instanceof Headers) return init.headers
    return new Headers(init?.headers as HeadersInit | undefined)
  }

  it('HTTP 非 2xx JSON 错误体：401 AUTH_REQUIRED / 429 REQUEST_RATE_LIMITED + Retry-After', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          code: 'REQUEST_RATE_LIMITED',
          message: '请求过于频繁，请稍后再试',
          request_id: 'req-429',
          hint: '请等待后重试',
          retryable: true,
          details: { retry_after_seconds: 3 },
        }),
        {
          status: 429,
          headers: {
            'Content-Type': 'application/json',
            'Retry-After': '7',
            'X-Request-ID': 'hdr-id',
          },
        },
      ),
    )
    vi.stubGlobal('fetch', fetchMock)

    let caught: unknown
    try {
      await askConversationStream('conv-1', { question: '什么是 RRF？' })
    } catch (err) {
      caught = err
    }
    expect(caught).toBeInstanceOf(ApiError)
    const error = caught as ApiError
    expect(error.status).toBe(429)
    expect(error.code).toBe('REQUEST_RATE_LIMITED')
    expect(error.message).toBe('请求过于频繁，请稍后再试')
    expect(error.requestId).toBe('req-429')
    expect(error.hint).toBe('请等待后重试')
    expect(error.retryable).toBe(true)
    expect(error.retryAfterSeconds).toBe(7)

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/conversations/conv-1/ask')
    expect(init.method).toBe('POST')
    expect(init.credentials).toBe('same-origin')
    expect(init.body).toBe(JSON.stringify({ question: '什么是 RRF？', stream: true }))
    const headers = headersOf(init)
    expect(headers.get('Accept')).toBe('text/event-stream')
    expect(headers.get('Content-Type')).toBe('application/json')

    // 会话 ID 编码
    await askConversationStream('a/b c', { question: 'x' }).catch(() => undefined)
    const [encodedUrl] = fetchMock.mock.calls[1] as unknown as [string]
    expect(encodedUrl).toBe('/conversations/a%2Fb%20c/ask')

    // 401 错误体
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            code: 'AUTH_REQUIRED',
            message: '需要登录后访问',
            request_id: 'req-401',
            hint: '请先在 /login 登录',
          }),
          { status: 401, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    )
    let authErr: unknown
    try {
      await askConversationStream('conv-1', { question: 'x' })
    } catch (err) {
      authErr = err
    }
    expect(authErr).toBeInstanceOf(ApiError)
    expect((authErr as ApiError).status).toBe(401)
    expect((authErr as ApiError).code).toBe('AUTH_REQUIRED')
    expect((authErr as ApiError).requestId).toBe('req-401')

    // 非 JSON 错误体 + 响应头 X-Request-ID 兜底
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('upstream failed', {
            status: 500,
            headers: { 'X-Request-ID': 'hdr-500' },
          }),
      ),
    )
    let plainErr: unknown
    try {
      await askConversationStream('conv-1', { question: 'x' })
    } catch (err) {
      plainErr = err
    }
    expect((plainErr as ApiError).status).toBe(500)
    expect((plainErr as ApiError).code).toBe('HTTP_500')
    expect((plainErr as ApiError).message).toBe('upstream failed')
    expect((plainErr as ApiError).requestId).toBe('hdr-500')
  })

  it('逐块读取 SSE 流并分发事件；取消中断后保留已收到 token 且不抛错', async () => {
    const encoder = new TextEncoder()
    let streamController: ReadableStreamDefaultController<Uint8Array> | null = null
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        streamController = controller
        controller.enqueue(
          encoder.encode(
            'event: meta\ndata: {"event":"meta","request_id":"req-stream","conversation_id":"c-1"}\n\n' +
              'event: token\ndata: {"event":"token","text":"第一段"}\n\n',
          ),
        )
      },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(stream, {
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
          }),
      ),
    )

    const controller = new AbortController()
    const seenTokens: string[] = []
    const seenStages: string[] = []
    const handlers: StreamHandlers = {
      onMeta: () => seenStages.push('meta'),
      onStage: (event) => seenStages.push(`stage:${event.stage}`),
      onToken: (event) => seenTokens.push(event.text),
    }

    const promise = askConversationStream('c-1', {
      question: '长问题',
      signal: controller.signal,
      handlers,
    })
    await vi.waitFor(() => expect(seenTokens).toEqual(['第一段']))
    expect(streamController).not.toBeNull()
    expect(seenStages).toEqual(['meta'])

    controller.abort()
    const result: StreamResult = await promise
    expect(result.aborted).toBe(true)
    expect(result.tokens).toBe('第一段')
    expect(result.meta?.requestId).toBe('req-stream')
    expect(result.meta?.conversationId).toBe('c-1')
    expect(result.final).toBeNull()
    expect(result.error).toBeNull()
    expect(seenTokens).toEqual(['第一段'])

    // 取消后迟到的数据不再影响结果
    try {
      streamController!.enqueue(encoder.encode('event: token\ndata: {"event":"token","text":"迟到"}\n\n'))
    } catch {
      /* 流可能已被 cancel，忽略 */
    }
    expect(result.tokens).toBe('第一段')
  })

  it('取消发生在 fetch 阶段（AbortError）时返回 aborted 而不抛错', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('The operation was aborted.', 'AbortError'))
          })
        })
      }),
    )
    const controller = new AbortController()
    const promise = askConversationStream('c-1', {
      question: '取消我',
      signal: controller.signal,
    })
    setTimeout(() => controller.abort(), 5)
    const result = await promise
    expect(result.aborted).toBe(true)
    expect(result.final).toBeNull()

    // 已取消的 signal 不应再发起 fetch
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const preAborted = await askConversationStream('c-1', {
      question: 'x',
      signal: AbortSignal.abort(),
    })
    expect(preAborted.aborted).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('正常流消费：token + stage + final 分发并返回汇总；/ask/stream 旧接口同样可用', async () => {
    const encoder = new TextEncoder()
    const payload =
      'event: meta\ndata: {"event":"meta","request_id":"r-1","conversation_id":"c-1"}\n\n' +
      'event: stage\ndata: {"event":"stage","stage":"retrieve","status":"started"}\n\n' +
      'event: token\ndata: {"event":"token","text":"答案"}\n\n' +
      'event: final\ndata: {"event":"final","conversation_id":"c-1","user_message_id":"u1","assistant_message_id":"a1","result":{"answer":"答案","outcome":"answered","code":"OK"}}\n\n'
    const bytes = encoder.encode(payload)

    const fetchMock = vi.fn(async () => {
      // 故意每 7 字节切一块，模拟跨 chunk 帧
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          for (let index = 0; index < bytes.length; index += 7) {
            controller.enqueue(bytes.slice(index, index + 7))
          }
          controller.close()
        },
      })
      return new Response(stream, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      })
    })
    vi.stubGlobal('fetch', fetchMock)

    const finalSeen: SseFinalEvent[] = []
    const result = await askConversationStream('c-1', {
      question: '问题',
      handlers: { onFinal: (event) => finalSeen.push(event) },
    })
    expect(result.final?.answer).toBe('答案')
    expect(result.final?.conversationId).toBe('c-1')
    expect(result.final?.userMessageId).toBe('u1')
    expect(result.final?.assistantMessageId).toBe('a1')
    expect(result.tokens).toBe('答案')
    expect(result.stages).toHaveLength(1)
    expect(result.stages[0]!.stage).toBe('retrieve')
    expect(result.meta?.requestId).toBe('r-1')
    expect(finalSeen).toHaveLength(1)

    const legacy = await askLegacyStream({ question: '旧接口问题' })
    expect(legacy.final?.answer).toBe('答案')
    const [legacyUrl, legacyInit] = fetchMock.mock.calls[1] as unknown as [
      string,
      RequestInit,
    ]
    expect(legacyUrl).toBe('/ask/stream')
    expect(legacyInit.body).toBe(JSON.stringify({ question: '旧接口问题' }))
  })

  it('成功但返回 JSON（非 SSE）时归一化成 final；非法 JSON 抛 INVALID_RESPONSE', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              conversation_id: 'c-json',
              result: { answer: '非流式回答', outcome: 'answered', code: 'OK' },
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      ),
    )
    const result = await askConversationStream('c-json', { question: 'q' })
    expect(result.final?.answer).toBe('非流式回答')
    expect(result.final?.conversationId).toBe('c-json')

    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('{broken json', {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
      ),
    )
    let caught: unknown
    try {
      await askConversationStream('c-json', { question: 'q' })
    } catch (err) {
      caught = err
    }
    expect(caught).toBeInstanceOf(ApiError)
    expect((caught as ApiError).code).toBe('INVALID_RESPONSE')
  })
})
