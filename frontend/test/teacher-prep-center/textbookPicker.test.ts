import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { v3Api } from '@/api/teacherV3'
import TextbookPicker from '@/features/teacher-prep-center/home/TextbookPicker.vue'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('TextbookPicker', () => {
  it('loads real catalog rows and emits the selected textbook/section ids', async () => {
    vi.spyOn(v3Api.catalog, 'textbooks').mockResolvedValue({
      data: { items: [
        {
          source_id: 'tb-1',
          batch_id: 'b1',
          book_name: '人教A版 必修第一册',
          volume: '必修第一册',
          rights_status: 'ACTIVE',
          section_count: 1,
        },
      ] },
    } as never)
    vi.spyOn(v3Api.catalog, 'textbookSections').mockResolvedValue({
      data: { sections: [
        {
          id: 'sec-1',
          section_path: '5.4.1 正弦函数、余弦函数的图象',
          title: '5.4.1 正弦函数、余弦函数的图象',
          level: 2,
          order: 1,
        },
      ] },
    } as never)

    const wrapper = mount(TextbookPicker, { props: { open: true }, global: { stubs: { teleport: true } } })
    await flushPromises()
    expect(wrapper.findAll('.pc-picker__book')).toHaveLength(1)
    expect(wrapper.findAll('.pc-picker__section')).toHaveLength(1)
    await wrapper.find('.pc-picker__section').trigger('click')
    expect(wrapper.emitted('pick')?.[0]?.[0]).toMatchObject({
      textbookId: 'tb-1',
      sectionId: 'sec-1',
      sectionTitle: '5.4.1 正弦函数、余弦函数的图象',
    })
  })

  it('shows an honest empty state when no authorized textbook exists', async () => {
    vi.spyOn(v3Api.catalog, 'textbooks').mockResolvedValue({ data: { items: [] } } as never)
    const wrapper = mount(TextbookPicker, { props: { open: true }, global: { stubs: { teleport: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('没有可见的授权教材')
  })
})
