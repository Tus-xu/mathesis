/**
 * 引导式解题 v4 · 圈画原图坐标契约（Task 9 / spec §9.1）
 *
 * 覆盖：
 * 1. 容器缩放后 bbox 仍映射原图实际内容（归一化坐标与显示尺寸无关）；
 * 2. 留白（object-fit contain 语义）只映射内容区，留白处不产生框；
 * 3. 越界裁切、零/负面积拒绝、起点越界拒绝；
 * 4. 同图同框数、不同位置 → bbox_norm 不同；
 * 5. 无原图元信息时保留旧容器坐标但标 legacy_container_coords=true；
 * 6. 提交 payload 带 file_id/image_version/image_width/image_height/bbox_norm。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import AnnotateCanvas from '@/components/chat/interaction/AnnotateCanvas.vue'

const PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='

function rect(left: number, top: number, width: number, height: number): DOMRect {
  return {
    left, top, width, height,
    right: left + width, bottom: top + height, x: left, y: top,
    toJSON: () => ({}),
  } as DOMRect
}

type MountOpts = {
  naturalWidth?: number
  naturalHeight?: number
  rect?: DOMRect
}

async function mountLasso(canvas: Record<string, unknown>, opts: MountOpts = {}) {
  const w = mount(AnnotateCanvas, {
    props: {
      spec: {
        mode: 'lasso',
        canvas: { type: 'image', image_url: PNG, ...canvas },
        targets_hint: ['题目条件'],
        n_expected: 1,
      },
    },
    attachTo: document.body,
  })
  await nextTick()
  const img = w.find('.ix-an-img').element as HTMLImageElement
  Object.defineProperty(img, 'naturalWidth', {
    value: opts.naturalWidth ?? 0,
    configurable: true,
  })
  Object.defineProperty(img, 'naturalHeight', {
    value: opts.naturalHeight ?? 0,
    configurable: true,
  })
  img.getBoundingClientRect = () => opts.rect ?? rect(0, 0, 400, 300)
  await w.find('.ix-an-img').trigger('load')
  await nextTick()
  return w
}

async function drag(w: ReturnType<typeof mount>, x0: number, y0: number, x1: number, y1: number) {
  const wrap = w.find('.ix-an-imgwrap')
  await wrap.trigger('pointerdown', { clientX: x0, clientY: y0, pointerId: 1 })
  await wrap.trigger('pointermove', { clientX: x1, clientY: y1, pointerId: 1 })
  await wrap.trigger('pointerup', { clientX: x1, clientY: y1, pointerId: 1 })
  await nextTick()
}

async function submitPayload(w: ReturnType<typeof mount>): Promise<any> {
  await w.find('.ix-submit').trigger('click')
  const events = w.emitted('submit')
  expect(events).toBeTruthy()
  return events![0][0]
}

describe('annotate lasso：原图归一化坐标', () => {
  it('容器缩放后 bbox 仍映射原图内容，payload 带原图元信息', async () => {
    const w1 = await mountLasso(
      { file_id: 'file-1', image_version: 7 },
      { naturalWidth: 800, naturalHeight: 600, rect: rect(100, 50, 400, 300) },
    )
    await drag(w1, 140, 80, 340, 230) // 显示 400×300 中 (40,30)→(240,180)
    const p1 = await submitPayload(w1)
    expect(p1.bbox_norm).toEqual([[0.1, 0.1, 0.5, 0.5]])
    expect(p1.file_id).toBe('file-1')
    expect(p1.image_version).toBe(7)
    expect(p1.image_width).toBe(800)
    expect(p1.image_height).toBe(600)
    expect(p1.legacy_container_coords).toBe(false)
    expect(p1.lasso[0].bbox_norm).toEqual([0.1, 0.1, 0.5, 0.5])

    // 同一张原图放大到 800×600 显示：相同原图区域必须得到相同 bbox_norm
    const w2 = await mountLasso(
      { file_id: 'file-1', image_version: 7 },
      { naturalWidth: 800, naturalHeight: 600, rect: rect(0, 0, 800, 600) },
    )
    await drag(w2, 80, 60, 480, 360)
    const p2 = await submitPayload(w2)
    expect(p2.bbox_norm).toEqual(p1.bbox_norm)
  })

  it('留白（contain 语义）只映射内容区；留白处起点不产生框', async () => {
    // natural 800×400 显示在 300×300 框内 → 内容区 300×150，上下各留白 75
    const w = await mountLasso(
      { file_id: 'file-2' },
      { naturalWidth: 800, naturalHeight: 400, rect: rect(0, 0, 300, 300) },
    )
    await drag(w, 0, 75, 150, 150)
    const payload = await submitPayload(w)
    expect(payload.bbox_norm).toEqual([[0, 0, 0.5, 0.5]])

    const w2 = await mountLasso(
      { file_id: 'file-2' },
      { naturalWidth: 800, naturalHeight: 400, rect: rect(0, 0, 300, 300) },
    )
    await drag(w2, 10, 10, 100, 60) // 完全落在上方留白
    expect(w2.findAll('.ix-an-lasso')).toHaveLength(0)
    expect((w2.find('.ix-submit').element as HTMLButtonElement).disabled).toBe(true)
  })

  it('越界裁切为 [0,1]，零面积/负面积不产生可提交框', async () => {
    const w = await mountLasso(
      { file_id: 'file-3' },
      { naturalWidth: 800, naturalHeight: 600, rect: rect(0, 0, 400, 300) },
    )
    await drag(w, 100, 75, 1000, 1000) // 拖出右下角
    const payload = await submitPayload(w)
    const [bx] = payload.bbox_norm
    expect(bx).toEqual([0.25, 0.25, 0.75, 0.75])
    expect(bx[2]).toBeGreaterThan(0)
    expect(bx[3]).toBeGreaterThan(0)

    // 负方向拖动 → 仍输出正面积（不产生负 w/h）
    const w2 = await mountLasso(
      { file_id: 'file-3' },
      { naturalWidth: 800, naturalHeight: 600, rect: rect(0, 0, 400, 300) },
    )
    await drag(w2, 300, 225, 100, 75)
    const p2 = await submitPayload(w2)
    expect(p2.bbox_norm).toEqual([[0.25, 0.25, 0.5, 0.5]])

    // 零面积
    const w3 = await mountLasso(
      { file_id: 'file-3' },
      { naturalWidth: 800, naturalHeight: 600, rect: rect(0, 0, 400, 300) },
    )
    await drag(w3, 100, 75, 100, 75)
    expect(w3.findAll('.ix-an-lasso')).toHaveLength(0)
  })

  it('同图同框数不同位置 → bbox_norm 不同（正负对照）', async () => {
    const w = await mountLasso(
      { file_id: 'file-4' },
      { naturalWidth: 800, naturalHeight: 600, rect: rect(0, 0, 400, 300) },
    )
    await drag(w, 20, 15, 120, 90)
    await drag(w, 250, 180, 350, 270)
    const payload = await submitPayload(w)
    expect(payload.lasso).toHaveLength(2)
    expect(payload.bbox_norm).toHaveLength(2)
    expect(payload.bbox_norm[0]).not.toEqual(payload.bbox_norm[1])
    expect(payload.bbox_norm[0][0]).toBeLessThan(payload.bbox_norm[1][0])
  })

  it('无原图元信息：保留容器坐标但标 legacy_container_coords=true', async () => {
    // 无 image_width/height，img.naturalWidth/Height 也为 0 → legacy
    const w = await mountLasso({}, { rect: rect(0, 0, 400, 300) })
    await drag(w, 40, 30, 240, 180)
    const payload = await submitPayload(w)
    expect(payload.legacy_container_coords).toBe(true)
    expect(payload.bbox_norm).toBeNull()
    expect(payload.image_width).toBeNull()
    expect(payload.image_height).toBeNull()
    expect(payload.lasso).toEqual([{ bbox: [0.1, 0.1, 0.5, 0.5] }])
    expect(payload.image_version).toBe(1)
  })

  it('normalizeLassoBox：越界裁切、零/负面积拒绝、非法输入拒绝', async () => {
    const w = await mountLasso({}, {})
    const norm = (w.vm as any).normalizeLassoBox
    expect(norm({ x: -0.2, y: 0.1 }, { x: 0.5, y: 1.2 })).toEqual([0, 0.1, 0.5, 0.9])
    expect(norm({ x: 0.5, y: 0.5 }, { x: 0.51, y: 0.51 })).toBeNull()
    expect(norm({ x: 0.5, y: 0.5 }, { x: 0.5, y: 0.5 })).toBeNull()
    expect(norm({ x: NaN, y: 0 }, { x: 1, y: 1 })).toBeNull()
    expect(norm({ x: 0.8, y: 0.8 }, { x: 0.2, y: 0.2 })).toEqual([0.2, 0.2, 0.6, 0.6])
  })
})
