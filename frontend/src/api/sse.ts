/**
 * SSE 解析与流式问答请求 —— 全前端唯一的 SSE 协议解析文件。
 *
 * 组件与 store 禁止自行解析 SSE 文本/字段，只消费这里归一化后的 SseEvent。
 *
 * 兼容目标（冻结契约 v1 + 现有后端实现 + 常见字段别名）：
 * - 帧格式：`event: <name>` + 一行或多行 `data:`（多行 data 以 \n 连接），
 *   `\r\n` / `\n` / `\r` 行结束符，注释行（`:` 开头）、`id:`/`retry:` 忽略，
 *   兼容跨 chunk 截断、流结束时缺少末尾空行的最后一帧、`data: [DONE]`。
 * - 事件名：优先 JSON 内 `event` 字段，其次 `event:` 行；仅发 data 行时按 payload 形状推断
 *   （token/final/stage/error/meta）。
 * - `token` 文本字段：text / content / delta / token / message / data（含 delta/content 等嵌套对象）。
 * - `final` 答案字段：answer / content / text / final_answer / output / response（优先 result 内层）；
 *   引用字段：citations / sources / references / citation_list（字符串或对象数组均可）；
 *   元信息：outcome / code / partial_mode / partialMode / partial_generation / route / grade /
 *   evidence_coverage / evidence_gaps / retrieved_count / timing / stream_mode；
 *   会话落库 ID：conversation_id / user_message_id / assistant_message_id（事件顶层优先）。
 * - `error`：`{ error: { code, message, request_id, hint, retryable, details } }` 或扁平结构。
 * - `meta`：request_id / conversation_id / protocol_version / elapsed_ms。
 * - `stage`：stage / status（started|finished|error 等）+ duration_ms / elapsed_ms。
 */
import type { Citation } from './types'
import {
  asNumber,
  asRecord,
  asString,
  asStringArray,
  normalizeCitations,
  normalizeFactJudgments,
  pickBoolean,
  pickNumber,
  pickRecord,
  pickString,
  type UnknownRecord,
} from './normalize'
import { apiFetch, ApiError, isAbortLike, parseErrorResponse } from './http'

export interface SseMetaEvent {
  type: 'meta'
  requestId: string | null
  conversationId: string | null
  protocolVersion: number | null
  elapsedMs: number | null
  payload: UnknownRecord
  raw: unknown
}

export type SseStageStatus = 'started' | 'finished' | 'error' | 'unknown'

export interface SseStageEvent {
  type: 'stage'
  stage: string
  status: SseStageStatus
  rawStatus: string | null
  durationMs: number | null
  elapsedMs: number | null
  payload: UnknownRecord
  raw: unknown
}

export interface SseTokenEvent {
  type: 'token'
  text: string
  index: number | null
  streamMode: string | null
  elapsedMs: number | null
  payload: UnknownRecord
  raw: unknown
}

export interface SseFinalEvent {
  type: 'final'
  /** 最终答案文本；后端未提供任何答案字段时为 null（由 UI 决定回退/报错）。 */
  answer: string | null
  answerFound: boolean
  citations: Citation[]
  outcome: string | null
  code: string | null
  partialMode: string | null
  partialGeneration: UnknownRecord | null
  conversationId: string | null
  userMessageId: string | null
  assistantMessageId: string | null
  requestId: string | null
  route: string | null
  grade: string | null
  answerability: string | null
  evidenceCoverage: number | null
  evidenceGaps: string[]
  /** final.result.decision_reason（非 notes / 旧响应为 null）。 */
  decisionReason: string | null
  /** final.result.fact_judgments（防御性归一化为对象数组，缺失为空数组）。 */
  factJudgments: UnknownRecord[]
  retrievedCount: number | null
  timing: UnknownRecord | null
  usage: UnknownRecord | null
  streamMode: string | null
  payload: UnknownRecord
  result: UnknownRecord | null
  raw: unknown
}

export interface SseErrorEvent {
  type: 'error'
  code: string
  message: string
  hint: string | null
  requestId: string | null
  retryable: boolean | null
  details: UnknownRecord | null
  retryAfterSeconds: number | null
  conversationId: string | null
  payload: UnknownRecord
  raw: unknown
}

export interface SseUnknownEvent {
  type: 'unknown'
  event: string
  payload: UnknownRecord | null
  raw: unknown
}

export type SseEvent =
  | SseMetaEvent
  | SseStageEvent
  | SseTokenEvent
  | SseFinalEvent
  | SseErrorEvent
  | SseUnknownEvent

export interface RawSseFrame {
  event: string | null
  data: string
}

const KNOWN_EVENTS = new Set(['meta', 'stage', 'token', 'final', 'error'])

function inferEventName(record: UnknownRecord): string {
  if (
    asRecord(record.error) ||
    (typeof record.code === 'string' &&
      typeof record.message === 'string' &&
      !('answer' in record) &&
      !('result' in record))
  ) {
    return 'error'
  }
  if (
    'result' in record ||
    'answer' in record ||
    'citations' in record ||
    'sources' in record ||
    'outcome' in record
  ) {
    return 'final'
  }
  if ('stage' in record || ('status' in record && 'duration_ms' in record)) {
    return 'stage'
  }
  if ('text' in record || 'delta' in record || 'token' in record) {
    return 'token'
  }
  if ('content' in record) {
    if ('code' in record || 'citations' in record || 'sources' in record) return 'final'
    return 'token'
  }
  if ('protocol_version' in record || 'request_id' in record) {
    return 'meta'
  }
  return 'message'
}

function selectEventName(frameEvent: string | null, record: UnknownRecord): string {
  const lineName = frameEvent && frameEvent !== 'message' ? frameEvent : null
  const eventField = asString(record.event)
  const typeField = asString(record.type)
  const jsonName = eventField ?? (typeField && KNOWN_EVENTS.has(typeField) ? typeField : null)
  if (jsonName && KNOWN_EVENTS.has(jsonName)) return jsonName
  if (lineName && KNOWN_EVENTS.has(lineName)) return lineName
  if (jsonName) return jsonName
  if (lineName) return lineName
  return inferEventName(record)
}

/** 输出一段 JSON 负载里的文本（支持直接字符串/数字，或 {text|content|delta|...} 嵌套对象）。 */
function stringFromUnknown(value: unknown): string | null {
  if (typeof value === 'string') return value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  const record = asRecord(value)
  if (!record) return null
  for (const key of ['text', 'content', 'delta', 'token', 'value', 'message']) {
    const inner = record[key]
    if (typeof inner === 'string') return inner
    if (typeof inner === 'number' && Number.isFinite(inner)) return String(inner)
  }
  return null
}

function extractTokenText(layers: UnknownRecord[]): string {
  let emptyFallback: string | null = null
  for (const layer of layers) {
    for (const key of ['text', 'content', 'delta', 'token', 'message', 'data', 'value']) {
      if (!(key in layer)) continue
      const value = layer[key]
      let text: string | null = null
      if (key === 'data' && typeof value === 'string') text = value
      else text = stringFromUnknown(value)
      if (text === null) continue
      if (text !== '') return text
      if (emptyFallback === null) emptyFallback = ''
    }
  }
  return emptyFallback ?? ''
}

function normalizeMeta(
  record: UnknownRecord,
  dataWrap: UnknownRecord | null,
  raw: unknown,
): SseMetaEvent {
  const layers = [record, dataWrap]
  return {
    type: 'meta',
    requestId: pickString(layers, ['request_id', 'requestId']),
    conversationId: pickString(layers, ['conversation_id', 'conversationId']),
    protocolVersion: pickNumber(layers, ['protocol_version', 'protocolVersion']),
    elapsedMs: pickNumber(layers, ['elapsed_ms', 'elapsedMs']),
    payload: record,
    raw,
  }
}

function mapStageStatus(rawStatus: string | null): SseStageStatus {
  if (!rawStatus) return 'started'
  const value = rawStatus.toLowerCase()
  if (['started', 'start', 'running', 'begin', 'began', 'active', 'in_progress'].includes(value)) {
    return 'started'
  }
  if (['finished', 'finish', 'completed', 'complete', 'done', 'success', 'succeeded', 'end', 'ended'].includes(value)) {
    return 'finished'
  }
  if (['error', 'failed', 'failure'].includes(value)) return 'error'
  return 'unknown'
}

function normalizeStage(
  record: UnknownRecord,
  dataWrap: UnknownRecord | null,
  raw: unknown,
): SseStageEvent {
  const layers = [record, dataWrap]
  const rawStatus = pickString(layers, ['status', 'state'])
  return {
    type: 'stage',
    stage: pickString(layers, ['stage', 'name', 'step']) ?? 'unknown',
    status: mapStageStatus(rawStatus),
    rawStatus,
    durationMs: pickNumber(layers, ['duration_ms', 'durationMs', 'duration']),
    elapsedMs: pickNumber(layers, ['elapsed_ms', 'elapsedMs']),
    payload: record,
    raw,
  }
}

function normalizeToken(
  record: UnknownRecord,
  dataWrap: UnknownRecord | null,
  raw: unknown,
): SseTokenEvent {
  const layers = [record, dataWrap].filter(Boolean) as UnknownRecord[]
  return {
    type: 'token',
    text: extractTokenText(layers),
    index: pickNumber(layers, ['index', 'seq', 'sequence']),
    streamMode: pickString(layers, ['stream_mode', 'streamMode']),
    elapsedMs: pickNumber(layers, ['elapsed_ms', 'elapsedMs']),
    payload: record,
    raw,
  }
}

function finalLayers(record: UnknownRecord): UnknownRecord[] {
  const layers: UnknownRecord[] = []
  const result = asRecord(record.result)
  if (result) layers.push(result)
  const dataWrap = asRecord(record.data)
  if (dataWrap) {
    const nestedResult = asRecord(dataWrap.result)
    if (nestedResult) layers.push(nestedResult)
    layers.push(dataWrap)
  }
  layers.push(record)
  return layers
}

function pickCitationList(layers: UnknownRecord[]): Citation[] {
  for (const key of ['citations', 'sources', 'references', 'citation_list']) {
    for (const layer of layers) {
      const value = layer[key]
      if (Array.isArray(value) && value.length > 0) return normalizeCitations(value)
      if (typeof value === 'string' && value.trim() !== '') return normalizeCitations(value)
    }
  }
  return []
}

function eventIdField(record: UnknownRecord, names: string[]): string | null {
  const dataWrap = asRecord(record.data)
  const nestedResult = asRecord(record.result) ?? asRecord(dataWrap?.result)
  for (const name of names) {
    for (const layer of [record, dataWrap, nestedResult]) {
      if (!layer) continue
      const value = layer[name]
      if (typeof value === 'string' && value !== '') return value
      if (typeof value === 'number' && Number.isFinite(value)) return String(value)
    }
  }
  return null
}

function normalizeFinal(record: UnknownRecord, raw: unknown): SseFinalEvent {
  const layers = finalLayers(record)
  const result = asRecord(record.result) ?? asRecord(asRecord(record.data)?.result) ?? null
  const answerRaw = pickFirstValue(layers, ['answer', 'content', 'text', 'final_answer', 'output', 'response'])
  const answer = typeof answerRaw === 'string' ? answerRaw : null
  let citations = pickCitationList(layers)
  if (citations.length === 0) {
    const metadata = pickRecord(layers, ['metadata'])
    if (metadata) citations = pickCitationList([metadata])
  }
  const partialGeneration = pickRecord(layers, ['partial_generation', 'partialGeneration'])
  const partialMode =
    pickString(layers, ['partial_mode', 'partialMode']) ??
    (partialGeneration ? asString(partialGeneration.mode) : null)

  return {
    type: 'final',
    answer,
    answerFound: typeof answer === 'string',
    citations,
    outcome: pickString(layers, ['outcome']),
    code: pickString(layers, ['code']),
    partialMode,
    partialGeneration,
    conversationId: eventIdField(record, ['conversation_id', 'conversationId']),
    userMessageId: eventIdField(record, ['user_message_id', 'userMessageId']),
    assistantMessageId: eventIdField(record, ['assistant_message_id', 'assistantMessageId']),
    requestId: eventIdField(record, ['request_id', 'requestId']),
    route: pickString(layers, ['route']),
    grade: pickString(layers, ['grade']),
    answerability: pickString(layers, ['answerability']),
    evidenceCoverage: pickNumber(layers, ['evidence_coverage', 'evidenceCoverage']),
    evidenceGaps: asStringArray(
      pickFirstValue(layers, ['evidence_gaps', 'evidenceGaps']),
    ),
    decisionReason: pickString(layers, ['decision_reason', 'decisionReason']),
    factJudgments: normalizeFactJudgments(
      pickFirstValue(layers, ['fact_judgments', 'factJudgments']),
    ),
    retrievedCount: pickNumber(layers, ['retrieved_count', 'retrievedCount']),
    timing: pickRecord(layers, ['timing']),
    usage: pickRecord(layers, ['usage']),
    streamMode: pickString(layers, ['stream_mode', 'streamMode']),
    payload: record,
    result,
    raw,
  }
}

function pickFirstValue(
  layers: UnknownRecord[],
  keys: string[],
): unknown {
  for (const key of keys) {
    for (const layer of layers) {
      const value = layer[key]
      if (value !== undefined && value !== null) return value
    }
  }
  return undefined
}

function normalizeError(
  record: UnknownRecord,
  dataWrap: UnknownRecord | null,
  raw: unknown,
): SseErrorEvent {
  const errorObject = asRecord(record.error) ?? asRecord(dataWrap?.error)
  const layers = [errorObject, record, dataWrap].filter(Boolean) as UnknownRecord[]
  const code = pickString(layers, ['code']) ?? 'STREAM_ERROR'
  const rawMessage =
    pickString(layers, ['message', 'detail', 'msg']) ??
    (typeof record.error === 'string' && record.error ? record.error : null)
  const details = pickRecord(layers, ['details'])
  const retryAfterFromDetails = details ? asNumber(details.retry_after_seconds) : null
  const retryAfterSeconds =
    pickNumber(layers, ['retry_after_seconds', 'retryAfterSeconds', 'retry_after']) ??
    retryAfterFromDetails
  const conversationId =
    pickString([record, errorObject, dataWrap], ['conversation_id', 'conversationId']) ?? null

  return {
    type: 'error',
    code,
    message: rawMessage ?? '流式请求失败',
    hint: pickString(layers, ['hint']),
    requestId: pickString(layers, ['request_id', 'requestId']),
    retryable: pickBoolean(layers, ['retryable']),
    details,
    retryAfterSeconds,
    conversationId,
    payload: record,
    raw,
  }
}

function makeTokenEvent(text: string, raw: unknown): SseTokenEvent {
  return {
    type: 'token',
    text,
    index: null,
    streamMode: null,
    elapsedMs: null,
    payload: {},
    raw,
  }
}

function makeErrorEvent(message: string, raw: unknown): SseErrorEvent {
  return {
    type: 'error',
    code: 'STREAM_ERROR',
    message: message || '流式请求失败',
    hint: null,
    requestId: null,
    retryable: null,
    details: null,
    retryAfterSeconds: null,
    conversationId: null,
    payload: {},
    raw,
  }
}

/** 把一个原始 SSE 帧（event 行 + data 文本）归一化为 SseEvent；无效/心跳帧返回 null。 */
export function normalizeSseFrame(frame: RawSseFrame): SseEvent | null {
  const data = frame.data
  const trimmed = data.trim()
  if (!trimmed) return null
  if (trimmed === '[DONE]') return null

  let parsed: unknown
  let isJson = true
  try {
    parsed = JSON.parse(data)
  } catch {
    isJson = false
  }

  if (!isJson) {
    const name = frame.event || 'message'
    if (name === 'token' || name === 'message') return makeTokenEvent(data, data)
    if (name === 'error') return makeErrorEvent(data, data)
    return null
  }

  if (typeof parsed === 'string' || typeof parsed === 'number') {
    const text = String(parsed)
    const name = frame.event || 'message'
    if (name === 'error') return makeErrorEvent(text, parsed)
    if (name === 'token' || name === 'message') return makeTokenEvent(text, parsed)
    return null
  }

  const record = asRecord(parsed)
  if (!record) return null
  const dataWrap = asRecord(record.data)
  const name = selectEventName(frame.event, record)

  switch (name) {
    case 'meta':
      return normalizeMeta(record, dataWrap, parsed)
    case 'stage':
      return normalizeStage(record, dataWrap, parsed)
    case 'token':
      return normalizeToken(record, dataWrap, parsed)
    case 'final':
      return normalizeFinal(record, parsed)
    case 'error':
      return normalizeError(record, dataWrap, parsed)
    default:
      return { type: 'unknown', event: name, payload: record, raw: parsed }
  }
}

/** 非流式 JSON 响应（或 stream:false 兼容）转成 final 事件。 */
export function finalFromJsonPayload(payload: unknown): SseFinalEvent | null {
  const record = asRecord(payload)
  if (!record) return null
  if (record.event && record.event !== 'final' && record.event !== 'message' && record.event !== 'result') {
    return null
  }
  return normalizeFinal(record, payload)
}

/** 增量 SSE 帧解析器：容忍任意 chunk 边界（含 \r\n 被拆开、帧未结束、末尾无空行）。 */
export class SseParser {
  private buffer = ''
  private rawEvent: string | null = null
  private dataLines: string[] = []
  private started = false

  feed(chunk: string): SseEvent[] {
    const events: SseEvent[] = []
    if (!chunk) return events
    if (!this.started) {
      this.started = true
      if (chunk.charCodeAt(0) === 0xfeff) chunk = chunk.slice(1)
      if (!chunk) return events
    }
    const buf = this.buffer + chunk
    let lineStart = 0
    let i = 0
    while (i < buf.length) {
      const code = buf.charCodeAt(i)
      if (code === 10) {
        this.processLine(buf.slice(lineStart, i), events)
        lineStart = i + 1
        i += 1
      } else if (code === 13) {
        // 若 \r 恰好在 chunk 末尾，等待下一块确认是否为 \r\n。
        if (i + 1 >= buf.length) break
        this.processLine(buf.slice(lineStart, i), events)
        if (buf.charCodeAt(i + 1) === 10) i += 2
        else i += 1
        lineStart = i
      } else {
        i += 1
      }
    }
    this.buffer = buf.slice(lineStart)
    return events
  }

  flush(): SseEvent[] {
    const events: SseEvent[] = []
    if (this.buffer.length > 0) {
      let line = this.buffer
      if (line.endsWith('\r')) line = line.slice(0, -1)
      this.buffer = ''
      this.processLine(line, events)
    }
    this.dispatchFrame(events)
    return events
  }

  private processLine(line: string, out: SseEvent[]): void {
    if (line === '') {
      this.dispatchFrame(out)
      return
    }
    if (line.startsWith(':')) return
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    switch (field) {
      case 'event':
        this.rawEvent = value
        break
      case 'data':
        this.dataLines.push(value)
        break
      default:
        // id / retry / 未知字段：当前问答协议不需要，忽略。
        break
    }
  }

  private dispatchFrame(out: SseEvent[]): void {
    const data = this.dataLines.join('\n')
    const frameEvent = this.rawEvent
    this.rawEvent = null
    this.dataLines = []
    if (data === '') return
    const event = normalizeSseFrame({ event: frameEvent, data })
    if (event) out.push(event)
  }
}

/** 一次性解析完整 SSE 文本（测试/调试便利函数）。 */
export function parseSseText(text: string): SseEvent[] {
  const parser = new SseParser()
  return [...parser.feed(text), ...parser.flush()]
}

/* ------------------------------------------------------------------ */
/*                         流式请求（fetch + SSE）                      */
/* ------------------------------------------------------------------ */

export interface StreamHandlers {
  onMeta?: (event: SseMetaEvent) => void
  onStage?: (event: SseStageEvent) => void
  onToken?: (event: SseTokenEvent) => void
  onFinal?: (event: SseFinalEvent) => void
  onError?: (event: SseErrorEvent) => void
  onUnknown?: (event: SseUnknownEvent) => void
}

export interface StreamResult {
  aborted: boolean
  final: SseFinalEvent | null
  error: SseErrorEvent | null
  meta: SseMetaEvent | null
  stages: SseStageEvent[]
  tokens: string
  unknown: SseUnknownEvent[]
}

export interface AskStreamOptions {
  question: string
  signal?: AbortSignal
  handlers?: StreamHandlers
}

function emptyStreamResult(): StreamResult {
  return {
    aborted: false,
    final: null,
    error: null,
    meta: null,
    stages: [],
    tokens: '',
    unknown: [],
  }
}

function applyEvent(
  event: SseEvent,
  state: StreamResult,
  handlers: StreamHandlers,
): void {
  switch (event.type) {
    case 'meta':
      state.meta = event
      handlers.onMeta?.(event)
      break
    case 'stage':
      state.stages.push(event)
      handlers.onStage?.(event)
      break
    case 'token':
      state.tokens += event.text
      handlers.onToken?.(event)
      break
    case 'final':
      state.final = event
      handlers.onFinal?.(event)
      break
    case 'error':
      state.error = event
      handlers.onError?.(event)
      break
    case 'unknown':
      state.unknown.push(event)
      handlers.onUnknown?.(event)
      break
  }
}

async function streamAskRequest(
  path: string,
  body: Record<string, unknown>,
  options: AskStreamOptions,
): Promise<StreamResult> {
  const state = emptyStreamResult()
  const { signal, handlers = {} } = options
  if (signal?.aborted) {
    state.aborted = true
    return state
  }

  let response: Response
  try {
    response = await apiFetch(path, {
      method: 'POST',
      json: body,
      headers: { Accept: 'text/event-stream' },
      signal,
    })
  } catch (err) {
    if (isAbortLike(err) || signal?.aborted) {
      state.aborted = true
      return state
    }
    if (err instanceof ApiError) throw err
    throw new ApiError({
      status: 0,
      code: 'NETWORK_ERROR',
      message: '网络异常，无法连接后端服务',
      retryable: true,
      raw: err,
    })
  }

  if (signal?.aborted) {
    try {
      await response.body?.cancel()
    } catch {
      /* ignore */
    }
    state.aborted = true
    return state
  }

  if (!response.ok) {
    throw await parseErrorResponse(response)
  }

  const contentType = response.headers.get('Content-Type') || ''

  // 兼容 stream:false 或后端返回普通 JSON（成功）的情形：直接归一化成 final。
  if (contentType.includes('application/json')) {
    const text = await response.text().catch(() => '')
    let payload: unknown = null
    try {
      payload = text ? JSON.parse(text) : null
    } catch {
      payload = null
    }
    const finalEvent = finalFromJsonPayload(payload)
    if (!finalEvent) {
      throw new ApiError({
        status: response.status,
        code: 'INVALID_RESPONSE',
        message: '问答接口返回了无法解析的 JSON 响应',
        requestId: response.headers.get('X-Request-ID'),
      })
    }
    applyEvent(finalEvent, state, handlers)
    return state
  }

  if (!response.body) {
    return state
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  const parser = new SseParser()

  const onAbort = () => {
    state.aborted = true
    reader.cancel().catch(() => undefined)
  }
  if (signal) {
    if (signal.aborted) onAbort()
    else signal.addEventListener('abort', onAbort, { once: true })
  }

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (signal?.aborted) {
        state.aborted = true
        break
      }
      if (done) break
      if (value) {
        const chunk = decoder.decode(value, { stream: true })
        for (const event of parser.feed(chunk)) applyEvent(event, state, handlers)
      }
    }
    if (!signal?.aborted) {
      const tail = decoder.decode()
      if (tail) {
        for (const event of parser.feed(tail)) applyEvent(event, state, handlers)
      }
      for (const event of parser.flush()) applyEvent(event, state, handlers)
    } else {
      state.aborted = true
    }
  } catch (err) {
    if (signal?.aborted || isAbortLike(err) || state.aborted) {
      state.aborted = true
    } else if (err instanceof ApiError) {
      throw err
    } else {
      throw new ApiError({
        status: 0,
        code: 'NETWORK_ERROR',
        message: '流式连接中断，未能读取完整回答',
        retryable: true,
        raw: err,
      })
    }
  } finally {
    if (signal) signal.removeEventListener('abort', onAbort)
    try {
      reader.releaseLock()
    } catch {
      /* ignore */
    }
  }

  return state
}

/**
 * 会话内提问：POST /conversations/{id}/ask（SSE）。
 * 非 2xx（含 401 AUTH_REQUIRED、404 CONVERSATION_NOT_FOUND、429 REQUEST_RATE_LIMITED）抛 ApiError。
 */
export function askConversationStream(
  conversationId: string,
  options: AskStreamOptions,
): Promise<StreamResult> {
  const id = encodeURIComponent(conversationId)
  return streamAskRequest(`/conversations/${id}/ask`, {
    question: options.question,
    stream: true,
  }, options)
}

/**
 * 兼容旧接口：POST /ask/stream（SSE）。仅在用户显式选择“兼容模式”时调用，
 * 不静默替代会话接口（避免丢失 conversation_id / 会话历史）。
 */
export function askLegacyStream(options: AskStreamOptions): Promise<StreamResult> {
  return streamAskRequest('/ask/stream', { question: options.question }, options)
}
