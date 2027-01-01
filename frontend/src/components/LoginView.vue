<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Button, Input } from 'ant-design-vue'
import { useConversationsStore } from '@/stores/conversations'
import { isRateLimitInfo, toUiError } from '@/utils/errors'
import type { UiErrorInfo } from '@/types/ui'
import { useHashRoute } from '@/composables/useHashRoute'

const store = useConversationsStore()
const { navigate } = useHashRoute()

const account = ref('')
const password = ref('')
const showPassword = ref(false)
const submitting = ref(false)
const error = ref<UiErrorInfo | null>(null)
const errorNonce = ref(0)
const capsLock = ref(false)
const shaking = ref(false)
const limitUntil = ref(0)
const guestSubmitting = ref(false)
const guestError = ref<UiErrorInfo | null>(null)
const guestLimitUntil = ref(0)
const now = ref(Date.now())

let timer: ReturnType<typeof setInterval> | null = null
let shakeTimer: ReturnType<typeof setTimeout> | null = null

const remaining = computed(() =>
  limitUntil.value > now.value
    ? Math.max(1, Math.ceil((limitUntil.value - now.value) / 1000))
    : 0,
)

const busy = computed(() => submitting.value || remaining.value > 0)
const guestRemaining = computed(() =>
  guestLimitUntil.value > now.value
    ? Math.max(1, Math.ceil((guestLimitUntil.value - now.value) / 1000))
    : 0,
)
const guestBusy = computed(() => guestSubmitting.value || guestRemaining.value > 0)

const guestErrorText = computed(() => {
  const info = guestError.value
  if (!info) return ''
  if (isRateLimitInfo(info)) {
    if (guestRemaining.value > 0) {
      return `当前进入体验较频繁，请 ${guestRemaining.value} 秒后再试`
    }
    return '当前进入体验较频繁，请稍后再试'
  }
  if (info.status === 403 || info.code === 'FORBIDDEN') {
    return '访客体验暂未开放，请使用管理员账号登录或联系管理员'
  }
  if (info.status === 0 || info.code === 'NETWORK_ERROR') {
    return '无法连接后端服务，请确认服务运行后重试'
  }
  return info.message || '访客入口暂时不可用，请稍后重试'
})

const guestActionLabel = computed(() => {
  if (guestRemaining.value > 0) return `请稍候 ${guestRemaining.value} 秒`
  if (guestSubmitting.value) return '正在进入…'
  return '访客进入'
})

function stopTimer(): void {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function startTimer(): void {
  if (timer) return
  timer = setInterval(() => {
    now.value = Date.now()
    let active = false
    if (limitUntil.value > 0 && now.value >= limitUntil.value) {
      limitUntil.value = 0
      if (error.value && isRateLimitInfo(error.value)) {
        error.value = null
      }
    }
    if (guestLimitUntil.value > 0 && now.value >= guestLimitUntil.value) {
      guestLimitUntil.value = 0
      if (guestError.value && isRateLimitInfo(guestError.value)) {
        guestError.value = null
      }
    }
    if (limitUntil.value > now.value || guestLimitUntil.value > now.value) active = true
    if (!active) stopTimer()
  }, 250)
}

watch([limitUntil, guestLimitUntil], ([until, guestUntil]) => {
  now.value = Date.now()
  if (until > now.value || guestUntil > now.value) startTimer()
  else stopTimer()
})

onBeforeUnmount(() => {
  stopTimer()
  if (shakeTimer) clearTimeout(shakeTimer)
})

function triggerShake(): void {
  shaking.value = false
  if (shakeTimer) clearTimeout(shakeTimer)
  shakeTimer = setTimeout(() => {
    shaking.value = true
    shakeTimer = setTimeout(() => {
      shaking.value = false
    }, 460)
  }, 16)
}

function updateCaps(event: KeyboardEvent): void {
  if (typeof event.getModifierState === 'function') {
    capsLock.value = event.getModifierState('CapsLock')
  }
}

const errorTitle = computed(() => {
  const info = error.value
  if (!info) return ''
  if (info.code === 'AUTH_FAILED' || info.status === 401) return '用户名或密码不正确'
  if (isRateLimitInfo(info)) return '登录尝试过于频繁'
  if (info.code === 'AUTH_NOT_CONFIGURED') return '服务端尚未配置管理员凭据'
  if (info.code === 'INVALID_PARAMETER') return '请完整填写登录信息'
  if (info.code === 'NETWORK_ERROR' || info.status === 0) return '无法连接后端服务'
  return '登录未成功'
})

const errorDescription = computed(() => {
  const info = error.value
  if (!info) return ''
  if (info.code === 'AUTH_FAILED' || info.status === 401) {
    return '请核对管理员用户名与密码后重试；连续失败会触发短暂限流。'
  }
  if (isRateLimitInfo(info)) {
    if (remaining.value > 0) {
      return `连续尝试次数过多，请在 ${remaining.value} 秒后重试（按服务端 Retry-After 计时）。`
    }
    return info.message || '请稍候再试。'
  }
  if (info.code === 'AUTH_NOT_CONFIGURED') {
    return '请在服务端设置 ADMIN_PASSWORD_HASH 后重启服务，再回来登录。'
  }
  if (info.code === 'INVALID_PARAMETER') {
    return info.message || '请输入管理员用户名和密码。'
  }
  if (info.code === 'NETWORK_ERROR' || info.status === 0) {
    return '请确认服务正在运行、网络可访问后重试。'
  }
  return info.message || '请稍后重试。'
})

const errorRequestId = computed(() => {
  const info = error.value
  if (!info || info.code === 'AUTH_FAILED' || isRateLimitInfo(info)) return ''
  return info.requestId ?? ''
})

const submitLabel = computed(() => {
  if (submitting.value) return '正在验证…'
  if (remaining.value > 0) return `请稍候 ${remaining.value} 秒`
  return '进入书房'
})

const noticeText = computed(() => {
  if (store.pendingAuthQuestion) {
    return '登录成功后将自动恢复刚才的提问并继续生成。'
  }
  if (store.authMessage) {
    return '登录状态已失效，请重新登录后继续。'
  }
  return ''
})

const pendingQuestionPreview = computed(() => {
  const question = store.pendingAuthQuestion
  if (!question) return ''
  const compact = question.replace(/\s+/g, ' ').trim()
  return compact.length > 42 ? `${compact.slice(0, 42)}…` : compact
})

async function submit(): Promise<void> {
  if (busy.value) return
  const name = account.value.trim()
  if (!name || !password.value) {
    error.value = {
      code: 'INVALID_PARAMETER',
      message: !name ? '请输入管理员用户名。' : '请输入管理员密码。',
    }
    errorNonce.value += 1
    return
  }
  submitting.value = true
  error.value = null
  const attemptedName = name
  try {
    await store.login(attemptedName, password.value)
    password.value = ''
    account.value = ''
    error.value = null
  } catch (err) {
    const info = toUiError(err)
    error.value = info
    errorNonce.value += 1
    if (info.code === 'AUTH_FAILED' || info.status === 401) {
      triggerShake()
    }
    if (isRateLimitInfo(info)) {
      const seconds =
        typeof info.retryAfterSeconds === 'number' && info.retryAfterSeconds > 0
          ? Math.ceil(info.retryAfterSeconds)
          : 30
      now.value = Date.now()
      limitUntil.value = now.value + seconds * 1000
      if (!timer) startTimer()
    }
  } finally {
    submitting.value = false
  }
}

async function enterAsGuest(): Promise<void> {
  if (guestBusy.value || submitting.value) return
  guestSubmitting.value = true
  guestError.value = null
  try {
    const ok = await store.loginAsGuest()
    if (ok) {
      error.value = null
      navigate('chat')
    } else {
      guestError.value = {
        code: 'AUTH_REQUIRED',
        message: '访客空间初始化失败，请稍后重试',
      }
    }
  } catch (err) {
    const info = toUiError(err)
    guestError.value = info
    if (isRateLimitInfo(info)) {
      const seconds =
        typeof info.retryAfterSeconds === 'number' && info.retryAfterSeconds > 0
          ? Math.ceil(info.retryAfterSeconds)
          : 30
      now.value = Date.now()
      guestLimitUntil.value = now.value + seconds * 1000
      if (!timer) startTimer()
    }
  } finally {
    guestSubmitting.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <header class="login-topbar">
      <div class="login-brand">
        <span class="login-brand-mark" aria-hidden="true">
          <svg viewBox="0 0 44 44" width="34" height="34" fill="none">
            <rect x="1" y="1" width="42" height="42" rx="12" fill="#0F766E" />
            <path
              d="M10.5 14.2c4.2-1.2 7.8-.4 11.5 1.7 3.7-2.1 7.3-2.9 11.5-1.7v15.4c-4.2-1.2-7.8-.4-11.5 1.7-3.7-2.1-7.3-2.9-11.5-1.7V14.2Z"
              stroke="#FAF8F4"
              stroke-width="1.6"
              stroke-linejoin="round"
            />
            <path d="M22 15.9v15.4" stroke="#FAF8F4" stroke-width="1.6" stroke-linecap="round" />
            <circle cx="27.4" cy="18.4" r="4.3" stroke="#F5D9A8" stroke-width="1.4" />
            <path d="m29.2 16.6-1.6 3-2.7 1.2 1.6-2.9 2.7-1.3Z" fill="#F5D9A8" />
          </svg>
        </span>
        <span class="login-brand-name">LLM Compass</span>
        <span class="login-brand-divider" aria-hidden="true"></span>
        <span class="login-brand-sub">知识证据书房</span>
      </div>
      <div class="login-top-meta">
        <span class="login-meta-dot" aria-hidden="true"></span>
        Evidence Notebook · 本地可信问答
      </div>
    </header>

    <main class="login-main">
      <section class="login-editorial" aria-label="产品介绍">
        <div class="login-editorial-copy">
          <p class="login-eyebrow">EVIDENCE NOTEBOOK · 知识证据书房</p>
          <h1 class="login-title">
            让每一个回答，<br />
            都能翻回原文那一页。
          </h1>
          <p class="login-lede">
            从你的学习笔记出发：先检索片段，再逐条核对证据，最后才组织回答。
            有据可查的答案附上引用书签；证据不足时，它会温和而明确地告诉你“查无实据”，不编造、不硬答。
          </p>
        </div>

        <figure class="diagram-card">
          <figcaption class="diagram-head">
            <span class="diagram-title">可信问答如何发生</span>
            <span class="diagram-kicker">Evidence Chain</span>
          </figcaption>
          <svg
            class="diagram-svg"
            viewBox="0 0 640 356"
            role="img"
            aria-label="可信问答流程示意：问题经检索笔记片段、证据覆盖核对，分流为带引用的回答或证据不足时的温和拒答"
          >
            <defs>
              <linearGradient id="lv-paper" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stop-color="#FFFEFB" />
                <stop offset="1" stop-color="#FCF8F0" />
              </linearGradient>
              <linearGradient id="lv-teal-line" x1="0" y1="0" x2="1" y2="0">
                <stop offset="0" stop-color="#0F766E" stop-opacity="0.25" />
                <stop offset="1" stop-color="#0F766E" stop-opacity="0.85" />
              </linearGradient>
              <radialGradient id="lv-glow" cx="0.5" cy="0.5" r="0.5">
                <stop offset="0" stop-color="#0F766E" stop-opacity="0.28" />
                <stop offset="1" stop-color="#0F766E" stop-opacity="0" />
              </radialGradient>
              <filter id="lv-shadow" x="-20%" y="-20%" width="140%" height="150%">
                <feDropShadow dx="0" dy="6" stdDeviation="8" flood-color="#3F2E1C" flood-opacity="0.09" />
              </filter>
              <filter id="lv-soft" x="-40%" y="-40%" width="180%" height="180%">
                <feGaussianBlur stdDeviation="12" />
              </filter>
            </defs>

            <!-- 纸面底纹与柔光 -->
            <circle cx="520" cy="86" r="78" fill="url(#lv-glow)" />
            <path
              d="M20 330h600"
              stroke="#E5DCCB"
              stroke-width="1"
              stroke-dasharray="2 6"
              stroke-linecap="round"
            />
            <g fill="#D8CDBB" opacity="0.7">
              <circle cx="32" cy="26" r="1.4" />
              <circle cx="48" cy="26" r="1.4" />
              <circle cx="64" cy="26" r="1.4" />
              <circle cx="32" cy="42" r="1.4" />
              <circle cx="48" cy="42" r="1.4" />
              <circle cx="64" cy="42" r="1.4" />
            </g>

            <!-- 连线：问题 → 检索 → 核对 -->
            <path
              d="M186 68h44"
              stroke="url(#lv-teal-line)"
              stroke-width="1.8"
              stroke-linecap="round"
              fill="none"
            />
            <path d="m226 64 5 4-5 4" stroke="#0F766E" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" fill="none" />
            <path
              d="M398 68h44"
              stroke="url(#lv-teal-line)"
              stroke-width="1.8"
              stroke-linecap="round"
              fill="none"
            />
            <path d="m438 64 5 4-5 4" stroke="#0F766E" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" fill="none" />

            <!-- 连线：核对 → 分支 -->
            <path
              d="M520 108v24c0 10-8 18-18 18h-64c-30 0-52 16-64 38"
              stroke="#0F766E"
              stroke-width="1.6"
              stroke-linecap="round"
              fill="none"
              opacity="0.62"
            />
            <path
              d="M520 150c0 18 6 34 18 46"
              stroke="#7C8FA6"
              stroke-width="1.6"
              stroke-linecap="round"
              fill="none"
              stroke-dasharray="4 5"
              opacity="0.75"
            />
            <path d="m366 180 8 8-10 4" stroke="#0F766E" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" fill="none" opacity="0.8" />
            <path d="m534 191 5 8-9 1" stroke="#7C8FA6" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" fill="none" opacity="0.85" />

            <!-- 节点 1：你的问题 -->
            <g filter="url(#lv-shadow)">
              <rect x="32" y="28" width="154" height="80" rx="16" fill="url(#lv-paper)" stroke="#E0D6C5" />
            </g>
            <rect x="48" y="44" width="30" height="30" rx="9" fill="#E7F2F0" />
            <path
              d="M56 53.5h14v9.5h-7l-3.6 3v-3H56v-9.5Z"
              stroke="#0F766E"
              stroke-width="1.5"
              stroke-linejoin="round"
              fill="none"
            />
            <text x="88" y="58" font-size="14.5" font-weight="650" fill="#292524">你的问题</text>
            <text x="88" y="77" font-size="11" fill="#78716C">学习笔记里的疑问</text>
            <text x="48" y="98" font-size="10" fill="#A8A29E" letter-spacing="1.2">QUESTION</text>

            <!-- 节点 2：检索笔记片段 -->
            <g filter="url(#lv-shadow)">
              <rect x="238" y="24" width="160" height="88" rx="16" fill="#F4EFE4" stroke="#E4DACA" />
              <rect x="232" y="30" width="160" height="82" rx="16" fill="url(#lv-paper)" stroke="#E0D6C5" />
            </g>
            <rect x="244" y="42" width="26" height="26" rx="8" fill="#E7F2F0" />
            <path d="M251 50h12M251 55h12M251 60h8" stroke="#0F766E" stroke-width="1.5" stroke-linecap="round" />
            <text x="280" y="55" font-size="14.5" font-weight="650" fill="#292524">检索笔记片段</text>
            <text x="280" y="73" font-size="11" fill="#78716C">BM25 + 向量混合召回</text>
            <g>
              <rect x="250" y="84" width="54" height="18" rx="9" fill="#F1EADF" />
              <text x="277" y="96.5" font-size="9.5" fill="#57534E" text-anchor="middle">片段 01</text>
              <rect x="310" y="84" width="54" height="18" rx="9" fill="#F1EADF" />
              <text x="337" y="96.5" font-size="9.5" fill="#57534E" text-anchor="middle">片段 02</text>
            </g>

            <!-- 节点 3：证据覆盖核对 -->
            <circle cx="520" cy="68" r="58" fill="#0F766E" opacity="0.12" filter="url(#lv-soft)" class="diagram-pulse" />
            <g filter="url(#lv-shadow)">
              <rect x="438" y="24" width="164" height="88" rx="18" fill="#FFFEFB" stroke="#0F766E" stroke-opacity="0.55" stroke-width="1.4" />
            </g>
            <circle cx="466" cy="56" r="14" fill="#0F766E" />
            <path d="m460 56.5 4 4 8-8.5" stroke="#FAF8F4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none" />
            <text x="488" y="54" font-size="14.5" font-weight="650" fill="#292524">证据覆盖核对</text>
            <text x="488" y="71" font-size="11" fill="#78716C">逐事实判断“有据”</text>
            <g>
              <rect x="452" y="84" width="64" height="18" rx="9" fill="#E7F2F0" />
              <text x="484" y="96.5" font-size="9.5" fill="#115E59" text-anchor="middle">有据 · 放行</text>
              <rect x="522" y="84" width="64" height="18" rx="9" fill="#EEF2F7" />
              <text x="554" y="96.5" font-size="9.5" fill="#475569" text-anchor="middle">无据 · 留白</text>
            </g>

            <!-- 分支结果 1：带引用的回答 -->
            <g filter="url(#lv-shadow)">
              <rect x="34" y="188" width="272" height="136" rx="18" fill="url(#lv-paper)" stroke="#DCD2C0" />
            </g>
            <rect x="34" y="188" width="6" height="136" rx="3" fill="#0F766E" />
            <circle cx="64" cy="216" r="12" fill="#E7F2F0" stroke="#0F766E" stroke-opacity="0.4" />
            <path d="m59 216.5 3.4 3.4 6.6-7" stroke="#0F766E" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" fill="none" />
            <text x="84" y="213" font-size="13.5" font-weight="650" fill="#292524">带引用的回答</text>
            <text x="84" y="228" font-size="10.5" fill="#78716C">每个论断都能翻回原文核对</text>
            <g>
              <rect x="52" y="242" width="236" height="24" rx="8" fill="#F5F0E6" stroke="#E9E0D1" />
              <rect x="60" y="247" width="14" height="14" rx="4" fill="#0F766E" opacity="0.14" />
              <text x="67" y="257.5" font-size="8.5" font-weight="700" fill="#0F766E" text-anchor="middle">1</text>
              <text x="82" y="258" font-size="10.5" fill="#44403C" font-family="Consolas, 'Cascadia Mono', monospace">检索算法.md</text>
              <rect x="188" y="247" width="36" height="14" rx="7" fill="#E7F2F0" />
              <text x="206" y="257" font-size="8.5" fill="#115E59" text-anchor="middle">引用书签</text>
            </g>
            <g>
              <rect x="52" y="274" width="180" height="24" rx="8" fill="#F5F0E6" stroke="#E9E0D1" />
              <rect x="60" y="279" width="14" height="14" rx="4" fill="#0F766E" opacity="0.14" />
              <text x="67" y="289.5" font-size="8.5" font-weight="700" fill="#0F766E" text-anchor="middle">2</text>
              <text x="82" y="290" font-size="10.5" fill="#44403C" font-family="Consolas, 'Cascadia Mono', monospace">RAG评估.md</text>
            </g>
            <text x="52" y="314" font-size="9.5" fill="#A8A29E">点击书签即可在右侧“出处阅读”抽屉核对索引片段</text>

            <!-- 分支结果 2：无据温和拒答 -->
            <g filter="url(#lv-shadow)">
              <rect x="334" y="188" width="272" height="136" rx="18" fill="#F4F7FA" stroke="#D5DEE9" />
            </g>
            <rect x="334" y="188" width="6" height="136" rx="3" fill="#7C8FA6" />
            <circle cx="364" cy="216" r="12" fill="#E6EBF1" stroke="#7C8FA6" stroke-opacity="0.45" />
            <path
              d="M358.5 213.5c4-1 7-.3 10.5 1.4 3.5-1.7 6.5-2.4 10.5-1.4v10c-4-1-7-.3-10.5 1.4-3.5-1.7-6.5-2.4-10.5-1.4v-10Z"
              stroke="#52667D"
              stroke-width="1.3"
              stroke-linejoin="round"
              fill="none"
            />
            <text x="384" y="213" font-size="13.5" font-weight="650" fill="#334155">无据 · 温和拒答</text>
            <text x="384" y="228" font-size="10.5" fill="#64748B">这是严谨保护，不是系统故障</text>
            <rect x="352" y="244" width="196" height="30" rx="9" fill="#E9EEF4" stroke="#D5DEE9" />
            <text x="368" y="263" font-size="12" font-weight="600" fill="#3B4E63">书房查无实据</text>
            <rect x="352" y="282" width="236" height="22" rx="8" fill="#EDF1F5" />
            <text x="364" y="296.5" font-size="10" fill="#5A6C82">“当前学习笔记中未找到足够证据支撑回答”</text>
            <text x="352" y="316" font-size="9.5" fill="#8193A8">如实说明证据边界，绝不编造内容</text>
          </svg>
        </figure>

        <ul class="login-features">
          <li class="login-feature">
            <span class="feature-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none">
                <path d="M12 3.5 19 6.5v5.2c0 4.2-2.9 7.4-7 8.8-4.1-1.4-7-4.6-7-8.8V6.5l7-3Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                <path d="m8.8 12 2.2 2.2 4.3-4.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </span>
            <div>
              <strong>有据才答，无据则明说</strong>
              <p>检索笔记片段并逐事实核对证据，证据不足时温和拒答，不硬答也不编造。</p>
            </div>
          </li>
          <li class="login-feature">
            <span class="feature-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none">
                <path d="M7 4.5h10v15l-5-3-5 3v-15Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                <path d="M10 9h4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
              </svg>
            </span>
            <div>
              <strong>引用即书签，点开看出处</strong>
              <p>回答附上带序号的来源书签，点开“出处阅读”抽屉即可核对真实索引片段。</p>
            </div>
          </li>
          <li class="login-feature">
            <span class="feature-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none">
                <path d="M5 6.5h14M5 12h9M5 17.5h6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
                <circle cx="18" cy="16.5" r="2.6" stroke="currentColor" stroke-width="1.4" />
              </svg>
            </span>
            <div>
              <strong>过程如实，追问有来处</strong>
              <p>理解问题、检索笔记、核对证据、组织回答按真实阶段点亮，多轮追问保留上下文。</p>
            </div>
          </li>
        </ul>
      </section>

      <section class="login-panel" aria-label="管理员登录">
        <div class="login-card" :class="{ 'is-shaking': shaking }">
          <div class="login-card-top">
            <span class="login-card-kicker">
              <svg viewBox="0 0 20 20" width="14" height="14" fill="none" aria-hidden="true">
                <rect x="4.2" y="8.6" width="11.6" height="8" rx="2.4" stroke="currentColor" stroke-width="1.4" />
                <path d="M7 8.6V6.6a3 3 0 0 1 6 0v2" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
                <circle cx="10" cy="12.6" r="1.15" fill="currentColor" />
              </svg>
              管理员登录
            </span>
            <span class="login-card-mode">单管理员模式</span>
          </div>

          <h2 class="login-card-title">回到你的书房</h2>
          <p class="login-card-lede">
            登录后可继续查看笔记会话、检索笔记，并追溯每一条回答的引用来源。
          </p>

          <div v-if="noticeText" class="login-notice" role="status">
            <span class="notice-dot" aria-hidden="true"></span>
            <div>
              <span>{{ noticeText }}</span>
              <span v-if="pendingQuestionPreview" class="notice-question">“{{ pendingQuestionPreview }}”</span>
            </div>
          </div>

          <form class="login-form" novalidate autocomplete="on" @submit.prevent="submit">
            <div class="login-field">
              <label for="login-account">管理员用户名</label>
              <Input
                id="login-account"
                v-model:value="account"
                size="large"
                class="paper-input"
                autocomplete="username"
                placeholder="请输入管理员用户名"
                :disabled="submitting"
                aria-describedby="login-error-region"
                @press-enter="submit"
              >
                <template #prefix>
                  <svg class="input-icon" viewBox="0 0 20 20" width="16" height="16" fill="none" aria-hidden="true">
                    <circle cx="10" cy="6.8" r="3.1" stroke="currentColor" stroke-width="1.4" />
                    <path d="M4.4 16.2c.7-2.7 2.9-4.2 5.6-4.2s4.9 1.5 5.6 4.2" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
                  </svg>
                </template>
              </Input>
            </div>

            <div class="login-field">
              <div class="login-label-row">
                <label for="login-password">密码</label>
                <span v-if="capsLock" class="caps-hint" role="status">
                  <span class="caps-dot" aria-hidden="true"></span>
                  Caps Lock 已开启
                </span>
              </div>
              <Input
                id="login-password"
                v-model:value="password"
                :type="showPassword ? 'text' : 'password'"
                size="large"
                class="paper-input"
                autocomplete="current-password"
                placeholder="请输入管理员密码"
                :disabled="submitting"
                aria-describedby="login-error-region"
                @keydown="updateCaps"
                @keyup="updateCaps"
                @focusout="capsLock = false"
                @press-enter="submit"
              >
                <template #prefix>
                  <svg class="input-icon" viewBox="0 0 20 20" width="16" height="16" fill="none" aria-hidden="true">
                    <rect x="4.4" y="9" width="11.2" height="7.6" rx="2.2" stroke="currentColor" stroke-width="1.4" />
                    <path d="M7 9V7a3 3 0 0 1 6 0v2" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
                    <circle cx="10" cy="12.8" r="1.05" fill="currentColor" />
                  </svg>
                </template>
                <template #suffix>
                  <button
                    type="button"
                    class="visibility-toggle"
                    :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                    :aria-pressed="showPassword"
                    :title="showPassword ? '隐藏密码' : '显示密码'"
                    @click="showPassword = !showPassword"
                  >
                    <svg v-if="showPassword" viewBox="0 0 20 20" width="17" height="17" fill="none" aria-hidden="true">
                      <path d="M2.8 10c1.6-3 4.2-4.5 7.2-4.5s5.6 1.5 7.2 4.5c-1.6 3-4.2 4.5-7.2 4.5S4.4 13 2.8 10Z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
                      <circle cx="10" cy="10" r="2.1" stroke="currentColor" stroke-width="1.4" />
                      <path d="m4 16 12-12" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
                    </svg>
                    <svg v-else viewBox="0 0 20 20" width="17" height="17" fill="none" aria-hidden="true">
                      <path d="M2.8 10c1.6-3 4.2-4.5 7.2-4.5s5.6 1.5 7.2 4.5c-1.6 3-4.2 4.5-7.2 4.5S4.4 13 2.8 10Z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
                      <circle cx="10" cy="10" r="2.1" stroke="currentColor" stroke-width="1.4" />
                    </svg>
                  </button>
                </template>
              </Input>
            </div>

            <div id="login-error-region">
              <div
                v-if="error"
                :key="errorNonce"
                class="login-error"
                :class="{ 'is-shake': error.code === 'AUTH_FAILED' || error.status === 401 }"
                role="alert"
                aria-live="assertive"
              >
                <svg class="login-error-icon" viewBox="0 0 20 20" width="17" height="17" fill="none" aria-hidden="true">
                  <circle cx="10" cy="10" r="7.2" stroke="currentColor" stroke-width="1.4" />
                  <path d="M10 6.4v4.2M10 13.2v.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
                </svg>
                <div class="login-error-copy">
                  <strong>{{ errorTitle }}</strong>
                  <p>{{ errorDescription }}</p>
                  <span v-if="errorRequestId" class="login-error-rid">请求编号 {{ errorRequestId }}</span>
                </div>
              </div>
            </div>

            <Button
              type="primary"
              html-type="submit"
              size="large"
              block
              class="login-submit"
              :loading="submitting"
              :disabled="busy"
            >
              {{ submitLabel }}
            </Button>
          </form>

          <template v-if="store.guestAccessEnabled">
            <div class="login-divider" role="separator">
              <span>其他方式进入</span>
            </div>
            <button
              type="button"
              class="guest-entry-card"
              :class="{ 'is-busy': guestBusy }"
              :disabled="guestBusy || submitting"
              aria-label="以访客身份体验"
              @click="enterAsGuest"
            >
              <span class="guest-entry-icon" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="19" height="19" fill="none">
                  <circle cx="12" cy="8.2" r="3.4" stroke="currentColor" stroke-width="1.5" />
                  <path
                    d="M5.4 19c.8-3 3.3-4.7 6.6-4.7s5.8 1.7 6.6 4.7"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                  />
                </svg>
              </span>
              <span class="guest-entry-copy">
                <strong class="guest-entry-title">以访客身份体验</strong>
                <span class="guest-entry-sub">免密进入独立空间 · 会话与配额互相隔离</span>
              </span>
              <span class="guest-entry-action">
                <span
                  v-if="guestSubmitting"
                  class="spinner spinner-sm"
                  aria-hidden="true"
                ></span>
                {{ guestActionLabel }}
              </span>
            </button>
            <p v-if="guestError" class="guest-entry-error" role="alert">
              {{ guestErrorText }}
            </p>
          </template>

          <div class="login-card-foot">
            <p class="login-foot-main">单管理员鉴权 · 会话可撤销 · 全局限流保护</p>
            <p class="login-foot-sub">会话以 HttpOnly Cookie 保存，退出登录即在后端撤销。</p>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>
