<template>
  <!-- 引导式解题 v4 §4.2 / §8.1：学生插问回答卡（socratic_qa）。
       回答只答疑，不判分、不消耗主线预算、不自动推进；教材引用可展开，
       只有学生点“回到这道题”（一次性票）才恢复原目标。 -->
  <div class="soc-qa" data-soc-qa="">
    <div v-if="questionText" class="sq-question-block">
      <div class="sq-question-label">💬 你的问题</div>
      <div class="sq-question"><MarkdownView :text="tex(questionText)" :zoomable="false" /></div>
    </div>

    <div class="sq-answer-block">
      <div class="sq-answer-head">
        <span class="sq-avatar">π</span>
        <span class="sq-answer-label">先回答你的问题</span>
      </div>
      <div v-if="answerText" class="sq-answer">
        <MarkdownView :text="tex(answerText)" />
      </div>
      <div v-else class="sq-answer-empty">这次没有生成可展示的回答，换个问法再试试。</div>
    </div>

    <!-- 教材溯源：复用全局 socratic 引用徽标（点击展开原文摘录） -->
    <SocraticCitations :citations="citations" />

    <!-- 可选前置知识回溯：学生按需展开；历史/新消息都不自动弹全屏层 -->
    <SocraticBacktrackCard
      v-if="hasBacktrackCard"
      :card="backtrack_card"
      @resume="onBacktrackResume"
    />

    <div class="sq-actions">
      <button
        type="button"
        class="sq-resume"
        data-qa-action="resume"
        :disabled="sent"
        @click="onResume"
      >{{ sent ? '已回到这道题' : '回到这道题' }}</button>
      <span class="sq-note">插问不会自动推进主线；想继续时再点按钮。</span>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'
import { wrapBareLatex } from '@/utils/latex'
import SocraticCitations from './SocraticCitations.vue'
import SocraticBacktrackCard from './SocraticBacktrackCard.vue'

const props = defineProps({
  /** 学生原问题（展示用；不参与判答） */
  question: { type: String, default: '' },
  /** 插问回答正文（Markdown/KaTeX） */
  answer: { type: String, default: '' },
  /** [{doc_title, chunk_id, quote?}] 教材证据 */
  citations: { type: Array, default: () => [] },
  /** 可选的知识回溯卡（full card payload）；按需展开，不自动弹层 */
  backtrack_card: { type: Object, default: null },
  /** 一次性恢复票（{id, generation} 或纯 id，原样透传） */
  resume_ticket: { type: [Object, String], default: null },
})

const emit = defineEmits(['resume'])

const tex = (v) => wrapBareLatex(String(v ?? ''))
const questionText = computed(() => String(props.question || '').trim())
const answerText = computed(() => String(props.answer || '').trim())
const hasBacktrackCard = computed(() =>
  !!props.backtrack_card && typeof props.backtrack_card === 'object')

const sent = ref(false)
function ticketId() {
  const t = props.resume_ticket
  if (!t) return ''
  if (typeof t === 'string') return t
  return String(t.id || t.ticket || '')
}
function resumePayload() {
  return {
    ticket: ticketId(),
    resume_ticket: props.resume_ticket || null,
  }
}
function onResume() {
  if (sent.value) return
  sent.value = true
  emit('resume', resumePayload())
}
function onBacktrackResume(payload) {
  // 回溯卡上的“回到这道题”与 QA 恢复同义：转发一次并锁定本卡按钮
  if (sent.value) return
  sent.value = true
  emit('resume', payload && typeof payload === 'object' ? payload : resumePayload())
}
</script>

<style scoped>
.soc-qa {
  margin-top: 10px;
  padding: 12px 13px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(99, 102, 241, 0.28);
  background: rgba(250, 250, 255, 0.72);
}
.sq-question-block {
  padding-bottom: 9px;
  border-bottom: 1px dashed rgba(99, 102, 241, 0.2);
}
.sq-question-label {
  font-size: 11px;
  font-weight: 700;
  color: #6d28d9;
  margin-bottom: 3px;
}
.sq-question {
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--text-secondary, #334155);
}
.sq-question :deep(.md-body) {
  font-size: inherit;
  line-height: inherit;
}
.sq-question :deep(.md-body p) {
  margin: 0;
}
.sq-answer-block {
  margin-top: 9px;
}
.sq-answer-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 5px;
}
.sq-avatar {
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #5b5bd6;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 800;
}
.sq-answer-label {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-primary, #0f172a);
}
.sq-answer {
  font-size: 13px;
  line-height: 1.75;
  color: var(--text-primary, #0f172a);
}
.sq-answer-empty {
  font-size: 12px;
  color: var(--text-muted, #94a3b8);
}
.sq-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed rgba(99, 102, 241, 0.2);
}
.sq-resume {
  padding: 8px 16px;
  border-radius: var(--radius-md);
  border: 1.5px solid rgba(139, 92, 246, 0.5);
  background: linear-gradient(135deg, #7c3aed 0%, #8b5cf6 100%);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: filter 0.14s;
  touch-action: manipulation;
}
.sq-resume:hover:not(:disabled) {
  filter: brightness(1.06);
}
.sq-resume:disabled {
  opacity: 0.55;
  cursor: default;
}
.sq-note {
  font-size: 11px;
  color: var(--text-muted, #94a3b8);
}
</style>
