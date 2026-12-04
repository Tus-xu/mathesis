/**
 * 教育科研 store（RV19 · Task 8）。
 *
 * Pinia setup 写法，与 `stores/project.ts` 一致：
 *   - 错误经 `toRvError` 收敛为**中文人话** `RvError`，由视图渲染诚实空态；
 *   - `insufficient` 只表达「数据不足」：数据集为空，或全部返回 `status="insufficient"`；
 *     **禁止**用占位数字冒充样本 / 结论；
 *   - 写动作成功后**就地更新**本地状态，无需重拉列表。
 */
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { toRvError, type RvError } from '../api/client'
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

  /**
   * 数据是否不足以支撑任何结论。空列表与「全部 insufficient」都为 true；
   * 不在此处补任何默认数值（宪法：禁止占位数字）。
   */
  const insufficient = computed(
    () =>
      datasets.value.length === 0 ||
      datasets.value.every((d) => d.status === 'insufficient'),
  )

  async function loadDatasets(projectId: string): Promise<EduDataset[]> {
    loading.value = true
    error.value = null
    try {
      datasets.value = await listDatasets(projectId)
      return datasets.value
    } catch (e) {
      error.value = toRvError(e)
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
      datasets.value = [...datasets.value, created]
      return created
    } catch (e) {
      error.value = toRvError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadAnalyses(projectId: string): Promise<EduAnalysis[]> {
    loading.value = true
    error.value = null
    try {
      analyses.value = await listAnalyses(projectId)
      return analyses.value
    } catch (e) {
      error.value = toRvError(e)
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
      analyses.value = [...analyses.value, created]
      return created
    } catch (e) {
      error.value = toRvError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadFindings(projectId: string): Promise<EduFinding[]> {
    loading.value = true
    error.value = null
    try {
      findings.value = await listFindings(projectId)
      return findings.value
    } catch (e) {
      error.value = toRvError(e)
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
      findings.value = [...findings.value, created]
      return created
    } catch (e) {
      error.value = toRvError(e)
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadPacks(projectId: string): Promise<EduPack[]> {
    loading.value = true
    error.value = null
    try {
      packs.value = await listPacks(projectId)
      return packs.value
    } catch (e) {
      error.value = toRvError(e)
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
      packs.value = [...packs.value, created]
      return created
    } catch (e) {
      error.value = toRvError(e)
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
      replacePack(updated)
      return updated
    } catch (e) {
      error.value = toRvError(e)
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
      // 发布成功 = 8000 已写知识库并回调 8300 标 published；就地反映真实结果。
      const idx = packs.value.findIndex((p) => p.id === packId)
      if (idx >= 0) {
        const next = packs.value.slice()
        next[idx] = { ...next[idx], knowledge_doc_id: result.knowledge_doc_id, status: 'published' }
        packs.value = next
      }
      return result
    } catch (e) {
      error.value = toRvError(e)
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
    insufficient,
    loadDatasets,
    createDataset,
    loadAnalyses,
    createAnalysis: createAnalysisAction,
    loadFindings,
    createFinding: createFindingAction,
    loadPacks,
    createPack: createPackAction,
    reviewPack: reviewPackAction,
    publishPack: publishPackAction,
  }
})
