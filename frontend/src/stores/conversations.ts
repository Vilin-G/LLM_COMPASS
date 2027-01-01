/**
 * 会话 + 提问流式状态（Pinia setup store）。
 *
 * 职责：
 * - 会话列表 / 当前会话 / 历史消息（GET /conversations/{id} 回显引用与 outcome）；
 * - 新建、重命名、删除、切换（全部调用契约 REST，并处理 401 / 429）；
 * - 会话内提问（POST /conversations/{id}/ask SSE）：阶段、token、final、error、取消、重试；
 * - 兼容模式：仅用户显式选择时才调用 POST /ask/stream，且明确标记“不入库”；
 * - 登录（POST /login，Cookie 会话）/ 退出（POST /logout）与公开健康状态 /livez + /readyz。
 *
 * 所有 SSE 字段解析都在 api/sse.ts，这里只消费归一化后的 SseEvent。
 */
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import type {
  AuthRole,
  ConversationMessage,
  ConversationSummary,
  FeedbackEntry,
  FeedbackRating,
  FeedbackReason,
  HealthInfo,
} from '@/api/types'
import {
  asNumber,
  asRecord,
  asString,
  asStringArray,
  normalizeCitations,
  normalizeFactJudgments,
} from '@/api/normalize'
import * as conversationsApi from '@/api/conversations'
import * as rolesApi from '@/api/roles'
import {
  askConversationStream,
  askLegacyStream,
  type SseErrorEvent,
  type SseFinalEvent,
  type StreamHandlers,
} from '@/api/sse'
import { ApiError } from '@/api/http'
import {
  isAuthErrorInfo,
  isRateLimitInfo,
  isAbortError,
  toUiError,
} from '@/utils/errors'
import { isRefusalCode } from '@/utils/outcome'
import {
  abortActiveStages,
  applyStageEvent,
  failActiveStages,
  finishActiveStages,
  stagesFromMetadata,
} from '@/utils/stages'
import type { RateLimitState, UiErrorInfo, UiMessage } from '@/types/ui'

function sortByUpdatedDesc(list: ConversationSummary[]): ConversationSummary[] {
  return list.sort(
    (a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0),
  )
}

function historyToUiMessage(
  message: ConversationMessage,
  previousQuestion: string | null = null,
): UiMessage {
  const meta = message.metadata ?? {}
  const partialGeneration = asRecord(meta.partial_generation)
  const partialMode =
    message.partial_mode ??
    asString(meta.partial_mode) ??
    (partialGeneration ? asString(partialGeneration.mode) : null)
  const citations = normalizeCitations(
    message.citations && message.citations.length > 0
      ? message.citations
      : (meta.citations ?? meta.sources ?? meta.references),
  )
  const route = asString(meta.route)
  const grade = asString(meta.grade)
  return {
    id: message.id || `history-${message.role}`,
    serverId: message.id || null,
    role: message.role === 'user' ? 'user' : 'assistant',
    content: message.content ?? '',
    createdAt: message.created_at || new Date().toISOString(),
    status: 'done',
    outcome: message.outcome ?? asString(meta.outcome) ?? null,
    code: message.code ?? asString(meta.code) ?? null,
    partialMode,
    route,
    grade,
    answerability: asString(meta.answerability) ?? null,
    evidenceCoverage: asNumber(meta.evidence_coverage) ?? null,
    evidenceGaps: asStringArray(meta.evidence_gaps),
    decisionReason: asString(meta.decision_reason) ?? null,
    factJudgments: normalizeFactJudgments(meta.fact_judgments),
    partialGeneration,
    retrievedCount: asNumber(meta.retrieved_count) ?? null,
    streamMode: asString(meta.stream_mode) ?? null,
    citations,
    stages: stagesFromMetadata(meta),
    requestId: asString(meta.request_id) ?? null,
    timing: asRecord(meta.timing) ?? null,
    question:
      message.role === 'assistant'
        ? (previousQuestion ?? asString(meta.question) ?? null)
        : null,
    error: null,
  }
}

export const useConversationsStore = defineStore('conversations', () => {
  /* ------------------------------ state ------------------------------ */
  const conversations = ref<ConversationSummary[]>([])
  const activeId = ref<string | null>(null)
  const messages = ref<UiMessage[]>([])

  const loadingList = ref(false)
  const loadingDetail = ref(false)
  const creating = ref(false)
  const sending = ref(false)
  const initialized = ref(false)

  const listError = ref<UiErrorInfo | null>(null)
  const detailError = ref<UiErrorInfo | null>(null)
  const actionError = ref<UiErrorInfo | null>(null)

  const rateLimit = ref<RateLimitState | null>(null)
  const authRequired = ref(false)
  const authEnforced = ref(false)
  const authenticated = ref(false)
  const username = ref<string | null>(null)
  const role = ref<AuthRole | null>(null)
  const subjectId = ref<string | null>(null)
  const guestAccessEnabled = ref(false)
  const feedbackMap = ref<Record<string, FeedbackEntry>>({})
  const authMessage = ref<string | null>(null)
  const compatMode = ref(false)
  const booting = ref(true)
  const authStatusLoaded = ref(false)
  const health = ref<HealthInfo>({
    status: 'unknown',
    live: false,
    ready: false,
    checkedAt: 0,
    chunkCount: null,
    retrievalMode: null,
  })

  /* --------------------- 每个 store 实例私有的运行态 --------------------- */
  let runSeq = 0
  let currentRunId = 0
  let activeAbort: AbortController | null = null
  let detailSeq = 0
  let localSeq = 0
  let initializing = false
  let askDispatchLock = false
  let feedbackLoaded = false
  const pendingAuthQuestion = ref<string | null>(null)

  const activeConversation = computed(
    () => conversations.value.find((item) => item.id === activeId.value) ?? null,
  )
  const hasMessages = computed(() => messages.value.length > 0)

  function nextId(prefix: string): string {
    localSeq += 1
    return `${prefix}-local-${Date.now()}-${localSeq}`
  }

  /* ------------------------------ 错误/限流/认证 ------------------------------ */

  function setRateLimit(info: {
    code?: string | null
    message?: string | null
    requestId?: string | null
    retryAfterSeconds?: number | null
  }): void {
    const code = info.code || 'REQUEST_RATE_LIMITED'
    const rawSeconds =
      typeof info.retryAfterSeconds === 'number' && Number.isFinite(info.retryAfterSeconds)
        ? info.retryAfterSeconds
        : 10
    const seconds = Math.min(Math.max(Math.ceil(rawSeconds), 1), 3600)
    rateLimit.value = {
      code,
      message: info.message || '请求过于频繁，请稍后再试',
      requestId: info.requestId ?? null,
      until: Date.now() + seconds * 1000,
      retryAfterSeconds: seconds,
    }
  }

  function clearRateLimit(): void {
    rateLimit.value = null
  }

  function clearActionError(): void {
    actionError.value = null
  }

  function clearListError(): void {
    listError.value = null
  }

  function clearDetailError(): void {
    detailError.value = null
  }

  function isRateLimitedNow(): boolean {
    return !!rateLimit.value && rateLimit.value.until > Date.now()
  }

  function canSendNow(): boolean {
    return !sending.value && !authRequired.value && !isRateLimitedNow()
  }

  function applyErrorEffects(err: unknown): void {
    const info = toUiError(err)
    if (isAuthErrorInfo(info)) {
      authRequired.value = true
      authEnforced.value = true
      authenticated.value = false
      username.value = null
      role.value = null
      subjectId.value = null
      feedbackMap.value = {}
      feedbackLoaded = false
      authMessage.value = info.message || '需要登录后访问'
    }
    if (isRateLimitInfo(info)) {
      setRateLimit(info)
    }
  }

  /* ------------------------------ 列表辅助 ------------------------------ */

  function upsertSummary(summary: ConversationSummary, moveToTop = false): void {
    const index = conversations.value.findIndex((item) => item.id === summary.id)
    if (index >= 0) {
      const existing = conversations.value[index]!
      existing.title = summary.title || existing.title
      existing.created_at = summary.created_at || existing.created_at
      existing.updated_at = summary.updated_at || existing.updated_at
      existing.message_count = summary.message_count ?? existing.message_count
    } else {
      conversations.value.push({ ...summary })
    }
    if (moveToTop) {
      const indexNow = conversations.value.findIndex((item) => item.id === summary.id)
      if (indexNow > 0) {
        const [item] = conversations.value.splice(indexNow, 1)
        if (item) conversations.value.unshift(item)
      }
    }
    sortByUpdatedDesc(conversations.value)
  }

  function touchConversation(conversationId: string): void {
    const summary = conversations.value.find((item) => item.id === conversationId)
    if (!summary) return
    summary.updated_at = new Date().toISOString()
    summary.message_count = (summary.message_count || 0) + 2
    sortByUpdatedDesc(conversations.value)
  }

  function deriveConversationTitle(question: string): string {
    const normalized = question.replace(/\s+/g, ' ').trim()
    if (!normalized) return '新对话'
    return normalized.length > 24 ? `${normalized.slice(0, 24)}…` : normalized
  }

  /**
   * 后端约定：提问不会自动改会话标题（保持“新对话”直到前端 PATCH）。
   * 首问落库后若标题仍为默认值，前端尽力 PATCH 一个由问题派生的标题；失败不影响问答。
   */
  async function autoTitleConversation(conversationId: string, question: string): Promise<void> {
    const title = deriveConversationTitle(question)
    if (!title || title === '新对话') return
    try {
      const updated = await conversationsApi.renameConversation(conversationId, title)
      const summary = conversations.value.find((item) => item.id === conversationId)
      if (summary) summary.title = updated.title || title
    } catch {
      // 自动标题是增强项：静默失败，不打断本轮回答与会话可用性。
    }
  }

  function maybeAutoTitle(conversationId: string, question: string): void {
    const summary = conversations.value.find((item) => item.id === conversationId)
    if (!summary) return
    const title = (summary.title || '').trim()
    if ((title === '' || title === '新对话') && (summary.message_count || 0) === 0) {
      void autoTitleConversation(conversationId, question)
    }
  }

  function resetWorkspace(): void {
    conversations.value = []
    activeId.value = null
    messages.value = []
    feedbackMap.value = {}
    feedbackLoaded = false
    loadingList.value = false
    loadingDetail.value = false
    creating.value = false
    listError.value = null
    detailError.value = null
    actionError.value = null
    compatMode.value = false
    initialized.value = false
    detailSeq += 1
  }

  /* ------------------------------ 列表/详情 ------------------------------ */

  async function fetchConversations(options: { silent?: boolean } = {}): Promise<boolean> {
    if (!options.silent) loadingList.value = true
    listError.value = null
    try {
      const list = await conversationsApi.listConversations()
      conversations.value = sortByUpdatedDesc(list.slice())
      return true
    } catch (err) {
      applyErrorEffects(err)
      const info = toUiError(err)
      if (!isAuthErrorInfo(info) && !isRateLimitInfo(info)) {
        listError.value = info
      }
      return false
    } finally {
      if (!options.silent) loadingList.value = false
    }
  }

  async function createConversationOrThrow(title?: string): Promise<ConversationSummary> {
    const created = await conversationsApi.createConversation(title)
    upsertSummary(created, true)
    activeId.value = created.id
    messages.value = []
    detailError.value = null
    detailSeq += 1
    loadingDetail.value = false
    return created
  }

  async function ensureConversationOrThrow(): Promise<string> {
    if (activeId.value) return activeId.value
    const created = await createConversationOrThrow()
    return created.id
  }

  async function createConversation(
    title?: string,
  ): Promise<ConversationSummary | null> {
    if (sending.value) cancelAsk()
    creating.value = true
    actionError.value = null
    try {
      const created = await createConversationOrThrow(title)
      compatMode.value = false
      listError.value = null
      return created
    } catch (err) {
      applyErrorEffects(err)
      const info = toUiError(err)
      if (!isAuthErrorInfo(info) && !isRateLimitInfo(info)) {
        actionError.value = info
      }
      return null
    } finally {
      creating.value = false
    }
  }

  async function newConversation(): Promise<ConversationSummary | null> {
    if (creating.value) return null
    if (sending.value) cancelAsk()
    return createConversation()
  }

  async function selectConversation(
    id: string,
    options: { force?: boolean } = {},
  ): Promise<boolean> {
    if (!options.force && id === activeId.value && !detailError.value && !loadingDetail.value) {
      return true
    }
    if (sending.value) cancelAsk()
    const seq = ++detailSeq
    activeId.value = id
    messages.value = []
    detailError.value = null
    loadingDetail.value = true
    try {
      const detail = await conversationsApi.getConversation(id)
      if (seq !== detailSeq || activeId.value !== id) return false
      let previousQuestion: string | null = null
      messages.value = detail.messages.map((item) => {
        const mapped = historyToUiMessage(item, previousQuestion)
        if (item.role === 'user') previousQuestion = item.content
        return mapped
      })
      const summary = conversations.value.find((item) => item.id === id)
      if (summary) {
        summary.title = detail.title || summary.title
        if (detail.created_at) summary.created_at = detail.created_at
        if (detail.updated_at) summary.updated_at = detail.updated_at
        summary.message_count = detail.messages.length
      }
      return true
    } catch (err) {
      if (seq !== detailSeq || activeId.value !== id) return false
      applyErrorEffects(err)
      const info = toUiError(err)
      if (info.code === 'CONVERSATION_NOT_FOUND') {
        conversations.value = conversations.value.filter((item) => item.id !== id)
        activeId.value = null
        messages.value = []
        detailError.value = {
          ...info,
          message: info.message || '会话不存在或已被删除',
        }
      } else {
        detailError.value = info
      }
      return false
    } finally {
      if (seq === detailSeq) loadingDetail.value = false
    }
  }

  async function retryLoadActive(): Promise<void> {
    if (activeId.value) {
      await selectConversation(activeId.value, { force: true })
      return
    }
    detailError.value = null
    await initialize()
  }

  async function renameConversation(id: string, rawTitle: string): Promise<boolean> {
    const title = rawTitle.trim()
    if (title.length < 1 || title.length > 80) {
      actionError.value = {
        code: 'INVALID_PARAMETER',
        message: '标题长度需在 1~80 个字符之间',
      }
      return false
    }
    actionError.value = null
    try {
      const updated = await conversationsApi.renameConversation(id, title)
      const item = conversations.value.find((entry) => entry.id === id)
      if (item) {
        item.title = updated.title || title
        item.created_at = updated.created_at || item.created_at
        item.updated_at = updated.updated_at || new Date().toISOString()
        item.message_count = updated.message_count ?? item.message_count
        sortByUpdatedDesc(conversations.value)
      }
      return true
    } catch (err) {
      applyErrorEffects(err)
      actionError.value = toUiError(err)
      return false
    }
  }

  async function deleteConversation(id: string): Promise<boolean> {
    if (sending.value && activeId.value === id) cancelAsk()
    actionError.value = null
    try {
      await conversationsApi.deleteConversation(id)
      conversations.value = conversations.value.filter((item) => item.id !== id)
      if (activeId.value === id) {
        detailSeq += 1
        activeId.value = null
        messages.value = []
        detailError.value = null
        loadingDetail.value = false
        const next = conversations.value[0]
        if (next) await selectConversation(next.id, { force: true })
      }
      return true
    } catch (err) {
      applyErrorEffects(err)
      actionError.value = toUiError(err)
      return false
    }
  }

  async function initialize(): Promise<void> {
    if (initializing) return
    initializing = true
    try {
      const ok = await fetchConversations()
      if (!ok) {
        initialized.value = true
        return
      }
      if (conversations.value.length === 0) {
        await createConversation()
      } else {
        const target =
          activeId.value && conversations.value.some((item) => item.id === activeId.value)
            ? activeId.value
            : conversations.value[0]!.id
        await selectConversation(target, { force: true })
      }
      initialized.value = true
    } finally {
      initializing = false
    }
  }

  /* ------------------------------ 提问/流式 ------------------------------ */

  function makeUserMessage(question: string): UiMessage {
    return {
      id: nextId('user'),
      role: 'user',
      content: question,
      createdAt: new Date().toISOString(),
      status: 'done',
      citations: [],
      stages: [],
    }
  }

  function makeAssistantMessage(question: string, legacy: boolean): UiMessage {
    return {
      id: nextId('assistant'),
      role: 'assistant',
      content: '',
      createdAt: new Date().toISOString(),
      status: 'streaming',
      citations: [],
      stages: [],
      question,
      legacy: legacy || undefined,
      error: null,
    }
  }

  function applyFinalToMessage(target: UiMessage, final: SseFinalEvent): void {
    if (typeof final.answer === 'string') {
      if (final.answer.length > 0 || target.content.length === 0) {
        target.content = final.answer
      }
    }
    target.outcome = final.outcome ?? target.outcome ?? null
    target.code = final.code ?? target.code ?? null
    target.partialMode = final.partialMode ?? target.partialMode ?? null
    target.partialGeneration = final.partialGeneration ?? target.partialGeneration ?? null
    target.route = final.route ?? target.route ?? null
    target.grade = final.grade ?? target.grade ?? null
    target.answerability = final.answerability ?? target.answerability ?? null
    target.evidenceCoverage = final.evidenceCoverage ?? target.evidenceCoverage ?? null
    if (final.evidenceGaps.length > 0) {
      target.evidenceGaps = final.evidenceGaps
    }
    if (final.decisionReason) {
      target.decisionReason = final.decisionReason
    }
    if (final.factJudgments.length > 0) {
      target.factJudgments = final.factJudgments
    }
    if (final.retrievedCount !== null) {
      target.retrievedCount = final.retrievedCount
    }
    if (final.streamMode) {
      target.streamMode = final.streamMode
    }
    if (final.citations.length > 0) {
      target.citations = final.citations
    }
    target.requestId = final.requestId ?? target.requestId ?? null
    if (final.conversationId) target.conversationId = final.conversationId
    if (final.userMessageId) target.userMessageId = final.userMessageId
    if (final.assistantMessageId) {
      target.assistantMessageId = final.assistantMessageId
      target.serverId = final.assistantMessageId
    }
    target.timing = final.timing ?? target.timing ?? null
    target.stages = finishActiveStages(target.stages)
    target.status = 'done'
    target.error = null
  }

  function applyStreamErrorToMessage(target: UiMessage, error: SseErrorEvent): void {
    target.requestId = error.requestId ?? target.requestId ?? null
    if (isRefusalCode(error.code)) {
      // 语义拒答即使以 error 事件到达，也按中性拒答展示，不渲染成系统报错。
      if (!target.content && error.message) target.content = error.message
      target.outcome = 'no_answer'
      target.code = error.code
      target.error = null
      target.stages = finishActiveStages(target.stages)
      target.status = 'done'
      return
    }
    target.status = 'error'
    target.error = {
      code: error.code,
      message: error.message,
      hint: error.hint,
      requestId: error.requestId,
      retryable: error.retryable,
      retryAfterSeconds: error.retryAfterSeconds,
      details: error.details,
    }
    // 后端约定：流内错误不落库，前端丢弃本轮乐观文本（已发出的 token 不可作为最终答案）。
    target.content = ''
    target.stages = failActiveStages(target.stages)
    if (isAuthErrorInfo({ code: error.code, status: null })) {
      authRequired.value = true
      authEnforced.value = true
      authenticated.value = false
      username.value = null
      authMessage.value = error.message || '需要登录后访问'
      if (target.question) pendingAuthQuestion.value = target.question
    }
    if (
      isRateLimitInfo({
        code: error.code,
        status: null,
        retryAfterSeconds: error.retryAfterSeconds,
      })
    ) {
      setRateLimit({
        code: error.code,
        message: error.message,
        requestId: error.requestId,
        retryAfterSeconds: error.retryAfterSeconds,
      })
    }
  }

  function applyApiErrorToMessage(target: UiMessage, err: unknown): void {
    const info = toUiError(err)
    target.status = 'error'
    target.error = info
    target.requestId = info.requestId ?? target.requestId ?? null
    target.stages = failActiveStages(target.stages)
    applyErrorEffects(err)
    if (isAuthErrorInfo(info) && target.question) {
      // 登录成功后自动重试这一轮（登录弹窗内调用 /login 后“重试”的语义）。
      pendingAuthQuestion.value = target.question
    }
  }

  async function executeAsk(question: string, forceLegacy: boolean): Promise<void> {
    const useLegacy = forceLegacy || compatMode.value
    if (!useLegacy && authRequired.value) return

    let conversationId: string | null = null
    if (!useLegacy) {
      try {
        conversationId = await ensureConversationOrThrow()
      } catch (err) {
        // 创建/确保会话失败：给出明确错误，绝不静默改走 /ask/stream 丢失会话 ID。
        messages.value.push(makeUserMessage(question), makeAssistantMessage(question, false))
        const assistantEntry = messages.value[messages.value.length - 1] as UiMessage
        applyApiErrorToMessage(assistantEntry, err)
        return
      }
    }

    messages.value.push(
      makeUserMessage(question),
      makeAssistantMessage(question, useLegacy),
    )
    const userMsg = messages.value[messages.value.length - 2] as UiMessage
    const assistantMsg = messages.value[messages.value.length - 1] as UiMessage
    const requestConversationId = conversationId ?? activeId.value

    const runId = ++runSeq
    currentRunId = runId
    sending.value = true
    const controller = new AbortController()
    activeAbort = controller
    const isCurrent = () => currentRunId === runId

    const handlers: StreamHandlers = {
      onMeta: (event) => {
        if (!isCurrent() || assistantMsg.status !== 'streaming') return
        assistantMsg.requestId = event.requestId ?? assistantMsg.requestId ?? null
        assistantMsg.conversationId =
          event.conversationId ?? assistantMsg.conversationId ?? requestConversationId ?? null
      },
      onStage: (event) => {
        if (!isCurrent() || assistantMsg.status !== 'streaming') return
        assistantMsg.stages = applyStageEvent(assistantMsg.stages, event)
      },
      onToken: (event) => {
        if (!isCurrent() || assistantMsg.status !== 'streaming') return
        if (event.streamMode) assistantMsg.streamMode = event.streamMode
        if (event.text) assistantMsg.content += event.text
      },
      onFinal: (event) => {
        if (!isCurrent() || assistantMsg.status !== 'streaming') return
        applyFinalToMessage(assistantMsg, event)
        if (event.userMessageId) userMsg.serverId = event.userMessageId
        if (event.assistantMessageId) assistantMsg.serverId = event.assistantMessageId
        if (!event.answerFound && assistantMsg.content === '') {
          assistantMsg.status = 'error'
          assistantMsg.error = {
            code: 'EMPTY_FINAL_ANSWER',
            message: '收到 final 事件但没有可展示的答案内容',
            requestId: event.requestId ?? assistantMsg.requestId ?? null,
          }
          assistantMsg.stages = failActiveStages(assistantMsg.stages)
          return
        }
        if (!useLegacy && requestConversationId) {
          maybeAutoTitle(requestConversationId, question)
          touchConversation(requestConversationId)
        }
      },
      onError: (event) => {
        if (!isCurrent() || assistantMsg.status !== 'streaming') return
        const wasRefusal = isRefusalCode(event.code)
        applyStreamErrorToMessage(assistantMsg, event)
        if (wasRefusal && !useLegacy && requestConversationId) {
          maybeAutoTitle(requestConversationId, question)
          touchConversation(requestConversationId)
        }
      },
    }

    try {
      const result = useLegacy
        ? await askLegacyStream({
            question,
            signal: controller.signal,
            handlers,
          })
        : await askConversationStream(requestConversationId as string, {
            question,
            signal: controller.signal,
            handlers,
          })

      if (!isCurrent()) return
      if (result.aborted || controller.signal.aborted) {
        if (assistantMsg.status === 'streaming') {
          assistantMsg.status = 'cancelled'
          assistantMsg.stages = abortActiveStages(assistantMsg.stages)
        }
        return
      }
      if (assistantMsg.status === 'streaming') {
        // 兜底：正常路径下 onFinal/onError 已更新状态；这里处理流提前结束或未被处理的事件。
        if (result.final) {
          handlers.onFinal?.(result.final)
        } else if (result.error) {
          handlers.onError?.(result.error)
        } else {
          assistantMsg.status = 'error'
          assistantMsg.error = {
            code: 'STREAM_INCOMPLETE',
            message: assistantMsg.content
              ? '流式连接已结束但未收到 final 事件（已保留已接收内容）'
              : '流式连接已结束但未收到 final 或 error 事件',
            requestId: assistantMsg.requestId ?? result.meta?.requestId ?? null,
          }
          assistantMsg.stages = failActiveStages(assistantMsg.stages)
        }
      }
    } catch (err) {
      if (!isCurrent()) return
      if (isAbortError(err) || controller.signal.aborted) {
        if (assistantMsg.status === 'streaming') {
          assistantMsg.status = 'cancelled'
          assistantMsg.stages = abortActiveStages(assistantMsg.stages)
        }
        return
      }
      applyApiErrorToMessage(assistantMsg, err)
      if (
        err instanceof ApiError &&
        err.code === 'CONVERSATION_NOT_FOUND' &&
        requestConversationId
      ) {
        conversations.value = conversations.value.filter(
          (item) => item.id !== requestConversationId,
        )
        if (activeId.value === requestConversationId) activeId.value = null
      }
    } finally {
      if (isCurrent()) {
        if (activeAbort === controller) activeAbort = null
        sending.value = false
      }
    }
  }

  async function runAsk(rawQuestion: string, forceLegacy: boolean): Promise<void> {
    const question = rawQuestion.trim()
    if (!question || sending.value || askDispatchLock) return
    if (isRateLimitedNow()) return
    askDispatchLock = true
    try {
      await executeAsk(question, forceLegacy)
    } finally {
      askDispatchLock = false
    }
  }

  async function ask(question: string): Promise<void> {
    await runAsk(question, false)
  }

  async function askLegacy(question: string): Promise<void> {
    await runAsk(question, true)
  }

  function cancelAsk(): void {
    const controller = activeAbort
    if (!controller && !sending.value) return
    activeAbort = null
    currentRunId = ++runSeq
    const streaming = [...messages.value]
      .reverse()
      .find((item) => item.role === 'assistant' && item.status === 'streaming')
    if (streaming) {
      streaming.status = 'cancelled'
      streaming.stages = abortActiveStages(streaming.stages)
    }
    sending.value = false
    try {
      controller?.abort()
    } catch {
      /* ignore */
    }
  }

  function takeRetryQuestion(assistantId: string): {
    question: string
    legacy: boolean
  } | null {
    const index = messages.value.findIndex((item) => item.id === assistantId)
    if (index < 0) return null
    const target = messages.value[index]
    if (!target || target.role !== 'assistant') return null
    const previous = index > 0 ? messages.value[index - 1] : null
    const question = (
      target.question ||
      (previous && previous.role === 'user' ? previous.content : '')
    ).trim()
    if (!question) return null
    const start =
      previous && previous.role === 'user' && previous.content.trim() === question
        ? index - 1
        : index
    messages.value.splice(start, index - start + 1)
    return { question, legacy: Boolean(target.legacy) }
  }

  async function retryMessage(assistantId: string): Promise<void> {
    if (sending.value || isRateLimitedNow()) return
    if (authRequired.value) return
    const pending = takeRetryQuestion(assistantId)
    if (!pending) return
    await runAsk(pending.question, pending.legacy)
  }

  async function retryWithLegacy(assistantId: string): Promise<void> {
    if (sending.value || isRateLimitedNow()) return
    const pending = takeRetryQuestion(assistantId)
    if (!pending) return
    await runAsk(pending.question, true)
  }

  function enableCompatMode(): void {
    compatMode.value = true
    listError.value = null
    actionError.value = null
    detailError.value = null
  }

  function disableCompatMode(): void {
    compatMode.value = false
  }

  /* ------------------------------ 认证/健康 ------------------------------ */

  function markAuthLost(message?: string | null): void {
    authRequired.value = true
    authEnforced.value = true
    authenticated.value = false
    username.value = null
    role.value = null
    subjectId.value = null
    feedbackMap.value = {}
    feedbackLoaded = false
    authMessage.value = message || '需要登录后访问'
  }

  /**
   * 启动引导：先询问公开的 /auth/status，再决定显示全屏登录视图还是直接进主界面。
   * - auth_required=true 且未认证 → 停在登录视图（不预拉会话列表，避免无谓 401）；
   * - 已认证或 auth_required=false（auto 免登录兼容）→ 初始化工作区。
   */
  async function bootstrap(): Promise<void> {
    if (authStatusLoaded.value) return
    booting.value = true
    try {
      let status: Awaited<ReturnType<typeof conversationsApi.getAuthStatus>>
      try {
        status = await conversationsApi.getAuthStatus()
      } catch {
        // 状态接口不可达：不把界面锁在登录页；进入主界面后由列表错误提示引导重试。
        authStatusLoaded.value = true
        authEnforced.value = false
        authRequired.value = false
        authenticated.value = false
        username.value = null
        role.value = null
        subjectId.value = null
        guestAccessEnabled.value = false
        await initialize()
        return
      }
      authStatusLoaded.value = true
      authEnforced.value = status.authRequired
      guestAccessEnabled.value = status.guestAccessEnabled === true
      if (status.authRequired && !status.authenticated) {
        authRequired.value = true
        authenticated.value = false
        username.value = null
        role.value = null
        subjectId.value = null
        return
      }
      authRequired.value = false
      authenticated.value = status.authenticated
      username.value = status.authenticated ? status.username : null
      role.value = status.authenticated ? (status.role ?? 'admin') : null
      subjectId.value = status.authenticated
        ? (status.subjectId ?? status.username)
        : null
      await initialize()
    } finally {
      booting.value = false
    }
  }

  async function login(account: string, password: string): Promise<boolean> {
    // 失败（AUTH_FAILED / AUTH_RATE_LIMITED / 网络错误）抛出 ApiError，由全屏登录视图展示。
    const result = await conversationsApi.login(account, password)
    const pendingQuestion = pendingAuthQuestion.value
    pendingAuthQuestion.value = null
    authEnforced.value = true
    authMessage.value = null
    rateLimit.value = null
    resetWorkspace()
    await initialize()
    // initialize 若仍因 401 失败会重新写入 authMessage：保持全屏登录视图，不切主界面。
    if (authMessage.value) {
      authenticated.value = false
      username.value = null
      role.value = null
      subjectId.value = null
      authRequired.value = true
      pendingAuthQuestion.value = pendingQuestion
      return false
    }
    authenticated.value = true
    username.value = result.username ?? account
    role.value = result.role === 'guest' ? 'guest' : 'admin'
    subjectId.value = result.subjectId ?? username.value
    authRequired.value = false
    if (pendingQuestion && !authRequired.value) {
      // 401 失效会话重新登录后，自动恢复此前未完成的那一轮提问。
      await runAsk(pendingQuestion, false)
    }
    return Boolean(result)
  }

  /**
   * 以访客身份体验：POST /auth/guest。
   * 失败（403 FORBIDDEN / 429 AUTH_RATE_LIMITED / 网络错误）抛出 ApiError，由 LoginView 展示。
   */
  async function loginAsGuest(): Promise<boolean> {
    const result = await rolesApi.loginAsGuest()
    const pendingQuestion = pendingAuthQuestion.value
    pendingAuthQuestion.value = null
    authEnforced.value = true
    authMessage.value = null
    rateLimit.value = null
    resetWorkspace()
    await initialize()
    if (authMessage.value) {
      authenticated.value = false
      username.value = null
      role.value = null
      subjectId.value = null
      authRequired.value = true
      pendingAuthQuestion.value = pendingQuestion
      return false
    }
    authenticated.value = true
    username.value = result.username || 'guest'
    role.value = 'guest'
    subjectId.value = result.subjectId
    authRequired.value = false
    authStatusLoaded.value = true
    if (pendingQuestion && !authRequired.value) {
      await runAsk(pendingQuestion, false)
    }
    return true
  }

  /** 拉取当前 subject 的反馈回显（进入会话后调用一次；已加载过则跳过，force 可强刷）。 */
  async function loadMyFeedback(force = false): Promise<boolean> {
    if (feedbackLoaded && !force) return true
    try {
      const items = await rolesApi.getMyFeedback()
      const next: Record<string, FeedbackEntry> = {}
      for (const item of items) next[item.messageId] = item
      feedbackMap.value = next
      feedbackLoaded = true
      return true
    } catch (err) {
      const info = toUiError(err)
      if (isAuthErrorInfo(info)) {
        markAuthLost(info.message || '需要登录后访问')
      }
      return false
    }
  }

  /** 提交帮助性反馈（POST /feedback），成功后立即更新本地 feedbackMap 回显。 */
  async function submitFeedback(
    messageId: string,
    rating: FeedbackRating,
    options: { reason?: FeedbackReason; comment?: string | null } = {},
  ): Promise<FeedbackEntry> {
    try {
      const entry = await rolesApi.submitFeedback({
        message_id: messageId,
        rating,
        reason: rating === 'down' ? options.reason : undefined,
        comment: options.comment ?? null,
      })
      feedbackMap.value = { ...feedbackMap.value, [messageId]: entry }
      return entry
    } catch (err) {
      const info = toUiError(err)
      if (isAuthErrorInfo(info)) {
        markAuthLost(info.message || '需要登录后访问')
      }
      throw err
    }
  }

  async function logout(): Promise<void> {
    if (sending.value) cancelAsk()
    pendingAuthQuestion.value = null
    try {
      await conversationsApi.logout()
    } catch {
      // 网络失败也清理本地状态；Cookie 由后端/浏览器过期策略兜底。
    }
    resetWorkspace()
    authRequired.value = true
    authEnforced.value = true
    authenticated.value = false
    username.value = null
    role.value = null
    subjectId.value = null
    authMessage.value = null
    rateLimit.value = null
  }

  async function refreshHealth(): Promise<void> {
    try {
      health.value = await conversationsApi.checkHealth()
    } catch {
      health.value = {
        status: 'offline',
        live: false,
        ready: false,
        code: 'NETWORK_ERROR',
        checkedAt: Date.now(),
        chunkCount: null,
        retrievalMode: null,
      }
    }
  }

  return {
    // state
    conversations,
    activeId,
    messages,
    loadingList,
    loadingDetail,
    creating,
    sending,
    initialized,
    listError,
    detailError,
    actionError,
    rateLimit,
    authRequired,
    authEnforced,
    authenticated,
    username,
    role,
    subjectId,
    guestAccessEnabled,
    feedbackMap,
    authMessage,
    compatMode,
    booting,
    authStatusLoaded,
    pendingAuthQuestion,
    health,
    // getters
    activeConversation,
    hasMessages,
    // helpers
    isRateLimitedNow,
    canSendNow,
    clearRateLimit,
    clearActionError,
    clearListError,
    clearDetailError,
    loadMyFeedback,
    submitFeedback,
    // list / detail
    initialize,
    fetchConversations,
    createConversation,
    newConversation,
    selectConversation,
    retryLoadActive,
    renameConversation,
    deleteConversation,
    // ask
    ask,
    askLegacy,
    retryMessage,
    retryWithLegacy,
    cancelAsk,
    enableCompatMode,
    disableCompatMode,
    // auth / health
    bootstrap,
    login,
    loginAsGuest,
    logout,
    markAuthLost,
    refreshHealth,
  }
})

export type ConversationsStore = ReturnType<typeof useConversationsStore>
