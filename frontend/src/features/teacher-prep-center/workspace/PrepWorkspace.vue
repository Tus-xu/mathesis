<script setup lang="ts">
/**
 * 工作台路由组件（/teacher-v3/prep/w/:sessionId/:tab?）。
 *
 * - 挂载即拉权威快照（刷新/重进还原）；
 * - tab ∈ ppt|plan|classroom|materials（Studio 分栏，缺省 ppt）以及
 *   chat|overview|pptedit|planedit|classroomedit（全宽旧布局）；切换由 Shell 写 URL，
 *   本组件渲染对应 pane；chat = S2 对话三栏主面（R4b）；
 * - 顶栏 = PrepCenterShell（黄金图 §1）；
 * - 实时事件 = SSE（durable+live 双通道；选择卡/蓝图/AI 阶段实时驱动）；
 * - 后台 job（蓝图/工件生成）进行中 → 每 5s 静默轮询权威快照兜底（SSE 断线兜底），
 *   终态即停（进度语义完全来自服务端 job_summary，无前端假进度）；
 * - 等待 AI 回复（最后一条 timeline 是 user / session.status=processing）→ 每 3s 兜底轮询，
 *   AI 回复出现或 90s 上限即停（受理型异步链路无 job 行，job 轮询覆盖不到）。
 */
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
// --pc-* 视觉 token 必须随路由根组件注入（index.ts 的出口不参与路由加载）
import '@/features/teacher-prep-center/tokens/prep.css'
import PrepCenterShell from '@/features/teacher-prep-center/shell/PrepCenterShell.vue'
import ClassroomPane from '@/features/teacher-prep-center/workspace/ClassroomPane.vue'
import DeckPane from '@/features/teacher-prep-center/workspace/DeckPane.vue'
import LessonPlanPane from '@/features/teacher-prep-center/workspace/LessonPlanPane.vue'
import OverviewPane from '@/features/teacher-prep-center/workspace/OverviewPane.vue'
import StudioLayout from '@/features/teacher-prep-center/workspace/artifact/StudioLayout.vue'
import ArtifactPane from '@/features/teacher-prep-center/workspace/artifact/ArtifactPane.vue'
import { isStudioTabKey, type StudioTabKey } from '@/features/teacher-prep-center/workspace/artifact/types'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'
import { useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'
import type { V3DrawInsert } from '@/components/mathx/draw/drawCore'
import { toPngFile, useDrawingInsert } from './useDrawingInsert'
import { useToastStore } from '@/stores/toast'
import { openPrepEventStream, type PrepEventStream } from '@/features/teacher-prep-center/api/eventsClient'
import ChatComposer from '@/features/teacher-prep-center/workspace/conversation/ChatComposer.vue'
import ConversationStream from '@/features/teacher-prep-center/workspace/conversation/ConversationStream.vue'
import TextbookEvidencePanel from '@/features/teacher-prep-center/workspace/conversation/TextbookEvidencePanel.vue'
import {
  addFiles,
  bootstrapConversation,
  disposeConversation,
  onConversationEvent,
  reloadMessages,
  setStreamStatus,
  useConversation,
} from '@/features/teacher-prep-center/workspace/conversation/useConversation'

const route = useRoute()
const store = usePrepSessionStore()
const deckStore = useDeckEditorStore()
const toast = useToastStore()
const chat = useConversation()
const { insert: insertDrawing } = useDrawingInsert()

const sessionId = computed(() => String(route.params.sessionId || ''))

/* Studio 右栏 / 顶栏动作与 deck 编辑 store 共享同一份权威 deck 快照：
 * 原先仅 DeckPane 挂载时同步；S1 起 Studio 不再挂载 DeckPane，因此在工作台层同步一次，
 * 与 DeckPane 的 watcher 幂等共存（syncFromWorkspace 自带编辑临界保护）。 */
watch(
  () => store.current?.artifact.teaching_deck ?? null,
  (deck) => {
    if (deck) deckStore.syncFromWorkspace(deck)
  },
  { immediate: true, deep: false },
)
watch(
  () => store.currentSessionId,
  (id, old) => {
    if (id !== old) deckStore.reset()
  },
)

/* 权威快照 timeline 变化（SSE 快照 / 等待 AI 回复轮询 / 发送响应）→ 重载消息流。
 * 与 useConversation 内部兜底轮询并列，作为 SSE 在开发代理下被缓冲时的第二道自愈通道。 */
watch(
  () => store.current?.timeline?.length ?? 0,
  () => {
    if (store.currentSessionId) void reloadMessages()
  },
)

watch(
  sessionId,
  (id) => {
    if (id && id !== store.currentSessionId) {
      void store.loadWorkspace(id)
    }
    // 对话面：同步 bootstrap（会话切换即重置消息流并拉权威历史）
    if (id) bootstrapConversation(id)
  },
  { immediate: true },
)

/* ── SSE 实时事件（选择卡/蓝图提案/ai.stage/错误 → 权威快照刷新）────────── */
let stream: PrepEventStream | null = null

/** 会话 id 合法性守卫：非 UUID（空串 / undefined / 路由残缺）绝不开流，
 *  避免把坏 id 带进客户端内部重连循环（曾实测 GET /conversations/undefined/events）。 */
const SESSION_ID_RE = /^[0-9a-f-]{36}$/i

function isStreamableSessionId(id: string): boolean {
  return SESSION_ID_RE.test(id)
}

function closeStream() {
  stream?.close()
  stream = null
}

watch(
  sessionId,
  (id) => {
    closeStream()
    if (!id || !isStreamableSessionId(id)) return
    stream = openPrepEventStream(id, {
      onSnapshot: (ws) => {
        if (store.currentSessionId === id && !store.aiBusy) store.current = ws
      },
      onEvent: (frame) => {
        // 会话守卫：旧会话的迟到帧不得驱动新会话的对话面（防串台）
        if (store.currentSessionId !== id) return
        // 对话面：SSE 增量转发（ai.stage / 终态 → 消息流重载）
        onConversationEvent(frame)
        const type = frame.event_type
        if (
          type === 'conversation.updated' ||
          type === 'conversation.selection.requested' ||
          type === 'blueprint.proposed' ||
          type === 'blueprint.confirmed' ||
          type === 'blueprint.node.updated' ||
          type === 'assistant.message.completed' ||
          type === 'conversation.run.completed' ||
          type === 'conversation.basic_mode.entered'
        ) {
          void store.refreshCurrent(id)
        }
        // ai.stage / error 由 store 的 AI 流程自身消费（sendAiMessage 打开的独立流）；
        // 本工作台级流同样驱动阶段展示（去重由 UI 层幂等消化）
        const p = (frame.payload ?? {}) as Record<string, unknown>
        if (type === 'ai.stage' && store.aiBusy) {
          store.aiStage = { stage: String(p.stage ?? ''), label: String(p.stage_label ?? '') }
        }
      },
      onStatus: (status) => {
        setStreamStatus(status)
      },
      onError: () => {
        /* 断线由事件流内部退避重连；durable replay 权威补齐 */
      },
    })
  },
  { immediate: true },
)

/** 工作台路由 tab 白名单（S1 起）：四个成果页签走 Studio 分栏，
 *  编辑器/对话/本次备课保留全宽旧布局；无 tab 缺省 ppt（设计 §4.1）。 */
type WorkspaceTab =
  | 'chat'
  | 'classroom'
  | 'ppt'
  | 'plan'
  | 'materials'
  | 'overview'
  | 'pptedit'
  | 'planedit'
  | 'classroomedit'

const WORKSPACE_TABS = new Set<WorkspaceTab>([
  'chat',
  'classroom',
  'ppt',
  'plan',
  'materials',
  'overview',
  'pptedit',
  'planedit',
  'classroomedit',
])

const activeTab = computed<WorkspaceTab>(() => {
  const t = route.params.tab
  return typeof t === 'string' && WORKSPACE_TABS.has(t as WorkspaceTab)
    ? (t as WorkspaceTab)
    : 'ppt'
})

/** Studio 四页签之一（左对话 + 右成果栏）；编辑路由等仍走旧全宽布局。 */
const isStudio = computed(() => isStudioTabKey(activeTab.value))
const studioTab = computed<StudioTabKey>(() =>
  isStudioTabKey(activeTab.value) ? activeTab.value : 'ppt',
)

/** 底部 AI 条渲染白名单（S1/S3）：Studio 四页签 + chat 对话主面 + 深度编辑路由。
 *  - Studio/chat：列内 sticky（不进入平台侧栏）；
 *  - ppt/classroom 编辑器：overlay 悬浮（DeckPane 单页 AI 修改、课堂环节编辑依赖它）；
 *  - planedit 使用 PlanAiPanel；本次备课页无底部输入。 */
const editorComposerTab = computed(() => activeTab.value === 'pptedit' || activeTab.value === 'classroomedit')
const showComposer = computed(
  () => !!store.current && (isStudio.value || activeTab.value === 'chat' || editorComposerTab.value),
)

/* ── 后台 job 轮询（真实 job_summary 驱动；终态停） ─────────────────── */
const ACTIVE_JOB_STATES = new Set(['PENDING', 'CLAIMED', 'STARTED', 'RETRYING'])
let pollTimer: ReturnType<typeof setInterval> | null = null

function hasActiveJobs(): boolean {
  const jobs = store.current?.job_summary ?? []
  return jobs.some((j) => ACTIVE_JOB_STATES.has(String((j as { status?: unknown }).status)))
}

function stopPoll() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

watch(
  () => store.current,
  () => {
    if (hasActiveJobs()) {
      if (!pollTimer) {
        pollTimer = setInterval(() => {
          if (!hasActiveJobs()) {
            stopPoll()
            return
          }
          const id = store.currentSessionId
          if (id) void store.refreshCurrent(id)
        }, 5000)
      }
    } else {
      stopPoll()
    }
  },
)

/* ── 「等待 AI 回复」兜底轮询（与 job 轮询并列，条件各自独立）──────────
 * 「受理 → AI 回复」异步链路不产生 job 行，job 轮询覆盖不到：一旦 SSE 帧没被消费，
 * UI 会永久停在空态。此处按真实快照判定「老师刚发完话、AI 还没回」并 3s 兜底拉取权威快照，
 * 出现 assistant 消息或超过 90s 上限即停（不无限轮询、不伪造进度）。 ────────── */
const WAIT_POLL_MS = 3000
const WAIT_POLL_MAX_MS = 90_000
let waitTimer: ReturnType<typeof setInterval> | null = null
let waitStartedAt = 0
/** 本轮轮询自身写入的错误文案（恢复成功时按文案精确清除，不误伤其它错误态）。 */
let waitPollError: string | null = null

/** 权威快照最后一条 timeline 消息的角色（空 timeline → ''）。 */
function lastTimelineRole(): string {
  const tl = store.current?.timeline ?? []
  if (!tl.length) return ''
  return String(tl[tl.length - 1]?.role ?? '')
}

/** 是否仍在「等待 AI 回复」：最后一条是 user，或服务端受理后语义为 processing。 */
function awaitingAiReply(): boolean {
  if (!store.current) return false
  return lastTimelineRole() === 'user' || store.current.session.status === 'processing'
}

function stopWaitPoll() {
  if (waitTimer) {
    clearInterval(waitTimer)
    waitTimer = null
  }
  waitStartedAt = 0
  waitPollError = null
}

async function tickWaitPoll() {
  const id = store.currentSessionId
  // 已切走 / AI 已回复 / 超时上限 → 停止
  if (!id || !awaitingAiReply() || Date.now() - waitStartedAt > WAIT_POLL_MAX_MS) {
    stopWaitPoll()
    return
  }
  const ok = await store.refreshCurrent(id, (e) => {
    // 失败不静默：写入现有错误通道；但不放弃轮询（下一次成功即恢复）
    const msg = e instanceof Error ? e.message : String(e)
    waitPollError = msg
    store.currentError = msg
  })
  if (ok && waitPollError && store.currentError === waitPollError) {
    store.currentError = null
    waitPollError = null
  }
}

watch(
  () => store.current,
  () => {
    if (awaitingAiReply()) {
      if (!waitTimer) {
        waitStartedAt = Date.now()
        waitTimer = setInterval(() => void tickWaitPoll(), WAIT_POLL_MS)
      }
    } else {
      stopWaitPoll()
    }
  },
  { immediate: true },
)

// 会话切换：立即停掉上一会话的等待轮询（新会话由 store.current 变化重新判定）
watch(sessionId, () => {
  stopWaitPoll()
})

async function onCompanionInsert(ev: Event) {
  const d = (ev as CustomEvent).detail as { reqId?: string; kind?: string; draw?: V3DrawInsert } | undefined
  if (!d?.draw || d.kind !== 'figure') return
  if (activeTab.value !== 'ppt' && activeTab.value !== 'pptedit') return
  if (activeTab.value === 'ppt') {
    // Studio：不直接改 deck；先把绘图/公式快照挂到输入框附件，由教师描述页后发送给 Agent。
    try {
      const file = await toPngFile(d.draw)
      if (!file) {
        toast.info('当前画布没有可导出的图像，请先在画布中生成图形')
        window.dispatchEvent(new CustomEvent('tv3-companion-inserted', { detail: { reqId: d.reqId, handled: false } }))
        return
      }
      await addFiles([file], 'drawing')
      chat.state.draft = '请把这张图插入到第几页？（例如：插入到第 3 页例题下方）'
      toast.success('绘图已加入对话附件，请描述要插入的页面')
      window.dispatchEvent(new CustomEvent('tv3-companion-inserted', { detail: { reqId: d.reqId, handled: true } }))
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '绘图导出失败')
      window.dispatchEvent(new CustomEvent('tv3-companion-inserted', { detail: { reqId: d.reqId, handled: false } }))
    }
    return
  }
  const ok = await insertDrawing(d.draw)
  window.dispatchEvent(new CustomEvent('tv3-companion-inserted', { detail: { reqId: d.reqId, handled: ok } }))
}
onMounted(() => window.addEventListener('tv3-companion-insert', onCompanionInsert as EventListener))
onBeforeUnmount(() => {
  window.removeEventListener('tv3-companion-insert', onCompanionInsert as EventListener)
  stopPoll()
  stopWaitPoll()
  closeStream()
  disposeConversation()
})
</script>

<template>
  <div class="pc-workspace">
    <PrepCenterShell />
    <main class="pc-workspace__body">
      <div v-if="store.currentLoading && !store.current" class="pc-workspace__state">
        正在加载备课会话…
      </div>
      <div v-else-if="store.currentError && !store.current" class="pc-workspace__state pc-workspace__state--error">
        {{ store.currentError }}
      </div>
      <template v-else>
        <!-- S1 Studio 分栏（设计 §4.1）：左对话列 + 右成果四页签；只替换工作台内容区，
             不重绘平台 Shell。深度编辑仍走下面全宽旧布局路由。 -->
        <StudioLayout v-if="isStudio" :session-id="sessionId" :course-title="store.currentCourseTitle">
          <template #conversation>
            <!-- S3：composer 在对话列内（sticky 列内），不再以 viewport fixed 悬浮。 -->
            <ConversationStream class="pc-studio__stream" expanded studio />
            <ChatComposer v-if="showComposer" />
          </template>
          <template #artifact>
            <ArtifactPane :session-id="sessionId" :tab="studioTab" />
          </template>
        </StudioLayout>
        <!-- S2 对话三栏主面（R4b，golden1）：中 消息流+composer ｜ 右 教材依据面板 ≈300px。
             抽屉形态已移除（单实现冻结 G2）。 -->
        <div v-else-if="activeTab === 'chat'" class="pc-chat3">
          <div class="pc-chat3__main">
            <ConversationStream class="pc-chat3__stream" expanded />
            <ChatComposer v-if="showComposer" />
          </div>
          <TextbookEvidencePanel class="pc-chat3__evidence" :session-id="sessionId" />
        </div>
        <!-- 深度编辑 / 本次备课：保持既有全宽布局（设计 §3 方案 A）。 -->
        <ClassroomPane v-else-if="activeTab === 'classroomedit'" />
        <DeckPane v-else-if="activeTab === 'pptedit'" />
        <LessonPlanPane v-else-if="activeTab === 'planedit'" />
        <OverviewPane v-else />
        <ChatComposer v-if="showComposer && editorComposerTab" overlay />
      </template>
    </main>
  </div>
</template>

<style scoped>
.pc-workspace {
  /* --pc-viewport-h：嵌入外框后内容区可用高度（R1 G1；默认 100vh） */
  min-height: var(--pc-viewport-h, 100vh);
  display: flex;
  flex-direction: column;
  background: transparent;
}
.pc-workspace__body {
  flex: 1;
}
.pc-workspace__state {
  padding: 80px 0;
  text-align: center;
  font-size: 14px;
  color: var(--pc-text-muted);
  font-family: var(--pc-font);
}
.pc-workspace__state--error {
  color: var(--pc-danger);
}

/* S2 对话三栏主面：中栏消息流 + 右栏教材依据面板（左栏 = 固定 PrepSideNav）。
 * 1440×900 无横向滚动：右栏 300px 固定，中栏自适应；整面在内容区内不越界。 */
.pc-chat3 {
  display: flex;
  gap: 12px;
  box-sizing: border-box;
  height: calc(var(--pc-viewport-h, 100vh) - var(--pc-header-h));
  padding: 12px 16px;
}
/* S3：中栏 = 消息流（内部滚动）+ 列内 sticky composer。 */
.pc-chat3__main {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.pc-chat3__stream {
  flex: 1;
  min-width: 0;
  min-height: 0;
}
/* composer 已在列内（非 overlay）：只留小安全距，不再 96px 死空白。 */
.pc-chat3__stream :deep(.pc-conv__scroll) {
  padding-bottom: 12px;
}
.pc-chat3__evidence {
  min-height: 0;
}

/* S1 Studio 左列：消息流撑满列高，内部滚动；S3 composer 在列内 sticky。 */
.pc-studio__stream {
  flex: 1;
  min-height: 0;
  margin-bottom: 10px;
}
.pc-studio__stream :deep(.pc-conv__scroll) {
  padding-bottom: 12px;
}
</style>
