<template>
  <section class="rw-edu-view" data-edu-view="datasets">
    <header class="rw-edu-view__head">
      <div>
        <p class="rw-edu-eyebrow">DATASETS</p>
        <h1 class="rw-edu-view__title">研究数据集</h1>
        <p class="rw-edu-view__sub">
          把学生端的学习记录整理成可研究、可追溯的匿名快照。
        </p>
      </div>
      <div class="rw-edu-view__actions">
        <button
          type="button"
          class="rw-edu-btn rw-edu-btn--primary"
          data-test="new-snapshot"
          @click="openCreate"
        >
          新建快照
        </button>
      </div>
    </header>

    <!-- 错误先于空态 -->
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
        <div class="rw-edu-state-actions">
          <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">刷新数据</button>
          <button
            type="button"
            class="rw-edu-btn rw-edu-btn--primary"
            data-test="new-snapshot-empty"
            @click="openCreate"
          >
            新建快照
          </button>
        </div>
      </template>
    </EducationEmpty>

    <EducationEmpty
      v-else-if="!current"
      title="样本不足，先积累数据"
      description="当前项目还没有可用的匿名聚合快照。"
    >
      <template #action>
        <div class="rw-edu-state-actions">
          <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">刷新数据</button>
          <button
            type="button"
            class="rw-edu-btn rw-edu-btn--primary"
            data-test="new-snapshot-empty"
            @click="openCreate"
          >
            新建快照
          </button>
        </div>
      </template>
    </EducationEmpty>

    <div v-else class="rw-edu-datasets">
      <!-- 快照列表 -->
      <div class="rw-edu-snapshots">
        <button
          v-for="ds in sortedDatasets"
          :key="ds.id"
          type="button"
          class="rw-edu-snapshot-card"
          :class="{
            'rw-edu-snapshot-card--active': ds.id === current.id,
            'rw-edu-snapshot-card--disabled': ds.status !== 'ready',
          }"
          :aria-pressed="ds.id === current.id"
          :disabled="ds.status !== 'ready'"
          :title="ds.status === 'ready' ? ds.name : '样本不足，不能作为研究依据'"
          data-edu-snapshot
          @click="select(ds)"
        >
          <span class="rw-edu-snapshot-card__top">
            <b>{{ ds.name }}</b>
            <span
              class="rw-edu-pill"
              :class="ds.status === 'ready' ? 'rw-edu-pill--success' : 'rw-edu-pill--warning'"
            >
              {{ ds.status === 'ready' ? '可用' : '样本不足' }}
            </span>
          </span>
          <span class="rw-edu-snapshot-card__meta">
            <span>{{ ds.sample_size.toLocaleString('zh-CN') }} 学生</span>
            <span class="rw-edu-dot" aria-hidden="true" />
            <span>{{ ds.record_count.toLocaleString('zh-CN') }} 作答</span>
            <span class="rw-edu-dot" aria-hidden="true" />
            <span>{{ ds.kps_count }} 知识点</span>
          </span>
          <span class="rw-edu-snapshot-card__foot">
            <span>{{ fmtRange(ds) }}</span>
            <span class="rw-edu-mono">{{ ds.version }}</span>
          </span>
        </button>
      </div>

      <!-- 选中快照详情 -->
      <div class="rw-edu-detail" data-edu-dataset-detail>
        <section class="rw-edu-card">
          <div class="rw-edu-card__head">
            <h3>{{ current.name }}</h3>
            <span class="rw-edu-pill rw-edu-pill--primary">{{ current.version }}</span>
            <span
              class="rw-edu-pill"
              :class="current.status === 'ready' ? 'rw-edu-pill--success' : 'rw-edu-pill--warning'"
            >
              {{ current.status === 'ready' ? '可用' : '样本不足' }}
            </span>
          </div>
          <div class="rw-edu-card__body">
            <p class="rw-edu-source">{{ sourceLabel(current.source) }}</p>
            <div class="rw-edu-meta-grid">
              <div>
                <b>{{ current.sample_size.toLocaleString('zh-CN') }}</b>
                <span>匿名学生</span>
              </div>
              <div>
                <b>{{ current.record_count.toLocaleString('zh-CN') }}</b>
                <span>作答记录</span>
              </div>
              <div>
                <b>{{ current.kps_count.toLocaleString('zh-CN') }}</b>
                <span>覆盖知识点</span>
              </div>
            </div>
            <p class="rw-edu-note">时间窗 {{ fmtRange(current) }} · 更新于 {{ fmtDate(current.updated_at) }}</p>
          </div>
        </section>

        <!-- 变量字典 -->
        <section class="rw-edu-card">
          <div class="rw-edu-card__head">
            <h3>变量字典</h3>
            <span class="rw-edu-card__hint">{{ current.variables.length }} 个变量</span>
          </div>
          <div class="rw-edu-card__body">
            <div class="rw-edu-table-wrap">
              <table class="rw-edu-table">
                <thead>
                  <tr>
                    <th>变量</th>
                    <th>类型</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="v in current.variables" :key="v.name">
                    <td class="rw-edu-mono">{{ v.name }}</td>
                    <td>{{ v.type }}</td>
                    <td>{{ v.description }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- 聚合预览（只展示聚合，绝不展示学生原始行） -->
        <section class="rw-edu-card">
          <div class="rw-edu-card__head">
            <h3>聚合预览</h3>
            <span class="rw-edu-card__hint">按知识点聚合 · 已抑制小样本</span>
          </div>
          <div class="rw-edu-card__body">
            <div v-if="!aggregateSections.length" class="rw-edu-table-empty">
              当前快照没有可展示的聚合结果。
            </div>
            <template v-else>
              <div class="rw-edu-tabs" role="tablist" aria-label="聚合维度">
                <button
                  v-for="section in aggregateSections"
                  :key="section.key"
                  type="button"
                  role="tab"
                  class="rw-edu-tabs__item"
                  :class="{ 'rw-edu-tabs__item--active': section.key === activeAggregate }"
                  :aria-selected="section.key === activeAggregate"
                  @click="activeAggregate = section.key"
                >
                  {{ section.label }}
                </button>
              </div>
              <div class="rw-edu-table-wrap">
                <table class="rw-edu-table">
                  <thead>
                    <tr>
                      <th v-for="col in columnsFor(activeRows)" :key="col">{{ col }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(row, idx) in activeRows" :key="idx">
                      <td v-for="col in columnsFor(activeRows)" :key="col" class="rw-edu-mono">
                        {{ cellText(row[col]) }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p class="rw-edu-note">
                聚合结果来自服务端快照；样本量过小的分组已被抑制，前端不做补全或推断。
              </p>
            </template>
          </div>
        </section>

        <div class="rw-edu-detail__actions">
          <button
            type="button"
            class="rw-edu-btn rw-edu-btn--primary"
            data-edu-create-analysis
            @click="emit('navigate', 'analysis')"
          >
            用此快照创建分析
          </button>
        </div>
      </div>
    </div>

    <!-- 新建快照：只提交名称 / 时间窗 / 可选年级；聚合一概由服务端快照提供。 -->
    <div
      v-if="showCreate"
      class="rw-edu-modal"
      data-test="snapshot-form"
      role="dialog"
      aria-modal="true"
      aria-label="新建研究快照"
      @click.self="closeCreate"
    >
      <form class="rw-edu-modal__panel" @submit.prevent="submitCreate">
        <div class="rw-edu-modal__head">
          <h3>新建快照</h3>
          <button
            type="button"
            class="rw-edu-btn rw-edu-btn--ghost"
            data-test="snapshot-cancel"
            :disabled="creating"
            @click="closeCreate"
          >
            取消
          </button>
        </div>

        <label class="rw-edu-field">
          <span>快照名称</span>
          <input v-model="form.name" data-test="snapshot-name" type="text" maxlength="255" required />
        </label>

        <div class="rw-edu-field-row">
          <label class="rw-edu-field">
            <span>开始日期</span>
            <input v-model="form.window_start" data-test="snapshot-window-start" type="date" required />
          </label>
          <label class="rw-edu-field">
            <span>结束日期</span>
            <input v-model="form.window_end" data-test="snapshot-window-end" type="date" required />
          </label>
        </div>

        <label class="rw-edu-field">
          <span>年级（可选）</span>
          <input
            v-model="form.grade"
            data-test="snapshot-grade"
            type="text"
            maxlength="32"
            placeholder="例如 高一"
          />
        </label>

        <p v-if="createError" class="rw-edu-modal__error" data-test="snapshot-error" role="alert">
          {{ createError }}
        </p>

        <div class="rw-edu-modal__actions">
          <button
            type="button"
            class="rw-edu-btn rw-edu-btn--ghost"
            :disabled="creating"
            @click="closeCreate"
          >
            取消
          </button>
          <button
            type="submit"
            class="rw-edu-btn rw-edu-btn--primary"
            data-test="snapshot-submit"
            :disabled="creating"
          >
            {{ creating ? '创建中…' : '创建快照' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
/**
 * 教育科研 · 研究数据集（Task 9）。
 *
 * 数据全部来自 `useEducationStore().datasets`（匿名聚合快照）：
 *  - 左侧快照列表按更新时间倒序，选中项显示真实变量字典与聚合预览；
 *  - 聚合预览只读取 `aggregates` 中的 `kps / errors / gaps`，不展示学生原始行 / PII；
 *  - 无数据 → 「样本不足」；请求失败 → 错误卡；两者不可互相伪装。
 */
import { computed, onMounted, ref, watch } from 'vue'
import EducationEmpty from './components/EducationEmpty.vue'
import { useEducationStore } from '../stores/education'
import type { EducationSection } from './EducationSidebar.vue'
import type { EduDataset } from '../api/types'

const props = withDefaults(
  defineProps<{
    projectId: string
    /** 工作区壳层统一加载时传 false，避免重复请求。 */
    autoLoad?: boolean
  }>(),
  { autoLoad: true },
)

const emit = defineEmits<{
  (e: 'navigate', section: EducationSection): void
  (e: 'select-dataset', dataset: EduDataset): void
}>()

const store = useEducationStore()

const sortedDatasets = computed(() =>
  [...store.datasets].sort((a, b) =>
    String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
  ),
)

/** 与 Overview / Sidebar / Agent 上下文共享同一份 currentDataset（仅 ready 快照）。 */
const current = computed<EduDataset | null>(() => store.currentDataset)

/** 选中快照必须写回共享 store；insufficient 快照不可成为研究依据。 */
function select(ds: EduDataset): void {
  if (ds.status !== 'ready') return
  store.selectDataset(ds.id)
  emit('select-dataset', ds)
}

/* ── 聚合预览 ── */
type AggregateKey = 'kps' | 'errors' | 'gaps'

const aggregateSections = computed<{ key: AggregateKey; label: string; rows: Array<Record<string, unknown>> }[]>(
  () => {
    const aggregates = current.value?.aggregates ?? {}
    const all: { key: AggregateKey; label: string; rows: Array<Record<string, unknown>> }[] = [
      { key: 'kps', label: '知识点掌握度', rows: toRows(aggregates.kps) },
      { key: 'errors', label: '错误类型分布', rows: toRows(aggregates.errors) },
      { key: 'gaps', label: '前置缺口', rows: toRows(aggregates.gaps) },
    ]
    return all.filter((section) => section.rows.length > 0)
  },
)

const activeAggregate = ref<AggregateKey>('kps')

watch(
  current,
  () => {
    if (!aggregateSections.value.some((section) => section.key === activeAggregate.value)) {
      activeAggregate.value = aggregateSections.value[0]?.key ?? 'kps'
    }
  },
  { immediate: true },
)

const activeRows = computed<Array<Record<string, unknown>>>(() => {
  return aggregateSections.value.find((section) => section.key === activeAggregate.value)?.rows ?? []
})

function toRows(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.filter((row): row is Record<string, unknown> => !!row && typeof row === 'object')
    : []
}

function columnsFor(rows: Array<Record<string, unknown>>): string[] {
  const cols: string[] = []
  for (const row of rows) {
    for (const key of Object.keys(row)) {
      if (!cols.includes(key)) cols.push(key)
    }
  }
  return cols.slice(0, 6)
}

function cellText(value: unknown): string {
  if (value == null) return '—'
  if (typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : value.toFixed(3)
  }
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/* ── 日期 / 来源 ── */
function fmtDate(value: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function fmtRange(ds: EduDataset): string {
  return `${fmtDate(ds.window_start)} — ${fmtDate(ds.window_end)}`
}

function sourceLabel(source: string): string {
  const labels: Record<string, string> = {
    student_learning: '数据来源：学生端学习记录（匿名聚合）',
    demo_fixture: '数据来源：学生端匿名聚合',
  }
  return labels[source] || `数据来源：${source || '未标注'}`
}

/* ── 加载 ── */
function reload(): void {
  if (props.projectId) void store.loadDatasets(props.projectId)
}

/* ── 新建快照 ── */
const DEFAULT_FORM = {
  name: '2026 秋季学情快照',
  window_start: '2026-09-01',
  window_end: '2026-11-30',
  grade: '',
}

const showCreate = ref(false)
const creating = ref(false)
const createError = ref('')
const form = ref({ ...DEFAULT_FORM })

function openCreate(): void {
  form.value = { ...DEFAULT_FORM }
  createError.value = ''
  creating.value = false
  showCreate.value = true
}

function closeCreate(): void {
  if (creating.value) return
  showCreate.value = false
}

/**
 * 只提交名称 / 时间窗 / 可选年级。
 * 聚合、样本量一律由 8000 服务端快照提供，前端绝不能上传。
 */
async function submitCreate(): Promise<void> {
  if (creating.value || !props.projectId) return

  const name = form.value.name.trim()
  if (!name) {
    createError.value = '请填写快照名称'
    return
  }
  if (!form.value.window_start || !form.value.window_end) {
    createError.value = '请选择开始与结束日期'
    return
  }
  if (form.value.window_end < form.value.window_start) {
    createError.value = '结束日期不能早于开始日期'
    return
  }

  const grade = form.value.grade.trim()
  const input = {
    name,
    window_start: form.value.window_start,
    window_end: form.value.window_end,
    ...(grade ? { grade } : {}),
  }

  creating.value = true
  createError.value = ''
  const created = await store.createDataset(props.projectId, input)

  if (!created) {
    // 失败在表单内就地展示；清掉全局错误，避免整页错误卡覆盖现有数据集。
    createError.value = store.error?.message || '快照创建失败，请稍后重试'
    store.error = null
    creating.value = false
    return
  }

  // 成功：重拉真实列表，再选中刚创建的 ready 快照（不在此处伪造聚合字段）。
  await store.loadDatasets(props.projectId)
  if (created.status === 'ready') store.selectDataset(created.id)
  creating.value = false
  showCreate.value = false
}

onMounted(() => {
  if (!props.autoLoad || !props.projectId) return
  // 失败后重新挂载也允许自动重试：error 不再是阻断条件，否则重试只能靠手点。
  if (store.loaded || store.loading) return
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
.rw-edu-state-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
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

.rw-edu-datasets {
  display: grid;
  grid-template-columns: 318px minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.rw-edu-snapshots {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rw-edu-snapshot-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  padding: 12px 13px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
  font-family: var(--rw-font-sans);
  text-align: left;
  cursor: pointer;
}
.rw-edu-snapshot-card:hover {
  border-color: var(--rw-border-strong);
}
.rw-edu-snapshot-card--active {
  border-color: var(--rw-primary);
  background: var(--rw-primary-softer);
  box-shadow: 0 0 0 2px var(--rw-primary-soft);
}
.rw-edu-snapshot-card--disabled {
  opacity: 0.72;
  cursor: not-allowed;
}
.rw-edu-snapshot-card--disabled:hover {
  border-color: var(--rw-border);
}
.rw-edu-snapshot-card__top {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.rw-edu-snapshot-card__top b {
  flex: 1;
  min-width: 0;
  font-size: var(--rw-fs-sm);
  line-height: 1.4;
  color: var(--rw-text);
}
.rw-edu-snapshot-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-snapshot-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--rw-text-3);
}

.rw-edu-detail {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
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
  margin-left: auto;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-card__body {
  padding: 12px 16px 16px;
}
.rw-edu-source {
  margin: 0 0 10px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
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
.rw-edu-pill--primary {
  background: var(--rw-primary-soft);
  color: var(--rw-primary);
}

.rw-edu-meta-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  overflow: hidden;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
  background: var(--rw-border);
}
.rw-edu-meta-grid div {
  padding: 10px 12px;
  background: var(--rw-surface);
}
.rw-edu-meta-grid b {
  display: block;
  font-family: var(--rw-font-mono);
  font-size: 15px;
  letter-spacing: -0.02em;
  color: var(--rw-text);
}
.rw-edu-meta-grid span {
  display: block;
  margin-top: 2px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-note {
  margin: 10px 0 0;
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
  color: var(--rw-text-3);
}
.rw-edu-mono {
  font-family: var(--rw-font-mono);
}

.rw-edu-table-wrap {
  overflow-x: auto;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
}
.rw-edu-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--rw-fs-sm);
}
.rw-edu-table th {
  padding: 8px 11px;
  border-bottom: var(--rw-border-w) solid var(--rw-border);
  background: var(--rw-surface-2);
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.04em;
  text-align: left;
  white-space: nowrap;
}
.rw-edu-table td {
  padding: 8px 11px;
  border-bottom: var(--rw-border-w) solid var(--rw-border);
  color: var(--rw-text-2);
  vertical-align: middle;
}
.rw-edu-table tr:last-child td {
  border-bottom: 0;
}
.rw-edu-table tbody tr:hover td {
  background: var(--rw-surface-2);
}
.rw-edu-table td.rw-edu-mono {
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-xs);
}
.rw-edu-table-empty {
  padding: 18px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}

.rw-edu-tabs {
  display: inline-flex;
  gap: 3px;
  margin-bottom: 10px;
  padding: 3px;
  border-radius: var(--rw-radius);
  background: var(--rw-inset);
}
.rw-edu-tabs__item {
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
.rw-edu-tabs__item--active,
.rw-edu-tabs__item--active:hover {
  background: var(--rw-surface);
  color: var(--rw-primary);
  box-shadow: var(--rw-shadow-card);
}
.rw-edu-detail__actions {
  display: flex;
  gap: 8px;
}

/* ── 新建快照面板 ── */
.rw-edu-modal {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(15, 23, 42, 0.4);
}
.rw-edu-modal__panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  width: min(440px, 100%);
  max-height: calc(100vh - 40px);
  overflow-y: auto;
  padding: 18px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-pop);
}
.rw-edu-modal__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.rw-edu-modal__head h3 {
  margin: 0;
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-edu-modal__head .rw-edu-btn {
  height: 28px;
  padding: 0 10px;
  font-size: var(--rw-fs-xs);
}
.rw-edu-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-edu-field input {
  height: 34px;
  padding: 0 10px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius);
  background: var(--rw-surface);
  color: var(--rw-text);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
}
.rw-edu-field input:focus {
  border-color: var(--rw-primary);
  outline: none;
}
.rw-edu-field-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.rw-edu-modal__error {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--rw-radius);
  background: var(--rw-danger-soft);
  color: var(--rw-danger);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-edu-modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 2px;
}
</style>
