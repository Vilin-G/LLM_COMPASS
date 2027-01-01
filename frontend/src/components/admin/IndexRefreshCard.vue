<script setup lang="ts">
import { computed } from 'vue'
import type { IndexRefreshResult } from '@/api/types'
import { formatDurationMs } from '@/utils/format'
import { shortCode } from '@/utils/roles'

const props = withDefaults(
  defineProps<{
    result: IndexRefreshResult
    title?: string
  }>(),
  { title: '本次同步结果' },
)

const isFullRebuild = computed(
  () => props.result.rebuilt === true || props.result.incremental === false,
)
const noChanges = computed(
  () =>
    props.result.chunksAdded === 0 &&
    props.result.chunksUpdated === 0 &&
    props.result.chunksDeleted === 0,
)
const durationText = computed(() => formatDurationMs(props.result.durationMs))
</script>

<template>
  <section class="refresh-result-card" aria-label="增量同步结果">
    <header class="refresh-result-head">
      <div class="refresh-result-title">
        <p class="refresh-result-eyebrow">INDEX REFRESH</p>
        <h4>{{ title }}</h4>
      </div>
      <div class="refresh-result-tags">
        <span v-if="isFullRebuild" class="role-tag is-warn refresh-rebuilt">
          本次执行了全量重建
        </span>
        <span v-else class="role-tag is-ok">增量同步</span>
        <span v-if="noChanges" class="role-tag is-ok refresh-noop">
          本次无内容变化，未产生额外嵌入计算
        </span>
      </div>
    </header>

    <p v-if="isFullRebuild && result.rebuildReason" class="refresh-rebuild-reason">
      重建原因：{{ result.rebuildReason }}
    </p>

    <dl class="refresh-stats">
      <div class="refresh-stat">
        <dt>新增片段</dt>
        <dd class="refresh-added">{{ result.chunksAdded }}</dd>
      </div>
      <div class="refresh-stat">
        <dt>更新片段</dt>
        <dd class="refresh-updated">{{ result.chunksUpdated }}</dd>
      </div>
      <div class="refresh-stat">
        <dt>删除片段</dt>
        <dd class="refresh-deleted">{{ result.chunksDeleted }}</dd>
      </div>
      <div class="refresh-stat">
        <dt>未变化片段</dt>
        <dd class="refresh-unchanged">{{ result.chunksUnchanged }}</dd>
      </div>
      <div class="refresh-stat">
        <dt>当前总片段</dt>
        <dd class="refresh-total">{{ result.chunkCount ?? '—' }}</dd>
      </div>
      <div class="refresh-stat">
        <dt>耗时</dt>
        <dd class="refresh-duration">{{ durationText || '—' }}</dd>
      </div>
    </dl>

    <p v-if="result.notesFingerprint" class="refresh-fingerprint">
      索引指纹
      <code :title="result.notesFingerprint">{{ shortCode(result.notesFingerprint, 12) }}</code>
    </p>
  </section>
</template>
