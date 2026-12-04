/**
 * 教育科研 Agent 消息构造（Task 11）。
 *
 * 纪律：
 *  - 只拼接**聚合维度 / 样本量 / 聚合摘要**，绝不拼学生姓名、学号、手机号、
 *    user_id 或题干 / 答案原文；
 *  - 即使调用方误把 PII 放进了摘要，这里也做一层防御性清洗，确保送进对话通道的
 *    文本不携带身份信息（纵深防御，而不是唯一防线）；
 *  - 不新增 LLM 端点、不新建第二个 Agent：消息直接走现有
 *    `POST /projects/{id}/agent/chat`（Research Agent 对话）。
 */
import type { AgentPreset } from '../api/types'

export interface EducationAgentContext {
  /** 分析维度：gaps / mastery / errors / trend（或 aggregate）。 */
  kind: string
  /** 聚合样本量（N）。 */
  sampleSize: number
  /** 聚合摘要（不得含 PII；本函数仍会再清洗一次）。 */
  summary: string
  /** 触发的教育科研预设（决定意图句）。 */
  preset?: AgentPreset | string
}

/** 预设 → 意图句。只暴露中文产品语义，不回显 preset ID。 */
const PRESET_INTENT: Record<string, string> = {
  education_interpret: '解读当前教育分析',
  education_hypothesis: '基于当前教育分析提出可检验的教学假设',
  education_bias: '检查当前教育分析可能存在的偏差与局限',
}

/** `user_id=...` / `姓名=...` / `question_text=...` 一类键值对（含常见变体）。 */
const PII_KEY_RE =
  /(?:user[_ ]?id|student[_ ]?id|学号|姓名|手机号|电话|phone|question[_ ]?text|answer[_ ]?text|题干|答案)\s*[:=：]/gi

/** 中国大陆手机号（可带 +86 / 空格 / 连字符）。 */
const PHONE_RE = /(?:\+?86[\s-]?)?1[3-9]\d{9}\b/g

const SEGMENT_END_RE = /[;；,，\n]/

const HIDDEN = '[已隐藏]'

/**
 * 防御性清洗：去掉身份键值对（含带空格的值，直到下一个 PII 键 / 分隔符 / 结尾）
 * 与手机号。摘要本该只有聚合信息；这里是纵深防御，不是唯一防线。
 */
function scrub(text: string): string {
  let out = text.replace(PHONE_RE, HIDDEN)
  // 反复从最左侧的 PII 键开始，移除其值直到下一个 PII 键或分隔符。
  for (let guard = 0; guard < 50; guard += 1) {
    PII_KEY_RE.lastIndex = 0
    const m = PII_KEY_RE.exec(out)
    if (!m) break
    const valueStart = m.index + m[0].length
    const rest = out.slice(valueStart)
    const nextKey = rest.search(PII_KEY_RE)
    const segmentEnd = rest.search(SEGMENT_END_RE)
    let cut = rest.length
    if (nextKey >= 0) cut = Math.min(cut, nextKey)
    if (segmentEnd >= 0) cut = Math.min(cut, segmentEnd)
    out = `${out.slice(0, m.index)}${HIDDEN}${out.slice(valueStart + cut)}`
  }
  return out.trim()
}

/** 归一化样本量：非负整数；非法值按 0 处理（不臆造样本）。 */
function normalizeSampleSize(value: number): number {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.floor(n)
}

/**
 * 构造发给 Research Agent 对话通道的教育科研消息（聚合-only）。
 *
 * 例：`请解读当前教育分析。\n分析维度 kind=gaps\n样本量 N=412\n聚合摘要：…`
 */
export function educationAgentMessage(ctx: EducationAgentContext): string {
  const kind = scrub(String(ctx.kind ?? '').trim()) || 'aggregate'
  const summary = scrub(String(ctx.summary ?? ''))
  const n = normalizeSampleSize(ctx.sampleSize)
  const intent = PRESET_INTENT[String(ctx.preset ?? '')] || PRESET_INTENT.education_interpret

  return [
    `请${intent}。`,
    `分析维度 kind=${kind}`,
    `样本量 N=${n}`,
    `聚合摘要：${summary || '（未提供聚合摘要）'}`,
    '要求：只依据聚合数据讨论学情与教学建议；不要推断或引用任何学生个人身份、学号、手机号或作答原文。',
  ].join('\n')
}

/** 没有可整理发现时的诚实提示（同一对话通道，不伪造知识包）。 */
export const EDUCATION_PACK_NEEDS_FINDING =
  '当前项目还没有可整理为知识包的发现。请先在「科研成果」中从分析结果保存一个发现，再让我把它整理成知识包。'
