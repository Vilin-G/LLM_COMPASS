<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ConfigProvider, message } from 'ant-design-vue'
import zhCN from 'ant-design-vue/es/locale/zh_CN'
import { XProvider, zh_CN as xZhCN } from 'ant-design-x-vue'
import AdminConsolePanel from '@/components/AdminConsolePanel.vue'
import AppHeader from '@/components/AppHeader.vue'
import ChatPanel from '@/components/ChatPanel.vue'
import ConversationSidebar from '@/components/ConversationSidebar.vue'
import LibraryPanel from '@/components/LibraryPanel.vue'
import LoginView from '@/components/LoginView.vue'
import { useHashRoute } from '@/composables/useHashRoute'
import { useConversationsStore } from '@/stores/conversations'

const store = useConversationsStore()
const { route, navigate } = useHashRoute()
const sidebarOpen = ref(false)
const sidebarCollapsed = ref(false)

const locale = { ...zhCN, ...xZhCN }
const theme = {
  token: {
    colorPrimary: '#0F766E',
    colorInfo: '#0F766E',
    colorSuccess: '#15803D',
    colorWarning: '#B45309',
    colorError: '#9A3412',
    borderRadius: 12,
    borderRadiusLG: 14,
    borderRadiusSM: 8,
    colorText: '#292524',
    colorTextSecondary: '#57534E',
    colorTextTertiary: '#8A8178',
    colorBorder: '#E3DACB',
    colorBorderSecondary: '#EEE7DA',
    colorBgContainer: '#FFFDF9',
    colorBgElevated: '#FFFDF9',
    colorBgLayout: '#FAF8F4',
    colorBgSpotlight: '#292524',
    controlHeight: 40,
    controlHeightLG: 46,
    fontFamily:
      '"IBM Plex Sans", "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, -apple-system, sans-serif',
    fontSize: 14,
    lineWidth: 1,
    wireframe: false,
  },
  components: {
    Button: {
      primaryShadow: '0 6px 16px rgba(15, 118, 110, 0.22)',
      defaultShadow: '0 1px 2px rgba(63, 46, 28, 0.05)',
      fontWeight: 600,
    },
    Input: {
      activeShadow: '0 0 0 4px rgba(15, 118, 110, 0.12)',
      hoverBorderColor: '#5BA8A0',
      activeBorderColor: '#0F766E',
    },
    Drawer: {
      colorBgElevated: '#FCF9F3',
      paddingLG: 24,
    },
    Popover: {
      colorBgElevated: '#FFFDF9',
    },
    Tooltip: {
      colorBgSpotlight: '#292524',
    },
  },
}

const showLogin = computed(
  () => store.authStatusLoaded && store.authRequired && !store.authenticated,
)
const showShell = computed(() => store.authStatusLoaded && !showLogin.value)
const showBoot = computed(() => !store.authStatusLoaded && store.booting)
const canAccessAdmin = computed(
  () => store.role === 'admin' || (!store.authEnforced && !store.authRequired),
)
const showAdmin = computed(
  () => route.value === 'admin' && canAccessAdmin.value,
)

// 角色路由守卫：guest（或非本机免登录模式的无角色用户）访问 #/admin 时温和弹回 #/chat。
watch(
  [route, showShell, canAccessAdmin],
  () => {
    if (!showShell.value) return
    if (route.value !== 'admin') return
    if (canAccessAdmin.value) return
    navigate('chat', { replace: true })
    message.info('运行与治理仅管理员可见')
  },
  { immediate: true },
)

watch(route, () => {
  sidebarOpen.value = false
})

let healthTimer: ReturnType<typeof setInterval> | null = null

watch(
  () => store.authenticated,
  (authed) => {
    if (authed) void store.refreshHealth()
  },
)

onMounted(async () => {
  try {
    if (typeof localStorage !== 'undefined') {
      sidebarCollapsed.value = localStorage.getItem('llm-compass:sidebar-collapsed') === '1'
    }
  } catch {
    sidebarCollapsed.value = false
  }
  if (store.booting) {
    await store.bootstrap()
  }
  if (!showLogin.value) void store.refreshHealth()
  healthTimer = setInterval(() => {
    if (!showLogin.value) void store.refreshHealth()
  }, 60_000)
})

watch(sidebarCollapsed, (value) => {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem('llm-compass:sidebar-collapsed', value ? '1' : '0')
    }
  } catch {
    /* ignore */
  }
})

onBeforeUnmount(() => {
  if (healthTimer) {
    clearInterval(healthTimer)
    healthTimer = null
  }
})
</script>

<template>
  <ConfigProvider :locale="zhCN" :theme="theme">
    <XProvider :locale="locale" :theme="theme">
      <div class="app-root">
        <LoginView v-if="showLogin" />

        <div
          v-else-if="showShell"
          class="app-shell"
          :class="{ 'is-sidebar-collapsed': sidebarCollapsed }"
        >
          <ConversationSidebar
            :open="sidebarOpen"
            :collapsed="sidebarCollapsed"
            @close="sidebarOpen = false"
            @toggle-collapse="sidebarCollapsed = !sidebarCollapsed"
          />
          <div
            v-if="sidebarOpen"
            class="sidebar-backdrop"
            aria-hidden="true"
            @click="sidebarOpen = false"
          ></div>
          <div class="main-column">
            <AppHeader @toggle-sidebar="sidebarOpen = !sidebarOpen" />
            <ChatPanel v-if="route === 'chat'" />
            <LibraryPanel v-else-if="route === 'library'" />
            <AdminConsolePanel v-else-if="showAdmin" />
            <ChatPanel v-else />
          </div>
        </div>

        <div v-else-if="showBoot" class="boot-screen" role="status" aria-live="polite">
          <span class="boot-mark" aria-hidden="true">
            <svg viewBox="0 0 44 44" width="40" height="40" fill="none">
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
          <span class="boot-title">LLM Compass</span>
          <span class="boot-sub">正在打开知识证据书房…</span>
        </div>
      </div>
    </XProvider>
  </ConfigProvider>
</template>
