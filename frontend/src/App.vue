<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { XProvider, zh_CN as xZhCN } from 'ant-design-x-vue'
import zhCN from 'ant-design-vue/es/locale/zh_CN'
import AppHeader from '@/components/AppHeader.vue'
import ChatPanel from '@/components/ChatPanel.vue'
import ConversationSidebar from '@/components/ConversationSidebar.vue'
import LoginModal from '@/components/LoginModal.vue'
import { useConversationsStore } from '@/stores/conversations'

const store = useConversationsStore()
const sidebarOpen = ref(false)
const loginOpen = ref(false)

const locale = { ...zhCN, ...xZhCN }
const theme = {
  token: {
    colorPrimary: '#3B4B9E',
    colorInfo: '#3B4B9E',
    borderRadius: 10,
    colorText: '#17202B',
    colorTextSecondary: '#55606E',
    colorBorder: '#E2E5EA',
    colorBorderSecondary: '#E2E5EA',
    colorBgContainer: '#FFFFFF',
    colorBgLayout: '#F4F5F7',
    fontFamily:
      '"IBM Plex Sans", "Segoe UI", "Microsoft YaHei", system-ui, -apple-system, sans-serif',
  },
}

let healthTimer: ReturnType<typeof setInterval> | null = null

watch(
  () => store.authRequired,
  (required) => {
    if (required) loginOpen.value = true
  },
  { immediate: true },
)

onMounted(async () => {
  await store.initialize()
  void store.refreshHealth()
  healthTimer = setInterval(() => {
    void store.refreshHealth()
  }, 60_000)
})

onBeforeUnmount(() => {
  if (healthTimer) {
    clearInterval(healthTimer)
    healthTimer = null
  }
})

function openLogin(): void {
  loginOpen.value = true
}
</script>

<template>
  <XProvider :locale="locale" :theme="theme">
    <div class="app-shell">
      <ConversationSidebar :open="sidebarOpen" @close="sidebarOpen = false" />
      <div
        v-if="sidebarOpen"
        class="sidebar-backdrop"
        aria-hidden="true"
        @click="sidebarOpen = false"
      ></div>
      <div class="main-column">
        <AppHeader
          @toggle-sidebar="sidebarOpen = !sidebarOpen"
          @open-login="openLogin"
        />
        <ChatPanel @open-login="openLogin" />
      </div>
      <LoginModal v-model:open="loginOpen" />
    </div>
  </XProvider>
</template>
