// S1 Studio 壳层：四页签（顺序/切换/键盘/aria）+ 窄屏成果抽屉（展开/收起/焦点恢复）。
// 只测壳层契约，不依赖真实会话数据。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import ArtifactTabs from '@/features/teacher-prep-center/workspace/artifact/ArtifactTabs.vue'
import StudioLayout from '@/features/teacher-prep-center/workspace/artifact/StudioLayout.vue'

const wrappers: VueWrapper[] = []
function track<T extends VueWrapper>(w: T): T {
  wrappers.push(w)
  return w
}

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
})

describe('ArtifactTabs（成果四页签）', () => {
  it('按顺序渲染 PPT 课件 / 教案 / 教学设计 / 教材依据', () => {
    const w = track(mount(ArtifactTabs, { props: { modelValue: 'ppt' } }))
    const tabs = w.findAll('[role="tab"]')
    expect(tabs.map((t) => t.text())).toEqual(['PPT 课件', '教案', '教学设计', '教材依据'])
    expect(w.find('[role="tablist"]').exists()).toBe(true)
  })

  it('点击第 2 个页签 emit update:modelValue(plan)', async () => {
    const w = track(mount(ArtifactTabs, { props: { modelValue: 'ppt' } }))
    await w.findAll('[role="tab"]')[1].trigger('click')
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual(['plan'])
  })

  it('ArrowRight / ArrowLeft 在页签间循环移动（键盘可用）', async () => {
    const w = track(
      mount(ArtifactTabs, { props: { modelValue: 'ppt' }, attachTo: document.body }),
    )
    const tabs = w.findAll('[role="tab"]')
    await tabs[0].trigger('keydown', { key: 'ArrowRight' })
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual(['plan'])
    await tabs[3].trigger('keydown', { key: 'ArrowRight' })
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual(['ppt'])
    await tabs[0].trigger('keydown', { key: 'ArrowLeft' })
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual(['materials'])
  })

  it('aria-selected / tabindex / aria-controls 跟随当前页签', async () => {
    const w = track(mount(ArtifactTabs, { props: { modelValue: 'ppt' } }))
    const tabs = w.findAll('[role="tab"]')
    expect(tabs[0].attributes('aria-selected')).toBe('true')
    expect(tabs[0].attributes('tabindex')).toBe('0')
    expect(tabs[1].attributes('aria-selected')).toBe('false')
    expect(tabs[1].attributes('tabindex')).toBe('-1')
    expect(tabs[0].attributes('aria-controls')).toBe('pc-studio-panel-ppt')
    await w.setProps({ modelValue: 'plan' })
    await nextTick()
    const after = w.findAll('[role="tab"]')
    expect(after[1].attributes('aria-selected')).toBe('true')
    expect(after[0].attributes('aria-selected')).toBe('false')
  })
})

describe('StudioLayout（窄屏成果抽屉）', () => {
  const originalMatchMedia = window.matchMedia

  beforeEach(() => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: (query: string) => ({
        matches: true,
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
      }),
    })
  })

  afterEach(() => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: originalMatchMedia,
    })
  })

  it('≤1180px 收为抽屉：展开可见成果，Escape 收起并恢复焦点', async () => {
    const w = track(
      mount(StudioLayout, {
        props: { sessionId: 's1' },
        slots: {
          conversation: '<div class="conv">对话列</div>',
          artifact: '<button type="button" class="artifact-inner">成果内容</button>',
        },
        attachTo: document.body,
      }),
    )
    await nextTick()
    expect(w.find('[data-testid="studio-layout"]').exists()).toBe(true)
    const toggle = w.get('[data-testid="studio-drawer-toggle"]')
    expect(toggle.text()).toContain('展开成果')
    expect(w.get('[data-testid="studio-artifact"]').isVisible()).toBe(false)

    await toggle.trigger('click')
    await nextTick()
    await nextTick()
    const artifact = w.get('[data-testid="studio-artifact"]')
    expect(artifact.isVisible()).toBe(true)
    expect(document.activeElement).toBe(w.get('.artifact-inner').element)

    await artifact.trigger('keydown', { key: 'Escape' })
    await nextTick()
    await nextTick()
    expect(w.get('[data-testid="studio-artifact"]').isVisible()).toBe(false)
    expect(document.activeElement).toBe(w.get('[data-testid="studio-drawer-toggle"]').element)
  })
})
