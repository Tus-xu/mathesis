/**
 * T05 二轮复审：conic 预览防泄题。
 *
 * 后端在 frame_limit=1 的预览里剥离 show_aux/show_focal_radii/points；
 * FigureConicInteractive 过去无条件重建渐近线/准线/焦半径，导致预览点「可拖动」
 * 仍能看到第二帧才揭示的答案性要素。组件现在默认隐藏，只有完整帧显式声明 true
 * 才绘制。这里锁定该行为。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import FigureConicInteractive from '@/components/chat/FigureConicInteractive.vue'

const HYPERBOLA = {
  curve: 'hyperbola',
  axis: 'x',
  a: 3,
  b: 4,
  focal: 5,
  show_aux: false,
  show_focal_radii: false,
}

const PARABOLA = {
  curve: 'parabola',
  axis: 'x',
  p: 2,
  show_aux: false,
  show_focal_radii: false,
}

describe('FigureConicInteractive preview safety', () => {
  it('预览（未声明 show_aux/show_focal_radii）不画渐近线/焦半径/定义式', () => {
    const wrapper = mount(FigureConicInteractive, { props: { params: HYPERBOLA } })
    expect(wrapper.findAll('line[stroke-dasharray="5,4"]')).toHaveLength(0)
    expect(wrapper.findAll('line[stroke-dasharray="4,4"]')).toHaveLength(0)
    expect(wrapper.find('text[x="10"]').exists()).toBe(false)
    expect(wrapper.find('.fci-hint').text()).not.toContain('焦半径')
  })

  it('完整帧显式声明 true 时恢复渐近线/焦半径/定义式', () => {
    const wrapper = mount(FigureConicInteractive, {
      props: {
        params: { ...HYPERBOLA, show_aux: true, show_focal_radii: true },
      },
    })
    expect(wrapper.findAll('line[stroke-dasharray="5,4"]').length).toBeGreaterThan(0)
    expect(wrapper.findAll('line[stroke-dasharray="4,4"]').length).toBeGreaterThan(0)
    expect(wrapper.find('text[x="10"]').exists()).toBe(true)
    expect(wrapper.find('.fci-hint').text()).toContain('焦半径')
  })

  it('抛物线预览不画准线', () => {
    const preview = mount(FigureConicInteractive, { props: { params: PARABOLA } })
    expect(preview.findAll('line[stroke-dasharray="5,4"]')).toHaveLength(0)
    const full = mount(FigureConicInteractive, {
      props: { params: { ...PARABOLA, show_aux: true } },
    })
    expect(full.findAll('line[stroke-dasharray="5,4"]').length).toBeGreaterThan(0)
  })

  it('双曲线完整帧画出左右两支（不是同一支上下镜像）', () => {
    const wrapper = mount(FigureConicInteractive, {
      props: { params: { ...HYPERBOLA, show_aux: true, show_focal_radii: true } },
    })
    const paths = wrapper.findAll('path[stroke="#1a5fb4"]')
    expect(paths).toHaveLength(2)
    const xs = (d: string) => [...d.matchAll(/[ML]([-\d.]+),/g)].map((m) => Number(m[1]))
    const first = xs(paths[0].attributes('d') || '')
    const second = xs(paths[1].attributes('d') || '')
    expect(first.length).toBeGreaterThan(10)
    expect(second.length).toBeGreaterThan(10)
    // 两支的 x 区间必须完全分离（中间隔着 y 轴），不能重叠成同一支。
    const separated = Math.min(...first) > Math.max(...second)
      || Math.min(...second) > Math.max(...first)
    expect(separated).toBe(true)
  })
})
