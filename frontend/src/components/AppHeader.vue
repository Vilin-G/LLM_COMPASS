<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button, Popover, Switch, Tooltip } from 'ant-design-vue'
import {
  LogoutOutlined,
  MenuOutlined,
  ReloadOutlined,
  SettingOutlined,
} from '@ant-design/icons-vue'
import { useConversationsStore } from '@/stores/conversations'

const emit = defineEmits<{
  (e: 'toggle-sidebar'): void
}>()

const store = useConversationsStore()
const settingsOpen = ref(false)
const loggingOut = ref(false)

const healthLabel = computed(() => {
  switch (store.health.status) {
    case 'ok':
      return '服务就绪'
    case 'degraded':
      return '尚未就绪'
    case 'offline':
      return '后端未连接'
    default:
      return '检查中…'
  }
})

const healthTip = computed(() => {
  const info = store.health
  const parts = [healthLabel.value]
  if (typeof info.chunkCount === 'number' && Number.isFinite(info.chunkCount)) {
    parts.push(`已索引片段：${info.chunkCount} 个`)
  }
  if (info.retrievalMode) parts.push(`检索模式：${info.retrievalMode}`)
  if (info.code && info.status !== 'ok') parts.push(`状态码：${info.code}`)
  if (info.checkedAt) {
    parts.push(
      `最近检查：${new Date(info.checkedAt).toLocaleTimeString('zh-CN', { hour12: false })}`,
    )
  }
  parts.push('点击刷新')
  return parts.join(' · ')
})

const isGuest = computed(() => store.authenticated && store.role === 'guest')
const showUserBadge = computed(
  () => store.authenticated && Boolean(store.username || store.role),
)
const isLocalMode = computed(() => !store.authEnforced && !store.authenticated)
const roleLabel = computed(() => (isGuest.value ? '访客' : '管理员'))
const roleTitle = computed(() =>
  isGuest.value ? '访客身份（会话独立隔离）' : '管理员（拥有运行与治理权限）',
)
const badgeTitle = computed(() => {
  const name = store.username ?? ''
  return name ? `${name} · ${roleTitle.value}` : roleTitle.value
})
const userInitial = computed(() => {
  if (isGuest.value) return '客'
  const name = (store.username ?? '').trim()
  return name ? name.slice(0, 1).toUpperCase() : '管'
})

function setCompatMode(checked: boolean | string | number): void {
  if (Boolean(checked)) {
    store.enableCompatMode()
  } else {
    store.disableCompatMode()
  }
  settingsOpen.value = false
}

async function handleLogout(): Promise<void> {
  if (loggingOut.value) return
  loggingOut.value = true
  try {
    await store.logout()
  } finally {
    loggingOut.value = false
  }
}
</script>

<template>
  <header class="app-header">
    <div class="header-left">
      <Button
        class="menu-toggle"
        type="text"
        shape="circle"
        aria-label="打开会话列表"
        @click="emit('toggle-sidebar')"
      >
        <template #icon><MenuOutlined /></template>
      </Button>
      <div class="header-brand">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 36 36" width="32" height="32" fill="none">
            <rect x="1" y="1" width="34" height="34" rx="11" fill="#0F766E" />
            <path
              d="M8.6 11.6c3.2-.9 6-.3 9.4 1.4 3.4-1.7 6.2-2.3 9.4-1.4v12.6c-3.2-.9-6-.3-9.4 1.4-3.4-1.7-6.2-2.3-9.4-1.4V11.6Z"
              stroke="#FAF8F4"
              stroke-width="1.5"
              stroke-linejoin="round"
            />
            <path d="M18 13v12.6" stroke="#FAF8F4" stroke-width="1.5" stroke-linecap="round" />
            <circle cx="22.6" cy="15.3" r="3.5" stroke="#F5D9A8" stroke-width="1.2" />
            <path d="m24 13.9-1.3 2.4-2.2 1 1.3-2.4 2.2-1Z" fill="#F5D9A8" />
          </svg>
        </span>
        <div class="header-titles">
          <h1>LLM Compass</h1>
          <p>知识证据书房 · 有据才答，引用可溯</p>
        </div>
      </div>
    </div>

    <div class="header-right">
      <Tooltip :title="healthTip">
        <button
          type="button"
          class="health-pill"
          :class="`is-${store.health.status}`"
          :aria-label="healthTip"
          :title="healthTip"
          @click="store.refreshHealth()"
        >
          <span class="health-dot" aria-hidden="true"></span>
          <span class="health-label">{{ healthLabel }}</span>
          <ReloadOutlined class="health-refresh" />
        </button>
      </Tooltip>

      <span
        v-if="showUserBadge"
        class="user-badge"
        :class="isGuest ? 'is-guest' : 'is-admin'"
        :title="badgeTitle"
      >
        <span class="user-avatar" aria-hidden="true">{{ userInitial }}</span>
        <span class="user-name">{{ store.username }}</span>
        <span class="user-role" :class="isGuest ? 'role-guest' : 'role-admin'">
          {{ roleLabel }}
        </span>
      </span>
      <span v-else-if="isLocalMode" class="user-badge is-local" title="未启用认证的本机模式">
        <span class="user-avatar" aria-hidden="true">
          <svg viewBox="0 0 20 20" width="13" height="13" fill="none">
            <path
              d="M10 3.4c3 1.9 4.7 4.2 4.7 7.1 0 2.7-2 4.7-4.7 4.7s-4.7-2-4.7-4.7c0-2.9 1.7-5.2 4.7-7.1Z"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linejoin="round"
            />
            <path d="M10 6.8v6.2" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
          </svg>
        </span>
        <span class="user-name">本机模式</span>
      </span>

      <Popover
        v-model:open="settingsOpen"
        trigger="click"
        placement="bottomRight"
        overlay-class-name="header-settings-popover"
      >
        <template #content>
          <div class="settings-panel">
            <div class="settings-panel-head">
              <span class="settings-title">问答模式</span>
              <span class="settings-state" :class="{ 'is-compat': store.compatMode }">
                {{ store.compatMode ? '兼容模式' : '会话模式' }}
              </span>
            </div>
            <div class="settings-row">
              <div class="settings-row-copy">
                <label for="compat-mode-switch">兼容模式（POST /ask/stream）</label>
                <p>旧版单轮接口：本轮不入库、不保留会话上下文，仅在会话接口不可用时使用。</p>
              </div>
              <Switch
                id="compat-mode-switch"
                size="small"
                :checked="store.compatMode"
                @change="setCompatMode"
              />
            </div>
            <p class="settings-foot">默认使用会话接口：多轮上下文、历史落库与引用均可追溯。</p>
          </div>
        </template>
        <button
          type="button"
          class="header-icon-btn"
          :class="{ 'is-active': store.compatMode }"
          aria-label="设置与兼容模式"
          title="设置与兼容模式"
        >
          <SettingOutlined />
          <span v-if="store.compatMode" class="icon-dot" aria-hidden="true"></span>
        </button>
      </Popover>

      <Button
        v-if="store.authenticated"
        class="logout-btn"
        size="small"
        :loading="loggingOut"
        @click="handleLogout"
      >
        <template #icon><LogoutOutlined /></template>
        <span class="logout-label">退出登录</span>
      </Button>
    </div>
  </header>
</template>
