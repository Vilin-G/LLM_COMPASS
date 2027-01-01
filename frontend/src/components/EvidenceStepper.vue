<script setup lang="ts">
import { computed } from 'vue'
import type { StageProgressItem } from '@/types/ui'
import { formatDurationMs } from '@/utils/format'

const props = defineProps<{
  stages: StageProgressItem[]
  streaming: boolean
}>()

const hasError = computed(() => props.stages.some((stage) => stage.status === 'error'))
const hasAborted = computed(() => props.stages.some((stage) => stage.status === 'aborted'))
const hasCurrent = computed(() => props.stages.some((stage) => stage.status === 'started'))

const headline = computed(() => {
  if (props.streaming || hasCurrent.value) return '证据链形成中'
  if (hasError.value) return '证据链中断'
  if (hasAborted.value) return '已停止生成'
  return '证据链已形成'
})

const subline = computed(() => {
  if (props.streaming && props.stages.length === 0) return '等待服务端阶段事件'
  return '来自服务端 SSE 阶段事件，不伪造步骤'
})

function stepStateLabel(stage: StageProgressItem): string {
  if (stage.status === 'started') return '进行中'
  if (stage.status === 'error') return '未完成'
  if (stage.status === 'aborted') return '已停止'
  return '已完成'
}

function stepDuration(stage: StageProgressItem): string {
  if (stage.status !== 'finished') return ''
  return formatDurationMs(stage.durationMs)
}

function stageKey(stage: StageProgressItem, index: number): string {
  return `${stage.stage}-${index}`
}
</script>

<template>
  <section
    class="evidence-stepper"
    :class="{ 'is-streaming': streaming, 'is-complete': !streaming && !hasError && !hasAborted }"
    aria-label="证据链进度"
  >
    <div class="stepper-head">
      <span class="stepper-title">
        <span class="stepper-spark" aria-hidden="true"></span>
        {{ headline }}
      </span>
      <span class="stepper-sub">{{ subline }}</span>
    </div>

    <p v-if="stages.length === 0" class="stepper-pending" role="status" aria-live="polite">
      <span class="pending-line" aria-hidden="true"></span>
      正在建立证据链…
    </p>

    <ol v-else class="stepper-track">
      <li
        v-for="(stage, index) in stages"
        :key="stageKey(stage, index)"
        class="stepper-step"
        :class="[`is-${stage.status}`, { 'is-current': stage.status === 'started' }]"
        :aria-current="stage.status === 'started' ? 'step' : undefined"
      >
        <span class="step-node" aria-hidden="true">
          <svg
            v-if="stage.status === 'finished'"
            viewBox="0 0 16 16"
            width="12"
            height="12"
            fill="none"
          >
            <path
              d="M3.2 8.4 6.5 11.5 12.8 4.8"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
          <svg
            v-else-if="stage.status === 'error'"
            viewBox="0 0 16 16"
            width="12"
            height="12"
            fill="none"
          >
            <path
              d="M8 3.4v5.2M8 11.6v.8"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
            />
          </svg>
          <svg
            v-else-if="stage.status === 'aborted'"
            viewBox="0 0 16 16"
            width="12"
            height="12"
            fill="none"
          >
            <path d="M4 8h8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
          </svg>
          <span v-else class="step-breath" aria-hidden="true"></span>
        </span>
        <span class="step-copy">
          <span class="step-label">{{ stage.label }}</span>
          <span class="step-meta">
            {{ stepStateLabel(stage) }}
            <template v-if="stepDuration(stage)">
              · {{ stepDuration(stage) }}
            </template>
          </span>
        </span>
      </li>
    </ol>
  </section>
</template>
