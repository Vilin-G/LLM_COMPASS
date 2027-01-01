<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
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

const store = useConversationsStore()

const GUIDE_QUESTIONS = [
  {
    tag: '检索算法 · BM25',
    question: 'BM25 的 b 参数默认值是多少？它控制什么？',
  },
  {
    tag: '检索算法 · RRF',
    question: 'RRF 为什么只按名次融合，而不用原始分数？',
  },
  {
    tag: 'RAG 评估',
    question: 'RAG 评估为什么必须先测检索再测生成？',
  },
  {
    tag: '向量库 · Chroma',
    question: 'Chroma 的 HNSW 索引是做什么的？',
  },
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
const composerRef = ref<InstanceType<typeof Composer> | null>(null)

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

function focusComposer(): void {
  composerRef.value?.focus()
}

function handleRetry(messageId: string): void {
  void store.retryMessage(messageId)
}

function handleRetryLegacy(messageId: string): void {
  void store.retryWithLegacy(messageId)
}

function handleReask(message: UiMessage): void {
  const question = message.question?.trim()
  if (!question) return
  if (message.status === 'error' || message.status === 'cancelled' || message.legacy) {
    void store.retryMessage(message.id)
    return
  }
  stickToBottom = true
  void store.ask(question)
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
      if (store.activeId) void store.loadMyFeedback()
    }
  },
  { immediate: true },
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

const bubbleItems = computed<BubbleItemType[]>(() =>
  store.messages.map((message) => {
    const isUser = message.role === 'user'
    const item: BubbleItemType = {
      key: message.id,
      role: isUser ? 'user' : 'assistant',
      placement: isUser ? 'end' : 'start',
      variant: 'borderless',
      shape: 'default',
      content: isUser ? message.content : message.content || ' ',
      typing: false,
      extraInfo: { message },
      classNames: {
        root: isUser ? 'user-bubble' : 'assistant-bubble',
        content: isUser ? 'user-bubble-content' : 'assistant-bubble-content',
      },
      styles: isUser
        ? { root: { paddingInlineStart: '14%' } }
        : { root: { paddingInlineEnd: 0, width: '100%' } },
    }
    return item
  }),
)

function messageOf(item: BubbleItemType): UiMessage {
  return (item.extraInfo as { message: UiMessage }).message
}

/* ------------------------------ 出处阅读抽屉 ------------------------------ */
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
          <span>正在翻开这页会话记录…</span>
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
              class="compat-alert"
              message="兼容模式（POST /ask/stream）"
              @close="store.disableCompatMode()"
            >
              <template #description>
                <div class="compat-desc">
                  <span>
                    当前使用旧版单轮接口：本轮不会写入会话历史，也不会获得会话 ID 与多轮上下文。会话接口恢复后请切回会话模式。
                  </span>
                  <Button size="small" @click="retryConversations">切回会话模式</Button>
                </div>
              </template>
            </Alert>
          </div>

          <div v-if="!store.messages.length" class="welcome-host">
            <section class="welcome-cover">
              <div class="welcome-art" aria-hidden="true">
                <svg viewBox="0 0 96 96" width="88" height="88" fill="none">
                  <circle cx="48" cy="48" r="44" fill="#F1EADF" />
                  <circle cx="48" cy="48" r="33" stroke="#D9CDBA" stroke-width="1.2" stroke-dasharray="3 5" />
                  <path
                    d="M24 34c8-2.3 15.3-.7 24 3.6 8.7-4.3 16-5.9 24-3.6v27.4c-8-2.3-15.3-.7-24 3.6-8.7-4.3-16-5.9-24-3.6V34Z"
                    fill="#FFFDF9"
                    stroke="#0F766E"
                    stroke-width="1.6"
                    stroke-linejoin="round"
                  />
                  <path d="M48 37.8v27" stroke="#0F766E" stroke-width="1.5" stroke-linecap="round" />
                  <path d="M31 41.5c4 .1 7.8 1.2 11.5 3.3M31 47.5c4 .1 7.8 1.2 11.5 3.3M53.5 44.8c3.7-2.1 7.5-3.2 11.5-3.3M53.5 50.8c3.7-2.1 7.5-3.2 11.5-3.3" stroke="#B7A994" stroke-width="1.2" stroke-linecap="round" />
                  <circle cx="66" cy="34" r="11" fill="#0F766E" />
                  <circle cx="66" cy="34" r="6.2" stroke="#FAF8F4" stroke-width="1.2" />
                  <path d="m69.8 30.2-2.4 4.6-4.2 1.9 2.4-4.6 4.2-1.9Z" fill="#F5D9A8" />
                </svg>
              </div>
              <p class="welcome-eyebrow">EVIDENCE NOTEBOOK · 知识证据书房</p>
              <h2 class="welcome-title">翻开你的学习笔记，问一个有据可查的问题</h2>
              <p class="welcome-lede">
                回答只依据 <code>notes/</code> 学习笔记：先检索片段、再核对证据，有据才答并附上引用书签；证据不足时会温和拒答，不编造。
              </p>
              <div class="guide-grid">
                <button
                  v-for="(sample, index) in GUIDE_QUESTIONS"
                  :key="sample.question"
                  type="button"
                  class="guide-card"
                  :disabled="!canSample"
                  @click="sendSample(sample.question)"
                >
                  <span class="guide-card-top">
                    <span class="guide-tag">{{ sample.tag }}</span>
                    <span class="guide-index">0{{ index + 1 }}</span>
                  </span>
                  <span class="guide-question">{{ sample.question }}</span>
                  <span class="guide-cta">
                    在笔记中查证
                    <svg viewBox="0 0 16 16" width="12" height="12" fill="none" aria-hidden="true">
                      <path d="M3 8h9M8.6 4.2 12.4 8l-3.8 3.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                  </span>
                </button>
              </div>
              <p class="welcome-foot">
                知识库 <code>notes/*.md</code> · 回答附可点开的来源书签，生成过程按真实阶段点亮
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
                <div v-if="item.role === 'user'" class="user-bubble-card">
                  {{ messageOf(item).content }}
                </div>
                <MessageItem
                  v-else
                  :message="messageOf(item)"
                  :sending="store.sending"
                  :rate-limit-remaining="rateLimitRemaining"
                  @retry="handleRetry(messageOf(item).id)"
                  @retry-legacy="handleRetryLegacy(messageOf(item).id)"
                  @reask="handleReask(messageOf(item))"
                  @focus-composer="focusComposer"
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
        <Composer
          ref="composerRef"
          v-model="draft"
          :sending="store.sending"
          :disabled="composerDisabled"
          :rate-limit-remaining="rateLimitRemaining"
          @submit="handleSubmit"
          @stop="handleStop"
        />
        <div class="composer-foot-note">
          <span>回答仅基于 notes/ 学习笔记，证据不足会明确拒答</span>
          <span class="composer-foot-mark">LLM Compass · 知识证据书房</span>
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
