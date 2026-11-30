// S4 对话图片附件：composer 选择图片 → 上传 chip → 发送 payload 带 key；
// 上传中禁止发送；上传失败保留 chip 且可重试；MessageBubble 渲染附件缩略图与
// 真实识别状态（含无 URL 占位，不伪造识别结果）。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

const routeState = vi.hoisted(() => ({ params: { tab: 'chat' } as Record<string, string> }))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: routeState.params }) }))

const uploadFileMock = vi.hoisted(() => vi.fn())
vi.mock('@/api/teacherV3Upload', () => ({ uploadFile: uploadFileMock }))

const listMessagesMock = vi.hoisted(() => vi.fn())
const sendMessageMock = vi.hoisted(() => vi.fn())
const getWorkspaceMock = vi.hoisted(() => vi.fn())
vi.mock('@/features/teacher-prep-center/api/prepCenterApi', async (importOriginal) => {
  const actual = await importOriginal<
    typeof import('@/features/teacher-prep-center/api/prepCenterApi')
  >()
  return {
    ...actual,
    listMessages: listMessagesMock,
    sendMessage: sendMessageMock,
    getWorkspace: getWorkspaceMock,
  }
})

import ChatComposer from '@/features/teacher-prep-center/workspace/conversation/ChatComposer.vue'
import MessageBubble from '@/features/teacher-prep-center/workspace/conversation/MessageBubble.vue'
import {
  addFiles,
  clearAttachments,
  submitDraft,
  useConversation,
} from '@/features/teacher-prep-center/workspace/conversation/useConversation'
import type { PrepChatMessage } from '@/features/teacher-prep-center/workspace/conversation/useConversation'

const wrappers: VueWrapper[] = []
function track<T extends VueWrapper>(w: T): T {
  wrappers.push(w)
  return w
}

let blobSeq = 0

function imageFile(name: string, type = 'image/png'): File {
  return new File([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10])], name, { type })
}

function setInputFiles(w: VueWrapper, files: File[]): void {
  const input = w.get('[data-testid="composer-file-input"]')
  Object.defineProperty(input.element, 'files', { configurable: true, value: files })
}

function resetConversation(): void {
  clearAttachments()
  const { state } = useConversation()
  state.sessionId = 'session-s4'
  state.messages = []
  state.loading = false
  state.loaded = true
  state.busy = false
  state.busySince = null
  state.stage = ''
  state.error = null
  state.streamStatus = 'open'
  state.editTarget = null
  state.draft = ''
  state.lastSelectionId = null
  state.attachments = []
  state.attachmentsError = null
}

function mountComposer(): VueWrapper {
  return track(
    mount(ChatComposer, {
      global: { stubs: { TextbookEvidencePanel: true, KatexText: true } },
    }),
  )
}

/** 发送后权威刷新返回一条助手回复 → 等待回复收口（避免真实轮询挂起测试）。 */
function stubServerMessages(): void {
  listMessagesMock.mockResolvedValue([
    {
      message_id: 'srv-1',
      seq: 1,
      role: 'user',
      kind: 'text',
      component: { type: 'user_text', props: { text: '请讲这道题' } },
      text: '请讲这道题',
      created_at: null,
    },
    {
      message_id: 'srv-2',
      seq: 2,
      role: 'assistant',
      kind: 'text',
      component: { type: 'assistant_text', props: { text: '好的' } },
      text: '好的',
      created_at: null,
    },
  ])
}

beforeEach(() => {
  setActivePinia(createPinia())
  routeState.params = { tab: 'chat' }
  vi.clearAllMocks()
  blobSeq = 0
  Object.defineProperty(URL, 'createObjectURL', {
    configurable: true,
    writable: true,
    value: vi.fn(() => `blob:test-${++blobSeq}`),
  })
  Object.defineProperty(URL, 'revokeObjectURL', {
    configurable: true,
    writable: true,
    value: vi.fn(),
  })
  resetConversation()
  uploadFileMock.mockImplementation(async (file: File) => ({
    key: `originals/t-1/${file.name}`,
    demo: false,
  }))
  sendMessageMock.mockResolvedValue({})
  getWorkspaceMock.mockResolvedValue({
    session: { revision: 2, status: 'active' },
    timeline: [],
    artifact: {},
  })
  stubServerMessages()
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  resetConversation()
  vi.clearAllMocks()
})

describe('ChatComposer 图片附件', () => {
  it('选 2 张图 → 两个 chip → 发送 payload 含两个 key，发送成功后清空', async () => {
    const w = mountComposer()
    const { state } = useConversation()
    state.draft = '请结合这张图讲一下'

    setInputFiles(w, [imageFile('trig-1.png'), imageFile('trig-2.jpg', 'image/jpeg')])
    await w.get('[data-testid="composer-file-input"]').trigger('change')
    await flushPromises()

    const chips = w.findAll('[data-testid^="attachment-chip-"]')
    expect(chips).toHaveLength(2)
    expect(uploadFileMock).toHaveBeenCalledTimes(2)
    expect(state.attachments.map((a) => a.status)).toEqual(['ready', 'ready'])
    expect(w.text()).toContain('trig-1.png')

    await w.get('[aria-label="发送给 AI"]').trigger('click')
    await flushPromises()
    await flushPromises()
    await flushPromises()

    expect(sendMessageMock).toHaveBeenCalledTimes(1)
    const payload = sendMessageMock.mock.calls[0][1] as {
      message: string
      attachments?: { key: string; name?: string; content_type?: string; size?: number }[]
    }
    expect(payload.message).toBe('请结合这张图讲一下')
    expect(payload.attachments?.map((a) => a.key)).toEqual([
      'originals/t-1/trig-1.png',
      'originals/t-1/trig-2.jpg',
    ])
    expect(payload.attachments?.[0]?.content_type).toBe('image/png')
    expect(payload.attachments?.[1]?.content_type).toBe('image/jpeg')

    // 发送成功：草稿附件与预览 chip 清空
    expect(state.attachments).toHaveLength(0)
    expect(w.findAll('[data-testid^="attachment-chip-"]')).toHaveLength(0)
  })

  it('上传中发送被阻止：按钮禁用 + 可读提示，不调用发送接口', async () => {
    uploadFileMock.mockImplementation(() => new Promise(() => {}))
    const w = mountComposer()
    const { state } = useConversation()
    state.draft = '这张图怎么讲'

    setInputFiles(w, [imageFile('slow.png')])
    await w.get('[data-testid="composer-file-input"]').trigger('change')
    await flushPromises()

    expect(state.attachments[0]?.status).toBe('uploading')
    expect(w.get('[aria-label="发送给 AI"]').attributes('disabled')).toBeDefined()
    expect(w.text()).toContain('图片上传中')

    await submitDraft()
    expect(sendMessageMock).not.toHaveBeenCalled()
    expect(state.attachmentsError || '').toContain('上传')
    // 草稿与附件都保留（不静默丢弃）
    expect(state.draft).toBe('这张图怎么讲')
    expect(state.attachments).toHaveLength(1)
  })

  it('上传失败 chip 保留，点重试再次调用 uploadFile 并转为 ready', async () => {
    uploadFileMock
      .mockRejectedValueOnce(new Error('upload failed'))
      .mockResolvedValueOnce({ key: 'originals/t-1/retry.png', demo: false })
    const w = mountComposer()
    const { state } = useConversation()

    setInputFiles(w, [imageFile('retry.png')])
    await w.get('[data-testid="composer-file-input"]').trigger('change')
    await flushPromises()

    expect(state.attachments[0]?.status).toBe('failed')
    expect(state.attachments[0]?.error).toBeTruthy()
    const retry = w.get('[data-testid="attachment-retry"]')

    await retry.trigger('click')
    await flushPromises()
    await nextTick()

    expect(uploadFileMock).toHaveBeenCalledTimes(2)
    expect(state.attachments[0]?.status).toBe('ready')
    expect(state.attachments[0]?.key).toBe('originals/t-1/retry.png')
  })

  it('非图片文件被拒绝并给出可读提示（不产生 chip）', async () => {
    const w = mountComposer()
    const { state } = useConversation()

    setInputFiles(w, [new File(['text'], 'notes.txt', { type: 'text/plain' })])
    await w.get('[data-testid="composer-file-input"]').trigger('change')
    await flushPromises()

    expect(state.attachments).toHaveLength(0)
    expect(uploadFileMock).not.toHaveBeenCalled()
    expect(state.attachmentsError || '').toContain('PNG')
  })

  it('addFiles 超过 4 张只保留前 4 张并提示', async () => {
    const files = Array.from({ length: 6 }, (_, i) => imageFile(`p${i}.png`))
    await addFiles(files)
    const { state } = useConversation()
    expect(state.attachments).toHaveLength(4)
    expect(state.attachmentsError || '').toContain('4')
  })
})

describe('MessageBubble 附件渲染（AttachmentCard）', () => {
  function bubble(attachments: Record<string, unknown>[]): PrepChatMessage {
    return {
      id: 'm-user-1',
      seq: 1,
      role: 'user',
      kind: 'text',
      component: { type: 'user_text', props: { text: '这道题怎么讲', attachments } },
      text: '这道题怎么讲',
      createdAt: null,
    }
  }

  it('渲染缩略图 URL、识别状态与可展开分析（默认折叠，含低信任提示）', async () => {
    const url = 'https://signed.example/originals/t-1/a.png'
    const w = track(
      mount(MessageBubble, {
        props: {
          message: bubble([
            {
              key: 'originals/t-1/a.png',
              name: 'a.png',
              content_type: 'image/png',
              size: 2048,
              width: 800,
              height: 600,
              analysis_status: 'done',
              analysis: '图中是单位圆与三角函数图像。',
              url,
            },
          ]),
        },
        global: { stubs: { KatexText: true } },
      }),
    )

    expect(w.find('[data-testid="attachment-card"]').exists()).toBe(true)
    expect(w.get('[data-testid="attachment-image"]').attributes('src')).toBe(url)
    expect(w.get('[data-testid="attachment-open"]').attributes('target')).toBe('_blank')
    expect(w.get('[data-testid="attachment-open"]').attributes('rel')).toContain('noopener')
    expect(w.get('[data-testid="attachment-status"]').text()).toBe('已识别')

    // 默认折叠：分析正文不渲染
    expect(w.find('[data-testid="attachment-analysis"]').exists()).toBe(false)
    await w.get('[data-testid="attachment-analysis-toggle"]').trigger('click')
    const panel = w.get('[data-testid="attachment-analysis"]')
    expect(panel.text()).toContain('单位圆')
    expect(panel.text()).toContain('AI 识别，仅供参考')
  })

  it('failed / 无 URL 时显示占位与「未识别（模型不可用）」，不抛错', () => {
    const w = track(
      mount(MessageBubble, {
        props: {
          message: bubble([
            {
              key: 'originals/t-1/b.png',
              name: 'b.png',
              content_type: 'image/png',
              analysis_status: 'failed',
              url: null,
            },
          ]),
        },
        global: { stubs: { KatexText: true } },
      }),
    )

    const items = w.findAll('[data-testid="attachment-item"]')
    expect(items).toHaveLength(1)
    expect(items[0]?.find('img').exists()).toBe(false)
    expect(items[0]?.find('[data-testid="attachment-placeholder"]').exists()).toBe(true)
    expect(items[0]?.get('[data-testid="attachment-status"]').text()).toBe(
      '未识别（模型不可用）',
    )
    expect(w.find('[data-testid="attachment-analysis-toggle"]').exists()).toBe(false)
  })

  it('pending 显示「识别中」；无 attachments 的用户消息不渲染附件卡', () => {
    const pending = track(
      mount(MessageBubble, {
        props: {
          message: bubble([
            { key: 'originals/t-1/c.png', name: 'c.png', analysis_status: 'pending' },
          ]),
        },
        global: { stubs: { KatexText: true } },
      }),
    )
    expect(pending.get('[data-testid="attachment-status"]').text()).toBe('识别中')

    const plain = track(
      mount(MessageBubble, {
        props: {
          message: {
            id: 'm-plain',
            seq: 2,
            role: 'user',
            kind: 'text',
            component: { type: 'user_text', props: { text: '纯文字' } },
            text: '纯文字',
            createdAt: null,
          },
        },
        global: { stubs: { KatexText: true } },
      }),
    )
    expect(plain.find('[data-testid="attachment-card"]').exists()).toBe(false)
  })
})
