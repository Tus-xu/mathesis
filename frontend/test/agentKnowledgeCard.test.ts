/**
 * 引导式解题 Teaching Agent v1 · 内联知识卡（Task 9）
 *
 * 覆盖（全部离线 jsdom；卡 payload 按 design §6.1 / Task 9 Interfaces 构造）：
 * 1. 标题/摘要/正文 Markdown+LaTeX 渲染，教材来源徽标 + 引用（SocraticCitations）；
 * 2. source=ai 无引用时明确标注「AI 概念解释（未匹配教材出处）」；
 * 3. 无 body_md 显示降级文案，不渲染空白正文；degraded 键映射人话警告；
 * 4. blocks figure 复用 MathFigure；非法 blocks 字段安全忽略；
 * 5. 展开/收起 + 「回到题目」emit dismiss 并本地收起；
 * 6. SSE card 归约 + 历史 envelope.blocks 回显经 MessageBubble 分发到知识卡
 *    （不落 GenericCard 原始 JSON）；未知字段安全。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import AgentKnowledgeCard from '@/components/chat/AgentKnowledgeCard.vue'
import MessageBubble from '@/components/chat/MessageBubble.vue'
import {
  CARD_ZH, applySseEvent, fromHistory, newAssistantMsg,
} from '@/components/chat/messageModel'

const wrappers: Array<{ unmount: () => void }> = []
function track<T extends { unmount: () => void }>(w: T): T {
  wrappers.push(w)
  return w
}
afterEach(() => {
  for (const w of wrappers.splice(0)) {
    try { w.unmount() } catch { /* already gone */ }
  }
  document.body.innerHTML = ''
})

function knowledgeCard(overrides: Record<string, any> = {}) {
  return {
    card_type: 'socratic_knowledge',
    session_id: 'sess-k1',
    title: '正弦函数的零点',
    summary_md: '先回顾 $\\sin x=0$ 的解。',
    body_md: '由 $\\sin x=0$ 得 $x=k\\pi$（$k\\in\\mathbb{Z}$）。',
    source: 'textbook',
    citations: [
      { chunk_id: 'c1', doc_title: '人教A版必修一', quote: 'sin x=0 的解为 x=kπ' },
    ],
    blocks: [],
    degraded: null,
    return_label: '回到题目',
    ...overrides,
  }
}

function socraticMsg(): any {
  const msg = newAssistantMsg('cm-knowledge')
  msg.status = 'done'
  msg.skill = 'socratic_solver'
  return msg
}

describe('AgentKnowledgeCard 内容与来源徽标', () => {
  it('渲染标题/摘要/正文（Markdown + LaTeX）与教材引用徽标', () => {
    const w = track(mount(AgentKnowledgeCard, { props: { card: knowledgeCard() } }))
    expect(w.find('[data-soc-knowledge]').exists()).toBe(true)
    expect(w.find('.sk-title').text()).toContain('正弦函数的零点')
    expect(w.find('.sk-summary').text()).toContain('先回顾')
    // 正文经 MarkdownView → KaTeX 真实渲染（不是把 $...$ 原样当文本塞页面）
    expect(w.find('.sk-md').html()).toContain('katex')
    expect(w.find('.sk-md').text()).toContain('x=k')
    // 来源徽标 + 引用（SocraticCitations 只在真实 citations 时出现）
    expect(w.find('.sk-source').text()).toContain('教材引用')
    expect(w.find('[data-soc-citations]').exists()).toBe(true)
    expect(w.text()).toContain('人教A版必修一')
    // 徽标只显示可读册次，chunk UUID 不再直接铺在界面上，只放 tooltip。
    expect(w.find('.soc-cite-badge').text()).not.toContain('c1')
    expect(w.find('.soc-cite-badge').attributes('title')).toContain('c1')
  })

  it('source=ai 且无引用时标注「AI 概念解释（未匹配教材出处）」', () => {
    const w = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ source: 'ai', citations: [] }) },
    }))
    expect(w.find('.sk-source').text()).toContain('AI 概念解释（未匹配教材出处）')
    expect(w.find('[data-soc-citations]').exists()).toBe(false)
  })

  it('title 缺失时回退 CARD_ZH 中文名，不渲染空标题', () => {
    const w = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ title: '' }) },
    }))
    expect(w.find('.sk-title').text()).toBe(CARD_ZH.socratic_knowledge)
  })

  it('无 body_md：显示降级文案与人话警告，不渲染空白正文', () => {
    const w = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ body_md: '', summary_md: '', degraded: 'no_hit', citations: [] }) },
    }))
    expect(w.find('.sk-empty').exists()).toBe(true)
    expect(w.find('.sk-empty').text()).toContain('没有可展示的内容')
    expect(w.find('.sk-warning').text()).toContain('没有检索到匹配的教材切片')
    expect(w.find('.sk-md').exists()).toBe(false)
  })

  it('blocks 的 figure 复用 MathFigure；非法 blocks 字段安全忽略不崩', () => {
    const figure = {
      frames: [{ data_uri: 'data:image/svg+xml;base64,AA==', label: '单位圆' }],
      caption: '单位圆与正弦投影',
      figure_params: { type: 'trig_unit_circle', params: {} },
    }
    const w = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ blocks: [{ type: 'figure', figure }] }) },
    }))
    expect(w.findAll('.math-figure')).toHaveLength(1)
    expect(w.find('.mf-head').text()).toContain('单位圆与正弦投影')

    const bad = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ blocks: 'not-an-array', citations: 'bad' }) },
    }))
    expect(bad.find('.soc-knowledge').exists()).toBe(true)
  })

  it('显示外部课标图谱命中的 curriculum_topics chips', () => {
    const w = track(mount(AgentKnowledgeCard, {
      props: {
        card: knowledgeCard({
          curriculum_topics: [
            { code: 'cnm_h066', name: '正弦函数的图象与性质', confidence: 0.9 },
            { code: 'cnm_h067', name: '正弦函数的单调区间', confidence: 0.88 },
          ],
        }),
      },
    }))
    expect(w.find('[data-soc-curriculum]').exists()).toBe(true)
    expect(w.text()).toContain('课程图谱')
    expect(w.text()).toContain('正弦函数的图象与性质')
    expect(w.text()).toContain('正弦函数的单调区间')
  })

  it('服务端自动知识卡默认折叠，避免把作答卡推出首屏', async () => {
    const w = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ auto: true }) },
    }))
    expect((w.find('.sk-body').element as HTMLElement).style.display).toBe('none')
    expect(w.find('.sk-toggle').text()).toContain('展开')
    await w.find('.sk-toggle').trigger('click')
    expect((w.find('.sk-body').element as HTMLElement).style.display).not.toBe('none')
  })

  it('展开/收起切换正文；「回到题目」emit dismiss 并本地收起', async () => {
    const w = track(mount(AgentKnowledgeCard, { props: { card: knowledgeCard() } }))
    expect(w.find('.sk-body').exists()).toBe(true)
    expect((w.find('.sk-body').element as HTMLElement).style.display).not.toBe('none')

    await w.find('.sk-toggle').trigger('click')
    expect((w.find('.sk-body').element as HTMLElement).style.display).toBe('none')
    expect(w.find('.sk-toggle').text()).toContain('展开')
    expect(w.find('.sk-toggle').attributes('aria-expanded')).toBe('false')

    await w.find('.sk-toggle').trigger('click')
    expect((w.find('.sk-body').element as HTMLElement).style.display).not.toBe('none')
    expect(w.find('.sk-toggle').attributes('aria-expanded')).toBe('true')

    await w.find('[data-soc-knowledge-action="dismiss"]').trigger('click')
    expect(w.emitted('dismiss')).toHaveLength(1)
    expect((w.find('.sk-body').element as HTMLElement).style.display).toBe('none')
  })

  it('无 return_label 不渲染「回到题目」按钮', () => {
    const w = track(mount(AgentKnowledgeCard, {
      props: { card: knowledgeCard({ return_label: '' }) },
    }))
    expect(w.find('[data-soc-knowledge-action="dismiss"]').exists()).toBe(false)
  })
})

describe('socratic_knowledge 归约 / 历史回显 / MessageBubble 分发', () => {
  it('SSE card 事件入 msg.cards，MessageBubble 渲染知识卡而非 GenericCard 原始 JSON', () => {
    const msg = socraticMsg()
    applySseEvent(msg, 'card', knowledgeCard())
    expect(msg.cards).toHaveLength(1)

    const w = track(mount(MessageBubble, { props: { msg } }))
    expect(w.find('.soc-knowledge').exists()).toBe(true)
    expect(w.find('.generic-card').exists()).toBe(false)
    expect(w.text()).toContain('正弦函数的零点')
  })

  it('历史 envelope.blocks 还原同构知识卡，未知字段不影响渲染', () => {
    const msg = fromHistory({
      id: 'h-knowledge-1',
      role: 'assistant',
      envelope: {
        meta: { skill: 'socratic_solver' },
        blocks: [
          { type: 'markdown', content: '先看一张知识卡，再回到题目。' },
          { type: 'card', data: { ...knowledgeCard(), future_extra_field: { a: 1 } } },
        ],
      },
    })
    expect(msg.cards).toHaveLength(1)
    const w = track(mount(MessageBubble, { props: { msg } }))
    expect(w.find('.soc-knowledge').exists()).toBe(true)
    expect(w.find('.soc-knowledge').attributes('data-soc-knowledge-source')).toBe('textbook')
  })

  it('MessageBubble 透传 dismiss 为 knowledgeDismiss（不触发后端动作）', async () => {
    const msg = socraticMsg()
    applySseEvent(msg, 'card', knowledgeCard())
    const w = track(mount(MessageBubble, { props: { msg } }))
    await w.find('[data-soc-knowledge-action="dismiss"]').trigger('click')
    const events = w.emitted('knowledgeDismiss') || []
    expect(events).toHaveLength(1)
    expect((events[0][0] as any)?.card_type).toBe('socratic_knowledge')
  })

  it('CARD_ZH 登记 socratic_knowledge；未知卡类型仍按原文回退（向前兼容）', () => {
    expect(CARD_ZH.socratic_knowledge).toBe('知识卡')
    expect((CARD_ZH as Record<string, string>).not_a_card).toBeUndefined()
  })
})
