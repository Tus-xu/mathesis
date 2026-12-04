<template>
  <!--
    mastery 序列：`{code, name, mastery, n}`（Task 3 `run_analysis` 原样输出）。
    水平条只表达真实 mastery，不补默认值；n 为真实样本量。
  -->
  <div v-if="items.length" class="rw-mastery" data-test="mastery-bars" role="list">
    <div
      v-for="item in items"
      :key="item.code || item.name"
      class="rw-mastery__row"
      data-test="mastery-row"
      role="listitem"
    >
      <span class="rw-mastery__label" :title="item.name || item.code">
        {{ item.name || item.code || '未命名知识点' }}
      </span>
      <span class="rw-mastery__track" aria-hidden="true">
        <span class="rw-mastery__fill" :class="tone(item.mastery)" :style="{ width: widthOf(item.mastery) }" />
      </span>
      <b class="rw-mastery__value">{{ pct(item.mastery) }}</b>
      <small class="rw-mastery__n">n={{ num(item.n) }}</small>
    </div>
  </div>
  <p v-else class="rw-chart-empty" data-test="chart-empty">暂无可展示的知识点掌握度。</p>
</template>

<script setup lang="ts">
/**
 * 知识点掌握度水平条（教育科研 · Task 10）。
 *
 * 数据只来自分析结果的 mastery 序列；条宽 = mastery（0–1 截断），
 * 颜色按 `<0.4 / <0.7 / ≥0.7` 使用 --rw-danger / --rw-warning / --rw-success，
 * 不在组件里写死任何色值。样本量 n 原样展示，不做补全。
 */
import { computed } from 'vue'

interface MasteryItem {
  code?: string
  name?: string
  mastery?: number | string
  n?: number | string
}

const props = defineProps<{ series?: MasteryItem[] }>()

function finite(value: unknown): number | null {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

const items = computed(() =>
  (Array.isArray(props.series) ? props.series : []).filter(
    (item): item is MasteryItem => !!item && typeof item === 'object',
  ),
)

function widthOf(value: unknown): string {
  const n = finite(value)
  if (n == null) return '0%'
  return `${Math.max(0, Math.min(1, n)) * 100}%`
}

function pct(value: unknown): string {
  const n = finite(value)
  return n == null ? '—' : `${Math.round(Math.max(0, Math.min(1, n)) * 100)}%`
}

function num(value: unknown): string {
  const n = finite(value)
  return n == null ? '—' : Math.round(n).toLocaleString('zh-CN')
}

function tone(value: unknown): string {
  const n = finite(value)
  if (n == null) return 'is-muted'
  if (n < 0.4) return 'is-danger'
  if (n < 0.7) return 'is-warning'
  return 'is-success'
}
</script>

<style scoped>
.rw-mastery {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.rw-mastery__row {
  display: grid;
  grid-template-columns: minmax(96px, 1.1fr) minmax(0, 2.4fr) 44px 64px;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.rw-mastery__label {
  overflow: hidden;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rw-mastery__track {
  display: block;
  height: 8px;
  overflow: hidden;
  border-radius: var(--rw-radius-pill);
  background: var(--rw-inset);
}
.rw-mastery__fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--rw-text-3);
}
.rw-mastery__fill.is-danger {
  background: var(--rw-danger);
}
.rw-mastery__fill.is-warning {
  background: var(--rw-warning);
}
.rw-mastery__fill.is-success {
  background: var(--rw-success);
}
.rw-mastery__value {
  color: var(--rw-text);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-sm);
  text-align: right;
}
.rw-mastery__n {
  color: var(--rw-text-3);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-xs);
  text-align: right;
}
.rw-chart-empty {
  margin: 0;
  padding: 18px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}
</style>
