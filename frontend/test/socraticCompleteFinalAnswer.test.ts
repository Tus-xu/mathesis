import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import SocraticCompleteCard from '@/components/chat/SocraticCompleteCard.vue'

describe('SocraticCompleteCard final answer formatting', () => {
  it('strips solver gathered/$$ wrappers instead of showing raw TeX delimiters', () => {
    const card = {
      final_answer:
        '\\begin{gathered}\n(1)\\ \\text{定义域为 }x\\ne k\\pi,\\ k\\in\\mathbb Z,\\qquad \\text{最小正周期为 }\\pi;\\\\[2mm]\n(2)\\ \\text{单调递减区间为 }\\left[\\frac{3\\pi}{8}+k\\pi,\\ \\frac{7\\pi}{8}+k\\pi\\right].\n\\end{gathered}',
      goals: [
        { id: 'm1', label: '$f(x)$ 的定义域为 $x\\ne k\\pi$', status: 'done' },
      ],
      completed: true,
      status: 'complete',
    }
    const w = mount(SocraticCompleteCard, { props: { card } })
    expect(w.text()).not.toContain('$$')
    expect(w.text()).not.toContain('\\begin{gathered}')
    expect(w.text()).toContain('定义域')
    expect(w.text()).toContain('最小正周期')
  })

  it('does not render truncated TeX milestone labels or swallow text after a closed $', () => {
    const card = {
      goals: [
        { id: 'm1', label: '代入双曲线方程得 $$((a+3c)/(2a))^', status: 'done' },
        { id: 'm2', label: '$x$ 的定义域为全体实数', status: 'done' },
      ],
      completed: true,
      status: 'complete',
    }
    const w = mount(SocraticCompleteCard, { props: { card } })
    expect(w.text()).toContain('代入双曲线方程得')
    expect(w.text()).not.toContain('$$')
    expect(w.text()).not.toContain('((a+3c)')
    expect(w.text()).toContain('定义域为全体实数')
  })

  it('strips solver aligned/& wrappers instead of showing raw TeX source', () => {
    const card = {
      final_answer:
        '\\begin{aligned} &\\text{单调递增区间：}(-\\infty,0), (2,+\\infty) &\\text{单调递减区间：}(0,2) &\\text{极大值：}f(0)=2 &\\text{极小值：}f(2)=-2. \\end{aligned}',
      goals: [{ id: 'm1', label: '完成', status: 'done' }],
      completed: true,
      status: 'complete',
    }
    const w = mount(SocraticCompleteCard, { props: { card } })
    expect(w.text()).not.toContain('\\begin{aligned}')
    expect(w.text()).not.toContain('\\end{aligned}')
    expect(w.text()).not.toContain('&\\text')
    expect(w.text()).toContain('单调递增区间')
    expect(w.text()).toContain('极小值')
  })
})
