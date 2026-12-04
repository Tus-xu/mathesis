<template>
  <!-- 对话输入区（对齐演示项目：大圆角白卡 + 三入口 + Enter 提示 + 深靛发送）
       下方独立「引导式解题」开关：开启后本轮强制走 socratic_solver 逐步引导。 -->
  <div class="chat-input">
    <div v-if="tasks.length" class="ci-attach-row">
      <AttachmentCard
        v-for="t in tasks"
        :key="t.localId"
        :task="t"
        @remove="$emit('removeAttachment', t)"
        @retry="$emit('retryAttachment', t)"
      />
    </div>
    <div v-if="kbDocs.length" class="ci-attach-row">
      <span v-for="d in kbDocs" :key="d.id" class="ci-kb-chip" :title="d.title">
        <UiIcon name="book" :size="12" />
        <span class="ci-kb-chip__title">{{ d.title }}</span>
        <button type="button" class="ci-kb-chip__x" aria-label="移除引用" @click="$emit('removeKbDoc', d.id)">×</button>
      </span>
    </div>

    <div class="ci-box">
      <textarea
        ref="taRef"
        v-model="draft"
        class="ci-ta"
        rows="2"
        maxlength="4000"
        placeholder="写下你的问题，也可以粘贴题目截图"
        @keydown.enter.exact="onEnter"
        @paste="onPaste"
      ></textarea>

      <div class="ci-btns">
        <button class="icon-btn" :disabled="attachDisabled" title="上传附件（pdf/图片/office/md/txt，≤20MB）" @click="fileRef.click()">
          <UiIcon name="paperclip" :size="18" />
        </button>
        <input ref="fileRef" type="file" hidden multiple :accept="acceptExts" @change="onPick($event, false)" />

        <button class="icon-btn" :disabled="attachDisabled" title="拍照识题" @click="photoRef.click()">
          <UiIcon name="camera" :size="18" />
        </button>
        <input ref="photoRef" type="file" hidden accept="image/jpeg,image/png" capture="environment" @change="onPick($event, true)" />

        <button class="icon-btn" :class="{ 'ci-kb-on': kbDocs.length }" :disabled="streaming" title="引用知识库资料" @click="kbOpen = !kbOpen">
          <UiIcon name="book" :size="18" />
        </button>
        <KbPicker :open="kbOpen" :selected="kbDocs" @close="kbOpen = false" @toggle="onKbToggle" />

        <div class="flex-1"></div>
        <span v-if="pendingAttachments" class="ci-hint ci-hint-wait">附件解析中，就绪后才能发送…</span>
        <span v-else-if="failedAttachments" class="ci-hint ci-hint-err">附件解析失败，请重试或移除</span>
        <span v-else class="ci-hint">Enter 发送 · Shift+Enter 换行</span>

        <button
          v-if="streaming"
          class="btn btn-sm ci-stop"
          :class="{ 'ci-stop-pending': stopBusy }"
          :disabled="stopBusy"
          :aria-busy="stopBusy ? 'true' : 'false'"
          :title="stopBusy ? '正在停止生成，请稍候' : '停止生成'"
          @click="onStop"
        >
          <UiIcon name="stop" :size="12" /> {{ stopBusy ? '正在停止…' : '停止' }}
        </button>
        <button v-else class="ci-send" :disabled="!canSend" title="发送" @click="trySend">
          <UiIcon name="send" :size="15" /> 发送
        </button>
      </div>
    </div>

    <div class="ci-guide" :class="{ 'is-on': guided || journey }">
      <button
        type="button"
        class="ci-guide-switch"
        role="switch"
        :aria-checked="guided || journey ? 'true' : 'false'"
        :disabled="journey"
        :title="journey ? '完整学习旅程已包含引导式解题' : (guided ? '关闭引导式解题' : '开启引导式解题')"
        @click="!journey && $emit('update:guided', !guided)"
      >
        <span class="ci-guide-track"><span class="ci-guide-thumb"></span></span>
        <span class="ci-guide-label">引导式解题</span>
      </button>
      <!-- 第三个开关：完整学习旅程（默认关；开启时引导式解题呈受控选中） -->
      <button
        type="button"
        class="ci-journey-switch"
        :class="{ 'is-on': journey }"
        role="switch"
        data-ci-journey-toggle=""
        :aria-checked="journey ? 'true' : 'false'"
        :title="journey ? '关闭完整学习旅程' : '开启完整学习旅程：引导 → 个性化课堂 → 变式 → 报告'"
        @click="$emit('update:journey', !journey)"
      >
        <UiIcon name="map" :size="14" />
        <span class="ci-journey-label">完整学习旅程</span>
        <span class="ci-journey-state">{{ journey ? '开' : '关' }}</span>
      </button>
      <button
        type="button"
        class="ci-think-switch"
        :class="{ 'is-on': thinking }"
        role="switch"
        data-ci-thinking-toggle=""
        :aria-checked="thinking ? 'true' : 'false'"
        :title="thinking ? '关闭深度思考（更快）' : '开启深度思考（更稳，稍慢）'"
        @click="$emit('update:thinking', !thinking)"
      >
        <UiIcon name="brain" :size="14" />
        <span class="ci-think-label">深度思考</span>
        <span class="ci-think-state">{{ thinking ? '开' : '关' }}</span>
      </button>
      <span class="ci-guide-hint">{{ journey ? '完整旅程：引导 → 课堂 → 变式 → 报告' : (guided ? '一步步引导，不直接给答案' : '开启后 AI 带你逐步解题') }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import AttachmentCard from './AttachmentCard.vue'
import KbPicker from './KbPicker.vue'
import UiIcon from '@/components/common/UiIcon.vue'
import { ACCEPT_EXTS } from './useFileUpload'

const TA_MAX_H = 200

const props = defineProps({
  streaming: { type: Boolean, default: false },
  stopping: { type: Boolean, default: false },
  tasks: { type: Array, default: () => [] },
  rateLimitedUntil: { type: Number, default: 0 },
  thinking: { type: Boolean, default: true },
  webSearch: { type: Boolean, default: false },
  webSearchEnabled: { type: Boolean, default: false },
  kbDocs: { type: Array, default: () => [] },
  guided: { type: Boolean, default: false },
  journey: { type: Boolean, default: false },
})
const emit = defineEmits([
  'send',
  'stop',
  'pickFiles',
  'removeAttachment',
  'retryAttachment',
  'update:thinking',
  'update:webSearch',
  'update:guided',
  'update:journey',
  'toggleKbDoc',
  'removeKbDoc',
])

const draft = ref('')
const taRef = ref(null)
const fileRef = ref(null)
const photoRef = ref(null)
const kbOpen = ref(false)
const acceptExts = ACCEPT_EXTS
const stopPending = ref(false)
const stopBusy = computed(() => props.stopping || stopPending.value)
watch(
  () => props.streaming,
  (v) => {
    if (!v) stopPending.value = false
  },
)

const now = ref(Date.now())
let coolTimer = null
const attachLimited = computed(() => now.value < props.rateLimitedUntil)
const attachDisabled = computed(() => props.streaming || attachLimited.value)
const pendingAttachments = computed(() =>
  props.tasks.some((t) => ['preparing', 'hashing', 'uploading', 'uploaded', 'parsing'].includes(t.status)),
)
const failedAttachments = computed(() => props.tasks.some((t) => t.status === 'failed'))
const canSend = computed(
  () =>
    !props.streaming &&
    !pendingAttachments.value &&
    !failedAttachments.value &&
    (draft.value.trim().length > 0 ||
      props.tasks.some((t) => t.status === 'parsed') ||
      props.kbDocs.length > 0),
)

function onKbToggle(doc) {
  if (props.kbDocs.some((d) => d.id === doc.id)) {
    emit('removeKbDoc', doc.id)
  } else if (props.kbDocs.length < 5) {
    emit('toggleKbDoc', doc)
  }
}

watch(
  attachLimited,
  (v) => {
    clearInterval(coolTimer)
    if (v) {
      coolTimer = setInterval(() => {
        now.value = Date.now()
        if (!attachLimited.value) clearInterval(coolTimer)
      }, 1000)
    }
  },
  { immediate: true },
)

watch(draft, () => nextTick(autoGrow))
function autoGrow() {
  const ta = taRef.value
  if (!ta) return
  ta.style.height = 'auto'
  ta.style.height = Math.min(ta.scrollHeight, TA_MAX_H) + 'px'
}

function onEnter(event) {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  trySend()
}

function onStop() {
  if (stopBusy.value) return
  stopPending.value = true
  emit('stop')
}

function trySend() {
  if (!canSend.value) return
  const text =
    draft.value.trim() ||
    (props.kbDocs.length ? '请基于我引用的知识库资料回答问题' : '请分析我上传的文件')
  emit('send', text)
}

function clearDraft() {
  draft.value = ''
  nextTick(() => {
    autoGrow()
    taRef.value?.focus()
  })
}

function clearDraftIfUnchanged(sentText) {
  const current = draft.value.trim()
  if (current === '' || current === String(sentText || '').trim()) clearDraft()
}

function onPick(e, isPhoto) {
  const files = [...(e.target.files || [])]
  e.target.value = ''
  if (files.length) emit('pickFiles', { files, isPhoto })
}

function onPaste(e) {
  const files = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith('image/'))
  if (!files.length) return
  e.preventDefault()
  const named = files.map((f, i) => {
    if (f.name && f.name !== 'image.png') return f
    const ext = (f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')
    return new File(
      [f],
      `截图_${new Date().toISOString().slice(11, 19).replace(/:/g, '')}${i ? '_' + i : ''}.${ext}`,
      { type: f.type },
    )
  })
  emit('pickFiles', { files: named, isPhoto: true })
}

function insertText(t) {
  draft.value = draft.value ? `${draft.value} ${t}` : t
  taRef.value?.focus()
}

defineExpose({ insertText, clearDraft, clearDraftIfUnchanged })
</script>

<style scoped>
.chat-input {
  padding: 0 16px 12px;
  position: relative;
  z-index: 1301;
}
.ci-attach-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.ci-box {
  padding: 16px 18px 12px;
  background: var(--surface, #fff);
  border: 1px solid #e4e7f2;
  border-radius: 18px;
  box-shadow: 0 10px 30px rgba(16, 24, 40, 0.06);
  transition:
    border-color 0.16s ease,
    box-shadow 0.16s ease;
}
.ci-box:focus-within {
  border-color: rgba(91, 91, 214, 0.55);
  box-shadow:
    0 0 0 3px rgba(91, 91, 214, 0.1),
    0 12px 32px rgba(16, 24, 40, 0.07);
}
.ci-ta {
  width: 100%;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  font-family: var(--font);
  font-size: 15px;
  line-height: 1.65;
  color: var(--text-primary);
  max-height: 200px;
  min-height: 52px;
  display: block;
}
.ci-ta::placeholder {
  color: #98a2b3;
}
.ci-btns {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-top: 6px;
}
.icon-btn {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: none;
  cursor: pointer;
  transition:
    background 0.15s,
    color 0.15s;
  color: #667085;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.icon-btn:hover:not(:disabled) {
  background: #f0f1fb;
  color: #5b5bd6;
}
.icon-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.ci-hint {
  font-size: 12px;
  color: #98a2b3;
  margin-right: 10px;
  user-select: none;
}
.ci-hint-wait {
  color: #5b5bd6;
}
.ci-hint-err {
  color: var(--accent-red, #d92d20);
}
.ci-stop {
  color: var(--accent-red);
  border-color: rgba(239, 68, 68, 0.4);
  gap: 4px;
  border-radius: 999px;
}
.ci-stop:hover:not(:disabled) {
  background: #fef2f2 !important;
  color: var(--accent-red) !important;
}
.ci-stop-pending:disabled {
  opacity: 0.65;
  cursor: wait;
}
.ci-send {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 38px;
  padding: 0 18px;
  border: none;
  border-radius: 999px;
  background: #5b5bd6;
  color: #fff;
  font-size: 13.5px;
  font-weight: 700;
  cursor: pointer;
  box-shadow: 0 4px 14px rgba(91, 91, 214, 0.28);
  transition:
    background 0.15s ease,
    transform 0.1s ease;
}
.ci-send:hover:not(:disabled) {
  background: #4f4fc4;
}
.ci-send:active:not(:disabled) {
  transform: translateY(1px);
}
.ci-send:disabled {
  opacity: 0.42;
  cursor: not-allowed;
  box-shadow: none;
}
.ci-kb-on {
  opacity: 1;
  color: #5b5bd6;
  background: #eef0ff;
  box-shadow: inset 0 0 0 1px rgba(91, 91, 214, 0.2);
}
.ci-kb-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 260px;
  padding: 6px 8px;
  border-radius: 10px;
  background: #eef1ff;
  color: #4f4fc4;
  font-size: 12px;
  font-weight: 600;
}
.ci-kb-chip__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ci-kb-chip__x {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 0 2px;
  color: inherit;
  font-size: 14px;
  line-height: 1;
  border-radius: 6px;
}
.ci-kb-chip__x:hover {
  background: rgba(79, 70, 229, 0.12);
}
.ci-guide {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  padding: 10px 4px 0;
}
.ci-guide-switch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: none;
  background: none;
  padding: 0;
  cursor: pointer;
  color: #475467;
}
.ci-guide-track {
  width: 34px;
  height: 20px;
  border-radius: 999px;
  background: #d0d5dd;
  position: relative;
  transition: background 0.18s ease;
  flex: 0 0 auto;
}
.ci-guide-thumb {
  position: absolute;
  top: 3px;
  left: 3px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 3px rgba(16, 24, 40, 0.24);
  transition: transform 0.18s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.ci-guide.is-on .ci-guide-track {
  background: #5b5bd6;
}
.ci-guide.is-on .ci-guide-thumb {
  transform: translateX(14px);
}
.ci-guide-label {
  font-size: 13px;
  font-weight: 600;
}
.ci-guide.is-on .ci-guide-label {
  color: #4f4fc4;
}
.ci-guide-hint {
  font-size: 11.5px;
  color: #98a2b3;
}
/* 旅程开启时 guided 为受控只读选中：保留选中视觉，不显示禁用灰 */
.ci-guide-switch:disabled {
  cursor: default;
  opacity: 1;
}
.ci-journey-switch {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px 4px 7px;
  border: 1px solid #e4e7f2;
  border-radius: 999px;
  background: #fff;
  color: #667085;
  font-family: var(--font);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.16s ease;
}
.ci-journey-switch:hover {
  border-color: rgba(6, 182, 212, 0.45);
  color: #0e7490;
  background: #f7fdff;
}
.ci-journey-switch.is-on {
  border-color: rgba(6, 182, 212, 0.55);
  background: linear-gradient(135deg, #eef2ff 0%, #ecfeff 100%);
  color: #0e7490;
  box-shadow: inset 0 0 0 1px rgba(6, 182, 212, 0.12);
}
.ci-journey-state {
  min-width: 14px;
  padding: 0 5px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #667085;
  font-size: 10px;
  line-height: 16px;
  text-align: center;
}
.ci-journey-switch.is-on .ci-journey-state {
  background: linear-gradient(135deg, #4f46e5, #06b6d4);
  color: #fff;
}
.ci-think-switch {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px 4px 7px;
  border: 1px solid #e4e7f2;
  border-radius: 999px;
  background: #fff;
  color: #667085;
  font-family: var(--font);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.16s ease;
}
.ci-think-switch:hover {
  border-color: #c9cdf0;
  color: #4f4fc4;
  background: #f8f9ff;
}
.ci-think-switch.is-on {
  border-color: rgba(91, 91, 214, 0.4);
  background: #eef0ff;
  color: #3f3fb0;
  box-shadow: inset 0 0 0 1px rgba(91, 91, 214, 0.08);
}
.ci-think-state {
  min-width: 14px;
  padding: 0 5px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #667085;
  font-size: 10px;
  line-height: 16px;
  text-align: center;
}
.ci-think-switch.is-on .ci-think-state {
  background: #5b5bd6;
  color: #fff;
}
@media (max-width: 640px) {
  .ci-hint {
    display: none;
  }
  .ci-guide-hint {
    display: none;
  }
  .ci-journey-label {
    max-width: 92px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ci-box {
    padding: 14px 14px 10px;
    border-radius: 16px;
  }
}
</style>
