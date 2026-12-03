/**
 * Task 8 / 复核 #17、#23：课堂页（DualView）旅程入口
 *
 * 设计：docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md §5.4
 * - 只有 URL 带 journey_id 时才显示“返回原对话/完成本课”；
 * - journey_id/return 随 route.params/query 变化重读，切课不残留；
 * - 进入带 journey 的课堂调用 POST /journeys/{id}/enter（幂等）；
 * - “完成本课”调用 POST /api/classroom/sessions/{id}/complete，成功后才返回原对话；
 * - goHome 清空旅程残留；MessageBubble 传原对话 conversationId。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { nextTick } from 'vue'

const {
  pushMock, toastSuccess, toastError, toastInfo, sessionMock, sessionsMock, completeMock, enterMock,
} = vi.hoisted(() => ({
  pushMock: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
  toastInfo: vi.fn(),
  sessionMock: vi.fn(),
  sessionsMock: vi.fn(),
  completeMock: vi.fn(),
  enterMock: vi.fn(),
}))

const routeHolder = vi.hoisted(() => ({ state: null as any }))
const chatHolder = vi.hoisted(() => ({ state: null as any }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const state = reactive({
    params: { sessionId: 'sess-1' },
    query: { journey_id: 'j1', return: '/dialog/c1' } as Record<string, string>,
  })
  routeHolder.state = state
  return {
    useRoute: () => state,
    useRouter: () => ({ push: pushMock, replace: vi.fn() }),
  }
})

vi.mock('@/api', () => ({
  classroomApi: {
    sessions: sessionsMock,
    session: sessionMock,
    updateProgress: vi.fn(),
    updateNotes: vi.fn(),
    createSession: vi.fn(),
    appendQa: vi.fn(),
    answerPractice: vi.fn(),
    regenSlide: vi.fn(),
    cloneSession: vi.fn(),
    deleteSession: vi.fn(),
  },
  filesApi: {
    uploadInit: vi.fn(),
    complete: vi.fn(),
    parse: vi.fn(),
    detail: vi.fn(),
    assetUrl: vi.fn(),
    contentUrl: vi.fn(),
  },
}))

vi.mock('@/api/journey', () => ({
  journeyApi: {
    completeClassroom: completeMock,
    enter: enterMock,
    get: vi.fn(),
    byConversation: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    exit: vi.fn(),
    variant: vi.fn(),
    attempt: vi.fn(),
    report: vi.fn(),
    prepareClassroom: vi.fn(),
    retryClassroom: vi.fn(),
  },
}))

vi.mock('@/api/sse', () => ({
  streamChat: vi.fn(),
  streamClassroomEvents: vi.fn(() => ({ abort: vi.fn(), finished: Promise.resolve() })),
}))

vi.mock('@/stores/toast', () => ({
  useToastStore: () => ({ success: toastSuccess, error: toastError, info: toastInfo }),
}))

vi.mock('@/composables/useChat', async () => {
  const { ref } = await import('vue')
  const state = {
    messages: ref([{ key: 'm1', role: 'assistant', text: '答疑', cards: [] }]),
    activeConvId: ref('conv-9'),
    streaming: ref(false),
    createConversation: vi.fn(() => Promise.resolve()),
    doSend: vi.fn(),
    stopStreaming: vi.fn(),
    dispose: vi.fn(),
  }
  chatHolder.state = state
  return { useChat: () => state }
})

vi.mock('@/utils/classroomTts', () => ({
  ensureVoices: vi.fn(() => Promise.resolve([])),
  pickChineseVoice: vi.fn(() => null),
  listChineseVoices: vi.fn(() => []),
  textToSpeech: vi.fn((t: string) => t),
  getPreferredVoice: vi.fn(() => ''),
  setPreferredVoice: vi.fn(),
}))

import DualView from '@/pages/student/DualView.vue'
import MessageBubble from '@/components/chat/MessageBubble.vue'

function readySession() {
  return {
    session_id: 'sess-1',
    status: 'ready',
    title: '旅程课堂',
    mode: 'topic',
    slide_count: 1,
    source_type: 'journey',
    source_ref: {},
    slides: [{ order: 1, title: '第一页', narration: '', blocks: [] }],
    outlines: [{ order: 1, title: '第一页', minutes: 3 }],
    progress: { slide_index: 0 },
    notes: '',
    verification: { overall: 'passed', per_slide: [] },
  }
}

function findButton(w: ReturnType<typeof shallowMount>, text: string) {
  return w.findAll('button').find((b) => b.text().includes(text))
}

async function mountDual() {
  const w = shallowMount(DualView)
  await flushPromises()
  await nextTick()
  await flushPromises()
  return w
}

beforeEach(() => {
  vi.clearAllMocks()
  routeHolder.state.params = { sessionId: 'sess-1' }
  routeHolder.state.query = { journey_id: 'j1', return: '/dialog/c1' }
  chatHolder.state.messages.value = [{ key: 'm1', role: 'assistant', text: '答疑', cards: [] }]
  sessionMock.mockResolvedValue(readySession())
  sessionsMock.mockResolvedValue({ items: [] })
  completeMock.mockResolvedValue({ classroom_completed_at: '2026-12-03T08:30:00+00:00' })
  enterMock.mockResolvedValue({})
})

describe('DualView 旅程返回原对话', () => {
  it('URL 带 journey_id 时顶栏显示“返回原对话”，点击回 return 指定路径', async () => {
    const w = await mountDual()
    const back = findButton(w, '返回原对话')
    expect(back, 'missing 返回原对话 button').toBeTruthy()
    await back!.trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/dialog/c1')
    w.unmount()
  })

  it('URL 无 journey_id 时不显示“返回原对话”；原有“学生端”返回按钮保留', async () => {
    routeHolder.state.query = {}
    const w = await mountDual()
    const back = findButton(w, '返回原对话')
    expect(back).toBeUndefined()
    const complete = findButton(w, '完成本课')
    expect(complete).toBeUndefined()
    const home = findButton(w, '学生端')
    expect(home).toBeTruthy()
    await home!.trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/overview')
    w.unmount()
  })

  it('“完成本课”调用服务端完成端点，成功后返回原对话并提示服务端时间', async () => {
    const w = await mountDual()
    const complete = findButton(w, '完成本课')
    expect(complete, 'missing 完成本课 button').toBeTruthy()
    await complete!.trigger('click')
    await flushPromises()
    expect(completeMock).toHaveBeenCalledWith('sess-1')
    expect(pushMock).toHaveBeenCalledWith('/dialog/c1')
    expect(toastSuccess).toHaveBeenCalled()
    w.unmount()
  })

  it('完成失败时留在课堂且展示错误（不伪造完成）', async () => {
    completeMock.mockRejectedValueOnce(new Error('课堂尚未就绪，不能完成'))
    const w = await mountDual()
    const complete = findButton(w, '完成本课')
    await complete!.trigger('click')
    await flushPromises()
    expect(toastError).toHaveBeenCalled()
    expect(pushMock).not.toHaveBeenCalledWith('/dialog/c1')
    w.unmount()
  })
})

describe('DualView 旅程路由/进入课堂（review-findings #17）', () => {
  it('进入带 journey 的课堂时调用 POST /journeys/{id}/enter（只报一次）', async () => {
    const w = await mountDual()
    expect(enterMock).toHaveBeenCalledWith('j1')
    expect(enterMock).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('route query 变化后重读 journey_id/return，不残留上一节课', async () => {
    const w = await mountDual()
    expect(findButton(w, '返回原对话')).toBeTruthy()

    routeHolder.state.query = {}
    await nextTick()
    expect(findButton(w, '返回原对话')).toBeUndefined()
    expect(findButton(w, '完成本课')).toBeUndefined()

    routeHolder.state.query = { journey_id: 'j2', return: '/dialog/c2' }
    await nextTick()
    const back = findButton(w, '返回原对话')
    expect(back).toBeTruthy()
    await back!.trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/dialog/c2')
    await flushPromises()
    expect(enterMock).toHaveBeenCalledWith('j2')
    w.unmount()
  })

  it('goHome 清空旅程完成回执', async () => {
    const w = await mountDual()
    const complete = findButton(w, '完成本课')
    await complete!.trigger('click')
    await flushPromises()
    expect(w.find('[data-journey-completed-at]').exists()).toBe(true)
    await w.find('.dcx-brand').trigger('click')
    expect(w.find('[data-journey-completed-at]').exists()).toBe(false)
    expect(pushMock).toHaveBeenCalledWith('/dual')
    w.unmount()
  })
})

describe('DualView 旅程卡会话 ID（review-findings #23）', () => {
  it('MessageBubble 收到原对话 conversationId（取自 return 路径）', async () => {
    const w = await mountDual()
    const bubbles = w.findAllComponents(MessageBubble)
    expect(bubbles.length).toBe(1)
    expect(bubbles[0].props('conversationId')).toBe('c1')
    w.unmount()
  })
})
