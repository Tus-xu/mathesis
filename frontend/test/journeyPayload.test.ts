/**
 * Task 7：完整学习旅程 · 开关与上行 payload 契约
 *
 * 设计（docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md §5.4）：
 * - 输入区第三个开关“完整学习旅程”，默认关，localStorage `ma_learning_journey`；
 * - 发送优先级 journey > guided > skillStore（journey/guided 都走 socratic_solver，
 *   journey 额外点亮 context.journey_mode=true）；
 * - 开关关闭时 payload 不出现 journey_mode（既有行为零变化）；
 * - 旅程开启时 guided 开关呈受控选中，且 `hasSocraticMessage` 不得把它“误点亮”。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { agentApi } from '@/api'
import { streamChat } from '@/api/sse'
import { resolveSkillKeysForSend, useChat } from '@/composables/useChat'
import { SKILL_ID_BY_KEY } from '@/config/skills'
import ChatInput from '@/components/chat/ChatInput.vue'

vi.mock('@/api', () => ({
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
  filesApi: {
    uploadInit: vi.fn(),
    complete: vi.fn(),
    parse: vi.fn(),
    detail: vi.fn(),
    assetUrl: vi.fn(),
    contentUrl: vi.fn(),
  },
  studentKbApi: {
    documents: vi.fn(),
    chunks: vi.fn(),
    patchDocument: vi.fn(),
    removeDocument: vi.fn(),
    reparse: vi.fn(),
  },
}))

vi.mock('@/api/sse', () => ({
  streamChat: vi.fn(),
}))

vi.mock('@/stores/toast', () => ({
  useToastStore: () => ({ error: vi.fn(), info: vi.fn(), success: vi.fn() }),
}))

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: vi.fn() }),
}))

const streamChatMock = vi.mocked(streamChat)

function mockStream() {
  streamChatMock.mockReturnValue({ abort: vi.fn(), finished: Promise.resolve() } as any)
}

function lastPayload() {
  expect(streamChatMock.mock.calls.length).toBeGreaterThan(0)
  return streamChatMock.mock.calls[streamChatMock.mock.calls.length - 1][0] as any
}

describe('完整学习旅程：发送技能优先级 journey > guided > skillStore', () => {
  it('journey 开启时覆盖已点亮的 skillStore，走 socratic', () => {
    expect(
      resolveSkillKeysForSend({ journeyMode: true, guidedMode: false, activeKeys: ['quiz_gen'] }),
    ).toEqual(['socratic'])
  })

  it('journey 关闭但 guided 开启时仍走 socratic', () => {
    expect(
      resolveSkillKeysForSend({ journeyMode: false, guidedMode: true, activeKeys: ['quiz_gen'] }),
    ).toEqual(['socratic'])
  })

  it('两者都关闭时使用 skillStore 当前点亮集合', () => {
    expect(
      resolveSkillKeysForSend({ journeyMode: false, guidedMode: false, activeKeys: ['quiz_gen'] }),
    ).toEqual(['quiz_gen'])
  })
})

describe('完整学习旅程：useChat payload 透传', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockStream()
  })

  it('journey 开启：context.journey_mode=true 且 skills 解析为 socratic_solver', async () => {
    const chat = useChat({
      workspace: 'student',
      hooks: {
        resolveSkills: (keys: string[]) =>
          keys.map((k) => (SKILL_ID_BY_KEY as Record<string, string>)[k]).filter(Boolean),
      },
    })
    await chat.doSend('解方程 2x+3=7', {
      skillKeys: resolveSkillKeysForSend({ journeyMode: true, guidedMode: false, activeKeys: [] }),
      journeyMode: true,
    } as any)
    const payload = lastPayload()
    expect(payload.context.journey_mode).toBe(true)
    expect(payload.context.skills).toEqual(['socratic_solver'])
    expect(payload.context.workspace).toBe('student')
  })

  it('journey 关闭：不出现 journey_mode/journey_id（现有行为零变化）', async () => {
    const chat = useChat({ workspace: 'student' })
    await chat.doSend('你好')
    const ctx = lastPayload().context
    expect('journey_mode' in ctx).toBe(false)
    expect('journey_id' in ctx).toBe(false)
  })

  it('journey 恢复：携带当前 journey_id 供后端按会话归属复核', async () => {
    const chat = useChat({ workspace: 'student' })
    await chat.doSend('继续', { journeyMode: true, journeyId: 'j-123' } as any)
    const ctx = lastPayload().context
    expect(ctx.journey_mode).toBe(true)
    expect(ctx.journey_id).toBe('j-123')
  })
})

describe('完整学习旅程：ChatInput 第三个开关', () => {
  it('默认关闭，点击发出 update:journey=true', async () => {
    const w = mount(ChatInput)
    const sw = w.find('[data-ci-journey-toggle]')
    expect(sw.exists()).toBe(true)
    expect(sw.attributes('aria-checked')).toBe('false')
    expect(sw.attributes('role')).toBe('switch')
    await sw.trigger('click')
    expect(w.emitted('update:journey')?.[0]).toEqual([true])
    w.unmount()
  })

  it('旅程开启时 guided 呈受控选中且不可单独关闭', () => {
    const w = mount(ChatInput, { props: { journey: true, guided: false } })
    const guided = w.find('.ci-guide-switch')
    expect(guided.attributes('aria-checked')).toBe('true')
    expect(guided.attributes('disabled')).toBeDefined()
    expect(w.text()).toContain('完整学习旅程')
    w.unmount()
  })

  it('旅程关闭时 guided 恢复自身偏好（可点击）', async () => {
    const w = mount(ChatInput, { props: { journey: false, guided: false } })
    const guided = w.find('.ci-guide-switch')
    expect(guided.attributes('aria-checked')).toBe('false')
    expect(guided.attributes('disabled')).toBeUndefined()
    await guided.trigger('click')
    await flushPromises()
    expect(w.emitted('update:guided')?.[0]).toEqual([true])
    w.unmount()
  })
})
