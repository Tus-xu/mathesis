/**
 * 完整学习旅程 API 封装（Task 7）
 *
 * 端点契约（docs/superpowers/plans/2026-12-03-ai-learning-journey.md）：
 *   GET  /journeys/{id}                      旅程公开快照（owner 校验）
 *   GET  /journeys/by-conversation/{cid}     会话下最新旅程
 *   POST /journeys/{id}/pause|resume|exit    显式暂停/恢复/退出
 *   POST /journeys/{id}/enter                记录进入课堂（classroom_ready→in_classroom）
 *   POST /journeys/{id}/classroom/retry      金标门失败后解绑课堂并回到 guided_completed
 *   POST /journeys/{id}/variant              针对性变式（响应永不含答案/解析）
 *   POST /journeys/{id}/attempts             服务端判答（client_attempt_id 幂等）
 *   GET  /journeys/{id}/report               真实学习报告
 *   POST /classroom/sessions (+journey_id)   准备个性化课堂
 *   POST /classroom/sessions/{id}/complete   服务端完成回执
 *
 * 纪律：变式 answer/answer_analysis 只存服务端；本模块只暴露公共字段，
 * 即使上游/历史 payload 混入答案也不进入前端状态。
 */
import { api } from './client'

/** 与后端 journey_practice_router._PUBLIC_VARIANT_FIELDS 保持一致的公共投影。 */
export const PUBLIC_VARIANT_FIELDS = [
  'question_text',
  'options',
  'difficulty',
  'verified',
  'source',
  'source_label',
  'image',
]

/** 剥掉答案/解析，只保留可展示字段；无题干返回 null（不渲染半成品卡）。 */
export function publicVariant(raw) {
  if (!raw || typeof raw !== 'object') return null
  const out = {}
  for (const key of PUBLIC_VARIANT_FIELDS) {
    if (raw[key] !== undefined && raw[key] !== null) out[key] = raw[key]
  }
  if (!out.question_text) return null
  if (!Array.isArray(out.options)) out.options = []
  if (Array.isArray(out.image)) {
    out.image = out.image.filter((item) => typeof item === 'string' && item.length > 0)
  } else {
    delete out.image
  }
  return out
}

export const journeyApi = {
  get: (journeyId) => api.get(`/journeys/${encodeURIComponent(journeyId)}`),
  byConversation: (conversationId) =>
    api.get(`/journeys/by-conversation/${encodeURIComponent(conversationId)}`),
  pause: (journeyId) => api.post(`/journeys/${encodeURIComponent(journeyId)}/pause`),
  resume: (journeyId) => api.post(`/journeys/${encodeURIComponent(journeyId)}/resume`),
  exit: (journeyId) => api.post(`/journeys/${encodeURIComponent(journeyId)}/exit`),
  enter: (journeyId) => api.post(`/journeys/${encodeURIComponent(journeyId)}/enter`),
  retryClassroom: (journeyId) =>
    api.post(`/journeys/${encodeURIComponent(journeyId)}/classroom/retry`),
  // 变式复用 smart_quiz 真实生成（模型+三闸），与出题链路同款长超时
  variant: (journeyId) =>
    api.post(`/journeys/${encodeURIComponent(journeyId)}/variant`, undefined, undefined, {
      timeout: 180000,
    }),
  attempt: (journeyId, payload) =>
    api.post(`/journeys/${encodeURIComponent(journeyId)}/attempts`, payload),
  report: (journeyId) => api.get(`/journeys/${encodeURIComponent(journeyId)}/report`),
  prepareClassroom: (journeyId) =>
    api.post('/classroom/sessions', {
      journey_id: journeyId,
      source_type: 'journey',
      slide_count: 8,
      mode: 'topic',
    }),
  completeClassroom: (sessionId) =>
    api.post(`/classroom/sessions/${encodeURIComponent(sessionId)}/complete`),
}
