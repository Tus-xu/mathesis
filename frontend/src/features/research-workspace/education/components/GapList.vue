<template>
  <!--
    gaps 序列：`{from, to, gap, count}`（Task 3 `run_analysis` 原样输出）。
    行式呈现“前置 → 后续 + 缺口 + 样本”，不画图、不补数。
  -->
  <div v-if="items.length" class="rw-gaps" data-test="gap-list" role="list">
    <div
      v-for="(item, idx) in items"
      :key="`${item.from}-${item.to}-${idx}`"
      class="rw-gaps__row"
      data-test="gap-row"
      role="listitem"
    >
      <span class="rw-gaps__path">
        <b>{{ item.from || '—' }}</b>
        <span class="rw-gaps__arrow" aria-hidden="true">→</span>
        <b>{{ item.to || '—' }}</b>
      </span>
      <span class="rw-gaps__gap">缺口 {{ gapText(item.gap) }}</span>
      <small class="rw-gaps__count">样本 {{ countText(item.count) }}</small>
    </div>
  </div>
  <p v-else class="rw-chart-empty" data-test="chart-empty">暂无可展示的先修缺口。</p>
</template>

<script setup lang="ts">
/**
 * 前置缺口列表（教育科研 · Task 10）。
 *
 * 只渲染分析结果 gaps 序列的真实字段；`gap` 是描述性指标，不在此处升级为因果结论。
 */
import { computed } from 'vue'

interface GapItem {
  from?: string
  to?: string
  gap?: number | string
  count?: number | string
}

const props = defineProps<{ series?: GapItem[] }>()

const items = computed(() =>
  (Array.isArray(props.series) ? props.series : []).filter(
    (item): item is GapItem => !!item && typeof item === 'object',
  ),
)

function finite(value: unknown): number | null {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function gapText(value: unknown): string {
  const n = finite(value)
  return n == null ? '—' : n.toFixed(2)
}

function countText(value: unknown): string {
  const n = finite(value)
  return n == null ? '—' : Math.round(n).toLocaleString('zh-CN')
}
</script>

<style scoped>
.rw-gaps {
  display: flex;
  flex-direction: column;
}
.rw-gaps__row {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) auto 96px;
  align-items: center;
  gap: 12px;
  padding: 9px 0;
  border-top: var(--rw-border-w) solid var(--rw-border);
}
.rw-gaps__row:first-child {
  border-top: 0;
}
.rw-gaps__path {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
}
.rw-gaps__path b {
  overflow: hidden;
  font-weight: var(--rw-fw-semibold);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rw-gaps__arrow {
  flex: 0 0 auto;
  color: var(--rw-text-3);
}
.rw-gaps__gap {
  color: var(--rw-warning);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-sm);
  white-space: nowrap;
}
.rw-gaps__count {
  color: var(--rw-text-3);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-xs);
  text-align: right;
  white-space: nowrap;
}
.rw-chart-empty {
  margin: 0;
  padding: 18px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}
</style>
