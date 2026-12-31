<script setup lang="ts">
import { computed, h, ref } from 'vue'
import { Button, Input, Modal } from 'ant-design-vue'
import type { MenuProps } from 'ant-design-vue'
import { Conversations } from 'ant-design-x-vue'
import type { Conversation, CreationProps, ItemType } from 'ant-design-x-vue'
import { CloseOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { useConversationsStore } from '@/stores/conversations'
import { formatConversationTime } from '@/utils/format'

defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const store = useConversationsStore()

const items = computed<ItemType[]>(() =>
  store.conversations.map((conversation): Conversation => {
    const title = conversation.title || '新对话'
    const time = formatConversationTime(conversation.updated_at)
    const meta = time
      ? `${time}${conversation.message_count ? ` · ${conversation.message_count} 条消息` : ''}`
      : conversation.message_count
        ? `${conversation.message_count} 条消息`
        : '暂无消息'
    return {
      key: conversation.id,
      label: h('div', { class: 'conv-item' }, [
        h('span', { class: 'conv-title', title }, title),
        h('span', { class: 'conv-time' }, meta),
      ]),
    }
  }),
)

const creation = computed<CreationProps>(() => ({
  // 运行时 prop 校验要求 label 为函数（传入 VNode/string 会在控制台报 Vue prop type 警告）
  label: () => h('span', { class: 'creation-label-text' }, '新建对话'),
  align: 'start',
  disabled: store.creating,
  icon: () => h(PlusOutlined),
  onClick: () => {
    void handleCreate()
  },
}))

function menuFor(conversation: Conversation): MenuProps {
  return {
    items: [
      { key: 'rename', label: '重命名' },
      { key: 'delete', label: '删除', danger: true },
    ],
    onClick: (info) => {
      const event = info.domEvent as { stopPropagation?: () => void } | undefined
      event?.stopPropagation?.()
      if (info.key === 'rename') openRename(conversation.key)
      else if (info.key === 'delete') openDelete(conversation.key)
    },
  }
}

async function handleCreate(): Promise<void> {
  if (store.creating) return
  await store.newConversation()
  emit('close')
}

async function handleSelect(key: string): Promise<void> {
  if (!key) return
  if (store.sending) store.cancelAsk()
  await store.selectConversation(key)
  emit('close')
}

/* ------------------------------ 重命名 ------------------------------ */
const renameOpen = ref(false)
const renameTargetId = ref<string | null>(null)
const renameTargetTitle = ref('')
const renameDraft = ref('')
const renameError = ref<string | null>(null)
const renaming = ref(false)

function openRename(id: string): void {
  const target = store.conversations.find((item) => item.id === id)
  renameTargetId.value = id
  renameTargetTitle.value = target?.title ?? ''
  renameDraft.value = target?.title ?? ''
  renameError.value = null
  renameOpen.value = true
}

async function submitRename(): Promise<void> {
  if (renaming.value || !renameTargetId.value) return
  const title = renameDraft.value.trim()
  if (!title) {
    renameError.value = '标题不能为空'
    return
  }
  if (title.length > 80) {
    renameError.value = '标题不能超过 80 个字符'
    return
  }
  renaming.value = true
  renameError.value = null
  const ok = await store.renameConversation(renameTargetId.value, title)
  renaming.value = false
  if (ok) {
    renameOpen.value = false
  } else {
    renameError.value = store.actionError?.message ?? '重命名失败，请稍后重试'
    store.clearActionError()
  }
}

/* ------------------------------ 删除确认 ------------------------------ */
const deleteOpen = ref(false)
const deleteTargetId = ref<string | null>(null)
const deleteTargetTitle = ref('')
const deleteError = ref<string | null>(null)
const deleting = ref(false)

function openDelete(id: string): void {
  const target = store.conversations.find((item) => item.id === id)
  deleteTargetId.value = id
  deleteTargetTitle.value = target?.title ?? '新对话'
  deleteError.value = null
  deleteOpen.value = true
}

async function confirmDelete(): Promise<void> {
  if (deleting.value || !deleteTargetId.value) return
  deleting.value = true
  deleteError.value = null
  const ok = await store.deleteConversation(deleteTargetId.value)
  deleting.value = false
  if (ok) {
    deleteOpen.value = false
  } else {
    deleteError.value = store.actionError?.message ?? '删除失败，请稍后重试'
    store.clearActionError()
  }
}
</script>

<template>
  <aside class="sidebar" :class="{ 'is-open': open }">
    <div class="sidebar-head">
      <div class="sidebar-brand">
        <span class="sidebar-brand-title">LLM Compass</span>
        <span class="sidebar-brand-sub">RAG 学习笔记问答</span>
      </div>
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

    <div class="sidebar-conversations">
      <Conversations
        :items="items"
        :active-key="store.activeId ?? undefined"
        :menu="menuFor"
        :creation="creation"
        :on-active-change="(key: string) => handleSelect(key)"
      />
      <div v-if="store.loadingList && store.conversations.length === 0" class="sidebar-hint" role="status">
        <span class="spinner spinner-sm" aria-hidden="true"></span>
        正在加载会话…
      </div>
      <div
        v-else-if="!store.conversations.length && store.initialized && !store.authRequired"
        class="sidebar-hint"
      >
        还没有会话，点击上方“新建对话”开始提问。
      </div>
    </div>

    <div class="sidebar-foot">
      <p>
        <span class="foot-dot" aria-hidden="true"></span>
        知识库 <code>notes/*.md</code> · 证据不足会明确拒答
      </p>
    </div>

    <Modal
      v-model:open="renameOpen"
      title="重命名会话"
      ok-text="保存"
      cancel-text="取消"
      :confirm-loading="renaming"
      :destroy-on-close="true"
      @ok="submitRename"
    >
      <div class="modal-body">
        <p class="modal-hint">当前标题：{{ renameTargetTitle || '新对话' }}</p>
        <Input
          v-model:value="renameDraft"
          :maxlength="80"
          show-count
          placeholder="输入新的会话标题（1~80 个字符）"
          @press-enter="submitRename"
        />
        <p v-if="renameError" class="modal-error" role="alert">{{ renameError }}</p>
      </div>
    </Modal>

    <Modal
      v-model:open="deleteOpen"
      title="删除会话"
      ok-text="删除"
      cancel-text="取消"
      :confirm-loading="deleting"
      :ok-button-props="{ danger: true }"
      :destroy-on-close="true"
      @ok="confirmDelete"
    >
      <div class="modal-body">
        <p class="modal-hint">
          确定删除会话「<strong>{{ deleteTargetTitle }}</strong>」吗？
        </p>
        <p class="modal-warn">删除后不可恢复，该会话的历史消息将一并移除。</p>
        <p v-if="deleteError" class="modal-error" role="alert">{{ deleteError }}</p>
      </div>
    </Modal>
  </aside>
</template>
