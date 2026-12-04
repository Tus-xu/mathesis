/**
 * 教育科研 API（RV19 · Task 8）。
 *
 * 全部经 `api/client.ts` 的 `rwGet/rwPost`（8000 网关注入 HMAC，禁止直连 8300）。
 * 响应形状：
 *   - 列表 `{items: [...]}` → 解包成数组；
 *   - 创建 / 查询 / 审核 `{dataset|analysis|finding|pack: {...}}` → 解包成对象；
 *   - 发布 `{knowledge_doc_id, pack_id}`。
 *
 * 写操作只发送**允许客户端提供**的字段：数据集聚合由 8000 服务端快照提供，
 * 前端**绝不**上传 `aggregates/sample_size/record_count`（网关也会忽略）。
 */
import { newIdempotencyKey } from '@/api/idempotency'
import { rwGet, rwPost } from './client'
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
} from './types'

export async function listDatasets(projectId: string): Promise<EduDataset[]> {
  const r = await rwGet<{ items: EduDataset[] }>(`/projects/${projectId}/edu/datasets`)
  return r?.items ?? []
}

export async function createDataset(
  projectId: string,
  input: CreateDatasetInput,
): Promise<EduDataset> {
  // 显式白名单：只发网关采信的字段，杜绝聚合 / 样本量随请求上传。
  const body: Record<string, unknown> = {
    name: input.name,
    window_start: input.window_start,
    window_end: input.window_end,
  }
  if (input.grade != null) body.grade = input.grade
  const r = await rwPost<{ dataset: EduDataset }>(`/projects/${projectId}/edu/datasets`, body)
  return r.dataset
}

export async function listAnalyses(projectId: string): Promise<EduAnalysis[]> {
  const r = await rwGet<{ items: EduAnalysis[] }>(`/projects/${projectId}/edu/analyses`)
  return r?.items ?? []
}

export async function createAnalysis(
  projectId: string,
  input: CreateAnalysisInput,
): Promise<EduAnalysis> {
  const r = await rwPost<{ analysis: EduAnalysis }>(
    `/projects/${projectId}/edu/analyses`,
    input,
  )
  return r.analysis
}

export async function listFindings(projectId: string): Promise<EduFinding[]> {
  const r = await rwGet<{ items: EduFinding[] }>(`/projects/${projectId}/edu/findings`)
  return r?.items ?? []
}

export async function createFinding(
  projectId: string,
  input: CreateFindingInput,
): Promise<EduFinding> {
  const r = await rwPost<{ finding: EduFinding }>(
    `/projects/${projectId}/edu/findings`,
    input,
  )
  return r.finding
}

export async function listPacks(projectId: string): Promise<EduPack[]> {
  const r = await rwGet<{ items: EduPack[] }>(`/projects/${projectId}/edu/knowledge-packs`)
  return r?.items ?? []
}

export async function createPack(projectId: string, input: CreatePackInput): Promise<EduPack> {
  const r = await rwPost<{ pack: EduPack }>(
    `/projects/${projectId}/edu/knowledge-packs`,
    input,
  )
  return r.pack
}

export async function reviewPack(
  projectId: string,
  packId: string,
  input: ReviewPackInput,
): Promise<EduPack> {
  const r = await rwPost<{ pack: EduPack }>(
    `/projects/${projectId}/edu/knowledge-packs/${packId}/review`,
    input,
  )
  return r.pack
}

/**
 * 发布知识包：8000 网关先写知识库、再回调 8300，返回 `{knowledge_doc_id, pack_id}`。
 * body 只发幂等键（≥8 字符，同一意图重试复用由 UI 层决定；本函数每次调用生成新键）。
 */
export async function publishPack(
  projectId: string,
  packId: string,
): Promise<EduPackPublishResult> {
  return rwPost<EduPackPublishResult>(
    `/projects/${projectId}/edu/knowledge-packs/${packId}/publish`,
    { client_request_id: newIdempotencyKey() },
  )
}
