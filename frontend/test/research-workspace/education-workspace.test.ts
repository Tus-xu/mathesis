/**
 * Task 9 · 教育科研工作区（路由 / 概览 / 数据集）单测。
 *
 * 锁住四条纪律：
 *   1. `/research-workspace/:projectId/education` 必须注册，且带科研端统一 meta；
 *   2. 成功加载但无数据集 → 只显示「样本不足」诚实空态，不填占位数字；
 *   3. 加载失败时**错误先于空态**渲染：不能把「请求失败」伪装成「样本不足」；
 *   4. 侧栏导航可切换视图；数据集可选中并显示真实变量字典 / 聚合预览。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

const io = vi.hoisted(() => ({
  listDatasets: vi.fn(),
  listAnalyses: vi.fn(),
  listFindings: vi.fn(),
  listPacks: vi.fn(),
  listProjects: vi.fn(),
  getProject: vi.fn(),
}))

vi.mock('@/features/research-workspace/api/education', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/research-workspace/api/education')>()
  return {
    ...actual,
    listDatasets: io.listDatasets,
    listAnalyses: io.listAnalyses,
    listFindings: io.listFindings,
    listPacks: io.listPacks,
  }
})

vi.mock('@/features/research-workspace/api/projects', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/research-workspace/api/projects')>()
  return { ...actual, listProjects: io.listProjects, getProject: io.getProject }
})

import { RvApiError, mapResearchError } from '@/features/research-workspace/api/client'
import { registerResearchWorkspace } from '@/features/research-workspace/route/registerResearchWorkspace'
import { useEducationStore } from '@/features/research-workspace/stores/education'
import EducationOverview from '@/features/research-workspace/education/EducationOverview.vue'
import DatasetView from '@/features/research-workspace/education/DatasetView.vue'
import EducationWorkspace from '@/features/research-workspace/education/EducationWorkspace.vue'
import SegmentedWorkspace from '@/features/research-workspace/shell/SegmentedWorkspace.vue'
import type { EduAnalysis, EduDataset } from '@/features/research-workspace/api/types'

function makeDataset(overrides: Partial<EduDataset> = {}): EduDataset {
  return {
    id: 'ds-1',
    project_id: 'p1',
    name: '天津高一学情快照',
    source: 'student_learning',
    window_start: '2026-09-01T00:00:00+00:00',
    window_end: '2026-11-01T00:00:00+00:00',
    sample_size: 412,
    record_count: 980,
    kps_count: 18,
    variables: [
      { name: 'kp_code', type: 'string', description: '知识点编码' },
      { name: 'mastery', type: 'number', description: '掌握度均值' },
    ],
    aggregates: {
      kps: [
        { kp_code: 'MATH-01', mastery: 0.62, sample: 412 },
        { kp_code: 'MATH-02', mastery: 0.48, sample: 398 },
      ],
      errors: [{ type: '符号错误', ratio: 0.31 }],
      gaps: [{ from: 'MATH-01', to: 'MATH-03', gap: 0.22 }],
      trend: {},
    },
    version: 'v1',
    status: 'ready',
    created_at: '2026-11-02T00:00:00+00:00',
    updated_at: '2026-11-02T00:00:00+00:00',
    ...overrides,
  }
}

function freshPinia() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return pinia
}

function makeAnalysis(overrides: Partial<EduAnalysis> = {}): EduAnalysis {
  return {
    id: 'analysis-1',
    project_id: 'p1',
    dataset_id: 'ds-1',
    kind: 'mastery',
    params: {},
    result: {
      kind: 'mastery',
      status: 'ok',
      summary: '分析摘要',
      series: [{ code: 'M1', name: '函数', mastery: 0.62, n: 412 }],
      findings: [],
      limitations: [],
    },
    status: 'ok',
    created_at: '2026-12-03T00:00:00+00:00',
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

function makeEducationRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/research-workspace/:projectId/education',
        name: 'test-education',
        component: { template: '<div />' },
      },
      {
        path: '/research-workspace/:projectId/read',
        name: 'test-read',
        component: { template: '<div />' },
      },
      {
        path: '/research-workspace/:projectId/write',
        name: 'test-write',
        component: { template: '<div />' },
      },
    ],
  })
}

beforeEach(() => {
  io.listDatasets.mockReset()
  io.listAnalyses.mockReset()
  io.listFindings.mockReset()
  io.listPacks.mockReset()
  io.listProjects.mockReset()
  io.getProject.mockReset()
  freshPinia()
})

describe('education workspace · 路由', () => {
  it('注册 research-workspace-education，路径与科研端 meta 正确', () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [] })
    registerResearchWorkspace(router)

    expect(router.hasRoute('research-workspace-education')).toBe(true)
    const rec = router.getRoutes().find((r) => r.name === 'research-workspace-education')
    expect(rec?.path).toBe('/research-workspace/:projectId/education')
    expect(rec?.meta.researchWorkspace).toBe(true)
    expect(rec?.meta.requiresRole).toBe('researcher')
  })

  it('flag 开启时顶栏分段控件提供第三项「教育科研」并 emit education', async () => {
    vi.stubEnv('VITE_EDUCATION_RESEARCH_ENABLED', '1')
    try {
      const wrapper = mount(SegmentedWorkspace, { props: { modelValue: 'read' } })
      const items = wrapper.findAll('.rw-seg__item')
      expect(items.map((item) => item.text())).toEqual(['阅读', '写作', '教育科研'])

      await items[2].trigger('click')
      expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['education'])
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it('flag 关闭时隐藏教育科研段（避免进入端点全部 404 的工作区）', () => {
    vi.stubEnv('VITE_EDUCATION_RESEARCH_ENABLED', '0')
    try {
      const wrapper = mount(SegmentedWorkspace, { props: { modelValue: 'read' } })
      const items = wrapper.findAll('.rw-seg__item')
      expect(items.map((item) => item.text())).toEqual(['阅读', '写作'])
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it('flag 关闭但当前就在教育科研（深链接）时仍保留该段为选中项', () => {
    vi.stubEnv('VITE_EDUCATION_RESEARCH_ENABLED', '0')
    try {
      const wrapper = mount(SegmentedWorkspace, { props: { modelValue: 'education' } })
      const items = wrapper.findAll('.rw-seg__item')
      expect(items.map((item) => item.text())).toEqual(['阅读', '写作', '教育科研'])
      expect(items[2].classes()).toContain('rw-seg__item--active')
    } finally {
      vi.unstubAllEnvs()
    }
  })
})

describe('EducationOverview · 诚实空态', () => {
  it('空数据集 → 显示「样本不足」，不填占位数字', async () => {
    io.listDatasets.mockResolvedValue([])
    const pinia = freshPinia()

    const wrapper = mount(EducationOverview, {
      props: { projectId: 'p1' },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(useEducationStore().datasets).toEqual([])
    expect(wrapper.text()).toContain('样本不足')
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
    // 不得用 0 / 占位数字冒充真实样本
    expect(wrapper.find('.rw-edu-stat__value').exists()).toBe(false)
  })

  it('加载失败 → 错误先于空态渲染，不显示「样本不足」', async () => {
    io.listDatasets.mockRejectedValue(
      new RvApiError(mapResearchError({ code: 500, status: 500 })),
    )
    const pinia = freshPinia()

    const wrapper = mount(EducationOverview, {
      props: { projectId: 'p1' },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)
    expect(wrapper.text()).toContain('科研服务暂时不可用')
    expect(wrapper.text()).not.toContain('样本不足')
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(false)
  })

  it('加载完成前显示加载态，不提前显示「样本不足」或统计卡', async () => {
    const pending = deferred<{ items: EduDataset[] }>()
    io.listDatasets.mockReturnValue(pending.promise)
    const pinia = freshPinia()

    const wrapper = mount(EducationOverview, {
      props: { projectId: 'p1' },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('正在读取研究数据')
    expect(wrapper.text()).not.toContain('样本不足')
    expect(wrapper.find('.rw-edu-stat__value').exists()).toBe(false)
  })

  it('混合状态：最新快照 insufficient 时，统计卡使用 ready 快照而非最新快照', async () => {
    io.listDatasets.mockResolvedValue([
      makeDataset({
        id: 'ds-new',
        name: '不可用新快照',
        status: 'insufficient',
        sample_size: 0,
        record_count: 0,
        kps_count: 0,
        updated_at: '2026-12-02T00:00:00+00:00',
      }),
      makeDataset({
        id: 'ds-ready',
        name: '可用旧快照',
        status: 'ready',
        sample_size: 412,
        record_count: 980,
        kps_count: 18,
        updated_at: '2026-11-01T00:00:00+00:00',
      }),
    ])
    const pinia = freshPinia()

    const wrapper = mount(EducationOverview, {
      props: { projectId: 'p1' },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('样本不足，先积累数据')
    expect(wrapper.text()).toContain('可用旧快照')
    expect(wrapper.find('[data-edu-stat="sample"] .rw-edu-stat__value').text()).toBe('412')
    expect(useEducationStore().currentDataset?.id).toBe('ds-ready')
  })
})

describe('EducationWorkspace · 侧栏导航', () => {
  it('点击「研究数据集」切换到数据集视图，且只有一个 Agent 面板实例', async () => {
    const dataset = makeDataset()
    io.listProjects.mockResolvedValue([
      { id: 'p1', name: '高中数学学情研究', description: null, revision: 1 },
    ])
    io.getProject.mockResolvedValue({
      id: 'p1',
      name: '高中数学学情研究',
      description: null,
      revision: 1,
    })
    io.listDatasets.mockResolvedValue([dataset])

    const pinia = freshPinia()
    const router = makeEducationRouter()
    await router.push('/research-workspace/p1/education')

    const wrapper = mount(EducationWorkspace, {
      global: {
        plugins: [pinia, router],
        stubs: {
          GlobalHeader: { template: '<header data-edu-header-stub />' },
          ResearchAgentPanel: { template: '<aside data-agent-stub />' },
        },
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-view="overview"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-agent-stub]')).toHaveLength(1)

    const navItems = wrapper.findAll('[data-edu-nav]')
    expect(navItems).toHaveLength(4)
    await navItems[1].trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-edu-view="datasets"]').exists()).toBe(true)
    expect(wrapper.find('[data-edu-view="overview"]').exists()).toBe(false)
    // 导航只挂载一个 Agent 实例（不因切换视图重建）
    expect(wrapper.findAll('[data-agent-stub]')).toHaveLength(1)
  })

  it('停在分析环节切换项目时，先重拉 datasets 再重拉该项目 analyses，不留假空态', async () => {
    const p1 = { id: 'p1', name: '项目一', description: null, revision: 1 }
    const p2 = { id: 'p2', name: '项目二', description: null, revision: 1 }
    io.listProjects.mockResolvedValue([p1, p2])
    io.getProject.mockImplementation(async (id: string) => (id === 'p2' ? p2 : p1))
    io.listDatasets.mockImplementation(async (pid: string) => [
      makeDataset({ id: `ds-${pid}`, project_id: pid, name: `${pid} 快照` }),
    ])
    io.listAnalyses.mockImplementation(async (pid: string) => [
      makeAnalysis({
        id: `analysis-${pid}`,
        project_id: pid,
        dataset_id: `ds-${pid}`,
        result: {
          kind: 'mastery',
          status: 'ok',
          summary: `${pid} 的分析摘要`,
          series: [],
          findings: [],
          limitations: [],
        },
      }),
    ])

    const pinia = freshPinia()
    const router = makeEducationRouter()
    await router.push('/research-workspace/p1/education')

    const wrapper = mount(EducationWorkspace, {
      global: {
        plugins: [pinia, router],
        stubs: {
          GlobalHeader: { template: '<header data-edu-header-stub />' },
          ResearchAgentPanel: { template: '<aside data-agent-stub />' },
        },
      },
    })
    await flushPromises()

    await wrapper.findAll('[data-edu-nav]')[2].trigger('click')
    await flushPromises()
    expect(io.listAnalyses).toHaveBeenLastCalledWith('p1')
    expect(wrapper.text()).toContain('p1 的分析摘要')

    await router.push('/research-workspace/p2/education')
    await flushPromises()
    await flushPromises()

    expect(io.listDatasets).toHaveBeenCalledWith('p2')
    expect(io.listAnalyses).toHaveBeenCalledWith('p2')
    expect(useEducationStore().loaded).toBe(true)
    expect(wrapper.find('[data-edu-view="analysis"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('p2 的分析摘要')
    expect(wrapper.text()).not.toContain('样本不足，先积累数据')
  })

  it('datasets 失败时保持错误权威：进入分析不拉 analyses，重试先恢复 datasets 再分析', async () => {
    const p1 = { id: 'p1', name: '项目一', description: null, revision: 1 }
    io.listProjects.mockResolvedValue([p1])
    io.getProject.mockResolvedValue(p1)
    io.listDatasets
      .mockRejectedValueOnce(new RvApiError(mapResearchError({ code: 500, status: 500 })))
      .mockResolvedValue([makeDataset()])
    io.listAnalyses.mockResolvedValue([
      makeAnalysis({
        id: 'analysis-p1',
        dataset_id: 'ds-1',
        result: {
          kind: 'mastery',
          status: 'ok',
          summary: '恢复后的分析摘要',
          series: [],
          findings: [],
          limitations: [],
        },
      }),
    ])

    const pinia = freshPinia()
    const router = makeEducationRouter()
    await router.push('/research-workspace/p1/education')

    const wrapper = mount(EducationWorkspace, {
      global: {
        plugins: [pinia, router],
        stubs: {
          GlobalHeader: { template: '<header data-edu-header-stub />' },
          ResearchAgentPanel: { template: '<aside data-agent-stub />' },
        },
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)
    expect(useEducationStore().loaded).toBe(false)

    await wrapper.findAll('[data-edu-nav]')[2].trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-edu-view="analysis"]').exists()).toBe(true)
    // datasets 失败时 analyses 绝不能先成功把错误清掉，导致 loaded=false 永久 loading。
    expect(io.listAnalyses).not.toHaveBeenCalled()
    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('正在读取研究数据')

    await wrapper.get('[data-edu-error] button').trigger('click')
    await flushPromises()

    expect(io.listDatasets).toHaveBeenCalledTimes(2)
    expect(io.listAnalyses).toHaveBeenCalledWith('p1')
    expect(useEducationStore().loaded).toBe(true)
    expect(wrapper.find('[data-edu-error]').exists()).toBe(false)
    expect(wrapper.find('[data-test="run-analysis"]').exists()).toBe(true)
  })
})

describe('DatasetView · 快照选择与聚合预览', () => {
  it('选中第二份 ready 快照后写回共享 store 并展示其变量字典', async () => {
    const ds1 = makeDataset({ id: 'ds-1', name: '九月快照' })
    const ds2 = makeDataset({
      id: 'ds-2',
      name: '十一月快照',
      variables: [{ name: 'error_type', type: 'string', description: '错误类型编码' }],
      aggregates: { kps: [{ kp_code: 'MATH-09', mastery: 0.71 }], errors: [], gaps: [], trend: {} },
    })
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [ds1, ds2]
    store.loaded = true

    const wrapper = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const detail = () => wrapper.find('[data-edu-dataset-detail]')
    expect(detail().text()).toContain('九月快照')
    expect(detail().text()).toContain('知识点编码')

    const cards = wrapper.findAll('[data-edu-snapshot]')
    expect(cards).toHaveLength(2)
    await cards[1].trigger('click')

    expect(store.currentDataset?.id).toBe('ds-2')
    expect(detail().text()).toContain('十一月快照')
    expect(detail().text()).toContain('错误类型编码')
    expect(detail().text()).toContain('MATH-09')

    // Task 10 起分析能力已接入：CTA 必须是真实导航，而不是禁用占位。
    const cta = wrapper.find('[data-edu-create-analysis]')
    expect(cta.attributes('disabled')).toBeUndefined()
    expect(cta.text()).toContain('用此快照创建分析')
    await cta.trigger('click')
    expect(wrapper.emitted('navigate')?.[0]).toEqual(['analysis'])
  })

  it('insufficient 快照不可被选中，currentDataset 始终是 ready 快照', async () => {
    const ready = makeDataset({ id: 'ds-ready', name: '可用快照' })
    const bad = makeDataset({
      id: 'ds-bad',
      name: '不可用快照',
      status: 'insufficient',
      updated_at: '2026-12-02T00:00:00+00:00',
    })
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [ready, bad]
    store.loaded = true

    const wrapper = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const cards = wrapper.findAll('[data-edu-snapshot]')
    const badCard = cards.find((card) => card.text().includes('不可用快照'))
    expect(badCard?.attributes('disabled')).toBeDefined()

    await badCard?.trigger('click')
    expect(store.currentDataset?.id).toBe('ds-ready')
    expect(wrapper.find('[data-edu-dataset-detail]').text()).toContain('可用快照')
  })
})
