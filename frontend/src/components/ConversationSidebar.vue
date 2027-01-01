<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { Button, Input, Popconfirm, Tooltip } from 'ant-design-vue'
import {
  CheckOutlined,
  CloseOutlined,
  DeleteOutlined,
  EditOutlined,
  FolderOpenOutlined,
  MessageOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  PlusOutlined,
  SafetyOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import type { ConversationSummary } from '@/api/types'
import { useConversationsStore } from '@/stores/conversations'
import { formatConversationTime } from '@/utils/format'
import { useHashRoute, type AppRoute } from '@/composables/useHashRoute'

const props = defineProps<{ open: boolean; collapsed: boolean }>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'toggle-collapse'): void
}>()

const store = useConversationsStore()
const { route: currentRoute, navigate } = useHashRoute()

const isCollapsed = computed(() => props.collapsed && !props.open)
const query = ref('')

/* ------------------------------ 书房导航 ------------------------------ */
const canSeeAdmin = computed(
  () => store.role === 'admin' || (!store.authEnforced && !store.authRequired),
)
const navItems = computed<Array<{ key: AppRoute; label: string; admin?: boolean }>>(() => {
  const items: Array<{ key: AppRoute; label: string; admin?: boolean }> = [
    { key: 'chat', label: '书房问答' },
    { key: 'library', label: '知识资料库' },
  ]
  if (canSeeAdmin.value) items.push({ key: 'admin', label: '运行与治理', admin: true })
  return items
})
const roleBadgeLabel = computed(() => {
  if (store.role === 'guest') return '访客'
  if (store.authenticated) return '管理员'
  return '本机模式'
})
const roleBadgeClass = computed(() => {
  if (store.role === 'guest') return 'is-guest'
  if (store.authenticated) return 'is-admin'
  return 'is-local'
})
const identityName = computed(() => {
  if (store.role === 'guest') return store.subjectId ?? store.username ?? 'guest'
  return store.username ?? 'local'
})
const identityDescription = computed(() => {
  if (currentRoute.value === 'library') {
    return '正在翻阅当前索引内的知识笔记；仅可浏览与预览真实索引片段，对话内容不会写入知识库。'
  }
  return '正在集中观测知识库索引、服务运行指标、在线会话、反馈收件箱与脱敏审计流。'
})

function goRoute(route: AppRoute): void {
  navigate(route)
  emit('close')
}

/* ------------------------------ 搜索过滤与时间分组 ------------------------------ */
const filteredConversations = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  if (!keyword) return store.conversations
  return store.conversations.filter((conversation) =>
    (conversation.title || '新对话').toLowerCase().includes(keyword),
  )
})

interface ConversationGroup {
  key: string
  label: string
  items: ConversationSummary[]
}

const GROUP_ORDER: Array<{ key: string; label: string }> = [
  { key: 'today', label: '今天' },
  { key: 'yesterday', label: '昨天' },
  { key: 'week', label: '近 7 天' },
  { key: 'earlier', label: '更早' },
]

function dayBucket(iso: string): string {
  const date = dayjs(iso)
  if (!date.isValid()) return 'earlier'
  const today = dayjs().startOf('day')
  if (date.isSame(today, 'day')) return 'today'
  if (date.isSame(today.subtract(1, 'day'), 'day')) return 'yesterday'
  if (date.isAfter(today.subtract(7, 'day'))) return 'week'
  return 'earlier'
}

const groups = computed<ConversationGroup[]>(() => {
  const buckets = new Map<string, ConversationSummary[]>()
  for (const conversation of filteredConversations.value) {
    const key = dayBucket(conversation.updated_at)
    const list = buckets.get(key)
    if (list) list.push(conversation)
    else buckets.set(key, [conversation])
  }
  return GROUP_ORDER.filter((group) => (buckets.get(group.key) ?? []).length > 0).map(
    (group) => ({
      key: group.key,
      label: group.label,
      items: buckets.get(group.key) ?? [],
    }),
  )
})

function conversationMeta(conversation: ConversationSummary): string {
  const time = formatConversationTime(conversation.updated_at)
  const count = conversation.message_count || 0
  if (time && count) return `${time} · ${count} 条消息`
  if (time) return `${time} · 暂无消息`
  return count ? `${count} 条消息` : '暂无消息'
}

/* ------------------------------ 新建/切换 ------------------------------ */
async function handleCreate(): Promise<void> {
  if (store.creating) return
  await store.newConversation()
  emit('close')
}

async function handleSelect(key: string): Promise<void> {
  if (!key || renamingId.value) return
  if (store.sending) store.cancelAsk()
  await store.selectConversation(key)
  emit('close')
}

async function handleDelete(id: string): Promise<void> {
  await store.deleteConversation(id)
}

/* ------------------------------ 内联重命名 ------------------------------ */
const renamingId = ref<string | null>(null)
const renameDraft = ref('')
const renameError = ref<string | null>(null)
const renamingBusy = ref(false)

function focusRenameInput(id: string): void {
  void nextTick(() => {
    if (typeof document === 'undefined') return
    const input = document.getElementById(`rename-input-${id}`) as HTMLInputElement | null
    input?.focus()
    input?.select()
  })
}

function startRename(conversation: ConversationSummary): void {
  renamingId.value = conversation.id
  renameDraft.value = conversation.title || '新对话'
  renameError.value = null
  focusRenameInput(conversation.id)
}

function cancelRename(): void {
  renamingId.value = null
  renameDraft.value = ''
  renameError.value = null
  renamingBusy.value = false
}

async function submitRename(id: string): Promise<void> {
  if (renamingBusy.value || renamingId.value !== id) return
  const title = renameDraft.value.trim()
  if (!title) {
    renameError.value = '标题不能为空'
    return
  }
  if (title.length > 80) {
    renameError.value = '标题不能超过 80 个字符'
    return
  }
  renamingBusy.value = true
  renameError.value = null
  const ok = await store.renameConversation(id, title)
  renamingBusy.value = false
  if (ok) {
    cancelRename()
  } else {
    renameError.value = store.actionError?.message ?? '重命名失败，请稍后重试'
    store.clearActionError()
  }
}
</script>

<template>
  <aside
    class="sidebar"
    :class="{ 'is-open': open, 'is-collapsed': isCollapsed }"
    aria-label="笔记会话"
  >
    <div class="sidebar-head">
      <div v-if="!isCollapsed" class="sidebar-heading">
        <span class="sidebar-eyebrow">NOTEBOOK</span>
        <span class="sidebar-title">笔记会话</span>
      </div>
      <Tooltip :title="collapsed ? '展开会话栏' : '收起会话栏'">
        <button
          type="button"
          class="sidebar-collapse-btn"
          :aria-label="collapsed ? '展开会话栏' : '收起会话栏'"
          @click="emit('toggle-collapse')"
        >
          <MenuUnfoldOutlined v-if="collapsed" />
          <MenuFoldOutlined v-else />
        </button>
      </Tooltip>
      <Button
        class="sidebar-close"
        type="text"
        shape="circle"
        aria-label="关闭会话列表"
        @click="emit('close')"
      >
        <template #icon><CloseOutlined /></template>
      </Button>
    </div>

    <nav class="study-nav" aria-label="书房导航">
      <template v-if="isCollapsed">
        <Tooltip
          v-for="item in navItems"
          :key="item.key"
          :title="item.label"
          placement="right"
        >
          <button
            type="button"
            class="study-nav-item is-rail"
            :class="{ 'is-active': currentRoute === item.key }"
            :aria-label="item.label"
            :aria-current="currentRoute === item.key ? 'page' : undefined"
            @click="goRoute(item.key)"
          >
            <MessageOutlined v-if="item.key === 'chat'" />
            <FolderOpenOutlined v-else-if="item.key === 'library'" />
            <SafetyOutlined v-else />
          </button>
        </Tooltip>
      </template>
      <template v-else>
        <p class="study-nav-eyebrow">STUDY ROOM</p>
        <button
          v-for="item in navItems"
          :key="item.key"
          type="button"
          class="study-nav-item"
          :class="{ 'is-active': currentRoute === item.key }"
          :aria-current="currentRoute === item.key ? 'page' : undefined"
          @click="goRoute(item.key)"
        >
          <MessageOutlined v-if="item.key === 'chat'" class="study-nav-icon" />
          <FolderOpenOutlined v-else-if="item.key === 'library'" class="study-nav-icon" />
          <SafetyOutlined v-else class="study-nav-icon" />
          <span class="study-nav-label">{{ item.label }}</span>
          <span v-if="item.admin" class="study-nav-tag">ADMIN</span>
        </button>
      </template>
    </nav>

    <template v-if="currentRoute === 'chat'">
    <div class="sidebar-actions">
      <Tooltip v-if="isCollapsed" title="新建会话">
        <button
          type="button"
          class="rail-new-btn"
          aria-label="新建会话"
          :disabled="store.creating"
          @click="handleCreate"
        >
          <PlusOutlined />
        </button>
      </Tooltip>
      <Button
        v-else
        type="primary"
        block
        class="new-chat-btn"
        :loading="store.creating"
        @click="handleCreate"
      >
        <template #icon><PlusOutlined /></template>
        新建会话
      </Button>
    </div>

    <div v-if="!isCollapsed" class="sidebar-search">
      <Input
        v-model:value="query"
        allow-clear
        class="sidebar-search-input"
        placeholder="搜索会话标题…"
        aria-label="搜索会话标题"
      >
        <template #prefix><SearchOutlined /></template>
      </Input>
    </div>

    <div class="sidebar-list" role="navigation" aria-label="会话列表">
      <template v-if="isCollapsed">
        <Tooltip
          v-for="conversation in store.conversations"
          :key="conversation.id"
          :title="conversation.title || '新对话'"
          placement="right"
        >
          <button
            type="button"
            class="rail-conv-btn"
            :class="{ 'is-active': conversation.id === store.activeId }"
            :aria-label="conversation.title || '新对话'"
            @click="handleSelect(conversation.id)"
          >
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" aria-hidden="true">
              <path
                d="M5.5 6.6c2.4-.7 4.5-.2 6.5 1.1 2-1.3 4.1-1.8 6.5-1.1v9.8c-2.4-.7-4.5-.2-6.5 1.1-2-1.3-4.1-1.8-6.5-1.1V6.6Z"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linejoin="round"
              />
              <path d="M12 7.7v9.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
            </svg>
          </button>
        </Tooltip>
      </template>

      <template v-else>
        <div
          v-if="store.loadingList && store.conversations.length === 0"
          class="sidebar-hint"
          role="status"
        >
          <span class="spinner spinner-sm" aria-hidden="true"></span>
          正在加载会话…
        </div>
        <div
          v-else-if="filteredConversations.length === 0 && query.trim()"
          class="sidebar-hint is-empty"
        >
          没有匹配“{{ query.trim() }}”的会话。
        </div>
        <div
          v-else-if="store.conversations.length === 0 && store.initialized"
          class="sidebar-hint is-empty"
        >
          还没有会话，点击上方“新建会话”开始提问。
        </div>

        <section
          v-for="group in groups"
          :key="group.key"
          class="conv-group"
          :aria-label="group.label"
        >
          <h3 class="conv-group-label">{{ group.label }}</h3>
          <div class="conv-group-items">
            <template v-for="item in group.items" :key="item.id">
            <div
              v-if="renamingId === item.id"
              class="conv-row is-renaming"
            >
              <Input
                :id="`rename-input-${item.id}`"
                v-model:value="renameDraft"
                size="small"
                :maxlength="80"
                class="rename-input"
                aria-label="新的会话标题"
                @press-enter="submitRename(item.id)"
                @keydown.esc.stop.prevent="cancelRename"
                @click.stop
              />
              <div class="rename-actions">
                <button
                  type="button"
                  class="rename-action-btn is-ok"
                  aria-label="保存标题"
                  :disabled="renamingBusy"
                  @click.stop="submitRename(item.id)"
                >
                  <CheckOutlined />
                </button>
                <button
                  type="button"
                  class="rename-action-btn"
                  aria-label="取消重命名"
                  @click.stop="cancelRename"
                >
                  <CloseOutlined />
                </button>
              </div>
              <p v-if="renameError" class="rename-error" role="alert">{{ renameError }}</p>
            </div>

            <div
              v-else
              class="conv-row"
              :class="{ 'is-active': item.id === store.activeId }"
              role="button"
              tabindex="0"
              :aria-current="item.id === store.activeId ? 'true' : undefined"
              @click="handleSelect(item.id)"
              @keydown.enter.prevent="handleSelect(item.id)"
              @keydown.space.prevent="handleSelect(item.id)"
            >
              <span class="conv-glyph" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none">
                  <path
                    d="M5.5 6.6c2.4-.7 4.5-.2 6.5 1.1 2-1.3 4.1-1.8 6.5-1.1v9.8c-2.4-.7-4.5-.2-6.5 1.1-2-1.3-4.1-1.8-6.5-1.1V6.6Z"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linejoin="round"
                  />
                  <path d="M12 7.7v9.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
                </svg>
              </span>
              <div class="conv-copy">
                <span class="conv-title" :title="item.title || '新对话'">
                  {{ item.title || '新对话' }}
                </span>
                <span class="conv-time">{{ conversationMeta(item) }}</span>
              </div>
              <div class="conv-actions">
                <Tooltip title="重命名">
                  <button
                    type="button"
                    class="conv-action-btn"
                    aria-label="重命名会话"
                    @click.stop="startRename(item)"
                  >
                    <EditOutlined />
                  </button>
                </Tooltip>
                <Popconfirm
                  :title="`删除「${item.title || '新对话'}」？`"
                  description="删除后不可恢复，该会话的历史消息将一并移除。"
                  ok-text="删除"
                  cancel-text="取消"
                  placement="right"
                  :ok-button-props="{ danger: true }"
                  @confirm="handleDelete(item.id)"
                >
                  <button
                    type="button"
                    class="conv-action-btn is-danger"
                    aria-label="删除会话"
                    @click.stop
                  >
                    <DeleteOutlined />
                  </button>
                </Popconfirm>
              </div>
            </div>
            </template>
          </div>
        </section>
      </template>
    </div>
    </template>

    <div
      v-else-if="!isCollapsed"
      class="sidebar-identity-card"
      aria-label="当前身份"
    >
      <span class="identity-eyebrow">
        {{ currentRoute === 'library' ? 'LIBRARY CARD' : 'GOVERNANCE CARD' }}
      </span>
      <div class="identity-role-row">
        <span class="identity-role-badge" :class="roleBadgeClass">
          {{ roleBadgeLabel }}
        </span>
        <span class="identity-name" :title="identityName">{{ identityName }}</span>
      </div>
      <p class="identity-desc">{{ identityDescription }}</p>
      <p class="identity-quota">
        <span class="identity-quota-dot" aria-hidden="true"></span>
        访客空间：会话、反馈与问答配额按独立身份隔离，与管理员及其他访客互不混用。
      </p>
    </div>

    <div v-if="!isCollapsed" class="sidebar-foot">
      <p>
        <span class="foot-dot" aria-hidden="true"></span>
        知识库 <code>notes/*.md</code> · 证据不足会明确拒答
      </p>
    </div>
  </aside>
</template>
