<script setup lang="ts">
/**
 * 成果面板容器（S1 壳层 + S2 真实产物接驳）。
 *
 * - 页签切换写 URL：/teacher-v3/prep/w/:id/{ppt|plan|classroom|materials}（刷新保留）；
 * - 各页签渲染真实只读产物：PPT（deckEditor）/ 教案（lesson plan spec）/
 *   教学设计（blueprint lesson_flow）/ 教材依据（workspace evidence 快照）；
 * - 底部 footer：保存时间/状态来自真实 store；PPT/教案页签主按钮进入既有全宽编辑器；
 * - 面板 ID / aria-labelledby 与 ArtifactTabs 的 aria-controls 成对。
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'
import ArtifactDeckTab from './ArtifactDeckTab.vue'
import ArtifactDesignTab from './ArtifactDesignTab.vue'
import ArtifactFooter from './ArtifactFooter.vue'
import ArtifactPlanTab from './ArtifactPlanTab.vue'
import ArtifactSourcesTab from './ArtifactSourcesTab.vue'
import ArtifactTabs from './ArtifactTabs.vue'
import { STUDIO_TABS, type StudioTabKey } from './types'

const props = defineProps<{
  sessionId: string
  tab: StudioTabKey
}>()

const router = useRouter()
const deckStore = useDeckEditorStore()

function onTabChange(key: StudioTabKey): void {
  if (key === props.tab || !props.sessionId) return
  void router.replace(`/teacher-v3/prep/w/${props.sessionId}/${key}`)
}

/* 选中页双向同步：PPT 页签缩略图/翻页 → deckEditor（与对话侧当前引用共享同一状态）。 */
function onSelectPage(index: number): void {
  deckStore.selectPage(index)
}

/* 深度编辑仍走既有全宽编辑器路由（设计 §4.3）。 */
function openPptEditor(): void {
  if (!props.sessionId) return
  void router.push(`/teacher-v3/prep/w/${props.sessionId}/pptedit`)
}
function openPlanEditor(): void {
  if (!props.sessionId) return
  void router.push(`/teacher-v3/prep/w/${props.sessionId}/planedit`)
}
function onFooterPrimary(): void {
  if (props.tab === 'ppt') openPptEditor()
  else if (props.tab === 'plan') openPlanEditor()
}

/* footer 状态只取真实值：PPT = deck 持久化时间 + 保存状态；其它页签无真实值即隐藏。 */
const footerSavedAt = computed<string | null>(() => (props.tab === 'ppt' ? deckStore.savedAt : null))
const footerStatus = computed<string>(() => {
  if (props.tab !== 'ppt') return ''
  if (deckStore.saveState === 'saving') return '正在保存…'
  if (deckStore.saveState === 'error') return '保存失败'
  if (deckStore.pendingPatchCount > 0) return `${deckStore.pendingPatchCount} 处修改待保存`
  return ''
})
const footerPrimaryLabel = computed<string | null>(() => {
  if (props.tab === 'ppt') return '打开 PPT 编辑器'
  if (props.tab === 'plan') return '打开教案编辑器'
  return null
})
</script>

<template>
  <section class="pc-studio-pane" data-testid="artifact-pane">
    <header class="pc-studio-pane__head">
      <ArtifactTabs :model-value="tab" @update:model-value="onTabChange" />
    </header>

    <div class="pc-studio-pane__body">
      <div
        v-for="item in STUDIO_TABS"
        v-show="item.key === tab"
        :id="`pc-studio-panel-${item.key}`"
        :key="item.key"
        class="pc-studio-pane__panel"
        role="tabpanel"
        :aria-labelledby="`pc-studio-tab-${item.key}`"
        tabindex="0"
      >
        <ArtifactDeckTab
          v-if="item.key === 'ppt' && tab === 'ppt'"
          @select-page="onSelectPage"
          @open-editor="openPptEditor"
        />
        <ArtifactPlanTab
          v-else-if="item.key === 'plan' && tab === 'plan'"
          :session-id="sessionId"
          @open-editor="openPlanEditor"
        />
        <ArtifactDesignTab v-else-if="item.key === 'classroom' && tab === 'classroom'" />
        <ArtifactSourcesTab v-else-if="item.key === 'materials' && tab === 'materials'" />
      </div>
    </div>

    <ArtifactFooter
      :saved-at="footerSavedAt"
      :status-text="footerStatus"
      :primary-label="footerPrimaryLabel"
      @primary="onFooterPrimary"
    />
  </section>
</template>

<style scoped>
.pc-studio-pane {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  font-family: var(--pc-font);
  color: var(--pc-studio-text, #14213a);
}
.pc-studio-pane__head {
  flex: none;
}
.pc-studio-pane__body {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
}
.pc-studio-pane__panel {
  position: absolute;
  inset: 0;
  overflow: auto;
  padding: 12px;
  box-sizing: border-box;
  outline: none;
}
.pc-studio-pane__panel:focus-visible {
  outline: 2px solid var(--pc-studio-blue, #2463eb);
  outline-offset: -2px;
}
</style>
