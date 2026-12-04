<template>
  <div class="rw-edu-empty" data-edu-empty>
    <span class="rw-edu-empty__icon" aria-hidden="true">
      <component :is="iconComp" />
    </span>
    <h3 class="rw-edu-empty__title">{{ title }}</h3>
    <p v-if="description" class="rw-edu-empty__desc">{{ description }}</p>
    <div v-if="$slots.action" class="rw-edu-empty__action">
      <slot name="action" />
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * 教育科研诚实空态（Task 9）。
 *
 * 只表达「当前没有可用数据 / 功能尚未开放」，不填占位数字、不放假按钮。
 * 动作由调用方通过 `#action` 提供，并且必须是真实可执行动作（刷新 / 导航）。
 */
import { computed, type Component } from 'vue'
import { FileTrayOutline } from '@vicons/ionicons5'

const props = defineProps<{
  title: string
  description?: string
  icon?: Component
}>()

const iconComp = computed<Component>(() => props.icon ?? FileTrayOutline)
</script>

<style scoped>
.rw-edu-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 44px 24px;
  border: var(--rw-border-w) dashed var(--rw-border-strong);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
}
.rw-edu-empty__icon {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border-radius: var(--rw-radius-md);
  background: var(--rw-inset);
  color: var(--rw-text-3);
}
.rw-edu-empty__icon :deep(svg) {
  width: 22px;
  height: 22px;
}
.rw-edu-empty__title {
  margin: 12px 0 0;
  font-size: var(--rw-fs-h2);
  font-weight: var(--rw-fw-bold);
  color: var(--rw-text);
}
.rw-edu-empty__desc {
  max-width: 420px;
  margin: 6px 0 0;
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
  color: var(--rw-text-3);
}
.rw-edu-empty__action {
  margin-top: 14px;
}
</style>
