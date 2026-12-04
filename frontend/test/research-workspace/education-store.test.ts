/**
 * Task 8 · 教育科研前端 API client + store 单测。
 *
 * 锁住四条纪律：
 *   1. 列表响应 `{items}` 必须解包成数组；创建响应 `{dataset|analysis|finding|pack}` 解包成对象；
 *   2. `createDataset` **绝不**发送 aggregates / sample_size 等聚合字段（网关只采信窗口与年级，
 *      聚合由服务端快照提供）；发布只发 `{client_request_id}`（≥8 字符）；
 *   3. 数据集为空或全部 `insufficient` 时 store `insufficient=true`，**不填占位数字**；
 *   4. 错误经 `toRvError` 收敛为中文 `RvError`，不把裸错误码暴露给 UI。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const io = vi.hoisted(() => ({
  rwGet: vi.fn(),
  rwPost: vi.fn(),
}))

vi.mock('@/features/research-workspace/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/research-workspace/api/client')>()
  return { ...actual, rwGet: io.rwGet, rwPost: io.rwPost }
})

import { RvApiError, mapResearchError } from '@/features/research-workspace/api/client'
import { useEducationStore } from '@/features/research-workspace/stores/education'
import type { EduDataset, EduPack } from '@/features/research-workspace/api/types'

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
    variables: [{ name: 'kp_code', type: 'string', description: '知识点编码' }],
    aggregates: { kps: [], errors: [], gaps: [], trend: {} },
    version: 'v1',
    status: 'ready',
    created_at: '2026-11-02T00:00:00+00:00',
    updated_at: '2026-11-02T00:00:00+00:00',
    ...overrides,
  }
}

function makePack(overrides: Partial<EduPack> = {}): EduPack {
  return {
    id: 'pack-1',
    project_id: 'p1',
    finding_id: 'finding-1',
    title: '辅助角公式缺口',
    claim: '辅助角公式在 n=412 样本中缺口显著',
    evidence: [],
    applicability: '高一年级',
    suggestions: ['增加单调性变式训练'],
    limitations: ['仅覆盖本学期数据'],
    review_checks: {},
    status: 'approved',
    reviewer: '',
    knowledge_doc_id: null,
    created_at: '2026-11-02T00:00:00+00:00',
    updated_at: '2026-11-02T00:00:00+00:00',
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

beforeEach(() => {
  setActivePinia(createPinia())
  io.rwGet.mockReset()
  io.rwPost.mockReset()
})

describe('education store · 诚实空态', () => {
  it('空数据集 → insufficient=true，且不填占位数字', async () => {
    io.rwGet.mockResolvedValue({ items: [] })
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.datasets).toEqual([])
    expect(store.insufficient).toBe(true)
    expect(store.loading).toBe(false)
    expect(store.error).toBeNull()
  })

  it('全部数据集 insufficient → insufficient=true', async () => {
    io.rwGet.mockResolvedValue({
      items: [makeDataset({ id: 'ds-a', status: 'insufficient', sample_size: 0 }), makeDataset({ id: 'ds-b', status: 'insufficient' })],
    })
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.datasets).toHaveLength(2)
    expect(store.insufficient).toBe(true)
  })

  it('存在 ready 数据集 → insufficient=false，并解包 {items}', async () => {
    const ds = makeDataset()
    io.rwGet.mockResolvedValue({ items: [ds] })
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(io.rwGet).toHaveBeenCalledWith('/projects/p1/edu/datasets')
    expect(store.datasets).toEqual([ds])
    expect(store.insufficient).toBe(false)
    expect(store.currentDataset).toEqual(ds)
  })

  it('混合状态：最新快照 insufficient 时，currentDataset 仍取 ready 快照', async () => {
    const newestInsufficient = makeDataset({
      id: 'ds-new',
      status: 'insufficient',
      sample_size: 0,
      updated_at: '2026-12-02T00:00:00+00:00',
    })
    const olderReady = makeDataset({
      id: 'ds-ready',
      status: 'ready',
      sample_size: 412,
      updated_at: '2026-11-01T00:00:00+00:00',
    })
    io.rwGet.mockResolvedValue({ items: [newestInsufficient, olderReady] })
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.insufficient).toBe(false)
    expect(store.currentDataset?.id).toBe('ds-ready')
    expect(store.currentDataset?.status).toBe('ready')
  })

  it('全部 insufficient → currentDataset=null，insufficient=true', async () => {
    io.rwGet.mockResolvedValue({
      items: [
        makeDataset({ id: 'ds-a', status: 'insufficient' }),
        makeDataset({ id: 'ds-b', status: 'insufficient' }),
      ],
    })
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.currentDataset).toBeNull()
    expect(store.insufficient).toBe(true)
  })

  it('选中 ready 快照更新 currentDataset；选中 insufficient 不顶替 ready', async () => {
    io.rwGet.mockResolvedValue({
      items: [
        makeDataset({ id: 'ds-1', status: 'ready' }),
        makeDataset({ id: 'ds-2', status: 'ready' }),
        makeDataset({ id: 'ds-bad', status: 'insufficient' }),
      ],
    })
    const store = useEducationStore()
    await store.loadDatasets('p1')

    store.selectDataset('ds-2')
    expect(store.currentDataset?.id).toBe('ds-2')

    store.selectDataset('ds-bad')
    expect(store.currentDataset?.status).toBe('ready')
    expect(store.currentDataset?.id).not.toBe('ds-bad')
  })
})

describe('education store · 创建数据集', () => {
  it('不发送 aggregates，并更新 datasets 状态', async () => {
    const created = makeDataset({ id: 'ds-new' })
    io.rwPost.mockResolvedValue({ dataset: created })
    const store = useEducationStore()

    const result = await store.createDataset('p1', {
      name: '天津高一学情快照',
      window_start: '2026-09-01T00:00:00+00:00',
      window_end: '2026-11-01T00:00:00+00:00',
    })

    expect(result).toEqual(created)
    const [path, body] = io.rwPost.mock.calls[0]
    expect(path).toBe('/projects/p1/edu/datasets')
    expect(Object.keys(body as Record<string, unknown>).sort()).toEqual(['name', 'window_end', 'window_start'])
    expect(body).not.toHaveProperty('aggregates')
    expect(body).not.toHaveProperty('sample_size')
    expect(body).not.toHaveProperty('record_count')
    // 创建响应解包 {dataset}
    expect(store.datasets).toEqual([created])
    expect(store.insufficient).toBe(false)
  })
})

describe('education store · 列表解包', () => {
  it('analyses / findings / packs 各自解包 {items}', async () => {
    const analysis = {
      id: 'a1',
      project_id: 'p1',
      dataset_id: 'ds-1',
      kind: 'gaps',
      params: {},
      result: { kind: 'gaps', status: 'ok', summary: '缺口 0.31', series: [], findings: [], limitations: [] },
      status: 'ok',
      created_at: '2026-11-02T00:00:00+00:00',
    }
    io.rwGet
      .mockResolvedValueOnce({ items: [analysis] })
      .mockResolvedValueOnce({ items: [{ id: 'f1', title: '发现' }] })
      .mockResolvedValueOnce({ items: [makePack()] })
    const store = useEducationStore()

    await store.loadAnalyses('p1')
    await store.loadFindings('p1')
    await store.loadPacks('p1')

    expect(store.analyses).toEqual([analysis])
    expect(store.findings).toEqual([{ id: 'f1', title: '发现' }])
    expect(store.packs).toHaveLength(1)
    expect(io.rwGet.mock.calls.map((c) => c[0])).toEqual([
      '/projects/p1/edu/analyses',
      '/projects/p1/edu/findings',
      '/projects/p1/edu/knowledge-packs',
    ])
  })
})

describe('education store · 错误映射', () => {
  it('403 映射为中文 RvError，loading 复位', async () => {
    io.rwGet.mockRejectedValue(new RvApiError(mapResearchError({ code: 403, status: 403 })))
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.loading).toBe(false)
    expect(store.error).not.toBeNull()
    expect(store.error?.status).toBe(403)
    expect(store.error?.message).toBe('你没有该项目的访问权限。')
    expect(store.datasets).toEqual([])
  })

  it('未知异常也收敛为中文兜底文案', async () => {
    io.rwGet.mockRejectedValue(new Error('boom'))
    const store = useEducationStore()

    await store.loadDatasets('p1')

    // 裸异常（无 code/status，如网络失败）→ 教育科研中性兜底，不透出 stack 或论文措辞。
    expect(store.error?.message).toBe('科研服务暂时不可用，请稍后重试。')
    expect(store.error?.retryable).toBe(true)
  })

  it('加载失败且 datasets 为空 → insufficient=false（错误不等于「样本不足」）', async () => {
    io.rwGet.mockRejectedValue(new RvApiError(mapResearchError({ code: 500, status: 500 })))
    const store = useEducationStore()

    expect(store.insufficient).toBe(false) // 初始未加载
    await store.loadDatasets('p1')

    expect(store.datasets).toEqual([])
    expect(store.error).not.toBeNull()
    expect(store.insufficient).toBe(false)
    expect(store.loaded).toBe(false)
  })
})

describe('education store · 项目切换与迟到响应', () => {
  it('A 项目响应迟到 → 不覆盖 B 项目状态', async () => {
    const a = deferred<{ items: EduDataset[] }>()
    const b = deferred<{ items: EduDataset[] }>()
    io.rwGet.mockImplementationOnce(() => a.promise).mockImplementationOnce(() => b.promise)
    const store = useEducationStore()

    const loadA = store.loadDatasets('A')
    const loadB = store.loadDatasets('B')
    // 切到 B 时先清空 A 的状态。
    expect(store.datasets).toEqual([])

    b.resolve({ items: [makeDataset({ id: 'ds-b', project_id: 'B' })] })
    await loadB
    a.resolve({ items: [makeDataset({ id: 'ds-a', project_id: 'A' })] })
    await loadA

    expect(store.datasets).toEqual([makeDataset({ id: 'ds-b', project_id: 'B' })])
    expect(store.error).toBeNull()
  })

  it('切换项目会清空旧项目的 analyses / findings / packs', async () => {
    io.rwGet
      .mockResolvedValueOnce({ items: [makeDataset()] })
      .mockResolvedValueOnce({ items: [{ id: 'a-1', project_id: 'A' }] })
      .mockResolvedValueOnce({ items: [] })
    const store = useEducationStore()

    await store.loadDatasets('A')
    await store.loadAnalyses('A')
    expect(store.datasets).toHaveLength(1)
    expect(store.analyses).toHaveLength(1)

    await store.loadDatasets('B')

    expect(store.datasets).toEqual([])
    expect(store.analyses).toEqual([])
    expect(store.findings).toEqual([])
    expect(store.packs).toEqual([])
  })
})

describe('education store · 审核与发布', () => {
  it('reviewPack 解包 {pack} 并就地更新', async () => {
    const reviewed = makePack({ status: 'approved', reviewer: '教研组' })
    io.rwPost.mockResolvedValue({ pack: reviewed })
    const store = useEducationStore()
    store.packs = [makePack({ status: 'review' })]

    const result = await store.reviewPack('p1', 'pack-1', {
      checks: { authenticity: true, math_correctness: true, applicability: true },
      decision: 'approve',
    })

    expect(result).toEqual(reviewed)
    const [path, body] = io.rwPost.mock.calls[0]
    expect(path).toBe('/projects/p1/edu/knowledge-packs/pack-1/review')
    expect(body).toMatchObject({
      decision: 'approve',
      checks: { authenticity: true, math_correctness: true, applicability: true },
    })
    expect(store.packs[0]).toEqual(reviewed)
  })

  it('publishPack 只发 ≥8 字符 client_request_id，并记录 knowledge_doc_id', async () => {
    io.rwPost.mockResolvedValue({ knowledge_doc_id: 'kd-1', pack_id: 'pack-1' })
    const store = useEducationStore()
    store.packs = [makePack()]

    const result = await store.publishPack('p1', 'pack-1')

    expect(result).toEqual({ knowledge_doc_id: 'kd-1', pack_id: 'pack-1' })
    const [path, body] = io.rwPost.mock.calls[0]
    expect(path).toBe('/projects/p1/edu/knowledge-packs/pack-1/publish')
    expect(Object.keys(body as Record<string, unknown>)).toEqual(['client_request_id'])
    const key = (body as { client_request_id: string }).client_request_id
    expect(typeof key).toBe('string')
    expect(key.length).toBeGreaterThanOrEqual(8)
    expect(store.packs[0].knowledge_doc_id).toBe('kd-1')
    expect(store.packs[0].status).toBe('published')
  })

  it('publishPack 409 → 先重拉 packs 再报错（UI 看到权威状态）', async () => {
    io.rwPost.mockRejectedValue(new RvApiError(mapResearchError({ code: 409, status: 409 })))
    io.rwGet.mockResolvedValue({ items: [makePack({ status: 'published', knowledge_doc_id: 'kd-canonical' })] })
    const store = useEducationStore()
    store.packs = [makePack({ status: 'approved' })]

    const result = await store.publishPack('p1', 'pack-1')

    expect(result).toBeNull()
    expect(io.rwGet).toHaveBeenCalledWith('/projects/p1/edu/knowledge-packs')
    expect(store.packs).toHaveLength(1)
    expect(store.packs[0].status).toBe('published')
    expect(store.packs[0].knowledge_doc_id).toBe('kd-canonical')
    expect(store.error?.status).toBe(409)
  })
})

describe('education store · 教育科研错误文案（I9）', () => {
  function apiError(code: string | number, status: number, detail: string): RvApiError {
    return new RvApiError({ ...mapResearchError({ code, status }), detail })
  }

  it('PACK_NOT_APPROVED 409 → 展示后端原因，而不是「文件已在别处修改」', async () => {
    io.rwPost.mockRejectedValue(
      apiError('PACK_NOT_APPROVED', 409, "知识包必须审核通过（approved）后才能发布，当前状态：'draft'"),
    )
    io.rwGet.mockResolvedValue({ items: [] })
    const store = useEducationStore()
    store.packs = [makePack({ status: 'approved' })]

    await store.publishPack('p1', 'pack-1')

    expect(store.error?.message).toContain('审核通过')
    expect(store.error?.message).not.toContain('文件已在别处修改')
  })

  it('KB_PUBLISH_FAILED 503 → 展示知识库写入失败，而不是「你的论文已保存」', async () => {
    io.rwPost.mockRejectedValue(
      apiError('KB_PUBLISH_FAILED', 503, '知识库写入失败，请稍后重试'),
    )
    const store = useEducationStore()
    store.packs = [makePack({ status: 'approved' })]

    await store.publishPack('p1', 'pack-1')

    expect(store.error?.message).toContain('知识库写入失败')
    expect(store.error?.message).not.toContain('论文已保存')
  })

  it('feature-off 404 → 展示「教育科研功能未启用」，而不是泛化的「内容不存在」', async () => {
    io.rwGet.mockRejectedValue(apiError('NOT_FOUND', 404, '教育科研功能未启用'))
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.error?.message).toBe('教育科研功能未启用')
  })

  it('无 code 的 5xx → 中性教育科研文案', async () => {
    io.rwGet.mockRejectedValue(new RvApiError(mapResearchError({ code: 500, status: 500 })))
    const store = useEducationStore()

    await store.loadDatasets('p1')

    expect(store.error?.message).toBe('科研服务暂时不可用，请稍后重试。')
  })
})

describe('education store · 写响应在项目切换后丢弃（I6）', () => {
  async function switchTo(store: ReturnType<typeof useEducationStore>, pid: string) {
    io.rwGet.mockResolvedValue({ items: [] })
    await store.loadDatasets(pid)
  }

  it('createDataset 迟到响应不写入新项目', async () => {
    const write = deferred<{ dataset: EduDataset }>()
    io.rwPost.mockReturnValue(write.promise)
    const store = useEducationStore()
    await switchTo(store, 'p1')

    const pending = store.createDataset('p1', {
      name: '快照',
      window_start: '2026-09-01T00:00:00+00:00',
      window_end: '2026-11-01T00:00:00+00:00',
    })
    await switchTo(store, 'p2')

    write.resolve({ dataset: makeDataset({ id: 'ds-p1', project_id: 'p1' }) })

    expect(await pending).toBeNull()
    expect(store.activeProjectId).toBe('p2')
    expect(store.datasets).toEqual([])
  })

  it('runAnalysis 迟到响应不写入新项目', async () => {
    const write = deferred<{ analysis: unknown }>()
    io.rwPost.mockReturnValue(write.promise)
    const store = useEducationStore()
    await switchTo(store, 'p1')

    const pending = store.runAnalysis('p1', { dataset_id: 'ds-1', kind: 'mastery' })
    await switchTo(store, 'p2')

    write.resolve({
      analysis: {
        id: 'a-p1',
        project_id: 'p1',
        dataset_id: 'ds-1',
        kind: 'mastery',
        params: {},
        result: {},
        status: 'ok',
        created_at: '',
      },
    })

    expect(await pending).toBeNull()
    expect(store.analyses).toEqual([])
  })

  it('createFinding 迟到响应不写入新项目', async () => {
    const write = deferred<{ finding: unknown }>()
    io.rwPost.mockReturnValue(write.promise)
    const store = useEducationStore()
    await switchTo(store, 'p1')

    const pending = store.createFinding('p1', {
      analysis_id: 'a-1',
      title: '发现',
      claim: '结论',
      evidence: [],
      applicability: '',
      suggestions: [],
      limitations: [],
    })
    await switchTo(store, 'p2')

    write.resolve({ finding: { id: 'f-p1', project_id: 'p1' } })

    expect(await pending).toBeNull()
    expect(store.findings).toEqual([])
  })

  it('createPack 迟到响应不写入新项目', async () => {
    const write = deferred<{ pack: EduPack }>()
    io.rwPost.mockReturnValue(write.promise)
    const store = useEducationStore()
    await switchTo(store, 'p1')

    const pending = store.createPack('p1', {
      finding_id: 'f-1',
      title: '包',
      claim: '结论',
      evidence: [],
      applicability: '',
      suggestions: [],
      limitations: [],
    })
    await switchTo(store, 'p2')

    write.resolve({ pack: makePack({ id: 'pack-p1', project_id: 'p1' }) })

    expect(await pending).toBeNull()
    expect(store.packs).toEqual([])
  })

  it('reviewPack 迟到响应不写入新项目', async () => {
    const write = deferred<{ pack: EduPack }>()
    io.rwPost.mockReturnValue(write.promise)
    const store = useEducationStore()
    await switchTo(store, 'p1')
    store.packs = [makePack()]

    const pending = store.reviewPack('p1', 'pack-1', {
      checks: { authenticity: true, math_correctness: true, applicability: true },
      decision: 'approve',
    })
    await switchTo(store, 'p2')

    write.resolve({ pack: makePack({ id: 'pack-1', status: 'approved' }) })

    expect(await pending).toBeNull()
    expect(store.packs).toEqual([])
  })

  it('publishPack 409 恢复不再把 activeProjectId 翻回旧项目', async () => {
    let rejectWrite!: (e: unknown) => void
    io.rwPost.mockReturnValue(
      new Promise((_, reject) => {
        rejectWrite = reject
      }),
    )
    const store = useEducationStore()
    await switchTo(store, 'p1')
    store.packs = [makePack({ status: 'approved' })]

    const pending = store.publishPack('p1', 'pack-1')
    await switchTo(store, 'p2')

    rejectWrite(new RvApiError(mapResearchError({ code: 409, status: 409 })))
    const result = await pending

    expect(result).toBeNull()
    expect(store.activeProjectId).toBe('p2')
    expect(store.error).toBeNull()
    // 409 恢复只允许重拉当前项目；旧项目的 packs 列表绝不能回来。
    expect(io.rwGet.mock.calls.some((c) => String(c[0]).includes('knowledge-packs'))).toBe(false)
  })
})
