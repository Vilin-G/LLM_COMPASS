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
import AdminMetricsPanel from '@/components/admin/AdminMetricsPanel.vue'
import { useConversationsStore } from '@/stores/conversations'
import type { AdminOverview } from '@/api/types'

let wrapper: VueWrapper | null = null

const overview: AdminOverview = {
  health: {
    raw: {},
    indexChunkCount: 130,
    indexNotesFingerprint: 'abcdef123456',
    retrieval: { mode: 'hybrid' },
    config: { chat_model: 'deepseek-chat' },
    concurrency: {
      max_concurrent_requests: 4,
      in_flight: 1,
      request_timeout_seconds: 120,
    },
  },
  diskNotesFingerprint: 'abcdef123456',
  indexDirty: false,
  metrics: {
    uptimeSeconds: 5400,
    requestsTotal: 42,
    errorsTotal: 3,
    inFlight: 1,
    peakInFlight: 5,
    byCode: { OK: 30, AUTH_REQUIRED: 12 },
    byHttpStatus: { 200: 36, 401: 6 },
    latencyCount: 36,
    latencyAvgMs: 8500.4,
    latencyMaxMs: 20000.1,
  },
  limits: {
    askRateLimit: 300,
    askRateWindowSeconds: 60,
    guestAskRateLimit: 20,
    guestAskRateWindowSeconds: 60,
    guestAccessEnabled: true,
  },
}

function mountMetrics() {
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
  wrapper = mount(AdminMetricsPanel, {
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
    })
  return { store, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
  rolesMocks.getAdminOverview.mockResolvedValue(overview)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('运行与治理 · 指标与运行（AdminMetricsPanel）', () => {
  it('展示真实运行时长/请求/错误/在途/峰值指标，延迟仅展示 avg 与 max 并注明不含 P95', async () => {
    const { wrapper: w } = mountMetrics()
    await flushPromises()
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(1)
    expect(w.findAll('.metric-card')).toHaveLength(4)
    expect(w.find('.metric-uptime').text()).toBe('1 小时 30 分')
    expect(w.find('.metric-requests').text()).toBe('42')
    expect(w.find('.metric-errors').text()).toBe('3')
    expect(w.find('.metric-inflight').text()).toBe('1')
    expect(w.find('.metric-peak').text()).toBe('5')
    expect(w.find('.metric-latency-avg').text()).toBe('8500 ms')
    expect(w.find('.metric-latency-max').text()).toBe('20000 ms')
    expect(w.find('.metric-footnote').text()).toBe(
      '进程内内存统计，服务重启归零；仅含均值与最大值，不含 P95',
    )
    const text = w.text()
    expect(text).toContain('延迟统计样本：36 次')
    // 只出现脚注里的“不含 P95”，不得出现任何虚构的 p95 数值/字段
    expect(text).not.toMatch(/p95\s*[:：=]\s*\d/i)
    expect(text).not.toMatch(/P95\s*[（(]?\s*\d/i)
    expect(w.find('[class*="p95"]').exists()).toBe(false)
    expect(w.find('[class*="P95"]').exists()).toBe(false)
  })

  it('展示状态码分布、业务码分布、并发与限流配置，并支持手动刷新', async () => {
    const { wrapper: w } = mountMetrics()
    await flushPromises()
    const text = w.text()
    expect(text).toContain('HTTP 200')
    expect(text).toContain('HTTP 401')
    expect(text).toContain('36 次')
    expect(text).toContain('6 次')
    expect(text).toContain('85.7%')
    expect(text).toContain('14.3%')
    expect(w.findAll('.dist-row')).toHaveLength(2)
    expect(text).toContain('OK')
    expect(text).toContain('AUTH_REQUIRED')
    expect(text).toContain('30')
    expect(text).toContain('12')
    expect(text).toContain('管理员问答限流')
    expect(text).toContain('每 60 秒 300 次')
    expect(text).toContain('访客问答限流')
    expect(text).toContain('每 60 秒 20 次')
    expect(text).toContain('访客入口')
    expect(text).toContain('已开放')
    expect(text).toContain('访客之间、访客与管理员之间互不挤占')
    expect(text).toContain('最大并发请求数')
    expect(text).toContain('请求超时（秒）')
    expect(text).toContain('120')
    expect(w.find('.refresh-time').exists()).toBe(true)

    await w.find('.metrics-refresh-btn').trigger('click')
    await flushPromises()
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(2)
  })

  it('加载失败展示可重试错误态', async () => {
    rolesMocks.getAdminOverview
      .mockRejectedValueOnce(
        new ApiError({ status: 500, code: 'INTERNAL_ERROR', message: '指标服务异常' }),
      )
      .mockResolvedValueOnce(overview)
    const { wrapper: w } = mountMetrics()
    await flushPromises()
    const errorState = w.find('.paper-state.is-error')
    expect(errorState.exists()).toBe(true)
    expect(errorState.text()).toContain('指标服务异常')
    await errorState.find('button').trigger('click')
    await flushPromises()
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(2)
    expect(w.findAll('.metric-card')).toHaveLength(4)
  })
})
