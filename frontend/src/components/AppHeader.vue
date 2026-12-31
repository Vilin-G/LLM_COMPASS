<script setup lang="ts">
import { computed } from 'vue'
import { Button, Tooltip } from 'ant-design-vue'
import {
  LoginOutlined,
  LogoutOutlined,
  MenuOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { useConversationsStore } from '@/stores/conversations'

const emit = defineEmits<{
  (e: 'toggle-sidebar'): void
  (e: 'open-login'): void
}>()

const store = useConversationsStore()

const healthLabel = computed(() => {
  switch (store.health.status) {
    case 'ok':
      return '服务就绪'
    case 'degraded':
      return '服务未就绪'
    case 'offline':
      return '后端未连接'
    default:
      return '检查中…'
  }
})

const healthTip = computed(() => {
  const info = store.health
  const parts = [healthLabel.value]
  if (info.code) parts.push(`状态码：${info.code}`)
  if (info.requestId) parts.push(`request_id：${info.requestId}`)
  if (info.checkedAt) {
    parts.push(`最近检查：${new Date(info.checkedAt).toLocaleTimeString('zh-CN', { hour12: false })}`)
  }
  parts.push('点击刷新')
  return parts.join(' · ')
})

async function handleLogout(): Promise<void> {
  await store.logout()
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
          <svg viewBox="0 0 32 32" width="28" height="28" fill="none">
            <rect width="32" height="32" rx="9" fill="#3B4B9E" />
            <circle cx="16" cy="16" r="9.2" stroke="#FFFFFF" stroke-opacity="0.55" stroke-width="1.6" />
            <path d="M21.4 10.6 17.9 17.9 10.6 21.4 14.1 14.1Z" fill="#FFFFFF" />
            <circle cx="16" cy="16" r="1.35" fill="#3B4B9E" />
          </svg>
        </span>
        <div class="header-titles">
          <h1>LLM Compass · 学习笔记问答</h1>
          <p>基于个人学习笔记的 RAG 问答：先检索、再评估证据、有据作答并附引用</p>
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
          @click="store.refreshHealth()"
        >
          <span class="health-dot" aria-hidden="true"></span>
          <span>{{ healthLabel }}</span>
          <ReloadOutlined class="health-refresh" />
        </button>
      </Tooltip>
      <Button
        v-if="store.authRequired"
        type="primary"
        size="small"
        @click="emit('open-login')"
      >
        <template #icon><LoginOutlined /></template>
        登录
      </Button>
      <Button v-else size="small" @click="handleLogout">
        <template #icon><LogoutOutlined /></template>
        退出登录
      </Button>
    </div>
  </header>
</template>
