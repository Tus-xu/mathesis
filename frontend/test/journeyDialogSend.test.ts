/**
 * 复核 #15/#16/#22 与复核-2 #7：DialogView 的旅程发送优先级、关闭旅程后的引导恢复、
 * 旅程卡恢复。
 *
 * 设计：docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md §5.4
 * - 建议卡/澄清回答必须与主输入同一解析：journey > guided > skillStore，
 *   并携带 journey_mode/journey_id，不能绕过旅程；
 * - 关闭旅程时若会话已有 socratic 引导，guided 必须恢复为开；
 * - 对话加载/重新生成/停止后 GET /journeys/by-conversation/{cid}：
 *   恢复卡按 journey_id 比对（其它 journey 的旧卡不得压制最新旅程），
 *   消息窗口没有该 journey 的卡且状态为 active/paused/completed 时渲染
 *   （completed 仅报告入口）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, nextTick, ref } from 'vue'

const { byConversationMock } = vi.hoisted(() => ({ byConversationMock: vi.fn() }))
const chatHolder = vi.hoisted(() => ({ state: null as any }))
const routeHolder = vi.hoisted(() => ({
  path: { params: { id: 'c1' }, query: {} as Record<string, string> },
}))

vi.mock('vue-router', () => ({
  useRoute: () => routeHolder.path,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

vi.mock('@/api', () => ({
  studentApi: {
    reportLearningEvent: vi.fn(),
    reviewPlan: vi.fn(),
    reviewErrorRecord: vi.fn(),
    growthOverview: vi.fn(),
    masterySummary: vi.fn(),
    dueQueue: vi.fn(),
    weakPoints: vi.fn(),
  },
  filesApi: {
    uploadInit: vi.fn(),
    complete: vi.fn(),
    parse: vi.fn(),
    detail: vi.fn(),
    assetUrl: vi.fn(),
    contentUrl: vi.fn(),
  },
  agentApi: {
    features: vi.fn(),
    conversations: vi.fn(),
    createConversation: vi.fn(),
    conversationMessages: vi.fn(),
    deleteConversation: vi.fn(),
    patchConversation: vi.fn(),
    feedback: vi.fn(),
    stopChat: vi.fn(),
    activateMessage: vi.fn(),
  },
}))

vi.mock('@/api/journey', () => ({
  journeyApi: {
    byConversation: byConversationMock,
    get: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    exit: vi.fn(),
    enter: vi.fn(),
    variant: vi.fn(),
    attempt: vi.fn(),
    report: vi.fn(),
    prepareClassroom: vi.fn(),
    completeClassroom: vi.fn(),
    retryClassroom: vi.fn(),
  },
}))

vi.mock('@/composables/useChat', async (importOriginal) => {
  const actual = await importOriginal<any>()
  const { ref: vueRef } = await import('vue')
  const state = {
    messages: vueRef([] as any[]),
    activeConvId: vueRef(''),
    streaming: vueRef(false),
    msgLoading: vueRef(false),
    historyHasMore: vueRef(false),
    historyLoading: vueRef(false),
    thinkingOn: vueRef(false),
    webSearchOn: vueRef(false),
    webSearchOptInEnabled: vueRef(false),
    doSend: vi.fn(),
    stopStreaming: vi.fn(async () => {}),
    regenerate: vi.fn(async () => {}),
    loadFeatures: vi.fn(),
    openConversation: vi.fn(async (id: string) => {
      state.activeConvId.value = id
    }),
    dispose: vi.fn(),
  }
  chatHolder.state = state
  return { ...actual, useChat: () => state }
})

vi.mock('@/composables/useLearningSnapshot', async () => {
  const { ref: vueRef } = await import('vue')
  return {
    useLearningSnapshot: () => ({
      loading: vueRef(false),
      mastery: vueRef(null),
      masteredCount: vueRef(0),
      totalKpCount: vueRef(0),
      streakDays: vueRef(0),
      weekAnswered: vueRef(0),
      weekAccuracy: vueRef(null),
      delta7d: vueRef(null),
      dueCount: vueRef(0),
      weakest: vueRef([]),
      topWeak: vueRef([]),
      topDue: vueRef([]),
      hasData: vueRef(false),
      suggestions: vueRef([]),
      load: vi.fn(),
    }),
  }
})

vi.mock('@/stores/toast', () => ({
  useToastStore: () => ({ error: vi.fn(), info: vi.fn(), success: vi.fn() }),
}))

vi.mock('@/stores/skill', () => ({
  useSkillStore: () => ({ activeKeys: [] }),
}))

vi.mock('@/stores/conv', () => ({
  useConvStore: () => ({
    items: [],
    activeId: '',
    load: vi.fn(async () => {}),
    select: vi.fn(),
    updateTitle: vi.fn(),
  }),
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ nickname: '测试同学' }),
}))

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

const ChatInputStub = defineComponent({
  name: 'ChatInput',
  props: {
    streaming: Boolean,
    tasks: { type: Array, default: () => [] },
    rateLimitedUntil: Number,
    kbDocs: { type: Array, default: () => [] },
    thinking: Boolean,
    webSearch: Boolean,
    webSearchEnabled: Boolean,
    guided: Boolean,
    journey: Boolean,
    stopping: Boolean,
  },
  emits: [
    'send', 'stop', 'pickFiles', 'removeAttachment', 'retryAttachment',
    'update:thinking', 'update:webSearch', 'update:guided', 'update:journey',
    'toggleKbDoc', 'removeKbDoc',
  ],
  template: '<div class="chat-input-stub" />',
})

const MessageBubbleStub = defineComponent({
  name: 'MessageBubble',
  props: { msg: Object, conversationId: String },
  emits: [
    'clarify', 'socraticChoice', 'regenerate', 'feedback', 'quizEnter', 'quizExplain',
    'quizWrong', 'quizAnswered', 'quizMore', 'quizChainAction', 'tutorAction',
    'answerConfirm', 'thinkMore', 'edit', 'versionSwitch', 'action', 'completeAction',
    'interactionSubmit', 'needProblem', 'knowledgeDismiss', 'journeyAction',
  ],
  template: '<div class="message-bubble-stub" />',
})

const SuggestionsGridStub = defineComponent({
  name: 'SuggestionsGrid',
  props: { collapsed: Boolean, personalized: { type: Array, default: () => [] } },
  emits: ['pick'],
  template: '<div class="suggestions-stub" />',
})

const JourneyStatusCardStub = defineComponent({
  name: 'JourneyStatusCard',
  props: { card: Object, conversationId: String },
  emits: [
    'prepare', 'enter', 'complete', 'variant', 'submit', 'report',
    'pause', 'resume', 'exit', 'retryClassroom',
  ],
  template: '<div class="journey-card-stub" />',
})

const stubs = {
  ChatInput: ChatInputStub,
  MessageBubble: MessageBubbleStub,
  SuggestionsGrid: SuggestionsGridStub,
  JourneyStatusCard: JourneyStatusCardStub,
  HomeLearningPanel: true,
  UiIcon: true,
}

import DialogView from '@/pages/student/DialogView.vue'

function mountDialog() {
  return mount(DialogView, { global: { stubs } })
}

function lastSend() {
  const calls = chatHolder.state.doSend.mock.calls
  expect(calls.length).toBeGreaterThan(0)
  return calls[calls.length - 1]
}

function journeyCardMessage(journeyId = 'j1') {
  return {
    key: `m-${journeyId}`,
    role: 'assistant',
    text: '',
    cards: [{ card_type: 'journey_status', journey_id: journeyId }],
  }
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  routeHolder.path = { params: { id: 'c1' }, query: {} }
  chatHolder.state.messages.value = []
  chatHolder.state.streaming.value = false
  chatHolder.state.doSend.mockClear()
  byConversationMock.mockReset()
  byConversationMock.mockRejectedValue(Object.assign(new Error('not found'), { status: 404 }))
})

describe('DialogView 发送优先级（review-findings #15）', () => {
  it('建议卡走 journey 并携带 journey_mode/journey_id', async () => {
    localStorage.setItem('ma_learning_journey', '1')
    chatHolder.state.messages.value = [journeyCardMessage('j1')]
    const w = mountDialog()
    await flushPromises()
    w.findComponent(SuggestionsGridStub)!.vm.$emit('pick', { text: '再来一道', skill: 'quiz_gen' })
    const [text, opts] = lastSend()
    expect(text).toBe('再来一道')
    expect(opts.skillKeys).toEqual(['socratic'])
    expect(opts.journeyMode).toBe(true)
    expect(opts.journeyId).toBe('j1')
    w.unmount()
  })

  it('澄清卡回答与主输入同一解析（journey 优先）', async () => {
    localStorage.setItem('ma_learning_journey', '1')
    chatHolder.state.messages.value = [journeyCardMessage('j1')]
    const w = mountDialog()
    await flushPromises()
    w.findComponent(MessageBubbleStub)!.vm.$emit('clarify', '选 B')
    const [text, opts] = lastSend()
    expect(text).toBe('选 B')
    expect(opts.skillKeys).toEqual(['socratic'])
    expect(opts.journeyMode).toBe(true)
    expect(opts.journeyId).toBe('j1')
    w.unmount()
  })

  it('仅 guided 开启时走 socratic，但不携带 journey_mode', async () => {
    const w = mountDialog()
    await flushPromises()
    w.findComponent(ChatInputStub)!.vm.$emit('update:guided', true)
    await nextTick()
    w.findComponent(SuggestionsGridStub)!.vm.$emit('pick', { text: '提示一下' })
    const [, opts] = lastSend()
    expect(opts.skillKeys).toEqual(['socratic'])
    expect('journeyMode' in opts).toBe(false)
    w.unmount()
  })

  it('都关闭时建议技能照旧生效', async () => {
    const w = mountDialog()
    await flushPromises()
    w.findComponent(SuggestionsGridStub)!.vm.$emit('pick', { text: '出题', skill: 'quiz_gen' })
    const [, opts] = lastSend()
    expect(opts.skillKeys).toEqual(['smart_quiz'])
    expect('journeyMode' in opts).toBe(false)
    w.unmount()
  })
})

describe('DialogView 关闭旅程后的 guided 恢复（review-findings #16）', () => {
  it('当前会话已有 socratic 引导：关闭旅程后 guided 自动恢复为开', async () => {
    localStorage.setItem('ma_learning_journey', '1')
    const w = mountDialog()
    chatHolder.state.messages.value = [
      { key: 's1', role: 'assistant', skill: 'socratic_solver', text: '第一步', cards: [] },
    ]
    await nextTick()
    const input = () => w.findComponent(ChatInputStub)
    expect(input().props('journey')).toBe(true)
    expect(input().props('guided')).toBe(false)

    input().vm.$emit('update:journey', false)
    await nextTick()
    expect(input().props('journey')).toBe(false)
    expect(input().props('guided')).toBe(true)
    w.unmount()
  })

  it('当前会话没有 socratic 引导：关闭旅程不强行改动 guided', async () => {
    localStorage.setItem('ma_learning_journey', '1')
    const w = mountDialog()
    await flushPromises()
    const input = () => w.findComponent(ChatInputStub)
    input().vm.$emit('update:journey', false)
    await nextTick()
    expect(input().props('guided')).toBe(false)
    w.unmount()
  })
})

describe('DialogView 旅程卡恢复（review-findings #22 / review-findings-2 #7）', () => {
  it('对话加载后按会话恢复 active 旅程，停止/重新生成后再核对', async () => {
    chatHolder.state.messages.value = [{ key: 'a1', role: 'assistant', text: '答疑', cards: [] }]
    byConversationMock.mockResolvedValue({
      journey_id: 'j9', status: 'active', milestone: 'guided_completed', title: '一道题',
    })
    const w = mountDialog()
    await flushPromises()

    expect(byConversationMock).toHaveBeenCalledWith('c1')
    let card = w.findComponent(JourneyStatusCardStub)
    expect(card.exists()).toBe(true)
    expect(card.props('card')!.journey_id).toBe('j9')
    expect(card.props('conversationId')).toBe('c1')

    // 停止生成后重新核对
    w.findComponent(ChatInputStub)!.vm.$emit('stop')
    await flushPromises()
    expect(byConversationMock.mock.calls.length).toBeGreaterThanOrEqual(2)

    // 重新生成后重新核对
    w.findComponent(MessageBubbleStub)!.vm.$emit('regenerate', chatHolder.state.messages.value[0])
    await flushPromises()
    expect(byConversationMock.mock.calls.length).toBeGreaterThanOrEqual(3)

    // 消息流已出现该 journey 的卡：恢复卡必须退场（同一 journey 不双卡）
    chatHolder.state.messages.value = [journeyCardMessage('j9')]
    await nextTick()
    w.findComponent(ChatInputStub)!.vm.$emit('stop')
    await flushPromises()
    expect(w.findComponent(JourneyStatusCardStub).exists()).toBe(false)
    w.unmount()
  })

  it('paused 旅程刷新后仍渲染恢复卡（继续旅程入口）', async () => {
    byConversationMock.mockResolvedValue({
      journey_id: 'j9', status: 'paused', milestone: 'guided_completed', can_resume: true,
    })
    const w = mountDialog()
    await flushPromises()
    expect(byConversationMock).toHaveBeenCalledWith('c1')
    const card = w.findComponent(JourneyStatusCardStub)
    expect(card.exists()).toBe(true)
    expect(card.props('card')!.journey_id).toBe('j9')
    expect(card.props('card')!.status).toBe('paused')
    w.unmount()
  })

  it('completed 旅程刷新后仍渲染恢复卡（仅报告入口）', async () => {
    byConversationMock.mockResolvedValue({
      journey_id: 'j9', status: 'completed', milestone: 'completed', can_report: true,
    })
    const w = mountDialog()
    await flushPromises()
    const card = w.findComponent(JourneyStatusCardStub)
    expect(card.exists()).toBe(true)
    expect(card.props('card')!.journey_id).toBe('j9')
    expect(card.props('card')!.status).toBe('completed')
    w.unmount()
  })

  it('exited 等终态旅程不渲染恢复卡', async () => {
    byConversationMock.mockResolvedValue({
      journey_id: 'j9', status: 'exited', milestone: 'guided_completed',
    })
    const w = mountDialog()
    await flushPromises()
    expect(byConversationMock).toHaveBeenCalledWith('c1')
    expect(w.findComponent(JourneyStatusCardStub).exists()).toBe(false)
    w.unmount()
  })

  it('消息窗口已有该 journey 的卡时不再渲染恢复卡（按 journey_id 比对）', async () => {
    chatHolder.state.messages.value = [journeyCardMessage('j9')]
    byConversationMock.mockResolvedValue({
      journey_id: 'j9', status: 'active', milestone: 'guided_completed',
    })
    const w = mountDialog()
    await flushPromises()
    expect(w.findComponent(JourneyStatusCardStub).exists()).toBe(false)
    w.unmount()
  })

  it('消息窗口只有其它 journey 的旧卡时，最新旅程仍渲染恢复卡（旧卡不压制）', async () => {
    chatHolder.state.messages.value = [journeyCardMessage('j1')]
    byConversationMock.mockResolvedValue({
      journey_id: 'j2', status: 'active', milestone: 'guided_completed',
    })
    const w = mountDialog()
    await flushPromises()
    const card = w.findComponent(JourneyStatusCardStub)
    expect(card.exists()).toBe(true)
    expect(card.props('card')!.journey_id).toBe('j2')

    // 该 journey 的新卡进入消息窗口后，恢复卡退场
    chatHolder.state.messages.value = [journeyCardMessage('j1'), journeyCardMessage('j2')]
    await flushPromises()
    expect(w.findComponent(JourneyStatusCardStub).exists()).toBe(false)
    w.unmount()
  })
})
