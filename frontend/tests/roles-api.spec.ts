import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getAuthStatus } from '@/api/http'
import {
  createAdminNote,
  getAdminOverview,
  getKnowledgeSources,
  getMyFeedback,
  listAdminAudit,
  listAdminFeedback,
  listAdminSessions,
  loginAsGuest,
  parseIndexRefresh,
  parseTimestampToMs,
  refreshAdminIndex,
  revokeAdminSession,
  revokeAdminSubject,
  submitFeedback,
} from '@/api/roles'
import { parseSseText, type SseFinalEvent } from '@/api/sse'

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

const fetchMock = vi.fn()

function useFetch() {
  vi.stubGlobal('fetch', fetchMock)
}

function lastCall(): { url: string; init: RequestInit } {
  const call = fetchMock.mock.calls[fetchMock.mock.calls.length - 1]!
  return { url: String(call[0]), init: call[1] as RequestInit }
}

afterEach(() => {
  vi.unstubAllGlobals()
  fetchMock.mockReset()
})

describe('/auth/status 与角色字段解析', () => {
  it('解析 role / subject_id / guest_access_enabled，并保留原有字段', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        auth_required: true,
        authenticated: true,
        username: 'admin',
        role: 'admin',
        subject_id: 'admin',
        guest_access_enabled: true,
      }),
    )
    const status = await getAuthStatus()
    expect(status).toEqual({
      authRequired: true,
      authenticated: true,
      username: 'admin',
      role: 'admin',
      subjectId: 'admin',
      guestAccessEnabled: true,
    })
    expect(lastCall().url).toBe('/auth/status')
  })

  it('缺少新字段时向后兼容：role/subjectId 为 null，guestAccessEnabled 默认 false', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        auth_required: true,
        authenticated: false,
        username: null,
      }),
    )
    const status = await getAuthStatus()
    expect(status).toEqual({
      authRequired: true,
      authenticated: false,
      username: null,
      role: null,
      subjectId: null,
      guestAccessEnabled: false,
    })
  })

  it('未登录但开放访客入口：角色为空、guestAccessEnabled=true', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        auth_required: true,
        authenticated: false,
        username: null,
        role: null,
        subject_id: null,
        guest_access_enabled: true,
      }),
    )
    const status = await getAuthStatus()
    expect(status.role).toBeNull()
    expect(status.subjectId).toBeNull()
    expect(status.guestAccessEnabled).toBe(true)
  })
})

describe('访客进入与错误体解析', () => {
  it('POST /auth/guest 发送空对象并解析访客主体', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ok: true,
        username: 'guest',
        role: 'guest',
        subject_id: 'guest-3fa9c21b',
      }),
    )
    const result = await loginAsGuest()
    expect(result).toEqual({
      username: 'guest',
      role: 'guest',
      subjectId: 'guest-3fa9c21b',
    })
    const call = lastCall()
    expect(call.url).toBe('/auth/guest')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toEqual({})
  })

  it('403 FORBIDDEN 顶层错误 JSON 解析为 ApiError（status/code/message）', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          code: 'FORBIDDEN',
          message: '访客体验未开放',
          request_id: 'rid-403',
        },
        403,
      ),
    )
    await expect(loginAsGuest()).rejects.toMatchObject({
      status: 403,
      code: 'FORBIDDEN',
      message: '访客体验未开放',
      requestId: 'rid-403',
    })
    try {
      fetchMock.mockResolvedValueOnce(
        jsonResponse({ code: 'FORBIDDEN', message: '访客体验未开放' }, 403),
      )
      await loginAsGuest()
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError)
    }
  })

  it('429 读取 Retry-After 响应头', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        { code: 'AUTH_RATE_LIMITED', message: '进入过于频繁', request_id: 'rid-429' },
        429,
        { 'Retry-After': '17' },
      ),
    )
    await expect(loginAsGuest()).rejects.toMatchObject({
      status: 429,
      code: 'AUTH_RATE_LIMITED',
      retryAfterSeconds: 17,
    })
  })
})

describe('反馈接口契约', () => {
  it('POST /feedback：👍 不发送 reason；👎 发送 reason 与备注', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ok: true,
        item: {
          message_id: 'msg-1',
          rating: 'up',
          reason: null,
          comment: null,
        },
      }),
    )
    const up = await submitFeedback({ message_id: 'msg-1', rating: 'up', reason: 'other' })
    expect(up).toEqual({
      messageId: 'msg-1',
      rating: 'up',
      reason: null,
      comment: null,
    })
    let body = JSON.parse(String(lastCall().init.body))
    expect(body).toEqual({ message_id: 'msg-1', rating: 'up' })
    expect(lastCall().url).toBe('/feedback')

    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ok: true,
        item: {
          message_id: 'msg-1',
          rating: 'down',
          reason: 'wrong_refusal',
          comment: '笔记里明明有',
        },
      }),
    )
    const down = await submitFeedback({
      message_id: 'msg-1',
      rating: 'down',
      reason: 'wrong_refusal',
      comment: '  笔记里明明有  ',
    })
    expect(down.reason).toBe('wrong_refusal')
    body = JSON.parse(String(lastCall().init.body))
    expect(body).toEqual({
      message_id: 'msg-1',
      rating: 'down',
      reason: 'wrong_refusal',
      comment: '笔记里明明有',
    })
  })

  it('GET /feedback/mine 解析回显列表', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        items: [
          {
            message_id: 'msg-1',
            rating: 'down',
            reason: 'wrong_citation',
            comment: '引用不对应',
          },
        ],
      }),
    )
    const items = await getMyFeedback()
    expect(items).toEqual([
      {
        messageId: 'msg-1',
        rating: 'down',
        reason: 'wrong_citation',
        comment: '引用不对应',
      },
    ])
    expect(lastCall().url).toBe('/feedback/mine')
  })
})

describe('知识资料库接口', () => {
  it('GET /knowledge/sources 解析卡片字段与总片段数', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        chunk_count: 130,
        notes_fingerprint: 'abcdef123456',
        sources: [
          {
            source: '检索算法.md',
            title: '检索算法',
            chunk_count: 24,
            preview: '本笔记介绍 BM25 与向量检索的融合方式……',
          },
          { source: '无标题.md', chunk_count: 3 },
        ],
      }),
    )
    const data = await getKnowledgeSources()
    expect(data.chunkCount).toBe(130)
    expect(data.notesFingerprint).toBe('abcdef123456')
    expect(data.sources).toEqual([
      {
        source: '检索算法.md',
        title: '检索算法',
        chunk_count: 24,
        preview: '本笔记介绍 BM25 与向量检索的融合方式……',
      },
      {
        source: '无标题.md',
        title: '无标题',
        chunk_count: 3,
        preview: '',
      },
    ])
    expect(lastCall().url).toBe('/knowledge/sources')
  })
})

describe('管理端接口契约（URL / 方法 / 解析）', () => {
  it('GET /admin/overview 解析 health/metrics/limits/index_dirty', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        health: {
          index: { chunk_count: 130, notes_fingerprint: 'fp-index' },
          retrieval: { mode: 'hybrid' },
          config: {
            chat_model: 'deepseek-chat',
            embedding_backend: 'local',
            embedding_model: 'bge-small-zh',
          },
          concurrency: { max_concurrent_requests: 4, in_flight: 0 },
        },
        disk_notes_fingerprint: 'fp-disk',
        index_dirty: true,
        metrics: {
          uptime_seconds: 123.4,
          requests_total: 10,
          errors_total: 1,
          in_flight: 0,
          peak_in_flight: 2,
          by_code: { OK: 8 },
          by_http_status: { 200: 8 },
          latency_ms: { count: 8, avg: 8500.5, max: 20000.1 },
        },
        limits: {
          ask_rate_limit: 300,
          ask_rate_window_seconds: 60,
          guest_ask_rate_limit: 20,
          guest_ask_rate_window_seconds: 60,
          guest_access_enabled: true,
        },
      }),
    )
    const overview = await getAdminOverview()
    expect(overview.indexDirty).toBe(true)
    expect(overview.diskNotesFingerprint).toBe('fp-disk')
    expect(overview.health.indexChunkCount).toBe(130)
    expect(overview.health.indexNotesFingerprint).toBe('fp-index')
    expect(overview.health.config.chat_model).toBe('deepseek-chat')
    expect(overview.metrics.latencyAvgMs).toBe(8500.5)
    expect(overview.metrics.latencyMaxMs).toBe(20000.1)
    expect(overview.metrics.byHttpStatus).toEqual({ 200: 8 })
    expect(overview.limits.guestAskRateLimit).toBe(20)
    expect(overview.limits.guestAccessEnabled).toBe(true)
    expect(lastCall().url).toBe('/admin/overview')
  })

  it('POST /admin/index/refresh 发送 {} 并解析扁平 refresh 结果', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        chunk_count: 132,
        notes_fingerprint: 'new-fp',
        rebuilt: false,
        incremental: true,
        chunks_added: 2,
        chunks_updated: 1,
        chunks_deleted: 0,
        chunks_unchanged: 129,
        duration_ms: 842.5,
      }),
    )
    const result = await refreshAdminIndex()
    expect(result).toMatchObject({
      chunkCount: 132,
      rebuilt: false,
      incremental: true,
      chunksAdded: 2,
      chunksUpdated: 1,
      chunksDeleted: 0,
      chunksUnchanged: 129,
      durationMs: 842.5,
      rebuildReason: null,
    })
    const call = lastCall()
    expect(call.url).toBe('/admin/index/refresh')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toEqual({})
  })

  it('parseIndexRefresh 保留全量重建标记与原因', () => {
    const result = parseIndexRefresh({
      chunk_count: 10,
      rebuilt: true,
      incremental: false,
      rebuild_reason: 'config_changed',
      chunks_added: 10,
    })
    expect(result.rebuilt).toBe(true)
    expect(result.incremental).toBe(false)
    expect(result.rebuildReason).toBe('config_changed')
  })

  it('POST /admin/notes 发送完整请求体并解析 action/refresh', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        filename: '部署备忘.md',
        bytes: 128,
        action: 'overwritten',
        sync_now: true,
        refresh: {
          chunk_count: 132,
          notes_fingerprint: 'new-fp',
          rebuilt: false,
          incremental: true,
          chunks_added: 2,
          chunks_updated: 0,
          chunks_deleted: 0,
          chunks_unchanged: 130,
          duration_ms: 100,
        },
      }),
    )
    const result = await createAdminNote({
      filename: '部署备忘.md',
      content: '# 部署备忘\n\n正文',
      overwrite: true,
      sync_now: true,
    })
    expect(result.action).toBe('overwritten')
    expect(result.refresh?.chunksAdded).toBe(2)
    const call = lastCall()
    expect(call.url).toBe('/admin/notes')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toEqual({
      filename: '部署备忘.md',
      content: '# 部署备忘\n\n正文',
      overwrite: true,
      sync_now: true,
    })
  })

  it('会话时间戳：Unix 秒浮点数与 ISO 字符串均归一化为毫秒；列表按契约解析', async () => {
    expect(parseTimestampToMs(1798000000.5)).toBe(1798000000500)
    expect(parseTimestampToMs('1798000000')).toBe(1798000000000)
    expect(parseTimestampToMs('2027-01-01T00:00:00.000Z')).toBe(
      Date.parse('2027-01-01T00:00:00.000Z'),
    )
    expect(parseTimestampToMs('bad')).toBeNull()

    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        items: [
          {
            session_id: '0123456789abcdef',
            username: 'guest',
            subject_id: 'guest-3fa9c21b',
            role: 'guest',
            created_at: 1798000000.0,
            last_seen_at: 1798000100.5,
            idle_expires_at: 1798001900.0,
            absolute_expires_at: 1798007200.0,
            current: true,
          },
        ],
      }),
    )
    const sessions = await listAdminSessions()
    expect(sessions).toHaveLength(1)
    expect(sessions[0]).toMatchObject({
      sessionId: '0123456789abcdef',
      username: 'guest',
      subjectId: 'guest-3fa9c21b',
      role: 'guest',
      current: true,
    })
    expect(sessions[0]!.createdAt).toBe(1798000000000)
    expect(sessions[0]!.lastSeenAt).toBe(1798000100500)
    expect(lastCall().url).toBe('/admin/sessions')
  })

  it('DELETE /admin/sessions/{session_id} 与 POST /admin/subjects/revoke 使用正确方法与请求体', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ session_id: 'sess/with space', revoked: true }),
    )
    const revoked = await revokeAdminSession('sess/with space')
    expect(revoked.revoked).toBe(true)
    let call = lastCall()
    expect(call.url).toBe('/admin/sessions/sess%2Fwith%20space')
    expect(call.init.method).toBe('DELETE')

    fetchMock.mockResolvedValueOnce(
      jsonResponse({ subject_id: 'guest-3fa9c21b', revoked_count: 2 }),
    )
    const batch = await revokeAdminSubject('guest-3fa9c21b')
    expect(batch).toEqual({ subjectId: 'guest-3fa9c21b', revokedCount: 2 })
    call = lastCall()
    expect(call.url).toBe('/admin/subjects/revoke')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(String(call.init.body))).toEqual({
      subject_id: 'guest-3fa9c21b',
    })
  })

  it('GET /admin/feedback 按 rating 构建 query 并解析 question_snapshot', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        total: 1,
        items: [
          {
            id: 'fb-1',
            owner: 'guest-3fa9c21b',
            message_id: 'msg-1',
            conversation_id: 'conv-1',
            outcome: 'partial_answer',
            rating: 'down',
            reason: 'wrong_citation',
            comment: '引用段落和问题不对应',
            question_snapshot: 'BM25 的 b 参数控制什么？',
            created_at: '2027-01-01T12:00:00+08:00',
          },
        ],
      }),
    )
    const result = await listAdminFeedback({ rating: 'down', limit: 100 })
    expect(result.total).toBe(1)
    expect(result.items[0]).toMatchObject({
      id: 'fb-1',
      owner: 'guest-3fa9c21b',
      messageId: 'msg-1',
      rating: 'down',
      reason: 'wrong_citation',
      questionSnapshot: 'BM25 的 b 参数控制什么？',
      outcome: 'partial_answer',
    })
    expect(lastCall().url).toBe('/admin/feedback?rating=down&limit=100')

    fetchMock.mockResolvedValueOnce(jsonResponse({ total: 0, items: [] }))
    await listAdminFeedback({ limit: 100 })
    expect(lastCall().url).toBe('/admin/feedback?limit=100')
    expect(lastCall().url).not.toContain('rating=')
  })

  it('GET /admin/audit?limit=50 解析脱敏审计记录', async () => {
    useFetch()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        items: [
          {
            ts: '2027-01-01T12:00:00+08:00',
            event: 'login_success',
            result: 'ok',
            ip: '127.0.0.1',
            subject_fp: 'abcd1234',
          },
        ],
      }),
    )
    const items = await listAdminAudit(50)
    expect(items).toEqual([
      {
        ts: '2027-01-01T12:00:00+08:00',
        event: 'login_success',
        result: 'ok',
        ip: '127.0.0.1',
        subjectFp: 'abcd1234',
        raw: {
          ts: '2027-01-01T12:00:00+08:00',
          event: 'login_success',
          result: 'ok',
          ip: '127.0.0.1',
          subject_fp: 'abcd1234',
        },
      },
    ])
    expect(lastCall().url).toBe('/admin/audit?limit=50')
  })
})

describe('SSE final 增补字段', () => {
  it('解析 final.result 的 decision_reason/fact_judgments 与顶层 stream_mode/assistant_message_id', () => {
    const raw = [
      'event: final',
      `data: ${JSON.stringify({
        event: 'final',
        conversation_id: 'conv-1',
        user_message_id: 'u-1',
        assistant_message_id: 'a-1',
        stream_mode: 'verified_buffered',
        result: {
          answer: '部分有据答案',
          outcome: 'partial_answer',
          code: 'OK',
          route: 'notes',
          grade: 'partial',
          evidence_coverage: 0.75,
          evidence_gaps: ['缺少 rerank 说明'],
          decision_reason: 'subgoal_partial_supported',
          fact_judgments: [
            { fact: '事实一', verdict: 'supported' },
            { fact: '事实二', verdict: 'missing' },
          ],
        },
      })}`,
      '',
    ].join('\n')
    const final = parseSseText(raw)[0] as SseFinalEvent
    expect(final.streamMode).toBe('verified_buffered')
    expect(final.assistantMessageId).toBe('a-1')
    expect(final.evidenceCoverage).toBe(0.75)
    expect(final.evidenceGaps).toEqual(['缺少 rerank 说明'])
    expect(final.decisionReason).toBe('subgoal_partial_supported')
    expect(final.factJudgments).toHaveLength(2)
    expect(final.factJudgments[0]).toMatchObject({ fact: '事实一', verdict: 'supported' })
  })
})
