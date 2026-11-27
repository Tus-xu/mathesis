<template>
  <!-- 引导式解题 v4 §3.3 / §8.1：有界等待卡。
       等待不是挂起连接：显示真实阶段 + 已等秒数，给出三个明确出口；
       快照 ready 后主按钮只变“继续引导”，绝不自动推进。
       继续等 / 继续引导都发 continue（前端轮询或推进由视图层按 can_continue 决定）。 -->
  <div
    class="soc-wait"
    :class="{ 'is-ready': ready }"
    data-soc-wait=""
    :data-wait-ready="ready ? '1' : '0'"
  >
    <div class="sw-head" role="status" aria-live="polite">
      <span v-if="failed" class="sw-ready-dot is-failed" aria-hidden="true">!</span>
      <span v-else-if="!ready" class="sw-spinner" aria-hidden="true"></span>
      <span v-else class="sw-ready-dot" aria-hidden="true">✓</span>
      <span class="sw-title">{{ failed ? '后台求解没有完成' : (ready ? '证据已就绪，可以继续了' : '正在准备下一步') }}</span>
      <span v-if="elapsedText" class="sw-elapsed" data-wait-elapsed="">已等 {{ elapsedText }}</span>
    </div>

    <div class="sw-stage" data-wait-stage="">{{ stageText || '正在准备' }}</div>

    <div v-if="failed" class="sw-hint failed" data-wait-failed-hint="">
      求解超时或服务中断，我不会假装继续。你可以重试，也可以先说说自己的想法或问个问题。
    </div>
    <div v-else-if="ready" class="sw-hint ready" data-wait-ready-hint="">
      后台结果已经核对完成。点「继续引导」，我们接着往下走。
    </div>
    <div v-else class="sw-hint">
      后台还在检索 / 求解 / 核对，不会自动跳到下一步；你可以继续等，也可以先说说自己的想法。
    </div>

    <div v-if="pending_input_saved" class="sw-saved" data-wait-saved="">
      你之前写的思路已经保存，就绪后可以接着用。
    </div>

    <div class="sw-actions">
      <button
        v-if="failed"
        type="button"
        class="sw-btn primary"
        data-wait-action="retry"
        @click="onRetry"
      >重试求解</button>
      <button
        v-else
        type="button"
        class="sw-btn primary"
        data-wait-action="continue"
        @click="onContinue"
      >{{ ready ? '继续引导' : '继续等' }}</button>
      <button type="button" class="sw-btn" data-wait-action="thought" @click="onThought">
        先说说我的思路
      </button>
      <button type="button" class="sw-btn" data-wait-action="ask" @click="onAsk">
        问个问题
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'

const props = defineProps({
  /** 真实阶段文案：检索 / 求解 / 核对 */
  stage_text: { type: String, default: '' },
  /** 已等待毫秒数（前端轮询/视图层计算，伪造百分比一律禁止） */
  elapsed_ms: { type: Number, default: 0 },
  /** 快照 ready 后为 true：主按钮变“继续引导” */
  can_continue: { type: Boolean, default: false },
  session_id: { type: String, default: '' },
  /** 一次性恢复票（后端可能下发 {id, generation} 或纯 id，原样透传） */
  resume_ticket: { type: [Object, String], default: null },
  /** 学生在等待中写过的思路是否已保存（§8.1 pending_input_saved） */
  pending_input_saved: { type: Boolean, default: false },
})

const emit = defineEmits(['continue', 'thought', 'ask', 'retry'])

const liveReady = ref(false)
const liveFailed = ref(false)
const liveStage = ref('')
const liveElapsed = ref(null)
const startedAt = ref(0)
let timer = null
let polling = false

const ready = computed(() => props.can_continue === true || liveReady.value)
const failed = computed(() => liveFailed.value)
const stageText = computed(() => String(liveStage.value || props.stage_text || '').trim())
const elapsedText = computed(() => {
  const ms = Math.max(0, Number(liveElapsed.value ?? props.elapsed_ms) || 0)
  if (!ms) return ''
  if (ms < 1000) return `${Math.round(ms)} 毫秒`
  return `${Math.round(ms / 1000)} 秒`
})

function stopPolling() {
  polling = false
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

async function pollOnce() {
  if (!props.session_id || polling === false) return
  try {
    const body = await api.get(
      `/agent/tutor/sessions/${encodeURIComponent(props.session_id)}/state`,
    )
    const data = body?.data || body || {}
    if (data.status_text) liveStage.value = String(data.status_text)
    liveElapsed.value = Math.max(0, Date.now() - startedAt.value)
    if (data.readiness === 'ready') {
      liveReady.value = true
      liveFailed.value = false
      // 只保留阶段行一句；ready 说明交给下面的 hint，避免同一句显示两遍。
      liveStage.value = '下一步已经准备好'
      stopPolling()
    } else if (data.readiness === 'failed') {
      liveFailed.value = true
      liveStage.value = '求解超时或服务中断'
      stopPolling()
    }
  } catch {
    /* 网络抖动不停轮询；页面隐藏/卸载时统一清理 */
  }
}

function startPolling() {
  if (!props.session_id || ready.value) return
  startedAt.value = Date.now() - Math.max(0, Number(props.elapsed_ms) || 0)
  polling = true
  pollOnce()
  timer = setInterval(pollOnce, 1500)
}

watch(
  () => props.can_continue,
  (value) => { if (value) stopPolling() },
)
watch(
  () => props.session_id,
  () => {
    stopPolling()
    liveReady.value = false
    liveFailed.value = false
    liveStage.value = ''
    startPolling()
  },
)
onMounted(startPolling)
onBeforeUnmount(stopPolling)

function ticketId() {
  const t = props.resume_ticket
  if (!t) return ''
  if (typeof t === 'string') return t
  return String(t.id || t.ticket || '')
}

function basePayload() {
  return {
    session_id: props.session_id || '',
    ticket: ticketId(),
    resume_ticket: props.resume_ticket || null,
  }
}

function onContinue() {
  emit('continue', { ...basePayload(), can_continue: ready.value })
}
function onThought() {
  emit('thought', basePayload())
}
function onAsk() {
  emit('ask', basePayload())
}
function onRetry() {
  emit('retry', basePayload())
}
</script>

<style scoped>
.soc-wait {
  margin-top: 10px;
  padding: 12px 13px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(99, 102, 241, 0.3);
  background: rgba(250, 250, 255, 0.78);
}
.soc-wait.is-ready {
  border-color: rgba(13, 148, 136, 0.38);
  background: rgba(240, 253, 250, 0.72);
}
.sw-head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.sw-spinner {
  width: 13px;
  height: 13px;
  flex: 0 0 auto;
  border: 2px solid rgba(99, 102, 241, 0.22);
  border-top-color: #6366f1;
  border-radius: 50%;
  animation: sw-spin 0.8s linear infinite;
}
.sw-ready-dot {
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: #0d9488;
  color: #fff;
  font-size: 10px;
  font-weight: 800;
}
.sw-ready-dot.is-failed { background: #d97706; }
.sw-hint.failed { color: #b45309; }
.sw-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary, #0f172a);
}
.sw-elapsed {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--text-muted, #94a3b8);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.sw-stage {
  margin-top: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: #4f4fc4;
  line-height: 1.55;
}
.sw-hint {
  margin-top: 6px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--text-secondary, #475467);
}
.sw-hint.ready {
  color: #0f766e;
}
.sw-saved {
  margin-top: 7px;
  padding: 6px 9px;
  border-radius: 8px;
  background: rgba(255, 251, 235, 0.9);
  border: 1px solid rgba(245, 158, 11, 0.28);
  font-size: 11.5px;
  color: #92400e;
}
.sw-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.sw-btn {
  padding: 8px 15px;
  border-radius: var(--radius-md);
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
  border: 1.5px solid var(--border, #e2e8f0);
  background: var(--bg-white, #fff);
  color: var(--text-primary, #0f172a);
  transition: all 0.14s;
  touch-action: manipulation;
}
.sw-btn:hover {
  border-color: #8b5cf6;
  background: #f5f3ff;
}
.sw-btn.primary {
  border-color: rgba(139, 92, 246, 0.5);
  color: #fff;
  background: linear-gradient(135deg, #7c3aed 0%, #8b5cf6 100%);
}
.sw-btn.primary:hover {
  filter: brightness(1.06);
}
.soc-wait.is-ready .sw-btn.primary {
  border-color: rgba(13, 148, 136, 0.55);
  background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%);
}
@keyframes sw-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .sw-spinner { animation: none; }
}
</style>
