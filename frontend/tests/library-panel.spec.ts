// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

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
import LibraryPanel from '@/components/LibraryPanel.vue'
import { useConversationsStore } from '@/stores/conversations'

let wrapper: VueWrapper | null = null

const knowledgeData = {
  chunkCount: 130,
  notesFingerprint: 'abcdef1234567890',
  sources: [
    {
      source: '检索算法.md',
      title: '检索算法',
      chunk_count: 24,
      preview: '本笔记介绍 BM25 与向量检索的融合方式……',
    },
    {
      source: 'RAG评估.md',
      title: 'RAG 评估',
      chunk_count: 18,
      preview: '评估检索与生成的两个阶段。',
    },
  ],
}

const previewData = {
  source: '检索算法.md',
  chunks: [
    { index: 1, text: 'BM25 的 b 参数默认值是 0.75，用于文档长度归一化。', truncated: true },
    { index: 2, text: 'RRF 完全不用分数，只按名次融合。', truncated: false },
  ],
  total_chunks: 5,
  returned_chunks: 2,
  max_chunks: 3,
  max_chars: 800,
}

function mountLibrary(options: { role?: 'admin' | 'guest' } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  store.authStatusLoaded = true
  store.booting = false
  store.authEnforced = true
  store.authRequired = false
  store.authenticated = true
  store.username = options.role === 'guest' ? 'guest' : 'admin'
  store.role = options.role ?? 'admin'
  store.subjectId = options.role === 'guest' ? 'guest-3fa9c21b' : 'admin'
  wrapper = mount(LibraryPanel, {
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { store, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
  history.replaceState(null, '', '#/chat')
  rolesMocks.getKnowledgeSources.mockResolvedValue(knowledgeData)
  apiMocks.getSourcePreview.mockResolvedValue(previewData)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  history.replaceState(null, '', '#/chat')
  document.body.innerHTML = ''
})

describe('知识资料库（LibraryPanel）', () => {
  it('渲染书房书架标题、总片段数、刷新按钮与真实来源卡片（标题/文件名/片段数/摘要）', async () => {
    const { wrapper: w } = mountLibrary()
    await flushPromises()
    expect(rolesMocks.getKnowledgeSources).toHaveBeenCalledTimes(1)
    const text = w.text()
    expect(text).toContain('知识资料库')
    expect(text).toContain(
      '当前已索引的笔记语料 · 仅展示内存索引中的真实片段，对话内容不会被写入知识库',
    )
    expect(text).toContain('总片段')
    expect(text).toContain('130')
    const cards = w.findAll('.library-card')
    expect(cards).toHaveLength(2)
    expect(cards[0]!.text()).toContain('检索算法')
    expect(cards[0]!.text()).toContain('检索算法.md')
    expect(cards[0]!.text()).toContain('24 枚片段')
    expect(cards[0]!.text()).toContain('本笔记介绍 BM25 与向量检索的融合方式……')
    expect(cards[1]!.text()).toContain('RAG 评估')
    expect(cards[1]!.text()).toContain('18 枚片段')

    await w.find('.library-refresh-btn').trigger('click')
    await flushPromises()
    expect(rolesMocks.getKnowledgeSources).toHaveBeenCalledTimes(2)
  })

  it('点击“查看索引片段”调用 /sources/preview 并在抽屉展示真实片段与固定只读保护说明', async () => {
    const { wrapper: w } = mountLibrary()
    await flushPromises()
    const openBtn = w.findAll('.library-open-btn')[0]!
    expect(openBtn.text()).toContain('查看索引片段')
    await openBtn.trigger('click')
    await flushPromises()
    expect(apiMocks.getSourcePreview).toHaveBeenCalledWith('检索算法.md')
    expect(w.find('.source-drawer').exists()).toBe(true)
    const text = w.text()
    expect(text).toContain('索引片段预览')
    expect(text).toContain('检索算法.md')
    expect(text).toContain('共 5 个索引片段 · 本次展示 2 段')
    expect(text).toContain(
      '此处仅展示索引内前 2 段样本（只读预览保护），非全文导出。',
    )
    expect(text).toContain('BM25 的 b 参数默认值是 0.75')
    expect(text).toContain('RRF 完全不用分数，只按名次融合。')
    expect(text).toContain('片段预览已截断')
    expect(w.findAll('.source-chunk')).toHaveLength(2)
  })

  it('列表加载失败显示错误状态与重试，重试成功后恢复书架', async () => {
    rolesMocks.getKnowledgeSources
      .mockRejectedValueOnce(
        new ApiError({
          status: 500,
          code: 'INTERNAL_ERROR',
          message: '服务内部错误',
          requestId: 'rid-500',
        }),
      )
      .mockResolvedValueOnce(knowledgeData)
    const { wrapper: w } = mountLibrary()
    await flushPromises()
    const errorState = w.find('.paper-state.is-error')
    expect(errorState.exists()).toBe(true)
    expect(errorState.text()).toContain('书架暂时无法打开')
    expect(errorState.text()).toContain('服务内部错误')
    await errorState.find('button').trigger('click')
    await flushPromises()
    expect(rolesMocks.getKnowledgeSources).toHaveBeenCalledTimes(2)
    expect(w.findAll('.library-card')).toHaveLength(2)
    expect(w.find('.paper-state.is-error').exists()).toBe(false)
  })

  it('索引片段加载失败可重试；404 时提示来源不在内存索引中', async () => {
    apiMocks.getSourcePreview
      .mockRejectedValueOnce(
        new ApiError({ status: 500, code: 'INTERNAL_ERROR', message: '读取失败' }),
      )
      .mockRejectedValueOnce(
        new ApiError({ status: 404, code: 'SOURCE_NOT_FOUND', message: '未找到该来源' }),
      )
      .mockResolvedValueOnce(previewData)
    const { wrapper: w } = mountLibrary()
    await flushPromises()
    await w.findAll('.library-open-btn')[0]!.trigger('click')
    await flushPromises()
    const errorBox = w.find('.source-empty.is-error')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('索引片段加载失败：读取失败')
    await errorBox.find('button').trigger('click')
    await flushPromises()
    expect(apiMocks.getSourcePreview).toHaveBeenCalledTimes(2)
    expect(w.find('.source-empty').text()).toContain('该来源不在当前内存索引中')
    await w.find('.source-empty button').trigger('click')
    await flushPromises()
    expect(apiMocks.getSourcePreview).toHaveBeenCalledTimes(3)
    expect(w.findAll('.source-chunk')).toHaveLength(2)
  })

  it('空库：admin 看到“前往运行与治理添加笔记”并可跳转 #/admin', async () => {
    rolesMocks.getKnowledgeSources.mockResolvedValueOnce({
      chunkCount: 0,
      notesFingerprint: '',
      sources: [],
    })
    const { wrapper: w } = mountLibrary({ role: 'admin' })
    await flushPromises()
    expect(w.findAll('.library-card')).toHaveLength(0)
    expect(w.text()).toContain('知识库暂无已索引笔记')
    const cta = w.find('.library-empty-cta')
    expect(cta.exists()).toBe(true)
    expect(cta.text()).toContain('前往运行与治理添加笔记')
    await cta.trigger('click')
    await flushPromises()
    expect(window.location.hash).toBe('#/admin')
  })

  it('空库：guest 只提示联系管理员补充资料，不显示管理入口', async () => {
    rolesMocks.getKnowledgeSources.mockResolvedValueOnce({
      chunkCount: 0,
      notesFingerprint: '',
      sources: [],
    })
    const { wrapper: w } = mountLibrary({ role: 'guest' })
    await flushPromises()
    expect(w.text()).toContain('知识库暂无已索引笔记')
    expect(w.text()).toContain('请联系管理员补充资料')
    expect(w.find('.library-empty-cta').exists()).toBe(false)
  })

  it('401 会话失效：触发 store.markAuthLost 回到登录态', async () => {
    rolesMocks.getKnowledgeSources.mockRejectedValueOnce(
      new ApiError({ status: 401, code: 'AUTH_REQUIRED', message: '需要登录后访问' }),
    )
    const { store, wrapper: w } = mountLibrary()
    await flushPromises()
    expect(w.exists()).toBe(true)
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.role).toBeNull()
    expect(store.authMessage).toBe('需要登录后访问')
  })
})
