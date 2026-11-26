/**
 * T04b · D5 停止优先（stop-first）前端契约测试
 *
 * 锁定：
 * - stopStreaming 先 POST /agent/chat/stop，未受理/未确认前不得先 abort；
 * - accepted=true / 旧后端 stopped>0 → 保持流，等 error 49901 或 done 复位；
 * - accepted=false/stopped=0 → 不本地 abort，等当前流自然收尾；
 * - stop API 404/失败 → 本地 abort 兜底，但只标 stopState=unconfirmed（不冒充已停止）；
 * - stop 后 3s 无终态 → watchdog 本地断开并标 unconfirmed；
 * - 新会话 meta 到达时补 currentStream.convId，首条消息可停；
 * - stopping 在途重复点击不重复发 stop。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { agentApi } from '@/api'
import { streamChat } from '@/api/sse'
import { useChat } from '@/composables/useChat'

const toastMocks = vi.hoisted(() => ({ info: vi.fn(), error: vi.fn(), success: vi.fn(), show: vi.fn() }))

vi.mock('@/api', () => ({
  agentApi: {
    features: vi.fn(),
    conversations: vi.fn(),
    createConversation: vi.fn(),
    conversationMessages: vi.fn().mockResolvedValue({ items: [], hasMore: false }),
    deleteConversation: vi.fn(),
    patchConversation: vi.fn(),
    feedback: vi.fn(),
    stopChat: vi.fn(),
    activateMessage: vi.fn(),
    memories: vi.fn(),
    deleteMemory: vi.fn(),
  },
}))

vi.mock('@/api/sse', () => ({
  streamChat: vi.fn(),
}))

vi.mock('@/stores/toast', () => ({
  useToastStore: () => toastMocks,
}))

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: vi.fn() }),
}))

const stopChatMock = vi.mocked(agentApi.stopChat)
const streamChatMock = vi.mocked(streamChat)

type Emit = (event: string, data?: any) => void

/** 安装一条可控 SSE 流：abort 时以 {aborted:true} 收尾，便于 settleStream 走本地断开分支 */
function installStream() {
  let onEvent: Emit | null = null
  let settle: ((v: any) => void) | null = null
  const finished = new Promise<any>((resolve) => { settle = resolve })
  const abort = vi.fn(() => settle?.({ aborted: true }))
  streamChatMock.mockImplementation((_payload: any, opts: any) => {
    onEvent = opts?.onEvent || null
    return { abort, finished }
  })
  return {
    abort,
    emit: (event: string, data?: any) => onEvent?.(event, data),
    finish: (value?: any) => settle?.(value),
  }
}

function aiMessage(chat: ReturnType<typeof useChat>) {
  return chat.messages.value.find((m: any) => m?.role === 'assistant') as any
}

describe('T04b useChat stop-first（D5）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useRealTimers()
  })

  it('stop 先于 abort：先 POST stop，收到 49901 才确认已停止，期间不 abort 本地流', async () => {
    const s = installStream()
    stopChatMock.mockResolvedValue({ accepted: true, stopped: 1, state: 'stopping', conversation_id: 'conv-1' })
    const chat = useChat()
    chat.activeConvId.value = 'conv-1'

    const sending = chat.doSend('请详细讲解这道题', { clientMsgId: 'cmid-order' })
    const stopping = chat.stopStreaming()

    expect(stopChatMock).toHaveBeenCalledTimes(1)
    expect(stopChatMock).toHaveBeenCalledWith('conv-1', 'cmid-order')
    expect(s.abort).not.toHaveBeenCalled()
    await stopping

    // 已受理：进入 stopping，仍保持流
    expect(chat.stopping.value).toBe(true)
    expect(chat.stopState.value).toBe('stopping')
    expect(s.abort).not.toHaveBeenCalled()

    s.emit('error', { code: 49901, message: '已停止生成', recoverable: true })
    expect(chat.stopping.value).toBe(false)
    expect(chat.stopState.value).toBe('confirmed')
    expect(s.abort).not.toHaveBeenCalled() // 49901 由服务端收尾，不需要本地 abort

    s.finish()
    await sending
    const ai = aiMessage(chat)
    expect(ai.status).toBe('aborted')
    expect(ai.interrupted).toBe(true)
    expect(ai.stopState).toBe('confirmed')
    expect(chat.stopState.value).toBe('idle') // 流结束后复位
  })

  it('accepted=false/stopped=0：不本地 abort，等当前流自然 done 收尾', async () => {
    const s = installStream()
    stopChatMock.mockResolvedValue({ accepted: false, stopped: 0, state: 'idle', conversation_id: 'conv-2' })
    const chat = useChat()
    chat.activeConvId.value = 'conv-2'

    const sending = chat.doSend('你好', { clientMsgId: 'cmid-idle' })
    await chat.stopStreaming()
    expect(s.abort).not.toHaveBeenCalled()

    s.emit('done', { message_id: 'm-done', meta: {} })
    s.finish()
    await sending

    const ai = aiMessage(chat)
    expect(ai.status).toBe('done')
    expect(ai.stopState).toBeUndefined() // 未确认停止，不写停止标记
    expect(chat.stopState.value).toBe('idle')
    expect(s.abort).not.toHaveBeenCalled()
    expect(toastMocks.info).toHaveBeenCalledWith('停止未生效，回答已完成')
  })

  it('stop API 404/40401：本地 abort 兜底，标记 unconfirmed 而不是“已停止”', async () => {
    const s = installStream()
    stopChatMock.mockRejectedValue(Object.assign(new Error('会话不存在'), { status: 404, code: 40401 }))
    const chat = useChat()
    chat.activeConvId.value = 'conv-3'

    const sending = chat.doSend('检查一下停止链路', { clientMsgId: 'cmid-404' })
    await chat.stopStreaming()

    expect(s.abort).toHaveBeenCalledTimes(1)
    await sending
    const ai = aiMessage(chat)
    expect(ai.status).toBe('aborted')
    expect(ai.interrupted).toBe(true)
    expect(ai.stopState).toBe('unconfirmed')
    expect(chat.stopState.value).toBe('unconfirmed')
    expect(chat.stopping.value).toBe(false)
  })

  it('3s 无终态 watchdog：本地 abort 并标 unconfirmed（timer 在终态时清理）', async () => {
    vi.useFakeTimers()
    try {
      const s = installStream()
      stopChatMock.mockResolvedValue({ accepted: true, stopped: 1, state: 'stopping', conversation_id: 'conv-4' })
      const chat = useChat()
      chat.activeConvId.value = 'conv-4'

      const sending = chat.doSend('生成一段较长的回答', { clientMsgId: 'cmid-timeout' })
      await chat.stopStreaming()

      expect(s.abort).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(2999)
      expect(s.abort).not.toHaveBeenCalled()

      await vi.advanceTimersByTimeAsync(1)
      expect(s.abort).toHaveBeenCalledTimes(1)
      await sending

      const ai = aiMessage(chat)
      expect(ai.status).toBe('aborted')
      expect(ai.stopState).toBe('unconfirmed')
      expect(chat.stopState.value).toBe('unconfirmed')
    } finally {
      vi.useRealTimers()
    }
  })

  it('新会话 meta 补 convId：首条消息在 meta 后可以 stop', async () => {
    const s = installStream()
    stopChatMock.mockResolvedValue({ accepted: true, stopped: 1, state: 'stopping', conversation_id: 'conv-new' })
    const chat = useChat()
    expect(chat.activeConvId.value).toBe('')

    const sending = chat.doSend('新会话的第一条消息', { clientMsgId: 'cmid-meta' })
    // meta 到达前 currentStream.convId 为空；meta 到达后必须补写
    s.emit('meta', { conversation_id: 'conv-new', msg_id: 'm-meta' })
    expect(chat.activeConvId.value).toBe('conv-new')

    await chat.stopStreaming()
    expect(stopChatMock).toHaveBeenCalledWith('conv-new', 'cmid-meta')

    s.emit('error', { code: 49901 })
    s.finish()
    await sending
    expect(aiMessage(chat).stopState).toBe('confirmed')
  })

  it('重复点击：stop 在途/stopping 期间只发一次请求', async () => {
    const s = installStream()
    let resolveStop!: (v: any) => void
    stopChatMock.mockReturnValue(new Promise((resolve) => { resolveStop = resolve }))
    const chat = useChat()
    chat.activeConvId.value = 'conv-5'

    const sending = chat.doSend('重复点击测试', { clientMsgId: 'cmid-race' })
    const first = chat.stopStreaming()
    const second = chat.stopStreaming()
    const third = chat.stopStreaming()
    expect(stopChatMock).toHaveBeenCalledTimes(1)

    resolveStop({ accepted: true, stopped: 1, state: 'stopping' })
    await Promise.all([first, second, third])
    expect(stopChatMock).toHaveBeenCalledTimes(1)

    s.emit('error', { code: 49901 })
    s.finish()
    await sending
    expect(aiMessage(chat).stopState).toBe('confirmed')
  })

  it('旧后端只返回 {stopped}：stopped>0 视为已受理，无需 accepted 字段', async () => {
    const s = installStream()
    stopChatMock.mockResolvedValue({ stopped: 2 })
    const chat = useChat()
    chat.activeConvId.value = 'conv-legacy'

    const sending = chat.doSend('旧后端兼容', { clientMsgId: 'cmid-legacy' })
    await chat.stopStreaming()
    expect(s.abort).not.toHaveBeenCalled()
    expect(chat.stopState.value).toBe('stopping')

    s.emit('error', { code: 49901 })
    s.finish()
    await sending
    const ai = aiMessage(chat)
    expect(ai.status).toBe('aborted')
    expect(ai.stopState).toBe('confirmed')
    expect(s.abort).not.toHaveBeenCalled()
  })

  it('stop 后服务端仍 done：停止未生效，不误标已停止', async () => {
    const s = installStream()
    stopChatMock.mockResolvedValue({ accepted: true, stopped: 1, state: 'stopping' })
    const chat = useChat()
    chat.activeConvId.value = 'conv-6'

    const sending = chat.doSend('竞态完成', { clientMsgId: 'cmid-done-race' })
    await chat.stopStreaming()
    s.emit('done', { message_id: 'm-complete', meta: {} })
    s.finish()
    await sending

    const ai = aiMessage(chat)
    expect(ai.status).toBe('done')
    expect(ai.stopState).toBeUndefined()
    expect(chat.stopState.value).toBe('idle')
    expect(s.abort).not.toHaveBeenCalled()
    expect(toastMocks.info).toHaveBeenCalledWith('停止未生效，回答已完成')
  })
})
