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
const streamMocks = vi.hoisted(() => ({
  askConversationStream: vi.fn(),
  askLegacyStream: vi.fn(),
}))

vi.mock('@/api/conversations', () => apiMocks)
vi.mock('@/api/sse', () => streamMocks)

import { ApiError } from '@/api/http'
import LoginView from '@/components/LoginView.vue'
import { useConversationsStore } from '@/stores/conversations'

let wrapper: VueWrapper | null = null

function mountLogin() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  store.authStatusLoaded = true
  store.authRequired = true
  store.authEnforced = true
  store.booting = false
  wrapper = mount(LoginView, {
    global: { plugins: [pinia] },
    attachTo: document.body,
  })
  return { store, wrapper }
}

async function fillCredentials(w: VueWrapper, account = 'admin', password = 'secret') {
  await w.find('#login-account').setValue(account)
  await w.find('#login-password').setValue(password)
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMocks.listConversations.mockResolvedValue([])
  apiMocks.createConversation.mockResolvedValue({
    id: 'c-new',
    title: '新对话',
    created_at: '2026-01-01T00:00:00.000Z',
    updated_at: '2026-01-01T00:00:00.000Z',
    message_count: 0,
  })
  apiMocks.getConversation.mockResolvedValue({
    id: 'c-new',
    title: '新对话',
    created_at: '',
    updated_at: '',
    messages: [],
  })
  apiMocks.checkHealth.mockResolvedValue({
    status: 'ok',
    live: true,
    ready: true,
    checkedAt: 1,
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
})

describe('全屏登录视图（LoginView）', () => {
  it('渲染暖纸书房品牌、SVG 图解、登录纸卡与底部安全说明，且无任何外站资源引用', () => {
    const { wrapper: w } = mountLogin()
    const text = w.text()
    expect(text).toContain('LLM Compass')
    expect(text).toContain('知识证据书房')
    expect(text).toContain('可信问答如何发生')
    expect(text).toContain('有据才答，无据则明说')
    expect(text).toContain('引用即书签，点开看出处')
    expect(text).toContain('管理员登录')
    expect(text).toContain('回到你的书房')
    expect(text).toContain('单管理员鉴权 · 会话可撤销 · 全局限流保护')
    expect(w.find('svg.diagram-svg').exists()).toBe(true)
    expect(w.find('svg.diagram-svg').attributes('aria-label')).toContain('可信问答流程')
    // 独立产品页：不是 DataPilot 的终端命令行黑框。
    expect(text).not.toContain('$ datapilot')
    expect(text).not.toContain('>_')

    const input = w.find('#login-password')
    expect(input.attributes('type')).toBe('password')
    const toggle = w.find('.visibility-toggle')
    expect(toggle.attributes('aria-pressed')).toBe('false')
    expect(toggle.attributes('aria-label')).toBe('显示密码')

    const html = w.html()
    expect(html).not.toMatch(/https?:\/\//)
    expect(w.findAll('img, link, script, iframe').length).toBe(0)
    expect(w.findAll('[src], [href]').length).toBe(0)
  })

  it('密码显示/隐藏眼睛按钮切换 type 与 aria 状态', async () => {
    const { wrapper: w } = mountLogin()
    const toggle = w.find('.visibility-toggle')
    await toggle.trigger('click')
    expect(w.find('#login-password').attributes('type')).toBe('text')
    expect(toggle.attributes('aria-pressed')).toBe('true')
    expect(toggle.attributes('aria-label')).toBe('隐藏密码')
    await toggle.trigger('click')
    expect(w.find('#login-password').attributes('type')).toBe('password')
    expect(toggle.attributes('aria-pressed')).toBe('false')
  })

  it('空表单提交只做内联校验，不发起 /login 请求', async () => {
    const { wrapper: w } = mountLogin()
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(apiMocks.login).not.toHaveBeenCalled()
    expect(w.find('.login-error').exists()).toBe(true)
    expect(w.text()).toContain('请完整填写登录信息')
    expect(w.text()).toContain('请输入管理员用户名')
  })

  it('401 错误：内联温和提示 + 轻 shake 动效类，不进入主界面', async () => {
    const { store, wrapper: w } = mountLogin()
    apiMocks.login.mockRejectedValueOnce(
      new ApiError({
        status: 401,
        code: 'AUTH_FAILED',
        message: '用户名或密码不正确',
        requestId: 'rid-401',
      }),
    )
    await fillCredentials(w, 'admin', 'wrong-password')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(apiMocks.login).toHaveBeenCalledWith('admin', 'wrong-password')
    const errorBox = w.find('.login-error')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.classes()).toContain('is-shake')
    expect(errorBox.attributes('role')).toBe('alert')
    expect(errorBox.text()).toContain('用户名或密码不正确')
    expect(errorBox.text()).toContain('请核对管理员用户名与密码后重试')
    expect(w.text()).toContain('回到你的书房')
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
    // 错误后仍可继续尝试
    expect(w.find('.login-submit').attributes('disabled')).toBeUndefined()
  })

  it('429 限流：展示真实 Retry-After 倒计时并禁用提交，倒计时结束后恢复', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'))
    const { wrapper: w } = mountLogin()
    apiMocks.login.mockRejectedValueOnce(
      new ApiError({
        status: 429,
        code: 'AUTH_RATE_LIMITED',
        message: '登录尝试过于频繁，请稍后再试',
        requestId: 'rid-429',
        retryAfterSeconds: 12,
      }),
    )
    await fillCredentials(w, 'admin', 'wrong')
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(w.find('.login-error').text()).toContain('登录尝试过于频繁')
    expect(w.find('.login-error').text()).toContain('请在 12 秒后重试（按服务端 Retry-After 计时）')
    const button = w.find('.login-submit')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toContain('请稍候 12 秒')

    // 倒计时期间再次提交不会重复请求
    await w.find('form').trigger('submit')
    expect(apiMocks.login).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(11_000)
    await nextTick()
    expect(button.text()).toContain('请稍候 1 秒')
    expect(button.attributes('disabled')).toBeDefined()

    await vi.advanceTimersByTimeAsync(1_000)
    await nextTick()
    expect(button.attributes('disabled')).toBeUndefined()
    expect(button.text()).toContain('进入书房')
    expect(w.find('.login-error').exists()).toBe(false)
  })

  it('Caps Lock 开启时显示提示（getModifierState），关闭或失焦后隐藏', async () => {
    const { wrapper: w } = mountLogin()
    const input = w.find('#login-password').element as HTMLInputElement
    const onEvent = new KeyboardEvent('keydown', { key: 'A', bubbles: true })
    Object.defineProperty(onEvent, 'getModifierState', { value: () => true })
    input.dispatchEvent(onEvent)
    await nextTick()
    expect(w.find('.caps-hint').exists()).toBe(true)
    expect(w.text()).toContain('Caps Lock 已开启')

    const offEvent = new KeyboardEvent('keyup', { key: 'A', bubbles: true })
    Object.defineProperty(offEvent, 'getModifierState', { value: () => false })
    input.dispatchEvent(offEvent)
    await nextTick()
    expect(w.find('.caps-hint').exists()).toBe(false)
  })

  it('AUTH_NOT_CONFIGURED / NETWORK_ERROR 显示可读中文说明与请求编号', async () => {
    const { wrapper: w } = mountLogin()
    apiMocks.login.mockRejectedValueOnce(
      new ApiError({
        status: 503,
        code: 'AUTH_NOT_CONFIGURED',
        message: '管理员认证尚未配置',
        requestId: 'rid-cfg',
      }),
    )
    await fillCredentials(w, 'admin', 'secret')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.login-error').text()).toContain('服务端尚未配置管理员凭据')
    expect(w.find('.login-error').text()).toContain('ADMIN_PASSWORD_HASH')
    expect(w.find('.login-error').text()).toContain('rid-cfg')

    apiMocks.login.mockRejectedValueOnce(
      new ApiError({ status: 0, code: 'NETWORK_ERROR', message: '网络异常' }),
    )
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.login-error').text()).toContain('无法连接后端服务')
  })

  it('登录成功：调用 store.login（trim 用户名）、清空密码并进入已认证状态', async () => {
    const { store, wrapper: w } = mountLogin()
    apiMocks.login.mockResolvedValueOnce({ username: 'admin', requestId: 'rid-ok' })
    apiMocks.listConversations.mockResolvedValueOnce([])
    apiMocks.createConversation.mockResolvedValueOnce({
      id: 'c-after',
      title: '新对话',
      created_at: '',
      updated_at: '',
      message_count: 0,
    })
    await fillCredentials(w, '  admin  ', 'correct-horse')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(apiMocks.login).toHaveBeenCalledWith('admin', 'correct-horse')
    expect(store.authenticated).toBe(true)
    expect(store.username).toBe('admin')
    expect(store.authRequired).toBe(false)
    expect(store.activeId).toBe('c-after')
    expect((w.find('#login-password').element as HTMLInputElement).value).toBe('')
  })

  it('会话失效/待恢复草稿提示：展示在登录纸卡顶部', () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    store.authStatusLoaded = true
    store.authRequired = true
    store.authenticated = false
    store.pendingAuthQuestion = '那它还有什么常用参数或特点吗？'
    wrapper = mount(LoginView, { global: { plugins: [pinia] }, attachTo: document.body })
    expect(wrapper.text()).toContain('登录成功后将自动恢复刚才的提问并继续')
    expect(wrapper.text()).toContain('那它还有什么常用参数或特点吗？')
    wrapper.unmount()
    store.pendingAuthQuestion = null
    store.authMessage = '需要登录后访问'
    wrapper = mount(LoginView, { global: { plugins: [pinia] }, attachTo: document.body })
    expect(wrapper.text()).toContain('登录状态已失效，请重新登录后继续')
  })
})
