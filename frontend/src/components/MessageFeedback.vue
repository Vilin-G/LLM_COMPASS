<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  CloseOutlined,
  DislikeOutlined,
  LikeOutlined,
} from '@ant-design/icons-vue'
import type { FeedbackReason } from '@/api/types'
import { useConversationsStore } from '@/stores/conversations'
import { isRateLimitInfo, toUiError } from '@/utils/errors'
import { FEEDBACK_REASON_OPTIONS, feedbackReasonLabel } from '@/utils/roles'

const props = defineProps<{ messageId: string }>()

const store = useConversationsStore()

const feedback = computed(() => store.feedbackMap[props.messageId] ?? null)

const panelOpen = ref(false)
const reason = ref<FeedbackReason>('other')
const comment = ref('')
const submitting = ref(false)
const errorMessage = ref<string | null>(null)

const isKnownReason = (value: string | null | undefined): value is FeedbackReason =>
  !!value && FEEDBACK_REASON_OPTIONS.some((option) => option.value === value)

const stateText = computed(() => {
  const current = feedback.value
  if (!current) return ''
  if (current.rating === 'up') return '已反馈：有帮助'
  const reasonText = feedbackReasonLabel(current.reason)
  return reasonText ? `已反馈：需改进 · ${reasonText}` : '已反馈：需改进'
})

function mapError(err: unknown): string {
  const info = toUiError(err)
  if (info.status === 401 || info.code === 'AUTH_REQUIRED') {
    return '登录状态已失效，请重新登录后再反馈'
  }
  if (info.status === 404 || info.code === 'FEEDBACK_TARGET_NOT_FOUND') {
    return '该回答尚未持久化或已被删除，无法提交反馈'
  }
  if (info.status === 429 || isRateLimitInfo(info)) {
    return '反馈提交较频繁，请稍后重试'
  }
  if (info.status === 0 || info.code === 'NETWORK_ERROR') {
    return '网络异常，反馈未提交成功，请稍后重试'
  }
  if (info.status === 403 || info.code === 'FORBIDDEN') {
    return '当前身份无权提交反馈'
  }
  return info.message || '反馈提交失败，请稍后重试'
}

async function handleUp(): Promise<void> {
  if (submitting.value) return
  submitting.value = true
  errorMessage.value = null
  try {
    await store.submitFeedback(props.messageId, 'up')
    panelOpen.value = false
  } catch (err) {
    errorMessage.value = mapError(err)
  } finally {
    submitting.value = false
  }
}

function toggleDown(): void {
  if (submitting.value) return
  errorMessage.value = null
  if (panelOpen.value) {
    panelOpen.value = false
    return
  }
  const current = feedback.value
  if (current && current.rating === 'down') {
    reason.value = isKnownReason(current.reason) ? current.reason : 'other'
    comment.value = current.comment ?? ''
  } else {
    reason.value = 'other'
    comment.value = ''
  }
  panelOpen.value = true
}

function closePanel(): void {
  if (submitting.value) return
  panelOpen.value = false
  errorMessage.value = null
}

async function submitDown(): Promise<void> {
  if (submitting.value) return
  submitting.value = true
  errorMessage.value = null
  try {
    await store.submitFeedback(props.messageId, 'down', {
      reason: reason.value,
      comment: comment.value.trim() || null,
    })
    panelOpen.value = false
  } catch (err) {
    errorMessage.value = mapError(err)
  } finally {
    submitting.value = false
  }
}

watch(
  () => props.messageId,
  () => {
    panelOpen.value = false
    errorMessage.value = null
    reason.value = 'other'
    comment.value = ''
  },
)
</script>

<template>
  <div class="feedback-widget" :data-message-id="messageId">
    <div class="feedback-actions" role="group" aria-label="回答反馈">
      <button
        type="button"
        class="feedback-btn feedback-btn-up"
        :class="{ 'is-active': feedback?.rating === 'up' }"
        :disabled="submitting"
        :aria-pressed="feedback?.rating === 'up'"
        aria-label="有帮助"
        title="有帮助"
        @click="handleUp"
      >
        <LikeOutlined />
        <span>有帮助</span>
      </button>
      <button
        type="button"
        class="feedback-btn feedback-btn-down"
        :class="{
          'is-active': feedback?.rating === 'down',
          'is-open': panelOpen,
        }"
        :disabled="submitting"
        :aria-pressed="feedback?.rating === 'down'"
        :aria-expanded="panelOpen"
        aria-label="需改进"
        title="需改进"
        @click="toggleDown"
      >
        <DislikeOutlined />
        <span>需改进</span>
      </button>
      <span v-if="stateText" class="feedback-state">{{ stateText }}</span>
    </div>

    <p v-if="errorMessage" class="feedback-error" role="alert">{{ errorMessage }}</p>

    <div v-if="panelOpen" class="feedback-panel" role="dialog" aria-label="改进反馈">
      <div class="feedback-panel-head">
        <span class="feedback-panel-title">哪里需要改进？</span>
        <button
          type="button"
          class="feedback-panel-close"
          aria-label="收起反馈"
          title="收起"
          @click="closePanel"
        >
          <CloseOutlined />
        </button>
      </div>

      <div class="feedback-reasons" role="radiogroup" aria-label="反馈原因">
        <button
          v-for="option in FEEDBACK_REASON_OPTIONS"
          :key="option.value"
          type="button"
          class="feedback-reason"
          :class="{ 'is-selected': reason === option.value }"
          role="radio"
          :aria-checked="reason === option.value"
          :data-reason="option.value"
          @click="reason = option.value as FeedbackReason"
        >
          {{ option.label }}
        </button>
      </div>

      <label class="feedback-comment-label" :for="`feedback-comment-${messageId}`">
        补充说明（选填）
      </label>
      <textarea
        :id="`feedback-comment-${messageId}`"
        v-model="comment"
        class="feedback-comment"
        maxlength="500"
        rows="3"
        placeholder="告诉书房具体哪里不准确或不完整…"
        @input="errorMessage = null"
      ></textarea>
      <div class="feedback-panel-foot">
        <span class="feedback-count">{{ comment.length }}/500</span>
        <div class="feedback-panel-actions">
          <button
            type="button"
            class="feedback-cancel"
            :disabled="submitting"
            @click="closePanel"
          >
            取消
          </button>
          <button
            type="button"
            class="feedback-submit"
            :disabled="submitting"
            @click="submitDown"
          >
            {{ submitting ? '提交中…' : '提交反馈' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
