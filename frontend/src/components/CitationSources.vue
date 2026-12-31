<script setup lang="ts">
import { computed, h } from 'vue'
import { Sources } from 'ant-design-x-vue'
import type { SourcesItem } from 'ant-design-x-vue'
import type { Citation } from '@/api/types'
import { citationFileName, citationSnippet } from '@/utils/format'

const props = defineProps<{ citations: Citation[] }>()
const emit = defineEmits<{
  (e: 'select', payload: { citation: Citation; index: number }): void
}>()

/**
 * 本地笔记引用没有可跳转 URL：items 里不传 url（Sources 会渲染无 href 的 <a>，
 * 不会触发 Vue 属性警告），点击通过 onClick 打开右侧详情抽屉。
 */
const items = computed<SourcesItem[]>(() =>
  props.citations.map((citation, index) => {
    const file = citationFileName(citation)
    const snippet = citationSnippet(citation)
    return {
      key: index,
      title: h('span', { class: 'citation-item' }, [
        h('span', { class: 'citation-file' }, file),
        snippet
          ? h('span', { class: 'citation-snippet' }, snippet)
          : null,
      ]),
    }
  }),
)

function handleClick(item: SourcesItem): void {
  const index = typeof item.key === 'number' ? item.key : Number(item.key)
  if (!Number.isInteger(index) || index < 0) return
  const citation = props.citations[index]
  if (citation) emit('select', { citation, index })
}
</script>

<template>
  <div class="sources-wrap">
    <Sources
      :items="items"
      :title="`引用来源（${citations.length}）`"
      :default-expanded="true"
      :on-click="handleClick"
    />
  </div>
</template>
