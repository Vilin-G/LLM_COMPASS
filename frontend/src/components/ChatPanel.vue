<script setup lang="ts">
import { computed, h, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Alert, Button } from 'ant-design-vue'
import { Bubble } from 'ant-design-x-vue'
import type { BubbleItemType, BubbleListRef } from 'ant-design-x-vue'
import { useConversationsStore } from '@/stores/conversations'
import { isCompatEligibleError } from '@/utils/errors'
import type { UiErrorInfo, UiMessage } from '@/types/ui'
import type { Citation } from '@/api/types'
import CitationDrawer from './CitationDrawer.vue'
import Composer from './Composer.vue'
import MessageItem from './MessageItem.vue'

const emit = defineEmits<{ (e: 'open-login'): void }>()
const store = useConversationsStore()

const SAMPLES = [
  'RAG 评估为什么必须先测检索再测生成？',
  'BM25 的 k1 参数默认值是多少？',
  '父子索引检索到多个子块后会怎么处理？',
  'wrap_model_call 在什么时候执行？',
]

/* ------------------------------ 限流倒计时 ------------------------------ */
const now = ref(Date.now())
let rateTimer: ReturnType<typeof setInterval> | null = null

const rateLimitRemaining = computed(() => {
  const limit = store.rateLimit
  if (!limit) return 0
  return Math.max(0, Math.ceil((limit.until - now.value) / 1000))
})

function stopRateTimer(): void {
  if (rateTimer) {
    clearInterval(rateTimer)
    rateTimer = null
  }
}

function startRateTimer(): void {
  if (rateTimer) return
  rateTimer = setInterval(() => {
    now.value = Date.now()
    if (!store.rateLimit || now.value >= store.rateLimit.until) {
      stopRateTimer()
      store.clearRateLimit()
    }
  }, 500)
}

watch(
  () => store.rateLimit?.until ?? 0,
  (until) => {
    now.value = Date.now()
    if (until > Date.now()) startRateTimer()
    else stopRateTimer()
  },
  { immediate: true },
)

onBeforeUnmount(stopRateTimer)

const rateLimitDescription = computed(() => {
  const limit = store.rateLimit
  if (!limit) return ''
  const parts = [limit.message]
  if (limit.requestId) parts.push(`request_id：${limit.requestId}`)
  return parts.join(' · ')
})

/* ------------------------------ 发送/停止 ------------------------------ */
const draft = ref('')

const composerDisabled = computed(
  () => store.authRequired || store.loadingList || store.loadingDetail,
)

const canSample = computed(
  () =>
    store.initialized &&
    !store.sending &&
    !store.authRequired &&
    !store.loadingList &&
    !store.loadingDetail &&
    rateLimitRemaining.value === 0,
)

async function sendSample(text: string): Promise<void> {
  if (!canSample.value) return
  stickToBottom = true
  await store.ask(text)
}

async function handleSubmit(text: string): Promise<void> {
  const question = text.trim()
  if (!question) return
  if (store.sending || store.authRequired || rateLimitRemaining.value > 0) return
  stickToBottom = true
  await store.ask(question)
}

function handleStop(): void {
  store.cancelAsk()
}

function handleRetry(messageId: string): void {
  void store.retryMessage(messageId)
}

function handleRetryLegacy(messageId: string): void {
  void store.retryWithLegacy(messageId)
}

function retryListOrInitialize(): void {
  void store.initialize()
}

function retryDetail(): void {
  void store.retryLoadActive()
}

function retryConversations(): void {
  store.disableCompatMode()
  void store.initialize()
}

/* ------------------------------ 错误提示 ------------------------------ */
interface ErrorAlertItem {
  key: string
  title: string
  code: string
  description: string
  compat: boolean
  closable: boolean
  retry: (() => void) | null
  dismiss: (() => void) | null
}

function describeError(info: UiErrorInfo): string {
  const parts = [info.message]
  if (info.hint) parts.push(`提示：${info.hint}`)
  if (info.requestId) parts.push(`request_id：${info.requestId}`)
  return parts.join(' · ')
}

const errorAlerts = computed<ErrorAlertItem[]>(() => {
  const alerts: ErrorAlertItem[] = []
  if (store.listError) {
    alerts.push({
      key: 'list-error',
      title: '加载会话失败',
      code: store.listError.code,
      description: describeError(store.listError),
      compat: isCompatEligibleError(store.listError),
      closable: true,
      retry: retryListOrInitialize,
      dismiss: () => store.clearListError(),
    })
  }
  if (store.detailError) {
    alerts.push({
      key: 'detail-error',
      title: '会话加载失败',
      code: store.detailError.code,
      description: describeError(store.detailError),
      compat: isCompatEligibleError(store.detailError),
      closable: true,
      retry: retryDetail,
      dismiss: () => store.clearDetailError(),
    })
  }
  if (store.actionError) {
    alerts.push({
      key: 'action-error',
      title: '操作失败',
      code: store.actionError.code,
      description: describeError(store.actionError),
      compat: isCompatEligibleError(store.actionError),
      closable: true,
      retry: null,
      dismiss: () => store.clearActionError(),
    })
  }
  return alerts
})

/* ------------------------------ 气泡消息 ------------------------------ */
const bubbleListRef = ref<BubbleListRef | null>(null)
let stickToBottom = true

function scrollBoxElement(): HTMLElement | null {
  const instance = bubbleListRef.value
  if (!instance) return null
  const box = instance.scrollBoxNativeElement as unknown
  if (typeof HTMLElement !== 'undefined' && box instanceof HTMLElement) return box
  const maybeRef = box as { value?: unknown } | null
  if (maybeRef && typeof maybeRef === 'object' && maybeRef.value instanceof HTMLElement) {
    return maybeRef.value
  }
  return null
}

function scrollToBottom(behavior: ScrollBehavior = 'auto'): void {
  const box = scrollBoxElement()
  if (!box) return
  box.scrollTo({ top: box.scrollHeight, behavior })
}

function handleBubbleScroll(event: Event): void {
  const box = event.currentTarget as HTMLElement | null
  if (!box) return
  stickToBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 90
}

watch(
  () => store.activeId,
  () => {
    stickToBottom = true
  },
)

watch(
  () => store.loadingDetail,
  async (loading) => {
    if (!loading) {
      stickToBottom = true
      await nextTick()
      scrollToBottom('auto')
    }
  },
)

watch(
  () => {
    const list = store.messages
    const last = list[list.length - 1]
    return [list.length, last?.content.length ?? 0, last?.status ?? ''] as const
  },
  async () => {
    if (!stickToBottom) return
    await nextTick()
    scrollToBottom('auto')
  },
  { flush: 'post' },
)
const assistantAvatar = h(
  'span',
  { class: 'assistant-avatar', 'aria-hidden': 'true' },
  '✦',
)

const bubbleItems = computed<BubbleItemType[]>(() =>
  store.messages.map((message) => {
    if (message.role === 'user') {
      const item: BubbleItemType = {
        key: message.id,
        role: 'user',
        placement: 'end',
        variant: 'filled',
        shape: 'default',
        content: message.content,
        typing: false,
        extraInfo: { message },
        styles: {
          root: { paddingInlineStart: '12%' },
        },
      }
      return item
    }
    const item: BubbleItemType = {
      key: message.id,
      role: 'assistant',
      placement: 'start',
      variant: 'borderless',
      content: message.content || ' ',
      typing: false,
      avatar: () => assistantAvatar,
      classNames: { root: 'assistant-bubble', content: 'assistant-bubble-content' },
      extraInfo: { message },
      styles: {
        root: { paddingInlineEnd: 0, width: '100%' },
      },
    }
    return item
  }),
)

function messageOf(item: BubbleItemType): UiMessage {
  return (item.extraInfo as { message: UiMessage }).message
}

/* ------------------------------ 引用详情抽屉 ------------------------------ */
const selectedCitation = ref<{ citation: Citation; index: number } | null>(null)

function handleSelectCitation(payload: { citation: Citation; index: number }): void {
  selectedCitation.value = payload
}
</script>

<template>
  <main class="chat-panel">
    <div class="chat-body">
      <div class="chat-stage">
        <div v-if="store.loadingDetail" class="state-center" role="status" aria-live="polite">
          <span class="spinner" aria-hidden="true"></span>
          <span>正在加载会话历史…</span>
        </div>
        <template v-else>
          <div v-if="errorAlerts.length || store.compatMode" class="chat-alerts">
            <Alert
              v-for="alert in errorAlerts"
              :key="alert.key"
              type="error"
              show-icon
              :closable="alert.closable"
              :message="`${alert.title}（${alert.code}）`"
              :description="alert.description"
              @close="alert.dismiss?.()"
            >
              <template #action>
                <div class="alert-actions">
                  <Button v-if="alert.retry" size="small" @click="alert.retry()">重试</Button>
                  <Button
                    v-if="alert.compat"
                    size="small"
                    type="primary"
                    ghost
                    @click="store.enableCompatMode()"
                  >
                    兼容模式继续
                  </Button>
                </div>
              </template>
            </Alert>
            <Alert
              v-if="store.compatMode"
              type="info"
              show-icon
              closable
              message="兼容模式（POST /ask/stream）"
              @close="store.disableCompatMode()"
            >
              <template #description>
                <div class="compat-desc">
                  <span>
                    当前使用旧接口回答：本轮不会写入会话历史，也不会获得会话 ID。会话接口恢复后请点击右侧按钮切回会话模式。
                  </span>
                  <Button size="small" @click="retryConversations">重试会话服务</Button>
                </div>
              </template>
            </Alert>
          </div>

          <div v-if="!store.messages.length" class="welcome-host">
            <section class="welcome">
              <div class="welcome-mark" aria-hidden="true">
                <svg viewBox="0 0 64 64" width="58" height="58" fill="none">
                  <rect width="64" height="64" rx="18" fill="#ECEFFA" />
                  <circle cx="32" cy="32" r="18" stroke="#3B4B9E" stroke-width="2" stroke-opacity="0.55" />
                  <path d="M42.5 21.5 35.4 35.4 21.5 42.5 28.6 28.6Z" fill="#3B4B9E" />
                  <circle cx="32" cy="32" r="2.6" fill="#ECEFFA" />
                </svg>
              </div>
              <h2>问点什么，从你的学习笔记里找答案</h2>
              <p class="welcome-lede">
                问题先经路由判断类型，学习类问题会检索笔记、评估证据是否足够，再基于有据事实作答并附引用；证据不足时会明确拒答，不编造。
              </p>
              <div class="sample-list">
                <button
                  v-for="sample in SAMPLES"
                  :key="sample"
                  type="button"
                  class="sample-chip"
                  :disabled="!canSample"
                  @click="sendSample(sample)"
                >
                  {{ sample }}
                </button>
              </div>
              <p class="welcome-foot">
                知识库：<code>notes/*.md</code> · 流式阶段进度、证据门结果与引用来源会实时展示
              </p>
            </section>
          </div>

          <div v-else class="messages-host">
            <Bubble.List
              ref="bubbleListRef"
              :items="bubbleItems"
              class="chat-bubble-list"
              :auto-scroll="false"
              :on-scroll="handleBubbleScroll"
            >
              <template #content="{ item }">
                <div v-if="item.role === 'user'" class="user-text">
                  {{ messageOf(item).content }}
                </div>
                <MessageItem
                  v-else
                  :message="messageOf(item)"
                  :sending="store.sending"
                  :rate-limit-remaining="rateLimitRemaining"
                  @retry="handleRetry(messageOf(item).id)"
                  @retry-legacy="handleRetryLegacy(messageOf(item).id)"
                  @select-citation="handleSelectCitation"
                />
              </template>
            </Bubble.List>
          </div>
        </template>
      </div>
    </div>

    <div class="composer-wrap">
      <div class="composer-inner">
        <Alert
          v-if="rateLimitRemaining > 0 && store.rateLimit"
          class="rate-alert"
          type="warning"
          show-icon
          :message="`请求过于频繁（${store.rateLimit.code}），请在 ${rateLimitRemaining} 秒后重试`"
          :description="rateLimitDescription"
        />
        <Alert
          v-if="store.authRequired"
          class="auth-alert"
          type="info"
          show-icon
          message="需要登录后继续使用"
          :description="store.authMessage ?? '请登录管理员账号后重试。'"
        >
          <template #action>
            <Button size="small" type="primary" @click="emit('open-login')">登录</Button>
          </template>
        </Alert>
        <Composer
          v-model="draft"
          :sending="store.sending"
          :disabled="composerDisabled"
          :rate-limit-remaining="rateLimitRemaining"
          @submit="handleSubmit"
          @stop="handleStop"
        />
        <div class="composer-hint">
          <span>Enter 发送 · Shift+Enter 换行</span>
          <span>回答仅基于 notes/ 学习笔记，证据不足会明确拒答</span>
        </div>
      </div>
    </div>

    <CitationDrawer
      :citation="selectedCitation?.citation ?? null"
      :index="selectedCitation?.index ?? 0"
      @close="selectedCitation = null"
    />
  </main>
</template>
