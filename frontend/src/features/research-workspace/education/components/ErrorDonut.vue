<template>
  <!--
    errors 序列：`{type, count, percentage}`（Task 3 `run_analysis` 原样输出）。
    ECharts 只负责图形；图例用可读 DOM 呈现真实计数与百分比，避免“只有图没有数”。
  -->
  <div v-if="items.length" class="rw-donut">
    <div
      ref="chartEl"
      class="rw-donut__chart"
      data-test="error-donut"
      role="img"
      :aria-label="ariaLabel"
    />
    <ul class="rw-donut__legend">
      <li v-for="(item, idx) in items" :key="item.type || idx">
        <i class="rw-donut__dot" :style="{ background: colorOf(idx) }" aria-hidden="true" />
        <b>{{ item.type || '未分类错误' }}</b>
        <span>{{ countText(item.count) }} · {{ pctText(item.percentage) }}</span>
      </li>
    </ul>
  </div>
  <p v-else class="rw-chart-empty" data-test="chart-empty">暂无可展示的错误类型分布。</p>
</template>

<script setup lang="ts">
/**
 * 错误类型分布环图（教育科研 · Task 10）。
 *
 * 图色来自 `[data-research-app]` 的 `--rw-*` token（chartPaletteFrom），
 * 不在组件或图表 option 里写死色值；数据只来自 analysis.result.series。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { chartPaletteFrom, useEcharts } from '@/composables/useEcharts'

interface ErrorItem {
  type?: string
  count?: number | string
  percentage?: number | string
}

const props = defineProps<{ series?: ErrorItem[] }>()

const chartEl = ref<HTMLElement | null>(null)
const chart = useEcharts(chartEl)

const items = computed(() =>
  (Array.isArray(props.series) ? props.series : []).filter(
    (item): item is ErrorItem => !!item && typeof item === 'object',
  ),
)

const palette = computed(() => chartPaletteFrom(chartEl.value))
const colors = computed(() => [
  palette.value.primary,
  palette.value.warning,
  palette.value.danger,
  palette.value.success,
  palette.value.text3,
])

function colorOf(index: number): string {
  return colors.value[index % colors.value.length]
}

function finite(value: unknown): number | null {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function countText(value: unknown): string {
  const n = finite(value)
  return n == null ? '—' : Math.round(n).toLocaleString('zh-CN')
}

function pctText(value: unknown): string {
  const n = finite(value)
  return n == null ? '—' : `${Number.isInteger(n) ? n : n.toFixed(1)}%`
}

const ariaLabel = computed(
  () =>
    `错误类型分布：${items.value
      .map((item) => `${item.type || '未分类错误'} ${countText(item.count)} 条，${pctText(item.percentage)}`)
      .join('；')}`,
)

function option() {
  const colorsNow = colors.value
  return {
    tooltip: {
      trigger: 'item',
      formatter: '{b}: {c} 条 ({d}%)',
    },
    series: [
      {
        type: 'pie',
        radius: ['54%', '78%'],
        center: ['50%', '50%'],
        avoidLabelOverlap: true,
        label: { show: false },
        labelLine: { show: false },
        data: items.value.map((item, idx) => ({
          name: item.type || '未分类错误',
          value: finite(item.count) ?? 0,
          itemStyle: { color: colorsNow[idx % colorsNow.length] },
        })),
      },
    ],
  }
}

watch(
  items,
  () => {
    void nextTick(() => chart.render(option()))
  },
  { deep: true, immediate: true },
)

// 挂载后容器已进入 `[data-research-app]`，用真实 `--rw-*` token 再渲染一次。
onMounted(() => {
  void nextTick(() => chart.render(option()))
})
</script>

<style scoped>
.rw-donut {
  display: grid;
  grid-template-columns: minmax(180px, 1.05fr) minmax(0, 1fr);
  align-items: center;
  gap: 14px;
}
.rw-donut__chart {
  width: 100%;
  height: 210px;
}
.rw-donut__legend {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.rw-donut__legend li {
  display: grid;
  grid-template-columns: 8px minmax(0, 1fr) auto;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.rw-donut__dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
}
.rw-donut__legend b {
  overflow: hidden;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-semibold);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rw-donut__legend span {
  color: var(--rw-text-3);
  font-family: var(--rw-font-mono);
  font-size: var(--rw-fs-xs);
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
