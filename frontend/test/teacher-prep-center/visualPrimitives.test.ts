import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import PrepBrandMark from '@/features/teacher-prep-center/ui/PrepBrandMark.vue'
import PrepAiAvatar from '@/features/teacher-prep-center/ui/PrepAiAvatar.vue'
import PrepAmbient from '@/features/teacher-prep-center/ui/PrepAmbient.vue'

describe('teacher prep visual primitives', () => {
  it('brand mark renders the unified π mark', () => {
    const wrapper = mount(PrepBrandMark, { props: { size: 34 } })
    expect(wrapper.text()).toContain('π')
    expect(wrapper.classes()).toContain('pc-brand-mark')
  })

  it('AI avatar uses the same brand mark and size prop', () => {
    const wrapper = mount(PrepAiAvatar, { props: { size: 32 } })
    expect(wrapper.text()).toContain('π')
    expect(wrapper.attributes('style')).toContain('32px')
  })

  it('ambient layer renders three non-interactive light spots', () => {
    const wrapper = mount(PrepAmbient)
    expect(wrapper.attributes('aria-hidden')).toBe('true')
    expect(wrapper.findAll('span')).toHaveLength(3)
  })
})
