/**
 * Task 8：课堂页（DualView）返回原对话与完成本课
 *
 * 设计：docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md §5.4
 * - 只有 URL 带 journey_id 时才显示“返回原对话”；
 * - “完成本课”调用 POST /api/classroom/sessions/{id}/complete，成功后才返回原对话；
 * - 原有 goHome/goBack 保留（无旅程参数时行为不变）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'

const { pushMock, toastSuccess, toastError, toastInfo, sessionMock, sessionsMock, completeMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
  toastInfo: vi.fn(),
  sessionMock: vi.fn(),
  sessionsMock: vi.fn(),
  completeMock: vi.fn(),
}))

const routeState = vi.hoisted(() => ({
  params: { sessionId: 'sess-1' },
  query: { journey_id: 'j1', return: '/dialog/c1' } as Record<string, string>,
}))

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
}))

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
    get: vi.fn(),
    byConversation: vi.fn(),
    pause: vi.fn(),
    exit: vi.fn(),
    variant: vi.fn(),
    attempt: vi.fn(),
    report: vi.fn(),
    prepareClassroom: vi.fn(),
  },
}))

vi.mock('@/api/sse', () => ({
  streamChat: vi.fn(),
  streamClassroomEvents: vi.fn(() => ({ abort: vi.fn(), finished: Promise.resolve() })),
}))

vi.mock('@/stores/toast', () => ({
  useToastStore: () => ({ success: toastSuccess, error: toastError, info: toastInfo }),
}))

vi.mock('@/composables/useChat', () => ({
  useChat: () => ({
    messages: { value: [] },
    activeConvId: { value: '' },
    streaming: { value: false },
    createConversation: vi.fn(() => Promise.resolve()),
    doSend: vi.fn(),
    stopStreaming: vi.fn(),
    dispose: vi.fn(),
  }),
}))

vi.mock('@/utils/classroomTts', () => ({
  ensureVoices: vi.fn(() => Promise.resolve([])),
  pickChineseVoice: vi.fn(() => null),
  listChineseVoices: vi.fn(() => []),
  textToSpeech: vi.fn((t: string) => t),
  getPreferredVoice: vi.fn(() => ''),
  setPreferredVoice: vi.fn(),
}))

import DualView from '@/pages/student/DualView.vue'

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

async function mountDual() {
  const w = shallowMount(DualView)
  await flushPromises()
  return w
}

beforeEach(() => {
  vi.clearAllMocks()
  routeState.params = { sessionId: 'sess-1' }
  routeState.query = { journey_id: 'j1', return: '/dialog/c1' }
  sessionMock.mockResolvedValue(readySession())
  sessionsMock.mockResolvedValue({ items: [] })
  completeMock.mockResolvedValue({ classroom_completed_at: '2026-12-03T08:30:00+00:00' })
})

describe('DualView 旅程返回原对话', () => {
  it('URL 带 journey_id 时顶栏显示“返回原对话”，点击回 return 指定路径', async () => {
    const w = await mountDual()
    const back = w.findAll('button').find((b) => b.text().includes('返回原对话'))
    expect(back, 'missing 返回原对话 button').toBeTruthy()
    await back!.trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/dialog/c1')
    w.unmount()
  })

  it('URL 无 journey_id 时不显示“返回原对话”；原有“学生端”返回按钮保留', async () => {
    routeState.query = {}
    const w = await mountDual()
    const back = w.findAll('button').find((b) => b.text().includes('返回原对话'))
    expect(back).toBeUndefined()
    const home = w.findAll('button').find((b) => b.text().includes('学生端'))
    expect(home).toBeTruthy()
    await home!.trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/overview')
    w.unmount()
  })

  it('“完成本课”调用服务端完成端点，成功后返回原对话并提示服务端时间', async () => {
    const w = await mountDual()
    const complete = w.findAll('button').find((b) => b.text().includes('完成本课'))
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
    const complete = w.findAll('button').find((b) => b.text().includes('完成本课'))
    await complete!.trigger('click')
    await flushPromises()
    expect(toastError).toHaveBeenCalled()
    expect(pushMock).not.toHaveBeenCalledWith('/dialog/c1')
    w.unmount()
  })
})
