<script setup lang="ts">
import { computed } from 'vue'
import { Button } from 'ant-design-vue'
import { Sender } from 'ant-design-x-vue'
import { LoadingOutlined, SendOutlined } from '@ant-design/icons-vue'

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

const value = computed({
  get: () => props.modelValue,
  set: (next: string) => emit('update:modelValue', next),
})

const canSubmit = computed(
  () =>
    !props.sending &&
    !props.disabled &&
    props.rateLimitRemaining <= 0 &&
    props.modelValue.trim().length > 0,
)

const placeholder = computed(() =>
  props.disabled
    ? '请先登录后继续提问…'
    : '问点笔记里写过的东西，例如：混合检索是怎么做的？',
)

function submit(message: string): void {
  if (props.sending || props.disabled || props.rateLimitRemaining > 0) return
  const text = String(message ?? '').trim()
  if (!text) return
  emit('update:modelValue', '')
  emit('submit', text)
}

function stop(): void {
  emit('stop')
}
</script>

<template>
  <div class="composer">
    <Sender
      v-model:value="value"
      :loading="sending"
      :disabled="disabled"
      :placeholder="placeholder"
      :auto-size="{ minRows: 1, maxRows: 6 }"
      submit-type="enter"
      :on-submit="submit"
      :on-cancel="stop"
      class="composer-sender"
    >
      <template #suffix>
        <Button v-if="sending" danger class="stop-button" @click="stop">
          <template #icon><LoadingOutlined /></template>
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
    </Sender>
  </div>
</template>
