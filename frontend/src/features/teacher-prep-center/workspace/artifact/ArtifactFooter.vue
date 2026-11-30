<script setup lang="ts">
/**
 * 成果面板底部状态条（S2）：真实保存时间 / 任务状态 + 页签主按钮。
 *
 * - `savedAt` 只传服务端持久化时间（如 deck.updated_at）；无真实值则整段状态隐藏；
 * - `statusText` 由 ArtifactPane 按真实 store 状态派生（保存中/失败/待保存数）；
 * - `primaryLabel` 为 null 时不渲染主按钮（教学设计/教材依据页签无深层编辑入口）。
 */
import { computed } from 'vue'

const props = defineProps<{
  savedAt: string | null
  statusText: string
  primaryLabel: string | null
}>()

defineEmits<{
  (e: 'primary'): void
}>()

/** 服务端时间 → 本地 HH:MM；无效时间诚实返回 null（不编造）。 */
const savedClock = computed(() => {
  if (!props.savedAt) return null
  const d = new Date(props.savedAt)
  if (Number.isNaN(d.getTime())) return null
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
})

const statusLabel = computed(() => (props.statusText || '').trim())
const showStatus = computed(() => !!savedClock.value || !!statusLabel.value)
</script>

<template>
  <footer class="pc-at-footer" data-testid="artifact-footer">
    <div v-if="showStatus" class="pc-at-footer__status" data-testid="artifact-footer-status">
      <span v-if="savedClock" class="pc-at-footer__saved">草稿 · 已保存 {{ savedClock }}</span>
      <span v-if="statusLabel" class="pc-at-footer__chip">{{ statusLabel }}</span>
    </div>
    <button
      v-if="primaryLabel"
      type="button"
      class="pc-at-footer__primary"
      data-testid="artifact-footer-primary"
      @click="$emit('primary')"
    >
      {{ primaryLabel }}
    </button>
  </footer>
</template>

<style scoped>
.pc-at-footer {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
  min-height: 44px;
  /* 右侧为平台 Dock（悬浮 AI 助手 + 圆形按钮）预留安全区，避免主按钮被遮挡。 */
  padding: 7px 96px 7px 12px;
  border-top: 1px solid var(--pc-studio-line, #e1e8f1);
  background: var(--pc-studio-surface, #fff);
  font-family: var(--pc-font);
}
.pc-at-footer__status {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
}
.pc-at-footer__saved {
  font-size: 12px;
  color: var(--pc-studio-muted, #8796ad);
  white-space: nowrap;
}
.pc-at-footer__chip {
  padding: 1px 8px;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-bg, #f4f7fa);
  color: var(--pc-studio-text, #14213a);
  font-size: 11.5px;
  line-height: 18px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.pc-at-footer__primary {
  margin-left: auto;
  flex: none;
  height: 30px;
  padding: 0 14px;
  border: none;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-accent, #5041e8);
  color: #fff;
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
}
.pc-at-footer__primary:hover {
  background: var(--pc-studio-accent-hover, #4335cf);
}
.pc-at-footer__primary:focus-visible {
  outline: 2px solid var(--pc-studio-blue, #2463eb);
  outline-offset: 2px;
}
</style>
