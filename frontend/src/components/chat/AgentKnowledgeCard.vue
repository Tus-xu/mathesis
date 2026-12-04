<template>
  <!-- Teaching Agent v1 §6.1：内联知识回溯卡（socratic_knowledge）。
       不是“大段文字 + 收起按钮”的说明卡：左侧知识链、右侧分层讲解、内嵌动态图，
       与旧 SocraticBacktrackCard 的视觉语言保持一致，但作为聊天内联卡使用。
       数据仍只展示后端真实 payload：有教材切片 → source=textbook + citations；
       无命中 → source=ai 并明确标注「未匹配教材出处」，绝不伪造引用。 -->
  <div
    class="soc-knowledge"
    data-soc-knowledge=""
    :data-soc-knowledge-source="sourceKind"
  >
    <div class="sk-head">
      <span class="sk-icon" aria-hidden="true">π</span>
      <div class="sk-head-main">
        <div class="sk-kicker">知识回溯 <span class="sk-kicker-dot">·</span> AI 即时补课</div>
        <div class="sk-title"><LatexText :text="titleText" /></div>
      </div>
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

        <div v-if="curriculumTopics.length" class="sk-curriculum" data-soc-curriculum="">
          <span class="sk-curriculum-label">课程图谱</span>
          <span v-for="(topic, i) in curriculumTopics" :key="'ct-' + i" class="sk-curriculum-chip">
            {{ topic.name || topic.code }}
          </span>
        </div>

        <div class="sk-layout" :class="{ 'has-chain': layers.length > 0 }">
          <!-- 知识链：有一个真实层就展示定位；多层时变为可切换的知识链 -->
          <aside v-if="layers.length" class="sk-chain" aria-label="知识链">
            <div class="sk-chain-label">知识链 · 按需补课</div>
            <button
              v-for="(layer, i) in layers"
              :key="'layer-' + i"
              type="button"
              class="sk-node"
              :class="{ active: activeLayer === i, done: i < activeLayer }"
              :data-soc-knowledge-layer="'layer-' + i"
              @click="activeLayer = i"
            >
              <span class="sk-node-dot">{{ i + 1 }}</span>
              <span class="sk-node-main">
                <span class="sk-node-name">{{ layerLabel(layer, i) }}</span>
                <span class="sk-node-meta">{{ layerMeta(layer) }}</span>
              </span>
            </button>
            <div class="sk-chain-foot">先讲最少必要的一层，再回到题目。</div>
          </aside>

          <section class="sk-main">
            <div class="sk-layer-head">
              <span class="sk-layer-kicker">{{ layers.length > 1 ? `第 ${activeLayer + 1} 层` : '本节要点' }}</span>
              <span v-if="activeKp" class="sk-layer-kp">{{ activeKp }}</span>
              <span class="sk-layer-hint">先看懂，再自己写一遍</span>
            </div>

            <div class="sk-md">
              <MarkdownView :text="displayBody" />
            </div>

            <!-- 动态图：后端 knowledge_card 已生成真实 frames，与讲解同卡展示 -->
            <div v-if="figureBlocks.length" class="sk-visual">
              <div class="sk-visual-head">
                <span>动态理解</span>
                <span class="sk-visual-note">可播放 / 切换帧</span>
              </div>
              <MathFigure
                v-for="(b, i) in figureBlocks"
                :key="'fig-' + i"
                class="sk-figure"
                :figure="blockFigure(b)"
              />
            </div>

            <div v-if="graphBlocks.length" class="sk-blocks">
              <GraphBlock
                v-for="(b, i) in graphBlocks"
                :key="'graph-' + i"
                class="sk-graph"
                :graph="blockGraph(b)"
              />
            </div>

            <div v-if="exampleBlocks.length" class="sk-blocks">
              <div v-for="(b, i) in exampleBlocks" :key="'example-' + i" class="sk-example">
                <span class="sk-example-label">例</span>
                <MarkdownView :text="blockText(b)" :zoomable="false" />
              </div>
            </div>

            <SocraticCitations :citations="validCitations" />

            <div v-if="returnHint" class="sk-return-hint">
              <MarkdownView :text="returnHint" :zoomable="false" />
            </div>
          </section>
        </div>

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
import { computed, ref, watch } from 'vue'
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
// dismiss：底部「回到题目」— 视图层可接真实恢复动作；卡本身只做收起。
const emit = defineEmits(['dismiss'])

// 服务端自动发起的知识卡默认折叠：标题+来源可见，正文/大图按需展开，
// 避免把本步作答卡推到首屏之外；学生主动要卡时仍默认展开。
const expanded = ref(!props.card?.auto)
const activeLayer = ref(0)

/* ===== 防御性字段读取（历史/旧 payload 缺字段或类型异常不得崩、不得空白卡） ===== */
function text(v) {
  return typeof v === 'string' ? v.trim() : ''
}

const titleText = computed(() => text(props.card?.title) || CARD_ZH.socratic_knowledge || '知识卡')
const summaryText = computed(() => text(props.card?.summary_md))
const bodyText = computed(() => text(props.card?.body_md))
const hasBody = computed(() => !!bodyText.value || layers.value.some((layer) => text(layer?.body_md)))
const returnLabel = computed(() => text(props.card?.return_label))
const returnHint = computed(() => text(props.card?.return_hint))

const curriculumTopics = computed(() => {
  const raw = props.card?.curriculum_topics
  if (!Array.isArray(raw)) return []
  return raw.filter((topic) => topic && typeof topic === 'object' && (text(topic.name) || text(topic.code)))
})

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

const layers = computed(() => {
  const raw = props.card?.layers
  if (!Array.isArray(raw)) return []
  return raw.filter((layer) => layer && typeof layer === 'object' && text(layer.body_md))
})

const activeLayerData = computed(() => layers.value[activeLayer.value] || null)
const displayBody = computed(() => text(activeLayerData.value?.body_md) || bodyText.value)
const activeKp = computed(() => {
  const layer = activeLayerData.value
  return text(layer?.kp_name) || (layers.value.length > 1 ? '' : text(props.card?.kp_name))
})

function layerLabel(layer, index) {
  return text(layer?.title) || text(layer?.kp_name) || `第 ${index + 1} 层`
}
function layerMeta(layer) {
  if (sourceKind.value === 'ai') return 'AI 概念解释'
  const depth = Number(layer?.depth)
  const confidence = Number(layer?.confidence)
  if (Number.isFinite(depth) && depth > 0) {
    const pct = Number.isFinite(confidence) && confidence > 0 ? ` · 置信度 ${Math.round(confidence * 100)}%` : ''
    return `图谱第 ${depth} 层${pct}`
  }
  return '教材前置知识'
}

const blocks = computed(() => {
  const raw = props.card?.blocks
  if (!Array.isArray(raw)) return []
  return raw.filter((b) => b && typeof b === 'object')
})
const figureBlocks = computed(() =>
  blocks.value.filter((b) => blockType(b) === 'figure' && blockFigure(b)),
)
const graphBlocks = computed(() =>
  blocks.value.filter((b) => blockType(b) === 'graph' && blockGraph(b)),
)
const exampleBlocks = computed(() =>
  blocks.value.filter((b) => blockType(b) === 'example' && blockText(b)),
)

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

watch(
  () => props.card,
  () => { activeLayer.value = 0 },
)

function toggle() {
  expanded.value = !expanded.value
}

function onDismiss() {
  expanded.value = false
  emit('dismiss', props.card)
}
</script>

<style scoped>
/* 视觉：与旧知识回溯卡的“知识链 + 主讲”语言一致，但收进聊天内联卡。 */
.soc-knowledge {
  margin-top: 14px;
  border-radius: 18px;
  border: 1px solid rgba(99, 102, 241, 0.22);
  background: linear-gradient(180deg, #fbfcff 0%, #ffffff 48%);
  box-shadow: 0 8px 24px rgba(79, 70, 229, 0.06);
  overflow: hidden;
}
.sk-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 14px 16px 12px;
  background: linear-gradient(135deg, rgba(238, 242, 255, 0.92), rgba(245, 243, 255, 0.58));
  border-bottom: 1px solid rgba(99, 102, 241, 0.12);
}
.sk-icon {
  flex: 0 0 auto;
  width: 32px;
  height: 32px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 100%);
  color: #fff;
  font-family: var(--font-serif);
  font-size: 18px;
  font-style: italic;
  box-shadow: 0 4px 12px rgba(79, 70, 229, 0.25);
}
.sk-head-main { flex: 1; min-width: 0; }
.sk-kicker {
  font-size: 10.5px;
  font-weight: 800;
  letter-spacing: 0.08em;
  color: #6366f1;
}
.sk-kicker-dot { color: #a5b4fc; margin: 0 2px; }
.sk-title {
  margin-top: 2px;
  font-size: 16px;
  font-weight: 800;
  line-height: 1.35;
  letter-spacing: -0.01em;
  color: #111827;
}
.sk-source {
  flex: 0 0 auto;
  margin-top: 2px;
  font-size: 10.5px;
  font-weight: 700;
  border-radius: 999px;
  padding: 3px 9px;
  white-space: nowrap;
}
.sk-source.is-textbook {
  color: #0f766e;
  background: #f0fdfa;
  border: 1px solid rgba(13, 148, 136, 0.3);
}
.sk-source.is-ai {
  color: #6d28d9;
  background: #f5f3ff;
  border: 1px solid rgba(124, 58, 237, 0.24);
}
.sk-toggle {
  flex: 0 0 auto;
  margin-top: 2px;
  border: 1px solid rgba(99, 102, 241, 0.22);
  background: rgba(255, 255, 255, 0.7);
  border-radius: 999px;
  padding: 3px 10px;
  color: #4f4fc4;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
}
.sk-toggle:hover { background: #fff; border-color: #a5b4fc; }
.sk-body { padding: 0 16px 14px; }
.sk-warning {
  margin-top: 12px;
  padding: 7px 10px;
  border-radius: 9px;
  border: 1px solid rgba(245, 158, 11, 0.35);
  background: #fffbeb;
  color: #92400e;
  font-size: 11.5px;
  line-height: 1.6;
}
.sk-summary {
  margin-top: 12px;
  padding: 9px 12px;
  border-left: 3px solid #a5b4fc;
  border-radius: 0 10px 10px 0;
  background: #f8faff;
  font-size: 12.5px;
  line-height: 1.7;
  color: #475569;
}
.sk-summary :deep(.md-body),
.sk-summary :deep(.md-body p) {
  margin: 0;
  font-size: inherit;
  line-height: inherit;
}
.sk-curriculum {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding: 7px 9px;
  border-radius: 10px;
  background: rgba(238, 242, 255, 0.55);
  border: 1px dashed rgba(99, 102, 241, 0.22);
}
.sk-curriculum-label {
  font-size: 10.5px;
  font-weight: 800;
  color: #6366f1;
  margin-right: 2px;
}
.sk-curriculum-chip {
  font-size: 10.5px;
  font-weight: 600;
  color: #4f46e5;
  background: #fff;
  border: 1px solid rgba(99, 102, 241, 0.2);
  border-radius: 999px;
  padding: 2px 8px;
}
.sk-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  margin-top: 12px;
}
.sk-layout.has-chain { grid-template-columns: 188px minmax(0, 1fr); }
.sk-chain {
  align-self: start;
  padding: 11px 9px 10px;
  border-radius: 14px;
  border: 1px solid #e4e8ff;
  background: linear-gradient(180deg, #f8faff 0%, #ffffff 100%);
}
.sk-chain-label {
  padding: 0 6px 8px;
  font-size: 10.5px;
  font-weight: 800;
  letter-spacing: 0.04em;
  color: #6366f1;
}
.sk-node {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
  padding: 7px 6px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s ease;
}
.sk-node:hover { background: #f3f5ff; }
.sk-node.active { background: #eef2ff; box-shadow: inset 0 0 0 1px rgba(99, 102, 241, 0.16); }
.sk-node-dot {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: #e8eaff;
  color: #4f46e5;
  font-size: 10.5px;
  font-weight: 800;
}
.sk-node.active .sk-node-dot { background: #4f46e5; color: #fff; }
.sk-node.done .sk-node-dot { background: #059669; color: #fff; }
.sk-node-main { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.sk-node-name {
  font-size: 12px;
  font-weight: 700;
  line-height: 1.45;
  color: #344054;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sk-node.active .sk-node-name { color: #3f3fb0; }
.sk-node-meta { font-size: 10px; color: #98a2b3; }
.sk-chain-foot {
  margin: 8px 6px 0;
  padding-top: 8px;
  border-top: 1px dashed #e4e8ff;
  font-size: 10px;
  line-height: 1.55;
  color: #98a2b3;
}
.sk-main { min-width: 0; }
.sk-layer-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}
.sk-layer-kicker {
  font-size: 10.5px;
  font-weight: 800;
  letter-spacing: 0.04em;
  color: #0f766e;
}
.sk-layer-kp {
  font-size: 10.5px;
  font-weight: 700;
  color: #4f46e5;
  background: #eef2ff;
  border-radius: 999px;
  padding: 1px 8px;
}
.sk-layer-hint { margin-left: auto; font-size: 10px; color: #98a2b3; }
.sk-md {
  max-height: 320px;
  overflow-y: auto;
  overflow-x: auto;
  padding: 2px 6px 2px 0;
  font-size: 14px;
  line-height: 1.85;
  color: #1f2937;
  scrollbar-width: thin;
  scrollbar-color: #c7d2fe transparent;
}
.sk-md::-webkit-scrollbar { width: 5px; }
.sk-md::-webkit-scrollbar-thumb { background: #c7d2fe; border-radius: 999px; }
.sk-md :deep(.md-body) {
  font-size: 14px;
  line-height: 1.85;
  color: inherit;
}
.sk-md :deep(.md-body p) { margin: 0 0 0.65em; }
.sk-md :deep(.md-body p:last-child) { margin-bottom: 0; }
.sk-md :deep(.md-body strong) { color: #111827; font-weight: 700; }
.sk-md :deep(.katex) { font-size: 1.04em; white-space: nowrap; }
.sk-md :deep(.katex-display) { margin: 0.5em 0; }
.sk-visual {
  margin-top: 12px;
  padding: 10px 12px 12px;
  border-radius: 14px;
  border: 1px solid #e4e8ff;
  background: linear-gradient(180deg, #fbfcff 0%, #ffffff 100%);
}
.sk-visual-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  font-weight: 800;
  color: #4f46e5;
}
.sk-visual-note { font-size: 10px; font-weight: 500; color: #98a2b3; }
.sk-figure { margin-top: 8px; }
.sk-blocks {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 10px;
}
.sk-example {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 10px;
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
.sk-example :deep(.md-body p) { margin: 0; font-size: 12.5px; line-height: 1.7; }
.sk-return-hint {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed #e4e8ff;
  font-size: 11.5px;
  line-height: 1.65;
  color: #667085;
}
.sk-return-hint :deep(.md-body), .sk-return-hint :deep(.md-body p) { margin: 0; font-size: inherit; line-height: inherit; }
.sk-foot {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed #e4e8ff;
}
.sk-return {
  padding: 7px 16px;
  border-radius: 999px;
  border: 1px solid rgba(79, 70, 229, 0.35);
  background: #fff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}
.sk-return:hover { background: #eef2ff; border-color: #4f46e5; }
.sk-empty {
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.65;
  color: var(--text-muted, #94a3b8);
}
@media (max-width: 700px) {
  .sk-layout.has-chain { grid-template-columns: 1fr; }
  .sk-head { flex-wrap: wrap; }
  .sk-source { order: 4; }
  .sk-toggle { order: 3; }
}
</style>
