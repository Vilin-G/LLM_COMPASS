<script setup lang="ts">
import { computed } from 'vue'
import type { UiMessage } from '@/types/ui'
import {
  coveragePercent,
  decisionReasonLabel,
  parseFactJudgments,
} from '@/utils/evidence'
import {
  isPartialOutcome,
  partialModeLabel,
  streamModeInfo,
} from '@/utils/outcome'

const props = defineProps<{ message: UiMessage }>()

const coverage = computed(() => coveragePercent(props.message.evidenceCoverage))

const gaps = computed(() =>
  Array.isArray(props.message.evidenceGaps)
    ? props.message.evidenceGaps.filter(
        (gap): gap is string => typeof gap === 'string' && gap.trim() !== '',
      )
    : [],
)

const isPartial = computed(() =>
  isPartialOutcome({
    outcome: props.message.outcome,
    code: props.message.code,
    partialMode: props.message.partialMode,
    partialGeneration: props.message.partialGeneration,
  }),
)

const decisionRaw = computed(() => (props.message.decisionReason ?? '').trim())
const decisionLabel = computed(() => decisionReasonLabel(decisionRaw.value))

const streamInfo = computed(() => streamModeInfo(props.message.streamMode))

const partialModeRaw = computed(() => {
  if (props.message.partialMode) return props.message.partialMode
  const mode = props.message.partialGeneration?.mode
  return typeof mode === 'string' ? mode : ''
})
const partialModeText = computed(() => partialModeLabel(partialModeRaw.value))

const facts = computed(() => parseFactJudgments(props.message.factJudgments))

const isEmpty = computed(
  () =>
    !coverage.value &&
    gaps.value.length === 0 &&
    !decisionRaw.value &&
    !streamInfo.value &&
    !partialModeText.value &&
    facts.value.length === 0,
)
</script>

<template>
  <section class="evidence-detail-panel" aria-label="证据详情">
    <header class="evidence-detail-head">
      <span class="evidence-detail-kicker">EVIDENCE TRACE</span>
      <h4>本轮证据详情</h4>
    </header>

    <p v-if="isEmpty" class="evidence-empty">本轮未留存详细证据判定字段。</p>

    <template v-else>
      <dl
        v-if="coverage || decisionRaw || streamInfo || partialModeText"
        class="evidence-grid"
      >
        <div v-if="coverage" class="evidence-row">
          <dt>证据覆盖率</dt>
          <dd class="evidence-coverage">{{ coverage }}</dd>
        </div>
        <div v-if="decisionRaw" class="evidence-row">
          <dt>门控说明</dt>
          <dd>
            <span>{{ decisionLabel }}</span>
            <code v-if="decisionLabel !== decisionRaw" class="evidence-code">
              {{ decisionRaw }}
            </code>
          </dd>
        </div>
        <div v-if="streamInfo" class="evidence-row">
          <dt>流式输出方式</dt>
          <dd>
            <span>{{ streamInfo.text }}</span>
            <span class="evidence-muted">{{ streamInfo.description }}</span>
          </dd>
        </div>
        <div v-if="partialModeText" class="evidence-row">
          <dt>部分回答生成方式</dt>
          <dd>
            <span>{{ partialModeText }}</span>
            <code v-if="partialModeRaw" class="evidence-code">{{ partialModeRaw }}</code>
          </dd>
        </div>
      </dl>

      <div v-if="gaps.length" class="evidence-gaps">
        <span class="evidence-subtitle">证据缺口</span>
        <ul class="evidence-gap-list">
          <li v-for="(gap, index) in gaps" :key="index" class="evidence-gap-item">
            {{ gap }}
          </li>
        </ul>
      </div>
      <p v-else-if="isPartial" class="evidence-generic-gap">
        本轮标记为部分回答，后端未返回具体证据缺口列表；未覆盖内容以回答中的说明为准。
      </p>

      <div v-if="facts.length" class="evidence-facts">
        <div class="evidence-facts-head">
          <span class="evidence-subtitle">逐事实判定</span>
          <span class="evidence-facts-count">{{ facts.length }} 项</span>
        </div>
        <ul class="fact-list">
          <li v-for="(fact, index) in facts" :key="index" class="fact-row">
            <span class="fact-index" aria-hidden="true">{{ index + 1 }}</span>
            <div class="fact-copy">
              <p class="fact-statement">{{ fact.statement }}</p>
              <p v-if="fact.reason" class="fact-reason">{{ fact.reason }}</p>
            </div>
            <span class="fact-verdict" :class="`is-${fact.tone}`">
              {{ fact.verdictLabel }}
              <span v-if="fact.critical" class="fact-critical">关键</span>
            </span>
          </li>
        </ul>
      </div>
    </template>
  </section>
</template>
