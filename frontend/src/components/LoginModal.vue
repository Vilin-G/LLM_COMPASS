<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Alert, Button, Input, Modal } from 'ant-design-vue'
import { useConversationsStore } from '@/stores/conversations'
import { apiUrl } from '@/api/http'
import { isRateLimitInfo, toUiError } from '@/utils/errors'
import type { UiErrorInfo } from '@/types/ui'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'logged-in'): void
}>()

const store = useConversationsStore()

const username = ref('')
const password = ref('')
const submitting = ref(false)
const error = ref<UiErrorInfo | null>(null)
const limitUntil = ref(0)
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null

const remaining = computed(() =>
  limitUntil.value > now.value
    ? Math.max(1, Math.ceil((limitUntil.value - now.value) / 1000))
    : 0,
)

function stopTimer(): void {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function startTimer(): void {
  if (timer) return
  timer = setInterval(() => {
    now.value = Date.now()
    if (now.value >= limitUntil.value) {
      stopTimer()
      limitUntil.value = 0
    }
  }, 500)
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      error.value = null
      password.value = ''
      limitUntil.value = 0
      stopTimer()
    } else {
      password.value = ''
      stopTimer()
    }
  },
)

onBeforeUnmount(stopTimer)

const loginPageUrl = apiUrl('/login?next=/')

const errorTitle = computed(() => {
  const info = error.value
  if (!info) return ''
  if (info.code === 'AUTH_FAILED') return '用户名或密码不正确（AUTH_FAILED）'
  if (info.code === 'AUTH_RATE_LIMITED') return '登录尝试过于频繁（AUTH_RATE_LIMITED）'
  if (info.code === 'INVALID_PARAMETER') return '请输入登录信息'
  return `登录失败（${info.code}）`
})

const errorDescription = computed(() => {
  const info = error.value
  if (!info) return ''
  if (info.code === 'AUTH_RATE_LIMITED' && remaining.value > 0) {
    return `${info.message} · 请在 ${remaining.value} 秒后重试`
  }
  const parts = [info.message]
  if (info.hint) parts.push(`提示：${info.hint}`)
  if (info.requestId) parts.push(`request_id：${info.requestId}`)
  return parts.join(' · ')
})

async function submit(): Promise<void> {
  if (submitting.value || remaining.value > 0) return
  if (!username.value.trim() || !password.value) {
    error.value = { code: 'INVALID_PARAMETER', message: '请输入管理员用户名和密码' }
    return
  }
  submitting.value = true
  error.value = null
  try {
    await store.login(username.value.trim(), password.value)
    password.value = ''
    emit('update:open', false)
    emit('logged-in')
  } catch (err) {
    const info = toUiError(err)
    error.value = info
    if (
      isRateLimitInfo(info) &&
      typeof info.retryAfterSeconds === 'number' &&
      info.retryAfterSeconds > 0
    ) {
      limitUntil.value = Date.now() + info.retryAfterSeconds * 1000
      now.value = Date.now()
      startTimer()
    }
  } finally {
    submitting.value = false
  }
}

function close(): void {
  emit('update:open', false)
}
</script>

<template>
  <Modal
    :open="open"
    title="管理员登录"
    :width="440"
    :footer="null"
    :destroy-on-close="false"
    @cancel="close"
  >
    <div class="login-modal-body">
      <Alert
        v-if="store.authMessage"
        class="login-auth-hint"
        type="info"
        show-icon
        message="需要登录后继续"
        :description="store.authMessage"
      />
      <p class="login-lede">
        当前服务启用了单管理员认证。登录成功后会自动加载会话列表；之前失败的那一轮可点击“重新提问”重试。
      </p>
      <form class="login-form" autocomplete="off" @submit.prevent="submit">
        <label for="login-username">管理员用户名</label>
        <Input
          id="login-username"
          v-model:value="username"
          autocomplete="username"
          placeholder="请输入管理员用户名"
          :disabled="submitting"
        />
        <label for="login-password">密码</label>
        <Input
          id="login-password"
          v-model:value="password"
          type="password"
          autocomplete="current-password"
          placeholder="请输入管理员密码"
          :disabled="submitting"
          @press-enter="submit"
        />
        <Alert
          v-if="error"
          class="login-error"
          type="error"
          show-icon
          :message="errorTitle"
          :description="errorDescription"
        />
        <div class="login-actions">
          <Button
            type="primary"
            html-type="submit"
            block
            :loading="submitting"
            :disabled="remaining > 0 || submitting"
          >
            {{ remaining > 0 ? `请等待 ${remaining} 秒` : '登录' }}
          </Button>
        </div>
      </form>
      <div class="login-modal-foot">
        <a :href="loginPageUrl">改为打开后端登录页 /login</a>
        <span>登录成功后由后端以 HttpOnly + SameSite=Lax Cookie 下发会话。</span>
      </div>
    </div>
  </Modal>
</template>
