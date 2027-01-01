#!/usr/bin/env node
/**
 * LLM_COMPASS 演示视频 —— 浏览器实拍录制脚本（Playwright + Chrome recordVideo）
 *
 * 作用：
 *   1. 用 Chrome（headless）打开目标服务（默认 http://127.0.0.1:8080/），全程 1920x1080 录屏；
 *   2. 依次演示：管理员登录 → 第一问（检索算法 + 阶段链 + 流式 + 引用抽屉）
 *      → 同会话追问（指代改写 + 多轮历史）→ 新建会话问笔记外问题（证据门语义拒答）
 *      → 切回历史会话回显 → 知识资料库只读预览；
 *   3. 录制期间在页面注入一个可见光标与点击涟漪（headless 录屏本身不画鼠标），
 *      让点击有明确视觉落点；
 *   4. 通过 fetch 钩子旁路读取每次问答的 SSE（含 final 的 usage / timing），
 *      把问答次数与 known tokens 累计落盘到预算文件（默认 D:\Videos\llm-compass-budget.json），
 *      达到硬上限立即停止；
 *   5. 输出 timeline.json（每个动作相对录屏开始的时间戳，供 build_video.py 剪裁 / 对齐 / 烧字幕）。
 *
 * 用法（PowerShell）：
 *   $env:DEMO_ADMIN_PASSWORD='<管理员密码>'          # 必填，脚本不读取、不打印、不落盘密码
 *   node scripts/demo/record_llm_compass.mjs --take=take-1
 *
 * 可选参数：
 *   --base-url=http://127.0.0.1:8080/    目标服务（默认）
 *   --out-root=D:/Temp/llm-compass-demo-work  原始 webm / timeline / QC 截图输出目录（仓库外）
 *   --budget-file=D:/Videos/llm-compass-budget.json
 *   --chrome=C:/Program Files/Google/Chrome/Application/chrome.exe
 *   --playwright=D:/Orca/datapilot/frontend/node_modules/playwright-core
 *   --user=admin                          管理员用户名
 *   --max-qa=14                           整次任务问答请求硬上限
 *   --max-tokens=120000                   known tokens 硬上限
 *   --only=q1,q2,q3                       预演时可只跑其中几问（默认全部）
 */
import { createRequire } from 'node:module'
import fs from 'node:fs'
import path from 'node:path'
import process from 'node:process'

/* ------------------------------ 参数解析 ------------------------------ */
const DEFAULTS = {
  'base-url': 'http://127.0.0.1:8080/',
  'out-root': 'D:/Temp/llm-compass-demo-work',
  take: '',
  'budget-file': 'D:/Videos/llm-compass-budget.json',
  chrome: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  playwright: 'D:/Orca/datapilot/frontend/node_modules/playwright-core',
  user: 'admin',
  'max-qa': '14',
  'max-tokens': '120000',
  only: 'q1,q2,q3',
}

function parseArgs(argv) {
  const out = {}
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (!arg.startsWith('--')) continue
    const eq = arg.indexOf('=')
    if (eq > 0) {
      out[arg.slice(2, eq)] = arg.slice(eq + 1)
    } else {
      const key = arg.slice(2)
      const next = argv[i + 1]
      if (next !== undefined && !next.startsWith('--')) {
        out[key] = next
        i += 1
      } else {
        out[key] = 'true'
      }
    }
  }
  return out
}

const args = parseArgs(process.argv.slice(2))
const cfg = {
  baseUrl: args['base-url'] || DEFAULTS['base-url'],
  outRoot: args['out-root'] || DEFAULTS['out-root'],
  take: args.take || `take-${new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14)}`,
  budgetFile: args['budget-file'] || DEFAULTS['budget-file'],
  chrome: args.chrome || DEFAULTS.chrome,
  playwright: args.playwright || DEFAULTS.playwright,
  user: args.user || DEFAULTS.user,
  maxQaRequests: Number(args['max-qa'] || DEFAULTS['max-qa']),
  maxKnownTokens: Number(args['max-tokens'] || DEFAULTS['max-tokens']),
  only: String(args.only || DEFAULTS.only)
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean),
  password: process.env.DEMO_ADMIN_PASSWORD || '',
}

if (!cfg.password) {
  console.error('缺少环境变量 DEMO_ADMIN_PASSWORD（不回显、不落盘）。')
  process.exit(2)
}

const QUESTIONS = {
  q1: 'BM25 的 b 参数默认值是多少？它控制什么？',
  q2: '那它取 0 的时候会发生什么？',
  q3: '特斯拉 2026 年第四季度财报的毛利率是多少？',
}

const takeDir = path.join(cfg.outRoot, cfg.take)
const videoDir = path.join(takeDir, 'video')
const qcDir = path.join(takeDir, 'qc')
fs.mkdirSync(videoDir, { recursive: true })
fs.mkdirSync(qcDir, { recursive: true })

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/* ------------------------------ 预算账本 ------------------------------ */
function loadBudget() {
  const base = {
    limits: { maxQaRequests: cfg.maxQaRequests, maxKnownTokens: cfg.maxKnownTokens },
    qaRequests: 0,
    knownTokens: 0,
    unknownUsageRequests: 0,
    llmAttempts: 0,
    updatedAt: null,
    entries: [],
  }
  try {
    const raw = JSON.parse(fs.readFileSync(cfg.budgetFile, 'utf8'))
    if (raw && typeof raw === 'object') {
      base.qaRequests = Number(raw.qaRequests) || 0
      base.knownTokens = Number(raw.knownTokens) || 0
      base.unknownUsageRequests = Number(raw.unknownUsageRequests) || 0
      base.llmAttempts = Number(raw.llmAttempts) || 0
      base.entries = Array.isArray(raw.entries) ? raw.entries : []
    }
  } catch {
    /* 首次运行：从零开始 */
  }
  base.limits = { maxQaRequests: cfg.maxQaRequests, maxKnownTokens: cfg.maxKnownTokens }
  return base
}

const budget = loadBudget()

function saveBudget() {
  budget.updatedAt = new Date().toISOString()
  fs.mkdirSync(path.dirname(cfg.budgetFile), { recursive: true })
  fs.writeFileSync(cfg.budgetFile, JSON.stringify(budget, null, 2), 'utf8')
}

function assertBudgetForQuestion(label) {
  if (budget.qaRequests + 1 > cfg.maxQaRequests) {
    throw new Error(
      `预算耗尽：问答请求将超过上限 ${cfg.maxQaRequests}（已用 ${budget.qaRequests}），已停止。`,
    )
  }
  if (budget.knownTokens >= cfg.maxKnownTokens) {
    throw new Error(
      `预算耗尽：known tokens 已达上限 ${cfg.maxKnownTokens}（已用 ${budget.knownTokens}），已停止。`,
    )
  }
  console.log(
    `[budget] ${label} 前：问答 ${budget.qaRequests}/${cfg.maxQaRequests}，known tokens ${budget.knownTokens}/${cfg.maxKnownTokens}`,
  )
}

function accountQaRecord(rec, label) {
  const usage = rec.usage && typeof rec.usage === 'object' ? rec.usage : null
  const total =
    usage && Number.isFinite(Number(usage.total_tokens)) ? Number(usage.total_tokens) : null
  const entry = {
    take: cfg.take,
    label,
    at: new Date(rec.startedAt || Date.now()).toISOString(),
    url: rec.url || null,
    http_status: rec.httpStatus ?? null,
    outcome: rec.final?.outcome ?? null,
    code: rec.final?.code ?? rec.error?.code ?? null,
    route: rec.final?.route ?? null,
    stream_mode: rec.streamMode ?? null,
    usage: usage
      ? {
          prompt_tokens: usage.prompt_tokens ?? null,
          completion_tokens: usage.completion_tokens ?? null,
          total_tokens: usage.total_tokens ?? null,
        }
      : null,
    known_total_tokens: total,
    llm_attempts: rec.llm_attempts ?? null,
    llm_retries: rec.llm_retries ?? null,
    timing_ms: rec.timing && typeof rec.timing.total_ms === 'number' ? rec.timing.total_ms : null,
    conversation_id: rec.final?.conversation_id ?? null,
  }
  budget.qaRequests += 1
  if (total !== null) budget.knownTokens += total
  else budget.unknownUsageRequests += 1
  if (typeof rec.llm_attempts === 'number') budget.llmAttempts += rec.llm_attempts
  budget.entries.push(entry)
  saveBudget()
  console.log(
    `[budget] 记账 ${label}：+1 次，+${total ?? '未知'} tokens → 累计 ${budget.qaRequests}/${cfg.maxQaRequests} 次，${budget.knownTokens}/${cfg.maxKnownTokens} tokens`,
  )
}

/* 预检：本次 take 的提问数会否超上限 */
const plannedQuestions =
  (cfg.only.includes('q1') ? 1 : 0) + (cfg.only.includes('q2') ? 1 : 0) + (cfg.only.includes('q3') ? 1 : 0)
if (budget.qaRequests + plannedQuestions > cfg.maxQaRequests) {
  console.error(
    `预算不足：已用 ${budget.qaRequests} 次，本次计划 ${plannedQuestions} 次，上限 ${cfg.maxQaRequests}。`,
  )
  process.exit(3)
}
saveBudget()

/* ------------------------------ 录制时序与事件 ------------------------------ */
let T0 = Date.now()
const events = []

function mark(event, extra) {
  const relMs = Date.now() - T0
  const item = { event, relMs, relSec: Number((relMs / 1000).toFixed(3)), ...(extra || {}) }
  events.push(item)
  const extraText = extra ? ` ${JSON.stringify(extra)}` : ''
  console.log(`[t=${item.relSec.toFixed(3)}s] ${event}${extraText}`)
  return item
}

function eventTime(name) {
  const found = events.find((e) => e.event === name)
  if (!found) throw new Error(`timeline 缺少事件：${name}`)
  return found.relMs / 1000
}

/* ------------------------------ 页面注入脚本 ------------------------------ */
function initScript() {
  /* 1) 可见光标 + 点击涟漪（headless 录屏不绘制鼠标指针） */
  ;(function installCursorOverlay() {
    if (window.__demoCursorInstalled) return
    window.__demoCursorInstalled = true
    let cursor = null
    let ring = null
    function ensure() {
      if (cursor || !document.body) return
      const style = document.createElement('style')
      style.textContent = [
        '#demo-cursor{position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;',
        'filter:drop-shadow(0 3px 5px rgba(28,25,23,.35));will-change:transform;}',
        '#demo-click-ring{position:fixed;left:0;top:0;width:46px;height:46px;margin:-23px 0 0 -23px;',
        'border-radius:50%;border:3px solid rgba(15,118,110,.85);background:rgba(15,118,110,.16);',
        'z-index:2147483646;pointer-events:none;opacity:0;transform:scale(.3);}',
        '#demo-click-ring.is-on{animation:demo-click-ring .42s cubic-bezier(.2,.7,.3,1) forwards;}',
        '@keyframes demo-click-ring{0%{opacity:.95;transform:scale(.35)}100%{opacity:0;transform:scale(1.35)}}',
      ].join('')
      document.head.appendChild(style)
      ring = document.createElement('div')
      ring.id = 'demo-click-ring'
      cursor = document.createElement('div')
      cursor.id = 'demo-cursor'
      cursor.innerHTML =
        '<svg width="26" height="26" viewBox="0 0 26 26" fill="none" xmlns="http://www.w3.org/2000/svg">' +
        '<path d="M5 2.6 20.8 12.9l-6.9 1.5-3.6 6.3L5 2.6Z" fill="#FFFFFF" stroke="#1C1917" stroke-width="1.8" stroke-linejoin="round"/>' +
        '</svg>'
      document.body.appendChild(ring)
      document.body.appendChild(cursor)
    }
    document.addEventListener(
      'mousemove',
      (e) => {
        ensure()
        if (cursor) cursor.style.transform = `translate3d(${e.clientX - 5}px, ${e.clientY - 3}px, 0)`
      },
      true,
    )
    document.addEventListener(
      'mousedown',
      (e) => {
        ensure()
        if (!ring) return
        ring.style.left = `${e.clientX}px`
        ring.style.top = `${e.clientY}px`
        ring.classList.remove('is-on')
        void ring.offsetWidth
        ring.classList.add('is-on')
      },
      true,
    )
  })()

  /* 2) fetch 旁路：记录每次问答 SSE 的 usage / timing / outcome（不改变请求与响应） */
  ;(function installQaProbe() {
    if (window.__demoQaInstalled) return
    window.__demoQaInstalled = true
    window.__demoQa = []
    const origFetch = window.fetch ? window.fetch.bind(window) : null
    if (!origFetch) return
    const ASK_RE = /\/ask(?:\/stream)?(?:\?|$)/
    window.fetch = async function demoFetch(input, init) {
      const url = typeof input === 'string' ? input : (input && input.url) || ''
      const method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase()
      const res = await origFetch(input, init)
      if (!(method === 'POST' && ASK_RE.test(url))) return res
      const rec = {
        id: window.__demoQa.length,
        url,
        method,
        startedAt: Date.now(),
        httpStatus: res.status,
        ok: res.ok,
        tokens: 0,
        firstTokenAt: null,
        stages: [],
        finalAt: null,
        final: null,
        errorAt: null,
        error: null,
        usage: null,
        llm_attempts: null,
        llm_retries: null,
        timing: null,
        streamMode: null,
        completedAt: null,
      }
      window.__demoQa.push(rec)
      try {
        const clone = res.clone()
        const reader = clone.body.getReader()
        const decoder = new TextDecoder('utf-8')
        let buffer = ''
        ;(async () => {
          try {
            for (;;) {
              const { value, done } = await reader.read()
              if (done) break
              buffer += decoder.decode(value, { stream: true })
              let sep
              while ((sep = buffer.indexOf('\n\n')) >= 0) {
                const frame = buffer.slice(0, sep)
                buffer = buffer.slice(sep + 2)
                if (!frame.trim()) continue
                let evName = null
                const dataParts = []
                for (const rawLine of frame.split(/\r?\n/)) {
                  const line = rawLine.trimEnd()
                  if (line.startsWith('event:')) evName = line.slice(6).trim()
                  else if (line.startsWith('data:')) dataParts.push(line.slice(5).trimStart())
                }
                if (!dataParts.length) continue
                let payload = null
                try {
                  payload = JSON.parse(dataParts.join('\n'))
                } catch {
                  continue
                }
                const name = String((payload && payload.event) || evName || '')
                const now = Date.now()
                if (name === 'token') {
                  rec.tokens += 1
                  if (!rec.firstTokenAt) rec.firstTokenAt = now
                  if (payload && payload.stream_mode) rec.streamMode = payload.stream_mode
                } else if (name === 'stage') {
                  rec.stages.push({ stage: payload.stage || '', status: payload.status || '', at: now })
                } else if (name === 'final') {
                  const result = (payload && payload.result) || {}
                  rec.finalAt = now
                  if (payload.stream_mode) rec.streamMode = payload.stream_mode
                  rec.usage = payload.usage || null
                  rec.llm_attempts =
                    typeof payload.llm_attempts === 'number' ? payload.llm_attempts : null
                  rec.llm_retries =
                    typeof payload.llm_retries === 'number' ? payload.llm_retries : null
                  rec.timing = payload.timing || null
                  rec.final = {
                    outcome: payload.outcome ?? result.outcome ?? null,
                    code: payload.code ?? result.code ?? null,
                    route: payload.route ?? result.route ?? null,
                    grade: result.grade ?? payload.grade ?? null,
                    answer_len: String(payload.answer ?? result.answer ?? '').length,
                    citation_count: Array.isArray(payload.citations)
                      ? payload.citations.length
                      : Array.isArray(result.sources)
                        ? result.sources.length
                        : 0,
                    request_id: payload.request_id ?? result.request_id ?? null,
                    conversation_id: payload.conversation_id ?? result.conversation_id ?? null,
                    user_message_id: payload.user_message_id ?? null,
                    assistant_message_id: payload.assistant_message_id ?? null,
                  }
                } else if (name === 'error') {
                  rec.errorAt = now
                  const err = (payload && payload.error) || {}
                  rec.error = {
                    code: err.code ?? payload.code ?? null,
                    message: String(err.message ?? payload.message ?? '').slice(0, 400),
                    request_id: err.request_id ?? payload.request_id ?? null,
                  }
                }
              }
            }
            rec.completedAt = Date.now()
          } catch (e) {
            rec.streamError = String((e && e.message) || e)
            rec.completedAt = Date.now()
          }
        })()
      } catch (e) {
        rec.captureError = String((e && e.message) || e)
      }
      return res
    }
  })()
}

/* ------------------------------ 页面快照 ------------------------------ */
function pageSnapshot() {
  const cards = Array.from(document.querySelectorAll('.reading-card'))
  const last = cards.length ? cards[cards.length - 1] : null
  const txt = (el) => (el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : '')
  const stages = last
    ? Array.from(last.querySelectorAll('.stepper-step')).map((el) => ({
        label: txt(el.querySelector('.step-label')),
        cls: el.className,
      }))
    : []
  const drawerRoot = document.querySelector('.ant-drawer.ant-drawer-open')
  const drawer = {
    open: Boolean(drawerRoot),
    loading: Boolean(drawerRoot && drawerRoot.querySelector('.source-loading')),
    chunks: drawerRoot ? drawerRoot.querySelectorAll('.source-chunk').length : 0,
    empty: Boolean(drawerRoot && drawerRoot.querySelector('.source-empty')),
    fileName: drawerRoot ? txt(drawerRoot.querySelector('.source-file-name')) : '',
    extras: drawerRoot ? drawerRoot.querySelectorAll('.source-extra-list dt').length : 0,
    snippetLen: drawerRoot ? txt(drawerRoot.querySelector('.source-snippet')).length : 0,
  }
  const convRows = Array.from(document.querySelectorAll('.conv-row')).map((el) => ({
    text: txt(el).slice(0, 90),
    active: el.classList.contains('is-active'),
  }))
  const lastCard = last
    ? {
        cls: last.className,
        badge: txt(last.querySelector('.outcome-badge')),
        modeTags: Array.from(last.querySelectorAll('.mode-tag')).map(txt),
        stages,
        answerLen: txt(last.querySelector('.answer-body .markdown-body')).length,
        refusal: Boolean(last.querySelector('.refusal-card')),
        refusalText: txt(last.querySelector('.refusal-card')).slice(0, 200),
        gapBanner: Boolean(last.querySelector('.gap-banner')),
        citations: Array.from(last.querySelectorAll('.citation-bookmark')).map(txt),
        footer: txt(last.querySelector('.reading-foot')),
        streamCursor: Boolean(last.querySelector('.stream-cursor')),
      }
    : null
  const qa = (window.__demoQa || []).map((r) => ({
    id: r.id,
    url: r.url,
    startedAt: r.startedAt,
    httpStatus: r.httpStatus,
    ok: r.ok,
    tokens: r.tokens,
    firstTokenAt: r.firstTokenAt,
    stages: r.stages ? r.stages.length : 0,
    finalAt: r.finalAt,
    final: r.final,
    errorAt: r.errorAt,
    error: r.error,
    usage: r.usage,
    llm_attempts: r.llm_attempts,
    llm_retries: r.llm_retries,
    timing: r.timing,
    streamMode: r.streamMode,
    completedAt: r.completedAt,
    streamError: r.streamError || null,
    captureError: r.captureError || null,
  }))
  return {
    hash: location.hash,
    loginVisible: Boolean(document.querySelector('.login-page')),
    shellVisible: Boolean(document.querySelector('.app-shell')),
    welcomeVisible: Boolean(document.querySelector('.welcome-cover')),
    detailLoading: Boolean(document.querySelector('.state-center')),
    sending: Boolean(document.querySelector('.stop-button')),
    cardCount: cards.length,
    lastCard,
    convRows,
    drawer,
    libraryCards: document.querySelectorAll('.library-page .library-card').length,
    libraryChunkPill: txt(document.querySelector('.library-page .page-head .stat-pill')),
    qaCount: qa.length,
    qa,
    composerText: (document.querySelector('.ant-sender-input') || {}).value || '',
  }
}

async function runSnapshot(page) {
  return page.evaluate(pageSnapshot)
}

async function pollUntil(page, predicate, { timeoutMs = 30000, intervalMs = 60, label = 'condition' } = {}) {
  const started = Date.now()
  let snap = null
  for (;;) {
    snap = await runSnapshot(page)
    if (predicate(snap)) return snap
    if (Date.now() - started > timeoutMs) throw new Error(`超时等待：${label}`)
    await sleep(intervalMs)
  }
}

async function captureQc(page, name) {
  try {
    await page.screenshot({ path: path.join(qcDir, `${name}.png`) })
  } catch (e) {
    console.warn(`[qc] 截图失败 ${name}: ${(e && e.message) || e}`)
  }
}

/* ------------------------------ 鼠标与点击 ------------------------------ */
let mousePos = { x: 1580, y: 800 }

async function moveTo(page, x, y, { steps = 20, duration = 380 } = {}) {
  const from = { ...mousePos }
  const n = Math.max(1, steps)
  const perStep = Math.max(4, Math.round(duration / n))
  for (let i = 1; i <= n; i += 1) {
    const p = i / n
    const eased = p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2
    await page.mouse.move(from.x + (x - from.x) * eased, from.y + (y - from.y) * eased)
    await sleep(perStep)
  }
  mousePos = { x, y }
}

async function clickAt(page, x, y, { moveDuration = 400, steps = 20, pressMs = 75, settleMs = 30 } = {}) {
  await moveTo(page, x, y, { duration: moveDuration, steps })
  await sleep(70)
  await page.mouse.down()
  await sleep(pressMs)
  await page.mouse.up()
  if (settleMs) await sleep(settleMs)
}

async function centerOf(page, locator, label) {
  await locator.waitFor({ state: 'visible', timeout: 15000 })
  const box = await locator.boundingBox()
  if (!box) throw new Error(`无法定位元素：${label}`)
  return { x: box.x + box.width / 2, y: box.y + box.height / 2, box }
}

/** 若元素在气泡滚动区下方被遮挡，则让滚动容器平滑滚到可见位置（不用硬跳转） */
async function ensureInChatViewport(page, locator, label) {
  const box = await locator.boundingBox()
  if (!box) throw new Error(`无法定位元素：${label}`)
  if (box.y >= 100 && box.y + box.height <= 905) return
  const delta = box.y + box.height - 860
  if (delta > 0) {
    await page.evaluate((dy) => {
      const scroller = document.querySelector('.messages-host') || document.querySelector('.chat-stage')
      const target =
        (scroller && scroller.scrollHeight > scroller.clientHeight && scroller) ||
        Array.from(document.querySelectorAll('.ant-bubble-list, .messages-host, .chat-stage')).find(
          (el) => el.scrollHeight > el.clientHeight + 4,
        )
      if (target) target.scrollBy({ top: dy, behavior: 'smooth' })
      else window.scrollBy({ top: dy, behavior: 'smooth' })
    }, delta)
    await sleep(520)
  }
}

/* ------------------------------ 问答等待 ------------------------------ */
function rel(rec, key) {
  return rec && typeof rec[key] === 'number' ? Number(((rec[key] - T0) / 1000).toFixed(3)) : null
}

function slimQaRecord(rec) {
  return {
    id: rec.id ?? null,
    url: rec.url ?? null,
    httpStatus: rec.httpStatus ?? null,
    startedRel: rel(rec, 'startedAt'),
    firstTokenRel: rel(rec, 'firstTokenAt'),
    finalRel: rel(rec, 'finalAt'),
    errorRel: rel(rec, 'errorAt'),
    completedRel: rel(rec, 'completedAt'),
    tokens: rec.tokens ?? 0,
    final: rec.final ?? null,
    error: rec.error ?? null,
    usage: rec.usage ?? null,
    llm_attempts: rec.llm_attempts ?? null,
    llm_retries: rec.llm_retries ?? null,
    timing: rec.timing ?? null,
    streamMode: rec.streamMode ?? null,
    streamError: rec.streamError ?? null,
  }
}

async function waitForAnswer(page, { label, expectedCards, timeoutMs = 150000 }) {
  const started = Date.now()
  let sawStages = false
  let sawToken = false
  for (;;) {
    const snap = await runSnapshot(page)
    const card = snap.lastCard
    if (snap.cardCount >= expectedCards && card) {
      if (!sawStages && (card.stages.length > 0 || card.answerLen > 0 || card.refusal)) {
        sawStages = true
        mark(`${label}_first_stage`, { stages: card.stages.map((s) => s.label) })
      }
      if (!sawToken && (card.answerLen > 0 || card.refusal)) {
        sawToken = true
        mark(`${label}_first_token`, { answerLen: card.answerLen, refusal: card.refusal })
      }
      const finished =
        !snap.sending &&
        snap.cardCount >= expectedCards &&
        /status-(done|error|cancelled)/.test(card.cls)
      if (finished) {
        // 等 SSE 旁路把 final 记录写完
        let qa = null
        const qaStarted = Date.now()
        for (;;) {
          const s2 = await runSnapshot(page)
          const last = s2.qa[s2.qa.length - 1]
          if (last && (last.completedAt != null || last.errorAt != null || last.finalAt != null)) {
            qa = last
            if (last.completedAt != null) break
          }
          if (Date.now() - qaStarted > 5000) {
            qa = last || null
            break
          }
          await sleep(80)
        }
        return { snap, qa }
      }
    }
    if (Date.now() - started > timeoutMs) {
      throw new Error(`超时等待 ${label} 的回答（>${timeoutMs}ms）`)
    }
    await sleep(55)
  }
}

/* ------------------------------ 主流程 ------------------------------ */
const require = createRequire(import.meta.url)
const { chromium } = require(cfg.playwright)

const timeline = {
  take: cfg.take,
  baseUrl: cfg.baseUrl,
  createdAt: new Date().toISOString(),
  questions: QUESTIONS,
  recording: null,
  events,
  qa: [],
  budgetSnapshot: null,
}

let browser = null
let context = null
let page = null
let mainError = null

try {
  browser = await chromium.launch({
    executablePath: cfg.chrome,
    headless: true,
    args: ['--force-device-scale-factor=1', '--hide-scrollbars', '--disable-features=Translate,msEdgeTranslate'],
  })
  context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    recordVideo: { dir: videoDir, size: { width: 1920, height: 1080 } },
  })
  page = await context.newPage()
  T0 = Date.now()
  const pageCreatedWall = Date.now()
  await page.addInitScript(initScript)
  page.on('pageerror', (e) => console.warn('[pageerror]', String(e).slice(0, 300)))

  /* ---- 0. 打开登录页，等待完全稳定（这段会被 build 剪掉） ---- */
  await page.goto(cfg.baseUrl, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.login-page', { state: 'visible', timeout: 30000 })
  await page.evaluate(() => (document.fonts && document.fonts.ready ? document.fonts.ready : null))
  await page.mouse.move(mousePos.x, mousePos.y)
  await sleep(1100)
  mark('login_visible')
  await sleep(650)
  mark('login_ready')

  /* ---- 1. 登录（管理员，拟人输入；密码全程掩码） ---- */
  const userInput = page.locator('#login-account')
  const userBox = await userInput.boundingBox()
  if (!userBox) throw new Error('找不到管理员用户名输入框')
  await clickAt(page, userBox.x + userBox.width / 2, userBox.y + userBox.height / 2, {
    moveDuration: 460,
  })
  await sleep(150)
  await moveTo(page, userBox.x + userBox.width - 64, userBox.y - 28, { duration: 240, steps: 12 })
  await sleep(80)
  mark('login_user_type_start')
  await page.keyboard.type(cfg.user, { delay: 95 })
  mark('login_user_type_end')
  await sleep(280)

  const passInput = page.locator('#login-password')
  const passBox = await passInput.boundingBox()
  if (!passBox) throw new Error('找不到密码输入框')
  await clickAt(page, passBox.x + passBox.width / 2, passBox.y + passBox.height / 2, {
    moveDuration: 360,
  })
  await sleep(150)
  await moveTo(page, passBox.x + passBox.width - 64, passBox.y - 28, { duration: 220, steps: 10 })
  await sleep(80)
  mark('login_pass_type_start')
  await page.keyboard.type(cfg.password, { delay: 55 })
  mark('login_pass_type_end')
  await sleep(300)

  const submitBox = await centerOf(page, page.locator('.login-submit'), '登录按钮')
  await moveTo(page, submitBox.x, submitBox.y, { duration: 420 })
  await sleep(80)
  mark('login_submit_click')
  await page.mouse.down()
  await sleep(80)
  await page.mouse.up()

  await page.waitForSelector('.app-shell', { state: 'visible', timeout: 30000 })
  const afterLogin = await pollUntil(
    page,
    (s) => s.shellVisible && (s.welcomeVisible || s.cardCount > 0) && !s.detailLoading && !s.sending,
    { timeoutMs: 30000, label: '登录后工作区就绪' },
  )
  if (!afterLogin.welcomeVisible) {
    throw new Error('登录后不是空白新会话（已有历史会话）。请先用 cleanup_demo_sessions.mjs 清理演示会话再录制。')
  }
  await sleep(600)
  mark('shell_ready', { convRows: afterLogin.convRows.length })

  /* ---- 2. 第一问：BM25 的 b 参数（检索算法）---- */
  async function typeAndSend({ label, text, typeDelayMs, moveDuration = 460 }) {
    const inputLoc = page.locator('.ant-sender-input').first()
    const ib = await inputLoc.boundingBox()
    if (!ib) throw new Error('找不到输入框 .ant-sender-input')
    await clickAt(page, ib.x + ib.width * 0.42, ib.y + ib.height / 2, {
      moveDuration,
      steps: 22,
    })
    await sleep(140)
    await moveTo(page, ib.x + ib.width - 160, ib.y - 16, { duration: 220, steps: 10 })
    await sleep(90)
    mark(`${label}_type_start`)
    await page.keyboard.type(text, { delay: typeDelayMs })
    mark(`${label}_type_end`, { length: text.length })
    await sleep(240)
    const sendBox = await centerOf(page, page.locator('.send-button'), '发送按钮')
    await moveTo(page, sendBox.x, sendBox.y, { duration: 320, steps: 16 })
    await sleep(90)
    mark(`${label}_send`)
    await page.mouse.down()
    await sleep(75)
    await page.mouse.up()
  }

  if (cfg.only.includes('q1')) {
    assertBudgetForQuestion('q1')
    await typeAndSend({ label: 'q1', text: QUESTIONS.q1, typeDelayMs: 34 })
    // 发送后把光标移到右侧空白区，避免遮挡回答
    await moveTo(page, 1660, 500, { duration: 460, steps: 22 })
    const { snap: s1, qa: qa1 } = await waitForAnswer(page, { label: 'q1', expectedCards: 1 })
    if (!qa1) throw new Error('q1 未捕获到 SSE 旁路记录')
    accountQaRecord(qa1, 'q1')
    mark('q1_final', {
      outcome: qa1.final?.outcome ?? null,
      code: qa1.final?.code ?? null,
      route: qa1.final?.route ?? null,
      streamMode: qa1.streamMode ?? null,
      usage: qa1.usage ?? null,
      citations: s1.lastCard?.citations ?? [],
      badge: s1.lastCard?.badge ?? null,
      answerLen: s1.lastCard?.answerLen ?? 0,
      refusal: s1.lastCard?.refusal ?? false,
      stageLabels: (s1.lastCard?.stages || []).map((s) => s.label),
    })
    await captureQc(page, 'q1-answer')
    if (s1.lastCard?.refusal || (s1.lastCard?.citations || []).length === 0) {
      console.warn('[q1] 警告：预期带引用的回答，实际见上方 q1_final 记录。')
    }

    /* ---- 引用书签 → 出处阅读抽屉 ---- */
    await sleep(1150)
    const citeLoc = page.locator('.reading-card .citation-bookmark').first()
    await ensureInChatViewport(page, citeLoc, '引用书签')
    const citeBox = await centerOf(page, citeLoc, '引用书签')
    mark('q1_drawer_click')
    await clickAt(page, citeBox.x, citeBox.y, { moveDuration: 480, steps: 22 })
    await pollUntil(page, (s) => s.drawer.open, { timeoutMs: 10000, label: '出处抽屉打开' })
    mark('q1_drawer_open')
    const drawerLoaded = await pollUntil(
      page,
      (s) => s.drawer.open && !s.drawer.loading && (s.drawer.chunks > 0 || s.drawer.empty),
      { timeoutMs: 10000, label: '出处抽屉片段加载' },
    )
    mark('q1_drawer_loaded', {
      fileName: drawerLoaded.drawer.fileName,
      chunks: drawerLoaded.drawer.chunks,
      extras: drawerLoaded.drawer.extras,
      snippetLen: drawerLoaded.drawer.snippetLen,
    })
    await sleep(2500)
    await captureQc(page, 'q1-drawer')
    const closeBox = await centerOf(
      page,
      page.locator('.ant-drawer-open .ant-drawer-close'),
      '抽屉关闭按钮',
    )
    mark('q1_drawer_close_click')
    await clickAt(page, closeBox.x, closeBox.y, { moveDuration: 460, steps: 22 })
    await pollUntil(page, (s) => !s.drawer.open, { timeoutMs: 10000, label: '出处抽屉关闭' })
    mark('q1_drawer_closed')
    await sleep(750)
  }

  /* ---- 3. 第二问：同会话指代追问 ---- */
  if (cfg.only.includes('q2')) {
    assertBudgetForQuestion('q2')
    const cardsBefore = (await runSnapshot(page)).cardCount
    await typeAndSend({ label: 'q2', text: QUESTIONS.q2, typeDelayMs: 36, moveDuration: 500 })
    await moveTo(page, 1660, 560, { duration: 440, steps: 20 })
    const { snap: s2, qa: qa2 } = await waitForAnswer(page, {
      label: 'q2',
      expectedCards: cardsBefore + 1,
    })
    if (!qa2) throw new Error('q2 未捕获到 SSE 旁路记录')
    accountQaRecord(qa2, 'q2')
    mark('q2_final', {
      outcome: qa2.final?.outcome ?? null,
      code: qa2.final?.code ?? null,
      route: qa2.final?.route ?? null,
      streamMode: qa2.streamMode ?? null,
      usage: qa2.usage ?? null,
      citations: s2.lastCard?.citations ?? [],
      badge: s2.lastCard?.badge ?? null,
      answerLen: s2.lastCard?.answerLen ?? 0,
      refusal: s2.lastCard?.refusal ?? false,
    })
    await captureQc(page, 'q2-answer')
    await sleep(3000)
  }

  /* ---- 4. 第三问：新建会话，笔记外问题 → 证据门语义拒答 ---- */
  if (cfg.only.includes('q3')) {
    assertBudgetForQuestion('q3')
    const newBox = await centerOf(page, page.locator('.new-chat-btn'), '新建会话按钮')
    mark('q3_newchat_click')
    await clickAt(page, newBox.x, newBox.y, { moveDuration: 500, steps: 22 })
    await pollUntil(page, (s) => s.welcomeVisible && s.cardCount === 0 && !s.detailLoading, {
      timeoutMs: 10000,
      label: '新建会话空白页',
    })
    await sleep(620)
    mark('q3_newchat_ready')
    await typeAndSend({ label: 'q3', text: QUESTIONS.q3, typeDelayMs: 34, moveDuration: 480 })
    await moveTo(page, 1660, 520, { duration: 440, steps: 20 })
    const { snap: s3, qa: qa3 } = await waitForAnswer(page, { label: 'q3', expectedCards: 1 })
    if (!qa3) throw new Error('q3 未捕获到 SSE 旁路记录')
    accountQaRecord(qa3, 'q3')
    mark('q3_final', {
      outcome: qa3.final?.outcome ?? null,
      code: qa3.final?.code ?? null,
      route: qa3.final?.route ?? null,
      streamMode: qa3.streamMode ?? null,
      usage: qa3.usage ?? null,
      badge: s3.lastCard?.badge ?? null,
      refusal: s3.lastCard?.refusal ?? false,
      refusalText: s3.lastCard?.refusalText ?? null,
      citations: s3.lastCard?.citations ?? [],
    })
    await sleep(250)
    mark('q3_refusal_shown', {
      refusal: s3.lastCard?.refusal ?? false,
      badge: s3.lastCard?.badge ?? null,
      code: qa3.final?.code ?? qa3.error?.code ?? null,
    })
    await captureQc(page, 'q3-refusal')
    await sleep(3200)

    /* ---- 5. 点击左侧历史会话切回第一问 ---- */
    const rows = (await runSnapshot(page)).convRows
    const targetText = 'BM25'
    const historyLoc = page.locator('.conv-row', { hasText: targetText }).first()
    const historyBox = await centerOf(page, historyLoc, '历史会话（BM25）')
    mark('history_click', { convRows: rows.map((r) => r.text) })
    await clickAt(page, historyBox.x, historyBox.y, { moveDuration: 520, steps: 24 })
    await pollUntil(
      page,
      (s) =>
        !s.detailLoading &&
        !s.welcomeVisible &&
        s.cardCount >= 2 &&
        s.lastCard &&
        /status-done/.test(s.lastCard.cls),
      { timeoutMs: 15000, label: '历史会话回显' },
    )
    await sleep(350)
    const sHist = await runSnapshot(page)
    mark('history_loaded', {
      cardCount: sHist.cardCount,
      citations: sHist.lastCard?.citations ?? [],
      badge: sHist.lastCard?.badge ?? null,
    })
    await captureQc(page, 'history')
    await sleep(3200)

    /* ---- 6. 知识资料库只读快览 ---- */
    const navLoc = page.locator('.study-nav-item', { hasText: '知识资料库' }).first()
    const navBox = await centerOf(page, navLoc, '知识资料库导航')
    mark('library_click')
    await clickAt(page, navBox.x, navBox.y, { moveDuration: 520, steps: 24 })
    const sLib = await pollUntil(page, (s) => s.libraryCards >= 5 && s.libraryChunkPill.includes('130'), {
      timeoutMs: 15000,
      label: '知识资料库加载',
    })
    await sleep(450)
    mark('library_ready', {
      cards: sLib.libraryCards,
      chunkPill: sLib.libraryChunkPill,
    })
    await captureQc(page, 'library')
    await sleep(3400)
  }

  await sleep(450)
  mark('end_mark')
  await captureQc(page, 'final-state')
} catch (err) {
  mainError = err
  try {
    mark('error', { message: String((err && err.message) || err).slice(0, 300) })
    if (page) await captureQc(page, 'error-state')
  } catch {
    /* ignore */
  }
} finally {
  let videoPath = null
  let closeStartRelMs = null
  let closeEndRelMs = null
  try {
    if (page) {
      const video = page.video()
      closeStartRelMs = Date.now() - T0
      await context.close()
      closeEndRelMs = Date.now() - T0
      videoPath = await video.path()
    } else if (context) {
      await context.close()
    }
  } catch (e) {
    console.warn('[close] 关闭浏览器上下文异常：', (e && e.message) || e)
  }
  try {
    if (browser) await browser.close()
  } catch {
    /* ignore */
  }

  timeline.recording = {
    rawVideo: videoPath,
    pageCreatedWall: T0,
    closeStartRelMs,
    closeEndRelMs,
    rawVideoBytes: videoPath && fs.existsSync(videoPath) ? fs.statSync(videoPath).size : null,
  }
  timeline.budgetSnapshot = {
    qaRequests: budget.qaRequests,
    knownTokens: budget.knownTokens,
    unknownUsageRequests: budget.unknownUsageRequests,
    llmAttempts: budget.llmAttempts,
    limits: budget.limits,
  }
  timeline.finishedAt = new Date().toISOString()
  timeline.error = mainError ? String(mainError.message || mainError) : null
  const timelinePath = path.join(takeDir, 'timeline.json')
  fs.writeFileSync(timelinePath, JSON.stringify(timeline, null, 2), 'utf8')
  console.log(`\n时间线已写入：${timelinePath}`)
  console.log(`原始录屏：${videoPath || '(未生成)'}`)
  console.log(
    `累计用量：问答 ${budget.qaRequests}/${cfg.maxQaRequests} 次 · known tokens ${budget.knownTokens}/${cfg.maxKnownTokens}`,
  )
  if (mainError) {
    console.error(`\n录制失败：${mainError.message || mainError}`)
    process.exitCode = 1
  }
}
