<template>
  <section class="rw-edu-view" data-edu-view="analysis">
    <header class="rw-edu-view__head">
      <div>
        <p class="rw-edu-eyebrow">ANALYSIS</p>
        <h1 class="rw-edu-view__title">数据分析</h1>
        <p class="rw-edu-view__sub">
          选择共享快照与分析类型，结果只来自聚合数据的确定性计算。
        </p>
      </div>
    </header>

    <!-- 错误先于 insufficient / 空态：请求失败不能伪装成「样本不足」 -->
    <div v-if="store.error" class="rw-edu-state rw-edu-state--error" data-edu-error role="alert">
      <div>
        <b>分析暂时不可用</b>
        <p>{{ store.error.message }}</p>
      </div>
      <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">重试</button>
    </div>

    <div v-else-if="booting || !store.loaded" class="rw-edu-loading" role="status" aria-live="polite">
      正在读取研究数据…
    </div>

    <EducationEmpty
      v-else-if="store.insufficient || !current"
      title="样本不足，先积累数据"
      description="当前项目还没有可用的匿名聚合快照，无法运行分析。"
    >
      <template #action>
        <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="emit('navigate', 'datasets')">
          查看研究数据集
        </button>
      </template>
    </EducationEmpty>

    <template v-else>
      <!-- 分析构建器：数据集 / 类型 / 年级 / 时间 -->
      <div class="rw-edu-card rw-analysis__builder" :class="{ 'is-running': running }">
        <label class="rw-analysis__field">
          <span>数据集</span>
          <select
            data-test="dataset-select"
            :value="current.id"
            :disabled="running"
            @change="onDatasetChange"
          >
            <option v-for="ds in readyDatasets" :key="ds.id" :value="ds.id">
              {{ ds.name }} · {{ ds.sample_size.toLocaleString('zh-CN') }} 学生
            </option>
          </select>
        </label>

        <div class="rw-analysis__kinds" role="group" aria-label="分析类型">
          <button
            v-for="option in KIND_OPTIONS"
            :key="option.kind"
            type="button"
            class="rw-analysis__kind"
            :class="{ 'is-active': kind === option.kind }"
            :data-test="`kind-${option.kind}`"
            :aria-pressed="kind === option.kind"
            :disabled="running"
            @click="kind = option.kind"
          >
            {{ option.label }}
          </button>
        </div>

        <label class="rw-analysis__field" title="v1 暂未使用年级筛选">
          <span>年级</span>
          <select v-model="grade" data-test="grade-select" disabled>
            <option v-for="option in GRADE_OPTIONS" :key="option" :value="option">{{ option }}</option>
          </select>
        </label>

        <label class="rw-analysis__field" title="v1 暂未使用时间筛选">
          <span>时间</span>
          <select v-model="timeWindow" data-test="window-select" disabled>
            <option v-for="option in WINDOW_OPTIONS" :key="option" :value="option">{{ option }}</option>
          </select>
        </label>

        <span class="rw-analysis__note">v1 暂未使用年级 / 时间筛选；分析基于当前快照全量聚合。</span>

        <button
          type="button"
          class="rw-edu-btn rw-edu-btn--primary"
          data-test="run-analysis"
          :disabled="running"
          @click="run"
        >
          {{ running ? '分析中…' : '运行分析' }}
        </button>
      </div>

      <div class="rw-analysis__layout">
        <!-- 结果卡：图表只来自 analysis.result.series -->
        <section class="rw-edu-card rw-analysis__result">
          <div class="rw-edu-card__head">
            <h3>分析结果</h3>
            <span v-if="selectedAnalysis" class="rw-edu-card__hint" data-test="result-dataset">
              {{ kindLabel(resultKind) }} · {{ selectedAnalysisDataset?.name || '数据集未标注' }}
            </span>
            <button
              v-if="canSaveFinding"
              type="button"
              class="rw-edu-btn rw-edu-btn--ghost rw-analysis__save"
              data-test="save-finding"
              :disabled="savingFinding"
              @click="saveFinding"
            >
              {{ savingFinding ? '保存中…' : '保存为发现' }}
            </button>
            <span v-if="findingSaved" class="rw-analysis__saved" data-test="finding-saved">
              已保存为发现
            </span>
            <button
              type="button"
              class="rw-edu-btn rw-edu-btn--ghost rw-analysis__interpret"
              data-test="interpret"
              :disabled="!canInterpret"
              @click="interpret"
            >
              {{ agent.chatPending ? '已发送，等待 Agent…' : '让 Agent 解读' }}
            </button>
          </div>
          <div class="rw-edu-card__body">
            <p v-if="saveError" class="rw-analysis__save-error" data-test="save-finding-error" role="alert">
              {{ saveError }}
            </p>
            <div v-if="running" class="rw-analysis__running" data-test="analysis-running" role="status">
              正在基于当前快照生成分析…
            </div>

            <EducationEmpty
              v-else-if="resultInsufficient"
              title="样本不足，未形成结论"
              description="当前分析没有满足最小样本要求的条目；不输出结论，也不渲染空图。"
            >
              <template #action>
                <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="emit('navigate', 'datasets')">
                  查看研究数据集
                </button>
              </template>
            </EducationEmpty>

            <EducationEmpty
              v-else-if="!result"
              title="还没有分析结果"
              description="选择数据集、分析类型后点击「运行分析」，结果只来自当前快照的聚合数据。"
            />

            <template v-else>
              <p class="rw-analysis__summary">{{ result.summary }}</p>

              <MasteryBars v-if="resultKind === 'mastery'" :series="series" />
              <ErrorDonut v-else-if="resultKind === 'errors'" :series="series" />
              <TrendChart v-else-if="resultKind === 'trend'" :series="series" />
              <GapList v-else-if="resultKind === 'gaps'" :series="series" />

              <ul v-if="limitations.length" class="rw-analysis__limits">
                <li v-for="item in limitations" :key="item">{{ item }}</li>
              </ul>
            </template>
          </div>
        </section>

        <!-- 分析记录：真实 created_at / status -->
        <section v-if="sortedAnalyses.length" class="rw-edu-card rw-analysis__history">
          <div class="rw-edu-card__head">
            <h3>分析记录</h3>
            <span class="rw-edu-card__hint">{{ sortedAnalyses.length }} 次</span>
          </div>
          <div class="rw-edu-card__body rw-analysis__history-body">
            <button
              v-for="item in sortedAnalyses"
              :key="item.id"
              type="button"
              class="rw-analysis__history-row"
              :class="{ 'is-active': selectedAnalysis && item.id === selectedAnalysis.id }"
              data-test="analysis-row"
              @click="selectAnalysis(item)"
            >
              <span class="rw-analysis__history-main">
                <b>{{ kindLabel(asKind(item.result.kind) || item.kind) }}</b>
                <span>{{ item.result.summary }}</span>
              </span>
              <small class="rw-analysis__dataset" data-test="history-dataset">
                {{ datasetForAnalysis(item)?.name || '数据集未标注' }}
              </small>
              <small>{{ fmtDate(item.created_at) }}</small>
              <span class="rw-analysis__pill" :class="item.status === 'ok' ? 'is-ok' : 'is-warning'">
                {{ item.status === 'ok' ? '已完成' : '样本不足' }}
              </span>
            </button>
          </div>
        </section>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
/**
 * 教育科研 · 数据分析（Task 10）。
 *
 * 数据链：共享 `useEducationStore().currentDataset` → `createAnalysis`
 * → `analysis.result.series` → 对应图表组件。纪律：
 *  - `result.status === 'insufficient'` 或 `store.insufficient` 只显示诚实空态，不画空图；
 *  - 错误先于 insufficient / 空态；
 *  - 「让 Agent 解读」复用 `useRwAgentStore().ask()`（其内部调用既有
 *    `postChatMessage`），消息只含分析类型、样本量与聚合摘要，不含学生标识或原文；
 *  - 图例 / 样本量 / 局限全部来自后端返回，不补默认数值。
 */
import { computed, onMounted, ref, watch } from 'vue'
import EducationEmpty from './components/EducationEmpty.vue'
import MasteryBars from './components/MasteryBars.vue'
import ErrorDonut from './components/ErrorDonut.vue'
import TrendChart from './components/TrendChart.vue'
import GapList from './components/GapList.vue'
import { useEducationStore } from '../stores/education'
import { useRwAgentStore } from '../stores/agent'
import type { EduAnalysis, EduAnalysisKind, EduDataset } from '../api/types'
import type { EducationSection } from './EducationSidebar.vue'

const KIND_OPTIONS: { kind: EduAnalysisKind; label: string }[] = [
  { kind: 'gaps', label: '前置缺口' },
  { kind: 'mastery', label: '掌握度' },
  { kind: 'errors', label: '错因分布' },
  { kind: 'trend', label: '学习轨迹' },
]

const GRADE_OPTIONS = ['全部年级', '高一', '高二', '高三']
const WINDOW_OPTIONS = ['最近 12 周', '最近 30 天', '本学期']

const props = withDefaults(
  defineProps<{
    projectId: string
    /** 工作区壳层统一加载时传 false，避免重复请求。 */
    autoLoad?: boolean
  }>(),
  { autoLoad: true },
)

const emit = defineEmits<{ (e: 'navigate', section: EducationSection): void }>()

const store = useEducationStore()
const agent = useRwAgentStore()

const booting = ref(false)
const running = ref(false)
const kind = ref<EduAnalysisKind>('mastery')
const grade = ref('全部年级')
const timeWindow = ref('最近 12 周')
const selectedAnalysisId = ref<string | null>(null)
const savingFinding = ref(false)
const findingSaved = ref(false)
const saveError = ref('')

const current = computed(() => store.currentDataset)
const readyDatasets = computed(() => store.readyDatasets)

const sortedAnalyses = computed(() =>
  [...store.analyses].sort((a, b) =>
    String(b.created_at || '').localeCompare(String(a.created_at || '')),
  ),
)

/** 选中项失效时回落到最新一次分析；保留“最近结果”可读。 */
watch(
  sortedAnalyses,
  (items) => {
    if (!items.some((item) => item.id === selectedAnalysisId.value)) {
      selectedAnalysisId.value = items[0]?.id ?? null
    }
  },
  { immediate: true },
)

const selectedAnalysis = computed<EduAnalysis | null>(
  () =>
    sortedAnalyses.value.find((item) => item.id === selectedAnalysisId.value) ??
    sortedAnalyses.value[0] ??
    null,
)

const result = computed(() => selectedAnalysis.value?.result ?? null)
const resultKind = computed<EduAnalysisKind | null>(
  () => asKind(result.value?.kind) ?? selectedAnalysis.value?.kind ?? null,
)

/** 切换分析后清掉上一份结果的保存反馈，避免串到另一条结论上。 */
watch(selectedAnalysis, () => {
  findingSaved.value = false
  saveError.value = ''
})

/**
 * 分析所属数据集：按 `analysis.dataset_id` 解析，绝不把 dataset B 的结果标成
 * 当前 dataset A 的名称 / 样本量；只有内存中找不到该数据集时才回落到 current。
 */
function datasetForAnalysis(item: EduAnalysis | null) {
  const id = item?.dataset_id
  if (id) {
    const found = store.datasets.find((ds) => ds.id === id)
    if (found) return found
  }
  return current.value
}

const selectedAnalysisDataset = computed(() => datasetForAnalysis(selectedAnalysis.value))

/**
 * 保存发现时**严格**按 `analysis.dataset_id` 解析数据集，绝不回落到 currentDataset。
 * 解析不到就不允许保存，避免把别的快照样本量 / 时间窗写进证据。
 */
const saveDataset = computed<EduDataset | null>(() => {
  const id = selectedAnalysis.value?.dataset_id
  if (!id) return null
  return store.datasets.find((ds) => ds.id === id) ?? null
})

const series = computed<Array<Record<string, unknown>>>(() =>
  Array.isArray(result.value?.series) ? result.value.series : [],
)
const limitations = computed<string[]>(() =>
  Array.isArray(result.value?.limitations) ? result.value.limitations : [],
)
const resultInsufficient = computed(
  () => result.value?.status === 'insufficient' || selectedAnalysis.value?.status === 'insufficient',
)
const canInterpret = computed(
  () =>
    !!selectedAnalysis.value &&
    !!selectedAnalysisDataset.value &&
    !resultInsufficient.value &&
    !agent.chatPending,
)

/**
 * 只有真实成功（`result.status === 'ok'`）且能解析到**该分析自己的**数据集时
 * 才能沉淀为发现；insufficient / 空结果 / 数据集缺失都不出现该动作。
 */
const canSaveFinding = computed(
  () =>
    !!selectedAnalysis.value &&
    !!result.value &&
    result.value.status === 'ok' &&
    !!saveDataset.value,
)

function asKind(value: unknown): EduAnalysisKind | null {
  return value === 'gaps' || value === 'mastery' || value === 'errors' || value === 'trend'
    ? value
    : null
}

function kindLabel(value: EduAnalysisKind | null): string {
  const found = KIND_OPTIONS.find((option) => option.kind === value)
  return found?.label ?? '分析'
}

function fmtDate(value: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function onDatasetChange(event: Event): void {
  const value = (event.target as HTMLSelectElement | null)?.value
  if (value) store.selectDataset(value)
}

function selectAnalysis(item: EduAnalysis): void {
  selectedAnalysisId.value = item.id
  const nextKind = asKind(item.result.kind) ?? item.kind
  if (nextKind) kind.value = nextKind
}

async function run(): Promise<void> {
  if (running.value || !current.value) return
  running.value = true
  // grade / time 在 Task 3 v1 引擎中不参与计算；参数仍按契约持久化，但 UI 已标注未使用。
  const params: Record<string, unknown> = { window: timeWindow.value }
  if (grade.value !== '全部年级') params.grade = grade.value

  const created = await store.runAnalysis(props.projectId, {
    dataset_id: current.value.id,
    kind: kind.value,
    params,
  })
  running.value = false
  if (created) selectedAnalysisId.value = created.id
}

/**
 * 保存为发现：只把这次分析的真实字段沉淀到 8300，不重新计算、不补默认值。
 * 证据中的 dataset_id 必须取**该分析自己的** dataset_id，样本量取对应快照。
 */
async function saveFinding(): Promise<void> {
  const analysis = selectedAnalysis.value
  const res = result.value
  const dataset = saveDataset.value
  if (
    !props.projectId ||
    !analysis ||
    !res ||
    res.status !== 'ok' ||
    !dataset ||
    savingFinding.value
  ) {
    return
  }

  savingFinding.value = true
  findingSaved.value = false
  saveError.value = ''

  const created = await store.createFinding(props.projectId, {
    analysis_id: analysis.id,
    title: `${kindLabel(resultKind.value)} · ${dataset.name}`,
    claim: res.summary,
    // FindingsView 只渲染 analysis_id / metric / value；结构化字段同时保留，
    // 保证证据在现有成果视图中可见，而不是退化成「证据引用」。
    evidence: [
      {
        analysis_id: analysis.id,
        dataset_id: dataset.id,
        sample_size: dataset.sample_size,
        kind: resultKind.value,
        summary: res.summary,
        metric: 'sample_size',
        value: dataset.sample_size,
      },
      {
        analysis_id: analysis.id,
        dataset_id: dataset.id,
        metric: 'dataset',
        value: dataset.name,
      },
    ],
    applicability: `${dataset.name} · ${fmtDate(dataset.window_start)}—${fmtDate(dataset.window_end)}`,
    suggestions: Array.isArray(res.findings) ? res.findings : [],
    limitations: Array.isArray(res.limitations) ? res.limitations : [],
  })

  savingFinding.value = false
  if (!created) {
    // 失败在结果卡内就地展示；清掉全局错误，避免整页错误卡覆盖分析现场。
    saveError.value = store.error?.message || '保存失败，请稍后重试'
    store.error = null
    return
  }

  findingSaved.value = true
  emit('navigate', 'findings')
}

/**
 * 让 Agent 解读：复用既有会话通道（agent.ask → postChatMessage），回复进入现有线程。
 * 数据集 / 样本量必须取自**该分析自己的 dataset_id**，而不是当前选择；
 * 消息只带 kind、样本量与聚合摘要，禁止学生标识 / 作答原文。
 */
async function interpret(): Promise<void> {
  const analysis = selectedAnalysis.value
  const dataset = selectedAnalysisDataset.value
  if (!analysis || !dataset || !canInterpret.value) return

  const typeCode = analysis.result.kind || analysis.kind
  const message = [
    `请解读这次教育科研分析：类型 ${typeCode}（${kindLabel(resultKind.value)}）`,
    `数据集《${dataset.name}》`,
    `样本量 N=${dataset.sample_size}`,
    `分析摘要：${analysis.result.summary}`,
  ].join('；')
  await agent.ask(props.projectId, message)
}

/**
 * 进入视图 / 切项目时的加载顺序：**先恢复 datasets，再加载 analyses**。
 * 否则 datasets 加载失败被 analyses 的成功响应清掉 error 后，`loaded=false`
 * 会让视图永久停在 loading（重试也无出口）。
 */
async function boot(pid: string): Promise<void> {
  booting.value = true
  // 同项目已加载则复用；切项目（activeProjectId 不同）必须重拉，防止旧 loaded=true
  // 让 loadAnalyses 的 beginProject 清空 datasets 后停在永久 loading。
  if (!store.loaded || store.activeProjectId !== pid) await store.loadDatasets(pid)
  if (store.loaded) await store.loadAnalyses(pid)
  booting.value = false
}

async function reload(): Promise<void> {
  if (!props.projectId) return
  await boot(props.projectId)
}

onMounted(() => {
  if (!props.autoLoad || !props.projectId) return
  void boot(props.projectId)
})

watch(
  () => props.projectId,
  (pid) => {
    if (!props.autoLoad || !pid) return
    void boot(pid)
  },
)
</script>

<style scoped>
.rw-edu-view {
  max-width: 1180px;
  margin: 0 auto;
  padding: 22px 24px 44px;
}
.rw-edu-view__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 16px;
}
.rw-edu-view__title {
  margin: 0;
  font-size: 23px;
  line-height: 1.2;
  letter-spacing: -0.02em;
  color: var(--rw-text);
}
.rw-edu-view__sub {
  margin: 5px 0 0;
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
  color: var(--rw-text-2);
}
.rw-edu-eyebrow {
  margin: 0 0 3px;
  color: var(--rw-primary);
  font-size: 10px;
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.16em;
  text-transform: uppercase;
}
.rw-edu-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 34px;
  padding: 0 14px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius);
  background: var(--rw-surface);
  color: var(--rw-text-2);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-bold);
  white-space: nowrap;
  cursor: pointer;
}
.rw-edu-btn:hover {
  border-color: var(--rw-border-strong);
  color: var(--rw-text);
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
  opacity: 0.55;
  cursor: not-allowed;
}
.rw-edu-state {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 18px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
}
.rw-edu-state--error {
  border-color: var(--rw-danger);
  background: var(--rw-danger-soft);
}
.rw-edu-state--error b {
  font-size: var(--rw-fs-h3);
  color: var(--rw-danger);
}
.rw-edu-state--error p {
  margin: 4px 0 0;
  font-size: var(--rw-fs-sm);
  color: var(--rw-text-2);
}
.rw-edu-loading {
  padding: 34px 20px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}
.rw-edu-card {
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-edu-card__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 14px 16px 0;
}
.rw-edu-card__head h3 {
  margin: 0;
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-edu-card__hint {
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-card__body {
  padding: 12px 16px 16px;
}

.rw-analysis__builder {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 14px;
  margin-bottom: 12px;
}
.rw-analysis__builder.is-running {
  opacity: 0.9;
}
.rw-analysis__field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-analysis__field select {
  height: 32px;
  padding: 0 26px 0 9px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius);
  background: var(--rw-surface);
  color: var(--rw-text-2);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-semibold);
}
.rw-analysis__field select:hover {
  border-color: var(--rw-border-strong);
}
.rw-analysis__field select:disabled {
  color: var(--rw-text-3);
  cursor: not-allowed;
  opacity: 0.7;
}
.rw-analysis__note {
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-analysis__kinds {
  display: inline-flex;
  gap: 3px;
  padding: 3px;
  border-radius: var(--rw-radius);
  background: var(--rw-inset);
}
.rw-analysis__kind {
  padding: 5px 11px;
  border: none;
  border-radius: var(--rw-radius-sm);
  background: transparent;
  color: var(--rw-text-3);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-semibold);
  cursor: pointer;
}
.rw-analysis__kind.is-active {
  background: var(--rw-surface);
  color: var(--rw-primary);
  box-shadow: var(--rw-shadow-card);
}
.rw-analysis__kind:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
.rw-analysis__builder > .rw-edu-btn--primary {
  margin-left: auto;
}

.rw-analysis__layout {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(300px, 1fr);
  gap: 12px;
  align-items: start;
}
.rw-analysis__result {
  min-height: 308px;
}
.rw-analysis__interpret {
  margin-left: auto;
  height: 28px;
  padding: 0 10px;
  font-size: var(--rw-fs-xs);
}
.rw-analysis__save {
  height: 28px;
  padding: 0 10px;
  font-size: var(--rw-fs-xs);
}
.rw-analysis__saved {
  color: var(--rw-success);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-semibold);
  white-space: nowrap;
}
.rw-analysis__save-error {
  margin: 0 0 10px;
  padding: 8px 10px;
  border-radius: var(--rw-radius);
  background: var(--rw-danger-soft);
  color: var(--rw-danger);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-analysis__running {
  padding: 54px 18px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}
.rw-analysis__summary {
  margin: 0 0 12px;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
}
.rw-analysis__limits {
  margin: 13px 0 0;
  padding-left: 16px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-analysis__limits li {
  margin: 2px 0;
}

.rw-analysis__history {
  margin-top: 12px;
  grid-column: 1 / -1;
}
.rw-analysis__history-body {
  display: flex;
  flex-direction: column;
  padding-top: 8px;
}
.rw-analysis__history-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 0;
  border: none;
  border-top: var(--rw-border-w) solid var(--rw-border);
  background: transparent;
  font-family: var(--rw-font-sans);
  text-align: left;
  cursor: pointer;
}
.rw-analysis__history-row:first-child {
  border-top: 0;
}
.rw-analysis__history-row:hover {
  background: var(--rw-surface-2);
}
.rw-analysis__history-row.is-active {
  background: var(--rw-primary-softer);
}
.rw-analysis__history-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.rw-analysis__history-main b {
  color: var(--rw-text);
  font-size: var(--rw-fs-sm);
}
.rw-analysis__history-main span {
  overflow: hidden;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rw-analysis__history-row small {
  color: var(--rw-text-3);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-xs);
  white-space: nowrap;
}
.rw-analysis__history-row small.rw-analysis__dataset {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.rw-analysis__pill {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 8px;
  border-radius: var(--rw-radius-pill);
  background: var(--rw-inset);
  color: var(--rw-text-2);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-bold);
  white-space: nowrap;
}
.rw-analysis__pill.is-ok {
  background: var(--rw-success-soft);
  color: var(--rw-success);
}
.rw-analysis__pill.is-warning {
  background: var(--rw-warning-soft);
  color: var(--rw-warning);
}
@media (max-width: 1180px) {
  .rw-analysis__layout {
    grid-template-columns: 1fr;
  }
}
</style>
