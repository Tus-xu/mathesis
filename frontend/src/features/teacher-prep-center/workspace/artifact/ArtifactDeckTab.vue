<script setup lang="ts">
/**
 * PPT 课件页签（S2）：真实 deck 只读预览。
 *
 * - 数据唯一来源 = 工作区快照 `artifact.teaching_deck` → `deckEditor.syncFromWorkspace`
 *   （与 DeckPane 同源，选中页/页数/保存时间不复制一份状态）；
 * - 大页 = 真实 `SlideCanvas`（980×551 底座按容器宽度等比缩放，不溢出右栏）；
 * - 缩略图 = 真实 `SlideThumb` 微缩，选中页蓝框；点击/翻页 emit `select-page(index)`
 *   由 ArtifactPane 统一写回 deckEditor（双向同步当前引用）；
 * - 「本次修改」只展示 store/change_log 的真实内容；没有则诚实显示「尚未修改」。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'
import { useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'
import SlideCanvas from '@/features/teacher-prep-center/ppt/SlideCanvas.vue'
import SlideThumb from '@/features/teacher-prep-center/ppt/SlideThumb.vue'
import ArtifactEmpty from './ArtifactEmpty.vue'

const emit = defineEmits<{
  (e: 'select-page', index: number): void
  (e: 'open-editor'): void
}>()

const prep = usePrepSessionStore()
const deckStore = useDeckEditorStore()

/* 工作区快照 → deck 编辑 store（与 DeckPane 同一同步口径；无 deck 时诚实清空）。 */
watch(
  () => prep.current?.artifact.teaching_deck ?? null,
  (deck) => {
    deckStore.syncFromWorkspace(deck)
  },
  { immediate: true, deep: false },
)

const empty = computed(() => !deckStore.deckId || deckStore.pageCount === 0)
const currentSlide = computed(() => deckStore.currentSlide)
const deckTitle = computed(() => deckStore.deckTitle)
const revisionText = computed(() => (deckStore.revision > 0 ? `v${deckStore.revision}` : ''))

const currentTitle = computed(() => {
  const t = (currentSlide.value?.title || '').trim()
  return t || `第 ${deckStore.currentIndex + 1} 页`
})

/** 本次修改摘要：待保存队列 / 保存失败 / 最近 change_log；都没有 → 尚未修改。 */
const changeText = computed(() => {
  if (deckStore.pendingPatchCount > 0) return `${deckStore.pendingPatchCount} 处修改待保存`
  if (deckStore.saveState === 'error') {
    return deckStore.saveError ? `保存失败：${deckStore.saveError}` : '保存失败'
  }
  const log = deckStore.deck?.change_log
  if (Array.isArray(log) && log.length) {
    const last = log[log.length - 1]
    const text = String(last?.summary || last?.kind || '').trim()
    if (text) return last?.revision ? `v${last.revision} · ${text}` : text
  }
  return '尚未修改'
})

/* ── 大页等比缩放：980×551 底座按容器实测宽度缩放（不溢出、不横向滚动）── */
const SLIDE_W = 980
const SLIDE_H = 551
const stageEl = ref<HTMLElement | null>(null)
const scale = ref(0.42)
let ro: ResizeObserver | null = null

function measure() {
  const w = stageEl.value?.clientWidth ?? 0
  if (w > 0) scale.value = Math.min(1, w / SLIDE_W)
}

onMounted(() => {
  measure()
  if (typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(measure)
    if (stageEl.value) ro.observe(stageEl.value)
  }
})
onBeforeUnmount(() => {
  ro?.disconnect()
  ro = null
})

const stageStyle = computed(() => ({ aspectRatio: `${SLIDE_W} / ${SLIDE_H}` }))

function prevPage() {
  if (deckStore.currentIndex > 0) emit('select-page', deckStore.currentIndex - 1)
}
function nextPage() {
  if (deckStore.currentIndex < deckStore.pageCount - 1) emit('select-page', deckStore.currentIndex + 1)
}
</script>

<template>
  <section class="pc-at-deck" data-testid="artifact-deck-tab">
    <ArtifactEmpty
      v-if="empty"
      title="课件尚未生成"
      description="确认教学大纲后，页面将在这里逐张出现。"
    />
    <template v-else>
      <header class="pc-at-deck__head">
        <span class="pc-at-deck__deck-title">{{ deckTitle }}</span>
        <span v-if="revisionText" class="pc-at-deck__rev">{{ revisionText }}</span>
      </header>

      <div ref="stageEl" class="pc-at-deck__stage" data-testid="deck-stage" :style="stageStyle">
        <div class="pc-at-deck__canvas" :style="{ transform: `scale(${scale})` }">
          <SlideCanvas
            v-if="currentSlide"
            :key="currentSlide.id"
            :slide="currentSlide"
            :deck-title="deckTitle"
            :index="deckStore.currentIndex"
            :ordinal="deckStore.slideOrdinals[deckStore.currentIndex] || 0"
          />
        </div>
      </div>

      <div class="pc-at-deck__bar">
        <button
          type="button"
          class="pc-at-deck__nav"
          aria-label="上一页"
          :disabled="deckStore.currentIndex <= 0"
          @click="prevPage"
        >‹</button>
        <span class="pc-at-deck__pager" data-testid="deck-pager">{{ deckStore.currentIndex + 1 }} / {{ deckStore.pageCount }}</span>
        <button
          type="button"
          class="pc-at-deck__nav"
          aria-label="下一页"
          :disabled="deckStore.currentIndex >= deckStore.pageCount - 1"
          @click="nextPage"
        >›</button>
        <span class="pc-at-deck__page-title" data-testid="deck-title">{{ currentTitle }}</span>
      </div>

      <div class="pc-at-deck__thumbs" role="list" aria-label="课件页缩略图">
        <button
          v-for="(slide, i) in deckStore.slides"
          :key="slide.id"
          type="button"
          class="pc-at-deck__thumb"
          :class="{ 'is-active': i === deckStore.currentIndex }"
          data-testid="deck-thumb"
          role="listitem"
          :aria-pressed="i === deckStore.currentIndex"
          :title="`第 ${i + 1} 页`"
          @click="emit('select-page', i)"
        >
          <span class="pc-at-deck__thumb-canvas">
            <SlideThumb
              :slide="slide"
              :deck-title="deckTitle"
              :ordinal="deckStore.slideOrdinals[i] || 0"
            />
          </span>
          <span class="pc-at-deck__thumb-no">{{ i + 1 }}</span>
        </button>
      </div>

      <div class="pc-at-deck__change" data-testid="deck-change">
        <span class="pc-at-deck__change-label">本次修改</span>
        <span class="pc-at-deck__change-text">{{ changeText }}</span>
      </div>

      <div class="pc-at-deck__actions">
        <button
          type="button"
          class="pc-at-deck__open"
          data-testid="deck-open-editor"
          @click="emit('open-editor')"
        >
          打开 PPT 编辑器
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.pc-at-deck {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 100%;
  font-family: var(--pc-font);
  color: var(--pc-studio-text, #14213a);
}
.pc-at-deck__head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.pc-at-deck__deck-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13.5px;
  font-weight: 600;
}
.pc-at-deck__rev {
  flex: none;
  padding: 1px 8px;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-accent-soft, #eeeefe);
  color: var(--pc-studio-accent, #5041e8);
  font-size: 11.5px;
  line-height: 18px;
}
.pc-at-deck__stage {
  position: relative;
  width: 100%;
  max-width: 100%;
  overflow: hidden;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: #fff;
}
.pc-at-deck__canvas {
  position: absolute;
  top: 0;
  left: 0;
  width: 980px;
  height: 551px;
  transform-origin: top left;
  pointer-events: none;
}
.pc-at-deck__bar {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.pc-at-deck__nav {
  flex: none;
  width: 26px;
  height: 26px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: 8px;
  background: var(--pc-studio-surface, #fff);
  color: var(--pc-studio-text, #14213a);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}
.pc-at-deck__nav:disabled {
  color: var(--pc-studio-muted, #8796ad);
  cursor: not-allowed;
}
.pc-at-deck__pager {
  flex: none;
  font-size: 12.5px;
  color: var(--pc-studio-muted, #8796ad);
  font-variant-numeric: tabular-nums;
}
.pc-at-deck__page-title {
  min-width: 0;
  margin-left: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
}
.pc-at-deck__thumbs {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 4px;
  scrollbar-width: thin;
}
.pc-at-deck__thumb {
  position: relative;
  flex: none;
  width: 132px;
  padding: 3px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: 8px;
  background: var(--pc-studio-surface, #fff);
  cursor: pointer;
}
.pc-at-deck__thumb.is-active {
  border: 2px solid var(--pc-studio-blue, #2463eb);
  padding: 2px;
  background: var(--pc-studio-accent-soft, #eeeefe);
}
.pc-at-deck__thumb-canvas {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 9;
  overflow: hidden;
  border-radius: 5px;
  background: #fff;
  line-height: 0;
}
.pc-at-deck__thumb-no {
  position: absolute;
  right: 6px;
  bottom: 4px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: rgba(20, 33, 58, 0.72);
  color: #fff;
  font-size: 10.5px;
  line-height: 16px;
  text-align: center;
}
.pc-at-deck__change {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: var(--pc-studio-bg, #f4f7fa);
}
.pc-at-deck__change-label {
  flex: none;
  font-size: 12px;
  font-weight: 600;
  color: var(--pc-studio-muted, #8796ad);
}
.pc-at-deck__change-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
  color: var(--pc-studio-text, #14213a);
}
.pc-at-deck__actions {
  display: flex;
  justify-content: flex-end;
  margin-top: auto;
}
.pc-at-deck__open {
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
.pc-at-deck__open:hover {
  background: var(--pc-studio-accent-hover, #4335cf);
}
</style>
