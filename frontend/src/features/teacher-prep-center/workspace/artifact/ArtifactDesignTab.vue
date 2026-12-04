<script setup lang="ts">
/**
 * 教学设计页签（S2）：蓝图 `lesson_flow` 只读时间轴。
 *
 * - 数据唯一来源 = 工作区快照 `artifact.blueprint.body.lesson_flow`（与 ClassroomPane 同源）；
 * - 折叠行：序号 / 环节名 / 时长 / 一句摘要 / 教材依据数（source_ref 去重计数，真实值）；
 * - 点击展开三组要点：教师提问 / 学生活动 / 板书要点（仅渲染有内容的组，空则诚实提示）；
 * - 摘要选择顺序与 ClassroomPane 一致（summary → 学生活动 → 板书 → items → 教师提问，
 *   跳过疑问句），不在前端编造摘要。
 */
import { computed, ref } from 'vue'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'
import type { PrepBlueprintStage, PrepNodeItem } from '@/features/teacher-prep-center/api/prepCenterApi'
import KatexText from '@/features/teacher-prep-center/math/KatexText.vue'
import ArtifactEmpty from './ArtifactEmpty.vue'
import { useGenerate } from '../useGenerate'

const store = usePrepSessionStore()
const gen = useGenerate()

/** 已确认教学路径但两份产物都没出现 → 在教学设计页给出唯一真实下一步，避免
 *  老师必须绕到 PPT 编辑器空态才知道怎么生成。动作仍由 useGenerate 统一收口。 */
const showGenerateCta = computed(() => {
  const bp = store.current?.artifact.blueprint
  const deck = store.current?.artifact.teaching_deck as { deck_id?: string } | null
  const plan = store.current?.artifact.lesson_plan
  const hasProject = (store.current?.available_actions ?? []).some((a) => a.action === 'project_specs' && !a.disabled)
  return bp?.status === 'confirmed' && !deck?.deck_id && !plan?.spec_id && hasProject
})
const generating = computed(() => gen.busy.value)
const generateStage = computed(() => gen.stage.value || '正在生成教案与课件…')
const generateError = computed(() => gen.error.value || '')
function generateProject() {
  void gen.generate()
}

const flow = computed<PrepBlueprintStage[]>(() => {
  const f = store.current?.artifact.blueprint?.body?.lesson_flow
  return Array.isArray(f) ? f : []
})

const expanded = ref<number | null>(null)

function toggle(index: number) {
  expanded.value = expanded.value === index ? null : index
}

function durationText(stage: PrepBlueprintStage): string {
  return typeof stage.duration_minutes === 'number' && stage.duration_minutes > 0
    ? `${stage.duration_minutes} min`
    : '—'
}

function summaryOf(stage: PrepBlueprintStage): string {
  const first = (arr?: PrepNodeItem[] | null) => (arr && arr.length ? arr[0]?.text : null)
  const isQuestion = (t: string) => /[?？]\s*$/.test(t)
  const candidates = [
    (stage as { summary?: string | null }).summary ?? null,
    first(stage.student_activities),
    first(stage.board_notes),
    stage.items?.length ? stage.items[0]?.text : null,
    first(stage.teacher_questions),
  ]
  for (const candidate of candidates) {
    const text = candidate?.replace(/\s+/g, ' ').trim() || null
    if (text && !isQuestion(text)) return text
  }
  return '—'
}

/** 教材依据数：本环节全部 source_ref 去重（真实投影，无 ref 则不计）。 */
function evidenceCount(stage: PrepBlueprintStage): number {
  const refs = new Set<string>()
  const collect = (arr?: PrepNodeItem[] | null) => {
    for (const it of arr ?? []) {
      const ref = String(it?.source_ref ?? '').trim()
      if (ref) refs.add(ref)
    }
  }
  collect(stage.items)
  collect(stage.teacher_questions)
  collect(stage.student_activities)
  collect(stage.board_notes)
  return refs.size
}

interface Group {
  key: string
  label: string
  items: string[]
}

function groupsOf(stage: PrepBlueprintStage): Group[] {
  const texts = (arr?: PrepNodeItem[] | null) =>
    (arr ?? []).map((it) => String(it?.text ?? '').trim()).filter(Boolean)
  return [
    { key: 'teacher', label: '教师提问', items: texts(stage.teacher_questions) },
    { key: 'student', label: '学生活动', items: texts(stage.student_activities) },
    { key: 'board', label: '板书要点', items: texts(stage.board_notes) },
  ]
}

function hasGroups(stage: PrepBlueprintStage): boolean {
  return groupsOf(stage).some((g) => g.items.length > 0)
}
</script>

<template>
  <section class="pc-at-design" data-testid="artifact-design-tab">
    <div v-if="showGenerateCta" class="pc-at-design__generate" data-testid="design-generate-cta">
      <div class="pc-at-design__generate-copy">
        <b>教学方案已确认</b>
        <span>{{ generating ? generateStage : '生成教案与课件，内容会按教学流程逐页充实。' }}</span>
        <span v-if="generateError" class="pc-at-design__generate-error">{{ generateError }}</span>
      </div>
      <button type="button" :disabled="generating" @click="generateProject">
        {{ generating ? '生成中…' : '生成教案与课件' }}
      </button>
    </div>
    <ArtifactEmpty
      v-if="!flow.length"
      title="教学流程尚未生成"
      description="确认教学大纲后，教学环节会在这里按时间轴展示。"
    />

    <ol v-else class="pc-at-design__timeline">
      <li v-for="(stage, i) in flow" :key="`${stage.stage}-${i}`" class="pc-at-design__item">
        <button
          type="button"
          class="pc-at-design__node"
          data-testid="design-node"
          :aria-expanded="expanded === i"
          @click="toggle(i)"
        >
          <span class="pc-at-design__no">{{ String(i + 1).padStart(2, '0') }}</span>
          <span class="pc-at-design__title">{{ stage.title }}</span>
          <span class="pc-at-design__dur">{{ durationText(stage) }}</span>
          <span v-if="evidenceCount(stage)" class="pc-at-design__evidence">{{ evidenceCount(stage) }} 条教材依据</span>
          <span class="pc-at-design__summary"><KatexText :text="summaryOf(stage)" /></span>
          <svg class="pc-at-design__chevron" :class="{ 'is-open': expanded === i }" viewBox="0 0 12 12" aria-hidden="true">
            <path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
          </svg>
        </button>

        <div v-if="expanded === i" class="pc-at-design__detail" data-testid="design-detail">
          <template v-for="g in groupsOf(stage)" :key="g.key">
            <div v-if="g.items.length" class="pc-at-design__group">
              <p class="pc-at-design__group-label">{{ g.label }}</p>
              <ul class="pc-at-design__group-list">
                <li v-for="(text, ti) in g.items" :key="ti"><KatexText :text="text" /></li>
              </ul>
            </div>
          </template>
          <p v-if="!hasGroups(stage)" class="pc-at-design__hint">本环节暂无展开要点。</p>
        </div>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.pc-at-design {
  min-height: 100%;
  font-family: var(--pc-font);
  color: var(--pc-studio-text, #14213a);
}
.pc-at-design__timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.pc-at-design__timeline::before {
  content: '';
  position: absolute;
  top: 14px;
  bottom: 14px;
  left: 13px;
  width: 1px;
  background: var(--pc-studio-line, #e1e8f1);
}
.pc-at-design__item {
  position: relative;
}
.pc-at-design__node {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: var(--pc-studio-surface, #fff);
  text-align: left;
  font-family: inherit;
  color: inherit;
  cursor: pointer;
}
.pc-at-design__node:hover {
  border-color: var(--pc-studio-blue, #2463eb);
}
.pc-at-design__node[aria-expanded='true'] {
  border-color: var(--pc-studio-blue, #2463eb);
  background: var(--pc-studio-accent-soft, #eeeefe);
}
.pc-at-design__no {
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--pc-studio-bg, #f4f7fa);
  color: var(--pc-studio-muted, #8796ad);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 26px;
  text-align: center;
}
.pc-at-design__title {
  min-width: 0;
  font-size: 13px;
  font-weight: 600;
}
.pc-at-design__dur {
  flex: none;
  font-size: 12px;
  color: var(--pc-studio-muted, #8796ad);
  font-variant-numeric: tabular-nums;
}
.pc-at-design__evidence {
  flex: none;
  padding: 0 7px;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-bg, #f4f7fa);
  color: var(--pc-studio-blue, #2463eb);
  font-size: 11px;
  line-height: 17px;
}
.pc-at-design__summary {
  flex-basis: 100%;
  min-width: 0;
  padding-left: 34px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--pc-studio-muted, #8796ad);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pc-at-design__chevron {
  flex: none;
  width: 12px;
  height: 12px;
  margin-left: auto;
  color: var(--pc-studio-muted, #8796ad);
  transition: transform 0.12s ease;
}
.pc-at-design__chevron.is-open {
  transform: rotate(180deg);
}
.pc-at-design__detail {
  margin: 4px 0 2px 14px;
  padding: 8px 10px;
  border-left: 2px solid var(--pc-studio-accent-soft, #eeeefe);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pc-at-design__group-label {
  margin: 0 0 2px;
  font-size: 12px;
  font-weight: 600;
  color: var(--pc-studio-accent, #5041e8);
}
.pc-at-design__group-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.pc-at-design__group-list li {
  position: relative;
  padding-left: 12px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--pc-studio-text, #14213a);
  word-break: break-word;
}
.pc-at-design__group-list li::before {
  content: '';
  position: absolute;
  left: 2px;
  top: 8px;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--pc-studio-blue, #2463eb);
}
.pc-at-design__hint {
  margin: 0;
  font-size: 12px;
  color: var(--pc-studio-muted, #8796ad);
}
.pc-at-design__generate {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin: 0 0 12px;
  padding: 11px 12px;
  border: 1px solid var(--pc-primary-ring, #c7d2fe);
  border-radius: var(--pc-radius-card, 16px);
  background: var(--pc-primary-softer, #f7f8ff);
}
.pc-at-design__generate-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--pc-text-muted);
}
.pc-at-design__generate-copy b {
  font-size: 12.5px;
  color: var(--pc-text);
}
.pc-at-design__generate-error {
  color: var(--pc-danger);
}
.pc-at-design__generate button {
  flex: none;
  height: 32px;
  padding: 0 12px;
  border: none;
  border-radius: 10px;
  background: var(--pc-primary);
  color: #fff;
  font-family: inherit;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.pc-at-design__generate button:hover:not(:disabled) {
  background: var(--pc-primary-hover);
}
.pc-at-design__generate button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
</style>
