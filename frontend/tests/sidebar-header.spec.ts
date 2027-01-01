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

import AppHeader from '@/components/AppHeader.vue'
import ConversationSidebar from '@/components/ConversationSidebar.vue'
import { useConversationsStore } from '@/stores/conversations'

let wrapper: VueWrapper | null = null

function adminStore(pinia: ReturnType<typeof createPinia>) {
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
  return store
}

function guestStore(pinia: ReturnType<typeof createPinia>) {
  setActivePinia(pinia)
  const store = useConversationsStore()
  store.authStatusLoaded = true
  store.booting = false
  store.authEnforced = true
  store.authRequired = false
  store.authenticated = true
  store.username = 'guest'
  store.role = 'guest'
  store.subjectId = 'guest-9abc1234'
  return store
}

function mountSidebar(pinia: ReturnType<typeof createPinia>, collapsed = false) {
  wrapper = mount(ConversationSidebar, {
    props: { open: false, collapsed },
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  history.replaceState(null, '', '#/chat')
  apiMocks.checkHealth.mockResolvedValue({ status: 'ok', live: true, ready: true, checkedAt: 1 })
  apiMocks.logout.mockResolvedValue(undefined)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  history.replaceState(null, '', '#/chat')
  document.body.innerHTML = ''
})

describe('侧栏书房导航（ConversationSidebar）', () => {
  it('admin 渲染三个导航项（书房问答 / 知识资料库 / 运行与治理）', () => {
    const pinia = createPinia()
    adminStore(pinia)
    const w = mountSidebar(pinia)
    const items = w.findAll('.study-nav-item')
    expect(items.map((item) => item.text().replace(/\s+/g, ' ').trim())).toEqual([
      '书房问答',
      '知识资料库',
      '运行与治理ADMIN',
    ])
    expect(w.findAll('.study-nav-item.is-active')).toHaveLength(1)
    expect(w.find('.study-nav-item.is-active').text()).toContain('书房问答')
  })

  it('guest 只渲染两项，完全不渲染“运行与治理”', () => {
    const pinia = createPinia()
    guestStore(pinia)
    const w = mountSidebar(pinia)
    const text = w.text()
    expect(w.findAll('.study-nav-item')).toHaveLength(2)
    expect(text).toContain('书房问答')
    expect(text).toContain('知识资料库')
    expect(text).not.toContain('运行与治理')
  })

  it('本机免登录模式（!authEnforced）可见运行与治理', () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    store.authStatusLoaded = true
    store.booting = false
    store.authEnforced = false
    store.authRequired = false
    store.authenticated = false
    const w = mountSidebar(pinia)
    expect(w.findAll('.study-nav-item')).toHaveLength(3)
    expect(w.text()).toContain('运行与治理')
  })

  it('点击“知识资料库”切换 hash 与主区路由，并关闭移动端抽屉、显示身份纸卡', async () => {
    const pinia = createPinia()
    guestStore(pinia)
    const w = mountSidebar(pinia)
    expect(w.find('.study-nav-item.is-rail').exists()).toBe(false)
    expect(w.find('.sidebar-list').exists()).toBe(true)
    const libraryBtn = w
      .findAll('.study-nav-item')
      .find((item) => item.text().includes('知识资料库'))!
    await libraryBtn.trigger('click')
    expect(window.location.hash).toBe('#/library')
    expect(w.emitted('close')).toHaveLength(1)
    expect(w.find('.sidebar-list').exists()).toBe(false)
    const card = w.find('.sidebar-identity-card')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('访客')
    expect(card.text()).toContain('guest-9abc1234')
    expect(card.text()).toContain('配额按独立身份隔离')
    expect(card.text()).toContain('LIBRARY CARD')
  })

  it('折叠态仅显示图标导航轨（aria-label 保留）', () => {
    const pinia = createPinia()
    adminStore(pinia)
    const w = mountSidebar(pinia, true)
    const railItems = w.findAll('.study-nav-item.is-rail')
    expect(railItems).toHaveLength(3)
    expect(railItems.map((item) => item.attributes('aria-label'))).toEqual([
      '书房问答',
      '知识资料库',
      '运行与治理',
    ])
    expect(w.find('.study-nav-label').exists()).toBe(false)
  })
})

describe('顶栏角色徽章（AppHeader）', () => {
  it('guest 显示“访客”而非硬编码“管理员”，头像为“客”且 title 说明隔离', () => {
    const pinia = createPinia()
    guestStore(pinia)
    wrapper = mount(AppHeader, {
      global: { plugins: [pinia], stubs: { teleport: true } },
      attachTo: document.body,
    })
    const badge = wrapper.find('.user-badge')
    expect(badge.exists()).toBe(true)
    expect(badge.classes()).toContain('is-guest')
    expect(badge.find('.user-role').text()).toBe('访客')
    expect(badge.find('.user-avatar').text()).toBe('客')
    expect(badge.find('.user-name').text()).toBe('guest')
    expect(badge.attributes('title')).toContain('访客身份（会话独立隔离）')
    expect(badge.text()).not.toContain('管理员')
  })

  it('admin 显示“管理员”与治理权限 title', () => {
    const pinia = createPinia()
    adminStore(pinia)
    wrapper = mount(AppHeader, {
      global: { plugins: [pinia], stubs: { teleport: true } },
      attachTo: document.body,
    })
    const badge = wrapper.find('.user-badge')
    expect(badge.classes()).toContain('is-admin')
    expect(badge.find('.user-role').text()).toBe('管理员')
    expect(badge.find('.user-avatar').text()).toBe('A')
    expect(badge.attributes('title')).toContain('管理员（拥有运行与治理权限）')
  })

  it('本机免登录模式保持“本机模式”分支', () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    store.authStatusLoaded = true
    store.booting = false
    store.authEnforced = false
    store.authRequired = false
    store.authenticated = false
    wrapper = mount(AppHeader, {
      global: { plugins: [pinia], stubs: { teleport: true } },
      attachTo: document.body,
    })
    expect(wrapper.find('.user-badge.is-local').exists()).toBe(true)
    expect(wrapper.find('.user-badge.is-local').text()).toContain('本机模式')
    expect(wrapper.find('.user-role').exists()).toBe(false)
  })

  it('访客点击退出登录调用 store.logout 并回到未认证状态', async () => {
    const pinia = createPinia()
    const store = guestStore(pinia)
    wrapper = mount(AppHeader, {
      global: { plugins: [pinia], stubs: { teleport: true } },
      attachTo: document.body,
    })
    await wrapper.find('.logout-btn').trigger('click')
    await flushPromises()
    expect(apiMocks.logout).toHaveBeenCalledTimes(1)
    expect(store.authenticated).toBe(false)
    expect(store.role).toBeNull()
    expect(store.subjectId).toBeNull()
  })
})
