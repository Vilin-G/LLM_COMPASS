<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Button, Drawer } from 'ant-design-vue'
import { CheckOutlined, CopyOutlined } from '@ant-design/icons-vue'
import type { Citation, SourcePreview } from '@/api/types'
import { getSourcePreview } from '@/api/conversations'
import { useConversationsStore } from '@/stores/conversations'
import { isAuthErrorInfo, toUiError } from '@/utils/errors'
import {
  citationExtraEntries,
  citationFileName,
  citationScore,
  citationSnippet,
  formatCitationScore,
} from '@/utils/format'
import type { UiErrorInfo } from '@/types/ui'

const props = defineProps<{
  citation: Citation | null
  index: number
}>()
const emit = defineEmits<{ (e: 'close'): void }>()

const store = useConversationsStore()

const open = computed({
  get: () => props.citation !== null,
  set: (value: boolean) => {
    if (!value) emit('close')
  },
})

const fileName = computed(() =>
  props.citation ? citationFileName(props.citation) : '',
)
const snippet = computed(() =>
  props.citation ? citationSnippet(props.citation) : '',
)
const scoreText = computed(() =>
  props.citation ? formatCitationScore(props.citation) : '',
)
const hasScore = computed(() =>
  props.citation ? citationScore(props.citation) !== null : false,
)
const extras = computed(() =>
  props.citation ? citationExtraEntries(props.citation) : [],
)

/* ------------------------------ 复制来源名 ------------------------------ */
const copied = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | null = null

async function copySource(): Promise<void> {
  if (!fileName.value) return
  try {
    await navigator.clipboard.writeText(fileName.value)
    copied.value = true
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copied.value = false
    }, 1800)
  } catch {
    copied.value = false
  }
}

/* ------------------------------ 真实索引片段预览 ------------------------------ */
const preview = ref<SourcePreview | null>(null)
const previewLoading = ref(false)
const previewUnavailable = ref(false)
const previewError = ref<UiErrorInfo | null>(null)
let previewSeq = 0

async function loadPreview(source: string): Promise<void> {
  const seq = ++previewSeq
  preview.value = null
  previewUnavailable.value = false
  previewError.value = null
  previewLoading.value = true
  try {
    const data = await getSourcePreview(source)
    if (seq !== previewSeq) return
    preview.value = data
  } catch (err) {
    if (seq !== previewSeq) return
    const info = toUiError(err)
    if (isAuthErrorInfo(info)) {
      // 会话中途过期：与主界面 401 兜底一致，切回全屏登录视图。
      store.markAuthLost(info.message || '需要登录后访问')
      return
    }
    if (
      info.status === 404 ||
      info.code === 'SOURCE_NOT_FOUND' ||
      info.code === 'HTTP_404'
    ) {
      // 旧后端没有该只读接口，或该来源不在内存索引中：只展示真实来源名，绝不编造片段。
      previewUnavailable.value = true
      return
    }
    previewError.value = info
  } finally {
    if (seq === previewSeq) previewLoading.value = false
  }
}

watch(
  () => [props.citation, props.index] as const,
  ([citation]) => {
    previewSeq += 1
    preview.value = null
    previewUnavailable.value = false
    previewError.value = null
    previewLoading.value = false
    if (!citation) return
    const source = citationFileName(citation)
    if (!source || source === '未命名来源') return
    void loadPreview(source)
  },
  { immediate: true },
)

function retryPreview(): void {
  if (fileName.value) void loadPreview(fileName.value)
}

onBeforeUnmount(() => {
  previewSeq += 1
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<template>
  <Drawer
    v-model:open="open"
    placement="right"
    width="min(460px, 100vw)"
    class="source-drawer"
    :destroy-on-close="false"
  >
    <template #title>
      <div class="drawer-title">
        <span class="drawer-title-mark" aria-hidden="true">
          <svg viewBox="0 0 28 28" width="24" height="24" fill="none">
            <rect width="28" height="28" rx="9" fill="#E7F2F0" />
            <path
              d="M7 9.4c2.6-.8 4.8-.2 7 1.2 2.2-1.4 4.4-2 7-1.2v9.4c-2.6-.8-4.8-.2-7 1.2-2.2-1.4-4.4-2-7-1.2V9.4Z"
              stroke="#0F766E"
              stroke-width="1.35"
              stroke-linejoin="round"
            />
            <path d="M14 10.5v9.4" stroke="#0F766E" stroke-width="1.35" stroke-linecap="round" />
          </svg>
        </span>
        <span class="drawer-title-copy">
          <span class="drawer-title-main">出处阅读</span>
          <span class="drawer-title-sub">Source Reader</span>
        </span>
      </div>
    </template>

    <div v-if="citation" class="source-page">
      <div class="source-file-card">
        <div class="source-file-top">
          <span class="source-file-badge">[{{ index + 1 }}]</span>
          <span class="source-file-kind">引用来源文件</span>
          <button
            type="button"
            class="source-copy-btn"
            :class="{ 'is-done': copied }"
            :aria-label="copied ? '已复制来源名' : '复制来源名'"
            @click="copySource"
          >
            <CheckOutlined v-if="copied" />
            <CopyOutlined v-else />
            <span>{{ copied ? '已复制来源名' : '复制来源名' }}</span>
          </button>
        </div>
        <h3 class="source-file-name">{{ fileName }}</h3>
        <div v-if="hasScore || extras.length" class="source-extras">
          <span v-if="hasScore" class="source-score">score {{ scoreText }}</span>
          <dl v-if="extras.length" class="source-extra-list">
            <template v-for="entry in extras" :key="entry.key">
              <dt>{{ entry.key }}</dt>
              <dd>{{ entry.value }}</dd>
            </template>
          </dl>
        </div>
      </div>

      <section v-if="snippet" class="source-section">
        <h4>引用附带摘要</h4>
        <p class="source-snippet">{{ snippet }}</p>
      </section>

      <section class="source-section">
        <div class="source-section-head">
          <h4>索引片段</h4>
          <span class="source-section-tag">来自内存已索引 chunks</span>
        </div>

        <div v-if="previewLoading" class="source-loading" role="status" aria-live="polite">
          <span class="spinner spinner-sm" aria-hidden="true"></span>
          正在读取索引片段…
        </div>

        <template v-else-if="preview">
          <p class="source-note">
            以下为建立索引时切分并驻留内存的真实笔记片段，仅用于核对出处，并非完整原文。
          </p>
          <ol class="source-chunks">
            <li
              v-for="chunk in preview.chunks"
              :key="chunk.index"
              class="source-chunk"
            >
              <div class="source-chunk-head">
                <span class="source-chunk-label">索引片段 {{ chunk.index }}</span>
                <span v-if="chunk.truncated" class="chunk-truncated">
                  已截断至 {{ preview.max_chars }} 字
                </span>
              </div>
              <p class="source-chunk-text">
                {{ chunk.text }}<span v-if="chunk.truncated" aria-hidden="true">…</span>
              </p>
            </li>
          </ol>
          <p class="source-count">
            共 {{ preview.total_chunks }} 个索引片段，展示前 {{ preview.returned_chunks }} 段 ·
            每段最多 {{ preview.max_chars }} 字
          </p>
        </template>

        <div v-else-if="previewUnavailable" class="source-empty" role="status">
          <svg viewBox="0 0 32 32" width="28" height="28" fill="none" aria-hidden="true">
            <path
              d="M6 9c3.4-1 6.2-.3 10 1.5 3.8-1.8 6.6-2.5 10-1.5v13.2c-3.4-1-6.2-.3-10 1.5-3.8-1.8-6.6-2.5-10-1.5V9Z"
              stroke="#8A9BB0"
              stroke-width="1.5"
              stroke-linejoin="round"
            />
            <path d="M16 10.5v13.2" stroke="#8A9BB0" stroke-width="1.5" stroke-linecap="round" />
          </svg>
          <p>
            当前后端未提供该来源的索引片段预览，仅展示真实来源文件名。可在
            <code>notes/</code> 目录中打开对应 Markdown 文件核对原文。
          </p>
        </div>

        <div v-else-if="previewError" class="source-empty is-error" role="alert">
          <p>索引片段加载失败：{{ previewError.message }}</p>
          <Button size="small" @click="retryPreview">重试</Button>
        </div>
      </section>

      <p class="source-foot">
        出处阅读 · 引用来自本地学习笔记；索引片段可能因切分而不完整，完整原文请查看
        <code>notes/</code> 目录中的对应文件。
      </p>
    </div>
  </Drawer>
</template>
