<script setup lang="ts">
/**
 * 对话内页预览卡（S3 · 派生视图，不写数据库）。
 *
 * - 数据只来自真实 deck store 的 slides / currentIndex；
 * - 缩略图为真实 `SlideThumb`（DOM 画布等比预览），因此明确标注「画布预览」，
 *   不冒充 8200 `PAGE_PNG` 最终渲染页图；
 * - 点击页卡 / 左右翻页 emit `select(index)`，由父组件同步 deck store 当前页，
 *   composer 的「当前引用」chip 随之更新。
 */
import { computed } from 'vue'
import SlideThumb from '@/features/teacher-prep-center/ppt/SlideThumb.vue'
import { isCoverSlide, sanitizeDeckText } from '@/features/teacher-prep-center/stores/deckEditor'
import type { DeckSlide } from '@/features/teacher-prep-center/api/deckApi'

const props = defineProps<{
  slides: DeckSlide[]
  index: number
}>()

const emit = defineEmits<{ select: [index: number] }>()

const safeIndex = computed(() => {
  if (!props.slides.length) return 0
  const i = Number.isFinite(props.index) ? Math.trunc(props.index) : 0
  return Math.max(0, Math.min(i, props.slides.length - 1))
})

const current = computed<DeckSlide | null>(() => props.slides[safeIndex.value] ?? null)

const pageNo = computed(() => safeIndex.value + 1)

const titleText = computed(() => {
  const raw = sanitizeDeckText(current.value?.title)
  return raw || `第 ${pageNo.value} 页`
})

/** 非封面页序（与画布序号徽标同源；封面为 0）。 */
const ordinal = computed(() => {
  const slide = current.value
  if (!slide || isCoverSlide(slide)) return 0
  let n = 0
  for (let i = 0; i <= safeIndex.value; i += 1) {
    if (!isCoverSlide(props.slides[i])) n += 1
  }
  return n
})

function select(index: number): void {
  if (!props.slides.length) return
  const next = Math.max(0, Math.min(index, props.slides.length - 1))
  emit('select', next)
}
</script>

<template>
  <section v-if="slides.length && current" class="pc-slidepreview" data-testid="slide-preview-card">
    <header class="pc-slidepreview__head">
      <p class="pc-slidepreview__title">第 {{ pageNo }} 页 · {{ titleText }}</p>
      <span
        class="pc-slidepreview__badge"
        title="画布预览：基于 DOM 画布的等比预览，不是 8200 最终渲染页图"
      >
        画布预览
      </span>
    </header>

    <button
      type="button"
      class="pc-slidepreview__thumb"
      data-testid="slide-preview-thumb"
      :aria-label="`查看第 ${pageNo} 页：${titleText}（画布预览）`"
      @click="select(safeIndex)"
    >
      <SlideThumb :slide="current" :ordinal="ordinal" />
    </button>

    <footer class="pc-slidepreview__foot">
      <button
        type="button"
        class="pc-slidepreview__nav"
        data-testid="slide-preview-prev"
        aria-label="上一页"
        :disabled="safeIndex <= 0"
        @click="select(safeIndex - 1)"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M10 3.5 5.5 8 10 12.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
      <span class="pc-slidepreview__pager" aria-live="polite">{{ pageNo }} / {{ slides.length }}</span>
      <button
        type="button"
        class="pc-slidepreview__nav"
        data-testid="slide-preview-next"
        aria-label="下一页"
        :disabled="safeIndex >= slides.length - 1"
        @click="select(safeIndex + 1)"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
      <span class="pc-slidepreview__hint">点击设为当前引用</span>
    </footer>
  </section>
</template>

<style scoped>
.pc-slidepreview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-self: stretch;
  padding: 10px 12px 8px;
  background: var(--pc-panel, #fff);
  border: 1px solid var(--pc-line, #e5e9f2);
  border-radius: var(--pc-radius-panel, 14px);
  box-shadow: var(--pc-shadow-card, 0 1px 2px rgba(15, 23, 42, 0.04));
  font-family: var(--pc-font);
}
.pc-slidepreview__head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.pc-slidepreview__title {
  flex: 1;
  min-width: 0;
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--pc-text, #111827);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pc-slidepreview__badge {
  flex: none;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--pc-primary-soft, #eff4ff);
  color: var(--pc-primary, #2563eb);
  font-size: 11px;
  line-height: 1.7;
  cursor: help;
}
.pc-slidepreview__thumb {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 9;
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--pc-line, #e5e9f2);
  border-radius: var(--pc-radius-btn, 8px);
  background: #fff;
  cursor: pointer;
}
.pc-slidepreview__thumb:hover,
.pc-slidepreview__thumb:focus-visible {
  border-color: var(--pc-primary, #2563eb);
  outline: none;
}
.pc-slidepreview__thumb:focus-visible {
  box-shadow: 0 0 0 2px var(--pc-primary-soft, #eff4ff);
}
.pc-slidepreview__foot {
  display: flex;
  align-items: center;
  gap: 6px;
}
.pc-slidepreview__nav {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 24px;
  padding: 0;
  border: 1px solid var(--pc-line, #e5e9f2);
  border-radius: 999px;
  background: var(--pc-panel, #fff);
  color: var(--pc-text-2, #1f2937);
  cursor: pointer;
}
.pc-slidepreview__nav:hover:not(:disabled) {
  border-color: var(--pc-primary, #2563eb);
  color: var(--pc-primary, #2563eb);
}
.pc-slidepreview__nav:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.pc-slidepreview__nav svg {
  width: 12px;
  height: 12px;
}
.pc-slidepreview__pager {
  font-size: 12px;
  color: var(--pc-text-muted, #6b7280);
  font-variant-numeric: tabular-nums;
}
.pc-slidepreview__hint {
  margin-left: auto;
  font-size: 11px;
  color: var(--pc-text-faint, #9ca3af);
}
</style>
