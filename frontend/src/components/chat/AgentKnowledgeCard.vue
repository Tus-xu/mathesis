<template>
  <!-- Teaching Agent v1 §6.1：内联知识卡（socratic_knowledge）。
       由后端 knowledge_card.build_card 生成：有真实教材切片 → source=textbook + citations；
       无教材命中 → source=ai 并明确标注「未匹配教材出处」。本卡只展示真实 payload，
       无 body 时显示降级文案，绝不渲染空白卡；展开后是真实讲解内容（Markdown/KaTeX）。 -->
  <div
    class="soc-knowledge"
    data-soc-knowledge=""
    :data-soc-knowledge-source="sourceKind"
  >
    <div class="sk-head">
      <span class="sk-icon" aria-hidden="true">📘</span>
      <div class="sk-title"><LatexText :text="titleText" /></div>
      <span class="sk-source" :class="sourceKind === 'textbook' ? 'is-textbook' : 'is-ai'">
        {{ sourceLabel }}
      </span>
      <button
        type="button"
        class="sk-toggle"
        :aria-expanded="expanded ? 'true' : 'false'"
        @click="toggle"
      >{{ expanded ? '收起' : '展开' }}</button>
    </div>

    <div v-show="expanded" class="sk-body">
      <div v-if="warningText" class="sk-warning" role="note">⚠️ {{ warningText }}</div>

      <template v-if="hasBody">
        <div v-if="summaryText" class="sk-summary">
          <MarkdownView :text="summaryText" :zoomable="false" />
        </div>
        <div class="sk-md">
          <MarkdownView :text="bodyText" />
        </div>

        <!-- 可选结构化块：figure 复用 MathFigure / GraphBlock；example 为 Markdown -->
        <div v-if="blocks.length" class="sk-blocks">
          <template v-for="(b, i) in blocks" :key="'blk' + i">
            <MathFigure
              v-if="blockType(b) === 'figure' && blockFigure(b)"
              class="sk-figure"
              :figure="blockFigure(b)"
            />
            <GraphBlock
              v-else-if="blockType(b) === 'graph' && blockGraph(b)"
              class="sk-graph"
              :graph="blockGraph(b)"
            />
            <div v-else-if="blockType(b) === 'example' && blockText(b)" class="sk-example">
              <span class="sk-example-label">例</span>
              <MarkdownView :text="blockText(b)" :zoomable="false" />
            </div>
          </template>
        </div>

        <SocraticCitations :citations="validCitations" />

        <div v-if="returnLabel" class="sk-foot">
          <button
            type="button"
            class="sk-return"
            data-soc-knowledge-action="dismiss"
            @click="onDismiss"
          >{{ returnLabel }}</button>
        </div>
      </template>

      <div v-else class="sk-empty">
        这张知识卡暂时没有可展示的内容，我们先回到题目继续。
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'
import LatexText from '@/components/LatexText.vue'
import MathFigure from './MathFigure.vue'
import GraphBlock from './GraphBlock.vue'
import SocraticCitations from './SocraticCitations.vue'
import { CARD_ZH } from './messageModel'

const props = defineProps({
  /** socratic_knowledge card payload（后端 knowledge_card.build_card 生成） */
  card: { type: Object, required: true },
})
// dismiss：底部「回到题目」— 本轮仅本地收起，不新增后端动作（Task 9 Step 3）。
const emit = defineEmits(['dismiss'])

const expanded = ref(true)

/* ===== 防御性字段读取（历史/旧 payload 缺字段或类型异常不得崩、不得空白卡） ===== */
function text(v) {
  return typeof v === 'string' ? v.trim() : ''
}

const titleText = computed(() => text(props.card?.title) || CARD_ZH.socratic_knowledge || '知识卡')
const summaryText = computed(() => text(props.card?.summary_md))
const bodyText = computed(() => text(props.card?.body_md))
const hasBody = computed(() => !!bodyText.value)
const returnLabel = computed(() => text(props.card?.return_label))

const validCitations = computed(() => {
  const raw = props.card?.citations
  if (!Array.isArray(raw)) return []
  return raw.filter((c) => c && typeof c === 'object' && text(c.doc_title))
})

// 来源以「真实引用」为准：有可回溯教材切片才是教材引用；否则如实标注 AI 解释。
const sourceKind = computed(() => (validCitations.value.length ? 'textbook' : 'ai'))
const sourceLabel = computed(() =>
  sourceKind.value === 'textbook' ? '教材引用' : 'AI 概念解释（未匹配教材出处）',
)

// degraded 后端下发音符串 key（knowledge.py: no_hit/low_coverage/rag_unavailable…）
const DEGRADED_ZH = {
  rag_unavailable: '教材检索暂时不可用，以下内容供参考。',
  no_hit: '没有检索到匹配的教材切片，以下内容供参考。',
  low_coverage: '教材匹配度较低，以下内容供参考。',
  topic_filter_empty: '没有检索到与本知识点直接相关的教材内容。',
  insufficient_nodes: '前置知识资料不足，以下内容供参考。',
}
const warningText = computed(() => {
  const d = props.card?.degraded
  if (!d) return ''
  if (typeof d === 'string') {
    const key = d.trim()
    if (!key) return ''
    return DEGRADED_ZH[key] || `教材检索降级（${key}），以下内容供参考。`
  }
  if (typeof d === 'object') {
    return text(d.message) || text(d.reason) || text(d.text) || '教材检索降级，以下内容供参考。'
  }
  return '教材检索降级，以下内容供参考。'
})

const blocks = computed(() => {
  const raw = props.card?.blocks
  if (!Array.isArray(raw)) return []
  return raw.filter((b) => b && typeof b === 'object')
})

function blockType(b) {
  return b?.type || b?.block_type || ''
}
// figure 块支持 {type:'figure', figure:{...}} 与直接内联 frames 两种历史形态
function blockFigure(b) {
  if (b?.figure && typeof b.figure === 'object') return b.figure
  return Array.isArray(b?.frames) ? b : null
}
function blockGraph(b) {
  if (b?.graph && typeof b.graph === 'object') return b.graph
  return b?.schema ? b : null
}
function blockText(b) {
  return text(b?.md) || text(b?.text) || text(b?.content) || text(b?.body_md)
}

function toggle() {
  expanded.value = !expanded.value
}

function onDismiss() {
  expanded.value = false
  emit('dismiss', props.card)
}
</script>

<style scoped>
/* 视觉沿 SocraticQaCard / SocraticCitations 的「纸面内联卡」：不新建 Dashboard 卡 */
.soc-knowledge {
  margin-top: 10px;
  padding: 10px 13px 11px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(13, 148, 136, 0.26);
  background: rgba(247, 254, 253, 0.72);
}
.sk-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.sk-icon {
  flex: 0 0 auto;
  font-size: 15px;
  line-height: 1;
}
.sk-title {
  min-width: 0;
  font-size: 14px;
  font-weight: 800;
  letter-spacing: -0.01em;
  color: var(--text-primary, #0f172a);
}
.sk-source {
  flex: 0 0 auto;
  font-size: 10.5px;
  font-weight: 700;
  border-radius: 999px;
  padding: 2px 8px;
}
.sk-source.is-textbook {
  color: #0f766e;
  background: #f0fdfa;
  border: 1px solid rgba(13, 148, 136, 0.3);
}
.sk-source.is-ai {
  color: #4f4fc4;
  background: #eef1ff;
  border: 1px solid rgba(91, 91, 214, 0.26);
}
.sk-toggle {
  margin-left: auto;
  flex: 0 0 auto;
  border: none;
  background: none;
  padding: 2px 4px;
  color: #0f766e;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
}
.sk-toggle:hover {
  text-decoration: underline;
}
.sk-body {
  margin-top: 9px;
  padding-top: 9px;
  border-top: 1px dashed rgba(13, 148, 136, 0.22);
}
.sk-warning {
  margin-bottom: 8px;
  padding: 6px 9px;
  border-radius: var(--radius-sm, 8px);
  border: 1px solid rgba(245, 158, 11, 0.4);
  background: #fffbeb;
  color: #92400e;
  font-size: 11.5px;
  line-height: 1.6;
}
.sk-summary {
  margin-bottom: 6px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--text-secondary, #475569);
}
.sk-summary :deep(.md-body),
.sk-summary :deep(.md-body p) {
  margin: 0;
  font-size: inherit;
  line-height: inherit;
}
.sk-md {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--text-primary, #0f172a);
}
.sk-md :deep(.md-body) {
  font-size: 13.5px;
  line-height: 1.8;
  color: inherit;
}
.sk-blocks {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 8px;
}
.sk-example {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--radius-sm, 8px);
  background: rgba(238, 241, 255, 0.55);
}
.sk-example-label {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: #5b5bd6;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 2px;
}
.sk-example :deep(.md-body),
.sk-example :deep(.md-body p) {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
}
.sk-foot {
  display: flex;
  justify-content: flex-end;
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px dashed rgba(13, 148, 136, 0.22);
}
.sk-return {
  padding: 6px 15px;
  border-radius: 999px;
  border: 1px solid rgba(13, 148, 136, 0.4);
  background: #fff;
  color: #0f766e;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}
.sk-return:hover {
  background: #f0fdfa;
  border-color: #0d9488;
}
.sk-empty {
  font-size: 12px;
  line-height: 1.65;
  color: var(--text-muted, #94a3b8);
}
</style>
