<template>
  <!-- 引导式解题 v4 §3.5：学生可见的“模型在思考”。
       只显示真实阶段 + 已耗时；组件没有任何 reasoning 字段出口，
       原始思维链/置信度/模型路由一律不进入学生可见面。 -->
  <div
    v-if="active || stageText || elapsedText"
    class="soc-thinking"
    :class="{ 'is-active': active }"
    role="status"
    aria-live="polite"
    data-soc-thinking=""
    :data-thinking-active="active ? '1' : '0'"
  >
    <span v-if="active" class="st-spinner" aria-hidden="true"></span>
    <span class="st-stage">{{ stageText || '正在准备' }}</span>
    <span v-if="elapsedText" class="st-elapsed">· {{ elapsedText }}</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  /** 真实后台阶段文案（检索/求解/核对），由快照或状态事件下发 */
  stage_text: { type: String, default: '' },
  /** 已耗时（毫秒），只做真实展示，不伪造百分比 */
  elapsed_ms: { type: Number, default: 0 },
  /** 是否仍在进行；结束后保留最后阶段与耗时，不再显示活动指示 */
  active: { type: Boolean, default: false },
})

const stageText = computed(() => String(props.stage_text || '').trim())
const elapsedText = computed(() => {
  const ms = Math.max(0, Number(props.elapsed_ms) || 0)
  if (!ms) return ''
  if (ms < 1000) return `${Math.round(ms)} 毫秒`
  return `${Math.round(ms / 1000)} 秒`
})
</script>

<style scoped>
.soc-thinking {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 8px;
  padding: 7px 11px;
  border-radius: var(--radius-md);
  border: 1px dashed rgba(99, 102, 241, 0.28);
  background: rgba(238, 242, 255, 0.55);
  font-size: 12px;
  color: var(--text-secondary, #334155);
}
.st-spinner {
  width: 12px;
  height: 12px;
  flex: 0 0 auto;
  border: 2px solid rgba(99, 102, 241, 0.22);
  border-top-color: #6366f1;
  border-radius: 50%;
  animation: st-spin 0.8s linear infinite;
}
.st-stage {
  font-weight: 600;
  min-width: 0;
}
.st-elapsed {
  color: var(--text-muted, #94a3b8);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
@keyframes st-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .st-spinner { animation: none; }
}
</style>
