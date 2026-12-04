/**
 * Task 10 · 教育科研「数据分析 / 科研成果」单测。
 *
 * 锁住的纪律：
 *   1. 图表只吃 `analysis.result.series` 的真实形状（gaps / mastery / errors / trend），
 *      不补默认数值；
 *   2. 错误先于 insufficient / 空态；insufficient 不渲染空图；
 *   3. 「让 Agent 解读」复用既有会话通道 `postChatMessage`，消息只含聚合摘要与样本量；
 *   4. ReviewPanel 的发布门：仅当三项 check 全 true 且状态 approved 才允许 publish；
 *   5. ConsumptionPreview 只从 pack 字段派生，不编造消费数据。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const io = vi.hoisted(() => ({
  createAnalysis: vi.fn(),
  createPack: vi.fn(),
  publishPack: vi.fn(),
  reviewPack: vi.fn(),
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
    createAnalysis: io.createAnalysis,
    createPack: io.createPack,
    publishPack: io.publishPack,
    reviewPack: io.reviewPack,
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

import { chartPaletteFrom } from '@/composables/useEcharts'
import { useEducationStore } from '@/features/research-workspace/stores/education'
import AnalysisView from '@/features/research-workspace/education/AnalysisView.vue'
import FindingsView from '@/features/research-workspace/education/FindingsView.vue'
import MasteryBars from '@/features/research-workspace/education/components/MasteryBars.vue'
import ErrorDonut from '@/features/research-workspace/education/components/ErrorDonut.vue'
import TrendChart from '@/features/research-workspace/education/components/TrendChart.vue'
import GapList from '@/features/research-workspace/education/components/GapList.vue'
import ReviewPanel from '@/features/research-workspace/education/components/ReviewPanel.vue'
import ConsumptionPreview from '@/features/research-workspace/education/components/ConsumptionPreview.vue'
import type {
  EduAnalysis,
  EduDataset,
  EduFinding,
  EduPack,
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
      series: [
        { code: 'GEO-01', name: '解析几何', mastery: 0.38, n: 1268 },
        { code: 'FUNC-01', name: '函数', mastery: 0.62, n: 412 },
      ],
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
    title: '解析几何前置缺口与联立错误相关',
    claim: '在样本 412 人中，联立方程的前置掌握度与解析几何错误率同向变化。',
    evidence: [{ analysis_id: 'analysis-1', metric: 'gap', value: 0.31 }],
    applicability: '高二 · 解析几何单元 · 2026 秋季学期',
    suggestions: ['增加联立方程前置诊断', '把化简步骤拆成可观察小步'],
    limitations: ['描述性关联，不能解释因果'],
    status: 'review',
    created_at: '2026-12-03T00:00:00+00:00',
    updated_at: '2026-12-03T00:00:00+00:00',
    ...overrides,
  }
}

function makePack(overrides: Partial<EduPack> = {}): EduPack {
  return {
    id: 'pack-1',
    project_id: 'p1',
    finding_id: 'finding-1',
    title: '解析几何前置缺口知识包',
    claim: '联立方程前置掌握度不足会放大解析几何错误率。',
    evidence: [{ analysis_id: 'analysis-1', metric: 'gap', value: 0.31 }],
    applicability: '高二 · 解析几何单元 · 2026 秋季学期',
    suggestions: ['先做联立方程前置诊断', '把化简步骤拆成小步练习'],
    limitations: ['描述性关联，不能解释因果'],
    review_checks: { authenticity: true, math_correctness: true, applicability: true },
    status: 'review',
    reviewer: '',
    knowledge_doc_id: null,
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

beforeEach(() => {
  for (const fn of Object.values(io)) fn.mockReset()
  freshPinia()
})

/* ───────────────────────── ReviewPanel · 发布门 ───────────────────────── */

describe('ReviewPanel · 三项 checks 发布门', () => {
  it('任一 check 为 false 时发布禁用，点击也不会触发 publishPack', async () => {
    const pack = makePack({
      status: 'approved',
      review_checks: { authenticity: true, math_correctness: false, applicability: true },
    })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    const publish = wrapper.get('[data-test="publish"]')
    expect(publish.attributes('disabled')).toBeDefined()

    await publish.trigger('click')
    await flushPromises()

    expect(io.publishPack).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('数学正确性')
    expect(wrapper.text()).toContain('教学适用性')
    expect(wrapper.text()).toContain('真实性')
  })

  it('三项全 true 且状态 approved 时才 publish，并展示 knowledge_doc_id', async () => {
    const pack = makePack({ status: 'approved' })
    io.publishPack.mockResolvedValue({ knowledge_doc_id: 'doc-1', pack_id: 'pack-1' })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    const publish = wrapper.get('[data-test="publish"]')
    expect(publish.attributes('disabled')).toBeUndefined()

    await publish.trigger('click')
    await flushPromises()

    expect(io.publishPack).toHaveBeenCalledTimes(1)
    expect(io.publishPack).toHaveBeenCalledWith('p1', 'pack-1')
    expect(wrapper.text()).toContain('doc-1')
    expect(wrapper.text()).toContain('已发布')
  })

  it('通过审核调用 reviewPack(approve) 且携带三项 checks；审核通过后才解锁发布', async () => {
    const pack = makePack({ status: 'review' })
    io.reviewPack.mockImplementation(async (_projectId, _packId, input) => ({
      ...pack,
      status: 'approved',
      review_checks: { ...input.checks },
    }))
    io.publishPack.mockResolvedValue({ knowledge_doc_id: 'doc-2', pack_id: 'pack-1' })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    expect(wrapper.get('[data-test="publish"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-test="approve"]').trigger('click')
    await flushPromises()

    expect(io.reviewPack).toHaveBeenCalledWith('p1', 'pack-1', {
      checks: { authenticity: true, math_correctness: true, applicability: true },
      decision: 'approve',
    })
    expect(wrapper.get('[data-test="publish"]').attributes('disabled')).toBeUndefined()

    await wrapper.get('[data-test="publish"]').trigger('click')
    await flushPromises()
    expect(io.publishPack).toHaveBeenCalledTimes(1)
  })

  it('退回修改调用 reviewPack(reject)', async () => {
    const pack = makePack({ status: 'review' })
    io.reviewPack.mockResolvedValue({ ...pack, status: 'rejected' })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    await wrapper.get('[data-test="reject"]').trigger('click')
    await flushPromises()

    expect(io.reviewPack).toHaveBeenCalledTimes(1)
    expect(io.reviewPack.mock.calls[0][2]).toMatchObject({ decision: 'reject' })
    expect(wrapper.text()).toContain('已退回')
  })
})

/* ───────────────────────── AnalysisView · 运行与空态 ───────────────────────── */

describe('AnalysisView · 运行分析、错误优先与 Agent 解读', () => {
  it('按共享数据集与类型运行分析，渲染 mastery 序列', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true

    io.createAnalysis.mockResolvedValue(makeAnalysis())

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })

    await wrapper.get('[data-test="run-analysis"]').trigger('click')
    await flushPromises()

    expect(io.createAnalysis).toHaveBeenCalledWith(
      'p1',
      expect.objectContaining({ dataset_id: 'ds-1', kind: 'mastery' }),
    )
    expect(wrapper.find('[data-test="mastery-bars"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('解析几何')
    // 真实摘要与局限，不补默认值
    expect(wrapper.text()).toContain('0.38')
    expect(wrapper.text()).toContain('不构成因果结论')
  })

  it('分析结果 insufficient 时显示样本不足空态，不渲染空图', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true

    io.createAnalysis.mockResolvedValue(
      makeAnalysis({
        status: 'insufficient',
        result: {
          kind: 'mastery',
          status: 'insufficient',
          summary: '输入数据为空或样本量不足，未形成可信分析结论。',
          series: [],
          findings: [],
          limitations: ['输入数据为空或条目样本量不足（n<30 / count<30），不输出结论。'],
        },
      }),
    )

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })

    await wrapper.get('[data-test="run-analysis"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
    expect(wrapper.text()).toContain('样本不足')
    expect(wrapper.find('[data-test="mastery-bars"]').exists()).toBe(false)
  })

  it('切换到错因分布时渲染 ErrorDonut', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true

    io.createAnalysis.mockResolvedValue(
      makeAnalysis({
        kind: 'errors',
        result: {
          kind: 'errors',
          status: 'ok',
          summary: '2 类错误样本充足。',
          series: [
            { type: '概念理解', count: 1457, percentage: 34.0 },
            { type: '公式记忆', count: 943, percentage: 22.0 },
          ],
          findings: [],
          limitations: [],
        },
      }),
    )

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })

    await wrapper.get('[data-test="kind-errors"]').trigger('click')
    await wrapper.get('[data-test="run-analysis"]').trigger('click')
    await flushPromises()

    expect(io.createAnalysis.mock.calls[0][1]).toMatchObject({ kind: 'errors' })
    expect(wrapper.find('[data-test="error-donut"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('概念理解')
  })

  it('insufficient（无 ready 快照）时不提供运行入口，也不发分析请求', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = []
    store.loaded = true

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="run-analysis"]').exists()).toBe(false)
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
    expect(io.createAnalysis).not.toHaveBeenCalled()
  })

  it('分析结果按自身 dataset_id 标注数据集与样本量，不冒用当前数据集', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    const currentDataset = makeDataset({
      id: 'ds-a',
      name: '当前快照 A',
      sample_size: 100,
      updated_at: '2026-11-20T00:00:00+00:00',
    })
    const analysisDataset = makeDataset({
      id: 'ds-b',
      name: '历史快照 B',
      sample_size: 900,
      updated_at: '2026-11-01T00:00:00+00:00',
    })
    store.datasets = [currentDataset, analysisDataset]
    store.loaded = true
    store.analyses = [makeAnalysis({ dataset_id: 'ds-b' })]

    io.postChatMessage.mockResolvedValue({
      session_id: 's-1',
      reply: { id: 'm-1', role: 'assistant', text: '解读如下。' },
      timeline: [],
    })

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    // currentDataset 仍是 A，但结果 / 历史必须按 analysis.dataset_id = B 显示。
    expect(store.currentDataset?.id).toBe('ds-a')
    expect(wrapper.get('[data-test="result-dataset"]').text()).toContain('历史快照 B')
    expect(wrapper.get('[data-test="history-dataset"]').text()).toContain('历史快照 B')

    await wrapper.get('[data-test="interpret"]').trigger('click')
    await flushPromises()

    const message = io.postChatMessage.mock.calls[0][1].message as string
    expect(message).toContain('历史快照 B')
    expect(message).toContain('N=900')
    expect(message).not.toContain('当前快照 A')
    expect(message).not.toContain('N=100')
  })

  it('数据集加载失败后重试先恢复 datasets，再加载 analyses，不永久卡在 loading', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.loaded = false
    store.error = { code: 'E500', status: 500, message: 'AI 服务暂时不可用', retryable: true }

    io.listDatasets.mockResolvedValue([makeDataset()])
    io.listAnalyses.mockResolvedValue([])

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)

    await wrapper.get('[data-edu-error] button').trigger('click')
    await flushPromises()

    expect(io.listDatasets).toHaveBeenCalledWith('p1')
    expect(io.listAnalyses).toHaveBeenCalledWith('p1')
    expect(store.loaded).toBe(true)
    expect(store.error).toBeNull()
    expect(wrapper.find('[data-edu-error]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('正在读取研究数据')
    expect(wrapper.find('[data-test="run-analysis"]').exists()).toBe(true)
  })

  it('年级 / 时间筛选在 v1 禁用并明确标注未使用，不制造过滤假象', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.get('[data-test="grade-select"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="window-select"]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('v1 暂未使用年级 / 时间筛选')
  })

  it('错误先于 insufficient 空态渲染', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true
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
    store.error = { code: 'E500', status: 500, message: 'AI 服务暂时不可用', retryable: true }

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(false)
    expect(wrapper.text()).toContain('AI 服务暂时不可用')
  })

  it('让 Agent 解读复用 postChatMessage，消息只含类型、样本量与聚合摘要', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.datasets = [makeDataset()]
    store.loaded = true
    const analysis = makeAnalysis()
    store.analyses = [analysis]

    io.postChatMessage.mockResolvedValue({
      session_id: 's-1',
      reply: { id: 'm-1', role: 'assistant', text: '解读如下。' },
      timeline: [],
    })

    const wrapper = mount(AnalysisView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-test="interpret"]').trigger('click')
    await flushPromises()

    expect(io.postChatMessage).toHaveBeenCalledTimes(1)
    const message = io.postChatMessage.mock.calls[0][1].message as string
    expect(message).toContain('mastery')
    expect(message).toContain('412')
    expect(message).toContain(analysis.result.summary)
    // 不得把学生标识 / 原文塞进消息
    expect(message).not.toContain('student_id')
    expect(message).not.toContain('学号')
  })
})

/* ───────────────────────── FindingsView · 成果与消费 ───────────────────────── */

describe('FindingsView · 发现、知识包与消费预览', () => {
  it('列出发现与知识包，整理知识包调用 createPack 并进入审核与消费预览', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.loaded = true
    store.findings = [makeFinding({ status: 'draft' })]
    store.packs = []

    const created = makePack({ status: 'draft', knowledge_doc_id: null })
    io.createPack.mockResolvedValue(created)

    const wrapper = mount(FindingsView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('解析几何前置缺口与联立错误相关')

    await wrapper.get('[data-test="create-pack"]').trigger('click')
    await flushPromises()

    expect(io.createPack).toHaveBeenCalledWith('p1', {
      finding_id: 'finding-1',
      title: '解析几何前置缺口与联立错误相关',
      claim: '在样本 412 人中，联立方程的前置掌握度与解析几何错误率同向变化。',
      evidence: [{ analysis_id: 'analysis-1', metric: 'gap', value: 0.31 }],
      applicability: '高二 · 解析几何单元 · 2026 秋季学期',
      suggestions: ['增加联立方程前置诊断', '把化简步骤拆成可观察小步'],
      limitations: ['描述性关联，不能解释因果'],
    })

    expect(store.packs.some((p) => p.id === 'pack-1')).toBe(true)
    expect(wrapper.find('[data-test="review-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="consumption-preview"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('学生知识卡')
    expect(wrapper.text()).toContain('教师备课参考')
  })

  it('空态：无发现也无知识包时诚实空态并引导去分析', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.loaded = true
    store.findings = []
    store.packs = []

    const wrapper = mount(FindingsView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
    expect(wrapper.text()).toContain('还没有科研成果')
    expect(wrapper.find('[data-test="create-pack"]').exists()).toBe(false)
  })

  it('壳层重拉期间显示 loading，不提前闪「还没有科研成果」', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.loaded = true
    store.findings = []
    store.packs = []

    const wrapper = mount(FindingsView, {
      props: { projectId: 'p2', autoLoad: false, reloading: true },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('正在读取科研成果')
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(false)

    await wrapper.setProps({ reloading: false })
    expect(wrapper.find('[data-edu-empty]').exists()).toBe(true)
  })

  it('已选知识包后发生错误：错误卡优先，审核与消费预览不得同时出现', async () => {
    const pinia = freshPinia()
    const store = useEducationStore()
    store.loaded = true
    store.findings = [makeFinding()]
    store.packs = [makePack()]

    const wrapper = mount(FindingsView, {
      props: { projectId: 'p1', autoLoad: false },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-test="pack-row"]').trigger('click')
    expect(wrapper.find('[data-test="review-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="consumption-preview"]').exists()).toBe(true)

    store.error = { code: 'E500', status: 500, message: 'AI 服务暂时不可用', retryable: true }
    await flushPromises()

    expect(wrapper.find('[data-edu-error]').exists()).toBe(true)
    expect(wrapper.find('[data-test="review-panel"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="consumption-preview"]').exists()).toBe(false)
  })
})

describe('ConsumptionPreview · 只从 pack 字段派生', () => {
  it('渲染学生知识卡与教师备课参考，不编造额外消费数据', () => {
    const pack = makePack({ status: 'published', knowledge_doc_id: 'doc-9' })
    const wrapper = mount(ConsumptionPreview, { props: { pack } })

    expect(wrapper.text()).toContain('学生知识卡')
    expect(wrapper.text()).toContain(pack.title)
    expect(wrapper.text()).toContain(pack.claim)
    expect(wrapper.text()).toContain('教师备课参考')
    expect(wrapper.text()).toContain(pack.applicability)
    expect(wrapper.text()).toContain(pack.suggestions[0])
    expect(wrapper.text()).toContain(pack.limitations[0])
    expect(wrapper.text()).toContain('doc-9')
    // 证据条数来自 pack.evidence.length，不是虚构指标
    expect(wrapper.text()).toContain('1 条证据')
  })
})

/* ───────────────────────── 图表组件 · 四种 series 形状 ───────────────────────── */

describe('图表组件 · 接受四类 series', () => {
  it('MasteryBars 渲染 mastery 序列', () => {
    const wrapper = mount(MasteryBars, {
      props: {
        series: [
          { code: 'GEO-01', name: '解析几何', mastery: 0.38, n: 1268 },
          { code: 'FUNC-01', name: '函数', mastery: 0.62, n: 412 },
        ],
      },
    })
    expect(wrapper.findAll('[data-test="mastery-row"]')).toHaveLength(2)
    expect(wrapper.text()).toContain('解析几何')
    expect(wrapper.text()).toContain('38%')
    expect(wrapper.text()).toContain('1,268')
  })

  it('ErrorDonut 渲染 errors 序列（ECharts 容器 + 可读图例）', () => {
    const wrapper = mount(ErrorDonut, {
      props: {
        series: [
          { type: '概念理解', count: 1457, percentage: 34.0 },
          { type: '公式记忆', count: 943, percentage: 22.0 },
        ],
      },
    })
    expect(wrapper.find('[data-test="error-donut"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('概念理解')
    expect(wrapper.text()).toContain('34%')
  })

  it('TrendChart 渲染 trend 序列，labels 来自 series[i].labels', () => {
    const wrapper = mount(TrendChart, {
      props: {
        series: [
          { name: '三角函数', values: [0.62, 0.54], labels: ['9/08', '9/15'] },
          { name: '导数', values: [0.35, 0.41], labels: ['9/08', '9/15'] },
        ],
      },
    })
    expect(wrapper.find('[data-test="trend-chart"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('三角函数')
    expect(wrapper.text()).toContain('导数')
  })

  it('GapList 渲染 gaps 序列', () => {
    const wrapper = mount(GapList, {
      props: {
        series: [{ from: '辅助角公式', to: '三角恒等变换', gap: 0.31, count: 412 }],
      },
    })
    expect(wrapper.findAll('[data-test="gap-row"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('辅助角公式')
    expect(wrapper.text()).toContain('三角恒等变换')
    expect(wrapper.text()).toContain('0.31')
    expect(wrapper.text()).toContain('412')
  })
})

describe('chartPaletteFrom · 从 data-research-app 读 --rw-*', () => {
  it('优先读取传入容器所在 research app 的 CSS 变量', () => {
    document.body.innerHTML = ''
    const app = document.createElement('div')
    app.setAttribute('data-research-app', '')
    app.style.setProperty('--rw-primary', '#123456')
    const child = document.createElement('div')
    app.appendChild(child)
    document.body.appendChild(app)

    const palette = chartPaletteFrom(child)
    expect(palette.primary).toBe('#123456')
    expect(palette.border).toBeTruthy()
  })
})

/* ───────────────────────── ReviewPanel · 审核人与反馈隔离（I5/M3/M4） ───────────────────────── */

describe('ReviewPanel · 审核人展示与跨包反馈', () => {
  const allTrue = { authenticity: true, math_correctness: true, applicability: true }

  it('已审核（approved）但没有显示名时显示「已记录」，绝不显示「未提交」', () => {
    const pack = makePack({ status: 'approved', reviewer: '', review_checks: allTrue })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    expect(wrapper.get('[data-test="reviewer"]').text()).toContain('已记录')
    expect(wrapper.get('[data-test="reviewer"]').text()).not.toContain('未提交')
  })

  it('审核人是 actor id 时展示短 id', () => {
    const actor = 'a1b2c3d4-0000-0000-0000-000000000000'
    const pack = makePack({ status: 'approved', reviewer: actor, review_checks: allTrue })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    expect(wrapper.get('[data-test="reviewer"]').text()).toContain('a1b2c3d4')
  })

  it('未审核的草稿仍显示「未提交」', () => {
    const pack = makePack({ status: 'draft', reviewer: '' })
    const pinia = freshPinia()
    useEducationStore().packs = [pack]

    const wrapper = mount(ReviewPanel, {
      props: { pack, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    expect(wrapper.get('[data-test="reviewer"]').text()).toContain('未提交')
  })

  it('切换知识包时清掉上一个包的发布反馈', async () => {
    const packA = makePack({ id: 'pack-a', status: 'approved', review_checks: allTrue })
    const packB = makePack({ id: 'pack-b', status: 'approved', review_checks: allTrue })
    io.publishPack.mockResolvedValue({ knowledge_doc_id: 'doc-a', pack_id: 'pack-a' })
    const pinia = freshPinia()
    useEducationStore().packs = [packA, packB]

    const wrapper = mount(ReviewPanel, {
      props: { pack: packA, projectId: 'p1' },
      global: { plugins: [pinia] },
    })

    await wrapper.get('[data-test="publish"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已发布到知识库')

    await wrapper.setProps({ pack: packB })
    await flushPromises()

    expect(wrapper.find('.rw-review__message').exists()).toBe(false)
  })
})
