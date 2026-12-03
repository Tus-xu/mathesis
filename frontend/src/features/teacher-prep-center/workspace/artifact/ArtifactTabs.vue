<script setup lang="ts">
/**
 * 成果面板四页签（S1 壳层）。
 *
 * 无障碍契约：role=tablist/tab + aria-selected + aria-controls + roving tabindex；
 * 左右方向键循环移动，Home/End 跳首尾（WAI-ARIA Tabs 模式）。
 * 组件只负责选中态发布（update:modelValue），URL 写入由 ArtifactPane 统一处理。
 */
import { nextTick, ref } from 'vue'
import type { ComponentPublicInstance } from 'vue'
import { STUDIO_TABS, type StudioTabKey } from './types'

const props = withDefaults(
  defineProps<{
    modelValue: StudioTabKey
    ariaLabel?: string
  }>(),
  { ariaLabel: '课堂成果页签' },
)

const emit = defineEmits<{
  (e: 'update:modelValue', key: StudioTabKey): void
}>()

const tabEls = ref<(HTMLButtonElement | null)[]>([])

function setTabEl(el: Element | ComponentPublicInstance | null, index: number): void {
  tabEls.value[index] = el instanceof HTMLButtonElement ? el : null
}

function select(key: StudioTabKey): void {
  if (key !== props.modelValue) emit('update:modelValue', key)
}

function focusTab(index: number): void {
  void nextTick(() => tabEls.value[index]?.focus())
}

function onKeydown(event: KeyboardEvent, index: number): void {
  const count = STUDIO_TABS.length
  let next = -1
  if (event.key === 'ArrowRight') next = (index + 1) % count
  else if (event.key === 'ArrowLeft') next = (index - 1 + count) % count
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = count - 1
  if (next < 0 || next === index) return
  event.preventDefault()
  emit('update:modelValue', STUDIO_TABS[next].key)
  focusTab(next)
}
</script>

<template>
  <div class="pc-studio-tabs" role="tablist" :aria-label="ariaLabel">
    <button
      v-for="(tab, index) in STUDIO_TABS"
      :id="`pc-studio-tab-${tab.key}`"
      :key="tab.key"
      :ref="(el) => setTabEl(el, index)"
      type="button"
      role="tab"
      class="pc-studio-tab"
      :class="{ 'is-active': tab.key === modelValue }"
      :aria-selected="tab.key === modelValue"
      :aria-controls="`pc-studio-panel-${tab.key}`"
      :tabindex="tab.key === modelValue ? 0 : -1"
      @click="select(tab.key)"
      @keydown="onKeydown($event, index)"
    >
      {{ tab.label }}
    </button>
  </div>
</template>

<style scoped>
.pc-studio-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 10px 12px;
  overflow-x: auto;
  border-bottom: 1px solid var(--pc-studio-line, #e1e8f1);
  background: var(--pc-studio-surface, #fff);
  font-family: var(--pc-font);
  scrollbar-width: none;
}
.pc-studio-tabs::-webkit-scrollbar {
  display: none;
}
.pc-studio-tab {
  flex: none;
  height: 34px;
  padding: 0 14px;
  border: none;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: transparent;
  color: var(--pc-studio-muted, #8796ad);
  font-size: 14px;
  font-family: inherit;
  line-height: var(--pc-studio-line-height, 1.6);
  white-space: nowrap;
  cursor: pointer;
}
.pc-studio-tab:hover {
  color: var(--pc-studio-text, #14213a);
  background: var(--pc-primary-softer, #f7f8ff);
}
.pc-studio-tab.is-active {
  color: var(--pc-studio-accent, #5041e8);
  background: var(--pc-studio-accent-soft, #eeeefe);
  font-weight: 600;
}
.pc-studio-tab:focus-visible {
  outline: 2px solid var(--pc-studio-blue, #2463eb);
  outline-offset: 2px;
}
</style>
