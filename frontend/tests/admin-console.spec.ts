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

import AdminConsolePanel from '@/components/AdminConsolePanel.vue'
import { useConversationsStore } from '@/stores/conversations'
import type { AdminOverview } from '@/api/types'

let wrapper: VueWrapper | null = null

const overview: AdminOverview = {
  health: {
    raw: {},
    indexChunkCount: 5,
    indexNotesFingerprint: 'abcdef123456',
    retrieval: {},
    config: { chat_model: 'mock-model' },
    concurrency: { max_concurrent_requests: 2 },
  },
  diskNotesFingerprint: 'abcdef123456',
  indexDirty: false,
  metrics: {
    uptimeSeconds: 65,
    requestsTotal: 1,
    errorsTotal: 0,
    inFlight: 0,
    peakInFlight: 1,
    byCode: { OK: 1 },
    byHttpStatus: { 200: 1 },
    latencyCount: 1,
    latencyAvgMs: 12,
    latencyMaxMs: 12,
  },
  limits: {
    askRateLimit: 300,
    askRateWindowSeconds: 60,
    guestAskRateLimit: 20,
    guestAskRateWindowSeconds: 60,
    guestAccessEnabled: true,
  },
}

function mountConsole(role: 'admin' | 'guest' = 'admin') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  store.authStatusLoaded = true
  store.booting = false
  store.authEnforced = true
  store.authRequired = false
  store.authenticated = true
  store.username = role === 'guest' ? 'guest' : 'admin'
  store.role = role
  store.subjectId = role === 'guest' ? 'guest-x' : 'admin'
  wrapper = mount(AdminConsolePanel, {
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { store, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
  history.replaceState(null, '', '#/admin')
  rolesMocks.getAdminOverview.mockResolvedValue(overview)
  rolesMocks.listAdminSessions.mockResolvedValue([])
  rolesMocks.listAdminFeedback.mockResolvedValue({ total: 0, items: [] })
  rolesMocks.listAdminAudit.mockResolvedValue([])
  apiMocks.checkHealth.mockResolvedValue({ status: 'ok', live: true, ready: true, checkedAt: 1 })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  history.replaceState(null, '', '#/chat')
  document.body.innerHTML = ''
})

describe('运行与治理外壳（AdminConsolePanel）', () => {
  it('三个精致 Tab 在同一页面切换，hash 保持 #/admin，切到对应 Tab 时才拉取该 Tab 数据', async () => {
    const { wrapper: w } = mountConsole('admin')
    await flushPromises()
    const title = w.find('.page-title')
    expect(title.text()).toBe('运行与治理')
    expect(w.text()).toContain('知识库索引、服务运行与访问安全的集中观测台')
    const tabs = w.findAll('.admin-tab')
    expect(tabs).toHaveLength(3)
    expect(tabs.map((tab) => tab.find('strong').text())).toEqual([
      '知识库与索引',
      '指标与运行',
      '用户与安全',
    ])
    expect(w.find('.knowledge-panel').exists()).toBe(true)
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(1)
    expect(rolesMocks.listAdminSessions).not.toHaveBeenCalled()
    expect(window.location.hash).toBe('#/admin')

    await w.find('.admin-tab[data-tab="metrics"]').trigger('click')
    await flushPromises()
    expect(window.location.hash).toBe('#/admin')
    expect(w.find('.admin-tab.is-active').attributes('data-tab')).toBe('metrics')
    expect(w.find('.metrics-panel').exists()).toBe(true)
    expect(w.find('.knowledge-panel').exists()).toBe(false)
    expect(rolesMocks.getAdminOverview).toHaveBeenCalledTimes(2)
    expect(rolesMocks.listAdminSessions).not.toHaveBeenCalled()

    await w.find('.admin-tab[data-tab="security"]').trigger('click')
    await flushPromises()
    expect(window.location.hash).toBe('#/admin')
    expect(w.find('.admin-tab.is-active').attributes('data-tab')).toBe('security')
    expect(w.find('.security-panel').exists()).toBe(true)
    expect(rolesMocks.listAdminSessions).toHaveBeenCalledTimes(1)
    expect(rolesMocks.listAdminFeedback).toHaveBeenCalledTimes(1)
    expect(rolesMocks.listAdminAudit).toHaveBeenCalledTimes(1)
  })

  it('非管理员防御性提示：不渲染 Tab 与管理内容', async () => {
    const { wrapper: w } = mountConsole('guest')
    await flushPromises()
    expect(w.text()).toContain('运行与治理仅管理员可见')
    expect(w.findAll('.admin-tab')).toHaveLength(0)
    expect(w.find('.knowledge-panel').exists()).toBe(false)
    expect(rolesMocks.getAdminOverview).not.toHaveBeenCalled()
  })
})
