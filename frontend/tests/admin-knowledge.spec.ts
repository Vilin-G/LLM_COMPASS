// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { Modal } from 'ant-design-vue'

const apiMocks = vi.hoisted(() => ({
  listConversations: vi.fn(),
  createConversation: vi.fn(),
  getConversation: vi.fn(),
  renameConversation: vi.fn(),
  deleteConversation: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  checkHealth: vi.fn(),
  getAuthStatus: vi.fn(),
  getSourcePreview: vi.fn(),
}))

const rolesMocks = vi.hoisted(() => ({
  loginAsGuest: vi.fn(),
  getMyFeedback: vi.fn(),
  submitFeedback: vi.fn(),
  getKnowledgeSources: vi.fn(),
  getAdminOverview: vi.fn(),
  refreshAdminIndex: vi.fn(),
  createAdminNote: vi.fn(),
  listAdminSessions: vi.fn(),
  revokeAdminSession: vi.fn(),
  revokeAdminSubject: vi.fn(),
  listAdminFeedback: vi.fn(),
  listAdminAudit: vi.fn(),
}))

vi.mock('@/api/conversations', () => apiMocks)
vi.mock('@/api/roles', () => rolesMocks)
vi.mock('@/api/sse', () => ({
  askConversationStream: vi.fn(),
  askLegacyStream: vi.fn(),
}))

import { ApiError } from '@/api/http'
import AdminKnowledgePanel from '@/components/admin/AdminKnowledgePanel.vue'
import { useConversationsStore } from '@/stores/conversations'
import type { AdminOverview, IndexRefreshResult } from '@/api/types'

let wrapper: VueWrapper | null = null

function makeOverview(overrides: Partial<AdminOverview> = {}): AdminOverview {
  return {
    health: {
      raw: {},
      indexChunkCount: 130,
      indexNotesFingerprint: 'abcdef1234567890abcdef',
      retrieval: { mode: 'hybrid' },
      config: {
        chat_model: 'deepseek-chat',
        embedding_backend: 'local',
        embedding_model: 'bge-small-zh',
      },
      concurrency: { max_concurrent_requests: 4, in_flight: 0, request_timeout_seconds: 120 },
    },
    diskNotesFingerprint: 'ffff0000111122223333',
    indexDirty: true,
    metrics: {
      uptimeSeconds: 100,
      requestsTotal: 3,
      errorsTotal: 0,
      inFlight: 0,
      peakInFlight: 1,
      byCode: { OK: 3 },
      byHttpStatus: { 200: 3 },
      latencyCount: 3,
      latencyAvgMs: 100,
      latencyMaxMs: 200,
    },
    limits: {
      askRateLimit: 300,
      askRateWindowSeconds: 60,
      guestAskRateLimit: 20,
      guestAskRateWindowSeconds: 60,
      guestAccessEnabled: true,
    },
    ...overrides,
  }
}

const refreshOk: IndexRefreshResult = {
  chunkCount: 132,
  notesFingerprint: 'newfp1234567890',
  rebuilt: false,
  incremental: true,
  chunksAdded: 2,
  chunksUpdated: 1,
  chunksDeleted: 0,
  chunksUnchanged: 129,
  durationMs: 842.4,
  rebuildReason: null,
}

function mountPanel() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  store.authStatusLoaded = true
  store.booting = false
  store.authEnforced = true
  store.authRequired = false
  store.authenticated = true
  store.username = 'admin'
  store.role = 'admin'
  store.subjectId = 'admin'
  wrapper = mount(AdminKnowledgePanel, {
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { store, wrapper }
}

async function fillValidForm(w: VueWrapper) {
  await w.find('#note-filename').setValue('部署备忘.md')
  await w.find('#note-content').setValue('# 部署备忘\n\n正文内容')
}

beforeEach(() => {
  vi.clearAllMocks()
  rolesMocks.getAdminOverview.mockResolvedValue(makeOverview())
  rolesMocks.refreshAdminIndex.mockResolvedValue(refreshOk)
  rolesMocks.createAdminNote.mockResolvedValue({
    filename: '部署备忘.md',
    bytes: 128,
    action: 'created',
    syncNow: true,
    refresh: refreshOk,
  })
  apiMocks.checkHealth.mockResolvedValue({ status: 'ok', live: true, ready: true, checkedAt: 1 })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('运行与治理 · 知识库与索引（AdminKnowledgePanel）', () => {
  it('index_dirty=true 显示暖琥珀不同步提示、索引概览与“立即增量同步”按钮', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(1)
    const banner = w.find('.index-banner.is-dirty')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain(
      '磁盘上的笔记文件与当前内存索引不一致（可能有外部修改尚未同步）',
    )
    expect(banner.find('.index-banner-sync-btn').exists()).toBe(true)
    expect(banner.find('.index-banner-sync-btn').text()).toBe('立即增量同步')
    const overviewText = w.find('.overview-card').text()
    expect(overviewText).toContain('130')
    expect(overviewText).toContain('abcdef123456')
    expect(overviewText).toContain('deepseek-chat')
    expect(overviewText).toContain('local / bge-small-zh')
  })

  it('index_dirty=false 显示松青“索引与磁盘笔记一致”且不显示立即同步按钮', async () => {
    rolesMocks.getAdminOverview.mockResolvedValueOnce(
      makeOverview({
        indexDirty: false,
        diskNotesFingerprint: 'abcdef1234567890abcdef',
      }),
    )
    const { wrapper: w } = mountPanel()
    await flushPromises()
    expect(w.find('.index-banner.is-dirty').exists()).toBe(false)
    expect(w.find('.index-banner.is-fresh').exists()).toBe(true)
    expect(w.find('.index-banner.is-fresh').text()).toContain('索引与磁盘笔记一致')
    expect(w.find('.index-banner-sync-btn').exists()).toBe(false)
    expect(w.find('.sync-now-btn').exists()).toBe(true)
  })

  it('增量同步展示真实 chunks_added/updated/deleted/unchanged/chunk_count/duration，并刷新 overview 与健康状态', async () => {
    const { store, wrapper: w } = mountPanel()
    await flushPromises()
    await w.find('.sync-now-btn').trigger('click')
    await flushPromises()
    expect(rolesMocks.refreshAdminIndex).toHaveBeenCalledTimes(1)
    const card = w.find('.refresh-result-card')
    expect(card.exists()).toBe(true)
    const text = card.text()
    expect(text).toContain('本次增量同步结果')
    expect(text).toContain('新增片段')
    expect(card.find('.refresh-added').text()).toBe('2')
    expect(card.find('.refresh-updated').text()).toBe('1')
    expect(card.find('.refresh-deleted').text()).toBe('0')
    expect(card.find('.refresh-unchanged').text()).toBe('129')
    expect(card.find('.refresh-total').text()).toBe('132')
    expect(card.find('.refresh-duration').text()).toBe('842 ms')
    expect(text).not.toContain('本次无内容变化')
    expect(text).not.toContain('本次执行了全量重建')
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(2)
    expect(apiMocks.checkHealth).toHaveBeenCalledTimes(1)
    expect(store.health.status).toBe('ok')
  })

  it('全 0 变更时明确显示“本次无内容变化，未产生额外嵌入计算”', async () => {
    rolesMocks.refreshAdminIndex.mockResolvedValueOnce({
      ...refreshOk,
      chunkCount: 130,
      chunksAdded: 0,
      chunksUpdated: 0,
      chunksDeleted: 0,
      chunksUnchanged: 130,
    })
    const { wrapper: w } = mountPanel()
    await flushPromises()
    await w.find('.sync-now-btn').trigger('click')
    await flushPromises()
    const text = w.find('.refresh-result-card').text()
    expect(text).toContain('本次无内容变化，未产生额外嵌入计算')
    expect(text).not.toContain('本次执行了全量重建')
  })

  it('rebuilt=true / incremental=false 时如实标注全量重建与原因', async () => {
    rolesMocks.refreshAdminIndex.mockResolvedValueOnce({
      ...refreshOk,
      rebuilt: true,
      incremental: false,
      rebuildReason: 'config_changed',
      chunksAdded: 130,
      chunksUpdated: 0,
      chunksUnchanged: 0,
    })
    const { wrapper: w } = mountPanel()
    await flushPromises()
    await w.find('.sync-now-btn').trigger('click')
    await flushPromises()
    const text = w.find('.refresh-result-card').text()
    expect(text).toContain('本次执行了全量重建')
    expect(text).toContain('重建原因：config_changed')
    expect(w.find('.refresh-rebuilt').exists()).toBe(true)
  })

  it('文件名与正文实时校验：非法时内联提示并禁用提交，不发请求', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    const submit = w.find('.note-submit-btn')
    expect(submit.attributes('disabled')).toBeDefined()

    await w.find('#note-filename').setValue('bad/path.md')
    await w.find('#note-content').setValue('# 标题\n\n正文')
    expect(w.text()).toContain('文件名不能包含路径分隔符')
    expect(submit.attributes('disabled')).toBeDefined()

    await w.find('#note-filename').setValue('部署备忘.txt')
    expect(w.find('.field-error').text()).toContain('仅支持 .md 文件名（大小写不敏感）')
    expect(submit.attributes('disabled')).toBeDefined()

    await w.find('#note-filename').setValue('.hidden.md')
    expect(w.text()).toContain('文件名不能以 . 开头')
    expect(submit.attributes('disabled')).toBeDefined()

    await w.find('#note-filename').setValue('部署备忘.md')
    expect(w.find('.field-error').exists()).toBe(false)
    expect(submit.attributes('disabled')).toBeUndefined()

    await w.find('#note-content').setValue('字'.repeat(8001))
    expect(w.text()).toContain('超过 8000 字上限')
    expect(submit.attributes('disabled')).toBeDefined()
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(rolesMocks.createAdminNote).not.toHaveBeenCalled()
  })

  it('409 NOTE_EXISTS：Modal.confirm 确认后才带 overwrite=true 与相同 sync_now 重发', async () => {
    let captured: { content?: unknown; onOk?: () => unknown; onCancel?: () => unknown } | null =
      null
    const confirmSpy = vi.spyOn(Modal, 'confirm').mockImplementation(((config: Record<string, unknown>) => {
      captured = config as {
        content?: unknown
        onOk?: () => unknown
        onCancel?: () => unknown
      }
      return {} as never
    }) as never)
    rolesMocks.createAdminNote
      .mockRejectedValueOnce(
        new ApiError({
          status: 409,
          code: 'NOTE_EXISTS',
          message: '同名笔记已存在',
          requestId: 'rid-409',
        }),
      )
      .mockResolvedValueOnce({
        filename: '部署备忘.md',
        bytes: 128,
        action: 'overwritten',
        syncNow: true,
        refresh: refreshOk,
      })
    const { wrapper: w } = mountPanel()
    await flushPromises()
    await fillValidForm(w)
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(rolesMocks.createAdminNote).toHaveBeenCalledTimes(1)
    expect(rolesMocks.createAdminNote.mock.calls[0]![0]).toEqual({
      filename: '部署备忘.md',
      content: '# 部署备忘\n\n正文内容',
      overwrite: false,
      sync_now: true,
    })
    expect(confirmSpy).toHaveBeenCalledTimes(1)
    expect(String(captured!.content)).toContain('同名笔记已存在，是否覆盖原内容？')

    captured!.onOk?.()
    await flushPromises()
    expect(rolesMocks.createAdminNote).toHaveBeenCalledTimes(2)
    expect(rolesMocks.createAdminNote.mock.calls[1]![0]).toMatchObject({
      filename: '部署备忘.md',
      overwrite: true,
      sync_now: true,
    })
    const result = w.find('.note-result')
    expect(result.exists()).toBe(true)
    expect(result.text()).toContain('已覆盖《部署备忘.md》')
    expect(result.text()).toContain('128 字节')
    expect(result.find('.refresh-result-card').exists()).toBe(true)
    expect(result.text()).toContain('写入后同步结果')
  })

  it('409 取消覆盖：不发送 overwrite=true 请求，保留原笔记', async () => {
    let captured: { onCancel?: () => unknown } | null = null
    vi.spyOn(Modal, 'confirm').mockImplementation(((config: Record<string, unknown>) => {
      captured = config as { onCancel?: () => unknown }
      return {} as never
    }) as never)
    rolesMocks.createAdminNote.mockRejectedValueOnce(
      new ApiError({ status: 409, code: 'NOTE_EXISTS', message: '同名笔记已存在' }),
    )
    const { wrapper: w } = mountPanel()
    await flushPromises()
    await fillValidForm(w)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(rolesMocks.createAdminNote).toHaveBeenCalledTimes(1)
    captured!.onCancel?.()
    await flushPromises()
    expect(rolesMocks.createAdminNote).toHaveBeenCalledTimes(1)
    expect(w.text()).toContain('已取消覆盖')
    expect(w.find('.note-result').exists()).toBe(false)
  })

  it('sync_now=false 时不自动同步：显示“已新建”与未同步说明，不展示同步结果卡', async () => {
    rolesMocks.createAdminNote.mockResolvedValueOnce({
      filename: '部署备忘.md',
      bytes: 20,
      action: 'created',
      syncNow: false,
      refresh: null,
    })
    const { wrapper: w } = mountPanel()
    await flushPromises()
    await fillValidForm(w)
    await w.find('.sync-now-row .ant-switch').trigger('click')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(rolesMocks.createAdminNote).toHaveBeenCalledTimes(1)
    expect(rolesMocks.createAdminNote.mock.calls[0]![0]).toMatchObject({
      overwrite: false,
      sync_now: false,
    })
    const result = w.find('.note-result')
    expect(result.text()).toContain('已新建《部署备忘.md》')
    expect(result.text()).toContain('尚未同步到内存索引')
    expect(result.find('.refresh-result-card').exists()).toBe(false)
  })

  it('400 / 413 内联展示后端 message 与业务码', async () => {
    rolesMocks.createAdminNote
      .mockRejectedValueOnce(
        new ApiError({
          status: 400,
          code: 'INVALID_NOTE_CONTENT',
          message: '正文不符合要求',
        }),
      )
      .mockRejectedValueOnce(
        new ApiError({
          status: 413,
          code: 'REQUEST_TOO_LARGE',
          message: '请求体过大，已拒绝',
        }),
      )
    const { wrapper: w } = mountPanel()
    await flushPromises()
    await fillValidForm(w)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.text()).toContain('正文不符合要求')
    expect(w.text()).toContain('INVALID_NOTE_CONTENT')

    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.text()).toContain('请求体过大，已拒绝')
    expect(w.text()).toContain('REQUEST_TOO_LARGE')
    expect(w.text()).not.toContain('正文不符合要求')
  })

  it('选择本地 .md 文件：纯本地 File.text() 读取，超过 8000 字明确提示且不自动截断', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    const bigText = '字'.repeat(8001)
    const file = { name: 'big.md', text: async () => bigText }
    const input = w.find('.note-file-input')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [file],
    })
    await input.trigger('change')
    await flushPromises()
    expect((w.find('#note-filename').element as HTMLInputElement).value).toBe('big.md')
    expect((w.find('#note-content').element as HTMLTextAreaElement).value.length).toBe(8001)
    expect(w.find('.file-notice').text()).toContain('超过正文 8000 字上限')
    expect(w.find('.file-notice').text()).toContain('未自动截断')
    expect(w.find('.note-submit-btn').attributes('disabled')).toBeDefined()
    expect(rolesMocks.createAdminNote).not.toHaveBeenCalled()
  })
})
