/**
 * 引导式解题 v4 · 回溯卡行为修复（Task 11）
 *
 * 历史问题：SocraticBacktrackCard 挂载即 `open=true`，刷新/回看历史会自动弹出
 * 全屏 Teleport；多条历史回溯卡还会叠出多个弹层。v4 纪律：
 * - `open` 默认 false，历史/新消息挂载都不自动弹；
 * - 同一时刻只允许一个 Teleport 弹层（模块级单例 owner）；
 * - 弹层内/收起条都能“回到这道题”，emit resume（MessageBubble 接 resume_goal）。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import SocraticBacktrackCard from '@/components/chat/SocraticBacktrackCard.vue'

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

const plan = {
  title: '离心率的前置知识',
  subtitle: '先把椭圆的定义接上',
  estimated_minutes: 2,
  layers: [
    {
      kp_code: 'KP-1',
      kp_name: '椭圆的定义',
      title: '椭圆的定义',
      body_md: '平面内到两个定点距离之和为常数。',
      citations: [{ doc_title: '人教A版', quote: '定义原文' }],
    },
    {
      kp_code: 'KP-2',
      kp_name: '焦距与长轴',
      title: '焦距与长轴',
      body_md: '焦距 2c，长轴 2a。',
      citations: [{ doc_title: '人教A版', quote: 'a、c 关系' }],
    },
  ],
}

/** Teleport 到 body 的弹层内容不在 wrapper 根 DOM 内，按下真实 DOM 点击。 */
async function clickBody(selector: string) {
  const el = document.body.querySelector(selector) as HTMLElement | null
  expect(el, `missing teleported element: ${selector}`).toBeTruthy()
  el!.click()
  await nextTick()
}

function card(overrides: Record<string, any> = {}) {
  return {
    card_type: 'socratic_backtrack',
    session_id: 'sess-b1',
    resume_ticket: { id: 'rt-bt-1', generation: 7 },
    plan,
    ...overrides,
  }
}

describe('SocraticBacktrackCard 历史挂载不自动弹层', () => {
  it('有真实 layers 也默认收起，只显示“再看一次”入口', () => {
    const w = track(mount(SocraticBacktrackCard, { props: { card: card() } }))
    expect(w.find('.soc-backtrack').exists()).toBe(true)
    expect(w.find('.sb-reopen').exists()).toBe(true)
    expect(document.body.querySelector('.sb-overlay')).toBeNull()
  })

  it('点击“再看一次”才打开，关闭后恢复收起条', async () => {
    const w = track(mount(SocraticBacktrackCard, { props: { card: card() } }))
    await w.find('.sb-reopen-btn').trigger('click')
    expect(document.body.querySelectorAll('.sb-overlay')).toHaveLength(1)
    expect(document.body.textContent).toContain('离心率的前置知识')
    await clickBody('.sb-close')
    expect(document.body.querySelector('.sb-overlay')).toBeNull()
  })
})

describe('SocraticBacktrackCard 单例 Teleport', () => {
  it('同页多条回溯卡，任意时刻只存在一个弹层', async () => {
    const a = track(mount(SocraticBacktrackCard, { props: { card: card() } }))
    const b = track(mount(SocraticBacktrackCard, { props: { card: card({ plan: { ...plan, title: '第二条回溯' } }) } }))

    await a.find('.sb-reopen-btn').trigger('click')
    expect(document.body.querySelectorAll('.sb-overlay')).toHaveLength(1)

    await b.find('.sb-reopen-btn').trigger('click')
    expect(document.body.querySelectorAll('.sb-overlay')).toHaveLength(1)
    expect(document.body.textContent).toContain('第二条回溯')
    // 后开的接管后，先开的实例应回到收起态（不会留下第二个 Teleport 弹层）
    expect(a.find('.sb-reopen').exists()).toBe(true)
  })
})

describe('SocraticBacktrackCard 回到这道题', () => {
  it('弹层底部 resume 按钮 emit 一次性票，并关闭弹层', async () => {
    const w = track(mount(SocraticBacktrackCard, { props: { card: card() } }))
    await w.find('.sb-reopen-btn').trigger('click')
    expect(document.body.querySelector('[data-sb-action="resume"]')).toBeTruthy()
    await clickBody('[data-sb-action="resume"]')
    const events = w.emitted('resume') || []
    expect(events).toHaveLength(1)
    expect(events[0][0]).toMatchObject({
      ticket: 'rt-bt-1',
      resume_ticket: { id: 'rt-bt-1', generation: 7 },
      session_id: 'sess-b1',
    })
    expect(document.body.querySelector('.sb-overlay')).toBeNull()
  })

  it('收起条也提供“回到这道题”，历史卡无需再展开即可恢复', async () => {
    const w = track(mount(SocraticBacktrackCard, { props: { card: card() } }))
    await w.find('.sb-reopen-resume').trigger('click')
    expect((w.emitted('resume')?.[0]?.[0] as any)?.ticket).toBe('rt-bt-1')
  })
})
