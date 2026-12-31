/** SSE stage 事件 → ThoughtChain 步骤数据（只反映后端真实阶段，不伪造思考过程）。 */

import type { SseStageEvent } from '@/api/sse'
import type { StageItemStatus, StageProgressItem } from '@/types/ui'

interface StageCopy {
  label: string
  description: string
}

const STAGE_META: Record<string, StageCopy> = {
  router: { label: '路由判断', description: '判断问题类型：闲聊直接回答，学习类问题进入检索' },
  rewrite: { label: '改写问题', description: '结合多轮上下文改写为独立问题' },
  retrieve: { label: '检索笔记', description: '从笔记索引检索相关片段' },
  grade: { label: '评估证据', description: '判断检索片段是否足以回答问题' },
  generation: { label: '生成回答', description: '基于有据事实生成回答并附引用' },
  answer: { label: '生成回答', description: '基于有据事实生成回答并附引用' },
  direct_answer: { label: '直接回答', description: '闲聊问题直接回答，不检索笔记' },
}

export function stageLabel(stage: string): string {
  if (!stage) return '处理中'
  return STAGE_META[stage]?.label ?? stage
}

export function stageDescription(stage: string): string {
  return STAGE_META[stage]?.description ?? ''
}

export function applyStageEvent(
  stages: StageProgressItem[],
  event: Pick<SseStageEvent, 'stage' | 'status' | 'durationMs' | 'elapsedMs'>,
): StageProgressItem[] {
  const next = stages.map((item) => ({ ...item }))
  const stage = event.stage || 'unknown'
  const label = stageLabel(stage)
  const findStarted = () =>
    [...next].reverse().find((item) => item.stage === stage && item.status === 'started')

  if (event.status === 'finished') {
    const current = findStarted()
    if (current) {
      current.status = 'finished'
      current.durationMs = event.durationMs ?? current.durationMs ?? null
    } else {
      next.push({
        stage,
        label,
        status: 'finished',
        durationMs: event.durationMs ?? null,
        elapsedMs: event.elapsedMs ?? null,
      })
    }
    return next
  }

  if (event.status === 'error') {
    const current = findStarted()
    if (current) {
      current.status = 'error'
    } else {
      next.push({ stage, label, status: 'error', elapsedMs: event.elapsedMs ?? null })
    }
    return next
  }

  // started 或未知状态：视为阶段开始/进行中。
  const current = findStarted()
  if (current) {
    current.elapsedMs = event.elapsedMs ?? current.elapsedMs ?? null
  } else {
    next.push({
      stage,
      label,
      status: 'started',
      elapsedMs: event.elapsedMs ?? null,
      durationMs: null,
    })
  }
  return next
}

function mapAll(stages: StageProgressItem[], status: StageItemStatus): StageProgressItem[] {
  return stages.map((item) => (item.status === 'started' ? { ...item, status } : item))
}

export function finishActiveStages(stages: StageProgressItem[]): StageProgressItem[] {
  return mapAll(stages, 'finished')
}

export function failActiveStages(stages: StageProgressItem[]): StageProgressItem[] {
  return mapAll(stages, 'error')
}

export function abortActiveStages(stages: StageProgressItem[]): StageProgressItem[] {
  return mapAll(stages, 'aborted')
}

/** 历史消息 metadata 中若带阶段记录（后端可选字段），尽力还原为步骤条；不臆造。 */
export function stagesFromMetadata(metadata: Record<string, unknown> | null | undefined): StageProgressItem[] {
  if (!metadata) return []
  const raw = metadata.stages ?? metadata.stage_history ?? metadata.stageHistory
  if (!Array.isArray(raw)) return []
  const items: StageProgressItem[] = []
  for (const entry of raw) {
    if (typeof entry === 'string') {
      items.push({ stage: entry, label: stageLabel(entry), status: 'finished', durationMs: null })
      continue
    }
    if (!entry || typeof entry !== 'object') continue
    const record = entry as Record<string, unknown>
    const stage =
      typeof record.stage === 'string'
        ? record.stage
        : typeof record.name === 'string'
          ? record.name
          : ''
    if (!stage) continue
    const durationMs =
      typeof record.duration_ms === 'number'
        ? record.duration_ms
        : typeof record.durationMs === 'number'
          ? record.durationMs
          : null
    const rawStatus = typeof record.status === 'string' ? record.status.toLowerCase() : ''
    const status: StageItemStatus =
      rawStatus === 'error' || rawStatus === 'failed'
        ? 'error'
        : rawStatus === 'started' || rawStatus === 'running' || rawStatus === 'loading'
          ? 'started'
          : 'finished'
    items.push({ stage, label: stageLabel(stage), status, durationMs })
  }
  return items
}
