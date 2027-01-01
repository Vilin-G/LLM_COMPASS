// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { Popconfirm } from 'ant-design-vue'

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
import AdminSecurityPanel from '@/components/admin/AdminSecurityPanel.vue'
import { useConversationsStore } from '@/stores/conversations'
import type {
  AdminAuditRecord,
  AdminFeedbackItem,
  AdminSessionItem,
} from '@/api/types'

let wrapper: VueWrapper | null = null
let nowMs = 0

function sessionsFixture(): AdminSessionItem[] {
  return [
    {
      sessionId: 'sess-admin-12345678',
      username: 'admin',
      subjectId: 'admin',
      role: 'admin',
      createdAt: nowMs - 60_000,
      lastSeenAt: nowMs - 5_000,
      idleExpiresAt: nowMs + 1_800_000,
      absoluteExpiresAt: nowMs + 7_200_000,
      current: true,
    },
    {
      sessionId: '0123456789abcdef',
      username: 'guest',
      subjectId: 'guest-3fa9c21b',
      role: 'guest',
      createdAt: nowMs - 30_000,
      lastSeenAt: nowMs - 2_000,
      idleExpiresAt: nowMs + 600_000,
      absoluteExpiresAt: nowMs + 3_600_000,
      current: false,
    },
  ]
}

const downItem: AdminFeedbackItem = {
  id: 'fb-down-1',
  owner: 'guest-3fa9c21b',
  messageId: 'msg-down',
  conversationId: 'conv-1',
  outcome: 'partial_answer',
  rating: 'down',
  reason: 'wrong_citation',
  comment: '引用段落和问题不对应',
  questionSnapshot: 'BM25 的 b 参数控制什么？',
  createdAt: '2027-01-01T12:00:00+08:00',
}

const upItem: AdminFeedbackItem = {
  id: 'fb-up-1',
  owner: 'admin',
  messageId: 'msg-up',
  conversationId: 'conv-2',
  outcome: 'answered',
  rating: 'up',
  reason: null,
  comment: null,
  questionSnapshot: 'RRF 为什么只按名次融合？',
  createdAt: '2027-01-01T12:05:00+08:00',
}

const auditFixture: AdminAuditRecord[] = [
  {
    ts: '2027-01-01T12:00:00+08:00',
    event: 'login_success',
    result: 'ok',
    ip: '127.0.0.1',
    subjectFp: 'fp-admin-123456',
    raw: {},
  },
  {
    ts: '2027-01-01T11:59:00+08:00',
    event: 'auth.guest_login',
    result: 'ok',
    ip: '127.0.0.1',
    subjectFp: 'fp-guest-abcdef',
    raw: {},
  },
  {
    ts: '2027-01-01T11:58:00+08:00',
    event: 'rate_limited',
    result: 'denied',
    ip: '10.0.0.8',
    subjectFp: 'fp-guest-abcdef',
    raw: {},
  },
  {
    ts: '2027-01-01T11:57:00+08:00',
    event: 'prompt_guard_blocked',
    result: 'blocked',
    ip: '10.0.0.9',
    subjectFp: 'fp-admin-123456',
    raw: {},
  },
  {
    ts: '2027-01-01T11:56:00+08:00',
    event: 'custom_event',
    result: 'weird',
    ip: '',
    subjectFp: '',
    raw: {},
  },
]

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
  wrapper = mount(AdminSecurityPanel, {
    global: { plugins: [pinia], stubs: { teleport: true } },
    attachTo: document.body,
  })
  return { store, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
  nowMs = Date.now()
  rolesMocks.listAdminSessions.mockImplementation(async () => sessionsFixture())
  rolesMocks.revokeAdminSession.mockImplementation(async (sessionId: string) => ({
    sessionId,
    revoked: true,
  }))
  rolesMocks.revokeAdminSubject.mockImplementation(async (subjectId: string) => ({
    subjectId,
    revokedCount: 1,
  }))
  rolesMocks.listAdminFeedback.mockImplementation(
    async (query: { rating?: string; limit?: number } = {}) => {
      if (query.rating === 'down') return { total: 1, items: [downItem] }
      if (query.rating === 'up') return { total: 1, items: [upItem] }
      return { total: 2, items: [downItem, upItem] }
    },
  )
  rolesMocks.listAdminAudit.mockResolvedValue(auditFixture)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('运行与治理 · 用户与安全（AdminSecurityPanel）', () => {
  it('在线会话展示角色/主体/短码/活跃时间/剩余有效期/当前会话；自身主体批量吊销禁用并提示防自锁', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    expect(rolesMocks.listAdminSessions).toHaveBeenCalledTimes(1)
    const rows = w.findAll('.session-row')
    expect(rows).toHaveLength(2)
    const adminRow = rows[0]!
    const guestRow = rows[1]!
    expect(adminRow.text()).toContain('管理员')
    expect(adminRow.text()).toContain('admin')
    expect(adminRow.text()).toContain('sess-adm')
    expect(adminRow.text()).toContain('当前会话')
    expect(adminRow.text()).toContain('最后活跃')
    expect(adminRow.text()).toContain('剩余有效期')
    expect(adminRow.text()).toMatch(/\d{2}:\d{2}:\d{2}/)
    expect(adminRow.text()).not.toContain('已过期')

    expect(guestRow.text()).toContain('访客')
    expect(guestRow.text()).toContain('guest-3fa9c21b')
    expect(guestRow.text()).toContain('01234567')
    expect(guestRow.text()).not.toContain('当前会话')

    // 自身主体（admin）的批量吊销按钮禁用 + 防自锁提示
    const adminBatch = adminRow.find('.batch-revoke-btn')
    expect(adminBatch.attributes('disabled')).toBeDefined()
    expect(adminRow.find('.self-lock-wrap').attributes('title')).toBe(
      '防自锁：不能批量吊销自身主体',
    )
    expect(adminRow.find('.self-lock-note').text()).toBe('防自锁：不能批量吊销自身主体')
    // 访客行的批量吊销按钮可用
    const guestBatch = guestRow.find('.batch-revoke-btn')
    expect(guestBatch.attributes('disabled')).toBeUndefined()
    expect(guestRow.find('.self-lock-note').exists()).toBe(false)

    await adminBatch.trigger('click')
    expect(rolesMocks.revokeAdminSubject).not.toHaveBeenCalled()
  })

  it('单会话吊销调用 DELETE /admin/sessions/{id} 对应接口并刷新列表', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    const guestRow = w.findAll('.session-row')[1]!
    const popconfirms = guestRow.findAllComponents(Popconfirm)
    expect(popconfirms.length).toBeGreaterThanOrEqual(2)
    await popconfirms[0]!.vm.$emit('confirm')
    await flushPromises()
    expect(rolesMocks.revokeAdminSession).toHaveBeenCalledWith('0123456789abcdef')
    expect(rolesMocks.listAdminSessions).toHaveBeenCalledTimes(2)
    expect(w.text()).toContain('已吊销会话 01234567')
  })

  it('批量吊销调用 POST /admin/subjects/revoke 对应接口并展示 revoked_count', async () => {
    rolesMocks.revokeAdminSubject.mockResolvedValueOnce({
      subjectId: 'guest-3fa9c21b',
      revokedCount: 2,
    })
    const { wrapper: w } = mountPanel()
    await flushPromises()
    const guestRow = w.findAll('.session-row')[1]!
    const popconfirms = guestRow.findAllComponents(Popconfirm)
    await popconfirms[1]!.vm.$emit('confirm')
    await flushPromises()
    expect(rolesMocks.revokeAdminSubject).toHaveBeenCalledWith('guest-3fa9c21b')
    expect(w.text()).toContain('已吊销 guest-3fa9c21b 的 2 个会话')
    expect(rolesMocks.listAdminSessions).toHaveBeenCalledTimes(2)
  })

  it('吊销当前会话触发 store.markAuthLost（“当前会话已被吊销”）', async () => {
    const { store, wrapper: w } = mountPanel()
    await flushPromises()
    const adminRow = w.findAll('.session-row')[0]!
    const popconfirm = adminRow.findAllComponents(Popconfirm)[0]!
    await popconfirm.vm.$emit('confirm')
    await flushPromises()
    expect(rolesMocks.revokeAdminSession).toHaveBeenCalledWith('sess-admin-12345678')
    expect(store.authRequired).toBe(true)
    expect(store.authenticated).toBe(false)
    expect(store.role).toBeNull()
    expect(store.authMessage).toBe('当前会话已被吊销')
  })

  it('批量吊销遇到 CANNOT_REVOKE_SELF 时展示防自锁中文提示', async () => {
    rolesMocks.revokeAdminSubject.mockRejectedValueOnce(
      new ApiError({
        status: 400,
        code: 'CANNOT_REVOKE_SELF',
        message: '不能吊销自身主体',
      }),
    )
    const { wrapper: w } = mountPanel()
    await flushPromises()
    const guestRow = w.findAll('.session-row')[1]!
    await guestRow.findAllComponents(Popconfirm)[1]!.vm.$emit('confirm')
    await flushPromises()
    expect(w.text()).toContain('防自锁：不能批量吊销自身主体')
  })

  it('反馈收件箱渲染 rating/reason 中文映射/question_snapshot/outcome/comment/owner，并按 rating 过滤', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    expect(rolesMocks.listAdminFeedback).toHaveBeenCalledWith({
      rating: undefined,
      limit: 100,
    })
    const inbox = w.find('.feedback-inbox-card')
    const cards = inbox.findAll('.feedback-inbox-item')
    expect(cards).toHaveLength(2)
    expect(inbox.text()).toContain('共 2 条')
    const downCard = cards[0]!
    expect(downCard.text()).toContain('👎 需改进')
    expect(downCard.text()).toContain('引用不准确')
    expect(downCard.text()).toContain('对应问题（服务端快照）')
    expect(downCard.text()).toContain('BM25 的 b 参数控制什么？')
    expect(downCard.text()).toContain('部分回答')
    expect(downCard.find('.inbox-comment').text()).toContain('引用段落和问题不对应')
    expect(downCard.text()).toContain('来自 guest-3fa9c21b')
    const upCard = cards[1]!
    expect(upCard.text()).toContain('👍 有帮助')
    expect(upCard.text()).toContain('RRF 为什么只按名次融合？')
    expect(upCard.text()).toContain('已回答')
    expect(upCard.find('.inbox-comment').exists()).toBe(false)
    expect(upCard.text()).toContain('来自 admin')

    // 点击 Segmented “只看差评” → 带 rating=down 重新拉取
    const segmentedItem = inbox
      .findAll('.ant-segmented-item')
      .find((item) => item.text().includes('只看差评'))!
    expect(segmentedItem.exists()).toBe(true)
    await segmentedItem.trigger('click')
    await flushPromises()
    expect(rolesMocks.listAdminFeedback).toHaveBeenLastCalledWith({
      rating: 'down',
      limit: 100,
    })
    expect(inbox.text()).toContain('共 1 条')
    expect(inbox.findAll('.feedback-inbox-item')).toHaveLength(1)
    expect(inbox.text()).toContain('引用不准确')
    expect(inbox.text()).not.toContain('👍 有帮助')

    const goodItem = inbox
      .findAll('.ant-segmented-item')
      .find((item) => item.text().includes('只看好评'))!
    await goodItem.trigger('click')
    await flushPromises()
    expect(rolesMocks.listAdminFeedback).toHaveBeenLastCalledWith({
      rating: 'up',
      limit: 100,
    })
    expect(inbox.text()).toContain('👍 有帮助')
    expect(inbox.text()).not.toContain('引用不准确')
  })

  it('反馈收件箱空状态文案忠实', async () => {
    rolesMocks.listAdminFeedback.mockResolvedValueOnce({ total: 0, items: [] })
    const { wrapper: w } = mountPanel()
    await flushPromises()
    expect(w.find('.feedback-inbox-card').text()).toContain(
      '暂无用户反馈，书房静候读者批注',
    )
  })

  it('脱敏审计流展示事件中英映射、结果着色标签、ip、subject_fp 短码与固定脱敏说明', async () => {
    const { wrapper: w } = mountPanel()
    await flushPromises()
    expect(rolesMocks.listAdminAudit).toHaveBeenCalledWith(50)
    const audit = w.find('.audit-card')
    const items = audit.findAll('.audit-item')
    expect(items).toHaveLength(5)
    const text = audit.text()
    expect(text).toContain('login_success')
    expect(text).toContain('登录成功')
    expect(text).toContain('auth.guest_login')
    expect(text).toContain('访客进入')
    expect(text).toContain('rate_limited')
    expect(text).toContain('触发限流')
    expect(text).toContain('prompt_guard_blocked')
    expect(text).toContain('注入护栏拦截')
    expect(text).toContain('custom_event')
    expect(text).toContain('127.0.0.1')
    expect(text).toContain('fp-admin-1')
    expect(text).toMatch(/\d{2}:\d{2}:\d{2}/)
    expect(items[0]!.find('.audit-result').classes()).toContain('is-ok')
    expect(items[2]!.find('.audit-result').classes()).toContain('is-denied')
    expect(items[3]!.find('.audit-result').classes()).toContain('is-blocked')
    expect(items[4]!.find('.audit-result').classes()).toContain('is-neutral')
    expect(audit.find('.audit-note').text()).toBe(
      '审计记录已脱敏，不包含密码、Cookie token 或问题正文；内存审计流在进程重启后清空。',
    )
  })
})
