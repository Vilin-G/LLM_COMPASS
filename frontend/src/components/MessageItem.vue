<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Button } from 'ant-design-vue'
import {
  BookOutlined,
  CheckOutlined,
  CopyOutlined,
  ExclamationCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import type { Citation } from '@/api/types'
import type { UiErrorInfo, UiMessage } from '@/types/ui'
import {
  answerKind,
  answerabilityLabel,
  cardOutcomeBadge,
  gradeLabel,
  partialGenerationNote,
  refusalCopy,
  routeLabel,
  streamModeInfo,
} from '@/utils/outcome'
import { isCompatEligibleError } from '@/utils/errors'
import { formatDurationMs } from '@/utils/format'
import { renderMarkdown } from '@/utils/markdown'
import { hasEvidenceDetails } from '@/utils/evidence'
import CitationSources from './CitationSources.vue'
import EvidenceDetailPanel from './EvidenceDetailPanel.vue'
import EvidenceStepper from './EvidenceStepper.vue'
import MessageFeedback from './MessageFeedback.vue'

const props = defineProps<{
  message: UiMessage
  sending: boolean
  rateLimitRemaining: number
}>()

const emit = defineEmits<{
  (e: 'retry'): void
  (e: 'retry-legacy'): void
  (e: 'reask'): void
  (e: 'focus-composer'): void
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
const partialNote = computed(() =>
  partialGenerationNote(props.message.partialGeneration),
)
const answerabilityText = computed(() =>
  answerabilityLabel(props.message.answerability),
)
const badge = computed(() =>
  cardOutcomeBadge({
    outcome: props.message.outcome,
    code: props.message.code,
    partialMode: props.message.partialMode,
    route: props.message.route,
    partialGeneration: props.message.partialGeneration,
  }),
)
const modeInfo = computed(() => streamModeInfo(props.message.streamMode))
const refusal = computed(() =>
  refusalCopy(props.message.code, props.message.retrievedCount),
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
  return active ? `${active.label}…` : '正在理解问题并建立证据链…'
})

const metaParts = computed(() => {
  const parts: string[] = []
  if (props.message.route) parts.push(routeLabel(props.message.route))
  if (props.message.grade) parts.push(gradeLabel(props.message.grade))
  if (props.message.legacy) parts.push('兼容模式 · 未写入会话历史')
  const timing = props.message.timing
  const totalMs =
    timing && typeof timing.total_ms === 'number' ? timing.total_ms : null
  const duration = formatDurationMs(totalMs)
  if (duration) parts.push(`耗时 ${duration}`)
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

const canReask = computed(
  () => !isStreaming.value && Boolean(props.message.question?.trim()),
)

/* ------------------------------ 证据详情 + 反馈 ------------------------------ */
const evidenceOpen = ref(false)
const hasEvidence = computed(() => hasEvidenceDetails(props.message))
const evidencePanelId = computed(() => `evidence-panel-${props.message.id}`)

const canFeedback = computed(
  () =>
    props.message.role === 'assistant' &&
    props.message.status === 'done' &&
    !props.message.legacy &&
    typeof props.message.serverId === 'string' &&
    props.message.serverId.length > 0,
)
const showLegacyFeedbackNote = computed(
  () =>
    props.message.role === 'assistant' &&
    props.message.status === 'done' &&
    Boolean(props.message.legacy),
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
    }, 1800)
  } catch {
    copied.value = false
  }
}

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<template>
  <article
    class="reading-card"
    :class="[
      `kind-${kind}`,
      `status-${message.status}`,
      { 'has-stepper': message.stages.length > 0 || isStreaming },
    ]"
  >
    <header class="reading-head">
      <div class="reading-head-left">
        <span class="reading-seal" aria-hidden="true">
          <svg viewBox="0 0 32 32" width="28" height="28" fill="none">
            <rect width="32" height="32" rx="10" fill="#E7F2F0" />
            <path
              d="M8 10.4c3-0.9 5.6-0.3 8 1.2 2.4-1.5 5-2.1 8-1.2v10.8c-3-0.9-5.6-0.3-8 1.2-2.4-1.5-5-2.1-8-1.2V10.4Z"
              stroke="#0F766E"
              stroke-width="1.4"
              stroke-linejoin="round"
            />
            <path d="M16 11.6v10.8" stroke="#0F766E" stroke-width="1.4" stroke-linecap="round" />
            <circle cx="20.2" cy="13.4" r="2.6" stroke="#B45309" stroke-width="1.1" />
            <path d="m21.2 12.4-1 1.8-1.5.7 1-1.8 1.5-.7Z" fill="#B45309" />
          </svg>
        </span>
        <div class="reading-head-copy">
          <span class="reading-kicker">证据阅读卡</span>
          <div class="reading-badge-line">
            <span v-if="isError" class="outcome-badge tone-error">系统错误</span>
            <span
              v-else-if="badge"
              class="outcome-badge"
              :class="`tone-${badge.tone}`"
            >
              {{ badge.text }}
            </span>
            <span v-else-if="isStreaming" class="outcome-badge tone-info">
              生成中
            </span>
            <span
              v-if="modeInfo"
              class="mode-tag"
              :class="`mode-${modeInfo.tone}`"
              :title="modeInfo.description"
            >
              {{ modeInfo.text }}
            </span>
          </div>
        </div>
      </div>

      <div class="reading-tools">
        <button
          v-if="hasAnswerContent"
          type="button"
          class="tool-btn"
          :class="{ 'is-done': copied }"
          :aria-label="copied ? '已复制回答' : '复制回答'"
          @click="copyAnswer"
        >
          <CheckOutlined v-if="copied" />
          <CopyOutlined v-else />
          <span>{{ copied ? '已复制' : '复制' }}</span>
        </button>
        <button
          v-if="hasEvidence"
          type="button"
          class="tool-btn evidence-toggle-btn"
          :class="{ 'is-open': evidenceOpen }"
          :aria-expanded="evidenceOpen"
          :aria-controls="evidencePanelId"
          aria-label="证据详情"
          @click="evidenceOpen = !evidenceOpen"
        >
          <BookOutlined />
          <span>{{ evidenceOpen ? '收起证据' : '证据详情' }}</span>
        </button>
        <button
          v-if="canReask"
          type="button"
          class="tool-btn"
          :disabled="retryDisabled"
          aria-label="重新提问"
          @click="emit('reask')"
        >
          <ReloadOutlined />
          <span>重新提问</span>
        </button>
      </div>
    </header>

    <!-- 证据链形成中：横向步骤胶囊 / 细线进度步进器（仅展示后端真实 stage 事件） -->
    <EvidenceStepper
      v-if="message.stages.length || isStreaming"
      :stages="message.stages"
      :streaming="isStreaming"
    />

    <!-- 部分回答：温暖的琥珀色“证据缺口说明”提示条 -->
    <section v-if="isPartial" class="gap-banner" role="note" aria-label="证据缺口说明">
      <div class="gap-banner-head">
        <span class="gap-banner-icon" aria-hidden="true">
          <svg viewBox="0 0 20 20" width="16" height="16" fill="none">
            <path
              d="M10 3.2 16.4 14.6H3.6L10 3.2Z"
              stroke="currentColor"
              stroke-width="1.5"
              stroke-linejoin="round"
            />
            <path d="M10 8v3.2M10 13.1v.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
          </svg>
        </span>
        <strong>证据缺口说明</strong>
        <span class="gap-banner-tag">部分回答</span>
      </div>
      <p class="gap-banner-lede">
        本轮仅依据已核对为有据的事实组织回答；笔记未覆盖或无法确认的部分已留白，未作推断。
      </p>
      <div
        v-if="coveragePercent || partialNote || answerabilityText"
        class="gap-facts"
      >
        <span v-if="coveragePercent" class="gap-fact">
          证据覆盖 {{ coveragePercent }}
        </span>
        <span v-if="answerabilityText" class="gap-fact">
          可答程度：{{ answerabilityText }}
        </span>
        <span v-if="partialNote" class="gap-fact">{{ partialNote }}</span>
      </div>
      <div v-if="message.evidenceGaps && message.evidenceGaps.length" class="gap-list">
        <span class="gap-title">笔记未覆盖 / 无法确定</span>
        <span
          v-for="(gap, index) in message.evidenceGaps"
          :key="index"
          class="gap-chip"
        >
          {{ gap }}
        </span>
      </div>
    </section>

    <!-- 语义拒答：沉静、可信的“书房查无实据”卡片（不是系统报错） -->
    <section v-if="isRefusal" class="refusal-card" role="note" aria-label="书房查无实据">
      <div class="refusal-icon" aria-hidden="true">
        <svg viewBox="0 0 48 48" width="40" height="40" fill="none">
          <rect x="3" y="3" width="42" height="42" rx="14" fill="#E8EEF5" />
          <path
            d="M12 16.6c4.1-1.2 7.6-.4 12 1.8 4.4-2.2 7.9-3 12-1.8v14.6c-4.1-1.2-7.6-.4-12 1.8-4.4-2.2-7.9-3-12-1.8V16.6Z"
            stroke="#4D627A"
            stroke-width="1.6"
            stroke-linejoin="round"
          />
          <path d="M24 18.4v14.6" stroke="#4D627A" stroke-width="1.6" stroke-linecap="round" />
          <circle cx="28.6" cy="17.6" r="4.2" stroke="#7C8FA6" stroke-width="1.3" />
          <path d="m30.4 15.8-1.5 2.9-2.7 1.2 1.6-2.9 2.6-1.2Z" fill="#7C8FA6" />
        </svg>
      </div>
      <div class="refusal-copy">
        <div class="refusal-heading-row">
          <h3>{{ refusal.heading }}</h3>
          <span v-if="refusal.countLine" class="refusal-count">
            {{ refusal.countLine }}
          </span>
        </div>
        <p class="refusal-explanation">{{ refusal.explanation }}</p>
        <p v-if="hasAnswerContent" class="refusal-server-text">
          <span>服务端说明</span>{{ message.content }}
        </p>
        <div class="refusal-actions">
          <Button size="small" class="refusal-ask-btn" @click="emit('focus-composer')">
            换个问法
          </Button>
          <span class="refusal-note">这是严谨的证据保护，并非系统故障。</span>
        </div>
      </div>
    </section>

    <!-- 回答正文（Markdown 安全渲染） -->
    <div v-if="showAnswerBody" class="answer-body">
      <div class="markdown-body" v-html="renderedContent"></div>
      <span v-if="isStreaming" class="stream-cursor" aria-hidden="true"></span>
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

    <!-- 引用来源：带序号的书签式胶囊，点击打开右侧“出处阅读”抽屉 -->
    <CitationSources
      v-if="message.citations.length"
      :citations="message.citations"
      @select="(payload) => emit('select-citation', payload)"
    />

    <!-- 证据详情：仅展示后端真实留存的覆盖率/缺口/门控/输出方式/逐事实判定 -->
    <EvidenceDetailPanel
      v-if="evidenceOpen && hasEvidence"
      :id="evidencePanelId"
      :message="message"
    />

    <!-- 帮助性反馈：仅落库且有真实 assistant_message_id 的回答可反馈 -->
    <div
      v-if="canFeedback || showLegacyFeedbackNote"
      class="reading-feedback-row"
    >
      <MessageFeedback v-if="canFeedback && message.serverId" :message-id="message.serverId" />
      <span v-else class="feedback-unavailable">兼容模式不落库，暂不支持反馈</span>
    </div>

    <!-- 元信息 -->
    <footer
      v-if="!isError && !isCancelled && !isStreaming && metaParts.length"
      class="reading-foot"
    >
      <span v-for="part in metaParts" :key="part" class="meta-part">{{ part }}</span>
      <span v-if="message.requestId" class="meta-rid" :title="`request_id: ${message.requestId}`">
        可追溯
      </span>
    </footer>
  </article>
</template>
