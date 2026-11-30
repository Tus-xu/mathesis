<script setup lang="ts">
/**
 * 对话内生成进度卡（S3 · 派生视图，不写数据库）。
 *
 * 只呈现真实状态：
 * - stage 来自服务端 enrich 作业阶段 / useGenerate 真实阶段文案；
 * - done / total 只来自 enrich 作业 durable `progress` 事件（n/N）；
 * - failed 只来自 enrich_result.errors 的真实失败页数。
 * 无真实总数（total = 0）时不显示 `0 / 0` 假数字；无真实值时父组件不渲染本卡。
 */
import { computed } from 'vue'

const props = defineProps<{
  stage: string
  done: number
  total: number
  failed: number
}>()

const stageText = computed(() => props.stage.trim() || '正在生成课件…')
const hasProgress = computed(() => Number.isFinite(props.total) && props.total > 0)
</script>

<template>
  <section
    class="pc-genprogress"
    data-testid="generation-progress"
    role="status"
    aria-live="polite"
  >
    <span class="pc-genprogress__spinner" aria-hidden="true"></span>
    <div class="pc-genprogress__body">
      <p class="pc-genprogress__stage">{{ stageText }}</p>
      <p v-if="hasProgress" class="pc-genprogress__count">
        已完成 {{ Math.max(0, Math.min(done, total)) }} / {{ total }} 页
      </p>
      <p v-if="failed > 0" class="pc-genprogress__failed">
        {{ failed }} 页生成失败，已完成页已保留
      </p>
    </div>
  </section>
</template>

<style scoped>
.pc-genprogress {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  align-self: stretch;
  padding: 10px 14px;
  border: 1px solid var(--pc-primary-soft, #dbe7ff);
  border-radius: var(--pc-radius-btn, 8px);
  background: var(--pc-primary-softer, #f5f8ff);
  font-family: var(--pc-font);
}
.pc-genprogress__spinner {
  flex: none;
  width: 16px;
  height: 16px;
  margin-top: 2px;
  border: 2px solid var(--pc-primary, #2563eb);
  border-top-color: transparent;
  border-radius: 50%;
  animation: pc-genprogress-spin 0.8s linear infinite;
}
@keyframes pc-genprogress-spin {
  to {
    transform: rotate(360deg);
  }
}
.pc-genprogress__body {
  min-width: 0;
}
.pc-genprogress__stage {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--pc-text, #111827);
  overflow-wrap: anywhere;
}
.pc-genprogress__count {
  margin: 2px 0 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--pc-primary, #2563eb);
  font-variant-numeric: tabular-nums;
}
.pc-genprogress__failed {
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--pc-warning, #d97706);
}
</style>
