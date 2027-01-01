<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button } from 'ant-design-vue'
import { Sender } from 'ant-design-x-vue'
import type { SenderRef } from 'ant-design-x-vue'
import { SendOutlined, StopOutlined } from '@ant-design/icons-vue'

const MAX_QUESTION_LENGTH = 2000

const props = defineProps<{
  modelValue: string
  sending: boolean
  disabled?: boolean
  rateLimitRemaining: number
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'submit', value: string): void
  (e: 'stop'): void
}>()

const senderRef = ref<SenderRef | null>(null)

const value = computed({
  get: () => props.modelValue,
  set: (next: string) => emit('update:modelValue', next),
})

const charCount = computed(() => props.modelValue.length)
const overLimit = computed(() => charCount.value > MAX_QUESTION_LENGTH)

const canSubmit = computed(
  () =>
    !props.sending &&
    !props.disabled &&
    props.rateLimitRemaining <= 0 &&
    !overLimit.value &&
    props.modelValue.trim().length > 0,
)

const placeholder = computed(() =>
  props.disabled
    ? '请先登录后继续提问…'
    : '问点笔记里写过的东西，例如：BM25 的 b 参数默认值是多少？',
)

function submit(message: string): void {
  if (!canSubmit.value) return
  const text = String(message ?? '').trim()
  if (!text) return
  emit('update:modelValue', '')
  emit('submit', text)
}

function stop(): void {
  emit('stop')
}

function focus(): void {
  senderRef.value?.focus()
}

defineExpose({ focus })
</script>

<template>
  <div class="composer" :class="{ 'is-over-limit': overLimit }">
    <Sender
      ref="senderRef"
      v-model:value="value"
      :loading="sending"
      :disabled="disabled"
      :placeholder="placeholder"
      :auto-size="{ minRows: 1, maxRows: 6 }"
      submit-type="enter"
      :send-disabled="!canSubmit"
      :on-submit="submit"
      :on-cancel="stop"
      class="composer-sender"
    >
      <template #suffix>
        <Button v-if="sending" class="stop-button" @click="stop">
          <template #icon><StopOutlined /></template>
          停止生成
        </Button>
        <Button
          v-else
          type="primary"
          class="send-button"
          :disabled="!canSubmit"
          @click="submit(value)"
        >
          <template #icon><SendOutlined /></template>
          发送
        </Button>
      </template>
      <template #footer>
        <div class="composer-meta">
          <span class="composer-hint">
            <span class="hint-key">Enter</span> 发送 ·
            <span class="hint-key">Shift+Enter</span> 换行
          </span>
          <span class="composer-count" :class="{ 'is-over': overLimit }">
            {{ charCount }} / {{ MAX_QUESTION_LENGTH }}
            <template v-if="overLimit">（超出上限，请精简）</template>
          </span>
        </div>
      </template>
    </Sender>
  </div>
</template>
