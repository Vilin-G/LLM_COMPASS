// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import MessageItem from '@/components/MessageItem.vue'
import type { UiMessage } from '@/types/ui'

function baseMessage(overrides: Partial<UiMessage> = {}): UiMessage {
  return {
    id: 'a1',
    role: 'assistant',
    content: '回答正文',
    createdAt: '2026-01-01T00:00:00.000Z',
    status: 'done',
    citations: [],
    stages: [],
    ...overrides,
  }
}

const baseProps = {
  sending: false,
  rateLimitRemaining: 0,
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('回答阅读卡（MessageItem）', () => {
  it('完整回答：顶部克制徽标「完整回答」、复制打勾反馈、重新提问按钮与来源书签', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    const message = baseMessage({
      content: 'BM25 的 b 参数默认值为 0.75。',
      outcome: 'answered',
      code: 'OK',
      route: 'notes',
      grade: 'yes',
      question: 'BM25 的 b 参数默认值是多少？',
      retrievedCount: 3,
      streamMode: 'live',
      citations: [{ source: '检索算法.md' }],
      timing: { total_ms: 1234 },
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.outcome-badge').text()).toBe('完整回答')
    expect(wrapper.find('.mode-tag').text()).toBe('实时流式')
    expect(wrapper.find('.mode-tag').attributes('title')).toContain('实时')
    expect(wrapper.find('.markdown-body').text()).toContain('BM25 的 b 参数默认值为 0.75')
    expect(wrapper.text()).not.toContain('证据缺口说明')
    expect(wrapper.find('.refusal-card').exists()).toBe(false)
    expect(wrapper.find('.error-card').exists()).toBe(false)

    // 引用书签带序号
    const bookmark = wrapper.find('.citation-bookmark')
    expect(bookmark.exists()).toBe(true)
    expect(bookmark.text()).toContain('[1]')
    expect(bookmark.text()).toContain('检索算法.md')
    await bookmark.trigger('click')
    expect(wrapper.emitted('select-citation')?.[0]?.[0]).toMatchObject({
      citation: { source: '检索算法.md' },
      index: 0,
    })

    // 复制 → 打勾反馈
    const copyBtn = wrapper.findAll('.tool-btn').find((b) => b.text().includes('复制'))!
    await copyBtn.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('BM25 的 b 参数默认值为 0.75。')
    const copiedBtn = wrapper.findAll('.tool-btn').find((b) => b.text().includes('已复制'))!
    expect(copiedBtn.classes()).toContain('is-done')
    expect(copiedBtn.find('svg').exists()).toBe(true)

    // 重新提问
    const reaskBtn = wrapper.findAll('.tool-btn').find((b) => b.text().includes('重新提问'))!
    await reaskBtn.trigger('click')
    expect(wrapper.emitted('reask')).toHaveLength(1)
    expect(wrapper.find('.reading-foot').text()).toContain('笔记检索')
    expect(wrapper.find('.reading-foot').text()).toContain('证据充分')
    expect(wrapper.find('.reading-foot').text()).toContain('耗时 1.23 s')
  })

  it('语义拒答：沉静可信的「书房查无实据」卡片，只展示真实 retrieved_count，不当成系统错误', async () => {
    const message = baseMessage({
      content: '抱歉呐，笔记里暂时没有相关内容喵~',
      status: 'done',
      outcome: 'no_answer',
      code: 'INSUFFICIENT_EVIDENCE',
      grade: 'no',
      route: 'notes',
      retrievedCount: 3,
      question: '量子引力中的弦论景观如何解释暗能量？',
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.error-card').exists()).toBe(false)
    expect(wrapper.find('.outcome-badge').text()).toBe('证据不足 · 已拒答')
    const card = wrapper.find('.refusal-card')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('书房查无实据')
    expect(card.text()).toContain('当前学习笔记中未找到足够证据支撑回答')
    expect(card.find('.refusal-count').text()).toBe('已核对候选片段：3 条')
    expect(card.text()).toContain('严谨的证据保护，并非系统故障')
    expect(card.find('svg').exists()).toBe(true)
    expect(wrapper.find('.answer-body').exists()).toBe(false)

    await card.find('.refusal-ask-btn').trigger('click')
    expect(wrapper.emitted('focus-composer')).toHaveLength(1)
    const reaskBtn = wrapper.findAll('.tool-btn').find((b) => b.text().includes('重新提问'))!
    await reaskBtn.trigger('click')
    expect(wrapper.emitted('reask')).toHaveLength(1)
  })

  it('语义拒答：没有真实 retrieved_count 时不编造候选数值', () => {
    const message = baseMessage({
      content: '未检索到相关笔记。',
      outcome: 'no_answer',
      code: 'NO_RETRIEVAL_RESULT',
      retrievedCount: null,
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.refusal-card').exists()).toBe(true)
    expect(wrapper.find('.refusal-count').exists()).toBe(false)
    expect(wrapper.find('.refusal-card').text()).toContain('没有检索到相关的笔记片段')
    expect(wrapper.find('.refusal-card').text()).not.toMatch(/\d+\s*条/)
  })

  it('部分回答：温暖琥珀色证据缺口说明，渲染真实缺口/覆盖率/生成方式，不编造字段', () => {
    const message = baseMessage({
      content: '部分有据答案',
      outcome: 'partial_answer',
      code: 'OK',
      route: 'notes',
      grade: 'partial',
      partialMode: 'llm_verified',
      partialGeneration: { mode: 'llm_verified', attempts: 1 },
      answerability: 'partially_answerable',
      evidenceCoverage: 0.5,
      evidenceGaps: ['缺少 rerank 细节', '未说明超时策略'],
      citations: [{ source: '检索算法.md' }],
      question: '混合检索怎么实现？',
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.outcome-badge').text()).toBe('部分回答 · 含证据缺口')
    const banner = wrapper.find('.gap-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('证据缺口说明')
    expect(banner.text()).toContain('证据覆盖 50%')
    expect(banner.text()).toContain('可答程度：部分可答')
    expect(banner.text()).toContain('已通过证据校验')
    expect(banner.findAll('.gap-chip').map((c) => c.text())).toEqual([
      '缺少 rerank 细节',
      '未说明超时策略',
    ])
  })

  it('部分回答：历史回显缺失覆盖率/缺口字段时只展示通用准确说明与真实 partial_mode', () => {
    const message = baseMessage({
      content: '历史部分回答',
      outcome: 'partial_answer',
      code: 'OK',
      route: 'notes',
      partialMode: 'template_fallback',
      partialGeneration: { mode: 'template_fallback' },
      answerability: 'partially_answerable',
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    const banner = wrapper.find('.gap-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('本轮仅依据已核对为有据的事实组织回答')
    expect(banner.text()).toContain('自由生成未通过证据校验，已按有据事实模板生成。')
    expect(banner.text()).not.toContain('证据覆盖')
    expect(banner.find('.gap-list').exists()).toBe(false)
    expect(banner.text()).not.toMatch(/\d+%/)
  })

  it('流式过程：阶段胶囊 + 真实 token + 光标 + 流式模式标签；不伪造阶段', () => {
    const message = baseMessage({
      content: '正在流式输出',
      status: 'streaming',
      streamMode: 'live',
      stages: [
        { stage: 'router', label: '理解问题', status: 'finished', durationMs: 10 },
        { stage: 'retrieve', label: '检索笔记', status: 'finished', durationMs: 20 },
        { stage: 'grade', label: '核对证据', status: 'finished', durationMs: 30 },
        { stage: 'generation', label: '组织回答', status: 'started', durationMs: null },
      ],
      citations: [],
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.evidence-stepper').exists()).toBe(true)
    expect(wrapper.find('.stepper-step.is-current').text()).toContain('组织回答')
    expect(wrapper.find('.stream-cursor').exists()).toBe(true)
    expect(wrapper.find('.mode-tag').text()).toBe('实时流式')
    expect(wrapper.findAll('.tool-btn').some((b) => b.text().includes('重新提问'))).toBe(false)
  })

  it('系统错误：显示「系统错误」徽标、错误码/request_id 与重试（含兼容接口入口）', async () => {
    const message = baseMessage({
      content: '',
      status: 'error',
      route: null,
      question: '失败的问题',
      error: {
        code: 'HTTP_404',
        message: 'Not Found',
        requestId: 'req-err',
        status: 404,
      },
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.outcome-badge').text()).toBe('系统错误')
    const errorCard = wrapper.find('.error-card')
    expect(errorCard.exists()).toBe(true)
    expect(errorCard.text()).toContain('HTTP_404')
    expect(errorCard.text()).toContain('req-err')
    expect(errorCard.text()).toContain('改用兼容接口临时提问')
    const retryBtn = errorCard.findAll('button').find((b) => b.text().includes('重新提问'))!
    await retryBtn.trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
    const legacyBtn = errorCard.findAll('button').find((b) => b.text().includes('兼容接口'))!
    await legacyBtn.trigger('click')
    expect(wrapper.emitted('retry-legacy')).toHaveLength(1)
  })
})
