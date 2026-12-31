<script setup lang="ts">
import { computed } from 'vue'
import { Drawer, Tag } from 'ant-design-vue'
import type { Citation } from '@/api/types'
import {
  citationExtraEntries,
  citationFileName,
  citationScore,
  citationSnippet,
  formatCitationScore,
} from '@/utils/format'

const props = defineProps<{
  citation: Citation | null
  index: number
}>()
const emit = defineEmits<{ (e: 'close'): void }>()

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
</script>

<template>
  <Drawer v-model:open="open" title="引用来源详情" :width="440" placement="right">
    <template v-if="citation">
      <div class="citation-drawer-head">
        <span class="citation-drawer-index">#{{ index + 1 }}</span>
        <h3>{{ fileName }}</h3>
        <Tag v-if="hasScore" color="blue">score {{ scoreText }}</Tag>
      </div>
      <section class="drawer-section">
        <h4>片段摘要</h4>
        <p v-if="snippet" class="citation-full-snippet">{{ snippet }}</p>
        <p v-else class="muted">该引用未提供片段摘要。</p>
      </section>
      <section v-if="extras.length" class="drawer-section">
        <h4>其他字段</h4>
        <dl class="citation-extras">
          <template v-for="entry in extras" :key="entry.key">
            <dt>{{ entry.key }}</dt>
            <dd>{{ entry.value }}</dd>
          </template>
        </dl>
      </section>
      <p class="drawer-foot">
        引用来自本地笔记文件，无法直接跳转外部链接；可在 <code>notes/</code> 目录中打开对应 Markdown 文件核对原文。
      </p>
    </template>
  </Drawer>
</template>
