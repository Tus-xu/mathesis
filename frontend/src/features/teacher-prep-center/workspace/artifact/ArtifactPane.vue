<script setup lang="ts">
/**
 * 成果面板容器（S1 壳层）：四页签 + 当前页签面板。
 *
 * - 页签切换写 URL：/teacher-v3/prep/w/:id/{ppt|plan|classroom|materials}（刷新保留）；
 * - 面板 ID / aria-labelledby 与 ArtifactTabs 的 aria-controls 成对；
 * - S1 只交付壳层与诚实空态，真实产物（课件页/教案/教学流程/教材依据）在 S2 接入。
 */
import { useRouter } from 'vue-router'
import ArtifactEmpty from './ArtifactEmpty.vue'
import ArtifactTabs from './ArtifactTabs.vue'
import { STUDIO_TABS, type StudioTabKey } from './types'

const props = defineProps<{
  sessionId: string
  tab: StudioTabKey
}>()

const router = useRouter()

const EMPTY_COPY: Record<StudioTabKey, { title: string; description: string }> = {
  ppt: {
    title: 'PPT 课件',
    description: '课件页预览、页码与本次修改摘要会显示在这里。',
  },
  plan: {
    title: '教案',
    description: '教案章节、版本与正文摘要会显示在这里。',
  },
  classroom: {
    title: '教学设计',
    description: '教学流程时间轴、环节时长与要点会显示在这里。',
  },
  materials: {
    title: '教材依据',
    description: '本次备课命中的教材切片与出处会显示在这里。',
  },
}

function copyFor(key: StudioTabKey): { title: string; description: string } {
  return EMPTY_COPY[key]
}

function onTabChange(key: StudioTabKey): void {
  if (key === props.tab || !props.sessionId) return
  void router.replace(`/teacher-v3/prep/w/${props.sessionId}/${key}`)
}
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
        <ArtifactEmpty :title="copyFor(item.key).title" :description="copyFor(item.key).description" />
      </div>
    </div>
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
  padding: 16px;
  box-sizing: border-box;
  outline: none;
}
.pc-studio-pane__panel:focus-visible {
  outline: 2px solid var(--pc-studio-blue, #2463eb);
  outline-offset: -2px;
}
</style>
