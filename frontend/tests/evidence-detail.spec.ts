// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import MessageItem from '@/components/MessageItem.vue'
import type { UiMessage } from '@/types/ui'

function baseMessage(overrides: Partial<UiMessage> = {}): UiMessage {
  return {
    id: 'a-evidence',
    role: 'assistant',
    content: '部分有据答案',
    createdAt: '2026-01-01T00:00:00.000Z',
    status: 'done',
    citations: [],
    stages: [],
    ...overrides,
  }
}

const baseProps = { sending: false, rateLimitRemaining: 0 }

describe('阅读卡证据详情（EvidenceDetailPanel）', () => {
  it('展示真实 evidenceCoverage / evidenceGaps / decisionReason / 输出方式 / factJudgments', async () => {
    const message = baseMessage({
      outcome: 'partial_answer',
      code: 'OK',
      route: 'notes',
      grade: 'partial',
      partialMode: 'llm_repaired',
      partialGeneration: { mode: 'llm_repaired' },
      evidenceCoverage: 0.75,
      evidenceGaps: ['缺少 rerank 说明', '未说明超时策略'],
      decisionReason: 'subgoal_partial_supported',
      streamMode: 'verified_buffered',
      factJudgments: [
        {
          fact: 'BM25 的 b 参数默认值为 0.75',
          verdict: 'supported',
          is_critical: true,
          reason: '笔记明确写出',
        },
        { statement: '所有模型都必须做二次校验', verdict: 'missing' },
        { claim: '冲突的说法', status: 'conflict' },
        { fact: { nested: '不可读对象' }, verdict: 'supported' },
        { foo: 'bar' },
      ],
      question: '混合检索怎么实现？',
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    const toggle = wrapper.find('.evidence-toggle-btn')
    expect(toggle.exists()).toBe(true)
    expect(toggle.text()).toContain('证据详情')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('.evidence-detail-panel').exists()).toBe(false)

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(toggle.text()).toContain('收起证据')
    const panel = wrapper.find('.evidence-detail-panel')
    expect(panel.exists()).toBe(true)
    const text = panel.text()
    expect(text).toContain('证据覆盖率')
    expect(text).toContain('75%')
    expect(text).toContain('缺少 rerank 说明')
    expect(text).toContain('未说明超时策略')
    expect(text).toContain('部分子目标有证据支持')
    expect(text).toContain('subgoal_partial_supported')
    expect(text).toContain('已校验缓冲输出')
    expect(text).toContain('修复后通过校验')
    expect(text).toContain('llm_repaired')
    expect(text).toContain('BM25 的 b 参数默认值为 0.75')
    expect(text).toContain('有据支持')
    expect(text).toContain('缺少证据')
    expect(text).toContain('证据冲突')
    expect(text).toContain('关键')
    expect(text).toContain('笔记明确写出')
    expect(text).not.toContain('[object Object]')
    const rows = panel.findAll('.fact-row')
    expect(rows).toHaveLength(3)
    expect(panel.find('.evidence-coverage').text()).toBe('75%')
    expect(panel.find('.evidence-gap-item').exists()).toBe(true)
    expect(panel.findAll('.evidence-gap-item')).toHaveLength(2)
  })

  it('逐事实判定防御性读取键名：跳过不可读项、截断 160 字、最多展示 12 条', async () => {
    const longText = '长'.repeat(200)
    const facts: Array<Record<string, unknown>> = [
      { fact: { text: '嵌套对象不可读' }, verdict: 'supported' },
      { statement: { nested: true }, verdict: 'missing' },
      { claim: '声明可读', status: true },
      { subgoal: '子目标可读', grade: 'conflict' },
      { text: '文本可读', supported: false },
      { description: longText, label: 'supported' },
    ]
    for (let i = 0; i < 10; i += 1) {
      facts.push({ fact: `事实 ${i + 1}`, verdict: 'supported' })
    }
    const message = baseMessage({
      outcome: 'answered',
      code: 'OK',
      route: 'notes',
      factJudgments: facts,
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    await wrapper.find('.evidence-toggle-btn').trigger('click')
    const panel = wrapper.find('.evidence-detail-panel')
    const rows = panel.findAll('.fact-row')
    expect(rows).toHaveLength(12)
    expect(panel.text()).not.toContain('[object Object]')
    expect(rows[0]!.find('.fact-statement').text()).toBe('声明可读')
    expect(rows[0]!.find('.fact-verdict').text()).toContain('有据支持')
    expect(rows[1]!.find('.fact-statement').text()).toBe('子目标可读')
    expect(rows[1]!.find('.fact-verdict').text()).toContain('证据冲突')
    expect(rows[2]!.find('.fact-statement').text()).toBe('文本可读')
    expect(rows[2]!.find('.fact-verdict').text()).toContain('缺少证据')
    const longStatement = rows[3]!.find('.fact-statement').text()
    expect(longStatement.endsWith('…')).toBe(true)
    expect(longStatement.length).toBe(161)
    expect(panel.findAll('.fact-row').length).toBeLessThanOrEqual(12)
  })

  it('字段全缺失的旧历史消息不显示空“证据详情”入口，不编造数值', () => {
    const message = baseMessage({
      content: '旧历史回答',
      outcome: 'answered',
      code: 'OK',
      route: 'notes',
      grade: 'yes',
      question: '旧问题',
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.evidence-toggle-btn').exists()).toBe(false)
    expect(wrapper.find('.evidence-detail-panel').exists()).toBe(false)
    const text = wrapper.text()
    expect(text).not.toContain('证据详情')
    expect(text).not.toContain('[object Object]')
    expect(text).not.toMatch(/\d+%/)
  })

  it('partial_answer 但缺口列表为空时显示通用说明，不编造具体缺口或覆盖率', async () => {
    const message = baseMessage({
      outcome: 'partial_answer',
      code: 'OK',
      route: 'notes',
      grade: 'partial',
      partialMode: 'template_fallback',
      partialGeneration: { mode: 'template_fallback' },
      question: '部分可答但无缺口字段的问题',
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    const toggle = wrapper.find('.evidence-toggle-btn')
    expect(toggle.exists()).toBe(true)
    await toggle.trigger('click')
    const panel = wrapper.find('.evidence-detail-panel')
    expect(panel.find('.evidence-generic-gap').exists()).toBe(true)
    expect(panel.find('.evidence-generic-gap').text()).toContain(
      '后端未返回具体证据缺口列表',
    )
    expect(panel.findAll('.evidence-gap-item')).toHaveLength(0)
    expect(panel.text()).toContain('已降级为模板回答')
    expect(panel.text()).toContain('template_fallback')
    expect(panel.text()).not.toMatch(/\d+%/)
    expect(panel.text()).not.toContain('证据覆盖')
  })

  it('malformed fact_judgments（null/数字/纯对象）全部跳过且不渲染 [object Object]', async () => {
    const message = baseMessage({
      outcome: 'answered',
      code: 'OK',
      factJudgments: [
        { fact: { a: 1 }, verdict: { b: 2 } },
        { fact: null, verdict: 'supported' },
        { fact: '   ', verdict: 'supported' },
        { verdict: 'supported' },
        { fact: ['数组'], verdict: 'missing' },
      ],
    })
    const wrapper = mount(MessageItem, { props: { message, ...baseProps } })
    expect(wrapper.find('.evidence-toggle-btn').exists()).toBe(false)
    expect(wrapper.html()).not.toContain('[object Object]')
  })
})
