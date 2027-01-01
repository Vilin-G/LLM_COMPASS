<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Button } from 'ant-design-vue'
import { ReloadOutlined } from '@ant-design/icons-vue'
import type { AdminOverview } from '@/api/types'
import { getAdminOverview } from '@/api/roles'
import { useConversationsStore } from '@/stores/conversations'
import { isAuthErrorInfo, toUiError } from '@/utils/errors'
import type { UiErrorInfo } from '@/types/ui'
import { formatClockTime, formatMsRounded, formatUptime } from '@/utils/roles'

const store = useConversationsStore()

const overview = ref<AdminOverview | null>(null)
const loading = ref(false)
const error = ref<UiErrorInfo | null>(null)
const lastLoadedAt = ref<number | null>(null)

async function loadMetrics(): Promise<void> {
  if (loading.value) return
  loading.value = true
  error.value = null
  try {
    overview.value = await getAdminOverview()
    lastLoadedAt.value = Date.now()
  } catch (err) {
    const info = toUiError(err)
    if (isAuthErrorInfo(info)) {
      store.markAuthLost(info.message || '需要登录后访问')
      return
    }
    if (info.status === 403 || info.code === 'FORBIDDEN') {
      error.value = { ...info, message: info.message || '当前身份无权访问运行指标' }
      return
    }
    error.value = info
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void loadMetrics()
})

const metrics = computed(() => overview.value?.metrics ?? null)
const limits = computed(() => overview.value?.limits ?? null)
const concurrency = computed<Record<string, unknown>>(
  () => overview.value?.health.concurrency ?? {},
)

function formatCount(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '—'
}

const uptimeText = computed(() => formatUptime(metrics.value?.uptimeSeconds))
const avgLatency = computed(() => formatMsRounded(metrics.value?.latencyAvgMs))
const maxLatency = computed(() => formatMsRounded(metrics.value?.latencyMaxMs))
const latencyCount = computed(() => metrics.value?.latencyCount ?? null)

interface DistributionRow {
  key: string
  count: number
  percent: number
}

function buildDistribution(map: Record<string, number> | undefined): DistributionRow[] {
  if (!map) return []
  const entries = Object.entries(map).filter(
    ([, value]) => typeof value === 'number' && Number.isFinite(value) && value >= 0,
  )
  const total = entries.reduce((sum, [, value]) => sum + value, 0)
  return entries
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([key, count]) => ({
      key,
      count,
      percent: total > 0 ? Math.round((count / total) * 1000) / 10 : 0,
    }))
}

const statusRows = computed(() => buildDistribution(metrics.value?.byHttpStatus))
const codeRows = computed(() => buildDistribution(metrics.value?.byCode))

const CONCURRENCY_LABELS: Record<string, string> = {
  max_concurrent_requests: '最大并发请求数',
  in_flight: '当前在途请求',
  request_timeout_seconds: '请求超时（秒）',
  max_in_flight: '并发上限',
  queue_size: '等待队列',
}

const concurrencyRows = computed(() =>
  Object.entries(concurrency.value)
    .filter(
      ([, value]) =>
        typeof value === 'string' ||
        typeof value === 'number' ||
        typeof value === 'boolean',
    )
    .map(([key, value]) => ({
      key,
      label: CONCURRENCY_LABELS[key] ?? key,
      value: String(value),
    })),
)

const adminAskRule = computed(() => {
  const current = limits.value
  if (!current) return '—'
  if (current.askRateLimit === null && current.askRateWindowSeconds === null) return '—'
  return `每 ${current.askRateWindowSeconds ?? '—'} 秒 ${current.askRateLimit ?? '—'} 次`
})

const guestAskRule = computed(() => {
  const current = limits.value
  if (!current) return '—'
  if (
    current.guestAskRateLimit === null &&
    current.guestAskRateWindowSeconds === null
  ) {
    return '—'
  }
  return `每 ${current.guestAskRateWindowSeconds ?? '—'} 秒 ${current.guestAskRateLimit ?? '—'} 次`
})

const guestAccessText = computed(() => {
  const value = limits.value?.guestAccessEnabled
  if (value === true) return '已开放'
  if (value === false) return '未开放'
  return '—'
})
</script>

<template>
  <section class="admin-tab-panel metrics-panel" aria-label="指标与运行">
    <div class="admin-panel-head">
      <div>
        <p class="section-eyebrow">RUNTIME METRICS</p>
        <h3 class="admin-panel-title">指标与运行</h3>
        <p class="admin-panel-desc">
          来自 GET /admin/overview 的进程内真实内存指标、并发与限流配置；只展示后端返回的字段，不编造分位数。
        </p>
      </div>
      <div class="admin-panel-actions">
        <span v-if="lastLoadedAt" class="refresh-time">
          最近刷新：{{ formatClockTime(lastLoadedAt) }}
        </span>
        <Button
          class="admin-refresh-btn metrics-refresh-btn"
          :loading="loading"
          @click="loadMetrics"
        >
          <template #icon><ReloadOutlined /></template>
          刷新指标
        </Button>
      </div>
    </div>

    <div v-if="loading && !overview" class="paper-state" role="status" aria-live="polite">
      <span class="spinner spinner-sm" aria-hidden="true"></span>
      <span>正在读取运行指标…</span>
    </div>

    <div v-else-if="error && !overview" class="paper-state is-error" role="alert">
      <p class="paper-state-title">运行指标加载失败</p>
      <p class="paper-state-desc">
        {{ error.message }}
        <span v-if="error.code" class="mono-tag">{{ error.code }}</span>
      </p>
      <Button size="small" @click="loadMetrics">重试</Button>
    </div>

    <template v-else-if="overview">
      <div v-if="error" class="inline-error-banner" role="alert">
        <span>刷新指标失败：{{ error.message }}</span>
        <Button size="small" @click="loadMetrics">重试</Button>
      </div>

      <div class="metric-grid">
        <article class="paper-card metric-card">
          <span class="metric-label">运行时长</span>
          <strong class="metric-value metric-uptime">{{ uptimeText }}</strong>
          <span class="metric-foot">进程启动以来的累计运行时间（uptime_seconds）</span>
        </article>

        <article class="paper-card metric-card">
          <span class="metric-label">累计 HTTP 请求</span>
          <strong class="metric-value metric-requests">{{ formatCount(metrics?.requestsTotal) }}</strong>
          <span class="metric-foot">
            错误计数
            <b class="metric-errors">{{ formatCount(metrics?.errorsTotal) }}</b>
            （errors_total）
          </span>
        </article>

        <article class="paper-card metric-card">
          <span class="metric-label">在途请求</span>
          <strong class="metric-value metric-inflight">{{ formatCount(metrics?.inFlight) }}</strong>
          <span class="metric-foot">
            峰值在途
            <b class="metric-peak">{{ formatCount(metrics?.peakInFlight) }}</b>
            （peak_in_flight）
          </span>
        </article>

        <article class="paper-card metric-card metric-latency">
          <span class="metric-label">请求延迟（均值 / 最大值）</span>
          <div class="latency-values">
            <span class="latency-item">
              <span>平均</span>
              <strong class="metric-latency-avg">{{ avgLatency }}</strong>
            </span>
            <span class="latency-item">
              <span>最大</span>
              <strong class="metric-latency-max">{{ maxLatency }}</strong>
            </span>
          </div>
          <span class="metric-foot metric-footnote">
            进程内内存统计，服务重启归零；仅含均值与最大值，不含 P95
          </span>
          <span v-if="latencyCount !== null" class="metric-subfoot">
            延迟统计样本：{{ latencyCount }} 次
          </span>
        </article>
      </div>

      <div class="metrics-two-col">
        <section class="paper-card distribution-card">
          <header class="section-head">
            <div>
              <p class="section-eyebrow">HTTP STATUS</p>
              <h4>状态码分布</h4>
            </div>
          </header>
          <div v-if="statusRows.length" class="dist-list">
            <div v-for="row in statusRows" :key="row.key" class="dist-row">
              <span class="dist-key">HTTP {{ row.key }}</span>
              <div class="dist-bar" role="presentation">
                <span
                  class="dist-fill"
                  :style="{ width: `${Math.max(row.percent, 2)}%` }"
                ></span>
              </div>
              <span class="dist-count">
                {{ row.count }} 次
                <span class="dist-percent">{{ row.percent }}%</span>
              </span>
            </div>
          </div>
          <p v-else class="empty-note">暂无 HTTP 请求记录。</p>
        </section>

        <section class="paper-card distribution-card">
          <header class="section-head">
            <div>
              <p class="section-eyebrow">BUSINESS CODES</p>
              <h4>业务码分布</h4>
            </div>
          </header>
          <div v-if="codeRows.length" class="code-chips">
            <span v-for="row in codeRows" :key="row.key" class="code-chip">
              <code>{{ row.key }}</code>
              <strong>{{ row.count }}</strong>
              <span class="code-percent">{{ row.percent }}%</span>
            </span>
          </div>
          <p v-else class="empty-note">暂无业务码记录。</p>
        </section>
      </div>

      <section class="paper-card limits-card">
        <header class="section-head">
          <div>
            <p class="section-eyebrow">CONCURRENCY &amp; LIMITS</p>
            <h4>并发与限流配置</h4>
          </div>
        </header>
        <div class="limits-grid">
          <div class="limit-block">
            <span class="limit-label">管理员问答限流</span>
            <strong class="limit-value">{{ adminAskRule }}</strong>
            <span class="limit-raw">
              ask_rate_limit={{ limits?.askRateLimit ?? '—' }} ·
              ask_rate_window_seconds={{ limits?.askRateWindowSeconds ?? '—' }}
            </span>
          </div>
          <div class="limit-block">
            <span class="limit-label">访客问答限流</span>
            <strong class="limit-value">{{ guestAskRule }}</strong>
            <span class="limit-raw">
              guest_ask_rate_limit={{ limits?.guestAskRateLimit ?? '—' }} ·
              guest_ask_rate_window_seconds={{ limits?.guestAskRateWindowSeconds ?? '—' }}
            </span>
          </div>
          <div class="limit-block">
            <span class="limit-label">访客入口</span>
            <strong class="limit-value">
              <span
                class="role-tag"
                :class="limits?.guestAccessEnabled === true ? 'is-ok' : 'is-neutral'"
              >
                {{ guestAccessText }}
              </span>
            </strong>
            <span class="limit-raw">
              guest_access_enabled={{
                limits?.guestAccessEnabled === true
                  ? 'true'
                  : limits?.guestAccessEnabled === false
                    ? 'false'
                    : '—'
              }}
            </span>
          </div>
          <div class="limit-block">
            <span class="limit-label">服务并发</span>
            <div v-if="concurrencyRows.length" class="concurrency-list">
              <span
                v-for="row in concurrencyRows"
                :key="row.key"
                class="concurrency-item"
              >
                {{ row.label }}
                <strong>{{ row.value }}</strong>
              </span>
            </div>
            <span v-else class="limit-raw">health.concurrency 未提供</span>
          </div>
        </div>
        <p class="limits-note">
          访客问答配额按独立 subject_id 计量，访客之间、访客与管理员之间互不挤占；管理员问答仍按账号/IP 限流。
        </p>
      </section>
    </template>
  </section>
</template>
