<script setup lang="ts">
/**
 * 底部 AI 条（W1-C · LEAD-BAR §3.2 / §3.3；全工作台共用）。
 *
 * - 白色胶囊 + 轻阴影，居中悬浮；
 * - 左：AI 图标 + 「正在修改: XX ×」浅蓝上下文胶囊（真实展开节点，可清除）；
 * - 中：多行 textarea（Enter 发送 / Shift+Enter 换行，随内容自动增高）；
 * - 右：麦克风（Web Speech API 真实转写，不支持则不渲染入口）+ 40px 主蓝圆形发送钮；
 * - busy 期间输入框保持可打字；点发送若上一轮仍在途 → 行内提示「上一条还在处理中」
 *   并不发送（不静默丢弃），整轮结束后恢复；上方阶段/失败/断线提示；
 *   行为在三条 Tab 下一致（共享单例状态）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'
import { sanitizeDeckText, useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'
import { COMPOSER } from '@/features/teacher-prep-center/copy/prepCopy'
import { textbookDisplayName } from '@/features/teacher-prep-center/workspace/classroom/TextbookCover.vue'
import { useSpeechInput } from '../classroom/useSpeechInput'
import {
  addFiles,
  clearEditTarget,
  formatBytes,
  MAX_DRAFT_ATTACHMENTS,
  removeAttachment,
  retryAttachment,
  submitDraft,
  submitDrawingDraft,
  useConversation,
} from './useConversation'

const props = withDefaults(defineProps<{ overlay?: boolean }>(), { overlay: false })
const route = useRoute()
const { state } = useConversation()
const store = usePrepSessionStore()
const deck = useDeckEditorStore()
const textarea = ref<HTMLTextAreaElement | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const dragging = ref(false)

/* ── 当前引用 chip（S3）：只读 deckStore 当前页，不改变发送语义 ─────────
 * 点击页预览卡/缩略图 → selectPage → currentIndex 变化 → chip 同步；
 * 清除引用 = 仅收起上下文展示（恢复「当前范围：整节课」），不修改 deck。 */
const referenceDismissed = ref(false)
watch(
  () => [deck.currentIndex, deck.deckId] as const,
  () => {
    referenceDismissed.value = false
  },
)
const currentPageLabel = computed(() => {
  const slide = deck.currentSlide
  if (!slide) return null
  const page = deck.currentIndex + 1
  const title = sanitizeDeckText(slide.title) || `第 ${page} 页`
  return `第 ${page} 页 · ${title}`
})
const hasPageReference = computed(() => !!currentPageLabel.value && !referenceDismissed.value)
const referenceText = computed(() =>
  hasPageReference.value && currentPageLabel.value
    ? `当前引用：${currentPageLabel.value}`
    : '当前范围：整节课',
)
function clearPageReference(): void {
  referenceDismissed.value = true
}

/** 当前 Tab（Studio 四成果页 + 对话面 + 三个深度编辑路由）。 */
const activeTab = computed(() => {
  const t = String(route.params.tab || '')
  if (['chat', 'materials', 'ppt', 'plan', 'classroom', 'pptedit', 'planedit', 'classroomedit'].includes(t)) return t
  return 'ppt'
})
/** 深度编辑路由：本输入条 = 「修改当前页」（真实 deck regen，落到权威 spec，刷新还原）。
 *  Studio 的 ppt 页签只是画布预览，不再把普通备课对话误标成「改当前页」。 */
const pageMode = computed(() => activeTab.value === 'pptedit')
/** 完整课堂设计编辑器：editTarget（当前展开的教学环节）只在该路由有意义。 */
const classroomMode = computed(() => activeTab.value === 'classroomedit')
/** 其余（Studio 四页签 / 对话面）：普通备课对话 + 三 chips。 */
const chatMode = computed(() => !pageMode.value && !classroomMode.value)

/** placeholder：Studio 一律用备课对话文案；编辑路由按当前页/环节语义。 */
const placeholder = computed(() => {
  if (pageMode.value) return COMPOSER.ppt
  if (classroomMode.value && state.editTarget) return COMPOSER.classroomTarget(state.editTarget.title)
  if (classroomMode.value) return COMPOSER.classroom
  return COMPOSER.chat
})
/** 服务端权威信号：本会话有在途生成（available_actions 含 cancel_run）。
 *  生成期间后端拒绝新消息（409）：点发送给行内提示并不发送（不静默丢弃），
 *  但**不再锁死输入框**——busy 期间教师仍可打字（2026-10-04：发送后全程有指示）。 */
const generating = computed(() => (store.current?.available_actions ?? []).some((a) => a.action === 'cancel_run'))

/** 上一轮在途（busy / 在途生成）：点发送时行内提示，不发送（诚实可见，不静默丢弃）。 */
const inFlight = computed(() => !pageMode.value && (state.busy || generating.value))

/** 图片仍在上传（S4）：禁止发送（按钮禁用 + 通知条给原因），避免把半成品发出去。 */
const uploadingAttachments = computed(() => state.attachments.some((a) => a.status === 'uploading'))
/** 附件上限 4 张（到达上限后入口禁用并说明）。 */
const canAddAttachments = computed(() => state.attachments.length < MAX_DRAFT_ATTACHMENTS)

const canSend = computed(() => {
  if (pageMode.value) return !!state.draft.trim() && !deck.aiBusy
  // 附件可在页签间保留；上传中任何模式下都不得发送（通知条给出原因）
  if (uploadingAttachments.value) return false
  return !!state.draft.trim()
})

/** 在途点击发送 → 行内提示「上一条还在处理中」；本轮结束后自动恢复（不静默丢弃）。 */
const sendBlocked = ref(false)
watch(inFlight, (busy) => {
  if (!busy) sendBlocked.value = false
})

/** 上方提示条：PPT 页呈现真实的单页修改阶段/失败；其余 Tab 维持会话阶段/失败/断线。 */
const notice = computed<{ kind: 'info' | 'error' | 'warn'; text: string } | null>(() => {
  if (pageMode.value) {
    if (deck.aiBusy) return { kind: 'info', text: deck.aiStageLabel || 'AI 正在修改当前页…' }
    if (deck.aiError) return { kind: 'error', text: deck.aiError }
    return null
  }
  // S4 附件提示：可读原因优先（类型/超限/上传中发送被阻止），上传中常驻说明
  if (state.attachmentsError) return { kind: 'error', text: state.attachmentsError }
  if (uploadingAttachments.value) return { kind: 'info', text: '图片上传中，完成后即可发送' }
  if (sendBlocked.value) return { kind: 'info', text: '上一条还在处理中' }
  if (state.stage) return { kind: 'info', text: state.stage }
  if (generating.value) return { kind: 'info', text: '正在生成，生成完成后可继续对话' }
  if (state.error) return { kind: 'error', text: state.error }
  if (state.streamStatus === 'reconnecting') return { kind: 'warn', text: '连接已断开，正在重连…' }
  return null
})
const mic = useSpeechInput({
  onResult: (text) => {
    state.draft = state.draft ? `${state.draft} ${text}` : text
    void resize()
  },
})

function onKeydown(e: KeyboardEvent): void {
  if (e.key !== 'Enter') return
  if (e.shiftKey || e.isComposing) return // Shift+Enter 换行 / 输入法组合中
  e.preventDefault()
  void send()
}

async function send(): Promise<void> {
  if (!canSend.value) return
  // PPT 页：本输入条承载「修改当前页」（与 placeholder 语义一致，禁止文案与行为不一致）。
  if (pageMode.value) {
    const instruction = state.draft.trim()
    const ok = await deck.aiModifyCurrentPage(instruction)
    if (ok) state.draft = ''
    await nextTick()
    resize()
    return
  }
  // Studio：绘图附件走确定性 drawing-insert，不进入普通续备/蓝图链路。
  if (state.attachments.some((a) => a.kind === 'drawing')) {
    await submitDrawingDraft()
    await nextTick()
    resize()
    return
  }
  // 上一轮仍在途：行内提示（不发送、不静默丢弃、不清空草稿）；整轮结束后恢复。
  if (inFlight.value) {
    sendBlocked.value = true
    return
  }
  await submitDraft()
  await nextTick()
  resize()
}
function resize(): void {
  const el = textarea.value
  if (!el) return
  el.style.height = 'auto'
  const line = 22
  el.style.height = `${Math.min(el.scrollHeight, line * 4 + 16)}px`
}

function onClearTarget(): void {
  clearEditTarget()
}

/* ── S4 图片附件入口（chatMode）：选择 / 粘贴 / 拖拽；上传与状态由 useConversation 收口 ── */
function pickFiles(): void {
  if (!chatMode.value || !canAddAttachments.value) return
  fileInput.value?.click()
}
function onFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  // 允许再次选择同一文件（input 不清空时 change 不触发）
  input.value = ''
  if (files.length) void addFiles(files)
}
function onPaste(e: ClipboardEvent): void {
  if (!chatMode.value) return
  const files = Array.from(e.clipboardData?.files || []).filter((f) => f.type.startsWith('image/'))
  if (!files.length) return
  e.preventDefault()
  void addFiles(files)
}
function onDragOver(e: DragEvent): void {
  if (!chatMode.value) return
  if (!Array.from(e.dataTransfer?.types || []).includes('Files')) return
  e.preventDefault()
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
  dragging.value = true
}
function onDragLeave(e: DragEvent): void {
  if (!chatMode.value) return
  const related = e.relatedTarget as Node | null
  if (related && (e.currentTarget as Node)?.contains?.(related)) return
  dragging.value = false
}
function onDrop(e: DragEvent): void {
  dragging.value = false
  if (!chatMode.value) return
  const files = Array.from(e.dataTransfer?.files || [])
  if (files.length) void addFiles(files)
}

/* ── composer 三 chips（golden1 S2；仅对话页渲染，全部真实行为/诚实禁用）──────
 * 引用教材 → 把当前教材章节的真实引用写入输入框（可编辑，随消息发出）；
 * 数学图形 → 插入可编辑椭圆方程模板（消息正文经 KaTeXText 渲染为行内公式）；
 * 上传文件 → 对话链路无附件后端能力 → 诚实禁用 + 原因（G12：禁止亮而无效的假入口）。 */
const citationText = computed(() => {
  const book = textbookDisplayName(store.currentCourseMeta.textbook)
  const sec = (store.current?.artifact.context?.section?.title || '').trim()
  return [book ? `《${book}》` : '', sec].filter(Boolean).join(' ')
})

function insertToDraft(text: string): void {
  const cur = state.draft.trim()
  state.draft = cur ? `${cur} ${text}` : text
  void nextTick(resize)
}

function insertCitation(): void {
  const cite = citationText.value
  if (!cite) return
  insertToDraft(`（引用教材：${cite}）`)
}

function insertMathTemplate(): void {
  insertToDraft('$\\frac{x^2}{a^2}+\\frac{y^2}{b^2}=1$')
}

/** 空态主行动按钮 → 聚焦本输入条（工作台唯一输入入口，不新开输入框）。 */
function focusInput(): void {
  textarea.value?.focus()
}
function onInsertCitation(ev: Event) {
  const text = String((ev as CustomEvent).detail?.text || '').trim()
  if (!text) return
  state.draft = state.draft.trim() ? `${state.draft.trim()}

${text}` : text
  void nextTick(() => textarea.value?.focus())
}
onMounted(() => {
  window.addEventListener('pc:focus-composer', focusInput)
  window.addEventListener('pc:insert-citation', onInsertCitation as EventListener)
})
onBeforeUnmount(() => {
  window.removeEventListener('pc:focus-composer', focusInput)
  window.removeEventListener('pc:insert-citation', onInsertCitation as EventListener)
})
</script>

<template>
  <div
    class="pc-composer"
    :class="{ 'is-overlay': props.overlay, 'is-dragover': dragging && chatMode }"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <!-- S4 草稿附件 chips：缩略图 + 文件名 + 上传真实状态 + 删除/重试 -->
    <div
      v-if="chatMode && state.attachments.length"
      class="pc-composer__attachments"
      data-testid="composer-attachments"
    >
      <div
        v-for="item in state.attachments"
        :key="item.id"
        class="pc-composer__attachment"
        :class="`is-${item.status}`"
        :data-testid="`attachment-chip-${item.id}`"
      >
        <img v-if="item.previewUrl" :src="item.previewUrl" class="pc-composer__attachment-thumb" alt="" />
        <span v-else class="pc-composer__attachment-thumb is-empty" aria-hidden="true">图</span>
        <span class="pc-composer__attachment-info">
          <span class="pc-composer__attachment-name" :title="item.name">{{ item.name }}</span>
          <span
            class="pc-composer__attachment-sub"
            :class="{ 'is-error': item.status === 'failed' }"
          >
            <template v-if="item.status === 'uploading'">
              <span
                class="pc-composer__attachment-bar"
                :class="{ 'is-indeterminate': typeof item.progress !== 'number' }"
                aria-hidden="true"
              >
                <span
                  :style="typeof item.progress === 'number' ? { width: `${Math.round(item.progress * 100)}%` } : undefined"
                ></span>
              </span>
              {{ typeof item.progress === 'number' ? `上传中 ${Math.round(item.progress * 100)}%` : '上传中…' }}
            </template>
            <template v-else-if="item.status === 'failed'">{{ item.error || '上传失败' }}</template>
            <template v-else>已就绪 · {{ formatBytes(item.size) }}</template>
          </span>
        </span>
        <button
          v-if="item.status === 'failed'"
          type="button"
          class="pc-composer__attachment-act"
          data-testid="attachment-retry"
          @click="retryAttachment(item.id)"
        >
          重试
        </button>
        <button
          type="button"
          class="pc-composer__attachment-x"
          :aria-label="`移除 ${item.name}`"
          :data-testid="`attachment-remove-${item.id}`"
          @click="removeAttachment(item.id)"
        >
          ×
        </button>
      </div>
    </div>

    <div v-if="notice" class="pc-composer__notice" :class="`pc-composer__notice--${notice.kind}`">
      <span class="pc-composer__notice-dot" aria-hidden="true"></span>{{ notice.text }}
    </div>
    <div class="pc-composer__pill">
      <span class="pc-composer__spark" aria-hidden="true">
        <svg viewBox="0 0 16 16"><path d="M8 1.6 9.6 6 14 7.6 9.6 9.2 8 13.6 6.4 9.2 2 7.6 6.4 6z" fill="currentColor" /></svg>
      </span>

      <div class="pc-composer__context">
      <!-- S3 当前引用 chip：来自 deckStore 当前页；清除后显示整节课范围（不伪造页引用）。 -->
      <div
        class="pc-composer__ref"
        :class="{ 'is-scope': !hasPageReference }"
        data-testid="current-reference-chip"
      >
        <template v-if="hasPageReference">
          <span class="pc-composer__ref-text" :title="referenceText">{{ referenceText }}</span>
          <button
            type="button"
            class="pc-composer__ref-x"
            data-testid="current-reference-clear"
            aria-label="清除当前引用"
            @click="clearPageReference"
          >
            ×
          </button>
        </template>
        <span v-else class="pc-composer__ref-text">{{ referenceText }}</span>
      </div>

      </div>

      <!-- 对话页三 chips（golden1）：上传图片=真实入口（S4）；引用教材/数学图形=真实写入输入框 -->
      <span v-if="chatMode" class="pc-composer__chips">
        <button
          type="button"
          class="pc-composer__chip pc-composer__chip--attach"
          data-testid="composer-attach-button"
          :disabled="!canAddAttachments"
          :title="canAddAttachments ? '上传图片（PNG/JPEG/WebP/GIF，最多 4 张；也可粘贴或拖入）' : '最多添加 4 张图片'"
          @click="pickFiles"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M10.9 5.1 6.3 9.7a1.8 1.8 0 0 0 2.6 2.6l4.4-4.4a3.2 3.2 0 0 0-4.6-4.6L4 7.9a4.6 4.6 0 0 0 6.5 6.5l3-3" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
          </svg>
          上传图片
        </button>
        <input
          ref="fileInput"
          type="file"
          class="pc-composer__file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          multiple
          data-testid="composer-file-input"
          @change="onFileChange"
        />
        <button
          type="button"
          class="pc-composer__chip"
          title="把当前教材章节引用写入输入框"
          :disabled="!citationText"
          @click="insertCitation"
        >
          引用教材
        </button>
        <button
          type="button"
          class="pc-composer__chip"
          title="插入椭圆方程模板（可编辑）"
          @click="insertMathTemplate"
        >
          数学图形
        </button>
      </span>

      <span v-if="state.editTarget && classroomMode" class="pc-composer__target">
        正在修改：{{ String(state.editTarget.nodeIndex + 1).padStart(2, '0') }} {{ state.editTarget.title }}
        <button type="button" class="pc-composer__target-x" aria-label="清除修改目标" @click="onClearTarget">×</button>
      </span>

      <textarea
        ref="textarea"
        v-model="state.draft"
        class="pc-composer__input"
        rows="1"
        :disabled="pageMode && deck.aiBusy"
        :placeholder="placeholder"
        @keydown="onKeydown"
        @input="resize"
        @paste="onPaste"
      ></textarea>

      <button
        v-if="mic.supported.value"
        type="button"
        class="pc-composer__mic"
        :class="{ 'is-recording': mic.listening.value }"
        :title="mic.error.value || (mic.listening.value ? '正在听取语音，点击结束' : '语音输入')"
        :aria-label="mic.listening.value ? '结束语音输入' : '开始语音输入'"
        @click="mic.toggle()"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <rect x="6.2" y="1.8" width="3.6" height="7.4" rx="1.8" fill="none" stroke="currentColor" stroke-width="1.3" />
          <path d="M3.8 7.8a4.2 4.2 0 0 0 8.4 0M8 12v2.2" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
        </svg>
      </button>

      <button
        type="button"
        class="pc-composer__send"
        :class="{ 'pc-composer__send--sq': classroomMode }"
        :disabled="!canSend"
        :title="uploadingAttachments ? '图片上传中，完成后即可发送' : '发送给 AI'"
        aria-label="发送给 AI"
        @click="send"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M2.2 8 13.8 2.4 9.8 13.8 7.9 8.9 2.2 8Z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <div v-if="dragging && chatMode" class="pc-composer__drop" aria-hidden="true">
      松开即可添加图片
    </div>
  </div>
</template>

<style scoped>
.pc-composer {
  /* S3：列内 sticky（不再是 viewport fixed）——只在对话列宽度内布局，
     800px / 200% 文字下不会越过内容区进入平台侧栏。 */
  position: sticky;
  bottom: 12px;
  flex: none;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 860px;
  margin: 0 auto;
  font-family: var(--pc-font);
}
/* 窄屏：平台 Dock（悬浮 AI 助手）位于右下；composer 预留右侧安全区，
   避免发送/语音按钮被遮挡（1440 左列远小于 Dock 位置，不受影响）。 */
@media (max-width: 900px) {
  .pc-composer {
    padding-right: 64px;
  }
}
/* 深度编辑路由（pptedit/classroomedit）：编辑器自身不是 flex 列，沿用既有悬浮
   composer 语义；宽度按内容区（扣除平台侧栏 216px）收敛，不覆盖侧栏。 */
.pc-composer.is-overlay {
  position: fixed;
  /* 编辑器三栏：缩略图 251 + 属性 292。composer 只落在画布列内，
     不再压住右侧「智能属性」；左/右同时收口后由 margin:auto 居中。 */
  left: calc(var(--tv3-nav-w, 216px) + 251px);
  right: 324px;
  bottom: 26px;
  z-index: 95;
  width: auto;
  max-width: 680px;
  margin: 0 auto;
  transform: none;
}
@media (max-width: 1180px) {
  .pc-composer.is-overlay {
    left: calc(50% + var(--pc-center-offset, 0px));
    right: auto;
    width: min(680px, calc(100vw - 264px));
    max-width: calc(100vw - 264px);
    transform: translateX(-50%);
  }
}
/* S3 当前引用 chip（composer 上方；真实页引用 / 整节课范围） */
.pc-composer__context {
  display: flex;
  width: 100%;
  padding: 0 2px 1px;
}
.pc-composer__ref {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  height: 24px;
  padding: 0 6px 0 10px;
  border-radius: 999px;
  background: var(--pc-primary-soft, #eef2ff);
  color: var(--pc-primary, #4f46e5);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
}
.pc-composer__ref.is-scope {
  padding-right: 10px;
  background: var(--pc-primary-soft, #eef2ff);
  color: var(--pc-primary, #4f46e5);
}
.pc-composer__ref-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pc-composer__ref-x {
  flex: none;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 14px;
  line-height: 1;
  padding: 0 3px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  align-self: center;
}
.pc-composer__ref-x:hover {
  color: var(--pc-danger, #dc2626);
}
.pc-composer__notice {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 14px;
  border-radius: 999px;
  font-size: 12px;
  background: var(--pc-panel, #fff);
  color: var(--pc-primary, #2563eb);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.08);
}
.pc-composer__notice--error {
  color: var(--pc-danger, #dc2626);
}
.pc-composer__notice--warn {
  color: var(--pc-warning, #d97706);
}
.pc-composer__notice-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--pc-primary, #2563eb);
  animation: pc-composer-pulse 1.2s ease-in-out infinite;
}
@keyframes pc-composer-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.3;
  }
}
.pc-composer__pill {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 8px;
  width: 100%;
  padding: 10px 12px 10px 14px;
  background: var(--pc-panel, #fff);
  border: 1px solid var(--pc-line, #e2e8f0);
  border-radius: 18px;
  box-shadow: 0 10px 30px rgba(16, 24, 40, 0.06);
}
.pc-composer__spark {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: var(--pc-primary-soft, #eff4ff);
  color: var(--pc-primary, #2563eb);
  margin-bottom: 2px;
}
.pc-composer__spark svg {
  width: 15px;
  height: 15px;
}
/* 对话页三 chips（golden1 composer；仅对话页渲染） */
.pc-composer__chips {
  flex: 0 1 auto;
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  align-self: center;
  min-width: 0;
}
.pc-composer__chip {
  height: 24px;
  padding: 0 9px;
  border: 1px solid var(--pc-line, #e5e9f2);
  border-radius: 999px;
  background: var(--pc-panel, #fff);
  color: var(--pc-text-2, #1f2937);
  font-size: 11.5px;
  font-family: inherit;
  white-space: nowrap;
  cursor: pointer;
}
.pc-composer__chip:hover:not(:disabled) {
  border-color: var(--pc-primary, #2563eb);
  color: var(--pc-primary, #2563eb);
  background: var(--pc-primary-soft, #eff4ff);
}
.pc-composer__chip:disabled {
  color: var(--pc-text-faint, #9ca3af);
  cursor: not-allowed;
}
.pc-composer__chip--attach {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.pc-composer__chip--attach svg {
  width: 12px;
  height: 12px;
}
.pc-composer__file {
  display: none;
}
/* S4 草稿附件 chips（缩略图 + 状态 + 删除/重试；紧凑不溢出） */
.pc-composer__attachments {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  width: 100%;
  max-width: 860px;
}
.pc-composer__attachment {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  max-width: 260px;
  padding: 4px 6px;
  border: 1px solid var(--pc-line, #e5e9f2);
  border-radius: 10px;
  background: var(--pc-panel, #fff);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
}
.pc-composer__attachment.is-failed {
  border-color: #f3c7c7;
  background: #fff8f8;
}
.pc-composer__attachment-thumb {
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: 6px;
  object-fit: cover;
  background: var(--pc-bg, #f6f8fb);
}
.pc-composer__attachment-thumb.is-empty {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  color: var(--pc-text-faint, #9ca3af);
}
.pc-composer__attachment-info {
  display: flex;
  flex-direction: column;
  min-width: 0;
  max-width: 150px;
}
.pc-composer__attachment-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--pc-text-2, #1f2937);
}
.pc-composer__attachment-sub {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 10.5px;
  line-height: 1.5;
  color: var(--pc-text-muted, #6b7280);
  white-space: nowrap;
}
.pc-composer__attachment-sub.is-error {
  color: var(--pc-danger, #dc2626);
}
.pc-composer__attachment-bar {
  display: inline-block;
  width: 36px;
  height: 3px;
  border-radius: 999px;
  background: var(--pc-line, #e5e9f2);
  overflow: hidden;
}
.pc-composer__attachment-bar > span {
  display: block;
  height: 100%;
  background: var(--pc-primary, #2563eb);
  transition: width 0.2s ease;
}
.pc-composer__attachment-bar.is-indeterminate > span {
  width: 45%;
  animation: pc-composer-attachment-indeterminate 1s ease-in-out infinite;
}
@keyframes pc-composer-attachment-indeterminate {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(230%);
  }
}
.pc-composer__attachment-act {
  flex: none;
  padding: 0 2px;
  border: none;
  background: transparent;
  color: var(--pc-primary, #2563eb);
  font-size: 11px;
  font-family: inherit;
  white-space: nowrap;
  cursor: pointer;
}
.pc-composer__attachment-x {
  flex: none;
  padding: 0 2px;
  border: none;
  background: transparent;
  color: var(--pc-text-muted, #6b7280);
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}
.pc-composer__attachment-x:hover {
  color: var(--pc-danger, #dc2626);
}
/* 拖拽落点提示（仅 chatMode；不拦截指针） */
.pc-composer__drop {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1.5px dashed var(--pc-primary, #2563eb);
  border-radius: 18px;
  background: rgba(239, 244, 255, 0.94);
  color: var(--pc-primary, #2563eb);
  font-size: 13px;
  font-weight: 600;
  pointer-events: none;
}
.pc-composer.is-dragover .pc-composer__pill {
  border-color: var(--pc-primary, #2563eb);
}
.pc-composer__target {
  flex: none;
  align-self: center;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 240px;
  padding: 4px 8px 4px 10px;
  border-radius: 999px;
  background: var(--pc-primary-soft, #eff4ff);
  color: var(--pc-primary, #2563eb);
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.pc-composer__target-x {
  border: none;
  background: transparent;
  color: var(--pc-primary, #2563eb);
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
}
.pc-composer__input::placeholder { color: #6b7280; }
.pc-composer__input {
  flex: 1;
  min-width: 0;
  align-self: center;
  max-height: 104px;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  font-size: 14px;
  font-family: inherit;
  line-height: 22px;
  color: var(--pc-text, #0f172a);
  overflow-y: auto;
}
/* 占位文字对比度（WCAG AA）：原 faint 约 2.5:1 → 6b7280 */
.pc-composer__input::placeholder {
  color: var(--pc-text-faint, #9ca3af);
}
.pc-composer__mic {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 40px;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: var(--pc-text-muted, #6b7280);
  cursor: pointer;
  align-self: center;
}
.pc-composer__mic:hover {
  color: var(--pc-primary, #2563eb);
}
.pc-composer__mic.is-recording {
  color: var(--pc-danger, #dc2626);
  animation: pc-composer-pulse 1.2s ease-in-out infinite;
}
.pc-composer__mic svg {
  width: 16px;
  height: 16px;
}
.pc-composer__send {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border: none;
  border-radius: 50%;
  background: var(--pc-primary, #2563eb);
  color: #fff;
  cursor: pointer;
  align-self: center;
}
.pc-composer__send:hover:not(:disabled) {
  background: var(--pc-primary-hover, #1d4fd8);
}
.pc-composer__send:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.pc-composer__send svg {
  width: 16px;
  height: 16px;
}
/* 课堂设计页发送钮（R6-S3fix · 黄金图 G23：实心蓝圆角方 ≈41×38，主蓝亮 #2F71FE）。
   其它 Tab 维持圆形（各屏黄金图口径不同；首页 LEAD-BAR 圆形规则不受影响）。
   禁用态保持实心底（黄金图默认态即实心蓝），以图标降透明度表达不可发送。 */
.pc-composer__send--sq {
  width: 41px;
  height: 38px;
  border-radius: 10px;
  background: var(--pc-primary-bright);
}
.pc-composer__send--sq:hover:not(:disabled) {
  background: var(--pc-primary-hover);
}
.pc-composer__send--sq:disabled {
  opacity: 1;
}
.pc-composer__send--sq:disabled svg {
  opacity: 0.5;
}
</style>
