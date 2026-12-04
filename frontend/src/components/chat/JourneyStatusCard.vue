<template>
  <!-- 知识点精学状态卡：阶段/进度/真实原因 + 按 can_* 可操作入口。
       数据只来自服务端公开快照；变式答案/解析永不进入前端状态。 -->
  <section
    class="journey-card"
    :class="{
      'is-done': isCompleted,
      'is-paused': snapshot.status === 'paused',
      'is-readonly': readOnly,
    }"
    :data-journey-card="journeyId"
    :data-milestone="snapshot.milestone"
    :data-journey-readonly="readOnly ? 'true' : undefined"
  >
    <header class="jc-head">
      <span class="jc-badge">🧭 知识点精学</span>
      <span class="jc-stage" data-journey-stage>{{ stageText }}</span>
    </header>

    <div v-if="displayTitle" class="jc-title" :title="snapshot.title">{{ displayTitle }}</div>

    <div
      v-if="snapshot.learning_profile"
      class="jc-profile"
      data-journey-profile
      role="note"
      aria-label="已结合你的学情"
    >
      <span class="jc-profile-badge">{{ snapshot.learning_profile.available === false ? '暂无历史学情' : '已结合学情' }}</span>
      <span v-if="snapshot.learning_profile.available === false" class="jc-profile-item">
        本次按零起点引导
      </span>
      <span v-if="snapshot.learning_profile.mastery_avg != null" class="jc-profile-item">
        掌握度均值 {{ Math.round(snapshot.learning_profile.mastery_avg * 100) }}%
      </span>
      <span
        v-for="(w, wi) in (snapshot.learning_profile.weak_top3 || []).slice(0, 2)"
        :key="'w' + wi"
        class="jc-profile-item is-weak"
      >薄弱：{{ w.name }}</span>
      <span v-if="snapshot.learning_profile.error_recent" class="jc-profile-item">
        近 7 天错题 {{ snapshot.learning_profile.error_recent }} 道
      </span>
    </div>

    <div v-if="!isEnded && !readOnly" class="jc-track" aria-hidden="true">
      <span
        v-for="(step, i) in steps"
        :key="step.key"
        class="jc-step"
        :class="{ done: stepDone(i), current: stepCurrent(i) }"
      >
        <i class="jc-dot"></i>
        <span class="jc-step-label">{{ step.label }}</span>
      </span>
    </div>

    <div v-if="showPrep" class="jc-prep" data-journey-prep role="status" aria-live="polite">
      <div class="jc-prep-anim" aria-hidden="true">
        <span class="jc-prep-ring"></span>
        <span class="jc-prep-orb"></span>
      </div>
      <div class="jc-prep-main">
        <div class="jc-prep-title">{{ prepStageText }}</div>
        <div class="jc-prep-sub">
          <span v-if="prep.failed">{{ prep.failed }}</span>
          <span v-else-if="prep.total">已生成 {{ prep.done }} / {{ prep.total }} 页</span>
          <span v-else>正在读取原题与教材证据…</span>
        </div>
        <div v-if="prep.total" class="jc-prep-bar" :aria-valuenow="prepPct" aria-valuemin="0" aria-valuemax="100" role="progressbar">
          <i :style="{ width: prepPct + '%' }"></i>
        </div>
      </div>
    </div>

    <div
      v-if="reasonText"
      class="jc-reason"
      data-journey-reason
      role="status"
      aria-live="polite"
    >{{ reasonText }}</div>
    <div
      v-if="error"
      class="jc-error"
      data-journey-error
      role="status"
      aria-live="polite"
    >{{ error }}</div>
    <div
      v-if="unavailable"
      class="jc-error"
      data-journey-unavailable
      role="status"
      aria-live="polite"
    >精学不可用</div>

    <!-- 同一精学多张卡（历史消息里重复下发）时，只有最新一张可操作；
         旧卡折叠为只读摘要并停止轮询，避免多实例并发写同一旅程。 -->
    <div v-if="readOnly" class="jc-readonly-note" data-journey-readonly-note>
      此卡片已折叠为只读摘要 · 请在最新一张精学卡中继续操作
    </div>

    <div v-if="!readOnly" class="jc-actions">
      <button
        v-if="snapshot.can_prepare"
        type="button"
        class="jc-btn primary"
        data-journey-action="prepare"
        :disabled="!!busy"
        @click="onPrepare"
      >{{ busy === 'prepare' ? '正在准备…' : '准备课堂' }}</button>
      <button
        v-if="canEnter"
        type="button"
        class="jc-btn primary"
        data-journey-action="enter"
        @click="onEnter"
      >进入课堂</button>
      <button
        v-if="snapshot.can_complete"
        type="button"
        class="jc-btn"
        data-journey-action="complete"
        :disabled="!!busy"
        @click="onComplete"
      >{{ busy === 'complete' ? '完成中…' : '完成本课' }}</button>
      <button
        v-if="snapshot.can_variant && !variant"
        type="button"
        class="jc-btn"
        data-journey-action="variant"
        :disabled="!!busy"
        @click="onVariant"
      >{{ busy === 'variant' ? '生成中…' : '生成变式' }}</button>
      <button
        v-if="snapshot.can_report"
        type="button"
        class="jc-btn"
        data-journey-action="report"
        :disabled="!!busy"
        @click="onReport"
      >{{ reportOpen ? '收起报告' : '查看报告' }}</button>
      <button
        v-if="snapshot.can_resume"
        type="button"
        class="jc-btn primary"
        data-journey-action="resume"
        :disabled="!!busy"
        @click="onResume"
      >{{ busy === 'resume' ? '恢复中…' : '继续精学' }}</button>
      <button
        v-if="snapshot.can_retry_classroom"
        type="button"
        class="jc-btn"
        data-journey-action="retry-classroom"
        :disabled="!!busy"
        @click="onRetryClassroom"
      >{{ busy === 'retry' ? '重试中…' : '重试课堂' }}</button>
      <button
        v-if="canPause"
        type="button"
        class="jc-btn ghost"
        data-journey-action="pause"
        :disabled="!!busy"
        @click="onPause"
      >暂停</button>
      <button
        v-if="canExit"
        type="button"
        class="jc-btn ghost"
        data-journey-action="exit"
        :disabled="!!busy"
        @click="onExit"
      >退出精学</button>
    </div>

    <div v-if="!readOnly && variant" class="jc-practice" data-journey-variant>
      <div class="jc-practice-label">
        针对性变式 · 作答后看真实判答
        <span v-if="variant.source_label" class="jc-variant-source">{{ variant.source_label }}</span>
      </div>
      <div v-if="variant.image && variant.image.length" class="jc-variant-figures">
        <img
          v-for="(img, ii) in variant.image.slice(0, 4)"
          :key="ii"
          :src="img"
          alt="真题配图"
          loading="lazy"
        />
      </div>
      <div class="jc-stem">
        <MarkdownView :text="variant.question_text" :zoomable="false" />
      </div>
      <div v-if="variant.options.length" class="jc-options" role="radiogroup" aria-label="变式题选项">
        <button
          v-for="(opt, oi) in variant.options"
          :key="oi"
          type="button"
          class="jc-option"
          role="radio"
          :aria-checked="selectedOption === oi ? 'true' : 'false'"
          :class="{ picked: selectedOption === oi, disabled: !!attemptResult }"
          :disabled="!!attemptResult || busy === 'submit'"
          @click="selectOption(oi)"
        >
          <span class="jc-option-key">{{ optionKey(oi) }}</span>
          <span class="jc-option-body"><MarkdownView :text="String(opt)" :zoomable="false" /></span>
        </button>
      </div>
      <textarea
        v-else
        v-model="freeAnswer"
        class="jc-free"
        rows="2"
        maxlength="500"
        placeholder="写下你的答案"
        aria-label="你的答案"
        :disabled="!!attemptResult"
      ></textarea>
      <div v-if="!attemptResult" class="jc-submit-row">
        <span v-if="isCompleted" class="jc-practice-note">本次作答已完成，打开报告查看真实判答与解析</span>
        <button
          v-else
          type="button"
          class="jc-btn primary"
          data-journey-action="submit"
          :disabled="!canSubmit"
          @click="onSubmit"
        >{{ busy === 'submit' ? '判答中…' : '提交作答' }}</button>
      </div>
      <!-- 答案与解析只在提交成功后进入 DOM（作答前不泄露服务端判答） -->
      <div
        v-else
        class="jc-result"
        :class="attemptResult.verdict"
        data-journey-result
        role="status"
        aria-live="polite"
      >
        <div class="jc-result-head">{{ verdictText }}</div>
        <div v-if="attemptResult.explanation" class="jc-result-exp">
          <MarkdownView :text="attemptResult.explanation" :zoomable="false" />
        </div>
        <div v-if="attemptResult.errorRecorded" class="jc-result-note">已收录到错题本</div>
      </div>
    </div>

    <div v-if="!readOnly && reportOpen && report" ref="reportEl" class="jc-report" data-journey-report>
      <div class="jc-report-title">精学报告</div>
      <div v-if="report.question_summary" class="jc-summary" data-journey-summary>
        <div class="jc-summary-title">本题回顾</div>
        <div class="jc-summary-problem">
          <MarkdownView :text="autoWrapInlineMath(report.question_summary.problem_text)" :zoomable="false" />
        </div>
        <div v-if="report.question_summary.method" class="jc-summary-line">
          <span class="jc-report-label">核心方法</span>
          <span class="jc-report-state">{{ report.question_summary.method }}</span>
        </div>
        <div v-if="report.question_summary.final_answer" class="jc-summary-line">
          <span class="jc-report-label">最终答案</span>
          <MarkdownView :text="wrapBareLatex(report.question_summary.final_answer, { inline: true })" :zoomable="false" />
        </div>
        <div v-if="(report.question_summary.milestones || []).length" class="jc-summary-milestones">
          <span class="jc-report-label">关键步骤</span>
          <ol>
            <li v-for="(m, mi) in report.question_summary.milestones" :key="mi">
              <span><LatexText :text="autoWrapInlineMath(m.label)" /></span>
              <span class="jc-summary-mstate">{{ m.status === 'done' ? '已完成' : '未完成' }}</span>
            </li>
          </ol>
        </div>
        <div v-if="(report.question_summary.knowledge_points || []).length" class="jc-summary-kps">
          <span v-for="(kp, ki) in report.question_summary.knowledge_points" :key="ki" class="jc-kp-chip">{{ kp }}</span>
        </div>
      </div>
      <div v-for="s in report.stages || []" :key="s.stage" class="jc-report-row">
        <span class="jc-report-dot" :class="{ done: s.done }"></span>
        <span class="jc-report-label">{{ s.label }}</span>
        <span class="jc-report-state">{{ s.done ? '已完成' : '未发生' }}</span>
      </div>
      <div v-if="report.attempt" class="jc-report-attempt">
        作答：{{ verdictZh(report.attempt.verdict) }}
      </div>
      <div v-if="report.classroom" class="jc-report-row">
        <span class="jc-report-label">课堂状态</span>
        <span class="jc-report-state">{{ report.classroom.status || '—' }}</span>
      </div>
      <div v-if="report.evidence?.classroom_gate" class="jc-report-row">
        <span class="jc-report-label">课堂金标门</span>
        <span class="jc-report-state">
          {{ report.evidence.classroom_gate.ready ? '通过' : '未通过' }}
          · 教材证据 {{ (report.evidence.classroom_gate.citations || []).length }} 条
        </span>
      </div>
      <div v-if="(report.events || []).length" class="jc-report-row">
        <span class="jc-report-label">学习事件</span>
        <span class="jc-report-state">{{ report.events.length }} 条</span>
      </div>
      <div v-for="(c, i) in report.caveats || []" :key="i" class="jc-caveat">{{ c }}</div>
    </div>
  </section>
</template>

<script>
// 真正的模块级 registry（注意：<script setup> 顶层声明是 per-instance 的）。
// 同一 journey 的多张卡（历史消息重复下发）只允许最新挂载的实例轮询与操作；
// 旧卡折叠只读。最新实例卸载时把“最新”交还给仍挂载的旧卡（review-findings-2 #8），
// 没有实例时清空 key —— 旧卡不会因为最新卡消失而永久只读/停止轮询。
import { reactive } from 'vue'

const latestInstances = reactive(new Map()) // journey_id -> 最新实例 id（响应 registry 变化）
const mountedInstances = new Map() // 实例 id -> journey_id（插入序 = 挂载顺序）
let instanceSeq = 0

function registerInstance(journeyId, instanceId) {
  if (!journeyId) return
  mountedInstances.set(instanceId, journeyId)
  latestInstances.set(journeyId, instanceId)
}

function releaseInstance(journeyId, instanceId) {
  mountedInstances.delete(instanceId)
  if (!journeyId || latestInstances.get(journeyId) !== instanceId) return
  // 把 latest 交给仍挂载的同 journey 实例中最后挂载的一张；全部卸载则清空。
  let successor = 0
  for (const [iid, jid] of mountedInstances) {
    if (jid === journeyId) successor = iid
  }
  if (successor) latestInstances.set(journeyId, successor)
  else latestInstances.delete(journeyId)
}
</script>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import MarkdownView from '@/components/MarkdownView.vue'
import LatexText from '@/components/LatexText.vue'
import { journeyApi, publicVariant } from '@/api/journey'
import { streamClassroomEvents } from '@/api/sse'
import { autoWrapInlineMath, wrapBareLatex } from '@/utils/latex'
import { uuid } from '@/utils/uuid'

const POLL_MS = 4000
const TERMINAL_STATUSES = new Set(['completed', 'paused', 'exited'])
const TERMINAL_MILESTONES = new Set(['completed'])

const props = defineProps({
  card: { type: Object, required: true },
  conversationId: { type: String, default: '' },
})
const emit = defineEmits([
  'prepare', 'enter', 'complete', 'variant', 'submit', 'report', 'pause', 'resume', 'exit',
  'retryClassroom',
])

const router = useRouter()

const STEPS = [
  { key: 'guided', label: '引导' },
  { key: 'classroom', label: '课堂' },
  { key: 'variant', label: '变式' },
  { key: 'report', label: '报告' },
]
const STAGE_INDEX = {
  guiding: 0,
  guided_completed: 1,
  classroom_pending: 1,
  classroom_ready: 1,
  in_classroom: 1,
  classroom_completed: 2,
  practicing: 2,
  completed: 3,
}
const MILESTONE_ZH = {
  guiding: 'AI 正在一步步引导你解这道题',
  guided_completed: '引导完成 · 可以准备你的个性化课堂',
  classroom_pending: '正在为你准备个性化课堂',
  classroom_ready: '课堂已就绪，可以进入学习',
  in_classroom: '课堂进行中',
  classroom_completed: '课堂完成 · 来做一道针对性变式',
  practicing: '变式已就绪，作答后看真实判答',
  completed: '精学已完成 · 查看真实学习报告',
}

function normalizeSnapshot(raw) {
  const d = raw && typeof raw === 'object' ? raw : {}
  return {
    journey_id: String(d.journey_id || ''),
    status: String(d.status || 'active'),
    milestone: String(d.milestone || 'guiding'),
    title: String(d.title || ''),
    classroom_session_id: d.classroom_session_id ? String(d.classroom_session_id) : '',
    classroom_status: d.classroom_status ? String(d.classroom_status) : '',
    can_prepare: !!d.can_prepare,
    can_enter: !!d.can_enter,
    can_complete: !!d.can_complete,
    can_variant: !!d.can_variant,
    can_report: !!d.can_report,
    can_resume: !!d.can_resume,
    can_retry_classroom: !!d.can_retry_classroom,
    reason: d.reason ? String(d.reason) : '',
    learning_profile: d.learning_profile && typeof d.learning_profile === 'object'
      ? d.learning_profile
      : null,
    version: Number(d.version) || 0,
    variant: publicVariant(d.variant),
  }
}

const snapshot = ref(normalizeSnapshot(props.card))
const variant = ref(publicVariant(props.card?.variant))
const attemptResult = ref(null)
const report = ref(null)
const reportOpen = ref(false)
const reportEl = ref(null)
const busy = ref('')
const error = ref('')
const unavailable = ref(false)
const selectedOption = ref(-1)
const freeAnswer = ref('')
const prep = ref({
  active: false,
  stage: 'outline',
  done: 0,
  total: 0,
  ready: false,
  failed: '',
})
let prepStream = null

const PREP_STAGE_ZH = {
  outline: '正在规划课堂结构',
  content: '正在生成课堂页面',
  practice: '正在生成课堂练习',
  quality: '正在校验数学与教材证据',
  ready: '课堂已就绪',
  failed: '课堂生成失败',
}
const prepStageText = computed(() => {
  if (prep.value.failed) return PREP_STAGE_ZH.failed
  if (prep.value.ready) return PREP_STAGE_ZH.ready
  return PREP_STAGE_ZH[prep.value.stage] || '正在准备个性化课堂'
})
const prepPct = computed(() => {
  if (!prep.value.total) return 0
  return Math.max(0, Math.min(100, Math.round((prep.value.done / prep.value.total) * 100)))
})
const showPrep = computed(
  () => !readOnly.value
    && !prep.value.ready
    && (prep.value.active || snapshot.value.classroom_status === 'generating'),
)

function stopPrepStream() {
  if (prepStream) {
    try { prepStream.abort() } catch { /* noop */ }
    prepStream = null
  }
  prep.value.active = false
}

function startPrepStream(sessionId) {
  if (!sessionId) return
  stopPrepStream()
  prep.value = { active: true, stage: 'outline', done: 0, total: 0, ready: false, failed: '' }
  try {
    prepStream = streamClassroomEvents(sessionId, {
      onEvent(event, data) {
        const d = data && typeof data === 'object' ? data : {}
        if (event === 'outlines') {
          prep.value.total = Number(d.slide_count || (Array.isArray(d.outlines) ? d.outlines.length : 0)) || 0
        } else if (event === 'slide') {
          prep.value.stage = 'content'
          prep.value.done = Number(d.completed || 0)
          prep.value.total = Number(d.total || prep.value.total || 0)
        } else if (event === 'status') {
          const status = String(d.status || '')
          if (status === 'failed') {
            prep.value.failed = String(d.error || d.message || '课堂生成失败')
          } else if (status === 'ready') {
            prep.value.stage = 'quality'
            if (String(d.stage || '') === 'practice') prep.value.stage = 'practice'
          } else if (status === 'generating') {
            const stage = String(d.stage || '')
            if (stage === 'content') prep.value.stage = 'content'
            else if (stage === 'outline') prep.value.stage = 'outline'
          }
        }
      },
    })
    prepStream.finished.then((result) => {
      if (result && result.aborted) return
      if (!prep.value.failed) {
        prep.value.ready = true
        refreshSnapshot()
        syncPolling()
      }
    }).catch(() => {
      // SSE 失败不伪造进度：保留轮询，学生仍能看到最终 ready/failed。
    })
  } catch {
    prep.value.active = true
  }
}

const instanceId = ++instanceSeq
// 同步占位：首帧就明确“我是最新卡”，避免 mounted 前闪成只读。
const registeredJourneyId = snapshot.value.journey_id
registerInstance(registeredJourneyId, instanceId)
const readOnly = computed(() => (
  !!snapshot.value.journey_id && latestInstances.get(snapshot.value.journey_id) !== instanceId
))

let pollTimer = null
let pollBusy = false
let disposed = false
let clientAttemptId = ''

const journeyId = computed(() => snapshot.value.journey_id)
const steps = STEPS
const isCompleted = computed(
  () => snapshot.value.milestone === 'completed' || snapshot.value.status === 'completed',
)
const isEnded = computed(
  () => ['exited', 'completed'].includes(snapshot.value.status) || isCompleted.value,
)
const canEnter = computed(
  () => snapshot.value.can_enter && !!snapshot.value.classroom_session_id,
)
const canPause = computed(
  () => snapshot.value.status === 'active' && snapshot.value.milestone !== 'completed',
)
// 已暂停/待复核仍允许显式退出（后端允许 paused→exited；completed/exited 为终态）
const canExit = computed(
  () => ['active', 'paused', 'needs_review'].includes(snapshot.value.status),
)
const stageText = computed(() => {
  if (snapshot.value.status === 'paused') return '精学已暂停（进度已保存）'
  if (snapshot.value.status === 'exited') return '精学已退出'
  if (snapshot.value.status === 'needs_review') return '课堂质量未达交付标准，暂不能进入'
  return MILESTONE_ZH[snapshot.value.milestone] || '知识点精学进行中'
})

// 旧旅程的 title 是“题干前 40 字”，遇到 LaTeX 会截成 raw \frac…。
// 新旅程后端已改为主题标题；旧数据在这里兜底，避免卡片出现 raw LaTeX。
const displayTitle = computed(() => {
  const t = String(snapshot.value.title || '').trim()
  if (!t) return ''
  if (/\\[a-zA-Z]+|\^|_/.test(t)) return '知识点精学 · 本题'
  return t
})
const stageIndex = computed(() => STAGE_INDEX[snapshot.value.milestone] ?? 0)

function stepDone(i) {
  return isCompleted.value || i < stageIndex.value
}
function stepCurrent(i) {
  return !isCompleted.value && i === stageIndex.value
}

const REASON_RULES = [
  [/classroom_status=generating/, () => '课堂正在后台生成，完成后会自动更新'],
  [/classroom_status=failed/, () => '课堂生成失败，可回到对话重试'],
  [/classroom_status=/, () => '课堂还在准备中，请稍候'],
  [/no_slides|missing_slide|slide_count_mismatch/, () => '课堂内容还不完整，暂不能交付'],
  [/failed_pages:(\d+)/, (m) => `有 ${m[1]} 页未通过数学校验，暂不能交付`],
  [/verification_failed/, () => '课堂未通过质量校验，暂不能交付'],
  [/classroom_failed/, () => '课堂生成中断，可稍后重试'],
]
const CJK_RE = /[一-鿿]/
const reasonText = computed(() => {
  const reason = snapshot.value.reason
  if (!reason) return ''
  for (const [re, zh] of REASON_RULES) {
    const m = reason.match(re)
    if (m) return zh(m)
  }
  // 本地/后端写入的中文 reason 直接展示（如 onPrepare 的“课堂正在后台生成…”），
  // 不再落到“状态更新中”让用户误以为卡住了。
  if (CJK_RE.test(reason)) return reason
  return '状态更新中，请稍后刷新'
})

const verdictText = computed(() => {
  const v = attemptResult.value?.verdict
  return {
    correct: '回答正确',
    wrong: '回答有误',
    partial: '部分正确',
    pending_review: '已提交，等待复核',
  }[v] || '已提交'
})
function verdictZh(v) {
  return {
    correct: '正确',
    wrong: '错误',
    partial: '部分正确',
    pending_review: '待复核',
  }[v] || '未判定'
}
const canSubmit = computed(() => {
  if (!variant.value || attemptResult.value || busy.value) return false
  // 与后端一致：只有 active + practicing 才能作答（暂停/完成/课堂阶段服务端 409）
  if (snapshot.value.status !== 'active' || snapshot.value.milestone !== 'practicing') return false
  if (variant.value.options.length) return selectedOption.value >= 0
  return freeAnswer.value.trim().length > 0
})

function optionKey(oi) {
  return 'ABCDEF'[oi] || String(oi + 1)
}
function selectOption(oi) {
  if (attemptResult.value || busy.value === 'submit') return
  selectedOption.value = oi
}

/** 报告是某时刻的快照：旅程版本推进后必须失效，重新打开时重新请求。 */
function invalidateReport() {
  report.value = null
  reportOpen.value = false
}

function applySnapshot(raw) {
  const next = normalizeSnapshot(raw)
  if (!next.journey_id) next.journey_id = journeyId.value
  const versionChanged = next.version !== snapshot.value.version
  snapshot.value = next
  if (!variant.value && next.variant) variant.value = next.variant
  // 真实状态推进（版本变化）后清空报告缓存，避免展示过期结论。
  if (versionChanged) invalidateReport()
  if (next.classroom_session_id && next.classroom_status === 'generating') {
    if (!prep.value.active) startPrepStream(next.classroom_session_id)
  } else if (next.classroom_status) {
    stopPrepStream()
    if (next.classroom_status === 'ready') prep.value.ready = true
  }
  syncPolling()
}

async function refreshSnapshot() {
  if (disposed || readOnly.value || !journeyId.value || pollBusy || unavailable.value) return
  pollBusy = true
  try {
    const data = await journeyApi.get(journeyId.value)
    if (!disposed && data) applySnapshot(data)
  } catch (e) {
    // 404/403：旅程已不存在或不属于当前用户——停止轮询并如实显示“旅程不可用”，
    // 不继续用陈旧快照伪装可操作。
    if (e?.status === 404 || e?.status === 403) {
      unavailable.value = true
      stopPolling()
    }
    // 其它轮询失败保留旧快照：不猜测状态、不伪造完成
  } finally {
    pollBusy = false
  }
}

function shouldPoll() {
  return !!journeyId.value
    && !readOnly.value
    && !unavailable.value
    && !TERMINAL_STATUSES.has(snapshot.value.status)
    && !TERMINAL_MILESTONES.has(snapshot.value.milestone)
}
function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}
function syncPolling() {
  if (shouldPoll() && !pollTimer) pollTimer = setInterval(refreshSnapshot, POLL_MS)
  else if (!shouldPoll()) stopPolling()
}
// registry 变化：新卡挂载→旧卡变只读并立即停止轮询（不再写同一旅程）；
// 最新卡卸载→旧卡重新认领，立即同步一次快照并恢复轮询（review-findings-2 #8）。
watch(readOnly, (ro) => {
  if (disposed) return
  if (ro) {
    stopPolling()
    return
  }
  void refreshSnapshot()
  syncPolling()
})

async function runAction(kind, fn) {
  if (busy.value) return
  busy.value = kind
  error.value = ''
  try {
    await fn()
  } catch (e) {
    error.value = e?.message || '操作失败，请稍后重试'
  } finally {
    busy.value = ''
  }
}

function onPrepare() {
  runAction('prepare', async () => {
    const data = await journeyApi.prepareClassroom(journeyId.value)
    const sessionId = String(data?.session_id || data?.sessionId || '')
    if (sessionId) {
      snapshot.value = {
        ...snapshot.value,
        classroom_session_id: sessionId,
        classroom_status: 'generating',
        can_prepare: false,
        reason: '课堂正在后台生成，完成后会自动更新',
      }
    }
    invalidateReport()
    emit('prepare', { journeyId: journeyId.value, sessionId })
    if (sessionId) startPrepStream(sessionId)
    await refreshSnapshot()
    syncPolling()
  })
}

function onEnter() {
  const sessionId = snapshot.value.classroom_session_id
  if (!sessionId) {
    error.value = '课堂还未准备好'
    return
  }
  const returnPath = props.conversationId ? `/dialog/${props.conversationId}` : '/dialog'
  const url = `/dual/${encodeURIComponent(sessionId)}`
    + `?journey_id=${encodeURIComponent(journeyId.value)}`
    + `&return=${encodeURIComponent(returnPath)}`
  emit('enter', { journeyId: journeyId.value, sessionId, url })
  router.push(url)
}

function onComplete() {
  const sessionId = snapshot.value.classroom_session_id
  if (!sessionId) return
  runAction('complete', async () => {
    const data = await journeyApi.completeClassroom(sessionId)
    const completedAt = data?.classroom_completed_at || data?.completed_at || ''
    invalidateReport()
    emit('complete', { sessionId, completedAt })
    await refreshSnapshot()
  })
}

function onVariant() {
  runAction('variant', async () => {
    const data = await journeyApi.variant(journeyId.value)
    const next = publicVariant(data)
    if (!next) throw new Error('变式生成失败，请稍后重试')
    variant.value = next
    selectedOption.value = -1
    freeAnswer.value = ''
    attemptResult.value = null
    clientAttemptId = ''
    invalidateReport()
    emit('variant', { journeyId: journeyId.value, variant: next })
    await refreshSnapshot()
  })
}

function currentAnswer() {
  if (variant.value?.options?.length) return optionKey(selectedOption.value)
  return freeAnswer.value.trim()
}

function onSubmit() {
  if (!canSubmit.value) return
  if (!clientAttemptId) clientAttemptId = uuid()
  const answer = currentAnswer()
  runAction('submit', async () => {
    const data = await journeyApi.attempt(journeyId.value, {
      answer,
      client_attempt_id: clientAttemptId,
    })
    attemptResult.value = {
      verdict: String(data?.verdict || ''),
      score: data?.score ?? null,
      method: String(data?.method || ''),
      explanation: String(data?.explanation || ''),
      errorRecorded: !!data?.error_recorded,
    }
    invalidateReport()
    emit('submit', { journeyId: journeyId.value, ...attemptResult.value, answer })
    await refreshSnapshot()
  })
}

async function revealReport() {
  await nextTick()
  if (typeof reportEl.value?.scrollIntoView === 'function') {
    reportEl.value.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }
}

function onReport() {
  if (reportOpen.value && report.value) {
    reportOpen.value = false
    return
  }
  if (report.value) {
    reportOpen.value = true
    void revealReport()
    return
  }
  runAction('report', async () => {
    const data = await journeyApi.report(journeyId.value)
    report.value = data && typeof data === 'object' ? data : null
    reportOpen.value = !!report.value
    void revealReport()
    emit('report', { journeyId: journeyId.value, report: report.value })
  })
}

function onPause() {
  runAction('pause', async () => {
    const data = await journeyApi.pause(journeyId.value)
    if (data) applySnapshot(data)
    emit('pause', { journeyId: journeyId.value })
  })
}

function onResume() {
  runAction('resume', async () => {
    const data = await journeyApi.resume(journeyId.value)
    if (data) applySnapshot(data)
    emit('resume', { journeyId: journeyId.value })
  })
}

function onRetryClassroom() {
  runAction('retry', async () => {
    const data = await journeyApi.retryClassroom(journeyId.value)
    if (data) applySnapshot(data)
    emit('retryClassroom', { journeyId: journeyId.value })
  })
}

function onExit() {
  runAction('exit', async () => {
    const data = await journeyApi.exit(journeyId.value)
    if (data) applySnapshot(data)
    emit('exit', { journeyId: journeyId.value })
  })
}

onMounted(() => {
  // 只有最新实例轮询；旧卡（历史消息重复卡）保持只读摘要，不发请求。
  if (!readOnly.value) {
    refreshSnapshot()
    syncPolling()
    if (
      snapshot.value.classroom_session_id
      && snapshot.value.classroom_status === 'generating'
    ) {
      startPrepStream(snapshot.value.classroom_session_id)
    }
  }
})
onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  stopPrepStream()
  // 释放 registry：最新卡卸载时把 latest 交接给仍挂载的旧卡（没有则清空）。
  releaseInstance(registeredJourneyId, instanceId)
})
</script>

<style scoped>
.journey-card {
  margin-top: 12px;
  padding: 16px 18px 15px;
  border: 1px solid #e3e8f8;
  border-radius: 16px;
  background:
    radial-gradient(120% 90% at 100% 0%, rgba(6, 182, 212, 0.08) 0%, transparent 58%),
    linear-gradient(180deg, #ffffff 0%, #fafbff 100%);
  box-shadow: 0 8px 22px rgba(79, 70, 229, 0.07);
}
.journey-card.is-done {
  border-color: rgba(5, 150, 105, 0.28);
  background:
    radial-gradient(120% 90% at 100% 0%, rgba(16, 185, 129, 0.09) 0%, transparent 58%),
    linear-gradient(180deg, #ffffff 0%, #f8fdf9 100%);
}
.journey-card.is-paused {
  border-color: #e5e7eb;
  background: #fbfbfc;
}
.journey-card.is-readonly {
  border-style: dashed;
  box-shadow: none;
  opacity: 0.86;
}
.jc-readonly-note {
  margin-top: 10px;
  font-size: 12px;
  color: #667085;
}
.jc-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.jc-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 999px;
  background: linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%);
  color: #fff;
  font-size: 11.5px;
  font-weight: 800;
  letter-spacing: 0.02em;
  box-shadow: 0 3px 10px rgba(79, 70, 229, 0.24);
}
.jc-stage {
  font-size: 13px;
  font-weight: 700;
  color: #312e81;
}
.journey-card.is-paused .jc-stage,
.journey-card.is-done .jc-stage {
  color: #475467;
}

.jc-profile {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  font-size: 11.5px;
  color: #475467;
}
.jc-profile-badge {
  padding: 2px 8px;
  border-radius: 999px;
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #047857;
  font-weight: 800;
}
.jc-profile-item {
  padding: 2px 8px;
  border-radius: 999px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-weight: 600;
}
.jc-profile-item.is-weak {
  background: #fff7ed;
  border-color: #fed7aa;
  color: #9a3412;
}

.jc-title {
  margin-top: 9px;
  font-size: 14.5px;
  font-weight: 700;
  color: #1f2937;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.jc-track {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
}
.jc-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px 4px 8px;
  border-radius: 999px;
  background: #f1f3fa;
  color: #98a2b3;
  font-size: 11.5px;
  font-weight: 700;
}
.jc-step:not(:last-child)::after {
  content: '›';
  margin-left: 2px;
  color: #c4c9d6;
  font-weight: 800;
}
.jc-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #cbd2e1;
  flex: 0 0 auto;
}
.jc-step.current {
  background: #eef2ff;
  color: #4f46e5;
  box-shadow: inset 0 0 0 1px rgba(79, 70, 229, 0.18);
}
.jc-step.current .jc-dot {
  background: #4f46e5;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.14);
}
.jc-step.done {
  background: #ecfdf5;
  color: #047857;
}
.jc-step.done .jc-dot {
  background: #10b981;
}

.jc-prep {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-top: 12px;
  padding: 12px 13px;
  border-radius: 12px;
  border: 1px solid #dbe4ff;
  background: linear-gradient(135deg, #f5f7ff 0%, #f0fdfa 100%);
}
.jc-prep-anim {
  position: relative;
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
}
.jc-prep-ring {
  position: absolute;
  inset: 0;
  border-radius: 50%;
  border: 3px solid rgba(79, 70, 229, 0.16);
  border-top-color: #4f46e5;
  animation: jc-spin 0.9s linear infinite;
}
.jc-prep-orb {
  position: absolute;
  inset: 11px;
  border-radius: 50%;
  background: #06b6d4;
  animation: jc-pulse 1.5s ease-in-out infinite;
}
.jc-prep-main { flex: 1; min-width: 0; }
.jc-prep-title {
  font-size: 12.5px;
  font-weight: 800;
  color: #312e81;
}
.jc-prep-sub {
  margin-top: 3px;
  font-size: 11.5px;
  color: #64748b;
}
.jc-prep-bar {
  margin-top: 7px;
  height: 6px;
  border-radius: 999px;
  background: #e0e7ff;
  overflow: hidden;
}
.jc-prep-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #4f46e5, #06b6d4);
  transition: width 0.35s ease;
}
@keyframes jc-spin { to { transform: rotate(360deg); } }
@keyframes jc-pulse {
  0%, 100% { transform: scale(0.85); opacity: 0.7; }
  50% { transform: scale(1.15); opacity: 1; }
}

.jc-reason {
  margin-top: 10px;
  padding: 8px 11px;
  border-radius: 10px;
  background: #fffbeb;
  border: 1px solid rgba(245, 158, 11, 0.28);
  color: #92400e;
  font-size: 12.5px;
  line-height: 1.6;
}
.jc-error {
  margin-top: 10px;
  padding: 8px 11px;
  border-radius: 10px;
  background: #fef2f2;
  border: 1px solid rgba(239, 68, 68, 0.24);
  color: #b91c1c;
  font-size: 12.5px;
  line-height: 1.6;
}
.jc-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}
.jc-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 34px;
  padding: 0 15px;
  border-radius: 12px;
  border: 1px solid #d6dcf1;
  background: #fff;
  color: #4338ca;
  font-family: var(--font, inherit);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.16s ease;
}
.jc-btn:hover:not(:disabled) {
  border-color: #a5b4fc;
  background: #f5f7ff;
  transform: translateY(-1px);
}
.jc-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
  transform: none;
}
.jc-btn.primary {
  border: none;
  background: linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%);
  color: #fff;
  box-shadow: 0 4px 14px rgba(79, 70, 229, 0.26);
}
.jc-btn.primary:hover:not(:disabled) {
  background: linear-gradient(135deg, #4338ca 0%, #0891b2 100%);
}
.jc-btn.ghost {
  border-color: transparent;
  background: transparent;
  color: #667085;
}
.jc-btn.ghost:hover:not(:disabled) {
  background: #f2f4f7;
  border-color: #e4e7ec;
}
.jc-practice {
  margin-top: 14px;
  padding: 13px 14px 12px;
  border-radius: 14px;
  border: 1px solid #e5e9f8;
  background: #fff;
}
.jc-practice-label {
  font-size: 11.5px;
  font-weight: 800;
  color: #0891b2;
  letter-spacing: 0.02em;
  margin-bottom: 8px;
}
.jc-stem {
  font-size: 14px;
  line-height: 1.75;
  color: #1f2937;
}
.jc-variant-source {
  margin-left: 8px;
  font-size: 11px;
  font-weight: 600;
  color: #64748b;
}
.jc-variant-figures {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 8px 0 4px;
}
.jc-variant-figures img {
  max-width: 100%;
  max-height: 220px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}
.jc-options {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-top: 10px;
}
.jc-option {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid #e4e7f2;
  border-radius: 12px;
  background: #fff;
  color: #1f2937;
  font: inherit;
  font-size: 13.5px;
  line-height: 1.6;
  text-align: left;
  cursor: pointer;
  transition: all 0.15s ease;
}
.jc-option:hover:not(:disabled) {
  border-color: #a5b4fc;
  background: #f8f9ff;
}
.jc-option.picked {
  border-color: #4f46e5;
  background: #eef2ff;
  box-shadow: inset 0 0 0 1px rgba(79, 70, 229, 0.16);
}
.jc-option.disabled {
  cursor: default;
  opacity: 0.78;
}
.jc-option:disabled {
  cursor: default;
}
.jc-option-key {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  border-radius: 7px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 800;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 1px;
}
.jc-option.picked .jc-option-key {
  background: #4f46e5;
  color: #fff;
}
.jc-option-body {
  flex: 1 1 auto;
  min-width: 0;
}
.jc-free {
  width: 100%;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid #e4e7f2;
  border-radius: 12px;
  outline: none;
  resize: vertical;
  font-family: var(--font, inherit);
  font-size: 13.5px;
  line-height: 1.6;
  color: #1f2937;
  background: #fff;
}
.jc-free:focus {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.08);
}
.jc-submit-row {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  margin-top: 10px;
}
.jc-practice-note {
  font-size: 12px;
  font-weight: 600;
  color: #047857;
}
.jc-result {
  margin-top: 12px;
  padding: 11px 13px;
  border-radius: 12px;
  border: 1px solid #e4e7f2;
  background: #fbfcff;
}
.jc-result.correct {
  border-color: rgba(5, 150, 105, 0.3);
  background: #ecfdf5;
}
.jc-result.wrong {
  border-color: rgba(217, 119, 6, 0.32);
  background: #fffbeb;
}
.jc-result-head {
  font-size: 13.5px;
  font-weight: 800;
  color: #1f2937;
}
.jc-result.correct .jc-result-head {
  color: #047857;
}
.jc-result.wrong .jc-result-head {
  color: #b45309;
}
.jc-result-exp {
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.7;
  color: #344054;
}
.jc-result-note {
  margin-top: 7px;
  font-size: 11.5px;
  font-weight: 700;
  color: #b45309;
}

.jc-summary {
  margin-bottom: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px dashed #dbe4ff;
  background: #f8fafc;
}
.jc-summary-title {
  font-size: 12px;
  font-weight: 800;
  color: #312e81;
  margin-bottom: 6px;
}
.jc-summary-problem {
  font-size: 12.5px;
  line-height: 1.7;
  color: #344054;
}
.jc-summary-line {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 6px;
  font-size: 12.5px;
  color: #475467;
}
.jc-summary-line .jc-report-label { flex: 0 0 auto; }
.jc-summary-line .jc-report-state { margin-left: 0; flex: 1; color: #475467; }
.jc-summary-milestones {
  margin-top: 8px;
  font-size: 12.5px;
  color: #475467;
}
.jc-summary-milestones ol {
  margin: 5px 0 0 18px;
  padding: 0;
}
.jc-summary-milestones li {
  margin: 2px 0;
  line-height: 1.6;
}
.jc-summary-mstate {
  margin-left: 8px;
  font-size: 11px;
  color: #98a2b3;
}
.jc-summary-kps {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 8px;
}
.jc-kp-chip {
  padding: 1px 8px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  font-weight: 700;
}

.jc-report {
  margin-top: 14px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid #e5e9f8;
  background: #fff;
}
.jc-report-title {
  font-size: 12.5px;
  font-weight: 800;
  color: #312e81;
  margin-bottom: 8px;
}
.jc-report-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  font-size: 12.5px;
  color: #475467;
}
.jc-report-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #cbd2e1;
}
.jc-report-dot.done {
  background: #10b981;
}
.jc-report-label {
  font-weight: 600;
}
.jc-report-state {
  margin-left: auto;
  font-size: 11.5px;
  color: #98a2b3;
}
.jc-report-attempt {
  margin-top: 6px;
  font-size: 12.5px;
  font-weight: 700;
  color: #1f2937;
}
.jc-caveat {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #eaecf0;
  font-size: 11.5px;
  line-height: 1.65;
  color: #667085;
}
@media (max-width: 640px) {
  .journey-card {
    padding: 14px 13px 13px;
    border-radius: 14px;
  }
  .jc-track {
    flex-wrap: wrap;
  }
  .jc-actions .jc-btn {
    flex: 1 1 auto;
  }
}
@media (prefers-reduced-motion: reduce) {
  .jc-btn,
  .jc-option {
    transition: none;
  }
}
</style>
