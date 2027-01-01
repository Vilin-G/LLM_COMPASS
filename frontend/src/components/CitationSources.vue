<script setup lang="ts">
import { computed } from 'vue'
import type { Citation } from '@/api/types'
import { citationFileName } from '@/utils/format'

const props = defineProps<{ citations: Citation[] }>()
const emit = defineEmits<{
  (e: 'select', payload: { citation: Citation; index: number }): void
}>()

const items = computed(() =>
  props.citations.map((citation, index) => ({
    index,
    file: citationFileName(citation),
  })),
)

function open(index: number): void {
  const citation = props.citations[index]
  if (citation) emit('select', { citation, index })
}
</script>

<template>
  <div class="citation-tray" aria-label="引用来源">
    <span class="citation-tray-label">
      <svg viewBox="0 0 16 16" width="13" height="13" fill="none" aria-hidden="true">
        <path
          d="M4.5 2.8h7v10.4l-3.5-2.1-3.5 2.1V2.8Z"
          stroke="currentColor"
          stroke-width="1.35"
          stroke-linejoin="round"
        />
      </svg>
      引用来源
    </span>
    <div class="citation-bookmarks">
      <button
        v-for="item in items"
        :key="item.index"
        type="button"
        class="citation-bookmark"
        :aria-label="`查看出处 [${item.index + 1}] ${item.file}`"
        @click="open(item.index)"
      >
        <span class="bookmark-index">[{{ item.index + 1 }}]</span>
        <span class="bookmark-name">{{ item.file }}</span>
        <svg class="bookmark-arrow" viewBox="0 0 16 16" width="12" height="12" fill="none" aria-hidden="true">
          <path
            d="m6.2 3.6 4.4 4.4-4.4 4.4"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </button>
    </div>
  </div>
</template>
