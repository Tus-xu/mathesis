import { ref } from 'vue'
import type { V3DrawInsert } from '@/components/mathx/draw/drawCore'
import { useToastStore } from '@/stores/toast'
import {
  insertDeckDrawing,
  uploadDeckDrawing,
  type DeckDrawingAsset,
} from '@/features/teacher-prep-center/api/deckApi'
import { useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'

/** 绘图工作台 → 新版 deck 的真实插入桥。
 *
 * - 自由画布 image / 公式可落；函数图/几何预设暂不做“结构化元素”，诚实提示改用自由画布，
 *   避免把 SVG 当 PNG 或静默丢弃。
 * - 课件渲染层每页只展示 1 张资产（SlideElements 既有不变量）。追加多张会产生
 *   “已插入但看不见”的假成功，因此插前明确确认替换，deck 只保留新图。
 */
const lastDrawingFile = ref<File | null>(null)

async function rasterize(src: string, aspect?: number): Promise<Blob> {
  if (src.startsWith('data:image/png') || src.startsWith('data:image/jpeg')) {
    const res = await fetch(src)
    return await res.blob()
  }
  const width = 1280
  const height = Math.max(480, Math.min(960, Math.round(width / (aspect && aspect > 0 ? aspect : 16 / 9))))
  const img = new Image()
  img.decoding = 'async'
  await new Promise<void>((resolve, reject) => {
    img.onload = () => resolve()
    img.onerror = () => reject(new Error('绘图渲染失败'))
    img.src = src
  })
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('当前浏览器无法导出绘图')
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, width, height)
  ctx.drawImage(img, 0, 0, width, height)
  return await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('绘图导出失败'))), 'image/png')
  })
}

/** 工作台所有模式统一导出 PNG File；没有可栅格化 src 的载荷返回 null。 */
export async function toPngFile(payload: V3DrawInsert): Promise<File | null> {
  const src = 'src' in payload ? payload.src : undefined
  if (!src) return null
  const blob = await rasterize(src, 'aspect' in payload ? payload.aspect : undefined)
  return new File([blob], 'drawing.png', { type: 'image/png' })
}

export function useDrawingInsert() {
  const store = useDeckEditorStore()
  const toast = useToastStore()
  const busy = ref(false)

  async function insertImage(payload: Extract<V3DrawInsert, { type: 'image' }>): Promise<boolean> {
    if (!store.deckId || !store.currentSlide) {
      toast.error('当前没有可插入的课件页，请先打开 PPT 课件')
      return false
    }
    const slide = store.currentSlide
    const hadFigure = (slide.assets?.length ?? 0) > 0 || !!slide.math_object
    if (
      hadFigure &&
      !window.confirm('本页已有图片/数学图形，插入绘图将替换当前页图形（原图不再显示）。继续？')
    ) {
      return false
    }
    busy.value = true
    try {
      const blob = await rasterize(payload.src, payload.aspect)
      const file = new File([blob], 'drawing.png', { type: 'image/png' })
      const asset = await uploadDeckDrawing(store.deckId, blob, {
        targetSlideId: slide.id,
        sourceRef: 'drawboard:free',
      })
      // teaching_deck 是 deck spec 本体（assets 在顶层），不是 { spec: ... } 包装。
      const deckAssets = ((store.deck as { assets?: { id?: string }[] } | null)?.assets ?? [])
        .map((it) => String(it?.id || ''))
        .filter(Boolean)
      await insertDeckDrawing(store.deckId, {
        expectedRevision: store.revision,
        slideId: slide.id,
        asset,
        existingAssets: [],
        deckAssets,
        replaceMathObject: hadFigure,
        summary: `插入绘图到「${slide.title || slide.id}」`,
      })
      lastDrawingFile.value = file
      await store.refreshFromServer()
      toast.success(hadFigure ? '绘图已替换当前页图形' : '绘图已插入当前页')
      return true
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '绘图插入失败')
      return false
    } finally {
      busy.value = false
    }
  }

  async function insert(payload: V3DrawInsert): Promise<boolean> {
    if (payload.type === 'image') return insertImage(payload)
    if (payload.type === 'formula') {
      if (!store.currentSlide) {
        toast.error('当前没有可插入的课件页')
        return false
      }
      const ok = await store.appendElement(store.currentSlide.id, { role: 'formula', latex: payload.latex })
      if (ok) toast.success('公式已插入当前页')
      else toast.error('公式插入失败')
      return ok
    }
    if ((payload.type === 'functionPlot' || payload.type === 'geometry') && payload.src) {
      return insertImage({
        type: 'image',
        src: payload.src,
        records: [],
        aspect: payload.aspect ?? 16 / 9,
      })
    }
    toast.info('该画布没有可导出的图像，请先在画布中生成图形')
    return false
  }

  return { busy, insert, lastDrawingFile }
}
