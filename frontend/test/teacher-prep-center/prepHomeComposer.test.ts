import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import PrepHomeComposer from '@/features/teacher-prep-center/home/PrepHomeComposer.vue'

const classes = [
  { class_id: 'c1', name: '高二(1)班', students: 40 },
  { class_id: 'c2', name: '高二(2)班', students: 42 },
]

describe('PrepHomeComposer', () => {
  it('keeps the home composer e2e selectors and emits submit with text/class', async () => {
    const wrapper = mount(PrepHomeComposer, {
      props: { modelValue: '准备 5.4.1', classId: 'c1', classes },
    })
    expect(wrapper.find('.pc-home__nl-input').exists()).toBe(true)
    expect(wrapper.find('.pc-home__nl-send').exists()).toBe(true)
    expect(wrapper.find('.pc-home__class-btn').exists()).toBe(true)
    await wrapper.find('.pc-home__nl-send').trigger('click')
    expect(wrapper.emitted('submit')).toHaveLength(1)
  })

  it('does not emit submit without text', async () => {
    const wrapper = mount(PrepHomeComposer, {
      props: { modelValue: '   ', classId: null, classes },
    })
    expect(wrapper.find('.pc-home__nl-send').attributes('disabled')).toBeDefined()
    await wrapper.find('.pc-home__nl-send').trigger('click')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('selecting a class emits the additive class id update', async () => {
    const wrapper = mount(PrepHomeComposer, {
      props: { modelValue: '准备一节课', classId: 'c1', classes },
    })
    await wrapper.find('.pc-home__class-btn').trigger('click')
    const items = wrapper.findAll('.pc-home__class-item')
    expect(items).toHaveLength(2)
    await items[1].trigger('click')
    expect(wrapper.emitted('update:classId')?.[0]).toEqual(['c2'])
  })
})
