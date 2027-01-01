// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const antMocks = vi.hoisted(() => ({ info: vi.fn() }))

vi.mock('ant-design-vue', async () => {
  const { defineComponent } = await import('vue')
  const ConfigProvider = defineComponent({
    name: 'ConfigProvider',
    props: ['locale', 'theme'],
    setup(_, { slots }) {
      return () => slots.default?.()
    },
  })
  return { ConfigProvider, message: { info: antMocks.info } }
})
vi.mock('ant-design-vue/es/locale/zh_CN', () => ({ default: {} }))
vi.mock('ant-design-x-vue', async () => {
  const { defineComponent } = await import('vue')
  const XProvider = defineComponent({
    name: 'XProvider',
    props: ['locale', 'theme'],
    setup(_, { slots }) {
      return () => slots.default?.()
    },
  })
  return { XProvider, zh_CN: {} }
})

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

vi.mock('@/components/ChatPanel.vue', async () => {
  const { h } = await import('vue')
  return {
    default: {
      name: 'ChatPanel',
      render: () => h('div', { class: 'stub-chat' }),
    },
  }
})
vi.mock('@/components/LibraryPanel.vue', async () => {
  const { h } = await import('vue')
  return {
    default: {
      name: 'LibraryPanel',
      render: () => h('div', { class: 'stub-library' }),
    },
  }
})
vi.mock('@/components/AdminConsolePanel.vue', async () => {
  const { h } = await import('vue')
  return {
    default: {
      name: 'AdminConsolePanel',
      render: () => h('div', { class: 'stub-admin' }),
    },
  }
})
vi.mock('@/components/ConversationSidebar.vue', async () => {
  const { h } = await import('vue')
  return {
    default: {
      name: 'ConversationSidebar',
      render: () => h('aside', { class: 'stub-sidebar' }),
    },
  }
})
vi.mock('@/components/AppHeader.vue', async () => {
  const { h } = await import('vue')
  return {
    default: {
      name: 'AppHeader',
      render: () => h('header', { class: 'stub-header' }),
    },
  }
})
vi.mock('@/components/LoginView.vue', async () => {
  const { h } = await import('vue')
  return {
    default: {
      name: 'LoginView',
      render: () => h('div', { class: 'stub-login' }),
    },
  }
})

import App from '@/App.vue'
import { useConversationsStore } from '@/stores/conversations'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  vi.clearAllMocks()
  history.replaceState(null, '', '#/chat')
  apiMocks.checkHealth.mockResolvedValue({
    status: 'ok',
    live: true,
    ready: true,
    checkedAt: 1,
  })
  antMocks.info.mockClear()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  history.replaceState(null, '', '#/chat')
  document.body.innerHTML = ''
})

describe('角色路由守卫（App.vue）', () => {
  it('guest 访问 #/admin 被重定向回 #/chat，并给温和提示、不渲染管理端面板', async () => {
    history.replaceState(null, '', '#/admin')
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    store.authStatusLoaded = true
    store.booting = false
    store.authEnforced = true
    store.authRequired = false
    store.authenticated = true
    store.username = 'guest'
    store.role = 'guest'
    store.subjectId = 'guest-3fa9c21b'
    wrapper = mount(App, { global: { plugins: [pinia] }, attachTo: document.body })
    await flushPromises()

    expect(window.location.hash).toBe('#/chat')
    expect(antMocks.info).toHaveBeenCalledWith('运行与治理仅管理员可见')
    expect(wrapper.find('.stub-chat').exists()).toBe(true)
    expect(wrapper.find('.stub-admin').exists()).toBe(false)
  })

  it('admin 访问 #/admin 正常渲染管理端面板，不弹提示', async () => {
    history.replaceState(null, '', '#/admin')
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
    wrapper = mount(App, { global: { plugins: [pinia] }, attachTo: document.body })
    await flushPromises()

    expect(window.location.hash).toBe('#/admin')
    expect(antMocks.info).not.toHaveBeenCalled()
    expect(wrapper.find('.stub-admin').exists()).toBe(true)
    expect(wrapper.find('.stub-chat').exists()).toBe(false)
  })

  it('未知 hash 规范化为 #/chat；知识资料库路由渲染 LibraryPanel', async () => {
    history.replaceState(null, '', '#/unknown-route')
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
    wrapper = mount(App, { global: { plugins: [pinia] }, attachTo: document.body })
    await flushPromises()
    expect(window.location.hash).toBe('#/chat')
    expect(wrapper.find('.stub-chat').exists()).toBe(true)

    window.location.hash = '#/library'
    window.dispatchEvent(new Event('hashchange'))
    await flushPromises()
    expect(wrapper.find('.stub-library').exists()).toBe(true)
    expect(wrapper.find('.stub-chat').exists()).toBe(false)
  })

  it('未登录时保留 #/admin hash；访客登录成功后被守卫弹回 #/chat', async () => {
    history.replaceState(null, '', '#/admin')
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    store.authStatusLoaded = true
    store.booting = false
    store.authEnforced = true
    store.authRequired = true
    store.authenticated = false
    wrapper = mount(App, { global: { plugins: [pinia] }, attachTo: document.body })
    await flushPromises()
    expect(window.location.hash).toBe('#/admin')
    expect(wrapper.find('.stub-login').exists()).toBe(true)
    expect(antMocks.info).not.toHaveBeenCalled()

    // 模拟 store.loginAsGuest 成功后的状态变化
    store.authenticated = true
    store.authRequired = false
    store.username = 'guest'
    store.role = 'guest'
    store.subjectId = 'guest-3fa9c21b'
    await flushPromises()
    expect(window.location.hash).toBe('#/chat')
    expect(antMocks.info).toHaveBeenCalledWith('运行与治理仅管理员可见')
    expect(wrapper.find('.stub-chat').exists()).toBe(true)
  })
})
