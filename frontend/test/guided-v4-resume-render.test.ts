/**
 * 引导式解题 v4 · socratic_resume 渲染回归 + 回溯卡主题标签（Task 9）
 *
 * 用户现场问题：历史消息里的 socratic_resume 卡被渲染成 GenericCard 原始 JSON，
 * 而实时 SSE 卡正常。根因两处：
 * 1. MessageBubble 的 cardType 曾优先取外壳 `type`（'card'），压过后端真实 `card_type`；
 * 2. 历史信封里卡被二次包装（blocks:[{type:'card', data:{type:'card', data:{card_type}}}]），
 *    fromHistory 原样透传后分发键只剩 'card'。
 *
 * 本测试锁定：
 * - 实时 SSE 卡、历史单层包装、历史双层包装三条路径都渲染 SocraticResumeCard，
 *   绝不再落 GenericCard 原始 JSON 兜底；
 * - 卡自身合法的 data 字段不被误拆；
 * - SocraticBacktrackCard 根节点带 [data-soc-backtrack]，主题标签取人话
 *   （plan.target.kp_name → plan.title），绝不展示 cnm_* / UUID 原始编码。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import type { VueWrapper } from '@vue/test-utils'
import MessageBubble from '@/components/chat/MessageBubble.vue'
import SocraticBacktrackCard from '@/components/chat/SocraticBacktrackCard.vue'
import { applySseEvent, cardType, fromHistory, newAssistantMsg } from '@/components/chat/messageModel'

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

/** 后端 guided_v4 engine._emit_* 下发的 socratic_resume 卡真实字段形状。 */
function resumeCard(overrides: Record<string, any> = {}) {
  return {
    card_type: 'socratic_resume',
    session_id: 's1',
    goal_label: '本题',
    goal_hint: '回到原题',
    resume_ticket: 'rt-1',
    ...overrides,
  }
}

/** 挂载消息气泡并断言走 SocraticResumeCard（不是 GenericCard 原始 JSON）。 */
function expectResumeCard(w: VueWrapper<any>) {
  expect(w.find('[data-soc-resume]').exists()).toBe(true)
  expect(w.find('.generic-card').exists()).toBe(false)
}

describe('socratic_resume 渲染：实时流 / 历史信封双路径同构', () => {
  it('实时 SSE card 事件：card_type=socratic_resume 走 SocraticResumeCard', () => {
    const msg = newAssistantMsg('cm-live-resume')
    msg.status = 'done'
    applySseEvent(msg, 'card', resumeCard())

    expect(msg.cards).toHaveLength(1)
    expect(cardType(msg.cards[0])).toBe('socratic_resume')
    const w = track(mount(MessageBubble, { props: { msg } }))
    expectResumeCard(w)
    expect(w.find('[data-soc-resume]').text()).toContain('本题')
  })

  it('历史信封单层包装（blocks:[{type:card,data:{card_type}}]）还原后仍走 SocraticResumeCard', () => {
    const msg = fromHistory({
      id: 'h-resume-1',
      role: 'assistant',
      envelope: {
        msg_id: 'h-resume-1',
        meta: {},
        blocks: [{ type: 'card', data: resumeCard() }],
      },
    })
    expect(msg.cards).toHaveLength(1)
    expect(cardType(msg.cards[0])).toBe('socratic_resume')
    const w = track(mount(MessageBubble, { props: { msg } }))
    expectResumeCard(w)
  })

  it('历史信封双层包装（data:{type:card,data:{card_type}}）只解一层真外壳', () => {
    const msg = fromHistory({
      id: 'h-resume-2',
      role: 'assistant',
      envelope: {
        msg_id: 'h-resume-2',
        meta: {},
        blocks: [{ type: 'card', data: { type: 'card', data: resumeCard() } }],
      },
    })
    expect(msg.cards).toHaveLength(1)
    // 外壳 type='card' 不能被当作分发键；真实 card_type 必须可达
    // TS 门禁：messageModel.js 为无类型 JS，cards 字面量推断为 never[]，经 any 别名断言运行时形态
    const c: any = msg.cards[0]
    expect(c.type).toBeUndefined()
    expect(cardType(c)).toBe('socratic_resume')
    expect(c.session_id).toBe('s1')
    const w = track(mount(MessageBubble, { props: { msg } }))
    expectResumeCard(w)
  })

  it('双层外壳用 card_type="card" 形态时同样只解一层', () => {
    const msg = fromHistory({
      id: 'h-resume-3',
      role: 'assistant',
      envelope: {
        meta: {},
        blocks: [{ type: 'card', data: { card_type: 'card', data: resumeCard() } }],
      },
    })
    expect(msg.cards).toHaveLength(1)
    expect(cardType(msg.cards[0])).toBe('socratic_resume')
    const w = track(mount(MessageBubble, { props: { msg } }))
    expectResumeCard(w)
  })

  it('卡自身带 data 字段且不是 card 外壳时原样保留（不误拆合法卡）', () => {
    const msg = fromHistory({
      id: 'h-video',
      role: 'assistant',
      envelope: {
        meta: {},
        blocks: [
          {
            type: 'card',
            data: { card_type: 'video_cards', items: [], data: { keep: 1 } },
          },
        ],
      },
    })
    expect(msg.cards).toHaveLength(1)
    const c: any = msg.cards[0]
    expect(cardType(c)).toBe('video_cards')
    expect(c.data).toEqual({ keep: 1 })
  })
})

/** 后端 backtrack.py `_fallback_plan` 的真实 plan 形状（target 带 kp_code/kp_name）。 */
function backtrackCard(plan: Record<string, any> = {}) {
  return {
    card_type: 'socratic_backtrack',
    session_id: 'sess-b',
    resume_ticket: { id: 'rt-b' },
    plan: {
      title: '回到「椭圆的定义」补一补',
      subtitle: '先把椭圆的定义接上',
      target: { kp_code: 'cnm_abc123', kp_name: '椭圆的定义' },
      layers: [
        { kp_code: 'cnm_abc123', kp_name: '椭圆的定义', title: '椭圆的定义', body_md: '到两定点距离之和为常数。' },
      ],
      ...plan,
    },
  }
}

describe('SocraticBacktrackCard 主题标签（人话，不暴露原始编码）', () => {
  it('根节点带 [data-soc-backtrack]，标签取 plan.target.kp_name', () => {
    const w = track(mount(SocraticBacktrackCard, { props: { card: backtrackCard() } }))
    expect(w.find('[data-soc-backtrack]').exists()).toBe(true)
    const label = w.find('[data-soc-backtrack-label]')
    expect(label.exists()).toBe(true)
    expect(label.text()).toContain('椭圆的定义')
    expect(w.text()).not.toContain('cnm_abc123')
  })

  it('kp_name 不可读时 chip 回退到 plan.title 的人话文案', () => {
    const w = track(mount(SocraticBacktrackCard, {
      props: {
        card: backtrackCard({
          target: { kp_code: 'cnm_abc123', kp_name: 'cnm_abc123' },
          title: '回到「椭圆的定义」补一补',
        }),
      },
    }))
    const label = w.find('[data-soc-backtrack-label]')
    expect(label.exists()).toBe(true)
    expect(label.text()).toContain('椭圆的定义')
    expect(w.text()).not.toContain('cnm_abc123')
  })

  it('后端名称解析失败的真实载荷：收起态与展开态都不出现 cnm_ 原始编码', async () => {
    // backtrack._fallback_plan：title = f"回到「{target_name or target_code}」补一补"，
    // target.kp_name = target_name or target_code，层名/正文同样退化为原始 code。
    const card = backtrackCard({
      title: '回到「cnm_abc123」补一补',
      subtitle: '先把 cnm_abc123 的定义接上',
      target: { kp_code: 'cnm_abc123', kp_name: 'cnm_abc123' },
      layers: [
        {
          kp_code: 'cnm_abc123',
          kp_name: 'cnm_abc123',
          title: 'cnm_abc123',
          body_md: '回顾「cnm_abc123」的定义与关键关系。',
          citations: [{ doc_title: '人教A版', quote: '定义原文' }],
        },
      ],
      return_hint: '看完 cnm_abc123 就回原题。',
    })
    const w = track(mount(SocraticBacktrackCard, { props: { card } }))

    // 收起条：标题回退通用文案，无可读名称时 chip 不渲染，整卡无原始编码
    expect(w.find('.sb-reopen-text').text()).toContain('前置知识')
    expect(w.find('[data-soc-backtrack-label]').exists()).toBe(false)
    expect(w.text()).not.toContain('cnm_abc123')

    // 展开弹层（Teleport 到 body）：页签/链节点/主讲标题/正文/副标题/回题提示同样无编码
    await w.find('.sb-reopen-btn').trigger('click')
    const panel = document.body.querySelector('.sb-overlay') as HTMLElement | null
    expect(panel).toBeTruthy()
    expect(panel!.getAttribute('aria-label')).not.toContain('cnm_abc123')
    expect(document.body.textContent).not.toContain('cnm_abc123')
    expect(panel!.querySelector('.sb-title')!.textContent).toContain('把卡住的那一步接上')
    expect(panel!.querySelector('.sb-tab-label')!.textContent).toContain('第 1 层')
    expect(panel!.querySelector('.sb-node-name')!.textContent).toContain('第 1 层')
    expect(panel!.querySelector('.sb-layer-title')!.textContent).toContain('第 1 层')
    expect(panel!.querySelector('.sb-layer-body')!.textContent).toContain('该知识点')
  })

  it('最小 plan（仅 title）也能挂载并给出标签', () => {
    const w = track(mount(SocraticBacktrackCard, {
      props: { card: { card_type: 'socratic_backtrack', plan: { title: '前置知识' } } },
    }))
    expect(w.find('[data-soc-backtrack]').exists()).toBe(true)
    expect(w.find('[data-soc-backtrack-label]').text()).toContain('前置知识')
  })
})
