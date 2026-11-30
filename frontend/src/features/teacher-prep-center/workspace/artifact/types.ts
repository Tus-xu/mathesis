/**
 * 对话式备课 Studio 的类型与常量（S1 壳层，Task 1）。
 *
 * 只描述「成果面板」四个一级页签与编辑路由的归属；不包含任何数据读取，
 * 真实产物接驳在后续卡（ArtifactDeckTab 等）中完成。
 */

export type StudioTabKey = 'ppt' | 'plan' | 'classroom' | 'materials'

export interface StudioTabDef {
  key: StudioTabKey
  label: string
}

/** 四页签顺序为产品裁决顺序：PPT 课件 / 教案 / 教学设计 / 教材依据。 */
export const STUDIO_TABS: readonly StudioTabDef[] = [
  { key: 'ppt', label: 'PPT 课件' },
  { key: 'plan', label: '教案' },
  { key: 'classroom', label: '教学设计' },
  { key: 'materials', label: '教材依据' },
]

export const STUDIO_TAB_KEYS: readonly StudioTabKey[] = STUDIO_TABS.map((tab) => tab.key)

export function isStudioTabKey(value: unknown): value is StudioTabKey {
  return typeof value === 'string' && (STUDIO_TAB_KEYS as readonly string[]).includes(value)
}

/** 深度编辑路由 → 返回时对应的成果页签。 */
export const STUDIO_EDIT_TAB_PARENT = {
  pptedit: 'ppt',
  planedit: 'plan',
  classroomedit: 'classroom',
} as const

export type StudioEditTabKey = keyof typeof STUDIO_EDIT_TAB_PARENT

export function isStudioEditTabKey(value: unknown): value is StudioEditTabKey {
  return (
    typeof value === 'string' &&
    Object.prototype.hasOwnProperty.call(STUDIO_EDIT_TAB_PARENT, value)
  )
}
