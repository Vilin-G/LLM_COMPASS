<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Button, Input, Modal, Switch } from 'ant-design-vue'
import {
  ReloadOutlined,
  SyncOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import type { AdminNoteResult, AdminOverview, IndexRefreshResult } from '@/api/types'
import {
  createAdminNote,
  getAdminOverview,
  refreshAdminIndex,
} from '@/api/roles'
import { useConversationsStore } from '@/stores/conversations'
import { isAuthErrorInfo, toUiError } from '@/utils/errors'
import { shortCode } from '@/utils/roles'
import type { UiErrorInfo } from '@/types/ui'
import IndexRefreshCard from './IndexRefreshCard.vue'

const store = useConversationsStore()

/* ------------------------------ 概览 / 状态横幅 ------------------------------ */
const overview = ref<AdminOverview | null>(null)
const overviewLoading = ref(false)
const overviewError = ref<UiErrorInfo | null>(null)

function mapAdminError(err: unknown): UiErrorInfo | null {
  const info = toUiError(err)
  if (isAuthErrorInfo(info)) {
    store.markAuthLost(info.message || '需要登录后访问')
    return null
  }
  if (info.status === 403 || info.code === 'FORBIDDEN') {
    return { ...info, message: info.message || '当前身份无权访问运行与治理' }
  }
  return info
}

async function loadOverview(silent = false): Promise<void> {
  if (!silent) overviewLoading.value = true
  overviewError.value = null
  try {
    overview.value = await getAdminOverview()
  } catch (err) {
    const info = mapAdminError(err)
    if (info) overviewError.value = info
  } finally {
    if (!silent) overviewLoading.value = false
  }
}

onMounted(() => {
  void loadOverview()
})

const chunkCount = computed(() => overview.value?.health.indexChunkCount ?? null)
const indexFingerprint = computed(
  () =>
    overview.value?.health.indexNotesFingerprint ||
    overview.value?.diskNotesFingerprint ||
    '',
)
const diskFingerprint = computed(() => overview.value?.diskNotesFingerprint ?? '')
const config = computed<Record<string, unknown>>(
  () => overview.value?.health.config ?? {},
)

function configText(keys: string[]): string {
  for (const key of keys) {
    const value = config.value[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
    if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  }
  return ''
}

const chatModel = computed(() =>
  configText(['chat_model', 'chatModel', 'llm_model', 'model']),
)
const embeddingBackend = computed(() =>
  configText(['embedding_backend', 'embeddingBackend']),
)
const embeddingModel = computed(() =>
  configText(['embedding_model', 'embeddingModel']),
)
const modelSummary = computed(() => {
  const parts: string[] = []
  if (chatModel.value) parts.push(`对话模型：${chatModel.value}`)
  if (embeddingBackend.value || embeddingModel.value) {
    const embedding = [embeddingBackend.value, embeddingModel.value]
      .filter(Boolean)
      .join(' / ')
    parts.push(`嵌入：${embedding}`)
  }
  return parts.length ? parts.join(' · ') : '—'
})

/* ------------------------------ 增量同步 ------------------------------ */
const refreshing = ref(false)
const refreshResult = ref<IndexRefreshResult | null>(null)
const refreshError = ref<UiErrorInfo | null>(null)

async function runIndexRefresh(): Promise<void> {
  if (refreshing.value) return
  refreshing.value = true
  refreshError.value = null
  try {
    refreshResult.value = await refreshAdminIndex()
    await loadOverview(true)
    void store.refreshHealth()
  } catch (err) {
    const info = mapAdminError(err)
    if (info) refreshError.value = info
  } finally {
    refreshing.value = false
  }
}

/* ------------------------------ 写入笔记表单 ------------------------------ */
const filename = ref('')
const content = ref('')
const syncNow = ref(true)
const submitting = ref(false)
const fieldTouched = ref({ filename: false, content: false })
const formError = ref<UiErrorInfo | null>(null)
const formNotice = ref('')
const fileNotice = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
const noteResult = ref<AdminNoteResult | null>(null)

function validateFilename(raw: string): string {
  if (!raw) return '请输入 Markdown 文件名'
  if (!/\.md$/i.test(raw)) return '仅支持 .md 文件名（大小写不敏感）'
  if (raw.includes('/') || raw.includes('\\') || raw.includes('..')) {
    return '文件名不能包含路径分隔符（/、\\）或 ..'
  }
  if (raw.startsWith('.')) return '文件名不能以 . 开头'
  if (raw !== raw.trim()) return '文件名首尾不能包含空白字符'
  if (/[\u0000-\u001f]/.test(raw)) return '文件名不能包含控制字符'
  if (raw.length < 3 || raw.length > 83) {
    return '文件名长度需在 3~83 个字符之间（.md 前的主体 1~80 字）'
  }
  const stem = raw.slice(0, -3)
  if (!stem || stem.length > 80) {
    return '文件名长度需在 3~83 个字符之间（.md 前的主体 1~80 字）'
  }
  if (stem.startsWith('.') || stem.endsWith('.')) {
    return '文件名主体不能以 . 开头或结尾'
  }
  return ''
}

const filenameError = computed(() => validateFilename(filename.value))
const filenameErrorMessage = computed(() => {
  if (!filename.value) {
    return fieldTouched.value.filename ? '请输入 Markdown 文件名' : ''
  }
  return filenameError.value
})
const filenameInvalid = computed(() => !filename.value || filenameError.value !== '')

const contentChars = computed(() => content.value.length)
const contentBytes = computed(() => new TextEncoder().encode(content.value).length)
const contentError = computed(() => {
  if (!content.value) {
    return fieldTouched.value.content ? '请输入笔记正文' : ''
  }
  if (!content.value.trim()) return '正文不能为空或仅包含空白字符'
  if (contentChars.value > 8000) {
    return `正文共 ${contentChars.value} 字，超过 8000 字上限，请精简后再提交`
  }
  if (contentBytes.value > 28000) {
    return `正文 UTF-8 字节数 ${contentBytes.value} 超过 28000 字节上限，请精简后再提交`
  }
  return ''
})
const contentInvalid = computed(
  () =>
    !content.value ||
    content.value.trim() === '' ||
    contentChars.value > 8000 ||
    contentBytes.value > 28000,
)
const canSubmit = computed(
  () => !submitting.value && !filenameInvalid.value && !contentInvalid.value,
)

function pickFile(): void {
  fileInput.value?.click()
}

async function handleFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0]
  fileNotice.value = ''
  if (!file) return
  try {
    const text = await file.text()
    filename.value = file.name
    content.value = text
    fieldTouched.value = { filename: true, content: true }
    formError.value = null
    formNotice.value = ''
    if (text.length > 8000) {
      fileNotice.value = `本地文件《${file.name}》共 ${text.length} 字，超过正文 8000 字上限，请精简后再提交（未自动截断）。`
    } else if (new TextEncoder().encode(text).length > 28000) {
      fileNotice.value = `本地文件《${file.name}》UTF-8 字节数超过 28000 字节上限，请精简后再提交（未自动截断）。`
    } else {
      fileNotice.value = `已从本地读取《${file.name}》（${text.length} 字），仅在本机浏览器处理，不会上传第三方。`
    }
  } catch {
    fileNotice.value = '读取本地文件失败，请确认文件为 UTF-8 文本后重试。'
  } finally {
    if (input) input.value = ''
  }
}

function confirmOverwrite(): Promise<boolean> {
  return new Promise((resolve) => {
    Modal.confirm({
      title: '同名笔记已存在',
      content: '同名笔记已存在，是否覆盖原内容？',
      okText: '覆盖原内容',
      cancelText: '取消',
      onOk: () => {
        resolve(true)
      },
      onCancel: () => {
        resolve(false)
      },
    })
  })
}

function isNoteExistsError(err: unknown): boolean {
  const info = toUiError(err)
  return info.status === 409 || info.code === 'NOTE_EXISTS'
}

function handleSubmitError(err: unknown): void {
  const info = toUiError(err)
  if (isAuthErrorInfo(info)) {
    store.markAuthLost(info.message || '需要登录后访问')
    return
  }
  if (info.status === 403 || info.code === 'FORBIDDEN') {
    formError.value = { ...info, message: info.message || '当前身份无权写入笔记' }
    return
  }
  formError.value = info
}

async function requestNote(overwrite: boolean): Promise<boolean> {
  submitting.value = true
  formError.value = null
  try {
    const result = await createAdminNote({
      filename: filename.value,
      content: content.value,
      overwrite,
      sync_now: syncNow.value,
    })
    noteResult.value = result
    await loadOverview(true)
    void store.refreshHealth()
    filename.value = ''
    content.value = ''
    fieldTouched.value = { filename: false, content: false }
    fileNotice.value = ''
    return true
  } finally {
    submitting.value = false
  }
}

async function handleSubmit(): Promise<void> {
  if (submitting.value) return
  fieldTouched.value = { filename: true, content: true }
  if (!canSubmit.value) return
  formError.value = null
  formNotice.value = ''
  try {
    await requestNote(false)
  } catch (err) {
    if (isNoteExistsError(err)) {
      const confirmed = await confirmOverwrite()
      if (!confirmed) {
        formNotice.value = '已取消覆盖，原笔记未被修改。'
        return
      }
      try {
        await requestNote(true)
      } catch (secondErr) {
        handleSubmitError(secondErr)
      }
      return
    }
    handleSubmitError(err)
  }
}

const noteActionText = computed(() => {
  const result = noteResult.value
  if (!result) return ''
  if (result.action === 'overwritten') return `已覆盖《${result.filename}》`
  if (result.action === 'created') return `已新建《${result.filename}》`
  return `已写入《${result.filename}》`
})
</script>

<template>
  <section class="admin-tab-panel knowledge-panel" aria-label="知识库与索引">
    <div class="admin-panel-head">
      <div>
        <p class="section-eyebrow">KNOWLEDGE INDEX</p>
        <h3 class="admin-panel-title">知识库与索引</h3>
        <p class="admin-panel-desc">
          查看内存索引与磁盘笔记是否一致，执行真实增量同步，或写入新的 Markdown 笔记。
        </p>
      </div>
      <Button
        class="admin-refresh-btn"
        :loading="overviewLoading"
        @click="loadOverview()"
      >
        <template #icon><ReloadOutlined /></template>
        刷新状态
      </Button>
    </div>

    <div v-if="overviewError && !overview" class="paper-state is-error" role="alert">
      <p class="paper-state-title">索引状态加载失败</p>
      <p class="paper-state-desc">
        {{ overviewError.message }}
        <span v-if="overviewError.code" class="mono-tag">{{ overviewError.code }}</span>
      </p>
      <Button size="small" @click="loadOverview()">重试</Button>
    </div>

    <template v-else>
      <!-- 索引状态横幅 -->
      <section class="paper-card overview-card" aria-label="索引状态">
        <div
          v-if="overview"
          class="index-banner"
          :class="overview.indexDirty ? 'is-dirty' : 'is-fresh'"
          role="status"
        >
          <span class="index-banner-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none">
              <path
                d="M12 3.5 20 7v5.6c0 4.5-3.2 7.9-8 9.4-4.8-1.5-8-4.9-8-9.4V7l8-3.5Z"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linejoin="round"
              />
              <path
                v-if="!overview.indexDirty"
                d="m8.6 12 2.3 2.3 4.5-4.8"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
              <path
                v-else
                d="M12 8v4.4M12 15.6v.5"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
              />
            </svg>
          </span>
          <div class="index-banner-copy">
            <strong>{{ overview.indexDirty ? '索引与磁盘笔记暂不一致' : '索引与磁盘笔记一致' }}</strong>
            <p v-if="overview.indexDirty">
              磁盘上的笔记文件与当前内存索引不一致（可能有外部修改尚未同步）
            </p>
            <p v-else>当前内存索引与磁盘上的 notes/*.md 指纹一致，可随时增量同步确认。</p>
          </div>
          <Button
            v-if="overview.indexDirty"
            type="primary"
            class="index-banner-sync-btn"
            :loading="refreshing"
            @click="runIndexRefresh"
          >
            立即增量同步
          </Button>
        </div>

        <div v-if="overviewError && overview" class="inline-error-banner" role="alert">
          <span>刷新状态失败：{{ overviewError.message }}</span>
          <Button size="small" @click="loadOverview()">重试</Button>
        </div>

        <div v-if="overviewLoading && !overview" class="paper-state" role="status">
          <span class="spinner spinner-sm" aria-hidden="true"></span>
          <span>正在读取索引状态…</span>
        </div>
        <dl v-else class="overview-facts">
          <div class="overview-fact">
            <dt>当前索引片段数</dt>
            <dd class="overview-chunk-count">{{ chunkCount ?? '—' }}</dd>
          </div>
          <div class="overview-fact">
            <dt>索引笔记指纹</dt>
            <dd>
              <code :title="indexFingerprint">{{ shortCode(indexFingerprint, 12) }}</code>
            </dd>
          </div>
          <div class="overview-fact is-wide">
            <dt>模型</dt>
            <dd>{{ modelSummary }}</dd>
          </div>
          <div v-if="diskFingerprint && overview?.indexDirty" class="overview-fact">
            <dt>磁盘笔记指纹</dt>
            <dd>
              <code :title="diskFingerprint">{{ shortCode(diskFingerprint, 12) }}</code>
            </dd>
          </div>
        </dl>
      </section>

      <!-- 增量同步卡片 -->
      <section class="paper-card sync-card" aria-label="增量同步">
        <div class="sync-card-head">
          <div class="sync-card-copy">
            <p class="section-eyebrow">INCREMENTAL SYNC</p>
            <h4>增量同步索引</h4>
            <p>
              点击后执行 POST /admin/index/refresh，按磁盘笔记变化做最小必要更新，并展示后端真实返回的变更数字。
            </p>
          </div>
          <Button
            type="primary"
            class="sync-now-btn"
            :loading="refreshing"
            @click="runIndexRefresh"
          >
            <template #icon><SyncOutlined /></template>
            {{ refreshing ? '正在同步…' : '增量同步' }}
          </Button>
        </div>
        <div v-if="refreshError" class="inline-error-banner is-error" role="alert">
          <span>
            同步失败：{{ refreshError.message }}
            <span v-if="refreshError.code" class="mono-tag">{{ refreshError.code }}</span>
          </span>
        </div>
        <IndexRefreshCard
          v-if="refreshResult"
          :result="refreshResult"
          title="本次增量同步结果"
        />
      </section>

      <!-- 添加 / 更新笔记 -->
      <section class="paper-card note-form-card" aria-label="添加或更新笔记">
        <header class="section-head">
          <div>
            <p class="section-eyebrow">NOTE WORKBENCH</p>
            <h4>添加 / 更新笔记</h4>
            <p class="section-desc">
              仅写入 notes/ 目录下的 Markdown 文件；同名笔记默认不覆盖，需二次确认。
            </p>
          </div>
        </header>

        <form class="admin-note-form" novalidate @submit.prevent="handleSubmit">
          <div class="form-field">
            <label for="note-filename">文件名</label>
            <Input
              id="note-filename"
              v-model:value="filename"
              class="admin-input"
              placeholder="例如：部署备忘.md"
              :disabled="submitting"
              @blur="fieldTouched.filename = true"
            />
            <p class="field-hint">
              仅支持 .md 文件名，不能包含路径分隔符；正文上限 8000 字。
            </p>
            <p
              v-if="filenameErrorMessage"
              class="field-error"
              role="alert"
            >
              {{ filenameErrorMessage }}
            </p>
          </div>

          <div class="form-field">
            <div class="form-label-row">
              <label for="note-content">正文（Markdown）</label>
              <span
                class="field-counter"
                :class="{ 'is-over': contentChars > 8000 || contentBytes > 28000 }"
              >
                {{ contentChars }} / 8000 字 · {{ contentBytes }} / 28000 字节
              </span>
            </div>
            <textarea
              id="note-content"
              v-model="content"
              class="admin-textarea"
              rows="10"
              placeholder="粘贴或输入 Markdown 正文…"
              :disabled="submitting"
              @blur="fieldTouched.content = true"
            ></textarea>
            <p v-if="contentError" class="field-error" role="alert">{{ contentError }}</p>
            <div class="file-pick-row">
              <input
                ref="fileInput"
                type="file"
                accept=".md,text/markdown"
                class="note-file-input"
                aria-hidden="true"
                tabindex="-1"
                @change="handleFileChange"
              />
              <Button
                size="small"
                class="pick-file-btn"
                :disabled="submitting"
                @click="pickFile"
              >
                <template #icon><UploadOutlined /></template>
                选择本地 .md 文件
              </Button>
              <span class="field-hint">
                仅在本机浏览器读取（File.text()），不会上传到第三方。
              </span>
            </div>
            <p v-if="fileNotice" class="file-notice" role="status">{{ fileNotice }}</p>
          </div>

          <div class="sync-now-row">
            <Switch
              id="note-sync-now"
              v-model:checked="syncNow"
              :disabled="submitting"
            />
            <div class="sync-now-copy">
              <label for="note-sync-now">写入后立即增量同步到索引</label>
              <p>关闭则只写入磁盘，稍后手动增量同步。</p>
            </div>
          </div>

          <div v-if="formError" class="inline-error-banner is-error" role="alert">
            <span>
              写入失败：{{ formError.message }}
              <span v-if="formError.code" class="mono-tag">{{ formError.code }}</span>
            </span>
          </div>
          <p v-if="formNotice" class="form-notice" role="status">{{ formNotice }}</p>

          <div class="form-actions">
            <Button
              type="primary"
              html-type="submit"
              class="note-submit-btn"
              :loading="submitting"
              :disabled="!canSubmit"
            >
              {{ submitting ? '正在写入…' : '写入笔记' }}
            </Button>
          </div>
        </form>

        <div v-if="noteResult" class="note-result">
          <div class="note-result-banner" role="status">
            <strong>{{ noteActionText }}</strong>
            <span v-if="noteResult.bytes !== null">· {{ noteResult.bytes }} 字节</span>
            <span v-if="!noteResult.syncNow">
              · 已写入磁盘，尚未同步到内存索引，可稍后手动增量同步。
            </span>
          </div>
          <IndexRefreshCard
            v-if="noteResult.refresh"
            :result="noteResult.refresh"
            title="写入后同步结果"
          />
          <p v-if="!noteResult.syncNow" class="field-hint">
            已写入磁盘；点击上方“增量同步”可把本次变更同步到内存索引。
          </p>
        </div>
      </section>
    </template>
  </section>
</template>
