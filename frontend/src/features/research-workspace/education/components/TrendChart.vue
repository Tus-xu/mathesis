<template>
  <!--
    trend 序列：`{name, values, labels}`；labels 由 Task 3 逐条曲线回填。
    图例用 DOM 展示真实曲线名；ECharts 只画线，不合成缺失点。
  -->
  <div v-if="items.length" class="rw-trend">
    <ul class="rw-trend__legend">
      <li v-for="(item, idx) in items" :key="item.name || idx">
        <i class="rw-trend__dot" :style="{ background: colorOf(idx) }" aria-hidden="true" />
        <span>{{ item.name || '未命名曲线' }}</span>
      </li>
    </ul>
    <div
      ref="chartEl"
      class="rw-trend__chart"
      data-test="trend-chart"
      role="img"
      :aria-label="ariaLabel"
    />
  </div>
  <p v-else class="rw-chart-empty" data-test="chart-empty">暂无可展示的趋势曲线。</p>
</template>

<script setup lang="ts">
/**
 * 掌握度趋势折线图（教育科研 · Task 10）。
 *
 * 横轴 labels 直接取 `series[i].labels`（Task 3 在每条曲线上保留），
 * 不假设顶层存在 labels；线色来自 `[data-research-app]` 的 `--rw-*` token。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { chartPaletteFrom, useEcharts } from '@/composables/useEcharts'

interface TrendItem {
  name?: string
  values?: Array<number | string | null>
  labels?: string[]
}

const props = defineProps<{ series?: TrendItem[] }>()

const chartEl = ref<HTMLElement | null>(null)
const chart = useEcharts(chartEl)

const items = computed(() =>
  (Array.isArray(props.series) ? props.series : []).filter(
    (item): item is TrendItem => !!item && typeof item === 'object',
  ),
)

const palette = computed(() => chartPaletteFrom(chartEl.value))
const colors = computed(() => [
  palette.value.primary,
  palette.value.success,
  palette.value.warning,
  palette.value.danger,
  palette.value.text3,
])

function colorOf(index: number): string {
  return colors.value[index % colors.value.length]
}

const labels = computed(() => {
  const withLabels = items.value.find((item) => Array.isArray(item.labels) && item.labels.length)
  return (withLabels?.labels ?? []).map((label) => String(label))
})

function finite(value: unknown): number | null {
  if (value == null) return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

const ariaLabel = computed(() => `掌握度趋势：${items.value.map((item) => item.name || '未命名曲线').join('、')}`)

function option() {
  const colorsNow = colors.value
  return {
    tooltip: { trigger: 'axis' },
    grid: { left: 40, right: 14, top: 14, bottom: 26 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: labels.value,
      axisLine: { lineStyle: { color: palette.value.border } },
      axisTick: { show: false },
      axisLabel: { color: palette.value.text3, fontSize: 10 },
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: palette.value.text3, fontSize: 10 },
      splitLine: { lineStyle: { color: palette.value.border } },
    },
    series: items.value.map((item, idx) => ({
      name: item.name || '未命名曲线',
      type: 'line',
      smooth: false,
      symbol: 'circle',
      symbolSize: 4,
      connectNulls: false,
      data: (Array.isArray(item.values) ? item.values : []).map(finite),
      lineStyle: { width: 2, color: colorsNow[idx % colorsNow.length] },
      itemStyle: { color: colorsNow[idx % colorsNow.length] },
    })),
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
.rw-trend {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.rw-trend__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.rw-trend__legend li {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-trend__dot {
  width: 7px;
  height: 7px;
  border-radius: 2px;
}
.rw-trend__chart {
  width: 100%;
  height: 230px;
}
.rw-chart-empty {
  margin: 0;
  padding: 18px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}
</style>
