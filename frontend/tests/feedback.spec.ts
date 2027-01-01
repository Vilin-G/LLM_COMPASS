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
import MessageItem from '@/components/MessageItem.vue'
import { useConversationsStore } from '@/stores/conversations'
import type { UiMessage } from '@/types/ui'

let wrapper: VueWrapper | null = null

function baseMessage(overrides: Partial<UiMessage> = {}): UiMessage {
  return {
    id: 'assistant-local-1',
    serverId: 'msg-123',
    role: 'assistant',
    content: '回答正文',
    createdAt: '2026-01-01T00:00:00.000Z',
    status: 'done',
    outcome: 'answered',
    code: 'OK',
    route: 'notes',
    citations: [],
    stages: [],
    ...overrides,
  }
}

function mountMessage(overrides: Partial<UiMessage> = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useConversationsStore()
  wrapper = mount(MessageItem, {
    props: {
      message: baseMessage(overrides),
      sending: false,
      rateLimitRemaining: 0,
    },
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { store, wrapper, message: baseMessage(overrides) }
}

beforeEach(() => {
  vi.clearAllMocks()
  rolesMocks.getMyFeedback.mockResolvedValue([])
  rolesMocks.submitFeedback.mockImplementation(
    async (input: {
      message_id: string
      rating: 'up' | 'down'
      reason?: string
      comment?: string | null
    }) => ({
      messageId: input.message_id,
      rating: input.rating,
      reason: input.rating === 'down' ? (input.reason ?? 'other') : null,
      comment: input.comment ?? null,
    }),
  )
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('MessageFeedback：👍/👎 反馈闭环', () => {
  it('点 👍 发送真实 serverId 与 rating=up，成功后高亮并回显；再点 👎 可修改为 wrong_refusal + 备注', async () => {
    const { store, wrapper: w } = mountMessage()
    expect(w.find('.feedback-widget').exists()).toBe(true)
    expect(w.find('.feedback-widget').attributes('data-message-id')).toBe('msg-123')

    await w.find('.feedback-btn-up').trigger('click')
    await flushPromises()
    expect(rolesMocks.submitFeedback).toHaveBeenCalledTimes(1)
    const upArg = rolesMocks.submitFeedback.mock.calls[0]![0]
    expect(upArg.message_id).toBe('msg-123')
    expect(upArg.rating).toBe('up')
    expect(upArg.reason).toBeUndefined()
    expect(store.feedbackMap['msg-123']).toMatchObject({
      messageId: 'msg-123',
      rating: 'up',
    })
    expect(w.find('.feedback-btn-up').classes()).toContain('is-active')
    expect(w.find('.feedback-state').text()).toBe('已反馈：有帮助')

    // 再点 👎 修改反馈
    await w.find('.feedback-btn-down').trigger('click')
    const panel = w.find('.feedback-panel')
    expect(panel.exists()).toBe(true)
    const reasonBtn = panel.find('[data-reason="wrong_refusal"]')
    expect(reasonBtn.attributes('aria-checked')).toBe('false')
    await reasonBtn.trigger('click')
    expect(reasonBtn.attributes('aria-checked')).toBe('true')
    expect(reasonBtn.classes()).toContain('is-selected')

    const textarea = panel.find('textarea.feedback-comment')
    expect(textarea.attributes('maxlength')).toBe('500')
    await textarea.setValue('答案就在笔记里')
    expect(panel.find('.feedback-count').text()).toBe('7/500')
    await panel.find('.feedback-submit').trigger('click')
    await flushPromises()

    expect(rolesMocks.submitFeedback).toHaveBeenCalledTimes(2)
    const downArg = rolesMocks.submitFeedback.mock.calls[1]![0]
    expect(downArg.message_id).toBe('msg-123')
    expect(downArg.rating).toBe('down')
    expect(downArg.reason).toBe('wrong_refusal')
    expect(downArg.comment).toBe('答案就在笔记里')
    expect(store.feedbackMap['msg-123']).toEqual({
      messageId: 'msg-123',
      rating: 'down',
      reason: 'wrong_refusal',
      comment: '答案就在笔记里',
    })
    expect(w.find('.feedback-panel').exists()).toBe(false)
    expect(w.find('.feedback-btn-up').classes()).not.toContain('is-active')
    expect(w.find('.feedback-btn-down').classes()).toContain('is-active')
    expect(w.find('.feedback-state').text()).toBe('已反馈：需改进 · 不该拒答')
  })

  it('点 👎 展开原因与字数统计；取消不提交请求', async () => {
    const { wrapper: w } = mountMessage()
    await w.find('.feedback-btn-down').trigger('click')
    const panel = w.find('.feedback-panel')
    expect(panel.exists()).toBe(true)
    const reasons = panel.findAll('.feedback-reason')
    expect(reasons.map((item) => item.text())).toEqual([
      '答非所问',
      '不该拒答',
      '引用不准确',
      '回答不完整',
      '其他',
    ])
    expect(panel.find('[data-reason="other"]').attributes('aria-checked')).toBe('true')
    await panel.find('textarea.feedback-comment').setValue('补充说明')
    expect(panel.find('.feedback-count').text()).toBe('4/500')
    await panel.find('.feedback-cancel').trigger('click')
    expect(w.find('.feedback-panel').exists()).toBe(false)
    expect(rolesMocks.submitFeedback).not.toHaveBeenCalled()

    // 不选原因直接提交：默认 other 仍按契约提交
    await w.find('.feedback-btn-down').trigger('click')
    await w.find('.feedback-panel .feedback-submit').trigger('click')
    await flushPromises()
    expect(rolesMocks.submitFeedback).toHaveBeenCalledTimes(1)
    const arg = rolesMocks.submitFeedback.mock.calls[0]![0]
    expect(arg).toMatchObject({ message_id: 'msg-123', rating: 'down', reason: 'other' })
  })

  it('无真实 serverId 时不渲染反馈组件、不发送请求；兼容模式明确提示不落库', () => {
    const { wrapper: w } = mountMessage({ serverId: null })
    expect(w.find('.feedback-widget').exists()).toBe(false)
    expect(w.find('.reading-feedback-row').exists()).toBe(false)
    expect(rolesMocks.submitFeedback).not.toHaveBeenCalled()
    w.unmount()
    wrapper = null

    const legacy = mountMessage({ legacy: true, serverId: 'legacy-local' })
    expect(legacy.wrapper.find('.feedback-widget').exists()).toBe(false)
    expect(legacy.wrapper.find('.feedback-unavailable').text()).toBe(
      '兼容模式不落库，暂不支持反馈',
    )
    expect(rolesMocks.submitFeedback).not.toHaveBeenCalled()
  })

  it('404 FEEDBACK_TARGET_NOT_FOUND：友好提示且不把问答消息标成失败', async () => {
    rolesMocks.submitFeedback.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: 'FEEDBACK_TARGET_NOT_FOUND',
        message: '反馈目标不存在',
        requestId: 'rid-404',
      }),
    )
    const { wrapper: w } = mountMessage()
    await w.find('.feedback-btn-up').trigger('click')
    await flushPromises()
    expect(w.find('.feedback-error').text()).toBe(
      '该回答尚未持久化或已被删除，无法提交反馈',
    )
    expect(w.find('.error-card').exists()).toBe(false)
    expect(w.find('.feedback-btn-up').exists()).toBe(true)
    expect(w.find('.feedback-btn-up').classes()).not.toContain('is-active')
  })

  it('429 与网络错误温和提示可重试，不触发全局限流倒计时、不标红消息卡', async () => {
    rolesMocks.submitFeedback.mockRejectedValueOnce(
      new ApiError({
        status: 429,
        code: 'REQUEST_RATE_LIMITED',
        message: '请求过于频繁',
        retryAfterSeconds: 5,
      }),
    )
    const { store, wrapper: w } = mountMessage()
    await w.find('.feedback-btn-up').trigger('click')
    await flushPromises()
    expect(w.find('.feedback-error').text()).toBe('反馈提交较频繁，请稍后重试')
    expect(store.rateLimit).toBeNull()
    expect(w.find('.error-card').exists()).toBe(false)

    rolesMocks.submitFeedback.mockRejectedValueOnce(
      new ApiError({ status: 0, code: 'NETWORK_ERROR', message: '网络异常' }),
    )
    await w.find('.feedback-btn-up').trigger('click')
    await flushPromises()
    expect(w.find('.feedback-error').text()).toBe(
      '网络异常，反馈未提交成功，请稍后重试',
    )
    expect(store.rateLimit).toBeNull()
    expect(w.find('.error-card').exists()).toBe(false)
  })

  it('401：复用会话失效处理回到登录态，不把消息卡改成失败', async () => {
    rolesMocks.submitFeedback.mockRejectedValueOnce(
      new ApiError({
        status: 401,
        code: 'AUTH_REQUIRED',
        message: '需要登录后访问',
      }),
    )
    const { store, wrapper: w } = mountMessage()
    await w.find('.feedback-btn-up').trigger('click')
    await flushPromises()
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.role).toBeNull()
    expect(store.authMessage).toBe('需要登录后访问')
    expect(w.find('.feedback-error').text()).toContain('登录状态已失效')
    expect(w.find('.error-card').exists()).toBe(false)
  })

  it('历史回显：loadMyFeedback 只拉取一次并缓存到 feedbackMap，打开 👎 时预填原因与备注', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useConversationsStore()
    rolesMocks.getMyFeedback.mockResolvedValueOnce([
      {
        messageId: 'msg-123',
        rating: 'down',
        reason: 'wrong_citation',
        comment: '引用段落和问题不对应',
      },
    ])
    expect(await store.loadMyFeedback()).toBe(true)
    expect(await store.loadMyFeedback()).toBe(true)
    expect(rolesMocks.getMyFeedback).toHaveBeenCalledTimes(1)
    expect(store.feedbackMap['msg-123']).toEqual({
      messageId: 'msg-123',
      rating: 'down',
      reason: 'wrong_citation',
      comment: '引用段落和问题不对应',
    })

    wrapper = mount(MessageItem, {
      props: {
        message: baseMessage(),
        sending: false,
        rateLimitRemaining: 0,
      },
      global: { plugins: [pinia], stubs: { teleport: true } },
      attachTo: document.body,
    })
    expect(wrapper.find('.feedback-btn-down').classes()).toContain('is-active')
    expect(wrapper.find('.feedback-state').text()).toBe(
      '已反馈：需改进 · 引用不准确',
    )
    await wrapper.find('.feedback-btn-down').trigger('click')
    expect(
      wrapper.find('.feedback-panel [data-reason="wrong_citation"]').classes(),
    ).toContain('is-selected')
    expect(
      (wrapper.find('.feedback-panel textarea').element as HTMLTextAreaElement).value,
    ).toBe('引用段落和问题不对应')
  })
})
