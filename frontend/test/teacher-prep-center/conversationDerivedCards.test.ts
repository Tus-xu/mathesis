// S3 对话内派生卡：真实生成进度（n/N）、页预览（翻页/设引用）、composer 当前引用 chip。
// 只测派生契约与真实 store 读取；不 mock 业务状态文案，不写数据库。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

const routeState = vi.hoisted(() => ({ params: { tab: 'chat' } as Record<string, string> }))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: routeState.params }) }))

import GenerationProgressCard from '@/features/teacher-prep-center/workspace/conversation/GenerationProgressCard.vue'
import SlidePreviewCard from '@/features/teacher-prep-center/workspace/conversation/SlidePreviewCard.vue'
import ConversationStream from '@/features/teacher-prep-center/workspace/conversation/ConversationStream.vue'
import ChatComposer from '@/features/teacher-prep-center/workspace/conversation/ChatComposer.vue'
import { useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'
import { useGenerate } from '@/features/teacher-prep-center/workspace/useGenerate'
import { useConversation } from '@/features/teacher-prep-center/workspace/conversation/useConversation'
import type { DeckSlide } from '@/features/teacher-prep-center/api/deckApi'

const wrappers: VueWrapper[] = []
function track<T extends VueWrapper>(w: T): T {
  wrappers.push(w)
  return w
}

function slide(id: string, title: string): DeckSlide {
  return { id, type: 'content', title, content: '', elements: [] } as DeckSlide
}

function stubDeck(): ReturnType<typeof useDeckEditorStore> {
  const store = useDeckEditorStore()
  store.deck = {
    deck_id: 'deck-s3',
    revision: 3,
    slides: [
      slide('s1', '椭圆的标准方程'),
      slide('s2', '椭圆的定义'),
      slide('s3', '椭圆的性质'),
    ],
  } as never
  return store
}

function stubConversation(): void {
  const { state } = useConversation()
  state.sessionId = 'session-s3'
  state.loading = false
  state.loaded = true
  state.busy = false
  state.busySince = null
  state.stage = ''
  state.error = null
  state.streamStatus = 'open'
  state.messages = [
    {
      id: 'm1',
      seq: 1,
      role: 'assistant',
      kind: 'text',
      component: null,
      text: '好的，我来帮你备这节课。',
      createdAt: null,
    },
  ]
}

beforeEach(() => {
  setActivePinia(createPinia())
  routeState.params = { tab: 'chat' }
  stubConversation()
  useGenerate().reset()
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  stubConversation()
  useGenerate().reset()
  vi.clearAllMocks()
})

describe('GenerationProgressCard（真实 n/N）', () => {
  it('渲染真实 2 / 3 与失败页数，aria-live=polite', () => {
    const w = track(
      mount(GenerationProgressCard, {
        props: { stage: '正在逐页充实课件内容…', done: 2, total: 3, failed: 1 },
      }),
    )
    const card = w.get('[data-testid="generation-progress"]')
    expect(card.text()).toContain('正在逐页充实课件内容…')
    expect(card.text()).toContain('2 / 3')
    expect(card.text()).toContain('1 页')
    expect(card.attributes('aria-live')).toBe('polite')
  })

  it('无真实总数时不显示 0 / 0 假数字', () => {
    const w = track(
      mount(GenerationProgressCard, {
        props: { stage: '正在确认教学路径…', done: 0, total: 0, failed: 0 },
      }),
    )
    expect(w.get('[data-testid="generation-progress"]').text()).not.toContain('0 / 0')
  })
})

describe('SlidePreviewCard（真实 SlideThumb 画布预览）', () => {
  const slides = [slide('s1', '椭圆的标准方程'), slide('s2', '椭圆的定义'), slide('s3', '椭圆的性质')]

  function mountCard(index = 1) {
    return track(
      mount(SlidePreviewCard, {
        props: { slides, index },
        global: {
          stubs: { SlideThumb: { template: '<div class="thumb-stub" />' } },
        },
      }),
    )
  }

  it('显示「第 N 页 · 标题」与画布预览标注，并挂载真实 SlideThumb', () => {
    const w = mountCard(1)
    const card = w.get('[data-testid="slide-preview-card"]')
    expect(card.text()).toContain('第 2 页 · 椭圆的定义')
    expect(card.text()).toContain('画布预览')
    expect(w.find('.thumb-stub').exists()).toBe(true)
  })

  it('左右翻页 emit select(index)，点击页卡设置当前页', async () => {
    const w = mountCard(1)
    await w.get('[data-testid="slide-preview-next"]').trigger('click')
    expect(w.emitted('select')?.at(-1)).toEqual([2])
    await w.get('[data-testid="slide-preview-prev"]').trigger('click')
    expect(w.emitted('select')?.at(-1)).toEqual([0])
    await w.get('[data-testid="slide-preview-thumb"]').trigger('click')
    expect(w.emitted('select')?.at(-1)).toEqual([1])
  })
})

describe('ConversationStream 派生区（进度卡 / 页预览卡）', () => {
  function mountStream() {
    return track(
      mount(ConversationStream, {
        props: { expanded: true, studio: true },
        global: {
          stubs: {
            MessageBubble: { template: '<div class="msg-stub" />' },
            SessionHeadCard: true,
            SlideThumb: { template: '<div class="thumb-stub" />' },
          },
        },
      }),
    )
  }

  it('生成中显示 2 / 3，完成后进度消失、页预览保留；点击翻页同步当前页', async () => {
    const store = stubDeck()
    store.enrichBusy = true
    store.enrichStage = '正在逐页充实课件内容…'
    store.enrichProgress = { done: 2, total: 3 }
    store.enrichFailedPages = []

    const w = mountStream()
    const progress = w.get('[data-testid="generation-progress"]')
    expect(progress.text()).toContain('2 / 3')
    expect(progress.text()).toContain('正在逐页充实课件内容…')

    const preview = w.get('[data-testid="slide-preview-card"]')
    expect(preview.text()).toContain('第 1 页 · 椭圆的标准方程')

    await w.get('[data-testid="slide-preview-next"]').trigger('click')
    expect(store.currentIndex).toBe(1)
    expect(w.get('[data-testid="slide-preview-card"]').text()).toContain('第 2 页 · 椭圆的定义')

    // 真实作业完成：进度卡消失，页预览卡保留（不伪造完成态）
    store.enrichBusy = false
    store.enrichStage = ''
    await nextTick()
    expect(w.find('[data-testid="generation-progress"]').exists()).toBe(false)
    expect(w.find('[data-testid="slide-preview-card"]').exists()).toBe(true)
  })

  it('Studio 模式渲染 slim 头「AI 备课对话」+ 真实状态 chip', () => {
    stubDeck()
    useGenerate().phase.value = 'confirming'
    useGenerate().stage.value = '正在确认教学路径…'
    const w = mountStream()
    const head = w.get('[data-testid="studio-conversation-head"]')
    expect(head.text()).toContain('AI 备课对话')
    expect(head.text()).toContain('生成中')
    // gen.phase=confirming 也必须出现进度卡（阶段真实、无 n/N 假数字）
    expect(w.get('[data-testid="generation-progress"]').text()).toContain('正在确认教学路径…')
  })
})

describe('ChatComposer 当前引用 chip', () => {
  it('显示当前页引用；清除后回到整节课；重新选页后同步', async () => {
    const store = stubDeck()
    store.selectPage(1)
    const w = track(
      mount(ChatComposer, {
        global: {
          stubs: {
            TextbookEvidencePanel: true,
          },
        },
      }),
    )
    const chip = w.get('[data-testid="current-reference-chip"]')
    expect(chip.text()).toContain('当前引用：第 2 页 · 椭圆的定义')

    await w.get('[data-testid="current-reference-clear"]').trigger('click')
    expect(w.get('[data-testid="current-reference-chip"]').text()).toContain('当前范围：整节课')

    store.selectPage(2)
    await nextTick()
    expect(w.get('[data-testid="current-reference-chip"]').text()).toContain(
      '当前引用：第 3 页 · 椭圆的性质',
    )
  })

  it('无 deck 时显示「当前范围：整节课」', () => {
    const w = track(mount(ChatComposer))
    expect(w.get('[data-testid="current-reference-chip"]').text()).toContain('当前范围：整节课')
  })
})
