<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Alert, Button } from 'ant-design-vue'
import { ThoughtChain } from 'ant-design-x-vue'
import type { ThoughtChainItemType } from 'ant-design-x-vue'
import { ExclamationCircleOutlined } from '@ant-design/icons-vue'
import type { Citation } from '@/api/types'
import type { StageItemStatus, StageProgressItem, UiErrorInfo, UiMessage } from '@/types/ui'
import {
  answerKind,
  outcomeBadge,
  partialGenerationNote,
  refusalTitle,
} from '@/utils/outcome'
import { isCompatEligibleError } from '@/utils/errors'
import { formatDurationMs } from '@/utils/format'
import { renderMarkdown } from '@/utils/markdown'
import CitationSources from './CitationSources.vue'

const props = defineProps<{
  message: UiMessage
  sending: boolean
  rateLimitRemaining: number
}>()

const emit = defineEmits<{
  (e: 'retry'): void
  (e: 'retry-legacy'): void
  (e: 'select-citation', payload: { citation: Citation; index: number }): void
}>()

const kind = computed(() =>
  answerKind({
    outcome: props.message.outcome,
    code: props.message.code,
    partialMode: props.message.partialMode,
    route: props.message.route,
    partialGeneration: props.message.partialGeneration,
  }),
)
const isRefusal = computed(
  () => kind.value === 'refusal' && props.message.status === 'done',
)
const isPartial = computed(
  () => kind.value === 'partial' && props.message.status === 'done',
)
const isStreaming = computed(() => props.message.status === 'streaming')
const isError = computed(() => props.message.status === 'error')
const isCancelled = computed(() => props.message.status === 'cancelled')
const hasAnswerContent = computed(() => props.message.content.trim().length > 0)
const renderedContent = computed(() => renderMarkdown(props.message.content))
const refusalHeading = computed(() => refusalTitle(props.message.code))
const partialNote = computed(() =>
  partialGenerationNote(props.message.partialGeneration),
)
const badge = computed(() =>
  outcomeBadge({
    outcome: props.message.outcome,
    code: props.message.code,
    partialMode: props.message.partialMode,
    route: props.message.route,
    partialGeneration: props.message.partialGeneration,
    evidenceCoverage: props.message.evidenceCoverage,
  }),
)

const coveragePercent = computed(() => {
  const value = props.message.evidenceCoverage
  if (typeof value !== 'number' || !Number.isFinite(value)) return ''
  return `${Math.round(value * 100)}%`
})

const showAnswerBody = computed(
  () => !isRefusal.value && hasAnswerContent.value,
)

const currentStageLabel = computed(() => {
  const active = [...props.message.stages]
    .reverse()
    .find((stage) => stage.status === 'started')
  return active ? `${active.label}…` : '正在处理…'
})

function thoughtStatus(status: StageItemStatus): 'loading' | 'success' | 'error' | 'abort' {
  switch (status) {
    case 'finished':
      return 'success'
    case 'error':
      return 'error'
    case 'aborted':
      return 'abort'
    default:
      return 'loading'
  }
}

function stageDescriptionText(stage: StageProgressItem): string {
  const parts: string[] = [stage.stage]
  const duration = formatDurationMs(stage.durationMs)
  if (duration) parts.push(duration)
  if (stage.status === 'started') parts.push('进行中…')
  else if (stage.status === 'error') parts.push('失败')
  else if (stage.status === 'aborted') parts.push('已停止')
  return parts.join(' · ')
}

const thoughtItems = computed<ThoughtChainItemType[]>(() =>
  props.message.stages.map((stage, index) => ({
    key: `${stage.stage}-${index}`,
    title: stage.label,
    description: stageDescriptionText(stage),
    status: thoughtStatus(stage.status),
    blink: stage.status === 'started',
  })),
)

const metaParts = computed(() => {
  const parts: string[] = []
  if (props.message.route) parts.push(`route: ${props.message.route}`)
  if (props.message.grade) parts.push(`grade: ${props.message.grade}`)
  const timing = props.message.timing
  const totalMs =
    timing && typeof timing.total_ms === 'number' ? timing.total_ms : null
  const duration = formatDurationMs(totalMs)
  if (duration) parts.push(`耗时 ${duration}`)
  if (props.message.requestId) parts.push(`request_id: ${props.message.requestId}`)
  return parts
})

const errorInfo = computed<UiErrorInfo>(() => {
  if (props.message.error) return props.message.error
  return {
    code: props.message.code ?? 'UNKNOWN_ERROR',
    message: '请求失败，请稍后重试。',
    requestId: props.message.requestId ?? null,
  }
})

const errorRequestId = computed(
  () => errorInfo.value.requestId ?? props.message.requestId ?? '-',
)

const canUseLegacy = computed(
  () =>
    isError.value &&
    !props.message.legacy &&
    isCompatEligibleError({
      code: errorInfo.value.code,
      status: errorInfo.value.status ?? null,
    }),
)

const retryDisabled = computed(
  () => props.sending || props.rateLimitRemaining > 0,
)

/* ------------------------------ 复制回答 ------------------------------ */
const copied = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | null = null

async function copyAnswer(): Promise<void> {
  if (!props.message.content) return
  try {
    await navigator.clipboard.writeText(props.message.content)
    copied.value = true
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copied.value = false
    }, 1600)
  } catch {
    copied.value = false
  }
}

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<template>
  <div class="assistant-message" :class="`status-${message.status}`">
    <!-- 阶段进度（仅展示后端 SSE stage 事件，不伪造思维链） -->
    <div v-if="message.stages.length" class="stage-panel">
      <div class="stage-panel-head">
        <span class="stage-panel-title">处理流程</span>
        <span class="stage-panel-sub">
          {{ message.stages.length }} 个阶段 · 来自服务端 SSE stage 事件
        </span>
      </div>
      <ThoughtChain :items="thoughtItems" line="solid" class="stage-chain" />
    </div>

    <!-- partial 部分回答：醒目提示（仅包含有据事实，已声明缺失项） -->
    <Alert
      v-if="isPartial"
      class="partial-alert"
      type="warning"
      show-icon
      message="部分回答（仅包含有据事实，已声明缺失项）"
    >
      <template #description>
        <div class="partial-detail">
          <div class="partial-line">
            <span v-if="coveragePercent">证据覆盖 {{ coveragePercent }}</span>
            <span v-if="partialNote">{{ partialNote }}</span>
            <span v-if="message.code">code: {{ message.code }}</span>
          </div>
          <div
            v-if="message.evidenceGaps && message.evidenceGaps.length"
            class="gap-list"
          >
            <span class="gap-title">笔记未覆盖 / 无法确定：</span>
            <span
              v-for="(gap, index) in message.evidenceGaps"
              :key="index"
              class="gap-chip"
            >
              {{ gap }}
            </span>
          </div>
        </div>
      </template>
    </Alert>

    <!-- 语义拒答：中性 Alert，不使用报错红屏 -->
    <Alert
      v-if="isRefusal"
      class="refusal-alert"
      type="info"
      show-icon
      :message="refusalHeading"
    >
      <template #description>
        <div
          v-if="hasAnswerContent"
          class="markdown-body refusal-body"
          v-html="renderedContent"
        ></div>
        <div v-else class="refusal-empty">
          后端返回了语义拒答结果，但没有附带说明文本。
        </div>
        <div v-if="message.code || message.requestId" class="alert-meta">
          <code v-if="message.code">{{ message.code }}</code>
          <span v-if="message.requestId">request_id: {{ message.requestId }}</span>
        </div>
      </template>
    </Alert>

    <!-- 回答正文（Markdown 安全渲染） -->
    <div v-if="showAnswerBody" class="answer-body">
      <div class="markdown-body" v-html="renderedContent"></div>
      <span
        v-if="isStreaming"
        class="stream-cursor"
        aria-hidden="true"
      ></span>
    </div>

    <!-- 流式等待指示（尚未收到 token 时） -->
    <div
      v-if="isStreaming && !hasAnswerContent"
      class="streaming-row"
      role="status"
      aria-live="polite"
    >
      <span class="typing-dots" aria-hidden="true">
        <span></span><span></span><span></span>
      </span>
      <span>{{ currentStageLabel }}</span>
    </div>

    <!-- 系统错误：展示错误码 / request_id / 重试 -->
    <div v-if="isError" class="error-card" role="alert">
      <div class="error-head">
        <ExclamationCircleOutlined class="error-icon" />
        <span class="error-title">本轮请求未完成</span>
        <code class="error-code">{{ errorInfo.code }}</code>
      </div>
      <p class="error-message">{{ errorInfo.message }}</p>
      <p v-if="errorInfo.hint" class="error-hint">提示：{{ errorInfo.hint }}</p>
      <div class="error-meta">
        <span>request_id：<code>{{ errorRequestId }}</code></span>
        <span v-if="errorInfo.status">HTTP {{ errorInfo.status }}</span>
        <span v-if="message.legacy" class="legacy-tag">兼容模式</span>
      </div>
      <div class="error-actions">
        <Button type="primary" size="small" :disabled="retryDisabled" @click="emit('retry')">
          重新提问
        </Button>
        <Button
          v-if="canUseLegacy"
          size="small"
          :disabled="retryDisabled"
          @click="emit('retry-legacy')"
        >
          改用兼容接口临时提问
        </Button>
        <span v-if="rateLimitRemaining > 0" class="retry-hint">
          限流中，{{ rateLimitRemaining }} 秒后可重试
        </span>
      </div>
    </div>

    <!-- 已停止生成 -->
    <div v-if="isCancelled" class="cancelled-row">
      <span class="cancelled-label">
        已停止生成{{ hasAnswerContent ? '（以上为已接收的部分内容，未写入会话历史）' : '' }}
      </span>
      <Button size="small" :disabled="retryDisabled" @click="emit('retry')">
        重新提问
      </Button>
    </div>

    <!-- 引用来源（ant-design-x-vue Sources；本地笔记无 URL，点击打开详情抽屉） -->
    <CitationSources
      v-if="message.citations.length"
      :citations="message.citations"
      @select="(payload) => emit('select-citation', payload)"
    />

    <!-- outcome 标签 / 元信息 / 操作 -->
    <div v-if="!isError && !isCancelled && !isStreaming" class="message-footer">
      <div class="footer-meta">
        <span
          v-if="badge"
          class="outcome-badge"
          :class="`tone-${badge.tone}`"
        >
          {{ badge.text }}
        </span>
        <span v-if="message.legacy" class="legacy-tag">兼容模式：本轮未保存到会话历史</span>
        <span v-for="part in metaParts" :key="part" class="meta-part">{{ part }}</span>
      </div>
      <Button
        v-if="hasAnswerContent"
        type="text"
        size="small"
        class="copy-button"
        @click="copyAnswer"
      >
        {{ copied ? '已复制' : '复制回答' }}
      </Button>
    </div>
  </div>
</template>
