<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Button, Popconfirm, Segmented, Tooltip } from 'ant-design-vue'
import { ReloadOutlined } from '@ant-design/icons-vue'
import type {
  AdminAuditRecord,
  AdminFeedbackItem,
  AdminSessionItem,
} from '@/api/types'
import {
  listAdminAudit,
  listAdminFeedback,
  listAdminSessions,
  revokeAdminSession,
  revokeAdminSubject,
} from '@/api/roles'
import { useConversationsStore } from '@/stores/conversations'
import { isAuthErrorInfo, toUiError } from '@/utils/errors'
import {
  auditEventLabel,
  feedbackReasonLabel,
  formatClockTime,
  formatDateTime,
  formatRemaining,
  outcomeLabel,
  shortCode,
} from '@/utils/roles'
import type { UiErrorInfo } from '@/types/ui'

const store = useConversationsStore()

function handleAdminError(err: unknown, target: { value: UiErrorInfo | null }): void {
  const info = toUiError(err)
  if (isAuthErrorInfo(info)) {
    store.markAuthLost(info.message || '需要登录后访问')
    return
  }
  if (info.status === 403 || info.code === 'FORBIDDEN') {
    target.value = { ...info, message: info.message || '当前身份无权访问用户与安全' }
    return
  }
  target.value = info
}

const now = ref(Date.now())
let clockTimer: ReturnType<typeof setInterval> | null = null

/* ------------------------------ 1. 在线会话 ------------------------------ */
const sessions = ref<AdminSessionItem[]>([])
const sessionsLoading = ref(false)
const sessionsError = ref<UiErrorInfo | null>(null)
const sessionNotice = ref('')
const revokingSessionId = ref<string | null>(null)
const revokingSubject = ref<string | null>(null)

const ownSubjectId = computed(() => {
  if (store.subjectId) return store.subjectId
  if (store.role === 'admin' && store.username) return store.username
  return null
})

function isSelfSubject(item: AdminSessionItem): boolean {
  return !!ownSubjectId.value && item.subjectId === ownSubjectId.value
}

function sessionSubject(item: AdminSessionItem): string {
  return item.role === 'admin'
    ? item.username || item.subjectId
    : item.subjectId || item.username
}

function remainingText(item: AdminSessionItem): string {
  const candidates = [item.idleExpiresAt, item.absoluteExpiresAt].filter(
    (value): value is number => typeof value === 'number' && Number.isFinite(value),
  )
  if (candidates.length === 0) return '—'
  return formatRemaining(Math.min(...candidates) - now.value)
}

async function loadSessions(): Promise<void> {
  if (sessionsLoading.value) return
  sessionsLoading.value = true
  sessionsError.value = null
  try {
    sessions.value = await listAdminSessions()
  } catch (err) {
    handleAdminError(err, sessionsError)
  } finally {
    sessionsLoading.value = false
  }
}

async function handleRevokeSession(item: AdminSessionItem): Promise<void> {
  if (revokingSessionId.value) return
  revokingSessionId.value = item.sessionId
  sessionsError.value = null
  sessionNotice.value = ''
  try {
    await revokeAdminSession(item.sessionId)
    if (item.current) {
      store.markAuthLost('当前会话已被吊销')
      return
    }
    sessionNotice.value = `已吊销会话 ${shortCode(item.sessionId, 8)}`
    await loadSessions()
  } catch (err) {
    handleAdminError(err, sessionsError)
  } finally {
    revokingSessionId.value = null
  }
}

async function handleRevokeSubject(item: AdminSessionItem): Promise<void> {
  if (isSelfSubject(item) || revokingSubject.value) return
  revokingSubject.value = item.subjectId
  sessionsError.value = null
  sessionNotice.value = ''
  try {
    const result = await revokeAdminSubject(item.subjectId)
    sessionNotice.value = `已吊销 ${result.subjectId} 的 ${result.revokedCount} 个会话`
    await loadSessions()
  } catch (err) {
    const info = toUiError(err)
    if (isAuthErrorInfo(info)) {
      store.markAuthLost(info.message || '需要登录后访问')
      return
    }
    if (info.code === 'CANNOT_REVOKE_SELF' || info.status === 400) {
      sessionsError.value = {
        ...info,
        message:
          info.code === 'CANNOT_REVOKE_SELF'
            ? '防自锁：不能批量吊销自身主体'
            : info.message,
      }
      return
    }
    handleAdminError(err, sessionsError)
  } finally {
    revokingSubject.value = null
  }
}

/* ------------------------------ 2. 反馈收件箱 ------------------------------ */
type FeedbackFilter = 'all' | 'down' | 'up'

const feedbackFilter = ref<FeedbackFilter>('all')
const feedbackFilterOptions = [
  { label: '全部', value: 'all' },
  { label: '只看差评', value: 'down' },
  { label: '只看好评', value: 'up' },
]
const feedbackItems = ref<AdminFeedbackItem[]>([])
const feedbackTotal = ref(0)
const feedbackLoading = ref(false)
const feedbackError = ref<UiErrorInfo | null>(null)

async function loadFeedback(): Promise<void> {
  if (feedbackLoading.value) return
  feedbackLoading.value = true
  feedbackError.value = null
  try {
    const rating = feedbackFilter.value === 'all' ? undefined : feedbackFilter.value
    const result = await listAdminFeedback({ rating, limit: 100 })
    feedbackItems.value = result.items
    feedbackTotal.value = result.total
  } catch (err) {
    handleAdminError(err, feedbackError)
  } finally {
    feedbackLoading.value = false
  }
}

function onFilterChange(value: string | number): void {
  feedbackFilter.value =
    value === 'down' || value === 'up' ? value : 'all'
  void loadFeedback()
}

/* ------------------------------ 3. 脱敏审计流 ------------------------------ */
const auditItems = ref<AdminAuditRecord[]>([])
const auditLoading = ref(false)
const auditError = ref<UiErrorInfo | null>(null)

async function loadAudit(): Promise<void> {
  if (auditLoading.value) return
  auditLoading.value = true
  auditError.value = null
  try {
    auditItems.value = await listAdminAudit(50)
  } catch (err) {
    handleAdminError(err, auditError)
  } finally {
    auditLoading.value = false
  }
}

function auditResultTone(result: string): 'ok' | 'denied' | 'blocked' | 'neutral' {
  switch ((result ?? '').toLowerCase()) {
    case 'ok':
      return 'ok'
    case 'denied':
      return 'denied'
    case 'blocked':
      return 'blocked'
    default:
      return 'neutral'
  }
}

onMounted(() => {
  clockTimer = setInterval(() => {
    now.value = Date.now()
  }, 1000)
  void loadSessions()
  void loadFeedback()
  void loadAudit()
})

onBeforeUnmount(() => {
  if (clockTimer) {
    clearInterval(clockTimer)
    clockTimer = null
  }
})
</script>

<template>
  <section class="admin-tab-panel security-panel" aria-label="用户与安全">
    <div class="admin-panel-head">
      <div>
        <p class="section-eyebrow">SECURITY &amp; GOVERNANCE</p>
        <h3 class="admin-panel-title">用户与安全</h3>
        <p class="admin-panel-desc">
          在线会话吊销、访客反馈收件箱与脱敏审计流集中观测；所有数据均来自后端真实接口。
        </p>
      </div>
    </div>

    <!-- 1. 在线会话管理 -->
    <section class="paper-card security-card sessions-card" aria-label="在线会话管理">
      <header class="section-head">
        <div>
          <p class="section-eyebrow">ACTIVE SESSIONS</p>
          <h4>在线会话管理</h4>
          <p class="section-desc">
            展示当前未过期的管理员与访客会话；吊销当前会话将退出本次登录。
          </p>
        </div>
        <Button
          size="small"
          class="sessions-refresh-btn"
          :loading="sessionsLoading"
          @click="loadSessions"
        >
          <template #icon><ReloadOutlined /></template>
          刷新会话
        </Button>
      </header>

      <div v-if="sessionNotice" class="notice-banner is-ok" role="status">
        {{ sessionNotice }}
      </div>
      <div v-if="sessionsError" class="inline-error-banner is-error" role="alert">
        <span>
          {{ sessionsError.message }}
          <span v-if="sessionsError.code" class="mono-tag">{{ sessionsError.code }}</span>
        </span>
        <Button size="small" @click="loadSessions">重试</Button>
      </div>

      <div
        v-if="sessionsLoading && sessions.length === 0"
        class="paper-state is-compact"
        role="status"
      >
        <span class="spinner spinner-sm" aria-hidden="true"></span>
        <span>正在加载在线会话…</span>
      </div>
      <p v-else-if="sessions.length === 0" class="empty-note">
        当前没有未过期的在线会话。
      </p>
      <ul v-else class="session-list">
        <li v-for="item in sessions" :key="item.sessionId" class="session-row">
          <div class="session-main">
            <div class="session-badges">
              <span
                class="role-tag"
                :class="item.role === 'guest' ? 'is-guest' : 'is-admin'"
              >
                {{ item.role === 'guest' ? '访客' : item.role === 'admin' ? '管理员' : item.role }}
              </span>
              <span v-if="item.current" class="session-current">当前会话</span>
            </div>
            <div class="session-identity">
              <span class="session-subject" :title="item.subjectId">
                {{ sessionSubject(item) }}
              </span>
              <span class="session-id">
                会话
                <code :title="item.sessionId">{{ shortCode(item.sessionId, 8) }}</code>
              </span>
            </div>
            <div class="session-times">
              <span>
                最后活跃
                <strong>{{ formatClockTime(item.lastSeenAt) }}</strong>
              </span>
              <span>
                剩余有效期
                <strong>{{ remainingText(item) }}</strong>
              </span>
            </div>
          </div>

          <div class="session-actions">
            <Popconfirm
              :title="
                item.current
                  ? '吊销当前会话将退出本次登录'
                  : `吊销会话 ${shortCode(item.sessionId, 8)}？`
              "
              :description="
                item.current
                  ? '吊销后需要重新登录。'
                  : '该会话将立即失效。'
              "
              ok-text="吊销"
              cancel-text="取消"
              :ok-button-props="{ danger: true }"
              @confirm="handleRevokeSession(item)"
            >
              <Button
                size="small"
                danger
                class="session-revoke-btn"
                :loading="revokingSessionId === item.sessionId"
              >
                吊销
              </Button>
            </Popconfirm>

            <Tooltip
              :title="
                isSelfSubject(item)
                  ? '防自锁：不能批量吊销自身主体'
                  : `吊销 ${item.subjectId} 的全部会话`
              "
            >
              <span
                class="self-lock-wrap"
                :title="isSelfSubject(item) ? '防自锁：不能批量吊销自身主体' : undefined"
              >
                <Popconfirm
                  v-if="!isSelfSubject(item)"
                  :title="`吊销主体 ${item.subjectId} 的全部会话？`"
                  description="该主体名下的所有在线会话将立即失效。"
                  ok-text="全部吊销"
                  cancel-text="取消"
                  :ok-button-props="{ danger: true }"
                  @confirm="handleRevokeSubject(item)"
                >
                  <Button
                    size="small"
                    class="batch-revoke-btn"
                    :loading="revokingSubject === item.subjectId"
                  >
                    吊销该主体全部会话
                  </Button>
                </Popconfirm>
                <Button
                  v-else
                  size="small"
                  class="batch-revoke-btn"
                  disabled
                >
                  吊销该主体全部会话
                </Button>
              </span>
            </Tooltip>
          </div>
          <p v-if="isSelfSubject(item)" class="self-lock-note">
            防自锁：不能批量吊销自身主体
          </p>
        </li>
      </ul>
    </section>

    <!-- 2. 反馈收件箱 -->
    <section class="paper-card security-card feedback-inbox-card" aria-label="反馈收件箱">
      <header class="inbox-head">
        <div>
          <p class="section-eyebrow">FEEDBACK INBOX</p>
          <h4>反馈收件箱</h4>
          <p class="section-desc">
            读者对回答帮助性的真实批注；来自 /admin/feedback，包含服务端保存的问题快照。
          </p>
        </div>
        <div class="inbox-controls">
          <Segmented
            :value="feedbackFilter"
            :options="feedbackFilterOptions"
            class="feedback-filter"
            aria-label="反馈筛选"
            @change="onFilterChange"
          />
          <span class="inbox-total">
            共 <strong>{{ feedbackTotal }}</strong> 条
          </span>
          <Button
            size="small"
            class="feedback-refresh-btn"
            :loading="feedbackLoading"
            @click="loadFeedback"
          >
            <template #icon><ReloadOutlined /></template>
            刷新
          </Button>
        </div>
      </header>

      <div v-if="feedbackError" class="inline-error-banner is-error" role="alert">
        <span>{{ feedbackError.message }}</span>
        <Button size="small" @click="loadFeedback">重试</Button>
      </div>

      <div
        v-if="feedbackLoading && feedbackItems.length === 0"
        class="paper-state is-compact"
        role="status"
      >
        <span class="spinner spinner-sm" aria-hidden="true"></span>
        <span>正在读取反馈收件箱…</span>
      </div>
      <p v-else-if="feedbackItems.length === 0" class="empty-note feedback-empty">
        暂无用户反馈，书房静候读者批注
      </p>
      <div v-else class="feedback-inbox-list">
        <article
          v-for="item in feedbackItems"
          :key="item.id"
          class="feedback-inbox-item"
          :class="item.rating === 'up' ? 'is-up' : 'is-down'"
        >
          <div class="inbox-item-head">
            <span
              class="inbox-rating"
              :class="item.rating === 'up' ? 'is-up' : 'is-down'"
            >
              {{ item.rating === 'up' ? '👍 有帮助' : '👎 需改进' }}
            </span>
            <span v-if="item.reason" class="inbox-reason">
              原因：{{ feedbackReasonLabel(item.reason) }}
            </span>
            <span class="inbox-time">{{ formatDateTime(item.createdAt) }}</span>
          </div>
          <div class="inbox-question">
            <span class="inbox-question-label">对应问题（服务端快照）</span>
            <p class="inbox-question-text">
              {{ item.questionSnapshot || '（服务端未记录问题快照）' }}
            </p>
          </div>
          <div class="inbox-meta">
            <span class="inbox-outcome">
              回答结果：<strong>{{ outcomeLabel(item.outcome) }}</strong>
            </span>
            <span v-if="item.comment" class="inbox-comment">
              <span class="inbox-comment-label">用户备注</span>
              {{ item.comment }}
            </span>
          </div>
          <footer class="inbox-foot">
            来自 <code>{{ item.owner }}</code>
          </footer>
        </article>
      </div>
    </section>

    <!-- 3. 脱敏审计流 -->
    <section class="paper-card security-card audit-card" aria-label="脱敏审计流">
      <header class="section-head">
        <div>
          <p class="section-eyebrow">SANITIZED AUDIT TRAIL</p>
          <h4>脱敏审计流</h4>
          <p class="section-desc">
            最近 50 条认证与安全事件（最新在前），不包含口令、Cookie token 或问题正文。
          </p>
        </div>
        <Button
          size="small"
          class="audit-refresh-btn"
          :loading="auditLoading"
          @click="loadAudit"
        >
          <template #icon><ReloadOutlined /></template>
          刷新审计流
        </Button>
      </header>

      <div v-if="auditError" class="inline-error-banner is-error" role="alert">
        <span>{{ auditError.message }}</span>
        <Button size="small" @click="loadAudit">重试</Button>
      </div>

      <div
        v-if="auditLoading && auditItems.length === 0"
        class="paper-state is-compact"
        role="status"
      >
        <span class="spinner spinner-sm" aria-hidden="true"></span>
        <span>正在读取审计流…</span>
      </div>
      <p v-else-if="auditItems.length === 0" class="empty-note">
        暂无审计记录，新的认证与安全事件会出现在这里。
      </p>
      <ol v-else class="audit-list">
        <li
          v-for="(item, index) in auditItems"
          :key="`${item.ts ?? ''}-${index}`"
          class="audit-item"
        >
          <span class="audit-time">{{ formatClockTime(item.ts) }}</span>
          <span class="audit-event">
            <code>{{ item.event }}</code>
            <span v-if="auditEventLabel(item.event)" class="audit-event-label">
              {{ auditEventLabel(item.event) }}
            </span>
          </span>
          <span class="audit-result" :class="`is-${auditResultTone(item.result)}`">
            {{ item.result || '—' }}
          </span>
          <span class="audit-meta">
            <span>IP {{ item.ip || '—' }}</span>
            <span>
              主体指纹
              <code :title="item.subjectFp">{{ shortCode(item.subjectFp, 10) }}</code>
            </span>
          </span>
        </li>
      </ol>

      <p class="audit-note">
        审计记录已脱敏，不包含密码、Cookie token 或问题正文；内存审计流在进程重启后清空。
      </p>
    </section>
  </section>
</template>
