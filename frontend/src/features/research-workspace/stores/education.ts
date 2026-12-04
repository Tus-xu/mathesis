/**
 * 教育科研 store（RV19 · Task 8）。
 *
 * Pinia setup 写法，与 `stores/project.ts` 一致：
 *   - 错误经 `toEducationError` 收敛为**中文人话** `RvError`（教育科研专属文案，
 *     不复用 READ/WRITE 的论文措辞），由视图渲染诚实空态；
 *   - `insufficient` 只在**成功加载后**为 true：数据集为空，或全部返回
 *     `status="insufficient"`；初始 / 加载失败**不得**读成「样本不足」；
 *     **禁止**用占位数字冒充样本 / 结论；
 *   - 切换项目时清空教育科研状态，并丢弃旧项目迟到的响应（防串项目覆盖）；
 *   - 写动作成功后**就地更新**本地状态，无需重拉列表；发布 409 时先重拉知识包，
 *     让 UI 看到服务端权威状态。
 */
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { toEducationError, type RvError } from '../api/client'
import {
  createAnalysis,
  createDataset as createDatasetApi,
  createFinding,
  createPack,
  listAnalyses,
  listDatasets,
  listFindings,
  listPacks,
  publishPack,
  reviewPack,
} from '../api/education'
import type {
  CreateAnalysisInput,
  CreateDatasetInput,
  CreateFindingInput,
  CreatePackInput,
  EduAnalysis,
  EduDataset,
  EduFinding,
  EduPack,
  EduPackPublishResult,
  ReviewPackInput,
} from '../api/types'

export const useEducationStore = defineStore('rw.education', () => {
  const datasets = ref<EduDataset[]>([])
  const analyses = ref<EduAnalysis[]>([])
  const findings = ref<EduFinding[]>([])
  const packs = ref<EduPack[]>([])

  const loading = ref(false)
  const error = ref<RvError | null>(null)
  /** 至少成功加载过一次数据集；初始 / 失败状态不得伪装成「数据不足」。 */
  const loaded = ref(false)
  /** 当前教育科研上下文所属项目；用于切项目清理与迟到响应丢弃。 */
  const activeProjectId = ref<string | null>(null)
  /** 用户明确选中的快照（仅 ready 快照可成为 currentDataset）。 */
  const selectedDatasetId = ref<string | null>(null)

  /** 可支撑研究的快照（`status === 'ready'`）。 */
  const readyDatasets = computed(() => datasets.value.filter((d) => d.status === 'ready'))

  /**
   * **全教育科研视图共享**的当前快照。
   *
   * 规则：优先用户选中的 ready 快照；否则取第一份 ready 快照；没有 ready 则为 null。
   * 绝不让 `insufficient` 快照成为统计 / Agent 上下文的数据来源 —— 否则 Overview
   * 会拿不可用快照算统计，而 Sidebar 同时又说「不作为研究依据」。
   */
  const currentDataset = computed<EduDataset | null>(() => {
    const selected = datasets.value.find((d) => d.id === selectedDatasetId.value)
    if (selected?.status === 'ready') return selected
    return readyDatasets.value[0] ?? null
  })

  /**
   * 数据是否不足以支撑任何结论：只有**成功加载**（`loaded && !error`）且
   * **没有任何 ready 快照**时为 true。混合状态（含 ready）不算样本不足。
   * 不在此处补任何默认数值。
   */
  const insufficient = computed(
    () => loaded.value && error.value === null && readyDatasets.value.length === 0,
  )

  /** 选中一份快照；非 ready 快照不会顶替 currentDataset（由 computed 兜底）。 */
  function selectDataset(id: string | null) {
    selectedDatasetId.value = id
  }

  /** 加载 / 新增后收敛选择：选中项失效时回落到第一份 ready 快照。 */
  function normalizeSelection() {
    const selected = datasets.value.find((d) => d.id === selectedDatasetId.value)
    if (!selected || selected.status !== 'ready') {
      selectedDatasetId.value = readyDatasets.value[0]?.id ?? null
    }
  }

  /** 切换到新项目：清空教育科研状态，避免 A 项目的图表出现在 B 项目里。 */
  function beginProject(projectId: string) {
    if (activeProjectId.value === projectId) return
    activeProjectId.value = projectId
    datasets.value = []
    analyses.value = []
    findings.value = []
    packs.value = []
    selectedDatasetId.value = null
    error.value = null
    loaded.value = false
  }

  /**
   * 响应回来时项目已切换 → 丢弃（防旧项目覆盖新项目状态）。
   *
   * 尚未绑定项目（`activeProjectId === null`）时视为「没有切换」：写动作可能在
   * `loadDatasets` 之前就发出，不能因此丢弃合法结果；一旦绑定到别的项目，
   * 迟到的读 / 写 / 409 恢复都不得再改当前项目状态。
   */
  function isStale(projectId: string): boolean {
    return activeProjectId.value !== null && activeProjectId.value !== projectId
  }

  async function loadDatasets(projectId: string): Promise<EduDataset[]> {
    beginProject(projectId)
    loading.value = true
    error.value = null
    try {
      const items = await listDatasets(projectId)
      if (isStale(projectId)) return []
      datasets.value = items
      normalizeSelection()
      loaded.value = true
      return items
    } catch (e) {
      if (!isStale(projectId)) {
        error.value = toEducationError(e)
        loaded.value = false
      }
      return []
    } finally {
      loading.value = false
    }
  }

  async function createDataset(
    projectId: string,
    input: CreateDatasetInput,
  ): Promise<EduDataset | null> {
    loading.value = true
    error.value = null
    try {
      const created = await createDatasetApi(projectId, input)
      // 写响应可能在用户切换到别的项目后才到；此时绝不写入旧项目的数据。
      if (isStale(projectId)) return null
      datasets.value = [...datasets.value, created]
      normalizeSelection()
      loaded.value = true
      return created
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadAnalyses(projectId: string): Promise<EduAnalysis[]> {
    beginProject(projectId)
    loading.value = true
    error.value = null
    try {
      const items = await listAnalyses(projectId)
      if (isStale(projectId)) return []
      analyses.value = items
      return items
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return []
    } finally {
      loading.value = false
    }
  }

  async function createAnalysisAction(
    projectId: string,
    input: CreateAnalysisInput,
  ): Promise<EduAnalysis | null> {
    loading.value = true
    error.value = null
    try {
      const created = await createAnalysis(projectId, input)
      if (isStale(projectId)) return null
      analyses.value = [...analyses.value, created]
      return created
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadFindings(projectId: string): Promise<EduFinding[]> {
    beginProject(projectId)
    loading.value = true
    error.value = null
    try {
      const items = await listFindings(projectId)
      if (isStale(projectId)) return []
      findings.value = items
      return items
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return []
    } finally {
      loading.value = false
    }
  }

  async function createFindingAction(
    projectId: string,
    input: CreateFindingInput,
  ): Promise<EduFinding | null> {
    loading.value = true
    error.value = null
    try {
      const created = await createFinding(projectId, input)
      if (isStale(projectId)) return null
      findings.value = [...findings.value, created]
      return created
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadPacks(projectId: string): Promise<EduPack[]> {
    beginProject(projectId)
    loading.value = true
    error.value = null
    try {
      const items = await listPacks(projectId)
      if (isStale(projectId)) return []
      packs.value = items
      return items
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return []
    } finally {
      loading.value = false
    }
  }

  async function createPackAction(
    projectId: string,
    input: CreatePackInput,
  ): Promise<EduPack | null> {
    loading.value = true
    error.value = null
    try {
      const created = await createPack(projectId, input)
      if (isStale(projectId)) return null
      packs.value = [...packs.value, created]
      return created
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  function replacePack(updated: EduPack) {
    const idx = packs.value.findIndex((p) => p.id === updated.id)
    if (idx < 0) {
      packs.value = [...packs.value, updated]
      return
    }
    const next = packs.value.slice()
    next[idx] = updated
    packs.value = next
  }

  async function reviewPackAction(
    projectId: string,
    packId: string,
    input: ReviewPackInput,
  ): Promise<EduPack | null> {
    loading.value = true
    error.value = null
    try {
      const updated = await reviewPack(projectId, packId, input)
      if (isStale(projectId)) return null
      replacePack(updated)
      return updated
    } catch (e) {
      if (!isStale(projectId)) error.value = toEducationError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function publishPackAction(
    projectId: string,
    packId: string,
  ): Promise<EduPackPublishResult | null> {
    loading.value = true
    error.value = null
    try {
      const result = await publishPack(projectId, packId)
      if (isStale(projectId)) return null
      // 发布成功 = 8000 已写知识库并回调 8300 标 published；就地反映真实结果。
      const idx = packs.value.findIndex((p) => p.id === packId)
      if (idx >= 0) {
        const next = packs.value.slice()
        next[idx] = { ...next[idx], knowledge_doc_id: result.knowledge_doc_id, status: 'published' }
        packs.value = next
      }
      return result
    } catch (e) {
      const rv = toEducationError(e)
      // 409 = 状态冲突（未审核通过 / 已在别处发布）：先重拉权威状态再报错。
      // 只在项目未切换时重拉 —— 否则 loadPacks(oldProjectId) 的 beginProject
      // 会把 activeProjectId 翻回旧项目并清掉新项目状态（final review I6）。
      if (rv.status === 409 && !isStale(projectId)) await loadPacks(projectId)
      if (isStale(projectId)) return null
      error.value = rv
      return null
    } finally {
      loading.value = false
    }
  }

  return {
    datasets,
    analyses,
    findings,
    packs,
    loading,
    error,
    loaded,
    activeProjectId,
    readyDatasets,
    currentDataset,
    selectedDatasetId,
    insufficient,
    selectDataset,
    loadDatasets,
    createDataset,
    loadAnalyses,
    createAnalysis: createAnalysisAction,
    /** `runAnalysis` 为 UI 语义别名（与 createAnalysis 完全同一条写链路）。 */
    runAnalysis: createAnalysisAction,
    loadFindings,
    createFinding: createFindingAction,
    loadPacks,
    createPack: createPackAction,
    reviewPack: reviewPackAction,
    publishPack: publishPackAction,
  }
})
