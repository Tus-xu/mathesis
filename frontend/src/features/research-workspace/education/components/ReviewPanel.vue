<template>
  <section class="rw-review" data-test="review-panel" aria-label="成果审核">
    <header class="rw-review__head">
      <h3>成果审核</h3>
      <span class="rw-review__status" :class="`is-${livePack.status}`">{{ statusLabel }}</span>
    </header>

    <p class="rw-review__hint">
      真实性 · 数学正确性 · 教学适用性三项全部为真，才能通过审核；发布前还要求状态为「已通过」。
    </p>

    <fieldset class="rw-review__checks" :disabled="isPublished">
      <legend class="rw-review__legend">三项检查</legend>
      <label v-for="check in CHECKS" :key="check.key" class="rw-review__check">
        <input
          v-model="checks[check.key]"
          type="checkbox"
          :data-test="`check-${check.key}`"
          :disabled="isPublished || busy"
        />
        <span class="rw-review__check-copy">
          <b>{{ check.label }}</b>
          <small>{{ check.desc }}</small>
        </span>
      </label>
    </fieldset>

    <div class="rw-review__actions">
      <button
        type="button"
        class="rw-edu-btn rw-edu-btn--primary"
        data-test="approve"
        :disabled="!canApprove"
        @click="approve"
      >
        通过审核
      </button>
      <button
        type="button"
        class="rw-edu-btn rw-edu-btn--ghost"
        data-test="reject"
        :disabled="!canReject"
        @click="reject"
      >
        退回修改
      </button>
      <button
        type="button"
        class="rw-edu-btn rw-edu-btn--primary"
        data-test="publish"
        :disabled="!canPublish"
        @click="publish"
      >
        发布到知识库
      </button>
    </div>

    <p v-if="message" class="rw-review__message" role="status" aria-live="polite">{{ message }}</p>

    <div v-if="livePack.knowledge_doc_id" class="rw-review__doc" data-test="knowledge-doc">
      知识库文档 <code>{{ livePack.knowledge_doc_id }}</code>
    </div>
    <p v-else class="rw-review__doc rw-review__doc--empty">尚未发布到知识库</p>

    <p v-if="store.error" class="rw-review__error" role="alert">{{ store.error.message }}</p>
    <p class="rw-review__note" data-test="reviewer">审核人：{{ reviewerLabel }}</p>
  </section>
</template>

<script setup lang="ts">
/**
 * 知识包审核面板（教育科研 · Task 10）。
 *
 * 发布门（与后端一致）：
 *   1. `approve` 必须三项 checks 全 true（reviewPack 才会接受）；
 *   2. `publish` 只允许在 `status === 'approved'` 且三项 checks 全 true 时调用；
 *   3. 已发布（published）后不再允许审核 / 再次发布。
 * 所有动作都走 `useEducationStore`（真实 API，不经 mock），失败显示 store.error。
 */
import { computed, ref, watch } from 'vue'
import { useEducationStore } from '../../stores/education'
import type { EduPack } from '../../api/types'

type CheckKey = 'authenticity' | 'math_correctness' | 'applicability'

const CHECKS: { key: CheckKey; label: string; desc: string }[] = [
  { key: 'authenticity', label: '真实性', desc: '证据可回溯到真实分析运行' },
  { key: 'math_correctness', label: '数学正确性', desc: '公式、符号与推导已复核' },
  { key: 'applicability', label: '教学适用性', desc: '适用范围与教学建议可落地' },
]

const props = withDefaults(
  defineProps<{
    pack: EduPack
    projectId?: string
  }>(),
  { projectId: '' },
)

const store = useEducationStore()

/** 以 store 中的权威 pack 为准；props 只在 store 尚未包含它时兜底。 */
const livePack = computed<EduPack>(
  () => store.packs.find((p) => p.id === props.pack.id) ?? props.pack,
)

const projectId = computed(() => props.projectId || livePack.value.project_id)

const checks = ref<Record<CheckKey, boolean>>({
  authenticity: false,
  math_correctness: false,
  applicability: false,
})

/** 服务端 review_checks 变化时同步到本地勾选（hook 未提交的本地编辑不覆盖）。 */
watch(
  () => livePack.value.review_checks,
  (value) => {
    for (const check of CHECKS) checks.value[check.key] = value?.[check.key] === true
  },
  { immediate: true, deep: true },
)

const busy = ref(false)
const message = ref('')

/** 切换知识包时清掉上一个包的反馈，避免「已发布」等文案串到另一个包（M3）。 */
watch(
  () => livePack.value.id,
  () => {
    message.value = ''
    busy.value = false
  },
)

/**
 * 审核人展示：后端写入的是网关注入的 actor id（UUID），不是显示名。
 * 已审核（approved / rejected / published）的包绝不显示「未提交」（I5 / M4）。
 */
const reviewerLabel = computed(() => {
  const reviewer = (livePack.value.reviewer || '').trim()
  if (reviewer) return reviewer.length > 12 ? `${reviewer.slice(0, 8)}…` : reviewer
  const status = livePack.value.status
  if (status === 'approved' || status === 'published' || status === 'rejected') {
    return '已记录'
  }
  return '未提交'
})

const allChecks = computed(() => CHECKS.every((check) => checks.value[check.key] === true))
const isPublished = computed(() => livePack.value.status === 'published')

const canApprove = computed(
  () => !isPublished.value && !busy.value && allChecks.value && livePack.value.status !== 'approved',
)
const canReject = computed(() => !isPublished.value && !busy.value)
const canPublish = computed(
  () =>
    !isPublished.value &&
    !busy.value &&
    allChecks.value &&
    livePack.value.status === 'approved',
)

const STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  review: '审核中',
  approved: '已通过',
  published: '已发布',
  rejected: '已退回',
}
const statusLabel = computed(() => STATUS_LABELS[livePack.value.status] || livePack.value.status)

function currentChecks(): Record<CheckKey, boolean> {
  return {
    authenticity: checks.value.authenticity === true,
    math_correctness: checks.value.math_correctness === true,
    applicability: checks.value.applicability === true,
  }
}

async function approve(): Promise<void> {
  if (!canApprove.value) return
  busy.value = true
  message.value = ''
  const updated = await store.reviewPack(projectId.value, livePack.value.id, {
    checks: currentChecks(),
    decision: 'approve',
  })
  busy.value = false
  if (updated) message.value = '已通过审核，可发布到知识库。'
}

async function reject(): Promise<void> {
  if (!canReject.value) return
  busy.value = true
  message.value = ''
  const updated = await store.reviewPack(projectId.value, livePack.value.id, {
    checks: currentChecks(),
    decision: 'reject',
  })
  busy.value = false
  if (updated) message.value = '已退回修改。'
}

async function publish(): Promise<void> {
  if (!canPublish.value) return
  busy.value = true
  message.value = ''
  const result = await store.publishPack(projectId.value, livePack.value.id)
  busy.value = false
  if (result) message.value = '已发布到知识库。'
}
</script>

<style scoped>
.rw-review {
  padding: 14px 15px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-review__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.rw-review__head h3 {
  margin: 0;
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-review__status {
  display: inline-flex;
  align-items: center;
  height: 21px;
  padding: 0 8px;
  border-radius: var(--rw-radius-pill);
  background: var(--rw-inset);
  color: var(--rw-text-2);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-bold);
}
.rw-review__status.is-approved,
.rw-review__status.is-published {
  background: var(--rw-success-soft);
  color: var(--rw-success);
}
.rw-review__status.is-review {
  background: var(--rw-warning-soft);
  color: var(--rw-warning);
}
.rw-review__status.is-rejected {
  background: var(--rw-danger-soft);
  color: var(--rw-danger);
}
.rw-review__hint {
  margin: 8px 0 10px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-review__checks {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin: 0 0 12px;
  padding: 0;
  border: 0;
}
.rw-review__legend {
  margin-bottom: 6px;
  padding: 0;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.04em;
}
.rw-review__check {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  cursor: pointer;
}
.rw-review__check input {
  width: 15px;
  height: 15px;
  margin: 1px 0 0;
  accent-color: var(--rw-primary);
  flex: 0 0 auto;
}
.rw-review__check-copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.rw-review__check-copy b {
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-semibold);
}
.rw-review__check-copy small {
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-review__actions {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.rw-edu-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  padding: 0 12px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius);
  background: var(--rw-surface);
  color: var(--rw-text-2);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-bold);
  cursor: pointer;
}
.rw-edu-btn--primary {
  border-color: transparent;
  background: var(--rw-edu-gradient-brand);
  color: var(--rw-surface);
}
.rw-edu-btn--ghost {
  background: transparent;
}
.rw-edu-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.rw-review__message {
  margin: 10px 0 0;
  color: var(--rw-success);
  font-size: var(--rw-fs-xs);
}
.rw-review__doc {
  margin-top: 10px;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-xs);
  overflow-wrap: anywhere;
}
.rw-review__doc code {
  margin-left: 4px;
  font-family: var(--rw-font-mono);
  color: var(--rw-primary);
}
.rw-review__doc--empty {
  color: var(--rw-text-3);
}
.rw-review__error {
  margin: 9px 0 0;
  color: var(--rw-danger);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-review__note {
  margin: 10px 0 0;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
</style>
