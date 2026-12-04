<template>
  <aside class="rw-edu-side" aria-label="教育科研导航">
    <!-- 项目上下文：真实项目名，不伪造 logo / 学校 -->
    <div class="rw-edu-side__project">
      <span class="rw-edu-side__project-icon" aria-hidden="true">π</span>
      <span class="rw-edu-side__project-meta">
        <b>{{ projectName || '未选择项目' }}</b>
        <small>教育科研 · 匿名聚合</small>
      </span>
    </div>

    <!-- 数据来源：来自真实数据集快照；无快照或样本不足时诚实显示 pending -->
    <section class="rw-edu-side__source" :class="{ 'rw-edu-side__source--pending': !sourceReady }">
      <div class="rw-edu-side__source-head">
        <span
          class="rw-edu-side__dot"
          :class="{ 'rw-edu-side__dot--pending': !sourceReady }"
          aria-hidden="true"
        />
        <b>{{ sourceTitle }}</b>
        <span v-if="latest" class="rw-edu-side__version">{{ latest.version }}</span>
      </div>
      <p v-if="sourceReady && latest">
        样本 {{ latest.sample_size.toLocaleString('zh-CN') }} · 知识点 {{ latest.kps_count }}
      </p>
      <p v-else-if="latest">样本不足，暂不作为研究依据</p>
      <p v-else>暂未纳入本次分析</p>
      <span class="rw-edu-side__time">{{ sourceTime }}</span>
    </section>

    <nav class="rw-edu-side__nav">
      <button
        v-for="item in navItems"
        :key="item.value"
        type="button"
        class="rw-edu-side__nav-item"
        :class="{ 'rw-edu-side__nav-item--active': item.value === active }"
        :aria-current="item.value === active ? 'page' : undefined"
        data-edu-nav
        @click="emit('navigate', item.value)"
      >
        <component :is="item.icon" class="rw-edu-side__nav-icon" aria-hidden="true" />
        <span>{{ item.label }}</span>
      </button>
    </nav>
  </aside>
</template>

<script lang="ts">
/** 教育科研一级环节（左栏四个固定导航项）。 */
export type EducationSection = 'overview' | 'datasets' | 'analysis' | 'findings'
</script>

<script setup lang="ts">
/**
 * 教育科研左栏（Task 9）。
 *
 * 只承载「我在哪个项目 / 数据来自哪里 / 去哪个研究环节」三件事：
 *  - 项目与数据来源均来自真实 store 数据（无快照时显示 pending，不画假绿点）；
 *  - 四个一级环节固定：研究概览 / 研究数据集 / 数据分析 / 科研成果；
 *    Task 10 接入分析与成果前，后两项由工作区渲染诚实空态。
 */
import { computed, type Component } from 'vue'
import {
  AnalyticsOutline,
  GridOutline,
  ServerOutline,
  TrophyOutline,
} from '@vicons/ionicons5'
import type { EduDataset } from '../api/types'

const props = withDefaults(
  defineProps<{
    active: EducationSection
    projectName?: string
    datasets?: EduDataset[]
  }>(),
  { projectName: '', datasets: () => [] },
)

const emit = defineEmits<{ (e: 'navigate', section: EducationSection): void }>()

const navItems: { value: EducationSection; label: string; icon: Component }[] = [
  { value: 'overview', label: '研究概览', icon: GridOutline },
  { value: 'datasets', label: '研究数据集', icon: ServerOutline },
  { value: 'analysis', label: '数据分析', icon: AnalyticsOutline },
  { value: 'findings', label: '科研成果', icon: TrophyOutline },
]

/** 最新快照（按 updated_at 倒序；后端列表顺序不做假设）。 */
const latest = computed<EduDataset | null>(() => {
  if (!props.datasets.length) return null
  return [...props.datasets].sort((a, b) =>
    String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
  )[0]
})

function fmtDate(value: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

/** 只有 ready 快照才显示绿色「可用」；insufficient / 无快照保持 pending。 */
const sourceReady = computed(() => latest.value?.status === 'ready')

function sourceLabel(source: string): string {
  const labels: Record<string, string> = {
    student_learning: '学生端匿名快照',
    demo_fixture: '演示样本（非生产）',
  }
  return labels[source] || source || '数据来源'
}

const sourceTitle = computed(() =>
  latest.value ? sourceLabel(latest.value.source) : '学生端匿名快照',
)

const sourceTime = computed(() =>
  latest.value ? `更新于 ${fmtDate(latest.value.updated_at)}` : '等待学生端积累学习记录',
)
</script>

<style scoped>
.rw-edu-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
  padding: 14px 12px;
  overflow-y: auto;
  border-right: var(--rw-border-w) solid var(--rw-border);
  background: var(--rw-app-bg);
}
.rw-edu-side__project {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 12px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-edu-side__project-icon {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  border-radius: var(--rw-radius);
  background: var(--rw-primary-soft);
  color: var(--rw-primary);
  font: italic 900 16px Georgia, 'Times New Roman', serif;
}
.rw-edu-side__project-meta {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.rw-edu-side__project-meta b {
  overflow: hidden;
  font-size: var(--rw-fs-body);
  font-weight: var(--rw-fw-bold);
  color: var(--rw-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rw-edu-side__project-meta small {
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}

.rw-edu-side__source {
  padding: 10px 11px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
  background: var(--rw-surface);
}
.rw-edu-side__source--pending {
  background: var(--rw-surface-2);
}
.rw-edu-side__source-head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.rw-edu-side__source-head b {
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-semibold);
  color: var(--rw-text);
}
.rw-edu-side__dot {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--rw-success);
  box-shadow: 0 0 0 3px var(--rw-success-soft);
}
.rw-edu-side__dot--pending {
  background: var(--rw-warning);
  box-shadow: 0 0 0 3px var(--rw-warning-soft);
}
.rw-edu-side__version {
  margin-left: auto;
  padding: 1px 5px;
  border-radius: var(--rw-radius-sm);
  background: var(--rw-inset);
  color: var(--rw-text-3);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-xs);
}
.rw-edu-side__source p {
  margin: 6px 0 2px;
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-2);
}
.rw-edu-side__source--pending p {
  color: var(--rw-text-3);
}
.rw-edu-side__time {
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}

.rw-edu-side__nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 2px;
}
.rw-edu-side__nav-item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 10px;
  border: none;
  border-radius: var(--rw-radius);
  background: transparent;
  color: var(--rw-text-2);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-body);
  font-weight: var(--rw-fw-semibold);
  text-align: left;
  cursor: pointer;
}
.rw-edu-side__nav-item:hover {
  background: var(--rw-inset);
  color: var(--rw-text);
}
.rw-edu-side__nav-item--active,
.rw-edu-side__nav-item--active:hover {
  background: var(--rw-primary-soft);
  color: var(--rw-primary);
}
.rw-edu-side__nav-icon {
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
  color: var(--rw-text-3);
}
.rw-edu-side__nav-item--active .rw-edu-side__nav-icon {
  color: var(--rw-primary);
}
</style>
