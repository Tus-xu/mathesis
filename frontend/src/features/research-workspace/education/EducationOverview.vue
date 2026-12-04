<template>
  <section class="rw-edu-view" data-edu-view="overview">
    <header class="rw-edu-view__head">
      <div>
        <p class="rw-edu-eyebrow">EDUCATION RESEARCH</p>
        <h1 class="rw-edu-view__title">研究概览</h1>
        <p class="rw-edu-view__sub">
          从真实学习数据中发现教学规律，并把发现变成可审阅的教学知识。
        </p>
      </div>
      <div class="rw-edu-view__actions">
        <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="emit('navigate', 'datasets')">
          查看数据集
        </button>
        <!-- 分析能力尚未接入（Task 10）：禁用而不是导航到一个“尚未开放”的页面冒充已可用。 -->
        <button
          type="button"
          class="rw-edu-btn rw-edu-btn--primary"
          disabled
          title="分析能力正在接入，暂不可创建分析"
        >
          分析能力接入中
        </button>
      </div>
    </header>

    <!-- 错误先于空态：请求失败 ≠ 样本不足 -->
    <div v-if="store.error" class="rw-edu-state rw-edu-state--error" data-edu-error role="alert">
      <div>
        <b>研究数据加载失败</b>
        <p>{{ store.error.message }}</p>
      </div>
      <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">重试</button>
    </div>

    <!-- 未成功加载前一律显示加载态；空态只在 loaded 之后出现 -->
    <div v-else-if="!store.loaded" class="rw-edu-loading" role="status" aria-live="polite">
      正在读取研究数据…
    </div>

    <EducationEmpty
      v-else-if="store.insufficient"
      title="样本不足，先积累数据"
      description="当前项目还没有可用的匿名聚合快照。请先在学生端积累学习记录，或导入授权数据后再回来。"
    >
      <template #action>
        <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">刷新数据</button>
      </template>
    </EducationEmpty>

    <EducationEmpty
      v-else-if="!current"
      title="样本不足，先积累数据"
      description="当前项目还没有可用的匿名聚合快照。"
    >
      <template #action>
        <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">刷新数据</button>
      </template>
    </EducationEmpty>

    <template v-else>
      <!-- Hero：教育科研唯一使用品牌渐变的位置 -->
      <section class="rw-edu-hero">
        <div class="rw-edu-hero__copy">
          <span class="rw-edu-hero__kicker">研究问题</span>
          <h2>哪些知识缺口，会阻碍学生后续的解题？</h2>
          <p>
            以匿名聚合快照为起点，先看整体掌握度、错误类型与前置缺口，再决定分析方向。
          </p>
          <div class="rw-edu-hero__actions">
            <!-- 分析尚未接入：禁用，不伪造可执行的“开始分析”。 -->
            <button
              type="button"
              class="rw-edu-btn rw-edu-btn--primary"
              disabled
              title="分析能力正在接入，暂不可用"
            >
              分析能力接入中
            </button>
            <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="emit('navigate', 'datasets')">
              查看数据字典
            </button>
          </div>
        </div>
      </section>

      <!-- 统计卡：全部来自当前快照的真实字段，不补默认值 -->
      <div class="rw-edu-stats">
        <button
          type="button"
          class="rw-edu-stat"
          data-edu-stat="sample"
          @click="emit('navigate', 'datasets')"
        >
          <b class="rw-edu-stat__value">{{ current.sample_size.toLocaleString('zh-CN') }}</b>
          <span class="rw-edu-stat__label">匿名学生</span>
          <small class="rw-edu-stat__meta">{{ windowText }}</small>
        </button>
        <button
          type="button"
          class="rw-edu-stat"
          data-edu-stat="records"
          @click="emit('navigate', 'datasets')"
        >
          <b class="rw-edu-stat__value">{{ current.record_count.toLocaleString('zh-CN') }}</b>
          <span class="rw-edu-stat__label">作答记录</span>
          <small class="rw-edu-stat__meta">快照版本 {{ current.version }}</small>
        </button>
        <button
          type="button"
          class="rw-edu-stat"
          data-edu-stat="kps"
          @click="emit('navigate', 'datasets')"
        >
          <b class="rw-edu-stat__value">{{ current.kps_count.toLocaleString('zh-CN') }}</b>
          <span class="rw-edu-stat__label">覆盖知识点</span>
          <small class="rw-edu-stat__meta">来自当前快照聚合</small>
        </button>
        <button
          type="button"
          class="rw-edu-stat"
          data-edu-stat="datasets"
          @click="emit('navigate', 'datasets')"
        >
          <b class="rw-edu-stat__value">{{ store.datasets.length.toLocaleString('zh-CN') }}</b>
          <span class="rw-edu-stat__label">研究数据集</span>
          <small class="rw-edu-stat__meta">均可追溯来源与版本</small>
        </button>
      </div>

      <!-- 当前快照 / 时间窗：真实字段，不推断 -->
      <section class="rw-edu-card">
        <div class="rw-edu-card__head">
          <h3>当前快照</h3>
          <span class="rw-edu-pill" :class="current.status === 'ready' ? 'rw-edu-pill--success' : 'rw-edu-pill--warning'">
            {{ current.status === 'ready' ? '可用' : '样本不足' }}
          </span>
        </div>
        <div class="rw-edu-card__body">
          <div class="rw-edu-snapshot">
            <div class="rw-edu-snapshot__main">
              <b>{{ current.name }}</b>
              <span class="rw-edu-snapshot__source">{{ sourceLabel(current.source) }}</span>
            </div>
            <div class="rw-edu-snapshot__meta">
              <span>时间窗 {{ windowText }}</span>
              <span>更新于 {{ fmtDate(current.updated_at) }}</span>
              <span class="rw-edu-mono">{{ current.version }}</span>
            </div>
          </div>
          <p class="rw-edu-note">
            仅展示聚合结果；小样本组合已由服务端抑制。样本不足时不产生结论。
          </p>
        </div>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
/**
 * 教育科研 · 研究概览（Task 9）。
 *
 * 纪律：
 *  - 渲染顺序 **错误 → 样本不足 → 加载中 → 内容**：请求失败绝不能伪装成「样本不足」；
 *  - 统计卡只读 `EduDataset` 真实字段（sample_size / record_count / kps_count），
 *    无数据时整块不渲染，绝不显示 0 或占位数字；
 *  - 当前快照取更新时间最新的数据集，时间窗来自快照本身，不做推断。
 */
import { computed, onMounted, watch } from 'vue'
import EducationEmpty from './components/EducationEmpty.vue'
import { useEducationStore } from '../stores/education'
import type { EducationSection } from './EducationSidebar.vue'
import type { EduDataset } from '../api/types'

const props = withDefaults(
  defineProps<{
    projectId: string
    /** 工作区壳层统一加载时传 false，避免重复请求；单测 / 独立挂载时默认自加载。 */
    autoLoad?: boolean
  }>(),
  { autoLoad: true },
)

const emit = defineEmits<{ (e: 'navigate', section: EducationSection): void }>()

const store = useEducationStore()

/** 与 Sidebar / DatasetView / Agent 上下文共享同一份 currentDataset（仅 ready 快照）。 */
const current = computed<EduDataset | null>(() => store.currentDataset)

function fmtDate(value: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

const windowText = computed(() => {
  const ds = current.value
  if (!ds) return ''
  return `${fmtDate(ds.window_start)} — ${fmtDate(ds.window_end)}`
})

function sourceLabel(source: string): string {
  const labels: Record<string, string> = {
    student_learning: '来自学生端学习记录',
    demo_fixture: '演示样本（非生产数据）',
  }
  return labels[source] || source || '来源未标注'
}

function reload(): void {
  if (props.projectId) void store.loadDatasets(props.projectId)
}

onMounted(() => {
  if (!props.autoLoad || !props.projectId) return
  if (store.loaded || store.loading || store.error) return
  void store.loadDatasets(props.projectId)
})

watch(
  () => props.projectId,
  (pid) => {
    if (!props.autoLoad || !pid || store.loading) return
    void store.loadDatasets(pid)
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
.rw-edu-view__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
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
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}
.rw-edu-btn:hover {
  border-color: var(--rw-border-strong);
  color: var(--rw-text);
}
.rw-edu-btn--primary {
  border-color: transparent;
  background: var(--rw-edu-gradient-brand);
  color: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-edu-btn--primary:hover {
  color: var(--rw-surface);
  filter: saturate(1.08);
}
.rw-edu-btn--ghost {
  background: transparent;
}
.rw-edu-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.rw-edu-btn--primary:disabled:hover {
  filter: none;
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

.rw-edu-hero {
  position: relative;
  overflow: hidden;
  min-height: 164px;
  padding: 24px 26px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-edu-hero::before {
  content: '';
  position: absolute;
  inset: 0;
  background: var(--rw-edu-gradient-brand);
  opacity: 0.1;
  pointer-events: none;
}
.rw-edu-hero__copy {
  position: relative;
  z-index: 1;
  max-width: 660px;
}
.rw-edu-hero__kicker {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border: var(--rw-border-w) solid var(--rw-primary);
  border-radius: var(--rw-radius-pill);
  background: var(--rw-surface);
  color: var(--rw-primary);
  font-size: 10px;
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.14em;
}
.rw-edu-hero h2 {
  margin: 10px 0 7px;
  max-width: 620px;
  font-size: 23px;
  line-height: 1.32;
  letter-spacing: -0.025em;
  color: var(--rw-text);
}
.rw-edu-hero p {
  margin: 0;
  max-width: 560px;
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
  color: var(--rw-text-2);
}
.rw-edu-hero__actions {
  display: flex;
  gap: 8px;
  margin-top: 15px;
}

.rw-edu-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin: 14px 0;
}
.rw-edu-stat {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  min-width: 0;
  padding: 12px 14px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
  font-family: var(--rw-font-sans);
  text-align: left;
  cursor: pointer;
}
.rw-edu-stat:hover {
  border-color: var(--rw-border-strong);
  box-shadow: var(--rw-shadow-pop);
}
.rw-edu-stat__value {
  font-family: var(--rw-font-mono);
  font-size: 24px;
  line-height: 1.15;
  letter-spacing: -0.03em;
  color: var(--rw-text);
}
.rw-edu-stat__label {
  margin-top: 3px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-stat__meta {
  margin-top: 2px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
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
  gap: 10px;
  padding: 14px 16px 0;
}
.rw-edu-card__head h3 {
  margin: 0;
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-edu-pill {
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
.rw-edu-pill--success {
  background: var(--rw-success-soft);
  color: var(--rw-success);
}
.rw-edu-pill--warning {
  background: var(--rw-warning-soft);
  color: var(--rw-warning);
}
.rw-edu-card__body {
  padding: 14px 16px 16px;
}
.rw-edu-snapshot {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}
.rw-edu-snapshot__main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.rw-edu-snapshot__main b {
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-edu-snapshot__source {
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-snapshot__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-mono {
  font-family: var(--rw-font-mono);
}
.rw-edu-note {
  margin: 12px 0 0;
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
  color: var(--rw-text-3);
}
</style>
