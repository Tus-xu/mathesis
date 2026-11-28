<template>
  <!-- 知识回溯卡：由错因卡「回到…补一补」触发；计划由后端 RAG+图谱+LLM 生成。
       弹层内是真实教材层（每层带 citations），不是静态文案。 -->
  <div class="soc-backtrack" data-soc-backtrack="">
    <div v-if="!open" class="sb-reopen">
      <span class="sb-reopen-icon">↩</span>
      <span class="sb-reopen-text">知识回溯 · {{ shortTitle }}</span>
      <span v-if="topicLabel" class="sb-topic" data-soc-backtrack-label="">{{ topicLabel }}</span>
      <button
        v-if="layers.length"
        type="button"
        class="sb-reopen-btn"
        @click="open = true"
      >{{ everOpened ? '再看一次' : '展开看看' }}</button>
      <button
        type="button"
        class="sb-reopen-resume"
        data-sb-action="resume"
        :disabled="resumeSent"
        @click="onResume"
      >{{ resumeSent ? '已回到这道题' : '回到这道题' }}</button>
    </div>

    <Teleport to="body">
      <div
        v-if="open"
        class="sb-overlay"
        role="dialog"
        aria-modal="true"
        :aria-label="displayTitle"
        @click.self="close"
        @keydown.esc="close"
      >
        <div class="sb-panel">
          <header class="sb-head">
            <div class="sb-head-main">
              <div class="sb-kicker">
                知识回溯 · 第 {{ active + 1 }}/{{ layers.length }} 层
                <span class="sb-dot">·</span>
                约 {{ plan.estimated_minutes || 2 }} 分钟
                <span class="sb-dot">·</span>
                {{ layers.length }} 层回溯
              </div>
              <h2 class="sb-title">{{ displayTitle }}</h2>
              <MarkdownView v-if="subtitleText" class="sb-sub" :text="subtitleText" :zoomable="false" />
            </div>
            <button type="button" class="sb-close" aria-label="关闭知识回溯" @click="close">✕</button>
          </header>

          <div class="sb-tabs" role="tablist">
            <button
              v-for="(l, i) in layers"
              :key="l.kp_code || i"
              type="button"
              class="sb-tab"
              :class="{ active: i === active, done: i < active }"
              role="tab"
              :aria-selected="i === active ? 'true' : 'false'"
              @click="go(i)"
            >
              <span class="sb-tab-no">{{ i + 1 }}</span>
              <span class="sb-tab-label">{{ layerLabel(l, i) }}</span>
              <span class="sb-tab-state">{{ i === active ? '正在这里' : i < active ? '已看' : '还没到' }}</span>
            </button>
          </div>

          <div class="sb-body">
            <section class="sb-visual" aria-label="知识链">
              <div class="sb-chain">
                <div
                  v-for="(l, i) in layers"
                  :key="'n' + i"
                  class="sb-node"
                  :class="{ active: i === active, done: i < active }"
                >
                  <span class="sb-node-dot">{{ i + 1 }}</span>
                  <div class="sb-node-main">
                    <div class="sb-node-name">{{ layerLabel(l, i) }}</div>
                    <div class="sb-node-meta">
                      <template v-if="kgNode(l.kp_code)">
                        图谱第 {{ kgNode(l.kp_code).depth }} 层 · 置信度
                        {{ Math.round((kgNode(l.kp_code).confidence || 0) * 100) }}%
                      </template>
                      <template v-else>教材前置链</template>
                    </div>
                  </div>
                  <div v-if="i < layers.length - 1" class="sb-connector" aria-hidden="true"></div>
                </div>
              </div>

              <div class="sb-evidence">
                <div class="sb-evidence-head">📖 知识依据</div>
                <div v-if="activeCitations.length" class="sb-cites">
                  <details v-for="(c, i) in activeCitations" :key="i" class="sb-cite">
                    <summary>
                      <span class="sb-cite-no">{{ i + 1 }}</span>
                      <span class="sb-cite-title">《{{ c.doc_title || '教材' }}》</span>
                    </summary>
                    <p class="sb-cite-quote">{{ c.quote || '（该来源未附原文摘录）' }}</p>
                  </details>
                </div>
                <div v-else class="sb-cite-empty">这一层暂无可展示的教材切片。</div>
              </div>
            </section>

            <section class="sb-narrate" aria-live="polite">
              <div class="sb-narrate-head">
                <span class="sb-avatar">π</span>
                <span class="sb-narrate-label">AI 主讲</span>
                <span class="sb-speaking" :class="{ on: playing }">{{ playing ? '正在讲' : '已暂停' }}</span>
              </div>
              <div class="sb-layer" :key="active">
                <h3 class="sb-layer-title">{{ currentLayer ? layerLabel(currentLayer, active) : '' }}</h3>
                <MarkdownView class="sb-layer-body" :text="layerBody(currentLayer)" />
              </div>
              <MarkdownView v-if="returnHint" class="sb-return-hint" :text="returnHint" :zoomable="false" />
            </section>
          </div>

          <footer class="sb-foot">
            <div class="sb-controls">
              <button type="button" class="sb-ctrl" :disabled="active === 0" @click="go(active - 1)">上一步</button>
              <button type="button" class="sb-ctrl" @click="togglePlay">{{ playing ? '暂停' : '播放' }}</button>
              <button type="button" class="sb-ctrl" @click="replay">重播</button>
              <button type="button" class="sb-ctrl primary" :disabled="active >= layers.length - 1" @click="go(active + 1)">
                下一步 →
              </button>
            </div>
            <div class="sb-foot-right">
              <span class="sb-foot-note">最多回溯 {{ plan.max_layers || layers.length }} 层，不把知识点越堆越多。</span>
              <button type="button" class="sb-back" @click="close">先回原题</button>
              <button
                type="button"
                class="sb-resume"
                data-sb-action="resume"
                :disabled="resumeSent"
                @click="onResume"
              >{{ resumeSent ? '已回到这道题' : '回到这道题' }}</button>
            </div>
          </footer>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script>
import { shallowRef } from 'vue'

// 模块级单例 owner：同一时刻只允许一个回溯卡渲染 Teleport 弹层。
// 历史消息可能一次挂载多条回溯卡，不能各自维护 open=true 叠出多个全屏层。
let backtrackOwnerSeq = 1
const backtrackOwner = shallowRef(null)
</script>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'

const props = defineProps({
  card: { type: Object, required: true },
})
// resume：“回到这道题” → MessageBubble 接 resume_goal，携带一次性票。
// 关闭弹层只影响界面，不提交恢复。
const emit = defineEmits(['resume'])

const plan = computed(() => (props.card?.plan && typeof props.card.plan === 'object' ? props.card.plan : {}))
const layers = computed(() =>
  (Array.isArray(plan.value.layers) ? plan.value.layers : []).filter(
    (l) => l && typeof l === 'object' && (l.body_md || l.title),
  ),
)
const kgPath = computed(() => (Array.isArray(plan.value.kg_path) ? plan.value.kg_path : []))

// 原始编码（课标 cnm_* / UUID）不得上卡面：后端 backtrack._fallback_plan 在名称解析
// 失败时会把 target_code 直接填进 title / kp_name / 层名（backtrack.py:476,479,335），
// 所以本卡所有展示文案都必须过同一道人话闸。
const RAW_ID_SRC = 'cnm_[0-9a-z_-]+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const RAW_ID_RE = new RegExp(RAW_ID_SRC, 'i')
const RAW_ID_RE_G = new RegExp(RAW_ID_SRC, 'gi')
// 标签：整串含原始编码即视为不可读，交由调用方回退到通用文案
function humanLabel(v) {
  const s = String(v || '').trim()
  return s && !RAW_ID_RE.test(s) ? s : ''
}
// 富文本（副标题/正文/回题提示）：只剔除编码片段，保留其余教学内容
function scrubRawIds(v) {
  return String(v || '').replace(RAW_ID_RE_G, '该知识点')
}
const planTitle = computed(() => humanLabel(plan.value.title))
const displayTitle = computed(() => planTitle.value || '把卡住的那一步接上')
const shortTitle = computed(() => planTitle.value || '前置知识')
const subtitleText = computed(() => scrubRawIds(plan.value.subtitle).trim())
const returnHint = computed(() => scrubRawIds(plan.value.return_hint).trim())
const topicLabel = computed(
  () => humanLabel(plan.value?.target?.kp_name) || planTitle.value,
)
function layerLabel(layer, index) {
  return humanLabel(layer?.title) || humanLabel(layer?.kp_name) || `第 ${Number(index) + 1} 层`
}
function layerBody(layer) {
  return scrubRawIds(layer?.body_md)
}
const ownerId = backtrackOwnerSeq++
// open 默认 false：新消息/历史回看都不自动弹层；任意实例打开即接管唯一 owner。
const open = computed({
  get: () => backtrackOwner.value === ownerId,
  set: (v) => {
    if (v) backtrackOwner.value = ownerId
    else if (backtrackOwner.value === ownerId) backtrackOwner.value = null
  },
})
const everOpened = ref(false)
const resumeSent = ref(false)
const active = ref(0)
const playing = ref(false)
let timer = null

const currentLayer = computed(() => layers.value[active.value] || null)
const activeCitations = computed(() =>
  Array.isArray(currentLayer.value?.citations) ? currentLayer.value.citations : [],
)

function kgNode(code) {
  return kgPath.value.find((n) => n && n.kp_code === code) || null
}

function clearTimer() {
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
}

function schedule() {
  clearTimer()
  if (!playing.value) return
  if (active.value >= layers.value.length - 1) {
    playing.value = false
    return
  }
  timer = setTimeout(() => {
    if (playing.value && active.value < layers.value.length - 1) {
      active.value += 1
      schedule()
    }
  }, 7000)
}

function togglePlay() {
  playing.value = !playing.value
  schedule()
}

function go(i) {
  if (i < 0 || i >= layers.value.length) return
  active.value = i
  if (playing.value) schedule()
}

function replay() {
  active.value = 0
  playing.value = true
  schedule()
}

function close() {
  playing.value = false
  clearTimer()
  open.value = false
}

/* ===== v4 §4.3：关闭只影响界面；点“回到这道题”才提交一次性恢复 ===== */
const sessionId = computed(() => String(props.card?.session_id || props.card?.sessionId || '').trim())
const resumeTicket = computed(() => props.card?.resume_ticket || props.card?.backtrack_ticket || props.card?.ticket || null)
function ticketId() {
  const t = resumeTicket.value
  if (!t) return ''
  if (typeof t === 'string') return t
  return String(t.id || t.ticket || '')
}
function onResume() {
  if (resumeSent.value) return
  resumeSent.value = true
  emit('resume', {
    ticket: ticketId(),
    resume_ticket: resumeTicket.value,
    session_id: sessionId.value,
  })
  close()
}

function onKey(e) {
  if (e.key === 'Escape' && open.value) close()
}

watch(open, (v) => {
  if (v) {
    everOpened.value = true
    active.value = 0
    const reduce = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches
    playing.value = !reduce && layers.value.length > 1
    schedule()
    if (typeof window !== 'undefined') window.addEventListener('keydown', onKey)
  } else {
    clearTimer()
    if (typeof window !== 'undefined') window.removeEventListener('keydown', onKey)
  }
})

onBeforeUnmount(() => {
  clearTimer()
  if (typeof window !== 'undefined') window.removeEventListener('keydown', onKey)
  // 卸载中的弹层负责释放单例锁，避免后续回溯卡无法再打开
  if (backtrackOwner.value === ownerId) backtrackOwner.value = null
})
</script>

<style scoped>
.sb-overlay {
  position: fixed;
  inset: 0;
  z-index: 2400;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(16, 24, 40, 0.46);
  backdrop-filter: blur(3px);
}
.sb-panel {
  width: min(1080px, 94vw);
  max-height: 90vh;
  overflow: auto;
  background: #fff;
  border-radius: 22px;
  box-shadow: 0 24px 80px rgba(16, 24, 40, 0.28);
  padding: 22px 26px 18px;
  color: #101828;
}
.sb-head {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  justify-content: space-between;
}
.sb-kicker {
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: #5b5bd6;
}
.sb-dot {
  margin: 0 5px;
  color: #b4b8c8;
}
.sb-title {
  margin: 7px 0 3px;
  font-size: 26px;
  line-height: 1.25;
  font-weight: 800;
  letter-spacing: -0.02em;
}
.sb-sub {
  margin: 0;
  max-width: 72ch;
  font-size: 13px;
  line-height: 1.65;
  color: #667085;
}
.sb-sub :deep(.md-body),
.sb-return-hint :deep(.md-body) {
  font-size: inherit;
  line-height: inherit;
  color: inherit;
}
.sb-sub :deep(.md-body p),
.sb-return-hint :deep(.md-body p) {
  margin: 0;
}
.sb-close {
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid #e4e7f2;
  background: #fff;
  color: #667085;
  cursor: pointer;
  font-size: 15px;
}
.sb-close:hover {
  background: #f5f6fb;
  color: #101828;
}
.sb-tabs {
  display: flex;
  gap: 8px;
  margin: 18px 0 14px;
  overflow-x: auto;
  padding-bottom: 2px;
}
.sb-tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 12px;
  border: 1px solid #e4e7f2;
  background: #fff;
  color: #667085;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}
.sb-tab.active {
  border-color: rgba(91, 91, 214, 0.45);
  background: #eef0ff;
  color: #3f3fb0;
  font-weight: 700;
}
.sb-tab.done {
  color: #475467;
}
.sb-tab-no {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  font-weight: 800;
  background: #f2f4f7;
  color: #667085;
}
.sb-tab.active .sb-tab-no {
  background: #5b5bd6;
  color: #fff;
}
.sb-tab-state {
  font-size: 10.5px;
  color: #98a2b3;
}
.sb-tab.active .sb-tab-state {
  color: #5b5bd6;
}
.sb-body {
  display: grid;
  grid-template-columns: minmax(300px, 1.05fr) minmax(320px, 1fr);
  gap: 18px;
}
.sb-visual {
  border: 1px solid #e9ebf5;
  border-radius: 18px;
  background: linear-gradient(180deg, #f7f8ff 0%, #fff 70%);
  padding: 18px;
}
.sb-chain {
  display: flex;
  flex-direction: column;
  gap: 0;
}
.sb-node {
  position: relative;
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 10px 8px;
  border-radius: 12px;
  transition:
    background 0.25s ease,
    transform 0.25s ease;
}
.sb-node.active {
  background: rgba(238, 240, 255, 0.95);
  transform: translateX(4px);
}
.sb-node-dot {
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #e4e7f2;
  color: #667085;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 800;
  transition: background 0.25s ease;
}
.sb-node.active .sb-node-dot {
  background: #5b5bd6;
  color: #fff;
  box-shadow: 0 0 0 5px rgba(91, 91, 214, 0.12);
}
.sb-node.done .sb-node-dot {
  background: #12b76a;
  color: #fff;
}
.sb-node-main {
  min-width: 0;
}
.sb-node-name {
  font-size: 13px;
  font-weight: 700;
  color: #344054;
  line-height: 1.5;
}
.sb-node.active .sb-node-name {
  color: #3f3fb0;
}
.sb-node-meta {
  margin-top: 2px;
  font-size: 10.5px;
  color: #98a2b3;
}
.sb-connector {
  position: absolute;
  left: 21px;
  top: 38px;
  bottom: -10px;
  width: 2px;
  background: linear-gradient(180deg, #d9dcf0, #eceef8);
}
.sb-node.done .sb-connector {
  background: #12b76a;
}
.sb-evidence {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed #dfe3f3;
}
.sb-evidence-head {
  font-size: 11.5px;
  font-weight: 800;
  color: #0f766e;
  margin-bottom: 7px;
}
.sb-cites {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sb-cite {
  border: 1px solid rgba(13, 148, 136, 0.22);
  background: #f0fdfa;
  border-radius: 10px;
  padding: 7px 9px;
  font-size: 11.5px;
  color: #134e4a;
}
.sb-cite summary {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  list-style: none;
}
.sb-cite summary::-webkit-details-marker {
  display: none;
}
.sb-cite-no {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #0d9488;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  font-weight: 800;
}
.sb-cite-title {
  font-weight: 700;
}
.sb-cite-id {
  margin-left: auto;
  font-size: 10px;
  color: #5eaaa1;
  font-family: var(--font-mono, monospace);
}
.sb-cite-quote {
  margin: 7px 0 0;
  padding-top: 6px;
  border-top: 1px dashed rgba(13, 148, 136, 0.25);
  font-size: 11.5px;
  line-height: 1.65;
  color: #134e4a;
}
.sb-cite-empty {
  font-size: 11.5px;
  color: #98a2b3;
}
.sb-narrate {
  border: 1px solid #e9ebf5;
  border-radius: 18px;
  background: #fff;
  padding: 18px;
  display: flex;
  flex-direction: column;
  min-height: 360px;
}
.sb-narrate-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.sb-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: #5b5bd6;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 800;
}
.sb-narrate-label {
  font-size: 12px;
  font-weight: 800;
  color: #344054;
}
.sb-speaking {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 700;
  color: #98a2b3;
}
.sb-speaking.on {
  color: #5b5bd6;
}
.sb-layer-title {
  margin: 0 0 8px;
  font-size: 18px;
  font-weight: 800;
  letter-spacing: -0.01em;
}
.sb-layer-body {
  font-size: 13.5px;
  line-height: 1.8;
  color: #344054;
}
.sb-return-hint {
  margin-top: auto;
  padding-top: 12px;
  font-size: 12px;
  color: #667085;
  border-top: 1px dashed #e4e7f2;
}
.sb-foot {
  display: flex;
  align-items: center;
  gap: 12px;
  justify-content: space-between;
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid #eef0f6;
  flex-wrap: wrap;
}
.sb-controls {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
}
.sb-ctrl {
  height: 34px;
  padding: 0 13px;
  border-radius: 999px;
  border: 1px solid #e4e7f2;
  background: #fff;
  color: #475467;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.sb-ctrl:hover:not(:disabled) {
  border-color: #c9cdf0;
  color: #3f3fb0;
}
.sb-ctrl:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.sb-ctrl.primary {
  background: #5b5bd6;
  border-color: #5b5bd6;
  color: #fff;
}
.sb-ctrl.primary:hover:not(:disabled) {
  background: #4f4fc4;
  color: #fff;
}
.sb-foot-right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.sb-foot-note {
  font-size: 11px;
  color: #98a2b3;
}
.sb-back {
  border: none;
  background: none;
  color: #5b5bd6;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}
.sb-reopen {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  padding: 9px 12px;
  border-radius: 12px;
  border: 1px solid rgba(91, 91, 214, 0.22);
  background: rgba(238, 240, 255, 0.55);
  font-size: 12px;
  color: #475467;
}
.sb-reopen-icon {
  color: #5b5bd6;
  font-weight: 800;
}
.sb-reopen-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sb-topic {
  flex: 0 0 auto;
  max-width: 40%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(238, 240, 255, 0.9);
  color: #3f3fb0;
  font-size: 11px;
  font-weight: 700;
}
.sb-reopen-btn {
  margin-left: auto;
  border: none;
  background: none;
  color: #4f4fc4;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  flex: 0 0 auto;
}
.sb-reopen-resume {
  flex: 0 0 auto;
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid rgba(13, 148, 136, 0.35);
  background: #fff;
  color: #0f766e;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}
.sb-reopen-resume:hover:not(:disabled) {
  background: #f0fdfa;
  border-color: #0d9488;
}
.sb-reopen-resume:disabled {
  opacity: 0.5;
  cursor: default;
}
.sb-resume {
  height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid #5b5bd6;
  background: #5b5bd6;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}
.sb-resume:hover:not(:disabled) {
  background: #4f4fc4;
}
.sb-resume:disabled {
  opacity: 0.5;
  cursor: default;
}
@media (max-width: 860px) {
  .sb-body {
    grid-template-columns: 1fr;
  }
  .sb-panel {
    padding: 18px;
  }
  .sb-title {
    font-size: 22px;
  }
  .sb-foot-note {
    display: none;
  }
}
</style>
