<script setup lang="ts">
/**
 * 对话消息图片附件（S4）。
 *
 * 只呈现服务端真实事实：
 * - `url` 为读取时重签的短期 GET URL（无 URL 时显示占位，不裂图/不报错）；
 * - `analysis_status` 映射「识别中 / 已识别 / 未识别（模型不可用）」，不伪造结果；
 * - `analysis` 默认折叠，展开后附「AI 识别，仅供参考」低信任提示；
 * - 点击缩略图在新标签打开原图（rel=noopener noreferrer）。
 */
import { ref } from 'vue'
import { cleanInlineSlice } from '@/features/teacher-prep-center/math/sliceMarkdown'
import KatexText from '@/features/teacher-prep-center/math/KatexText.vue'
import type { MessageAttachment } from './useConversation'

const props = withDefaults(defineProps<{ attachments?: MessageAttachment[] }>(), {
  attachments: () => [],
})

const openKey = ref<string | null>(null)

function itemKey(item: MessageAttachment, index: number): string {
  return item.key || `attachment-${index}`
}
function displayName(item: MessageAttachment, index: number): string {
  return (item.name || '').trim() || `图片 ${index + 1}`
}
function statusText(item: MessageAttachment): string {
  switch (item.analysis_status) {
    case 'pending':
      return '识别中'
    case 'done':
      return '已识别'
    case 'failed':
      return '未识别（模型不可用）'
    default:
      return ''
  }
}
function formatSize(size: number | null | undefined): string {
  if (typeof size !== 'number' || !Number.isFinite(size) || size <= 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(0)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}
function toggleAnalysis(key: string): void {
  openKey.value = openKey.value === key ? null : key
}
</script>

<template>
  <section v-if="attachments.length" class="pc-attach" data-testid="attachment-card">
    <div
      v-for="(item, index) in attachments"
      :key="itemKey(item, index)"
      class="pc-attach__item"
      data-testid="attachment-item"
    >
      <a
        v-if="item.url"
        :href="item.url"
        target="_blank"
        rel="noopener noreferrer"
        class="pc-attach__thumb"
        data-testid="attachment-open"
        :title="`在新标签打开 ${displayName(item, index)}`"
      >
        <img
          :src="item.url"
          :alt="displayName(item, index)"
          loading="lazy"
          class="pc-attach__img"
          data-testid="attachment-image"
        />
      </a>
      <span
        v-else
        class="pc-attach__thumb pc-attach__thumb--empty"
        data-testid="attachment-placeholder"
        :title="displayName(item, index)"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.5" />
          <circle cx="9" cy="10" r="1.7" fill="currentColor" />
          <path d="m5.5 17 4.4-4.3 3 2.8 2.6-2.2 3 3.7" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span class="pc-attach__empty-text">图片</span>
      </span>

      <div class="pc-attach__meta">
        <span class="pc-attach__name" :title="displayName(item, index)">{{ displayName(item, index) }}</span>
        <span
          v-if="statusText(item)"
          class="pc-attach__status"
          :class="`is-${item.analysis_status || 'pending'}`"
          data-testid="attachment-status"
        >
          <span v-if="item.analysis_status === 'pending'" class="pc-attach__dot" aria-hidden="true"></span>
          {{ statusText(item) }}
        </span>
        <span v-if="formatSize(item.size)" class="pc-attach__dim">{{ formatSize(item.size) }}</span>
      </div>

      <button
        v-if="item.analysis"
        type="button"
        class="pc-attach__toggle"
        data-testid="attachment-analysis-toggle"
        :aria-expanded="openKey === itemKey(item, index)"
        @click="toggleAnalysis(itemKey(item, index))"
      >
        {{ openKey === itemKey(item, index) ? '收起识别结果' : '查看识别结果' }}
      </button>
      <div
        v-if="item.analysis && openKey === itemKey(item, index)"
        class="pc-attach__analysis"
        data-testid="attachment-analysis"
      >
        <KatexText class="pc-attach__analysis-text" :text="cleanInlineSlice(item.analysis)" />
        <p class="pc-attach__analysis-hint">AI 识别，仅供参考</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.pc-attach {
  display: grid;
  /* auto-fit：单图占满卡片宽度（分析正文不挤在 200px 窄列）；多图自动分列 */
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
  width: 100%;
  max-width: 420px;
  margin-top: 6px;
  font-family: var(--pc-font, inherit);
}
.pc-attach__item {
  min-width: 0;
  padding: 6px;
  border: 1px solid var(--pc-line, #e5e9f2);
  border-radius: 10px;
  background: var(--pc-panel, #fff);
  text-align: left;
}
.pc-attach__thumb {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  aspect-ratio: 4 / 3;
  overflow: hidden;
  border-radius: 7px;
  background: var(--pc-bg, #f6f8fb);
  color: var(--pc-text-faint, #9ca3af);
  text-decoration: none;
}
.pc-attach__thumb--empty {
  gap: 4px;
  border: 1px dashed var(--pc-line, #d6ddea);
  box-sizing: border-box;
}
.pc-attach__thumb--empty svg {
  width: 22px;
  height: 22px;
}
.pc-attach__empty-text {
  font-size: 11px;
}
.pc-attach__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.pc-attach__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  margin-top: 5px;
  min-width: 0;
}
.pc-attach__name {
  flex: 1 1 100%;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--pc-text-2, #1f2937);
}
.pc-attach__status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--pc-text-muted, #6b7280);
}
.pc-attach__status.is-done {
  color: #15803d;
}
.pc-attach__status.is-failed {
  color: var(--pc-warning, #b45309);
}
.pc-attach__dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
  animation: pc-attach-pulse 1.1s ease-in-out infinite;
}
@keyframes pc-attach-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.25;
  }
}
.pc-attach__dim {
  font-size: 10.5px;
  color: var(--pc-text-faint, #9ca3af);
}
.pc-attach__toggle {
  margin-top: 4px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--pc-primary, #2563eb);
  font-size: 11.5px;
  font-family: inherit;
  cursor: pointer;
}
.pc-attach__toggle:hover {
  text-decoration: underline;
}
.pc-attach__analysis {
  margin-top: 4px;
  padding: 6px 8px;
  max-height: 260px;
  overflow: auto;
  border-radius: 8px;
  background: var(--pc-bg, #f6f8fb);
}
.pc-attach__analysis-text {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--pc-text-2, #1f2937);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.pc-attach__analysis-hint {
  margin: 3px 0 0;
  font-size: 10.5px;
  color: var(--pc-text-faint, #9ca3af);
}
</style>
