// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'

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
import LoginView from '@/components/LoginView.vue'
import { useConversationsStore } from '@/stores/conversations'

let wrapper: VueWrapper | null = null

function mountLogin(options: { guestAccessEnabled?: boolean; hash?: string } = {}) {
  history.replaceState(null, '', options.hash ?? '#/chat')
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  store.authStatusLoaded = true
  store.authRequired = true
  store.authEnforced = true
  store.booting = false
  store.guestAccessEnabled = options.guestAccessEnabled ?? true
  wrapper = mount(LoginView, {
    global: { plugins: [pinia] },
    attachTo: document.body,
  })
  return { store, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
  history.replaceState(null, '', '#/chat')
  apiMocks.listConversations.mockResolvedValue([])
  apiMocks.createConversation.mockResolvedValue({
    id: 'c-guest',
    title: '新对话',
    created_at: '2026-01-01T00:00:00.000Z',
    updated_at: '2026-01-01T00:00:00.000Z',
    message_count: 0,
  })
  apiMocks.getConversation.mockResolvedValue({
    id: 'c-guest',
    title: '新对话',
    created_at: '',
    updated_at: '',
    messages: [],
  })
  apiMocks.checkHealth.mockResolvedValue({ status: 'ok', live: true, ready: true, checkedAt: 1 })
  apiMocks.logout.mockResolvedValue(undefined)
  apiMocks.getAuthStatus.mockResolvedValue({
    authRequired: true,
    authenticated: false,
    username: null,
    role: null,
    subjectId: null,
    guestAccessEnabled: true,
  })
  rolesMocks.loginAsGuest.mockResolvedValue({
    username: 'guest',
    role: 'guest',
    subjectId: 'guest-3fa9c21b',
  })
  rolesMocks.getMyFeedback.mockResolvedValue([])
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
  history.replaceState(null, '', '#/chat')
  document.body.innerHTML = ''
})

describe('登录页“以访客身份体验”入口', () => {
  it('guest_access_enabled=false 时完全不显示访客入口', () => {
    const { wrapper: w } = mountLogin({ guestAccessEnabled: false })
    expect(w.text()).not.toContain('以访客身份体验')
    expect(w.find('.guest-entry-card').exists()).toBe(false)
    expect(w.find('.login-divider').exists()).toBe(false)
  })

  it('guest_access_enabled=true 时显示访客入口；点击调用 /auth/guest 并进入访客 shell 状态', async () => {
    const { store, wrapper: w } = mountLogin({ hash: '#/library' })
    expect(w.text()).toContain('以访客身份体验')
    expect(w.text()).toContain('免密进入独立空间 · 会话与配额互相隔离')
    const button = w.find('.guest-entry-card')
    expect(button.exists()).toBe(true)
    await button.trigger('click')
    await flushPromises()
    expect(rolesMocks.loginAsGuest).toHaveBeenCalledTimes(1)
    expect(apiMocks.listConversations).toHaveBeenCalledTimes(1)
    expect(store.authenticated).toBe(true)
    expect(store.role).toBe('guest')
    expect(store.subjectId).toBe('guest-3fa9c21b')
    expect(store.username).toBe('guest')
    expect(store.authRequired).toBe(false)
    expect(store.authStatusLoaded).toBe(true)
    expect(store.authMessage).toBeNull()
    expect(store.activeId).toBe('c-guest')
    expect(window.location.hash).toBe('#/chat')
  })

  it('403 FORBIDDEN：登录卡内联温和提示“访客体验暂未开放…”', async () => {
    rolesMocks.loginAsGuest.mockRejectedValueOnce(
      new ApiError({
        status: 403,
        code: 'FORBIDDEN',
        message: '访客体验未开放',
        requestId: 'rid-403',
      }),
    )
    const { store, wrapper: w } = mountLogin()
    await w.find('.guest-entry-card').trigger('click')
    await flushPromises()
    const error = w.find('.guest-entry-error')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain(
      '访客体验暂未开放，请使用管理员账号登录或联系管理员',
    )
    expect(error.attributes('role')).toBe('alert')
    expect(store.authenticated).toBe(false)
    expect(store.role).toBeNull()
    expect(w.find('.guest-entry-card').attributes('disabled')).toBeUndefined()
  })

  it('429 限流：展示 Retry-After 倒计时并禁用访客按钮，倒计时结束后恢复', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'))
    rolesMocks.loginAsGuest.mockRejectedValueOnce(
      new ApiError({
        status: 429,
        code: 'AUTH_RATE_LIMITED',
        message: '进入过于频繁',
        requestId: 'rid-guest-429',
        retryAfterSeconds: 7,
      }),
    )
    const { wrapper: w } = mountLogin()
    await w.find('.guest-entry-card').trigger('click')
    await flushPromises()

    const error = w.find('.guest-entry-error')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('当前进入体验较频繁，请 7 秒后再试')
    const button = w.find('.guest-entry-card')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toContain('请稍候 7 秒')

    // 倒计时期间重复点击不会再触发 /auth/guest
    await button.trigger('click')
    expect(rolesMocks.loginAsGuest).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(7000)
    await nextTick()
    expect(w.find('.guest-entry-error').exists()).toBe(false)
    expect(w.find('.guest-entry-card').attributes('disabled')).toBeUndefined()
    expect(w.find('.guest-entry-card').text()).toContain('访客进入')
  })

  it('loading 期间禁用按钮，避免重复发起访客进入请求', async () => {
    let resolveGuest!: (value: {
      username: string
      role: 'guest'
      subjectId: string
    }) => void
    rolesMocks.loginAsGuest.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveGuest = resolve
        }),
    )
    const { wrapper: w } = mountLogin()
    await w.find('.guest-entry-card').trigger('click')
    await w.find('.guest-entry-card').trigger('click')
    expect(rolesMocks.loginAsGuest).toHaveBeenCalledTimes(1)
    expect(w.find('.guest-entry-card').attributes('disabled')).toBeDefined()
    resolveGuest({
      username: 'guest',
      role: 'guest',
      subjectId: 'guest-3fa9c21b',
    })
    await flushPromises()
    expect(w.find('.guest-entry-card').attributes('disabled')).toBeUndefined()
  })
})

describe('角色状态与退出清理（store）', () => {
  it('bootstrap 读取 role / subject_id / guest_access_enabled 并进入访客工作区', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    apiMocks.getAuthStatus.mockResolvedValueOnce({
      authRequired: true,
      authenticated: true,
      username: 'guest',
      role: 'guest',
      subjectId: 'guest-3fa9c21b',
      guestAccessEnabled: true,
    })
    const store = useConversationsStore()
    await store.bootstrap()
    expect(store.guestAccessEnabled).toBe(true)
    expect(store.role).toBe('guest')
    expect(store.subjectId).toBe('guest-3fa9c21b')
    expect(store.authenticated).toBe(true)
    expect(store.authRequired).toBe(false)
    expect(apiMocks.listConversations).toHaveBeenCalled()
  })

  it('logout 清空 role / subjectId / feedbackMap 并回到需登录状态', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    store.authStatusLoaded = true
    store.authenticated = true
    store.authRequired = false
    store.authEnforced = true
    store.username = 'guest'
    store.role = 'guest'
    store.subjectId = 'guest-3fa9c21b'
    store.guestAccessEnabled = true
    store.feedbackMap = {
      'msg-1': { messageId: 'msg-1', rating: 'up', reason: null, comment: null },
    }
    await store.logout()
    expect(apiMocks.logout).toHaveBeenCalledTimes(1)
    expect(store.authenticated).toBe(false)
    expect(store.authRequired).toBe(true)
    expect(store.username).toBeNull()
    expect(store.role).toBeNull()
    expect(store.subjectId).toBeNull()
    expect(store.feedbackMap).toEqual({})
    // 访客入口公开配置在退出后保留，登录页仍可显示访客入口
    expect(store.guestAccessEnabled).toBe(true)
  })
})
