<template>
  <div class="view dialog-page">
    <!-- 对话主区域：标题栏 + 消息流 + 快捷指令 + 输入框（横向占满主内容宽度） -->
    <div class="dialog-main v4-chat">
      <div class="dialog-header">
        <div style="min-width:0;">
          <div class="ttl" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{{ activeTitle }}</div>
          <div style="font-size:11.5px;color:var(--ink3);margin-top:2px;">学习对话 · 基于当前上下文与学情回应</div>
        </div>
        <!-- sgv2（DESIGN §8.1）：步徽标升级——第 N/M 步 · 阶段 · 提示档 · 知识点 chips -->
        <div class="dialog-badges">
          <span class="step">{{ stepBadge }}</span>
          <span v-if="stepBadgeKp" class="step kp-chip" :title="`本步知识点：${stepBadgeKp}`">{{ stepBadgeKp }}</span>
        </div>
      </div>

      <div
        class="dialog-messages" :class="{ 'dialog-messages--reading': chat.messages.value.length }"
        ref="listRef" @scroll="onListScroll"
      >
        <div v-if="chat.msgLoading.value" class="list-loading"><span class="spinner"></span> 加载历史消息…</div>

        <template v-if="chat.messages.value.length">
          <!-- 历史向上分页 -->
          <div v-if="chat.historyHasMore.value" class="history-more">
            <button class="history-btn" :disabled="chat.historyLoading.value" @click="onLoadOlder">
              <span v-if="chat.historyLoading.value" class="spinner"></span>
              {{ chat.historyLoading.value ? '加载中…' : '加载更早消息' }}
            </button>
          </div>
          <MessageBubble
            v-for="m in chat.messages.value"
            :key="m.key"
            :msg="m"
            :conversation-id="chat.activeConvId.value"
            @journey-action="onJourneyAction"
            @clarify="sendText"
            @socratic-choice="onSocraticChoice"
            @regenerate="onRegenerate"
            @feedback="onFeedback"
            @edit="onEditMessage"
            @version-switch="onVersionSwitch"
            @quiz-enter="onQuizEnter"
            @quiz-explain="onQuizExplain"
            @quiz-answered="onQuizAnswered"
            @quiz-more="onQuizMore"
            @quiz-chain-action="onChainAction"
            @tutor-action="onTutorAction"
            @answer-confirm="onAnswerConfirm"
            @think-more="onThinkMore"
            @action="onActionClick"
            @complete-action="onCompleteAction"
            @interaction-submit="onInteractionSubmit"
            @need-problem="onNeedProblem"
            @knowledge-dismiss="onKnowledgeDismiss"
          />

        </template>

        <div v-else class="empty-state welcome home-welcome">
          <div class="home-grid">
            <section class="home-hero">
              <div class="hero-greet">{{ heroGreet }}，{{ auth.nickname || '同学' }} 👋</div>
              <h1 class="hero-title">今天想搞定什么<span class="text-gradient">数学题</span>？</h1>
              <div class="hero-sub">拍照、贴图、上传资料，AI 不直接给答案，一步步带你自己想出来</div>
              <div class="hero-entries">
                <div class="he-card c-indigo" @click="heroPhoto">📷<span>拍一道不会的题</span></div>
                <div class="he-card c-cyan" @click="heroGo('/library')" title="上传教材/笔记/试卷，AI 解析入库">📚<span>上传我的资料</span></div>
                <div class="he-card c-violet" @click="heroGo('/practice')">✏️<span>开始今日练题</span></div>
                <div class="he-card c-amber" @click="heroGo('/errors')">🔴<span>复习到期错题</span></div>
              </div>
              <div v-if="recentConvs.length" class="hero-recent">
                <div class="hr-title">最近学习</div>
                <div v-for="cv in recentConvs" :key="cv.id" class="hr-item" @click="heroOpenConv(cv.id)">
                  <span class="hr-dot"></span><span class="hr-name">{{ cv.title || '未命名对话' }}</span><span class="hr-go">继续 →</span>
                </div>
              </div>
            </section>
            <HomeLearningPanel
              :pulse="pulse"
              @review="startReview"
              @ask="onPulseAsk"
              @refresh="snapshot.load"
            />
          </div>
        </div>
      </div>

      <!-- 回到底部悬浮钮 -->
      <button v-if="showBackBtn" class="back-bottom glass-card" @click="onBackBottom">
        <UiIcon name="arrow-down" :size="14" />
        <span v-if="hasNew">有新消息</span>
      </button>

      <!-- 拖拽上传遮罩 -->
      <div v-if="dragOver" class="drop-mask">
        <div class="drop-inner">
          <UiIcon name="paperclip" :size="28" />
          <div>松开鼠标上传附件</div>
          <div class="drop-sub">pdf / 图片 / office / md / txt，≤20MB，最多 3 个</div>
        </div>
      </div>

      <SuggestionsGrid class="sugg" :collapsed="suggCollapsed" :personalized="personalizedSuggestions" @pick="onSuggest" />
      <!-- 旅程卡恢复（review-findings #22 / review-findings-2 #7）：消息流没有该
           journey 的卡但会话仍有可恢复旅程（active/paused/completed）时，在输入区
           上方渲染同一张卡，避免刷新/重新生成/停止后旅程“消失”。 -->
      <JourneyStatusCard
        v-if="recoveryJourney"
        class="journey-recovery"
        :card="recoveryJourney"
        :conversation-id="chat.activeConvId.value"
        @prepare="(...a) => onJourneyAction('prepare', ...a)"
        @enter="(...a) => onJourneyAction('enter', ...a)"
        @complete="(...a) => onJourneyAction('complete', ...a)"
        @variant="(...a) => onJourneyAction('variant', ...a)"
        @submit="(...a) => onJourneyAction('submit', ...a)"
        @report="(...a) => onJourneyAction('report', ...a)"
        @pause="(...a) => onJourneyAction('pause', ...a)"
        @resume="(...a) => onJourneyAction('resume', ...a)"
        @exit="(...a) => onJourneyAction('exit', ...a)"
        @retry-classroom="(...a) => onJourneyAction('retry-classroom', ...a)"
      />
      <ChatInput
        ref="inputRef"
        :streaming="chat.streaming.value"
        :tasks="upload.tasks"
        :rate-limited-until="upload.state.rateLimitedUntil"
        :kb-docs="selectedKbDocs"
        v-model:guided="guidedMode"
        v-model:journey="journeyMode"
        v-model:thinking="chat.thinkingOn.value"
        v-model:webSearch="chat.webSearchOn.value"
        :web-search-enabled="chat.webSearchOptInEnabled.value"
        @send="onSend"
        @stop="onStop"
        @pick-files="onPickFiles"
        @remove-attachment="upload.removeTask"
        @retry-attachment="upload.retry"
        @toggle-kb-doc="toggleKbDoc"
        @remove-kb-doc="removeKbDoc"
      />
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToastStore } from '@/stores/toast'
import { useSkillStore } from '@/stores/skill'
import { useConvStore } from '@/stores/conv'
import { SKILL_ID_BY_KEY } from '@/config/skills'
import { KP_ZH } from '@/components/student/labels'
import MessageBubble from '@/components/chat/MessageBubble.vue'
import ChatInput from '@/components/chat/ChatInput.vue'
import JourneyStatusCard from '@/components/chat/JourneyStatusCard.vue'
import SuggestionsGrid from '@/components/chat/SuggestionsGrid.vue'
import HomeLearningPanel from '@/components/student/HomeLearningPanel.vue'
import UiIcon from '@/components/common/UiIcon.vue'
import { useFileUpload } from '@/components/chat/useFileUpload'
import { resolveSkillKeysForSend, useChat } from '@/composables/useChat'
import { useLearningSnapshot } from '@/composables/useLearningSnapshot'
import { studentApi } from '@/api'
import { journeyApi } from '@/api/journey'
import { useConfirm } from '@/composables/useConfirm'
import { PHASE_ZH, SCAFFOLD_LABEL_ZH, SCAFFOLD_LEVEL_ZH, markChoiceUsed, markInteractionUsed, uuid } from '@/components/chat/messageModel'
import { openImmersive } from '@/composables/useImmersive'

const route = useRoute()

const router = useRouter()
const toast = useToastStore()
const upload = useFileUpload(toast)
const skillStore = useSkillStore()
// 对话输入框下方的「引导式解题」触发器：开启后本轮强制 socratic_solver
// 引导式开关是学习偏好：刷新/换会话后仍应保持，否则正在引导的会话会显示成关闭。
const guidedMode = ref(false)
try { guidedMode.value = localStorage.getItem('ma_guided_solving') === '1' } catch { /* 隐私模式 */ }
watch(guidedMode, (v) => {
  try { localStorage.setItem('ma_guided_solving', v ? '1' : '0') } catch { /* 隐私模式 */ }
})
// 完整学习旅程开关（Task 7）：默认关，localStorage 记忆；开启时引导式解题呈受控选中。
const journeyMode = ref(false)
try { journeyMode.value = localStorage.getItem('ma_learning_journey') === '1' } catch { /* 隐私模式 */ }
watch(journeyMode, (v) => {
  try { localStorage.setItem('ma_learning_journey', v ? '1' : '0') } catch { /* 隐私模式 */ }
})
const conv = useConvStore()
const { confirm } = useConfirm()

const listRef = ref(null)
const inputRef = ref(null)
// 草稿清空回执（T04a）：SSE meta 到达（请求已受理）后才清空 composer；
// 失败/断流时保留原文，学生可直接重试。
let pendingDraftText = ''

/* ===== 滚动状态 ===== */
const showBackBtn = ref(false)
const hasNew = ref(false)
const dragOver = ref(false)
let dragDepth = 0

/* ===== useChat：仅负责消息与 SSE 流控（会话列表由 conv store 统一管理） ===== */
const chat = useChat({
  manageConversations: false,
  hooks: {
    onEvent: onSseActivity,
    onConversationId: (id) => {
      conv.select(id)
      history.replaceState(null, '', `/dialog/${id}`)
      // 新会话由后端在首次对话时才创建：立即刷新侧栏列表，
      // 否则列表停留在"暂无会话"，要手动刷新页面才能看到历史（2026-08-29 N4 回归发现）
      conv.load().catch(() => {})
    },
    onTitle: (t) => conv.updateTitle(conv.activeId, t),
    onAction: handleAction,
    onLatex: (d) => {
      if (d?.latex) inputRef.value?.insertText(`$${d.latex}$`)
      if (d?.ambiguous) toast.info('公式可能有歧义，请核对草稿后再发送')
    },
    onFileParsed: (d) => {
      const t = upload.tasks.find((x) => x.fileId === d.file_id)
      if (t && d.status === 'parsed') {
        t.status = 'parsed'
        t.engine = d.parse_engine || t.engine
      }
      toast.success(`文件《${d.filename}》解析完成`)
    },
    resolveSkills: (keys) => keys.map((k) => SKILL_ID_BY_KEY[k]).filter(Boolean),
  },
})
// 打开一条引导会话时，开关应如实显示为“开”。不能只看“助手消息是否已出现”：
// 助手空壳先到、卡片稍后才追加，早同步会把 guided 锁成 false。直接监听
// “会话里是否已有 socratic 卡片/技能”，出现时才置开；学生之后手动关掉不再强制打开。
const hasSocraticMessage = computed(() =>
  chat.messages.value.some(
    (m) => m.skill === 'socratic_solver'
      || (m.cards || []).some((c) => String(c.type || c.card_type || '').startsWith('socratic_')),
  ),
)
watch(hasSocraticMessage, (guided) => {
  // 旅程模式开启时，历史 socratic 卡不得把 guided 开关“误点亮”并持久化到 ma_guided_solving
  if (guided && !journeyMode.value) guidedMode.value = true
}, { immediate: true })
// 关闭旅程后重新评估：当前会话若已有 socratic 引导消息，guided 必须恢复为开，
// 不能因为旅程开关关闭而静默断开进行中的引导（review-findings #16）。
watch(journeyMode, (on) => {
  if (!on && hasSocraticMessage.value) guidedMode.value = true
})

/** 当前会话里最新 journey_status 卡的 journey_id（用于后续消息的恢复与归属复核）。 */
const activeJourneyId = computed(() => {
  const msgs = chat.messages.value
  for (let i = msgs.length - 1; i >= 0; i--) {
    const cards = msgs[i]?.cards || []
    for (let j = cards.length - 1; j >= 0; j--) {
      const c = cards[j]
      if ((c?.card_type || c?.type) === 'journey_status' && c.journey_id) {
        return String(c.journey_id)
      }
    }
  }
  return ''
})

/** 消息窗口里所有 journey_status 卡所属的 journey（恢复卡按 journey_id 比对）。 */
const messageJourneyIds = computed(() => {
  const ids = new Set()
  for (const m of chat.messages.value) {
    for (const c of m?.cards || []) {
      if ((c?.card_type || c?.type) === 'journey_status' && c.journey_id) {
        ids.add(String(c.journey_id))
      }
    }
  }
  return ids
})

/** 旅程开启时随消息透传的上下文（关闭时返回空对象，现有行为零变化）。 */
function journeySendOpts() {
  if (!journeyMode.value) return {}
  return {
    journeyMode: true,
    ...(activeJourneyId.value ? { journeyId: activeJourneyId.value } : {}),
  }
}

/**
 * 统一发送解析（review-findings #15）：journey > guided > skillStore。
 * onSend / onSuggest / sendText（澄清卡）等所有入口共用，避免建议卡或
 * 澄清回答绕过旅程/引导，被当成普通自由对话发出去。
 */
function sendModeOpts(activeKeys) {
  return {
    skillKeys: resolveSkillKeysForSend({
      journeyMode: journeyMode.value,
      guidedMode: guidedMode.value,
      activeKeys,
    }),
    ...journeySendOpts(),
  }
}

/* ===== 旅程卡恢复（review-findings #22 / review-findings-2 #7） ===== */
const recoveryJourney = ref(null)
let recoverySeq = 0
// 可恢复状态：active/paused 继续旅程，completed 仅用于查看报告；
// exited 等终态不再恢复（旅程已结束，恢复卡没有可操作入口）。
const RECOVERABLE_STATUSES = new Set(['active', 'paused', 'completed'])

/**
 * 消息流里没有该 journey 的卡时，按会话找回可恢复旅程并渲染恢复卡。
 * 判定按 journey_id 比对：历史里其它 journey 的旧卡不得压制最新旅程；
 * paused/completed 旅程刷新后也应可达（completed 只展示报告入口）。
 * 触发时机：对话加载、重新生成、停止生成之后。
 */
async function restoreJourneyCard() {
  const cid = String(chat.activeConvId.value || '')
  const seq = ++recoverySeq
  // 先清掉上一会话的恢复卡，防止旧 journey 快照在新会话下继续展示。
  recoveryJourney.value = null
  if (!cid) return
  try {
    const data = await journeyApi.byConversation(cid)
    if (seq !== recoverySeq || String(chat.activeConvId.value || '') !== cid) return
    const journeyId = String(data?.journey_id || '')
    const status = String(data?.status || '')
    // 消息窗口已有该 journey 的卡：卡自身会轮询并保持最新，恢复卡必须让位。
    if (!journeyId || messageJourneyIds.value.has(journeyId)) return
    recoveryJourney.value = RECOVERABLE_STATUSES.has(status) ? data : null
  } catch {
    // 404（无旅程）/403/网络失败：不显示恢复卡，不伪造旅程存在
    if (seq === recoverySeq) recoveryJourney.value = null
  }
}

// 消息流出现“该 journey”的旅程卡后，恢复卡立即退场（同一 journey 不双卡）。
watch(messageJourneyIds, (ids) => {
  const rj = recoveryJourney.value
  if (rj && ids.has(String(rj.journey_id || ''))) recoveryJourney.value = null
})

async function onStop() {
  await chat.stopStreaming()
  await restoreJourneyCard()
}

async function onRegenerate(msg) {
  await chat.regenerate(msg)
  await restoreJourneyCard()
}

/** 旅程卡事件：只做视图反馈与滚动，不复算业务状态（状态以服务端公开快照为准）。 */
function onJourneyAction(type, payload) {
  if (type === 'prepare') {
    toast.success('个性化课堂已开始准备，完成后卡片会自动更新')
  } else if (type === 'variant') {
    scrollBottom(true)
  } else if (type === 'submit' && payload?.errorRecorded) {
    toast.info('这道错题已收录到错题本')
  }
}

// ===== S1 首页 hero（V2 文档：首页即对话学习） =====
import { useAuthStore } from '@/stores/auth'
const auth = useAuthStore()

/* ===== 首页学情脉搏：BKT + FSRS 真实数据，对话为空时作为“下一步”入口 ===== */
const snapshot = useLearningSnapshot()
const pulse = computed(() => ({
  loading: snapshot.loading.value,
  mastery: snapshot.mastery.value,
  masteredCount: snapshot.masteredCount.value,
  totalKpCount: snapshot.totalKpCount.value,
  streakDays: snapshot.streakDays.value,
  weekAnswered: snapshot.weekAnswered.value,
  weekAccuracy: snapshot.weekAccuracy.value,
  delta7d: snapshot.delta7d.value,
  dueCount: snapshot.dueCount.value,
  weakest: snapshot.weakest.value,
  topWeak: snapshot.topWeak.value,
  topDue: snapshot.topDue.value,
  hasData: snapshot.hasData.value,
}))
const personalizedSuggestions = computed(() => snapshot.suggestions.value)

const heroGreet = computed(() => {
  const h = new Date().getHours()
  if (h < 6) return '夜深了'
  if (h < 12) return '上午好'
  if (h < 14) return '中午好'
  if (h < 18) return '下午好'
  return '晚上好'
})
const recentConvs = computed(() => {
  // B3（V2 文档）：按标题去重（两条同名会话只留最新一条），再取前 3
  const seen = new Set()
  return (conv?.items || []).filter((c) => {
    const k = (c.title || '').trim()
    if (!k || seen.has(k)) return false
    seen.add(k)
    return true
  }).slice(0, 3)
})
function heroPhoto() {
  document.querySelector('button[title="拍照识题"]')?.click()
}
function heroAttach() {
  // S15：上传资料走知识库页（入库管理），对话内附件仍走输入框 📎
  router.push('/kb')
}
function heroGo(path) {
  router.push(path)
}
function heroOpenConv(id) {
  router.push(`/dialog/${id}`)
}

const activeTitle = computed(
  () => conv.items.find((c) => c.id === conv.activeId)?.title || '新对话'
)

/** 顶部步骤徽标：以后端 socratic 进度卡为唯一事实源（此前按消息数估算，会误导进度）。
 * sgv2（DESIGN §8.1）升级：第 N/M 步 · 阶段（诊断中/引导中/补课中/收尾）· 提示档，
 * 知识点 chips 由 stepBadgeKp 单独渲染；旧 progress 卡缺 phase/scaffold 字段时逐项隐藏。 */
const stepBadge = computed(() => {
  const msgs = chat.messages.value
  for (let i = msgs.length - 1; i >= 0; i--) {
    const cards = msgs[i]?.cards || []
    for (let j = cards.length - 1; j >= 0; j--) {
      const c = cards[j]
      const t = c?.card_type || c?.type || ''
      if (t === 'socratic_progress' && (c.steps_count || c.current_step)) {
        const parts = [`第 ${c.current_step} 步 / 共 ${c.steps_count} 步`]
        if (PHASE_ZH[c.phase]) parts.push(PHASE_ZH[c.phase])
        const scaffold =
          (c.scaffold_level ?? null) !== null
            ? SCAFFOLD_LEVEL_ZH[Number(c.scaffold_level)]
            : SCAFFOLD_LABEL_ZH[c.scaffold_label]
        if (scaffold) parts.push(`提示档 ${scaffold}`)
        return parts.join(' · ')
      }
      if (t === 'socratic_complete') return '已完成 ✓'
      if (t === 'socratic_start' && c.steps_count) {
        const parts = [`第 1 步 / 共 ${c.steps_count} 步`]
        if (PHASE_ZH[c.phase]) parts.push(PHASE_ZH[c.phase])
        return parts.join(' · ')
      }
    }
  }
  if (chat.streaming.value) return '引导中…'
  if (!msgs.length) return '新对话'
  return '对话中'
})

/** 顶部知识点 chip：与步徽标同源（progress/start 卡的 kp_name，缺省不渲染） */
const stepBadgeKp = computed(() => {
  const msgs = chat.messages.value
  for (let i = msgs.length - 1; i >= 0; i--) {
    const cards = msgs[i]?.cards || []
    for (let j = cards.length - 1; j >= 0; j--) {
      const c = cards[j]
      const t = c?.card_type || c?.type || ''
      if ((t === 'socratic_progress' || t === 'socratic_start') && c.kp_name) return c.kp_name
    }
  }
  return ''
})

/** 建议卡：首轮发送后收起为 slim 条 */
const suggCollapsed = computed(() => chat.messages.value.length > 0)

/* ===== 滚动管理 ===== */
// 学生停在底部时，流式 token/交互卡/知识卡都必须继续跟随；学生主动上滑后
// 不再抢滚动，只亮“有新消息”。旧逻辑用 240px 阈值，长公式一次增长超过阈值
// 就会停止跟随，最后一行/卡片被输入区挡住。
let stickBottom = true

function scrollBottom(force = false) {
  nextTick(() => {
    const el = listRef.value
    if (!el) return
    if (force) stickBottom = true
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 240
    if (force || stickBottom || nearBottom) {
      el.scrollTop = el.scrollHeight
      hasNew.value = false
    }
  })
}

function onSseActivity(event, data) {
  if (event === 'meta') {
    // 服务端已接受本条消息，才清理随消息发出的附件任务
    upload.clearSent()
  }
  if (event === 'meta' && pendingDraftText) {
    inputRef.value?.clearDraftIfUnchanged(pendingDraftText)
    pendingDraftText = ''
  } else if (event === 'stream_end') {
    pendingDraftText = ''
  }
  if (event === 'stream_start') {
    stickBottom = true
    hasNew.value = false
  }
  // 卡是“下一步要作答/要阅读的对象”：把卡头滚进视口，而不是盲目滚到消息底部。
  // 知识卡很长，滚到底会把标题/第一层/动态图全推上去；交互卡也会被输入区挡住。
  if (event === 'card' && data && typeof data === 'object') {
    nextTick(() => {
      const el = listRef.value
      if (!el) return
      const cards = el.querySelectorAll(
        '.soc-knowledge, .soc-ix, .soc-choices, .soc-complete, .journey-card',
      )
      const card = cards[cards.length - 1]
      if (!card) return
      // 旅程状态卡较高且带操作按钮：滚到列表底部，保证“准备课堂/进入/变式”不被输入条挡住。
      if (card.classList.contains('journey-card')) {
        stickBottom = true
        el.scrollTop = el.scrollHeight
        hasNew.value = false
        return
      }
      stickBottom = false
      const top = card.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop
      el.scrollTop = Math.max(0, top - 12)
      hasNew.value = false
    })
    return
  }
  nextTick(() => {
    const el = listRef.value
    if (!el) return
    if (stickBottom) {
      el.scrollTop = el.scrollHeight
      hasNew.value = false
    } else if (chat.streaming.value) {
      hasNew.value = true
    }
  })
}

watch(chat.streaming, (v) => {
  if (v) {
    stickBottom = true
    hasNew.value = false
    scrollBottom(true)
  }
})

function onListScroll() {
  const el = listRef.value
  if (!el) return
  const dist = el.scrollHeight - el.scrollTop - el.clientHeight
  showBackBtn.value = dist > 240
  stickBottom = dist <= 120
  if (dist <= 240) hasNew.value = false
  if (el.scrollTop < 80 && chat.historyHasMore.value && !chat.historyLoading.value && !chat.msgLoading.value) {
    onLoadOlder()
  }
}

async function onLoadOlder() {
  const el = listRef.value
  const prevH = el?.scrollHeight || 0
  const prevTop = el?.scrollTop || 0
  const added = await chat.loadOlderMessages()
  if (added > 0 && el) {
    nextTick(() => { el.scrollTop = el.scrollHeight - prevH + prevTop })
  }
}

function onBackBottom() {
  hasNew.value = false
  scrollBottom(true)
}

/* ===== 拖拽上传 ===== */
function hasFiles(e) {
  return [...(e.dataTransfer?.types || [])].includes('Files')
}
function onDragOver(e) {
  if (!hasFiles(e) || chat.streaming.value) return
  if (e.type === 'dragenter') dragDepth++
  dragOver.value = true
}
function onDragLeave() {
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) dragOver.value = false
}
function onDrop(e) {
  dragDepth = 0
  dragOver.value = false
  if (chat.streaming.value) return
  const files = [...(e.dataTransfer?.files || [])]
  if (files.length) {
    const hasImg = files.some((f) => /^image\//.test(f.type || ''))
    upload.addFiles(files, { purpose: hasImg ? 'question_photo' : 'chat_attachment' })
  }
}

/* ===== 发送 ===== */
function onSend(text) {
  if (chat.streaming.value) return
  // 附件未就绪时绝不静默丢弃：解析中的图片曾被当作纯文字发出去，
  // 模型只看到“帮我求解这个题目”，于是把指令本身当成题干。
  if (upload.tasks.some((t) => ['preparing', 'hashing', 'uploading', 'uploaded', 'parsing'].includes(t.status))) {
    toast.info('附件还在解析，请稍候再发送')
    return
  }
  if (upload.tasks.some((t) => t.status === 'failed')) {
    toast.error('附件解析失败，请重试或移除后再发送')
    return
  }
  const atts = upload.parsedAttachments().map((a) => {
    const t = upload.tasks.find((x) => x.fileId === a.file_id)
    return {
      ...a,
      localUrl: t?.file && a.kind === 'image' ? URL.createObjectURL(t.file) : '',
    }
  })
  const kbIds = selectedKbDocs.value.map((d) => d.id)
  pendingDraftText = text
  // 发送优先级：完整学习旅程 > 引导式解题 > 已点亮技能（journey/guided 都走 socratic）
  chat.doSend(text, {
    attachments: atts,
    displayText: text,
    kbDocIds: kbIds,
    ...sendModeOpts(skillStore.activeKeys),
  })
  // 不在这里清理：等后端 meta 到达再清。请求失败/断流时附件仍可重试，
  // 而不是“气泡里有图、重试却没图”。
  // 引用的知识库资料保持选中（ima 式）：后续追问继续携带，直到学生手动移除
}

/* ===== 知识库引用选择（ima 式） ===== */
const selectedKbDocs = ref([])
function toggleKbDoc(doc) {
  if (selectedKbDocs.value.some((d) => d.id === doc.id)) return
  if (selectedKbDocs.value.length >= 5) return
  selectedKbDocs.value = [...selectedKbDocs.value, { id: doc.id, title: doc.title }]
}
function removeKbDoc(docId) {
  selectedKbDocs.value = selectedKbDocs.value.filter((d) => d.id !== docId)
}

/** 澄清卡回答：与主输入同一解析（journey > guided > skillStore），不得绕过旅程。 */
function sendText(text) {
  if (!text || chat.streaming.value) return
  chat.doSend(text, sendModeOpts(skillStore.activeKeys))
}

/** 引导选项卡：带上原会话/步骤，避免把选项当成一道新题。
 * sgv2（DESIGN §8.2）：透传 cardIndex 供已用态——在真实发送（流式守卫通过）时置位
 * msg.usedChoices[cardIndex]（模型层契约 markChoiceUsed，与 DualView 同源），
 * 流式中点击被拒不置灰，不留「已选未发送」假状态；
 * 检验题作答（stepNo=null）与历史步重放卡同走本路径。 */
function onKnowledgeDismiss(card) {
  if (chat.streaming.value) return
  chat.doSend('回到题目，继续刚才的步骤。', {
    tutorAction: 'resume',
    tutorSessionId: card?.session_id || '',
    skillKeys: ['socratic'],
  })
}

function onSocraticChoice(payload) {
  const text = typeof payload === 'string' ? payload : payload?.text
  if (!text || chat.streaming.value) return
  if (payload && typeof payload === 'object' && Number.isInteger(payload.cardIndex)) {
    markChoiceUsed(chat.messages.value, payload.msgKey, payload.cardIndex)
  }
  chat.doSend(text, {
    // 卡片「跳过」是阶段推进动作，不是作答：独立 skip 动作避免在 solve 未就绪时
    // 被当成步作答（真实会话：点「我读完了，直接开始」→「这道题已经走完了」）。
    tutorAction: payload?.action === 'skip' ? 'skip' : 'attempt',
    tutorSessionId: payload?.sessionId || '',
    tutorStepNo: payload?.stepNo || null,
    skillKeys: ['socratic'],
    ...journeySendOpts(),
  })
}

function onSuggest(s) {
  const text = typeof s === 'string' ? s : s?.text
  const key = typeof s === 'object' ? s?.skill || '' : ''
  if (!text || chat.streaming.value) return
  // 学情推荐里的“复习到期错题”直接走 FSRS 复习链路，而不是把标题当提问发出去
  if (typeof s === 'object' && s?.action === 'review' && s?.item) {
    void startReview(s.item)
    return
  }
  const ask = (typeof s === 'object' && s?.ask) || text
  // 建议卡与主输入同一解析（journey > guided > 建议技能）：旅程/引导开启时，
  // 建议不能被当成普通技能消息绕开旅程（review-findings #15）。
  const activeKeys = key ? [SKILL_ID_BY_KEY[key]].filter(Boolean) : skillStore.activeKeys
  chat.doSend(ask, { displayText: text, ...sendModeOpts(activeKeys) })
}

/**
 * sgv3（CHAIN-DESIGN §6.2 上行）：免打字交互卡提交——与 onSocraticChoice 并列纪律，
 * 真实发送（流式守卫通过）时置位 msg.usedInteractions[cardIndex]（markInteractionUsed
 * 模型层单一事实源，与 DualView.onAskInteractionSubmit 同源）。
 * 发送契约：summary 文本化摘要作 message（历史回显 + LLM 判答兜底双用途），
 * tutor_action:"interact" + tutor_interaction{interaction_id, form, payload, spent_ms}。
 */
function onInteractionSubmit(payload) {
  if (!payload?.summary || chat.streaming.value) return
  markInteractionUsed(chat.messages.value, payload.msgKey, payload.cardIndex)
  chat.doSend(payload.summary, {
    tutorAction: 'interact',
    tutorSessionId: payload.sessionId || '',
    tutorStepNo: payload.stepNo || null,
    tutorInteraction: {
      interactionId: payload.interactionId || '',
      form: payload.form || '',
      payload: payload.payload || {},
      spentMs: payload.spentMs || 0,
      editCount: payload.editCount || 0, // sgv4 §3.5/R5：改选/编辑次数（脆弱掌握判据）
    },
    skillKeys: ['socratic'],
    ...journeySendOpts(),
  })
}

/**
 * sgv3（CHAIN-DESIGN §9.1/§9.3）门禁卡四入口：前端不做拦截判定只改入口语义
 * （避免双端规则漂移，门禁放后端单点闸）。upload=拍照识题、type=聚焦输入框、
 * pick=题库按薄弱点选题（练习中心）、quiz=先让 smart_quiz 出题（题干就位后门禁自然放行）。
 */
function onNeedProblem(action) {
  const kind = String(action || '')
  if (kind === 'upload' || kind === 'trigger_upload') {
    document.querySelector('button[title="拍照识题"]')?.click()
  } else if (kind === 'type' || kind === 'focus_input') {
    inputRef.value?.focus()
  } else if (kind === 'pick' || kind === 'open_kp_picker') {
    router.push('/practice')
  } else if (kind === 'quiz' || kind === 'route_quiz') {
    if (chat.streaming.value) return
    chat.doSend('给我出一道适合我当前水平的高中数学题（先出题），出完我再用引导式一步步解它。', {
      displayText: '🎲 让 AI 出一道，再带我一步步解',
      skillKeys: ['quiz_gen'],
    })
  }
}

/* ===== AI 管家：功能直达 action（路由映射到 v4 页面） ===== */
const PATH_MAP = {
  '/student/error-book': '/errors',
  '/student/mastery': '/report',
  '/student/graph': '/graph',
  '/student/practice-lab': '/practice',
  '/student/practice': '/practice',
  '/student/exam': '/exam',
  '/student/chat': '/dialog',
  '/student/classes': '/class',
  '/student/tasks': '/tasks',
  '/student/classroom': '/dual',
  '/student/resources': '/resources',
}
function mapPath(to) {
  const base = String(to || '').split('?')[0]
  return PATH_MAP[base] || to
}
const ACTION_ALLOWED_PREFIXES = ['/student/', '/admin/', '/dialog', '/overview', '/practice', '/errors', '/report', '/graph', '/exam', '/class', '/tasks', '/dual', '/resource']

async function handleAction(data) {
  const { kind, to, label, params } = data || {}
  if (kind !== 'open_page' || !to) return
  const target = mapPath(to)
  if (!ACTION_ALLOWED_PREFIXES.some((p) => String(target).startsWith(p))) {
    toast.error(`无法跳转到该页面（${to}）`)
    return
  }
  const ok = await confirm({
    title: '页面跳转',
    message: `是否前往「${label || to}」？`,
    confirmText: '前往',
  })
  if (ok) router.push(target + (params || '')).catch(() => toast.error('页面跳转失败'))
}

function onActionClick(action) {
  const { kind, to, params } = action || {}
  if (kind !== 'open_page' || !to) return
  const target = mapPath(to)
  if (!ACTION_ALLOWED_PREFIXES.some((p) => String(target).startsWith(p))) {
    toast.error(`无法跳转到该页面（${to}）`)
    return
  }
  router.push(target + (params || '')).catch(() => toast.error('页面跳转失败'))
}

/* ===== 消息操作 ===== */
function onFeedback(msg, val, reason) {
  chat.submitFeedback(msg, val, reason)
}
function onEditMessage(msg, newText) {
  chat.editUserMessage(msg, newText)
}
function onVersionSwitch(msg, targetId) {
  chat.activateVersion(msg, targetId)
}

/* ===== 引导式解题 ===== */
// sgv2（DESIGN §6.1/§3.5）：detour_skip / resume（补课卡两按钮）与
// stuck（「我没思路」显式求助强信号——sgv4 F13：改走 tutor_action:"help" 结构化信号，
// 不再以文本 attempt 模式发送）；
// sgv4（DESIGN §3.4b/§5.3/F8）：确认/引导按钮卡族动作映射——exit_confirm/keep_trying
// （出口确认，确认词「好」命中既有 EXIT_CONFIRM_RE 正则路径，正则兼容保留）、
// demo_confirm/demo_retry（示范确认卡 Z4，限次拒绝由后端 demo_deferrals 计数）、
// nudge_resume（对话回合收尾 Z2/Z3/Z5：本地聚焦未答交互卡，不发请求）、
// nudge_hint（既有 hint 通道）、new_problem（换道题，judge 判定）、
// concept_continue（L2 概念卡唯一出口 → 检验/练习交互）。
// 选项卡在消息内渲染、点选即作为 attempt 发送（V2 单发纪律：每步最多一次，见 MessageBubble）
function onTutorAction(action) {
  // v4 异步等待/插问恢复/上下段桥接：对象动作带 session/ticket，显式动作值走后端白名单
  if (action && typeof action === 'object' && action.action === 'wait_continue') {
    chat.doSend('继续', {
      tutorAction: 'wait_continue',
      tutorSessionId: action.sessionId || '',
      skillKeys: ['socratic'],
    })
    return
  }
  if (action && typeof action === 'object' && action.action === 'retry_belief') {
    chat.doSend('重试求解', {
      tutorAction: 'retry_belief',
      tutorSessionId: action.sessionId || '',
      skillKeys: ['socratic'],
    })
    return
  }
  if (action && typeof action === 'object' && action.action === 'resume_goal') {
    chat.doSend('回到这道题', {
      tutorAction: 'resume_goal',
      tutorSessionId: action.sessionId || '',
      tutorInteraction: {
        interactionId: action.ticket || '',
        form: 'resume',
        payload: { ticket: action.ticket || '' },
      },
      skillKeys: ['socratic'],
    })
    return
  }
  if (action && typeof action === 'object' && action.action === 'enter_next_segment') {
    chat.doSend('继续下一问', {
      tutorAction: 'enter_next_segment',
      tutorSessionId: action.sessionId || '',
      tutorInteraction: {
        interactionId: action.ticket || '',
        form: 'bridge',
        payload: { ticket: action.ticket || '' },
      },
      skillKeys: ['socratic'],
    })
    return
  }
  if (action && typeof action === 'object'
      && (action.action === 'share_thought' || action.action === 'ask_question')) {
    focusComposer()
    return
  }
  // 知识回溯入口（错因卡按钮）：带原会话与步号，后端按 RAG+图谱生成回溯计划
  if (action && typeof action === 'object' && action.action === 'backtrack') {
    chat.doSend('开始回顾', {
      tutorAction: 'backtrack',
      tutorSessionId: action.sessionId || '',
      tutorStepNo: action.stepNo || null,
      skillKeys: ['socratic'],
    })
    return
  }
  if (action === 'hint' || action === 'nudge_hint') chat.doSend('来点提示', { tutorAction: 'hint' })
  else if (action === 'answer') chat.doSend('直接看答案', { tutorAction: 'answer' })
  else if (action === 'detour_skip') chat.doSend('跳过补课，看这步怎么做', { tutorAction: 'detour_skip' })
  else if (action === 'resume') chat.doSend('回到原题', { tutorAction: 'resume' })
  else if (action === 'stuck') chat.doSend('我没思路', { tutorAction: 'help', skillKeys: ['socratic'] })
  // sgv4 出口确认（EXIT_CONFIRM_RE 兼容）：确认词「好」原文发送，正则文本路径消费
  else if (action === 'exit_confirm') chat.doSend('好', { tutorAction: 'attempt', skillKeys: ['socratic'] })
  else if (action === 'keep_trying') chat.doSend('我再试试', { tutorAction: 'attempt', skillKeys: ['socratic'] })
  // sgv4 示范确认卡（Z4）：新 tutor_action 值（agent_router 白名单同步为后端 B6 契约）
  else if (action === 'demo_confirm') chat.doSend('好，做给我看', { tutorAction: 'demo_confirm', skillKeys: ['socratic'] })
  else if (action === 'demo_retry') chat.doSend('我再试试', { tutorAction: 'demo_retry', skillKeys: ['socratic'] })
  // sgv4 对话回合收尾卡（Z3）：换道题走 judge 的 new_problem 判定
  else if (action === 'new_problem') chat.doSend('我想换一道题', { tutorAction: 'attempt', skillKeys: ['socratic'] })
  // sgv4 L2 概念卡 continue（T12→T13）：新 tutor_action 值（讲完必检验，无旁路）
  else if (action === 'concept_continue') chat.doSend('我看懂了，继续', { tutorAction: 'concept_continue', skillKeys: ['socratic'] })
  // sgv4 nudge_resume（Z2/Z5）：本地聚焦最近一张未答交互卡（不发请求、不占轮次）
  else if (action === 'nudge_resume') focusPendingInteraction()
}

function focusComposer() {
  const ta = document.querySelector('.ci-ta')
  if (ta && typeof ta.focus === 'function') ta.focus()
}

/** sgv4 nudge_resume：滚动到最近一张未作答的 socratic_interaction 卡并短暂高亮 */
function focusPendingInteraction() {
  const cards = document.querySelectorAll('.soc-ix:not(.used)')
  const target = cards[cards.length - 1]
  if (!target) return
  target.scrollIntoView({ behavior: 'smooth', block: 'center' })
  target.classList.add('si-focus-flash')
  setTimeout(() => target.classList.remove('si-focus-flash'), 1600)
}
function onAnswerConfirm(msg) {
  msg.confirmDismissed = true
  chat.doSend('确认查看完整解答', { tutorAction: 'answer_confirm' })
}
function onThinkMore(msg) {
  msg.confirmDismissed = true
  chat.doSend('我再想想', {})
}

/* ===== 出题卡 → 作答：接入沉浸式答题覆盖层 ===== */
function onQuizEnter(card) {
  const qid = card.quiz_id || card.quizId || `local_${uuid()}`
  try {
    sessionStorage.setItem(`quiz_${qid}`, JSON.stringify(card))
  } catch { /* 存储失败不阻断 */ }
  openImmersive()
}

/* ===== 对话内变式作答（判分上报 + 复习排期推进，原逻辑不变） ===== */
async function onQuizAnswered(card, item, idx, outcome) {
  if (!item || !item.question_text) return
  const opts = Array.isArray(item.options) ? item.options : []
  try {
    await studentApi.reportLearningEvent({
      kind: 'quiz_judge',
      question_text: String(item.question_text).slice(0, 2000),
      options: opts.map((o) => String(o)).slice(0, 8),
      answer: item.answer || '',
      chosen: outcome?.chosen || '',
      correct: !!outcome?.correct,
      kp_code: item.kp_code || '',
      kp_name: item.kp_name || '',
      source: 'chat_quiz',
      conversation_id: chat.activeConvId.value || undefined,
    })
  } catch (e) {
    console.warn('[learning-event] 判分上报失败', e)
    if (!outcome?.correct) toast.error('错题自动收录失败，可稍后在错题本手动收录')
  }
  if (reviewCtx.value) {
    const rid = reviewCtx.value.record_id
    reviewCtx.value = null
    try {
      const res = await studentApi.reviewErrorRecord(rid, { result: outcome?.correct ? 'remembered' : 'forgotten' })
      if (outcome?.correct) {
        toast.success(res?.graduated ? '这道错题已完成全部复习，毕业啦 🎓' : '复习完成，已安排下次复习')
      } else {
        toast.info('没关系，已重置这道题的复习计划，明天再试一次')
      }
    } catch { /* 排期推进失败不打断作答 */ }
  }
}

/* ===== 复习对话化（由首页学情脉搏 / 到期队列触发） ===== */
const reviewCtx = ref(null)
const reviewStarting = ref(false)

async function startReview(item) {
  if (!item || chat.streaming.value || reviewStarting.value) return
  reviewStarting.value = true
  reviewCtx.value = { record_id: item.record_id }
  const zh = item.kp_name || KP_ZH[String(item.kp_code || '')] || ''
  const kp = zh ? `「${zh}」` : ''
  chat.doSend(
    `我在复习一道${kp}错题，请基于它出一道变式题（换掉数字或条件，不要出原题）让我重新作答巩固：\n${item.question_text}` +
      (item.file_id ? '\n（原题图片已随消息附上，请先看图再审题）' : ''),
    { displayText: '🔄 错题复习 · 换个条件再试试', skillKeys: ['quiz_gen'], attachments: item.file_id ? [{ file_id: item.file_id, kind: 'image' }] : [], question: { text: item.question_text || '' } },
  )
  reviewStarting.value = false
}

/** 学情脉搏里的“按薄弱点开练/提问”，直接进入对话主链路。 */
function onPulseAsk(payload) {
  const text = String(payload?.text || '').trim()
  if (!text || chat.streaming.value) return
  const key = payload?.skill ? SKILL_ID_BY_KEY[payload.skill] : ''
  chat.doSend(text, { displayText: text, skillKeys: key ? [key] : [] })
}

function onQuizExplain(card, item, idx, outcome) {
  if (chat.streaming.value) return
  const q = String(item?.question_text || '').slice(0, 500)
  const kp = item?.kp_name || KP_ZH[String(item?.kp_code || '')] || ''
  const chosenInfo =
    outcome && !outcome.correct && outcome.chosen
      ? `我刚刚选了 ${outcome.chosen}（错误）`
      : outcome && !outcome.correct
        ? '我刚刚答错了'
        : '我刚刚答过'
  const text = `请讲解这道题并帮我举一反三：${kp ? `（${kp}相关题，` : ''}${chosenInfo}，请先用引导式方式和我互动，我会通过选项方式推进）`
  chat.doSend(text, { displayText: '💬 讲解这道错题 · 举一反三', skillKeys: ['socratic'], question: { text: q || '', options: item?.options || [] }, questionText: q || '' })
}

function onQuizMore(card) {
  if (chat.streaming.value) return
  const it = card?.items?.[0]
  const q = String(it?.question_text || '').slice(0, 400)
  chat.doSend(
    q ? `请基于这道题再来一组难度递进的变式巩固：\n${q}` : '再来一组变式巩固',
    { displayText: '🔄 再来一组变式', skillKeys: ['quiz_gen'], attachments: it?.file_id ? [{ file_id: it.file_id, kind: 'image' }] : [], question: { text: q || '', options: it?.options || [] } },
  )
}

function onChainAction(type, card) {
  if (type === 'variant') {
    onQuizMore(card)
  } else {
    onCompleteAction({ type })
  }
}

function onCompleteAction({ type } = {}) {
  if (type === 'variant') {
    if (chat.streaming.value) return
    chat.doSend('请基于刚才引导完成的这道题，再来一组难度递进的变式（举一反三）', {
      displayText: '🔄 举一反三 · 再来一组变式',
      skillKeys: ['quiz_gen'],
    })
  } else if (type === 'errorBook') {
    router.push('/errors')
  } else if (type === 'mastery') {
    router.push('/report')
  } else if (type === 'quiz_ai') {
    // sgv3（CHAIN-DESIGN §2.1/§10-W7）transfer opt-in 出口：完成卡第五出口「出一道考考 AI」。
    // 发文本进 socratic_solver，后端临时复活会话进 transfer 交互（与历史回点复活同款机制）；
    // 四出口现状全部 KEEP（举一反三/错题本/学情/结束），transfer 是纯增量
    if (chat.streaming.value) return
    chat.doSend('这道题我学会了——现在换我出一道考考你：请引导我改一个条件把它变成新题，然后你来解，我来当老师批改你。', {
      displayText: '🎭 出一道考考 AI',
      skillKeys: ['socratic'],
    })
  } else if (type === 'finish') {
    toast.success('今天辛苦了，明天继续加油 💪')
  }
}

/* ===== 附件 ===== */
function onPickFiles({ files, isPhoto }) {
  upload.addFiles(files, { purpose: isPhoto ? 'question_photo' : 'chat_attachment' })
}

/* ===== 生命周期 ===== */
onMounted(async () => {
  await conv.load()
  // 首页学情脉搏：与对话历史并行加载，失败只隐藏对应区块
  void snapshot.load()
  // 阶段 6A：加载能力开关（v2 未切流期间 web_search_opt_in_enabled=false，按钮隐藏）
  chat.loadFeatures()
  const initId = String(route.params.id || '')
  if (initId) {
    await chat.openConversation(initId)
    conv.select(initId)
    scrollBottom(true)
    await restoreJourneyCard()
  }

  const safeDecode = (s) => {
    try {
      return decodeURIComponent(s)
    } catch {
      return s
    }
  }
  const kp = String(route.query.kp || '')
  const explain = String(route.query.explain || '')
  if (explain && !chat.messages.value.length && !chat.streaming.value) {
    const errorType = String(route.query.error_type || '')
    const myAnswer = String(route.query.answer || '')
    const ERROR_TYPE_ZH = {
      concept: '概念不清',
      formula: '公式记错',
      calculation: '计算失误',
      logic: '思路逻辑问题',
      reading: '审题读题偏差',
    }
    const parts = [`请讲解这道错题并帮我举一反三：\n${safeDecode(explain).slice(0, 600)}`]
    if (myAnswer) parts.push(`我当时的作答：${safeDecode(myAnswer).slice(0, 300)}`)
    if (ERROR_TYPE_ZH[errorType]) parts.push(`错因标记：${ERROR_TYPE_ZH[errorType]}`)
    if (kp) parts.push(`（对应知识点「${kp}」）`)
    parts.push('请先用苏格拉底方式引导我理解错在哪，再出 2-3 道变式确认我真正掌握')
    chat.doSend(parts.join('\n'), {
      displayText: '💬 已为你打开错题讲解，逐一举一反三',
      skillKeys: ['socratic'],
    })
  } else if (kp && !chat.messages.value.length && !chat.streaming.value) {
    // sgv3（CHAIN-DESIGN §9.3）kp 深链两步化：先出题（smart_quiz），题干就位后门禁自然
    // 放行引导（题卡带「带我一步步解」入口回流 socratic）——不再把出题意图发给解题技能
    chat.doSend(`请围绕知识点「${kp}」出一道适合我当前水平的典型题（先出题，附解析）。`, {
      displayText: `🎲 围绕「${kp}」先出一道题`,
      skillKeys: ['quiz_gen'],
    })
  }

  // 知识库详情抽屉 → 对话：带上资料标题/题库题目，直接走 AI 提问链路
  const ask = String(route.query.ask || '')
  if (ask && !chat.messages.value.length && !chat.streaming.value) {
    const skill = String(route.query.skill || '')
    const display = String(route.query.display || '📚 基于我的资料提问')
    chat.doSend(safeDecode(ask), {
      displayText: safeDecode(display),
      skillKeys: skill ? [SKILL_ID_BY_KEY[skill]].filter(Boolean) : [],
    })
  }

  const review = String(route.query.review || '')
  if (review && !chat.messages.value.length && !chat.streaming.value) {
    try {
      const data = await studentApi.reviewPlan()
      if (data?.due_items?.length) await startReview(data.due_items[0])
      else toast.info('今天没有到期的错题，保持得不错')
    } catch {
      toast.error('复习计划加载失败，可稍后再试')
    }
  }
})

onBeforeUnmount(() => {
  chat.dispose()
  upload.stopAll()
})

watch(
  () => route.params.id,
  async (id) => {
    const nid = id || ''
    if (nid !== chat.activeConvId.value) {
      // 切换会话时清空知识库引用选择（引用属于当前会话上下文）
      selectedKbDocs.value = []
      if (chat.streaming.value) await chat.stopStreaming()
      if (nid) {
        await chat.openConversation(nid)
        conv.select(nid)
        scrollBottom(true)
        await restoreJourneyCard()
      } else {
        chat.activeConvId.value = ''
        chat.messages.value = []
        conv.select('')
        recoveryJourney.value = null
      }
    }
  }
)
</script>

<style scoped>
/* 顶栏真实高度 = var(--topbar-h)（tokens.css:27 = 60px）；
   旧 52px 会多出 8px 页面纵向滚动，把 composer 底部推出视口。 */
.dialog-page { height: calc(100vh - var(--topbar-h)); height: calc(100dvh - var(--topbar-h)); }
/* sgv2：顶部步徽标 + 知识点 chip（.step 基础样式在 v4.css 全局） */
.dialog-badges { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.dialog-badges .kp-chip {
  background: #f5f3ff; color: #6d28d9; max-width: 180px;
  overflow: hidden; text-overflow: ellipsis; font-weight: 600;
}
.dialog-page { padding: 0; }
.dialog-page .dialog-main {
  height: 100%; max-width: none; margin: 0; background: transparent;
  border: none; box-shadow: none; border-radius: 0;
  /* T04c：对话阅读列宽（局部变量，只作用于对话页；不改全局 shell 宽度） */
  --dialog-column: 860px;
}
/* 对话态：标题栏 / 消息列 / 快捷指令 / 输入条同列居中（1440 与 1906 均为 860）。
   首页空态不套 860，.home-welcome 仍按自身 1180 双列布局。 */
.dialog-main > .dialog-header,
.dialog-main > .sugg,
.dialog-main > .journey-recovery,
.dialog-main > .chat-input {
  width: 100%; max-width: var(--dialog-column);
  margin-left: auto; margin-right: auto;
}
.dialog-main > .journey-recovery { padding: 0 16px; }
.dialog-main > .dialog-messages--reading {
  width: 100%; max-width: var(--dialog-column);
  margin-left: auto; margin-right: auto;
}
.dialog-messages { padding: 20px 36px 8px; }
.dialog-messages { padding: 18px 28px; }
.list-loading { display: flex; align-items: center; gap: 8px; color: var(--ink3); padding: 40px 0; justify-content: center; font-size: 13px; }
.history-more { display: flex; justify-content: center; margin-bottom: 8px; }
.welcome { padding-top: 60px; }
.welcome-sub { font-size: 12px; color: var(--ink3); margin-top: 8px; }

/* 首页：左侧对话入口 + 右侧学情脉搏（不抢对话主职责，只回答“下一步做什么”） */
.home-welcome { max-width: 1180px; margin: 0 auto; padding: 26px 6px 18px; text-align: left; }
.home-grid { display: grid; grid-template-columns: minmax(0, 1fr) 348px; gap: 28px; align-items: start; }
.home-hero { min-width: 0; padding: 10px 4px 0; }

.drop-mask {
  position: absolute; inset: 0; z-index: 30; pointer-events: none;
  background: rgba(245, 158, 11, 0.08); backdrop-filter: blur(1px);
  display: flex; align-items: center; justify-content: center;
  border: 2px dashed var(--warn-border); border-radius: 16px; margin: 8px;
}
.drop-inner { display: flex; flex-direction: column; align-items: center; gap: 8px; color: var(--brand-deep); font-size: 14px; font-weight: 500; }
.drop-sub { font-size: 12px; color: var(--ink3); font-weight: 400; }
.sugg { padding: 0 20px 8px; }

/* AI 思考中（v4 动效） */
.v4-thinking { display: flex; gap: 6px; align-items: center; padding: 8px 12px; background: var(--bg2); border-radius: 99px; font-size: 11.5px; color: var(--ink2); font-weight: 600; align-self: flex-start; }
.v4-thinking .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--brand); animation: pulse 1.4s infinite; }
.v4-thinking .dot:nth-child(2) { animation-delay: .2s; }
.v4-thinking .dot:nth-child(3) { animation-delay: .4s; }
/* ===== S1 首页 hero（V2 文档设计） ===== */
.hero-greet { font-size: 15px; color: var(--ink2); margin-bottom: 10px; }
.hero-title { font-size: 34px; font-weight: 800; letter-spacing: .5px; margin: 0 0 12px; }
.hero-sub { max-width: 560px; font-size: 15px; color: var(--ink3); margin-bottom: 24px; line-height: 1.7; }
.hero-entries { display: flex; gap: 12px; flex-wrap: wrap; justify-content: flex-start; margin-bottom: 26px; }
.he-card {
  display: flex; flex-direction: column; align-items: center; gap: 8px;
  width: 150px; padding: 18px 12px 14px; border-radius: var(--radius-xl, 22px);
  background: var(--card); border: 1px solid var(--line); cursor: pointer;
  transition: all .2s ease; font-size: 13.5px; font-weight: 600; color: var(--ink);
}
.he-card span { color: var(--ink2); font-weight: 500; font-size: 13.5px; }
.he-card:hover { transform: translateY(-3px); box-shadow: var(--shadow-glow-brand); border-color: var(--primary-border); }
.he-card.c-indigo { background: linear-gradient(180deg, #eef2ff 0%, #ffffff 100%); }
.he-card.c-cyan { background: linear-gradient(180deg, #ecfeff 0%, #ffffff 100%); }
.he-card.c-violet { background: linear-gradient(180deg, #f5f3ff 0%, #ffffff 100%); }
.he-card.c-amber { background: linear-gradient(180deg, #fffbeb 0%, #ffffff 100%); }
.hero-recent { width: 100%; max-width: 460px; text-align: left; }
.hr-title { font-size: 12.5px; color: var(--ink3); font-weight: 600; margin: 0 0 8px 4px; }
.hr-item {
  display: flex; align-items: center; gap: 10px; padding: 11px 14px; margin-bottom: 8px;
  background: var(--card); border: 1px solid var(--line); border-radius: 14px; cursor: pointer;
  transition: all .18s ease; font-size: 13.5px;
}
.hr-item:hover { border-color: var(--primary-border); box-shadow: var(--shadow-sm); }
.hr-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--gradient-brand); flex: 0 0 auto; }
.hr-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink); }
.hr-go { color: var(--primary); font-size: 12.5px; font-weight: 600; flex: 0 0 auto; }

/* sgv4 nudge_resume：聚焦未答交互卡的短暂高亮（子组件内部元素需 :deep 穿透） */
.dialog-messages :deep(.si-focus-flash) {
  animation: sgv4-focus-flash 1.6s ease;
}
@keyframes sgv4-focus-flash {
  0%, 100% { box-shadow: none; }
  25%, 65% { box-shadow: 0 0 0 4px rgba(139, 92, 246, 0.4); }
}

@media (max-width: 1100px) {
  .home-welcome { max-width: 760px; }
  .home-grid { grid-template-columns: minmax(0, 1fr); gap: 18px; }
  .home-hero { padding-top: 0; }
}
@media (max-width: 720px) {
  .home-welcome { padding: 16px 4px 12px; }
  .hero-title { font-size: 27px; }
  .hero-sub { font-size: 14px; margin-bottom: 18px; }
  .hero-entries { gap: 9px; margin-bottom: 18px; }
  .he-card { width: calc(50% - 5px); padding: 14px 8px 12px; }
  .he-card span { font-size: 12.5px; }
  /* 390：阅读列自然 100%，压缩消息区左右留白，保证卡片正文可读 */
  .dialog-messages { padding: 14px 12px 8px; }
  .dialog-main > .sugg { padding-left: 12px; padding-right: 12px; }
  .dialog-main > .chat-input { padding-left: 12px; padding-right: 12px; }
  .dialog-header { padding: 12px 14px; }
}
</style>
