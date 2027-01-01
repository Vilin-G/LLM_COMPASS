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
const streamMocks = vi.hoisted(() => ({
  askConversationStream: vi.fn(),
  askLegacyStream: vi.fn(),
}))

vi.mock('@/api/conversations', () => apiMocks)
vi.mock('@/api/sse', () => streamMocks)

import { ApiError } from '@/api/http'
import CitationDrawer from '@/components/CitationDrawer.vue'
import type { Citation } from '@/api/types'
import { useConversationsStore } from '@/stores/conversations'

let wrapper: VueWrapper | null = null

function mountDrawer(citation: Citation | null, index = 0) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  wrapper = mount(CitationDrawer, {
    props: { citation, index },
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { store, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('出处阅读抽屉（CitationDrawer）', () => {
  it('按来源文件名请求 /sources/preview，展示真实索引片段、序号、条数上限与截断标记', async () => {
    apiMocks.getSourcePreview.mockResolvedValueOnce({
      source: '检索算法.md',
      chunks: [
        { index: 1, text: 'BM25 的 b 参数默认值是 0.75，用于文档长度归一化。', truncated: false },
        { index: 2, text: 'RRF 完全不用分数，只用名次。', truncated: true },
      ],
      total_chunks: 5,
      returned_chunks: 2,
      max_chunks: 3,
      max_chars: 800,
    })
    const { wrapper: w } = mountDrawer({ source: '检索算法.md' }, 0)
    await flushPromises()

    expect(apiMocks.getSourcePreview).toHaveBeenCalledWith('检索算法.md')
    const text = document.body.textContent ?? ''
    expect(text).toContain('出处阅读')
    expect(text).toContain('[1]')
    expect(text).toContain('检索算法.md')
    expect(text).toContain('来自内存已索引 chunks')
    expect(text).toContain('BM25 的 b 参数默认值是 0.75')
    expect(text).toContain('RRF 完全不用分数，只用名次。')
    expect(text).toContain('索引片段 1')
    expect(text).toContain('索引片段 2')
    expect(text).toContain('已截断至 800 字')
    expect(text).toContain('共 5 个索引片段，展示前 2 段')
    expect(w.find('.source-chunks').exists()).toBe(true)
    expect(w.findAll('.source-chunk')).toHaveLength(2)
  })

  it('复制来源名按钮写入剪贴板并给出打勾反馈', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    apiMocks.getSourcePreview.mockResolvedValueOnce({
      source: 'RAG评估.md',
      chunks: [{ index: 1, text: '真实片段', truncated: false }],
      total_chunks: 1,
      returned_chunks: 1,
      max_chunks: 3,
      max_chars: 800,
    })
    const { wrapper: w } = mountDrawer({ source: 'RAG评估.md' }, 2)
    await flushPromises()
    const copyBtn = w.find('.source-copy-btn')
    expect(copyBtn.text()).toContain('复制来源名')
    await copyBtn.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('RAG评估.md')
    expect(w.find('.source-copy-btn').text()).toContain('已复制来源名')
    expect(w.find('.source-file-badge').text()).toBe('[3]')
  })

  it('来源预览 404（旧后端或来源不在内存索引）：只展示真实文件名，绝不编造片段', async () => {
    apiMocks.getSourcePreview.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: 'SOURCE_NOT_FOUND',
        message: '未找到该来源的已索引片段',
      }),
    )
    const { wrapper: w } = mountDrawer({ source: '不存在的来源.md' }, 0)
    await flushPromises()
    expect(w.find('.source-chunks').exists()).toBe(false)
    const text = w.text()
    expect(text).toContain('不存在的来源.md')
    expect(text).toContain('当前后端未提供该来源的索引片段预览，仅展示真实来源文件名')
    expect(text).toContain('notes/')
  })

  it('会话中途过期（401）：触发 store.markAuthLost 切回全屏登录', async () => {
    apiMocks.getSourcePreview.mockRejectedValueOnce(
      new ApiError({
        status: 401,
        code: 'AUTH_REQUIRED',
        message: '需要登录后访问',
      }),
    )
    const { store } = mountDrawer({ source: '检索算法.md' }, 0)
    await flushPromises()
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.username).toBeNull()
    expect(store.authMessage).toBe('需要登录后访问')
  })

  it('其他错误可重试，重试成功后展示真实片段', async () => {
    apiMocks.getSourcePreview
      .mockRejectedValueOnce(
        new ApiError({ status: 500, code: 'INTERNAL_ERROR', message: '服务内部错误', requestId: 'rid-500' }),
      )
      .mockResolvedValueOnce({
        source: '检索算法.md',
        chunks: [{ index: 1, text: '重试拿到的真实片段', truncated: false }],
        total_chunks: 1,
        returned_chunks: 1,
        max_chunks: 3,
        max_chars: 800,
      })
    const { wrapper: w } = mountDrawer({ source: '检索算法.md' }, 0)
    await flushPromises()
    expect(w.text()).toContain('索引片段加载失败')
    const retryBtn = w.findAll('.source-empty.is-error button')[0]!
    await retryBtn.trigger('click')
    await flushPromises()
    expect(apiMocks.getSourcePreview).toHaveBeenCalledTimes(2)
    expect(w.text()).toContain('重试拿到的真实片段')
    expect(w.find('.source-empty.is-error').exists()).toBe(false)
  })
})
