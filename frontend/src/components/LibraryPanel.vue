<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Button, Drawer } from 'ant-design-vue'
import {
  ArrowRightOutlined,
  FolderOpenOutlined,
  SyncOutlined,
} from '@ant-design/icons-vue'
import type { KnowledgeSource, KnowledgeSources, SourcePreview } from '@/api/types'
import { getKnowledgeSources } from '@/api/roles'
import { getSourcePreview } from '@/api/conversations'
import { useConversationsStore } from '@/stores/conversations'
import { useHashRoute } from '@/composables/useHashRoute'
import { isAuthErrorInfo, toUiError } from '@/utils/errors'
import type { UiErrorInfo } from '@/types/ui'

const store = useConversationsStore()
const { navigate } = useHashRoute()

const canSeeAdmin = computed(
  () => store.role === 'admin' || (!store.authEnforced && !store.authRequired),
)

/* ------------------------------ 来源卡片列表 ------------------------------ */
const loading = ref(false)
const error = ref<UiErrorInfo | null>(null)
const data = ref<KnowledgeSources | null>(null)
const sources = computed(() => data.value?.sources ?? [])

async function loadSources(): Promise<void> {
  if (loading.value) return
  loading.value = true
  error.value = null
  try {
    data.value = await getKnowledgeSources()
  } catch (err) {
    const info = toUiError(err)
    if (isAuthErrorInfo(info)) {
      store.markAuthLost(info.message || '需要登录后访问')
      return
    }
    error.value = info
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void loadSources()
})

/* ------------------------------ 索引片段抽屉 ------------------------------ */
const selected = ref<KnowledgeSource | null>(null)
const drawerOpen = computed({
  get: () => selected.value !== null,
  set: (value: boolean) => {
    if (!value) closeDrawer()
  },
})

const preview = ref<SourcePreview | null>(null)
const previewLoading = ref(false)
const previewUnavailable = ref(false)
const previewError = ref<UiErrorInfo | null>(null)
let previewSeq = 0

function closeDrawer(): void {
  previewSeq += 1
  selected.value = null
  preview.value = null
  previewLoading.value = false
  previewUnavailable.value = false
  previewError.value = null
}

async function loadPreview(source: string): Promise<void> {
  const seq = ++previewSeq
  preview.value = null
  previewUnavailable.value = false
  previewError.value = null
  previewLoading.value = true
  try {
    const result = await getSourcePreview(source)
    if (seq !== previewSeq) return
    preview.value = result
  } catch (err) {
    if (seq !== previewSeq) return
    const info = toUiError(err)
    if (isAuthErrorInfo(info)) {
      store.markAuthLost(info.message || '需要登录后访问')
      return
    }
    if (
      info.status === 404 ||
      info.code === 'SOURCE_NOT_FOUND' ||
      info.code === 'HTTP_404'
    ) {
      previewUnavailable.value = true
      return
    }
    previewError.value = info
  } finally {
    if (seq === previewSeq) previewLoading.value = false
  }
}

function openSource(source: KnowledgeSource): void {
  selected.value = source
  void loadPreview(source.source)
}

function retryPreview(): void {
  if (selected.value) void loadPreview(selected.value.source)
}

onBeforeUnmount(() => {
  previewSeq += 1
})
</script>

<template>
  <main class="workspace-page library-page">
    <div class="workspace-inner">
      <header class="page-head">
        <div class="page-head-copy">
          <p class="page-eyebrow">KNOWLEDGE LIBRARY · 书房书架</p>
          <h2 class="page-title">知识资料库</h2>
          <p class="page-subtitle">
            当前已索引的笔记语料 · 仅展示内存索引中的真实片段，对话内容不会被写入知识库
          </p>
        </div>
        <div class="page-head-side">
          <span class="stat-pill">
            总片段
            <strong>{{ data ? data.chunkCount : '—' }}</strong>
          </span>
          <Button
            class="library-refresh-btn"
            :loading="loading"
            @click="loadSources"
          >
            <template #icon><SyncOutlined /></template>
            刷新书架
          </Button>
        </div>
      </header>

      <div
        v-if="loading && !data"
        class="paper-state"
        role="status"
        aria-live="polite"
      >
        <span class="spinner" aria-hidden="true"></span>
        <span>正在整理书架上的索引卡片…</span>
      </div>

      <div v-else-if="error && !data" class="paper-state is-error" role="alert">
        <p class="paper-state-title">书架暂时无法打开</p>
        <p class="paper-state-desc">
          {{ error.message }}
          <span v-if="error.code" class="mono-tag">{{ error.code }}</span>
        </p>
        <Button size="small" @click="loadSources">重试</Button>
      </div>

      <template v-else-if="sources.length">
        <div v-if="error" class="inline-error-banner" role="alert">
          <span>刷新失败：{{ error.message }}</span>
          <Button size="small" @click="loadSources">重试</Button>
        </div>
        <div class="library-grid">
          <article
            v-for="item in sources"
            :key="item.source"
            class="library-card"
            role="button"
            tabindex="0"
            :aria-label="`查看 ${item.title} 的索引片段`"
            @click="openSource(item)"
            @keydown.enter.prevent="openSource(item)"
            @keydown.space.prevent="openSource(item)"
          >
            <div class="library-card-top">
              <span class="library-card-icon" aria-hidden="true">
                <FolderOpenOutlined />
              </span>
              <span class="library-file-badge" :title="item.source">{{ item.source }}</span>
            </div>
            <h3 class="library-card-title">{{ item.title }}</h3>
            <p class="library-card-meta">
              <span class="library-chunk-count">{{ item.chunk_count }} 枚片段</span>
            </p>
            <p class="library-card-preview">
              {{ item.preview || '该笔记暂无可展示的索引摘要。' }}
            </p>
            <div class="library-card-foot">
              <span class="library-card-hint">只读索引预览</span>
              <button
                type="button"
                class="library-open-btn"
                @click.stop="openSource(item)"
              >
                查看索引片段
                <ArrowRightOutlined />
              </button>
            </div>
          </article>
        </div>
      </template>

      <section v-else class="paper-state library-empty">
        <div class="library-empty-art" aria-hidden="true">
          <svg viewBox="0 0 64 64" width="54" height="54" fill="none">
            <rect x="6" y="8" width="52" height="48" rx="14" fill="#F1EADF" />
            <path
              d="M17 20c6-1.7 11.3-.5 15 3 3.7-3.5 9-4.7 15-3v25c-6-1.7-11.3-.5-15 3-3.7-3.5-9-4.7-15-3V20Z"
              fill="#FFFDF9"
              stroke="#0F766E"
              stroke-width="1.5"
              stroke-linejoin="round"
            />
            <path d="M32 23v25" stroke="#0F766E" stroke-width="1.5" stroke-linecap="round" />
          </svg>
        </div>
        <h3 class="paper-state-title">知识库暂无已索引笔记</h3>
        <p v-if="canSeeAdmin" class="paper-state-desc">
          磁盘上的 notes/*.md 尚未建立索引，或 notes 目录为空。可前往运行与治理写入新笔记并同步索引。
        </p>
        <p v-else class="paper-state-desc">
          当前知识库还没有可翻阅的笔记。请联系管理员补充资料后再来查看。
        </p>
        <Button
          v-if="canSeeAdmin"
          type="primary"
          class="library-empty-cta"
          @click="navigate('admin')"
        >
          前往运行与治理添加笔记
        </Button>
      </section>
    </div>

    <Drawer
      v-model:open="drawerOpen"
      placement="right"
      width="min(480px, 100vw)"
      class="source-drawer library-drawer"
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
            <span class="drawer-title-main">索引片段预览</span>
            <span class="drawer-title-sub">Index Reader</span>
          </span>
        </div>
      </template>

      <div v-if="selected" class="source-page">
        <div class="source-file-card">
          <div class="source-file-top">
            <span class="source-file-badge">§</span>
            <span class="source-file-kind">已索引笔记 · 只读预览</span>
          </div>
          <h3 class="source-file-name">{{ selected.source }}</h3>
          <p class="library-drawer-sub">
            {{ selected.title }} · 共 {{ selected.chunk_count }} 个索引片段
          </p>
        </div>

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
              此处仅展示索引内前 {{ preview.returned_chunks }} 段样本（只读预览保护），非全文导出。
            </p>
            <p class="library-drawer-count">
              共 {{ preview.total_chunks }} 个索引片段 · 本次展示 {{ preview.returned_chunks }} 段
            </p>
            <ol v-if="preview.chunks.length" class="source-chunks">
              <li
                v-for="chunk in preview.chunks"
                :key="chunk.index"
                class="source-chunk"
              >
                <div class="source-chunk-head">
                  <span class="source-chunk-label">索引片段 {{ chunk.index }}</span>
                  <span v-if="chunk.truncated" class="chunk-truncated">
                    片段预览已截断（上限 {{ preview.max_chars }} 字）
                  </span>
                </div>
                <p class="source-chunk-text">
                  {{ chunk.text }}<span v-if="chunk.truncated" aria-hidden="true">…</span>
                </p>
              </li>
            </ol>
            <p v-else class="source-empty">该来源当前没有可展示的索引片段。</p>
          </template>

          <div v-else-if="previewUnavailable" class="source-empty" role="status">
            <p>该来源不在当前内存索引中（可能已被删除或尚未同步）。请刷新书架后重试。</p>
            <Button size="small" @click="retryPreview">重试</Button>
          </div>

          <div v-else-if="previewError" class="source-empty is-error" role="alert">
            <p>索引片段加载失败：{{ previewError.message }}</p>
            <Button size="small" @click="retryPreview">重试</Button>
          </div>
        </section>

        <p class="source-foot">
          知识资料库 · 仅展示内存索引中的真实片段，只读预览不会修改笔记文件。
        </p>
      </div>
    </Drawer>
  </main>
</template>
