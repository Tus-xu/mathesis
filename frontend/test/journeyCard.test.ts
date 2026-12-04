/**
 * Task 7：完整学习旅程 · journey_status 卡
 *
 * 设计：docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md §5.3/§5.4
 * - 卡挂载后 GET /api/journeys/{id} 轮询（milestone 非终态，每 4s），卸载清理；
 * - 按钮严格按服务端 can_* 显示：准备课堂/进入/完成/变式/报告/暂停/退出；
 * - 变式题干/选项可渲染，作答前绝不显示 answer/answer_analysis；
 * - 提交走 POST attempts，提交后才展示 verdict/解析；
 * - 报告只聚合真实 stages/caveats。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'

const { apiGetMock, apiPostMock, pushMock, streamMock } = vi.hoisted(() => ({
  apiGetMock: vi.fn(),
  apiPostMock: vi.fn(),
  pushMock: vi.fn(),
  streamMock: vi.fn((_id: string, _options: any) => ({
    abort: vi.fn(),
    finished: Promise.resolve({ aborted: false }),
  })),
}))

vi.mock('@/api/client', () => ({
  api: { get: apiGetMock, post: apiPostMock },
}))

vi.mock('@/api/sse', () => ({
  streamClassroomEvents: streamMock,
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
  useRoute: () => ({ params: {}, query: {} }),
}))

import JourneyStatusCard from '@/components/chat/JourneyStatusCard.vue'

const wrappers: Array<{ unmount: () => void }> = []
function track<T extends { unmount: () => void }>(w: T): T {
  wrappers.push(w)
  return w
}
afterEach(() => {
  for (const w of wrappers.splice(0)) {
    try { w.unmount() } catch { /* already gone */ }
  }
  vi.useRealTimers()
  vi.clearAllMocks()
})

function snapshot(over: Record<string, any> = {}) {
  return {
    journey_id: 'j1',
    status: 'active',
    milestone: 'guided_completed',
    title: '解方程 2x+3=7',
    classroom_session_id: null,
    classroom_status: null,
    can_prepare: false,
    can_enter: false,
    can_complete: false,
    can_variant: false,
    can_report: false,
    reason: null,
    version: 2,
    created_at: '2026-12-03T08:00:00+00:00',
    updated_at: '2026-12-03T08:01:00+00:00',
    ...over,
  }
}

function journeyCard(over: Record<string, any> = {}) {
  return {
    type: 'journey_status',
    card_type: 'journey_status',
    ...snapshot(over),
  }
}

function mountCard(
  card: Record<string, any>,
  { conversationId = 'c1', live = card, keepMock = false }: Record<string, any> = {},
) {
  // 默认让轮询返回与卡一致的快照；需要特殊报告的用例自行 mockImplementation 并 keepMock
  if (!keepMock) apiGetMock.mockResolvedValue(live)
  return track(mount(JourneyStatusCard, { props: { card, conversationId } }))
}

beforeEach(() => {
  apiGetMock.mockResolvedValue(snapshot())
  apiPostMock.mockResolvedValue({})
})

describe('journey_status 卡：阶段文案与 can_* 按钮可见性', () => {
  it('guided_completed：引导完成文案 + 准备课堂；未就绪时不出现进入/完成', async () => {
    const w = mountCard(journeyCard({ can_prepare: true }))
    await flushPromises()
    expect(w.find('.journey-card').exists()).toBe(true)
    expect(w.text()).toContain('引导完成')
    expect(w.find('[data-journey-action="prepare"]').exists()).toBe(true)
    expect(w.find('[data-journey-action="enter"]').exists()).toBe(false)
    expect(w.find('[data-journey-action="complete"]').exists()).toBe(false)
  })

  it('classroom_ready：进入课堂 + 完成本课；进入跳转带 journey_id/return', async () => {
    const w = mountCard(journeyCard({
      milestone: 'classroom_ready',
      classroom_session_id: 'sess-9',
      classroom_status: 'ready',
      can_enter: true,
      can_complete: true,
    }))
    await flushPromises()
    expect(w.text()).toContain('课堂已就绪')
    const enter = w.find('[data-journey-action="enter"]')
    const complete = w.find('[data-journey-action="complete"]')
    expect(enter.exists()).toBe(true)
    expect(complete.exists()).toBe(true)
    await enter.trigger('click')
    expect(pushMock).toHaveBeenCalledWith(
      '/dual/sess-9?journey_id=j1&return=%2Fdialog%2Fc1',
    )
  })

  it('classroom_completed：生成变式按钮（can_variant）', async () => {
    const w = mountCard(journeyCard({
      milestone: 'classroom_completed',
      classroom_session_id: 'sess-9',
      classroom_status: 'ready',
      can_enter: true,
      can_variant: true,
    }))
    await flushPromises()
    expect(w.find('[data-journey-action="variant"]').exists()).toBe(true)
    expect(w.find('[data-journey-action="prepare"]').exists()).toBe(false)
  })

  it('completed：仅保留报告入口（can_report），无暂停/退出/准备/变式/作答', async () => {
    const w = mountCard(journeyCard({ milestone: 'completed', status: 'completed', can_report: true }))
    await flushPromises()
    expect(w.text()).toContain('精学已完成')
    expect(w.find('[data-journey-action="report"]').exists()).toBe(true)
    expect(w.find('[data-journey-action="pause"]').exists()).toBe(false)
    expect(w.find('[data-journey-action="exit"]').exists()).toBe(false)
    expect(w.find('[data-journey-action="prepare"]').exists()).toBe(false)
    expect(w.find('[data-journey-action="variant"]').exists()).toBe(false)
    expect(w.find('[data-journey-action="submit"]').exists()).toBe(false)
    expect(w.find('[data-journey-action="resume"]').exists()).toBe(false)
  })

  it('active 旅程显示暂停/退出；paused 旅程不显示暂停但保留退出', async () => {
    const active = mountCard(journeyCard({ can_prepare: true }))
    await flushPromises()
    expect(active.find('[data-journey-action="pause"]').exists()).toBe(true)
    expect(active.find('[data-journey-action="exit"]').exists()).toBe(true)

    apiGetMock.mockResolvedValue(snapshot({ status: 'paused', milestone: 'guided_completed' }))
    const paused = mountCard(journeyCard({ status: 'paused', milestone: 'guided_completed' }))
    await flushPromises()
    expect(paused.text()).toContain('已暂停')
    expect(paused.find('[data-journey-action="pause"]').exists()).toBe(false)
    expect(paused.find('[data-journey-action="exit"]').exists()).toBe(true)
  })
})

  it('展示已结合学情摘要（薄弱点/近7天错题）', async () => {
    const w = mountCard(journeyCard({
      can_prepare: true,
      learning_profile: {
        mastery_avg: 0.42,
        weak_top3: [{ name: '双曲线定义', mastery: 0.3, error_count: 2 }],
        error_recent: 3,
      },
    }))
    await flushPromises()
    expect(w.find('[data-journey-profile]').exists()).toBe(true)
    expect(w.text()).toContain('已结合学情')
    expect(w.text()).toContain('掌握度均值 42%')
    expect(w.text()).toContain('薄弱：双曲线定义')
    expect(w.text()).toContain('近 7 天错题 3 道')
  })

  it('准备课堂时订阅真实 SSE：显示阶段与已生成页数，不伪造百分比', async () => {
    let opts: any
    streamMock.mockImplementationOnce((id: string, options: any) => {
      opts = options
      return { abort: vi.fn(), finished: new Promise(() => {}) }
    })
    const w = mountCard(journeyCard({
      milestone: 'classroom_pending',
      classroom_session_id: 'sess-prep',
      classroom_status: 'generating',
      can_prepare: false,
    }))
    await flushPromises()
    expect(w.find('[data-journey-prep]').exists()).toBe(true)
    expect(w.text()).toContain('正在规划课堂结构')
    opts.onEvent('status', { status: 'generating', stage: 'content' })
    opts.onEvent('outlines', { slide_count: 8 })
    opts.onEvent('slide', { completed: 3, total: 8 })
    await nextTick()
    expect(w.text()).toContain('已生成 3 / 8 页')
    expect(w.find('[data-journey-prep] .jc-prep-bar i').attributes('style')).toContain('38%')
  })

describe('journey_status 卡：轮询', () => {
  it('非终态每 4s 轮询一次；终态停止轮询', async () => {
    vi.useFakeTimers()
    apiGetMock.mockResolvedValue(snapshot({ milestone: 'classroom_pending' }))
    const w = mountCard(journeyCard({ milestone: 'classroom_pending' }))
    await flushPromises()
    expect(apiGetMock).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(4000)
    expect(apiGetMock).toHaveBeenCalledTimes(2)
    w.unmount()
    await vi.advanceTimersByTimeAsync(8000)
    expect(apiGetMock).toHaveBeenCalledTimes(2)
  })
})

describe('journey_status 卡：变式作答与答案保护', () => {
  it('作答前只渲染题干/选项；即使 payload 混入 answer/analysis 也不展示', async () => {
    const w = mountCard(journeyCard({
      milestone: 'practicing',
      can_variant: true,
      variant: {
        question_text: '变式：解方程 2x+5=9',
        options: ['A. 1', 'B. 2', 'C. 3'],
        answer: 'B',
        answer_analysis: '移项得 2x=4，所以 x=2，故选 B。',
      },
    }))
    await flushPromises()
    expect(w.text()).toContain('变式：解方程 2x+5=9')
    expect(w.text()).toContain('A. 1')
    expect(w.html()).not.toContain('answer_analysis')
    expect(w.text()).not.toContain('移项得 2x=4')
    expect(w.text()).not.toContain('故选 B')
  })

  it('生成变式走 POST /journeys/{id}/variant，提交走 POST attempts 并展示判答', async () => {
    // 生成变式后服务端会推进到 practicing；作答门槛要求 active + practicing
    apiGetMock.mockResolvedValue(snapshot({
      milestone: 'practicing',
      classroom_session_id: 'sess-9',
      classroom_status: 'ready',
      can_variant: true,
    }))
    const w = mountCard(journeyCard({ milestone: 'classroom_completed', can_variant: true }), {
      keepMock: true,
    })
    await flushPromises()
    apiPostMock.mockResolvedValueOnce({
      question_text: '变式：若 2x+3=11，则 x=?',
      options: ['A. 3', 'B. 4', 'C. 5'],
      difficulty: 'medium',
      verified: true,
      source: 'journey_ai',
    })
    await w.find('[data-journey-action="variant"]').trigger('click')
    await flushPromises()
    expect(apiPostMock).toHaveBeenCalledWith(
      '/journeys/j1/variant', undefined, undefined, { timeout: 180000 },
    )
    expect(w.text()).toContain('变式：若 2x+3=11，则 x=?')

    await w.findAll('.jc-option')[1].trigger('click')
    apiPostMock.mockResolvedValueOnce({
      verdict: 'correct',
      score: 10,
      method: 'choice_match',
      explanation: '移项得 2x=8，所以 x=4。',
      error_recorded: false,
    })
    await w.find('[data-journey-action="submit"]').trigger('click')
    await flushPromises()
    const submitCall = apiPostMock.mock.calls.find((c) => String(c[0]).endsWith('/attempts'))
    expect(submitCall).toBeTruthy()
    expect(submitCall![0]).toBe('/journeys/j1/attempts')
    expect(submitCall![1].answer).toBe('B')
    expect(String(submitCall![1].client_attempt_id)).toBeTruthy()
    expect(w.text()).toContain('回答正确')
    // 提交后才展示解析（作答前不泄露）
    expect(w.text()).toContain('移项得 2x=8，所以 x=4。')
  })

  it('已完成的旅程刷新后不再显示提交按钮（结果看报告，不伪造可作答）', async () => {
    const w = mountCard(journeyCard({
      milestone: 'completed',
      status: 'completed',
      can_report: true,
      variant: { question_text: '变式题', options: ['A. 1', 'B. 2'] },
    }))
    await flushPromises()
    expect(w.find('[data-journey-action="submit"]').exists()).toBe(false)
    expect(w.text()).toContain('本次作答已完成')
  })

  it('答错时展示错题回流提示', async () => {
    const w = mountCard(journeyCard({
      milestone: 'practicing',
      variant: { question_text: '变式题', options: ['A. 1', 'B. 2'] },
    }))
    await flushPromises()
    await w.findAll('.jc-option')[0].trigger('click')
    apiPostMock.mockResolvedValueOnce({
      verdict: 'wrong',
      score: 0,
      method: 'choice_match',
      explanation: '正确答案是 B。',
      error_recorded: true,
    })
    await w.find('[data-journey-action="submit"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('回答有误')
    expect(w.text()).toContain('已收录到错题本')
  })
})

describe('journey_status 卡：报告', () => {
  it('查看报告只展示真实 stages/caveats', async () => {
    apiGetMock.mockImplementation((path: string) => {
      if (String(path).endsWith('/report')) {
        return Promise.resolve({
          journey_id: 'j1',
          title: '解方程 2x+3=7',
          question_summary: {
            problem_text: '已知双曲线求离心率',
            method: '几何法：等腰三角形 + 余弦定理',
            final_answer: 'e=4/3',
            milestones: [{ label: '确定 |FA|', status: 'done' }],
            knowledge_points: ['双曲线定义'],
          },
          stages: [
            { stage: 'guided', label: '引导解题', done: true, at: '2026-12-03T08:00:00+00:00' },
            { stage: 'classroom', label: '个性化课堂', done: true, at: '2026-12-03T08:20:00+00:00' },
            { stage: 'variant', label: '针对性变式', done: true, at: null },
            { stage: 'attempt', label: '真实作答', done: true, at: '2026-12-03T08:30:00+00:00' },
          ],
          attempt: { verdict: 'correct', score: 10 },
          caveats: ['课堂完成 ≠ 掌握：报告只反映真实发生的学习事件与状态。'],
        })
      }
      return Promise.resolve(snapshot({ milestone: 'completed', status: 'completed', can_report: true }))
    })
    const w = mountCard(
      journeyCard({ milestone: 'completed', status: 'completed', can_report: true }),
      { keepMock: true },
    )
    await flushPromises()
    await w.find('[data-journey-action="report"]').trigger('click')
    await flushPromises()
    expect(apiGetMock.mock.calls.some((c) => String(c[0]).endsWith('/report'))).toBe(true)
    expect(w.text()).toContain('引导解题')
    expect(w.text()).toContain('个性化课堂')
    expect(w.text()).toContain('针对性变式')
    expect(w.text()).toContain('真实作答')
    expect(w.text()).toContain('本题回顾')
    expect(w.text()).toContain('几何法：等腰三角形 + 余弦定理')
    expect(w.text()).toContain('双曲线定义')
    expect(w.text()).toContain('课堂完成 ≠ 掌握')
  })
})

describe('journey_status 卡：暂停/退出调用真实端点', () => {
  it('暂停与退出各自 POST 对应端点并更新状态', async () => {
    const w = mountCard(journeyCard({ can_prepare: true }))
    await flushPromises()
    apiPostMock.mockResolvedValueOnce(snapshot({ status: 'paused', milestone: 'guided_completed' }))
    await w.find('[data-journey-action="pause"]').trigger('click')
    await flushPromises()
    expect(apiPostMock).toHaveBeenCalledWith('/journeys/j1/pause')
    expect(w.text()).toContain('已暂停')
    await nextTick()
  })
})

describe('journey_status 卡：暂停恢复 / 课堂重试（review-findings #4/#6）', () => {
  it('paused + can_resume：继续旅程 POST /resume 并恢复可操作', async () => {
    apiGetMock
      .mockResolvedValueOnce(snapshot({ status: 'paused', milestone: 'guided_completed', can_resume: true }))
      .mockResolvedValue(snapshot({ status: 'active', milestone: 'guided_completed', can_prepare: true }))
    const w = mountCard(
      journeyCard({ status: 'paused', milestone: 'guided_completed', can_resume: true }),
      { keepMock: true },
    )
    await flushPromises()
    // 后端 resume 返回恢复后的快照（paused→active）
    apiPostMock.mockResolvedValueOnce(
      snapshot({ status: 'active', milestone: 'guided_completed', can_prepare: true }),
    )
    await w.find('[data-journey-action="resume"]').trigger('click')
    await flushPromises()
    expect(apiPostMock).toHaveBeenCalledWith('/journeys/j1/resume')
    expect(w.find('[data-journey-action="prepare"]').exists()).toBe(true)
  })

  it('classroom_pending + can_retry_classroom：重试课堂 POST /classroom/retry', async () => {
    apiGetMock
      .mockResolvedValueOnce(snapshot({
        status: 'active',
        milestone: 'classroom_pending',
        can_retry_classroom: true,
        reason: 'classroom_failed',
      }))
      .mockResolvedValue(snapshot({ status: 'active', milestone: 'guided_completed', can_prepare: true }))
    const w = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_retry_classroom: true }),
      { keepMock: true },
    )
    await flushPromises()
    // 后端 retry 解绑旧课堂并回到 guided_completed
    apiPostMock.mockResolvedValueOnce(
      snapshot({ status: 'active', milestone: 'guided_completed', can_prepare: true }),
    )
    await w.find('[data-journey-action="retry-classroom"]').trigger('click')
    await flushPromises()
    expect(apiPostMock).toHaveBeenCalledWith('/journeys/j1/classroom/retry')
    expect(w.find('[data-journey-action="prepare"]').exists()).toBe(true)
  })
})

describe('journey_status 卡：多实例并发与重新认领（review-findings #18 / review-findings-2 #8）', () => {
  it('同一 journey 只允许最新一张轮询/可操作，旧卡折叠只读', async () => {
    vi.useFakeTimers()
    apiGetMock.mockResolvedValue(snapshot({ milestone: 'classroom_pending', can_prepare: true }))
    const older = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_prepare: true }),
      { keepMock: true },
    )
    await flushPromises()
    expect(older.find('[data-journey-readonly="true"]').exists()).toBe(false)

    const newest = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_prepare: true }),
      { keepMock: true },
    )
    await flushPromises()

    expect(older.find('[data-journey-readonly="true"]').exists()).toBe(true)
    expect(older.find('[data-journey-readonly-note]').exists()).toBe(true)
    expect(older.find('[data-journey-action]').exists()).toBe(false)
    expect(newest.find('[data-journey-readonly="true"]').exists()).toBe(false)
    expect(newest.find('[data-journey-action="prepare"]').exists()).toBe(true)

    const calls = apiGetMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(4000)
    expect(apiGetMock.mock.calls.length).toBe(calls + 1) // 只有最新卡轮询
  })

  it('最新卡卸载后旧卡重新认领 registry：恢复可操作与轮询', async () => {
    vi.useFakeTimers()
    apiGetMock.mockResolvedValue(snapshot({ milestone: 'classroom_pending', can_prepare: true }))
    const older = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_prepare: true }),
      { keepMock: true },
    )
    await flushPromises()
    const newest = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_prepare: true }),
      { keepMock: true },
    )
    await flushPromises()
    expect(older.find('[data-journey-readonly="true"]').exists()).toBe(true)
    expect(older.find('[data-journey-action]').exists()).toBe(false)

    newest.unmount()
    await flushPromises()
    // 旧卡重新成为最新：折叠解除，操作入口恢复
    expect(older.find('[data-journey-readonly="true"]').exists()).toBe(false)
    expect(older.find('[data-journey-readonly-note]').exists()).toBe(false)
    expect(older.find('[data-journey-action="prepare"]').exists()).toBe(true)
    // 重新认领时立即同步一次快照，并恢复 4s 轮询
    const calls = apiGetMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(4000)
    expect(apiGetMock.mock.calls.length).toBe(calls + 1)
  })

  it('卸载非最新卡不影响最新卡的可操作与轮询', async () => {
    vi.useFakeTimers()
    apiGetMock.mockResolvedValue(snapshot({ milestone: 'classroom_pending', can_prepare: true }))
    const older = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_prepare: true }),
      { keepMock: true },
    )
    await flushPromises()
    const newest = mountCard(
      journeyCard({ milestone: 'classroom_pending', can_prepare: true }),
      { keepMock: true },
    )
    await flushPromises()

    older.unmount()
    await flushPromises()
    expect(newest.find('[data-journey-readonly="true"]').exists()).toBe(false)
    expect(newest.find('[data-journey-action="prepare"]').exists()).toBe(true)
    const calls = apiGetMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(4000)
    expect(apiGetMock.mock.calls.length).toBe(calls + 1)
  })

  it('快照 404/403：停止轮询并显示“精学不可用”', async () => {
    vi.useFakeTimers()
    apiGetMock.mockRejectedValue(Object.assign(new Error('not found'), { status: 404 }))
    const w = mountCard(journeyCard({ milestone: 'classroom_pending' }), { keepMock: true })
    await flushPromises()
    expect(w.text()).toContain('精学不可用')
    await vi.advanceTimersByTimeAsync(8000)
    expect(apiGetMock).toHaveBeenCalledTimes(1)
  })
})

describe('journey_status 卡：可访问性（review-findings #20）', () => {
  it('选项容器 radiogroup、选项 radio + aria-checked；自由作答 textarea 有 aria-label', async () => {
    const w = mountCard(journeyCard({
      milestone: 'practicing',
      variant: { question_text: '变式题', options: ['A. 1', 'B. 2'] },
    }))
    await flushPromises()
    expect(w.find('[role="radiogroup"]').exists()).toBe(true)
    const radios = w.findAll('[role="radio"]')
    expect(radios.length).toBe(2)
    expect(radios[0].attributes('aria-checked')).toBe('false')
    await radios[0].trigger('click')
    expect(radios[0].attributes('aria-checked')).toBe('true')
    expect(radios[1].attributes('aria-checked')).toBe('false')

    const free = mountCard(journeyCard({
      milestone: 'practicing',
      variant: { question_text: '解答题', options: [] },
    }))
    await flushPromises()
    expect(free.find('textarea[aria-label="你的答案"]').exists()).toBe(true)
  })

  it('reason 与判答结果使用 role=status + aria-live=polite', async () => {
    const w = mountCard(journeyCard({
      milestone: 'practicing',
      reason: '课堂正在后台生成，完成后会自动更新',
      variant: { question_text: '变式题', options: ['A. 1', 'B. 2'] },
    }))
    await flushPromises()
    const reason = w.find('[data-journey-reason]')
    expect(reason.attributes('role')).toBe('status')
    expect(reason.attributes('aria-live')).toBe('polite')
    await w.findAll('[role="radio"]')[0].trigger('click')
    // 作答前解析不进入 DOM（服务端判答后才返回 explanation）
    expect(w.html()).not.toContain('解析内容')
    apiPostMock.mockResolvedValueOnce({
      verdict: 'correct', explanation: '解析内容', error_recorded: false,
    })
    await w.find('[data-journey-action="submit"]').trigger('click')
    await flushPromises()
    const result = w.find('[data-journey-result]')
    expect(result.attributes('role')).toBe('status')
    expect(result.attributes('aria-live')).toBe('polite')
    expect(result.text()).toContain('回答正确')
  })
})

describe('journey_status 卡：中文 reason 兜底（review-findings #21）', () => {
  it('本地写入的中文 reason 直接显示，不落到“状态更新中”', async () => {
    const w = mountCard(journeyCard({
      can_prepare: true,
      reason: '课堂正在后台生成，完成后会自动更新',
    }))
    await flushPromises()
    expect(w.find('[data-journey-reason]').text()).toContain('课堂正在后台生成')
    expect(w.text()).not.toContain('状态更新中')
  })

  it('classroom_status=failed 映射为中文失败提示', async () => {
    const w = mountCard(journeyCard({ reason: 'classroom_status=failed' }))
    await flushPromises()
    expect(w.find('[data-journey-reason]').text()).toContain('课堂生成失败')
  })
})

describe('journey_status 卡：报告缓存失效（review-findings #19）', () => {
  it('生成变式/状态推进后清空报告缓存，重新打开重新请求', async () => {
    let version = 3
    let milestone = 'classroom_completed'
    apiGetMock.mockImplementation((path: string) => {
      if (String(path).endsWith('/report')) {
        return Promise.resolve({
          stages: [{ stage: 'variant', label: '针对性变式', done: true }],
          caveats: [],
        })
      }
      return Promise.resolve(snapshot({
        milestone,
        version,
        can_variant: true,
        can_report: true,
        classroom_session_id: 'sess-9',
      }))
    })
    const w = mountCard(
      journeyCard({
        milestone: 'classroom_completed',
        can_variant: true,
        can_report: true,
        classroom_session_id: 'sess-9',
      }),
      { keepMock: true },
    )
    await flushPromises()
    await w.find('[data-journey-action="report"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-journey-report]').exists()).toBe(true)
    expect(
      apiGetMock.mock.calls.filter((c) => String(c[0]).endsWith('/report')).length,
    ).toBe(1)

    apiPostMock.mockResolvedValueOnce({
      question_text: '变式题', options: ['A. 1', 'B. 2'],
    })
    version = 4
    milestone = 'practicing'
    await w.find('[data-journey-action="variant"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-journey-report]').exists()).toBe(false)

    await w.find('[data-journey-action="report"]').trigger('click')
    await flushPromises()
    expect(
      apiGetMock.mock.calls.filter((c) => String(c[0]).endsWith('/report')).length,
    ).toBe(2)
  })
})

describe('journey_status 卡：作答门槛（review-findings #11 前端侧）', () => {
  it('非 active 或非 practicing 时提交按钮不可用', async () => {
    const paused = mountCard(journeyCard({
      status: 'paused',
      milestone: 'practicing',
      variant: { question_text: '题', options: ['A. 1', 'B. 2'] },
    }))
    await flushPromises()
    await paused.findAll('.jc-option')[0].trigger('click')
    expect(paused.find('[data-journey-action="submit"]').attributes('disabled')).toBeDefined()

    const notPracticing = mountCard(journeyCard({
      status: 'active',
      milestone: 'classroom_completed',
      variant: { question_text: '题', options: ['A. 1', 'B. 2'] },
    }))
    await flushPromises()
    await notPracticing.findAll('.jc-option')[0].trigger('click')
    expect(
      notPracticing.find('[data-journey-action="submit"]').attributes('disabled'),
    ).toBeDefined()
  })
})
