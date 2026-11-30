<script setup lang="ts">
/**
 * 成果面板空态（S1 壳层）。
 *
 * 只呈现「该页签承载什么」的说明；有真实产物时不得使用本组件冒充空态，
 * 是否渲染空态由上层按真实快照决定。actionLabel 仅在存在真实动作时传入。
 */
defineProps<{
  title: string
  description: string
  actionLabel?: string
}>()

defineEmits<{
  (e: 'action'): void
}>()
</script>

<template>
  <div class="pc-studio-empty" data-testid="artifact-empty">
    <span class="pc-studio-empty__icon" aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <rect x="3.2" y="4.2" width="17.6" height="13.2" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.5" />
        <path d="M3.6 13.4h5.1l1.6 2.3h4.6l1.6-2.3h3.9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
        <path d="M8.4 20.2h7.2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
      </svg>
    </span>
    <p class="pc-studio-empty__title">{{ title }}</p>
    <p class="pc-studio-empty__desc">{{ description }}</p>
    <button
      v-if="actionLabel"
      type="button"
      class="pc-studio-empty__action"
      @click="$emit('action')"
    >
      {{ actionLabel }}
    </button>
  </div>
</template>

<style scoped>
.pc-studio-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 240px;
  height: 100%;
  padding: 32px 24px;
  text-align: center;
  box-sizing: border-box;
  color: var(--pc-studio-text, #14213a);
  font-family: var(--pc-font);
}
.pc-studio-empty__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  margin-bottom: 12px;
  border-radius: var(--pc-studio-radius-lg, 14px);
  background: var(--pc-studio-accent-soft, #eeeefe);
  color: var(--pc-studio-accent, #5041e8);
}
.pc-studio-empty__icon svg {
  width: 26px;
  height: 26px;
}
.pc-studio-empty__title {
  margin: 0 0 6px;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.5;
}
.pc-studio-empty__desc {
  margin: 0;
  max-width: 320px;
  color: var(--pc-studio-muted, #8796ad);
  font-size: 13px;
  line-height: var(--pc-studio-line-height, 1.6);
}
.pc-studio-empty__action {
  margin-top: 14px;
  height: 32px;
  padding: 0 14px;
  border: none;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-accent, #5041e8);
  color: #fff;
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
}
.pc-studio-empty__action:hover {
  background: var(--pc-studio-accent-hover, #4335cf);
}
</style>
