/**
 * 引导式解题 v4 · 新卡片组件测试（Task 8）
 *
 * 只覆盖本轮新增的展示/交互契约（真实后端字段形状）：
 * - thinking：只显示真实阶段 + 耗时，不渲染任何推理文本；
 * - wait：can_continue 切换主按钮（继续等 → 继续引导）与三出口 emit；
 * - qa：问题/回答/教材引用可展开，不自动推进，“回到这道题”一次性 emit；
 * - resume：目标提示与一次性恢复 emit；
 * - bridge：上段结论 / 下段目标 / 一次性桥接 emit。
 *
 * 组件保持学生端既有 socratic 卡视觉连续（复用 SocraticCitations，
 * 不引入第二套设计系统）；测试只断言行为与真实文案，不锁样式像素。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SocraticThinkingStatus from '@/components/chat/SocraticThinkingStatus.vue'
import SocraticWaitCard from '@/components/chat/SocraticWaitCard.vue'
import SocraticQaCard from '@/components/chat/SocraticQaCard.vue'
import SocraticResumeCard from '@/components/chat/SocraticResumeCard.vue'
import SocraticBridgeCard from '@/components/chat/SocraticBridgeCard.vue'
import SocraticCompleteCard from '@/components/chat/SocraticCompleteCard.vue'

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

describe('SocraticThinkingStatus（真实阶段 + 耗时，不显示推理）', () => {
  it('渲染阶段文案与秒数，并带 active 状态供验收定位', () => {
    const w = track(mount(SocraticThinkingStatus, {
      props: { stage_text: '正在核对第(1)问的推导', elapsed_ms: 12000, active: true },
    }))
    expect(w.find('[data-soc-thinking]').exists()).toBe(true)
    expect(w.find('.st-stage').text()).toContain('正在核对第(1)问的推导')
    expect(w.find('.st-elapsed').text()).toContain('12 秒')
    expect(w.find('.st-spinner').exists()).toBe(true)
    expect(w.find('[data-soc-thinking]').attributes('data-thinking-active')).toBe('1')
  })

  it('不渲染任何推理文本字段（组件本身不暴露 reasoning 出口）', () => {
    const w = track(mount(SocraticThinkingStatus, {
      props: {
        stage_text: '正在求解',
        elapsed_ms: 3000,
        active: true,
        reasoning: 'SECRET-REASONING-CHAIN',
      },
    }))
    expect(w.text()).not.toContain('SECRET-REASONING-CHAIN')
  })

  it('active=false 时不再显示活动指示，只保留真实阶段与耗时', () => {
    const w = track(mount(SocraticThinkingStatus, {
      props: { stage_text: '已核对完成', elapsed_ms: 8000, active: false },
    }))
    expect(w.find('.st-spinner').exists()).toBe(false)
    expect(w.find('.st-stage').text()).toContain('已核对完成')
    expect(w.find('.st-elapsed').text()).toContain('8 秒')
  })
})

describe('SocraticWaitCard（等待态三出口 + can_continue 切换）', () => {
  const baseProps = {
    stage_text: '正在检索教材并求解',
    elapsed_ms: 12000,
    can_continue: false,
    session_id: 'sess-w1',
    resume_ticket: { id: 'rt-wait-1', generation: 2 },
  }

  it('未就绪：主按钮为“继续等”，并显示真实阶段与已等秒数', () => {
    const w = track(mount(SocraticWaitCard, { props: baseProps }))
    expect(w.find('[data-soc-wait]').exists()).toBe(true)
    expect(w.find('[data-wait-stage]').text()).toContain('正在检索教材并求解')
    expect(w.find('[data-wait-elapsed]').text()).toContain('12 秒')
    const main = w.find('[data-wait-action="continue"]')
    expect(main.text()).toBe('继续等')
    expect(w.find('[data-soc-wait]').attributes('data-wait-ready')).toBe('0')
  })

  it('can_continue 后主按钮变“继续引导”，emit 携带 ready 与 session/ticket', async () => {
    const w = track(mount(SocraticWaitCard, { props: baseProps }))
    await w.setProps({ can_continue: true })
    const main = w.find('[data-wait-action="continue"]')
    expect(main.text()).toBe('继续引导')
    expect(w.find('[data-soc-wait]').attributes('data-wait-ready')).toBe('1')
    expect(w.find('[data-wait-ready-hint]').exists()).toBe(true)

    await main.trigger('click')
    const payload = w.emitted('continue')?.[0]?.[0] as any
    expect(payload).toMatchObject({
      session_id: 'sess-w1',
      can_continue: true,
      ticket: 'rt-wait-1',
      resume_ticket: { id: 'rt-wait-1', generation: 2 },
    })
  })

  it('“先说说我的思路 / 问个问题”分别 emit thought / ask', async () => {
    const w = track(mount(SocraticWaitCard, { props: baseProps }))
    await w.find('[data-wait-action="thought"]').trigger('click')
    await w.find('[data-wait-action="ask"]').trigger('click')
    expect((w.emitted('thought')?.[0]?.[0] as any)?.session_id).toBe('sess-w1')
    expect((w.emitted('ask')?.[0]?.[0] as any)?.session_id).toBe('sess-w1')
  })
})

describe('SocraticQaCard（插问回答 · 引用展开 · 不自动推进）', () => {
  const qaProps = {
    question: '为什么离心率是 c/a？',
    answer: '椭圆的离心率定义为焦距与长轴长的比值。',
    citations: [
      { doc_title: '人教A版选择性必修一', chunk_id: 'ch-1', quote: '离心率 e = c/a，刻画椭圆扁平程度。' },
    ],
    resume_ticket: { id: 'rt-qa-1', generation: 3 },
  }

  it('渲染问题、回答与引用徽标；引用默认折叠，点击后展开原文', async () => {
    const w = track(mount(SocraticQaCard, { props: qaProps }))
    expect(w.find('[data-soc-qa]').exists()).toBe(true)
    expect(w.find('.sq-question').text()).toContain('为什么离心率是 c/a')
    expect(w.find('.sq-answer').text()).toContain('椭圆的离心率定义为')
    expect(w.find('[data-soc-citations]').exists()).toBe(true)
    expect(w.find('.soc-cite-badge').text()).not.toContain('ch-1')
    expect(w.find('.soc-cite-badge').attributes('title')).toContain('ch-1')

    const quote = w.find('.soc-cite-quote')
    // v-show 直接写内联 display；jsdom 的 getComputedStyle 有缓存，
    // 因此断言内联样式（真实展开状态），不依赖 isVisible 的二次计算。
    expect((quote.element as HTMLElement).style.display).toBe('none')
    await w.find('.soc-cite-badge').trigger('click')
    expect((quote.element as HTMLElement).style.display).toBe('')
    expect(quote.text()).toContain('刻画椭圆扁平程度')
  })

  it('“回到这道题”一次性 emit resume，票与 generation 原样透传', async () => {
    const w = track(mount(SocraticQaCard, { props: qaProps }))
    const btn = w.find('[data-qa-action="resume"]')
    await btn.trigger('click')
    await btn.trigger('click')
    const events = w.emitted('resume') || []
    expect(events).toHaveLength(1)
    expect(events[0][0]).toMatchObject({ ticket: 'rt-qa-1', resume_ticket: { id: 'rt-qa-1', generation: 3 } })
  })

  it('可选 backtrack_card 嵌入时不自动弹层（沿回溯卡历史纪律）', () => {
    const backtrackCard = {
      card_type: 'socratic_backtrack',
      resume_ticket: { id: 'rt-bt-1' },
      plan: {
        title: '离心率前置',
        layers: [{ kp_name: '椭圆定义', title: '椭圆定义', body_md: '到两定点距离之和为常数。' }],
      },
    }
    const w = track(mount(SocraticQaCard, { props: { ...qaProps, backtrack_card: backtrackCard } }))
    expect(w.find('.soc-backtrack').exists()).toBe(true)
    expect(document.body.querySelector('.sb-overlay')).toBeNull()
  })
})

describe('SocraticResumeCard（回到刚才的目标）', () => {
  const props = {
    goal_label: '椭圆的离心率',
    goal_hint: '先把 a、c 的关系写出来',
    resume_ticket: { id: 'rt-resume-1', generation: 4 },
  }

  it('渲染目标与提示，按钮一次性 emit resume', async () => {
    const w = track(mount(SocraticResumeCard, { props }))
    expect(w.find('[data-soc-resume]').exists()).toBe(true)
    expect(w.find('[data-resume-goal]').text()).toContain('椭圆的离心率')
    expect(w.find('[data-resume-hint]').text()).toContain('先把 a、c 的关系写出来')
    const btn = w.find('[data-resume-action="resume"]')
    expect(btn.text()).toContain('回到这道题')
    await btn.trigger('click')
    await btn.trigger('click')
    const events = w.emitted('resume') || []
    expect(events).toHaveLength(1)
    expect(events[0][0]).toMatchObject({ ticket: 'rt-resume-1' })
    expect(btn.attributes('disabled')).toBeDefined()
  })
})

describe('SocraticBridgeCard（上下段桥接 · 一次性）', () => {
  const props = {
    from_label: '第(1)问',
    to_label: '第(2)问',
    claims: [
      { claim_id: 'cl-1', version: 2, statement: '椭圆方程为 x²/4 + y²/3 = 1' },
      '由第(1)问可得焦点坐标',
    ],
    remaining_goals: [
      { label: '求切线方程', status: 'pending' },
      '求距离最大值',
    ],
    bridge_ticket: { id: 'bt-1', generation: 5 },
  }

  it('渲染上下段、已成立结论与剩余目标', () => {
    const w = track(mount(SocraticBridgeCard, { props }))
    expect(w.find('[data-soc-bridge]').exists()).toBe(true)
    expect(w.find('.sbr-route').text()).toContain('第(1)问')
    expect(w.find('.sbr-route').text()).toContain('第(2)问')
    expect(w.find('.sbr-claims').text()).toContain('椭圆方程为 x²/4 + y²/3 = 1')
    expect(w.find('.sbr-claims').text()).toContain('由第(1)问可得焦点坐标')
    expect(w.find('.sbr-goals').text()).toContain('求切线方程')
    expect(w.find('.sbr-goals').text()).toContain('求距离最大值')
  })

  it('“继续第(2)问”一次性 emit continue，携带 bridge ticket', async () => {
    const w = track(mount(SocraticBridgeCard, { props }))
    const btn = w.find('[data-bridge-action="continue"]')
    expect(btn.text()).toContain('继续第(2)问')
    await btn.trigger('click')
    await btn.trigger('click')
    const events = w.emitted('continue') || []
    expect(events).toHaveLength(1)
    expect(events[0][0]).toMatchObject({ ticket: 'bt-1', bridge_ticket: { id: 'bt-1', generation: 5 } })
  })

  it('self_consistency 结论标注“模型自洽”，不写“已核实”', () => {
    const w = track(mount(SocraticBridgeCard, {
      props: {
        ...props,
        verification_level: 'self_consistency',
        claims: [
          { id: 'c1', statement: '$d=\\frac{a^2-b^2}{a+b}$', verified: true, verification: 'self_consistency' },
        ],
      },
    }))
    expect(w.find('.sbr-label').text()).toContain('模型自洽')
    expect(w.find('.sbr-claims').text()).not.toContain('已核实')
  })
})

describe('SocraticCompleteCard（v4 目标清单 / 未完成不假装完成）', () => {
  it('completed=false 时标题与徽标都是“部分完成”，并列出未完成目标', () => {
    const w = track(mount(SocraticCompleteCard, {
      props: {
        card: {
          engine: 'guided_v4',
          completed: false,
          reason: 'goal_cap',
          moves_used: 5,
          moves_limit: 15,
          goals: [
            { id: 'g1', label: '第(1)问', status: 'done' },
            { id: 'g2', label: '第(2)问', status: 'pending' },
          ],
          pending_goals: [{ id: 'g2', label: '第(2)问' }],
          conclusions: [{ statement: "f'(x)=3x^2-3", verification: 'self_consistency' }],
        },
      },
    }))
    expect(w.find('.sc-title').text()).toContain('先到这里')
    expect(w.find('.sc-head').text()).toContain('部分完成')
    expect(w.find('[data-v4-goals]').text()).toContain('第(2)问')
    expect(w.find('[data-v4-goals]').text()).toContain('未完成')
  })

  it('completed=true 时才显示“本次引导完成”', () => {
    const w = track(mount(SocraticCompleteCard, {
      props: {
        card: {
          engine: 'guided_v4',
          completed: true,
          goals: [{ id: 'g1', label: '第(1)问', status: 'done' }],
          conclusions: [],
        },
      },
    }))
    expect(w.find('.sc-title').text()).toContain('本次引导完成')
    expect(w.find('.sc-head').text()).toContain('已完成')
  })
})
