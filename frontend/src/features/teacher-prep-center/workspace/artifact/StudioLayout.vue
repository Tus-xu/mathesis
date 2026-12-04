<script setup lang="ts">
/**
 * Studio 分栏骨架（S1）：左对话列 + 右成果栏，全部在备课内容区内布局。
 *
 * - 宽屏：grid `minmax(0,1fr) clamp(420px,40%,560px)`，gap 12，padding 12 16；
 *   高度 = 内容区高度（--pc-viewport-h − --pc-header-h），两列各自内部滚动；
 * - ≤1180px：右栏收为抽屉（展开成果 / 收起成果）；≤760px 抽屉覆盖内容区宽度，
 *   但定位基准是 Studio 容器（备课内容区），不覆盖平台侧栏；
 * - 抽屉 Escape 关闭、Tab 焦点圈定在抽屉内、关闭后焦点回到「展开成果」。
 * - 本组件只做布局与抽屉交互，不读取业务数据；slot 由 PrepWorkspace 注入。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{ sessionId: string; courseTitle?: string }>()

const NARROW_QUERY = '(max-width: 1180px)'

const drawerCourseTitle = computed(() => String(props.courseTitle || '').trim())

const narrow = ref(false)
const drawerOpen = ref(false)
const artifactEl = ref<HTMLElement | null>(null)
const toggleEl = ref<HTMLButtonElement | null>(null)
let mql: MediaQueryList | null = null

function syncNarrow(): void {
  const matches = mql
    ? mql.matches
    : typeof window !== 'undefined' && typeof window.innerWidth === 'number'
      ? window.innerWidth <= 1180
      : false
  narrow.value = matches
  if (!matches) drawerOpen.value = false
}

function focusablesInDrawer(): HTMLElement[] {
  const el = artifactEl.value
  if (!el) return []
  return Array.from(
    el.querySelectorAll<HTMLElement>(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((node) => !node.hasAttribute('disabled') && node.tabIndex >= 0)
}

function focusFirstInDrawer(): void {
  const activeTab = artifactEl.value?.querySelector<HTMLElement>(
    '[role="tab"][aria-selected="true"]',
  )
  // 优先聚焦当前页签/成果内容；「收起成果」是兜底目标，不抢首个焦点。
  const contentTarget = focusablesInDrawer().find(
    (node) => !node.classList.contains('pc-studio__drawer-close'),
  )
  ;(activeTab ?? contentTarget ?? focusablesInDrawer()[0] ?? artifactEl.value)?.focus()
}

async function openDrawer(): Promise<void> {
  drawerOpen.value = true
  await nextTick()
  focusFirstInDrawer()
}

async function closeDrawer(): Promise<void> {
  if (!drawerOpen.value) return
  drawerOpen.value = false
  await nextTick()
  toggleEl.value?.focus()
}

function toggleDrawer(): void {
  if (drawerOpen.value) void closeDrawer()
  else void openDrawer()
}

/** 抽屉内：Escape 关闭 + Tab 焦点循环（不逃逸到对话列）。 */
function onArtifactKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.stopPropagation()
    void closeDrawer()
    return
  }
  if (event.key !== 'Tab') return
  const focusables = focusablesInDrawer()
  if (!focusables.length) return
  const first = focusables[0]
  const last = focusables[focusables.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    mql = window.matchMedia(NARROW_QUERY)
    syncNarrow()
    if (typeof mql.addEventListener === 'function') mql.addEventListener('change', syncNarrow)
    else mql.addListener?.(syncNarrow)
  } else {
    syncNarrow()
  }
})

onBeforeUnmount(() => {
  if (!mql) return
  if (typeof mql.removeEventListener === 'function') mql.removeEventListener('change', syncNarrow)
  else mql.removeListener?.(syncNarrow)
  mql = null
})
</script>

<template>
  <section
    class="pc-studio"
    :class="{ 'pc-studio--narrow': narrow, 'pc-studio--drawer-open': narrow && drawerOpen }"
    data-testid="studio-layout"
    :data-session-id="sessionId"
  >
    <div class="pc-studio__conversation">
      <slot name="conversation" />
    </div>

    <button
      v-if="narrow && !drawerOpen"
      ref="toggleEl"
      type="button"
      class="pc-studio__drawer-toggle"
      data-testid="studio-drawer-toggle"
      aria-controls="pc-studio-artifact"
      :aria-expanded="drawerOpen"
      @click="toggleDrawer"
    >
      展开成果
    </button>

    <div
      v-if="narrow && drawerOpen"
      class="pc-studio__drawer-mask"
      aria-hidden="true"
      @click="closeDrawer"
    ></div>

    <section
      id="pc-studio-artifact"
      ref="artifactEl"
      v-show="!narrow || drawerOpen"
      class="pc-studio__artifact"
      data-testid="studio-artifact"
      aria-label="课堂成果"
      :aria-hidden="narrow && !drawerOpen"
      @keydown="onArtifactKeydown"
    >
      <header v-if="narrow" class="pc-studio__drawer-head">
        <span class="pc-studio__drawer-title">课堂成果</span>
      <span v-if="drawerCourseTitle" class="pc-studio__drawer-course" :title="drawerCourseTitle">{{ drawerCourseTitle }}</span>
        <button type="button" class="pc-studio__drawer-close" @click="closeDrawer">
          收起成果
        </button>
      </header>
      <slot name="artifact" />
    </section>
  </section>
</template>

<style scoped>
.pc-studio {
  /* scoped token 由 tokens/prep.css 的 .pc-studio 块声明；此处只消费，不回写全局。 */
  position: relative;
  box-sizing: border-box;
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(380px, 36%, 520px);
  gap: 16px;
  height: calc(var(--pc-viewport-h, 100vh) - var(--pc-header-h, 56px));
  padding: 14px 18px;
  overflow: hidden;
  background: transparent;
  color: var(--pc-studio-text, #14213a);
  font-family: var(--pc-font);
  font-size: var(--pc-studio-fs, 14px);
  line-height: var(--pc-studio-line-height, 1.6);
}
.pc-studio__conversation {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--pc-panel, #fff);
  border: 1px solid var(--pc-line, #e2e8f0);
  border-radius: var(--pc-radius-card, 18px);
  box-shadow: var(--pc-shadow-card, 0 1px 3px rgba(15, 23, 42, 0.06));
}
.pc-studio__artifact {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--pc-studio-surface, #fff);
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-radius-card, 18px);
  box-shadow: var(--pc-shadow-card, 0 1px 3px rgba(15, 23, 42, 0.06));
}
.pc-studio__drawer-toggle {
  position: absolute;
  top: 20px;
  right: 24px;
  z-index: 5;
  height: 32px;
  padding: 0 14px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-surface, #fff);
  color: var(--pc-studio-accent, #5041e8);
  font-size: 13px;
  font-family: inherit;
  font-weight: 600;
  box-shadow: 0 8px 24px rgba(20, 33, 58, 0.12);
  cursor: pointer;
}
.pc-studio__drawer-toggle:hover {
  border-color: var(--pc-studio-accent, #5041e8);
}
.pc-studio__drawer-toggle:focus-visible,
.pc-studio__drawer-close:focus-visible {
  outline: 2px solid var(--pc-studio-blue, #2463eb);
  outline-offset: 2px;
}
.pc-studio__drawer-mask {
  position: absolute;
  inset: 0;
  z-index: 3;
  background: rgba(20, 33, 58, 0.18);
}
.pc-studio__drawer-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
  padding: 8px 12px 0;
}
.pc-studio__drawer-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--pc-studio-text, #14213a);
}
.pc-studio__drawer-course {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--pc-studio-muted, #8796ad);
}
.pc-studio__drawer-close {
  margin-left: auto;
  height: 28px;
  padding: 0 12px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-surface, #fff);
  color: var(--pc-studio-muted, #8796ad);
  font-size: 12px;
  font-family: inherit;
  cursor: pointer;
}
.pc-studio__drawer-close:hover {
  color: var(--pc-studio-accent, #5041e8);
  border-color: var(--pc-studio-accent, #5041e8);
}

/* 窄屏：抽屉入口悬浮在对话右上，给 slim 头部状态 chip 预留空间（不重叠）。 */
@media (max-width: 900px) {
  .pc-studio__conversation :deep(.pc-conv__studio-head) {
    padding-right: 128px;
  }
}

/* V2 教师消息语言：紫底白字（仅 Studio 作用域；chat 全宽视图保持既有 token）。 */
.pc-studio :deep(.pc-msg--user .pc-msg__bubble) {
  background: var(--pc-primary, #4f46e5);
  border-color: transparent;
  color: #fff;
  border-radius: 16px 16px 4px 16px;
  box-shadow: 0 4px 12px rgba(79, 70, 229, 0.16);
}
.pc-studio :deep(.pc-msg--user .pc-msg__bubble a),
.pc-studio :deep(.pc-msg--user .pc-msg__bubble .katex),
.pc-studio :deep(.pc-msg--user .pc-msg__bubble .pc-msg__md),
.pc-studio :deep(.pc-msg--user .pc-msg__bubble .pc-msg__md p),
.pc-studio :deep(.pc-msg--user .pc-msg__bubble .pc-msg__prose-lead) {
  color: #fff;
}

/* 窄屏：右栏收起为抽屉（定位基准 = Studio 容器，绝不使用 fixed/100vw）。 */
.pc-studio--narrow {
  grid-template-columns: minmax(0, 1fr);
}
.pc-studio--narrow .pc-studio__artifact {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 4;
  /* 窄屏抽屉铺满内容区（不留 15px 聊天亮条），但仍以 Studio 容器为界、不覆盖平台侧栏。 */
  width: 100%;
  box-shadow: 0 18px 48px rgba(20, 33, 58, 0.18);
}
@media (max-width: 760px) {
  .pc-studio--narrow .pc-studio__artifact {
    left: 0;
    width: auto;
  }
}
</style>
