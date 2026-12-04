/**
 * Task 12 · 教育科研 UI 收口单测。
 *
 * 锁住三条纪律：
 *   1. 前端教育科研界面不得出现「演示 / 模拟 / 非生产」等 mock 字样，
 *      provenance 只在数据层 / 文档中保留；
 *   2. 研究数据集可从 UI 新建快照：只提交名称 / 时间窗 / 可选年级，
 *      不上传聚合，成功后重拉列表并选中刚创建的 ready 快照；
 *   3. 分析结果 `status === 'ok'` 时才可「保存为发现」，且携带真实字段；
 *      insufficient / 无结果不出现该动作。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const io = vi.hoisted(() => ({
  createDataset: vi.fn(),
  createFinding: vi.fn(),
  listDatasets: vi.fn(),
  listAnalyses: vi.fn(),
  listFindings: vi.fn(),
  listPacks: vi.fn(),
  postChatMessage: vi.fn(),
}))

vi.mock('@/features/research-workspace/api/education', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/research-workspace/api/education')>()
  return {
    ...actual,
    createDataset: io.createDataset,
    createFinding: io.createFinding,
    listDatasets: io.listDatasets,
    listAnalyses: io.listAnalyses,
    listFindings: io.listFindings,
    listPacks: io.listPacks,
  }
})

vi.mock('@/features/research-workspace/api/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/research-workspace/api/agent')>()
  return { ...actual, postChatMessage: io.postChatMessage }
})

import { RvApiError, mapResearchError } from '@/features/research-workspace/api/client'
import { useEducationStore } from '@/features/research-workspace/stores/education'
import EducationSidebar from '@/features/research-workspace/education/EducationSidebar.vue'
import EducationOverview from '@/features/research-workspace/education/EducationOverview.vue'
import DatasetView from '@/features/research-workspace/education/DatasetView.vue'
import AnalysisView from '@/features/research-workspace/education/AnalysisView.vue'
import FindingsView from '@/features/research-workspace/education/FindingsView.vue'
import type {
  EduAnalysis,
  EduDataset,
  EduEvidenceRef,
  EduFinding,
} from '@/features/research-workspace/api/types'

function makeDataset(overrides: Partial<EduDataset> = {}): EduDataset {
  return {
    id: 'ds-1',
    project_id: 'p1',
    name: '天津高二学情快照',
    source: 'student_learning',
    window_start: '2026-09-01T00:00:00+00:00',
    window_end: '2026-11-01T00:00:00+00:00',
    sample_size: 412,
    record_count: 980,
    kps_count: 12,
    variables: [],
    aggregates: { kps: [], errors: [], gaps: [], trend: {} },
    version: 'v1',
    status: 'ready',
    created_at: '2026-11-02T00:00:00+00:00',
    updated_at: '2026-11-02T00:00:00+00:00',
    ...overrides,
  }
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
      summary: '3 个知识点样本充足，最薄弱的是解析几何（掌握度 0.38，样本 1268）。',
      series: [{ code: 'GEO-01', name: '解析几何', mastery: 0.38, n: 1268 }],
      findings: ['解析几何：掌握度 0.38'],
      limitations: ['本分析基于聚合数据的相关性观察，不构成因果结论。'],
    },
    status: 'ok',
    created_at: '2026-12-03T00:00:00+00:00',
    ...overrides,
  }
}

function makeFinding(overrides: Partial<EduFinding> = {}): EduFinding {
  return {
    id: 'finding-1',
    project_id: 'p1',
    analysis_id: 'analysis-1',
    title: '掌握度 · 天津高二学情快照',
    claim: '分析摘要',
    evidence: [{ dataset_id: 'ds-1', sample_size: 412, kind: 'mastery' }],
    applicability: '天津高二学情快照 · 2026-09-01—2026-11-01',
    suggestions: [],
    limitations: [],
    status: 'draft',
    created_at: '2026-12-03T00:00:00+00:00',
    updated_at: '2026-12-03T00:00:00+00:00',
    ...overrides,
  }
}

function freshPinia() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return pinia
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

beforeEach(() => {
  for (const fn of Object.values(io)) fn.mockReset()
  freshPinia()
})

/* ───────────────────────── A · 不出现 mock / demo 字样 ───────────────────────── */

const FORBIDDEN_UI_TEXT = /演示|模拟|非生产/

function collectVueFiles(dir: string): string[] {
  const out: string[] = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) out.push(...collectVueFiles(full))
    else if (name.endsWith('.vue')) out.push(full)
  }
  return out
}

describe('教育科研 UI · 不出现演示 / 模拟 / 非生产字样', () => {
  it('教育科研全部 .vue 源码不含 mock 文案', () => {
    const dir = join(
      process.cwd(),
      'src/features/research-workspace/education',
    )
    const files = collectVueFiles(dir)
    expect(files.length).toBeGreaterThan(0)
    for (const file of files) {
      const source = readFileSync(file, 'utf8')
      expect(source, file).not.toMatch(FORBIDDEN_UI_TEXT)
    }
  })

  it('demo_fixture 快照在侧栏 / 概览 / 数据集均显示中性来源文案', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset({ source: 'demo_fixture' })]
    store.loaded = true

    const sidebar = mount(EducationSidebar, {
      props: { active: 'overview' },
      global: { plugins: [pinia] },
    })
    expect(sidebar.text()).toContain('学生端匿名快照')
    expect(sidebar.text()).not.toMatch(FORBIDDEN_UI_TEXT)

    const overview = mount(EducationOverview, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()
    expect(overview.text()).toContain('学生端匿名聚合快照')
    expect(overview.text()).not.toMatch(FORBIDDEN_UI_TEXT)

    const datasets = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()
    expect(datasets.text()).toContain('数据来源：学生端匿名聚合')
    expect(datasets.text()).not.toMatch(FORBIDDEN_UI_TEXT)
  })
})

/* ───────────────────────── B · 新建快照 ───────────────────────── */

describe('DatasetView · 新建快照', () => {
  it('头部按钮打开表单，默认值正确；提交只发名称 / 时间窗并选中新建快照', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    const existing = makeDataset({ id: 'ds-old', name: '九月快照' })
    const created = makeDataset({
      id: 'ds-new',
      name: '2026 秋季学情快照',
      created_at: '2026-12-03T00:00:00+00:00',
      updated_at: '2026-12-03T00:00:00+00:00',
    })
    store.datasets = [existing]
    store.loaded = true

    io.createDataset.mockResolvedValue(created)
    io.listDatasets.mockResolvedValue([existing, created])

    const wrapper = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-test="new-snapshot"]').trigger('click')
    expect(wrapper.find('[data-test="snapshot-form"]').exists()).toBe(true)

    const name = wrapper.get('[data-test="snapshot-name"]').element as HTMLInputElement
    const start = wrapper.get('[data-test="snapshot-window-start"]').element as HTMLInputElement
    const end = wrapper.get('[data-test="snapshot-window-end"]').element as HTMLInputElement
    expect(name.value).toBe('2026 秋季学情快照')
    expect(start.value).toBe('2026-09-01')
    expect(end.value).toBe('2026-11-30')

    await wrapper.get('[data-test="snapshot-submit"]').trigger('submit')
    await flushPromises()
    await flushPromises()

    expect(io.createDataset).toHaveBeenCalledTimes(1)
    const [pid, input] = io.createDataset.mock.calls[0]
    expect(pid).toBe('p1')
    expect(input).toEqual({
      name: '2026 秋季学情快照',
      window_start: '2026-09-01',
      window_end: '2026-11-30',
    })
    expect(input).not.toHaveProperty('aggregates')
    expect(input).not.toHaveProperty('sample_size')
    expect(input).not.toHaveProperty('record_count')

    expect(io.listDatasets).toHaveBeenCalledWith('p1')
    expect(store.currentDataset?.id).toBe('ds-new')
    expect(wrapper.find('[data-test="snapshot-form"]').exists()).toBe(false)
  })

  it('空态同样提供新建快照入口', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = []
    store.loaded = true

    const wrapper = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
    expect(wrapper.find('[data-test="new-snapshot"]').exists()).toBe(true)

    await wrapper.get('[data-test="new-snapshot-empty"]').trigger('click')
    expect(wrapper.find('[data-test="snapshot-form"]').exists()).toBe(true)
  })

  it('创建失败时表单内显示错误并保留现场，不切整页错误卡', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true
    io.createDataset.mockRejectedValue(
      new RvApiError(mapResearchError({ code: 500, status: 500 })),
    )

    const wrapper = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-test="new-snapshot"]').trigger('click')
    await wrapper.get('[data-test="snapshot-submit"]').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-test="snapshot-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="snapshot-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="snapshot-error"]').text()).toContain('科研服务暂时不可用')
    expect(wrapper.find('[data-edu-error]').exists()).toBe(false)
    expect(store.error).toBeNull()
  })
})

/* ───────────────────────── C · 保存为发现 ───────────────────────── */

describe('AnalysisView · 保存为发现', () => {
  it('result.status=ok 时按钮携带真实字段调用 createFinding 并导航到成果', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    const dataset = makeDataset()
    const analysis = makeAnalysis()
    store.datasets = [dataset]
    store.analyses = [analysis]
    store.loaded = true
    io.createFinding.mockResolvedValue(makeFinding())

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const save = wrapper.get('[data-test="save-finding"]')
    expect(save.text()).toContain('保存为发现')
    await save.trigger('click')
    await flushPromises()

    expect(io.createFinding).toHaveBeenCalledTimes(1)
    expect(io.createFinding).toHaveBeenCalledWith('p1', {
      analysis_id: 'analysis-1',
      title: '掌握度 · 天津高二学情快照',
      claim: analysis.result.summary,
      // 证据同时带结构化字段与 FindingsView 可渲染的 analysis_id / metric / value。
      evidence: [
        {
          analysis_id: 'analysis-1',
          dataset_id: 'ds-1',
          sample_size: 412,
          kind: 'mastery',
          summary: analysis.result.summary,
          metric: 'sample_size',
          value: 412,
        },
        {
          analysis_id: 'analysis-1',
          dataset_id: 'ds-1',
          metric: 'dataset',
          value: '天津高二学情快照',
        },
      ],
      applicability: '天津高二学情快照 · 2026-09-01—2026-11-01',
      suggestions: analysis.result.findings,
      limitations: analysis.result.limitations,
    })
    expect(wrapper.emitted('navigate')?.[0]).toEqual(['findings'])
    expect(wrapper.find('[data-test="finding-saved"]').exists()).toBe(true)
  })

  it('保存的证据能在现有科研成果视图中真实渲染，而非退化成「证据引用」', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    const analysis = makeAnalysis()
    store.datasets = [makeDataset()]
    store.analyses = [analysis]
    store.loaded = true
    io.createFinding.mockResolvedValue(makeFinding())

    const analysisWrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()
    await analysisWrapper.get('[data-test="save-finding"]').trigger('click')
    await flushPromises()

    const input = io.createFinding.mock.calls[0][1] as {
      evidence: EduEvidenceRef[]
    }
    store.findings = [makeFinding({ evidence: input.evidence })]

    const findingsWrapper = mount(FindingsView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const detail = findingsWrapper.get('[data-test="finding-detail"]').text()
    expect(detail).toContain('sample_size')
    expect(detail).toContain('412')
    expect(detail).toContain('dataset')
    expect(detail).toContain('天津高二学情快照')
    expect(detail).not.toContain('证据引用')
  })

  it('分析数据集与当前选中数据集不同时，证据取分析自己的数据集而非当前快照', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    const current = makeDataset({
      id: 'ds-a',
      name: '当前快照 A',
      sample_size: 100,
      window_start: '2026-09-01T00:00:00+00:00',
      window_end: '2026-11-01T00:00:00+00:00',
    })
    const analysisDataset = makeDataset({
      id: 'ds-b',
      name: '历史快照 B',
      sample_size: 900,
      window_start: '2026-03-01T00:00:00+00:00',
      window_end: '2026-06-30T00:00:00+00:00',
      updated_at: '2026-11-01T00:00:00+00:00',
    })
    store.datasets = [current, analysisDataset]
    store.analyses = [makeAnalysis({ dataset_id: 'ds-b' })]
    store.loaded = true
    io.createFinding.mockResolvedValue(makeFinding())

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(store.currentDataset?.id).toBe('ds-a')

    await wrapper.get('[data-test="save-finding"]').trigger('click')
    await flushPromises()

    const input = io.createFinding.mock.calls[0][1] as {
      title: string
      evidence: EduEvidenceRef[]
      applicability: string
    }
    expect(input.title).toContain('历史快照 B')
    expect(input.evidence[0]).toMatchObject({
      analysis_id: 'analysis-1',
      dataset_id: 'ds-b',
      sample_size: 900,
      metric: 'sample_size',
      value: 900,
    })
    expect(input.evidence[0].sample_size).not.toBe(100)
    expect(input.applicability).toContain('历史快照 B')
    expect(input.applicability).toContain('2026-03-01—2026-06-30')
    expect(input.applicability).not.toContain('当前快照 A')
  })

  it('分析自己的数据集无法解析时不出现保存动作，绝不回落当前快照', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset({ id: 'ds-current', name: '当前快照' })]
    store.analyses = [makeAnalysis({ dataset_id: 'ds-missing' })]
    store.loaded = true

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="save-finding"]').exists()).toBe(false)
    expect(io.createFinding).not.toHaveBeenCalled()
  })

  it('保存中按钮禁用且不重复提交', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.analyses = [makeAnalysis()]
    store.loaded = true
    const pending = deferred<EduFinding>()
    io.createFinding.mockReturnValue(pending.promise)

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-test="save-finding"]').trigger('click')
    await flushPromises()

    const save = wrapper.get('[data-test="save-finding"]')
    expect(save.attributes('disabled')).toBeDefined()
    expect(save.text()).toContain('保存中')

    await save.trigger('click')
    expect(io.createFinding).toHaveBeenCalledTimes(1)

    pending.resolve(makeFinding())
    await flushPromises()
  })

  it('insufficient 结果不出现保存为发现动作', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.analyses = [
      makeAnalysis({
        status: 'insufficient',
        result: {
          kind: 'mastery',
          status: 'insufficient',
          summary: '输入数据为空或样本量不足，未形成可信分析结论。',
          series: [],
          findings: [],
          limitations: [],
        },
      }),
    ]
    store.loaded = true

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
    expect(wrapper.find('[data-test="save-finding"]').exists()).toBe(false)
  })

  it('没有分析结果时不出现保存为发现动作', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.analyses = []
    store.loaded = true

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="save-finding"]').exists()).toBe(false)
  })
})

/* ───────────────────────── D · insufficient 快照可见（I8） ───────────────────────── */

describe('DatasetView · insufficient 快照可见', () => {
  it('空项目新建快照返回 insufficient → 列表出现该快照 + 仅作记录说明', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = []
    store.loaded = true

    const created = makeDataset({
      id: 'ds-insufficient',
      name: '样本不足快照',
      status: 'insufficient',
      sample_size: 0,
      record_count: 0,
      kps_count: 0,
      aggregates: { kps: [], errors: [], gaps: [], trend: {} },
    })
    io.createDataset.mockResolvedValue(created)
    io.listDatasets.mockResolvedValue([created])

    const wrapper = mount(DatasetView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    // 空项目 → 空态；从空态打开新建面板。
    await wrapper.get('[data-test="new-snapshot-empty"]').trigger('click')
    await wrapper.get('[data-test="snapshot-name"]').setValue('样本不足快照')
    await wrapper.get('[data-test="snapshot-submit"]').trigger('submit')
    await flushPromises()
    await flushPromises()

    expect(io.createDataset).toHaveBeenCalledTimes(1)
    const rows = wrapper.findAll('[data-edu-snapshot]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('样本不足快照')
    expect(rows[0].text()).toContain('样本不足')
    expect(wrapper.find('[data-test="dataset-insufficient-detail"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('仅作记录')
    // 不得退化成「没有可用的匿名聚合快照」的整页空态（那会让用户重复创建）。
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(false)
  })
})

/* ───────────────────────── E · Findings 重试先恢复 datasets（I7） ───────────────────────── */

describe('FindingsView · 数据集失败后的重试出口', () => {
  it('重试先加载 datasets，再加载 findings/packs，不再永久停在 loading', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.loaded = false
    store.error = { code: 'E503', status: 503, message: '科研服务暂时不可用', retryable: true }

    io.listDatasets.mockResolvedValue([makeDataset()])
    io.listFindings.mockResolvedValue([makeFinding()])
    io.listPacks.mockResolvedValue([])

    const wrapper = mount(FindingsView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)

    await wrapper.get('[data-edu-error] button').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(io.listDatasets).toHaveBeenCalledWith('p1')
    expect(io.listFindings).toHaveBeenCalledWith('p1')
    expect(io.listPacks).toHaveBeenCalledWith('p1')
    expect(store.loaded).toBe(true)
    expect(store.error).toBeNull()
    expect(wrapper.find('[data-edu-error]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('正在读取科研成果')
    expect(wrapper.find('[data-test="finding-row"]').exists()).toBe(true)
  })
})
