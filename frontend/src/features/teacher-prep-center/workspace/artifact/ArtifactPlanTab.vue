<script setup lang="ts">
/**
 * 教案页签（S2）：真实 LessonPlanSpec 只读预览。
 *
 * 数据链路（与教案编辑器同源，不另造状态）：
 * `listSessionSpecs(sessionId)` → 最新 revision 的 spec → `fetchLessonPlanSpec(specId)`。
 * 只渲染真实块标题与摘要；六章缺块时回退 spec body，再缺则诚实显示「本章暂无内容」。
 * 加载/失败/空态均可见，错误文案统一产品化（不回显后端原文）。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { listSessionSpecs, type PrepSpecSummary } from '@/features/teacher-prep-center/api/prepCenterApi'
import { fetchLessonPlanSpec, type LessonPlanSpecView } from '@/features/teacher-prep-center/api/lessonPlanApi'
import { PLAN_CHAPTERS, type ChapterKey } from '@/features/teacher-prep-center/workspace/plan/usePlanEditor'
import { mapErrorText } from '@/features/teacher-prep-center/copy/prepCopy'
import ArtifactEmpty from './ArtifactEmpty.vue'

const props = defineProps<{ sessionId: string }>()

const emit = defineEmits<{
  (e: 'open-editor'): void
}>()

/** 与教案编辑器同一块 kind 映射（PlanBlock.kind → 六章）。 */
const CHAPTER_KINDS: Record<ChapterKey, string[]> = {
  objectives: ['objectives'],
  key_points: ['key_difficult_points'],
  process: ['lesson_flow'],
  board: ['board_design'],
  homework: ['homework'],
  reflection: ['reflection'],
}

const view = ref<LessonPlanSpecView | null>(null)
const summarySpec = ref<PrepSpecSummary | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)

let aborter: AbortController | null = null
let seq = 0

async function load(): Promise<void> {
  const sid = props.sessionId
  aborter?.abort()
  aborter = new AbortController()
  const current = ++seq
  view.value = null
  summarySpec.value = null
  error.value = null
  if (!sid) return
  loading.value = true
  try {
    const list = await listSessionSpecs(sid, aborter.signal)
    if (current !== seq) return
    const items = Array.isArray(list.items) ? [...list.items] : []
    items.sort((a, b) => Number(b.revision ?? 0) - Number(a.revision ?? 0))
    const latest = items[0] ?? null
    summarySpec.value = latest
    if (!latest) return
    const spec = await fetchLessonPlanSpec(latest.spec_id, aborter.signal)
    if (current !== seq) return
    view.value = spec
  } catch (e) {
    if ((e as Error)?.name === 'AbortError') return
    if (current !== seq) return
    view.value = null
    error.value = mapErrorText(e, '教案读取失败，请稍后重试。')
  } finally {
    if (current === seq) loading.value = false
  }
}

watch(
  () => props.sessionId,
  () => void load(),
  { immediate: true },
)

onBeforeUnmount(() => {
  aborter?.abort()
  aborter = null
})

const planTitle = computed(() => {
  const t = view.value?.metadata?.title || view.value?.spec?.metadata?.title || summarySpec.value?.title || ''
  return String(t).trim() || '教案'
})

const revisionText = computed(() => {
  const r = view.value?.revision ?? summarySpec.value?.revision
  return typeof r === 'number' ? `v${r}` : ''
})

/** 纯文本摘要：剔除 LaTeX 源码段（裸公式不上屏；与缩略图同一净化口径的轻量版）。 */
function plainText(raw: string | null | undefined): string {
  return String(raw ?? '')
    .replace(/\$[^$]*\$/g, '')
    .replace(/\\[a-zA-Z]+(\{[^}]*\})?/g, '')
    .replace(/[${}]/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim()
}

/** 六章在 spec body 中的回退摘要（块缺失时）。 */
function bodySummary(key: ChapterKey): string {
  const spec = view.value?.spec
  if (!spec) return ''
  switch (key) {
    case 'objectives':
      return (spec.objectives ?? []).map((it) => it.text).filter(Boolean).join('；')
    case 'key_points':
      return (spec.key_difficult_points ?? []).map((it) => it.text).filter(Boolean).join('；')
    case 'process':
      return (spec.lesson_flow ?? []).map((s) => s.title).filter(Boolean).join('；')
    case 'board': {
      const b = spec.board_design
      return [
        ...(b?.text_points ?? []).map((it) => it.text),
        ...(b?.formulas ?? []).map((it) => it.text),
      ].filter(Boolean).join('；')
    }
    case 'homework':
      return (spec.homework ?? []).map((it) => it.text).filter(Boolean).join('；')
    case 'reflection':
      return (spec.reflection ?? []).map((it) => it.text).filter(Boolean).join('；')
    default:
      return ''
  }
}

interface ChapterRow {
  key: ChapterKey
  no: number
  label: string
  summary: string
}

const chapters = computed<ChapterRow[]>(() => {
  const spec = view.value
  if (!spec) return []
  const blocks = Array.isArray(spec.blocks) ? spec.blocks : []
  return PLAN_CHAPTERS.map((ch) => {
    const block = blocks.find((b) => CHAPTER_KINDS[ch.key].includes(b.kind)) ?? null
    const label = String(block?.label_zh ?? '').trim() || ch.title
    const blockText = block ? [block.text ?? '', ...(block.items ?? [])].filter(Boolean).join('；') : ''
    const summary = plainText(blockText) || plainText(bodySummary(ch.key))
    return { key: ch.key, no: ch.no, label, summary }
  })
})
</script>

<template>
  <section class="pc-at-plan" data-testid="artifact-plan-tab">
    <p v-if="loading" class="pc-at-plan__hint" data-testid="plan-loading">正在读取教案…</p>

    <div v-else-if="error" class="pc-at-plan__error" data-testid="plan-error" role="alert">
      <p class="pc-at-plan__error-text">{{ error }}</p>
      <button type="button" class="pc-at-plan__retry" @click="load">重试</button>
    </div>

    <ArtifactEmpty
      v-else-if="!view"
      title="教案尚未生成"
      description="确认教学大纲后，教案会在这里生成；生成后可进入教案编辑器继续修改。"
    />

    <template v-else>
      <header class="pc-at-plan__head">
        <span class="pc-at-plan__title" data-testid="plan-title">{{ planTitle }}</span>
        <span v-if="revisionText" class="pc-at-plan__rev" data-testid="plan-revision">{{ revisionText }}</span>
      </header>

      <ol class="pc-at-plan__chapters">
        <li
          v-for="ch in chapters"
          :key="ch.key"
          class="pc-at-plan__chapter"
          data-testid="plan-chapter"
        >
          <span class="pc-at-plan__no">{{ ch.no }}</span>
          <div class="pc-at-plan__body">
            <p class="pc-at-plan__label">{{ ch.label }}</p>
            <p v-if="ch.summary" class="pc-at-plan__summary">{{ ch.summary }}</p>
            <p v-else class="pc-at-plan__summary pc-at-plan__summary--empty">本章暂无内容</p>
          </div>
        </li>
      </ol>

      <div class="pc-at-plan__actions">
        <button
          type="button"
          class="pc-at-plan__open"
          data-testid="plan-open-editor"
          @click="emit('open-editor')"
        >
          打开教案编辑器
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.pc-at-plan {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 100%;
  font-family: var(--pc-font);
  color: var(--pc-studio-text, #14213a);
}
.pc-at-plan__hint {
  margin: 12px 2px;
  font-size: 13px;
  color: var(--pc-studio-muted, #8796ad);
}
.pc-at-plan__error {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #f3c1c1;
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: #fdeeee;
}
.pc-at-plan__error-text {
  margin: 0;
  min-width: 0;
  font-size: 13px;
  line-height: 1.55;
  color: #b42323;
}
.pc-at-plan__retry {
  margin-left: auto;
  flex: none;
  height: 28px;
  padding: 0 12px;
  border: 1px solid #f3c1c1;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: #fff;
  color: #b42323;
  font-size: 12.5px;
  font-family: inherit;
  cursor: pointer;
}
.pc-at-plan__head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.pc-at-plan__title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14px;
  font-weight: 700;
}
.pc-at-plan__rev {
  flex: none;
  padding: 1px 8px;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-accent-soft, #eeeefe);
  color: var(--pc-studio-accent, #5041e8);
  font-size: 11.5px;
  line-height: 18px;
}
.pc-at-plan__chapters {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.pc-at-plan__chapter {
  display: flex;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: var(--pc-studio-surface, #fff);
}
.pc-at-plan__no {
  flex: none;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: var(--pc-studio-accent-soft, #eeeefe);
  color: var(--pc-studio-accent, #5041e8);
  font-size: 12px;
  font-weight: 700;
  line-height: 20px;
  text-align: center;
}
.pc-at-plan__body {
  min-width: 0;
  flex: 1;
}
.pc-at-plan__label {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.5;
}
.pc-at-plan__summary {
  margin: 2px 0 0;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--pc-studio-muted, #8796ad);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.pc-at-plan__summary--empty {
  color: #a8b4c6;
}
.pc-at-plan__actions {
  display: flex;
  justify-content: flex-end;
  margin-top: auto;
}
.pc-at-plan__open {
  height: 30px;
  padding: 0 14px;
  border: none;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-accent, #5041e8);
  color: #fff;
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
}
.pc-at-plan__open:hover {
  background: var(--pc-studio-accent-hover, #4335cf);
}
</style>
