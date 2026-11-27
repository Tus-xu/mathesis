/**
 * 引导式解题 v4 · conic 动态图扩展（Task 10 / spec §9.2）
 *
 * 覆盖：
 * 1. 切线 l / 过 O 垂线 l1 / 垂足 H / 距离 d / 读数与最大 a−b 渲染；
 * 2. t=30/45/60° 读数与独立数学公式一致（a=5,b=3；t≈37.7612° → d=2）；
 * 3. 切线过动点 P 且方向 = (-n_y, n_x)（屏幕斜率一致）；
 * 4. 垂足在 l1 上、PQ 与 l1 垂直、距离线端点与 P/H 一致；
 * 5. 拖动 P 时切线/垂线/垂足/距离读数联动；
 * 6. 参数未启用扩展时零渲染（旧图不受影响）。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import FigureConicInteractive from '@/components/chat/FigureConicInteractive.vue'

const A = 5
const B = 3

function paramsAt(tDeg: number, extra: Record<string, unknown> = {}) {
  return {
    curve: 'ellipse',
    axis: 'x',
    a: A,
    b: B,
    cx: 0,
    cy: 0,
    points: [{ t: tDeg, label: 'P' }],
    tangent: { enabled: true, label: 'l' },
    normal_through_origin: { enabled: true, label: 'l1' },
    distance: { enabled: true, label: 'd', show_readout: true, show_max: true },
    max_distance: 2,
    ...extra,
  }
}

function distanceFormula(tDeg: number) {
  const t = (tDeg * Math.PI) / 180
  return (Math.sin(t) * Math.cos(t) * (A * A - B * B)) /
    Math.sqrt(B * B * Math.cos(t) ** 2 + A * A * Math.sin(t) ** 2)
}

function num(el: Element | null | undefined, attr: string) {
  return Number((el as Element).attributes.getNamedItem(attr)?.value)
}

function mountConic(params: Record<string, unknown>) {
  return mount(FigureConicInteractive, { props: { params } })
}

describe('conic v4：切线/垂线/垂足/距离', () => {
  it('渲染 l/l1/垂足H/d 与最大 a−b 读数', () => {
    const w = mountConic(paramsAt(37.7612))
    expect(w.find('[data-fci-tangent]').exists()).toBe(true)
    expect(w.find('[data-fci-normal]').exists()).toBe(true)
    expect(w.find('[data-fci-distance]').exists()).toBe(true)
    expect(w.find('[data-fci-foot]').exists()).toBe(true)
    expect(w.find('[data-fci-tangent-label]').text()).toBe('l')
    expect(w.find('[data-fci-normal-label]').text()).toBe('l1')
    const readout = w.find('[data-fci-readout]').text()
    expect(readout).toContain('d = 2.00')
    expect(readout).toContain('最大 a−b = 2.00')
    expect(w.find('.fci').attributes('data-fci-t')).toBe('37.7612')
  })

  it('t=30/45/60° 读数与独立距离公式一致', () => {
    for (const t of [30, 45, 60]) {
      const w = mountConic(paramsAt(t))
      const shown = Number(w.find('[data-fci-readout]').text().match(/d = ([\d.]+)/)![1])
      expect(shown).toBeCloseTo(distanceFormula(t), 2)
    }
  })

  it('切线过 P 且方向为 (-n_y, n_x)', () => {
    const w = mountConic(paramsAt(37.7612))
    const line = w.find('[data-fci-tangent]').element
    const g = w.find('[data-fci-glider]').element
    const x1 = num(line, 'x1'); const y1 = num(line, 'y1')
    const x2 = num(line, 'x2'); const y2 = num(line, 'y2')
    const gx = num(g, 'cx'); const gy = num(g, 'cy')
    // 共线：P 在切线上
    const cross = (gx - x1) * (y2 - y1) - (gy - y1) * (x2 - x1)
    expect(Math.abs(cross)).toBeLessThan(1e-6)
    // 屏幕斜率 = n_x/n_y（等比投影 + y 轴翻转后的切向）
    const rad = (37.7612 * Math.PI) / 180
    const nx = Math.cos(rad) / A
    const ny = Math.sin(rad) / B
    expect((y2 - y1) / (x2 - x1)).toBeCloseTo(nx / ny, 6)
  })

  it('垂足在 l1 上，PQ 与 l1 垂直，距离线端点与 P/H 一致', () => {
    const w = mountConic(paramsAt(45))
    const g = w.find('[data-fci-glider]').element
    const foot = w.find('[data-fci-foot]').element
    const px = num(g, 'data-x'); const py = num(g, 'data-y')
    const qx = num(foot, 'data-x'); const qy = num(foot, 'data-y')
    const rad = (45 * Math.PI) / 180
    const nx = Math.cos(rad) / A
    const ny = Math.sin(rad) / B
    // Q 在过 O 方向 n 的 l1 上
    expect(Math.abs(qx * ny - qy * nx)).toBeLessThan(1e-9)
    // PQ ⟂ l1
    expect(Math.abs((px - qx) * nx + (py - qy) * ny)).toBeLessThan(1e-9)
    // 距离线 → 端点就是 P、垂足 H
    const dist = w.find('[data-fci-distance]').element
    expect(num(dist, 'x2')).toBeCloseTo(num(foot, 'cx'), 6)
    expect(num(dist, 'y2')).toBeCloseTo(num(foot, 'cy'), 6)
    const shown = Number(w.find('[data-fci-readout]').text().match(/d = ([\d.]+)/)![1])
    expect(shown).toBeCloseTo(Math.hypot(px - qx, py - qy), 2)
  })

  it('拖动 P：切线/垂线/垂足/读数实时联动', async () => {
    const w = mountConic(paramsAt(30))
    const before = {
      t: w.find('.fci').attributes('data-fci-t'),
      tangent: w.find('[data-fci-tangent]').attributes('x1'),
      normal: w.find('[data-fci-normal]').attributes('x1'),
      foot: w.find('[data-fci-foot]').attributes('data-x'),
      readout: w.find('[data-fci-readout]').text(),
    }
    const svg = w.find('svg')
    svg.element.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 400, height: 300,
      right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    } as DOMRect)
    await svg.trigger('pointerdown', { clientX: 200, clientY: 150, pointerId: 1 })
    await svg.trigger('pointermove', { clientX: 300, clientY: 80, pointerId: 1 })
    await svg.trigger('pointerup', { clientX: 300, clientY: 80, pointerId: 1 })
    await nextTick()
    expect(w.find('.fci').attributes('data-fci-t')).not.toBe(before.t)
    expect(w.find('[data-fci-tangent]').attributes('x1')).not.toBe(before.tangent)
    expect(w.find('[data-fci-normal]').attributes('x1')).not.toBe(before.normal)
    expect(w.find('[data-fci-foot]').attributes('data-x')).not.toBe(before.foot)
    expect(w.find('[data-fci-readout]').text()).not.toBe(before.readout)
  })

  it('未启用扩展字段时零渲染（旧 conic 兼容）', () => {
    const w = mountConic({ curve: 'ellipse', axis: 'x', a: A, b: B, points: [{ t: 55, label: 'M' }] })
    expect(w.find('[data-fci-tangent]').exists()).toBe(false)
    expect(w.find('[data-fci-normal]').exists()).toBe(false)
    expect(w.find('[data-fci-distance]').exists()).toBe(false)
    expect(w.find('[data-fci-readout]').exists()).toBe(false)
  })
})
