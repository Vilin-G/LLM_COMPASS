// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import EvidenceStepper from '@/components/EvidenceStepper.vue'
import type { StageProgressItem } from '@/types/ui'

function stage(overrides: Partial<StageProgressItem>): StageProgressItem {
  return {
    stage: 'router',
    label: '理解问题',
    status: 'started',
    durationMs: null,
    elapsedMs: null,
    ...overrides,
  }
}

describe('证据链步骤胶囊（EvidenceStepper）', () => {
  it('流式等待阶段事件时显示占位提示，不伪造步骤', () => {
    const wrapper = mount(EvidenceStepper, { props: { stages: [], streaming: true } })
    expect(wrapper.text()).toContain('证据链形成中')
    expect(wrapper.text()).toContain('正在建立证据链')
    expect(wrapper.findAll('.stepper-step')).toHaveLength(0)
  })

  it('按真实 stage 顺序渲染胶囊：已完成显示耗时，当前阶段有呼吸节点与 aria-current', () => {
    const wrapper = mount(EvidenceStepper, {
      props: {
        streaming: true,
        stages: [
          stage({ stage: 'router', label: '理解问题', status: 'finished', durationMs: 128 }),
          stage({ stage: 'retrieve', label: '检索笔记', status: 'finished', durationMs: 42.4 }),
          stage({ stage: 'grade', label: '核对证据', status: 'started' }),
        ],
      },
    })
    const items = wrapper.findAll('.stepper-step')
    expect(items).toHaveLength(3)
    expect(items[0]!.classes()).toContain('is-finished')
    expect(items[0]!.text()).toContain('理解问题')
    expect(items[0]!.text()).toContain('128 ms')
    expect(items[1]!.text()).toContain('检索笔记')
    expect(items[1]!.text()).toContain('42 ms')

    expect(items[2]!.classes()).toContain('is-current')
    expect(items[2]!.classes()).toContain('is-started')
    expect(items[2]!.attributes('aria-current')).toBe('step')
    expect(items[2]!.find('.step-breath').exists()).toBe(true)
    expect(items[2]!.text()).toContain('核对证据')
    expect(items[2]!.text()).toContain('进行中')
    expect(wrapper.text()).toContain('证据链形成中')
    expect(wrapper.find('.evidence-stepper').classes()).toContain('is-streaming')
  })

  it('最终完成/出错/停止状态如实对应，不显示为仍在生成', () => {
    const done = mount(EvidenceStepper, {
      props: {
        streaming: false,
        stages: [
          stage({ stage: 'router', label: '理解问题', status: 'finished', durationMs: 8 }),
          stage({ stage: 'retrieve', label: '检索笔记', status: 'finished', durationMs: 20 }),
          stage({ stage: 'grade', label: '核对证据', status: 'finished', durationMs: 30 }),
          stage({ stage: 'generation', label: '组织回答', status: 'finished', durationMs: 420 }),
        ],
      },
    })
    expect(done.text()).toContain('证据链已形成')
    expect(done.findAll('.stepper-step')).toHaveLength(4)
    expect(done.find('.evidence-stepper').classes()).toContain('is-complete')
    expect(done.text()).toContain('420 ms')

    const failed = mount(EvidenceStepper, {
      props: {
        streaming: false,
        stages: [
          stage({ stage: 'router', label: '理解问题', status: 'finished', durationMs: 8 }),
          stage({ stage: 'retrieve', label: '检索笔记', status: 'error' }),
        ],
      },
    })
    expect(failed.text()).toContain('证据链中断')
    expect(failed.find('.stepper-step.is-error').exists()).toBe(true)
    expect(failed.find('.stepper-step.is-error').text()).toContain('未完成')
    expect(failed.find('.evidence-stepper').classes()).not.toContain('is-complete')

    const aborted = mount(EvidenceStepper, {
      props: {
        streaming: false,
        stages: [stage({ stage: 'retrieve', label: '检索笔记', status: 'aborted' })],
      },
    })
    expect(aborted.text()).toContain('已停止生成')
    expect(aborted.find('.stepper-step.is-aborted').text()).toContain('已停止')
  })
})
