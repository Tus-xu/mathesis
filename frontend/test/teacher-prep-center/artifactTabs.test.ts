// S2（Task 2）：成果四页签接真实只读产物。
//
// 覆盖：PPT 页签（页数 / 缩略图 / 选中态 / 页码 / 本次修改）、教案页签（最新 spec /
// 六章 / revision / 空态 / 失败可见）、教学设计（时间轴节点 / 展开要点 / 教材依据数）、
// 教材依据（真实 evidence 条数与锚点 / 空态）、底部 footer（真实保存时间 / 主按钮）。
// 所有数据来自 stub 的「服务端形状」快照；不 mock 业务事实以外的组件行为。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'

import ArtifactPane from '@/features/teacher-prep-center/workspace/artifact/ArtifactPane.vue'
import ArtifactDeckTab from '@/features/teacher-prep-center/workspace/artifact/ArtifactDeckTab.vue'
import ArtifactPlanTab from '@/features/teacher-prep-center/workspace/artifact/ArtifactPlanTab.vue'
import ArtifactDesignTab from '@/features/teacher-prep-center/workspace/artifact/ArtifactDesignTab.vue'
import ArtifactSourcesTab from '@/features/teacher-prep-center/workspace/artifact/ArtifactSourcesTab.vue'
import ArtifactFooter from '@/features/teacher-prep-center/workspace/artifact/ArtifactFooter.vue'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'
import { useDeckEditorStore } from '@/features/teacher-prep-center/stores/deckEditor'
import { listSessionSpecs, type PrepContextSummary, type PrepSpecSummary, type PrepWorkspaceSnapshot } from '@/features/teacher-prep-center/api/prepCenterApi'
import { fetchLessonPlanSpec, type LessonPlanSpecView } from '@/features/teacher-prep-center/api/lessonPlanApi'
import type { DeckArtifact, DeckSlide } from '@/features/teacher-prep-center/api/deckApi'

const routerMock = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => routerMock }))

vi.mock('@/features/teacher-prep-center/api/prepCenterApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/teacher-prep-center/api/prepCenterApi')>()
  return { ...actual, listSessionSpecs: vi.fn() }
})
vi.mock('@/features/teacher-prep-center/api/lessonPlanApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/teacher-prep-center/api/lessonPlanApi')>()
  return { ...actual, fetchLessonPlanSpec: vi.fn() }
})

const wrappers: VueWrapper[] = []
function track<T extends VueWrapper>(w: T): T {
  wrappers.push(w)
  return w
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.resetAllMocks()
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
})

/* ── 服务端形状 fixtures ─────────────────────────────────────────────── */

function slideOf(id: string, title: string): DeckSlide {
  return { id, type: 'concept', title, content: '', elements: [] } as DeckSlide
}

function deckArtifact(): DeckArtifact {
  return {
    deck_id: 'deck-1',
    revision: 3,
    updated_at: '2026-12-01T09:30:00',
    title: '椭圆的简单几何性质',
    metadata: { title: '椭圆的简单几何性质' },
    slides: [
      slideOf('slide-01', '椭圆的定义'),
      slideOf('slide-02', '椭圆的标准方程'),
      slideOf('slide-03', '椭圆的几何性质'),
    ],
  }
}

function snapshot(overrides: Partial<PrepWorkspaceSnapshot> = {}): PrepWorkspaceSnapshot {
  return {
    session: {
      session_id: 's1',
      class_id: null,
      class_name: null,
      status: 'active',
      revision: 4,
      title: '椭圆',
      intent: null,
      opened_at: null,
      created_at: null,
      updated_at: null,
    },
    timeline: [],
    artifact: { context: null, blueprint: null, diagnostic: null, lesson_plan: null, teaching_deck: null },
    evidence: [],
    available_actions: [],
    job_summary: [],
    basic_mode: false,
    ...overrides,
  }
}

function contextFixture(): PrepContextSummary {
  return {
    snapshot_id: 'snap-1',
    snapshot_hash: 'hash-1',
    locator: 'tb#sec-1',
    selection: null,
    source: { id: 'src-1', title: '苏教版 · 高中数学 · 选择性必修第一册' },
    section: { id: 'sec-1', title: '椭圆的简单几何性质', section_path: '2.3.1' },
    objectives: [],
    knowledge_points: [],
    warnings: [],
  }
}

function planSummaryFixture(): PrepSpecSummary {
  return {
    spec_id: 'spec-1',
    blueprint_id: 'bp-1',
    revision: 3,
    title: '椭圆的简单几何性质',
    approved_blueprint_revision: 2,
    context_snapshot_hash: 'hash-1',
    updated_at: '2026-12-01T09:00:00',
  }
}

function planViewFixture(): LessonPlanSpecView {
  return {
    spec_id: 'spec-1',
    revision: 3,
    schema_version: '1',
    spec_sha256: 'sha-1',
    metadata: { title: '椭圆的简单几何性质' },
    spec: { id: 'spec-1', revision: 3, metadata: { title: '椭圆的简单几何性质' } },
    blocks: [
      { block_id: 'objectives.0', kind: 'objectives', label_zh: '教学目标', text: '理解椭圆的定义与标准方程', items: [] },
      { block_id: 'key_difficult_points.0', kind: 'key_difficult_points', label_zh: '教学重难点', text: '重点：标准方程；难点：由定义推导方程', items: [] },
      { block_id: 'lesson_flow.0', kind: 'lesson_flow', label_zh: '教学过程', text: '导入 → 定义 → 标准方程 → 巩固', items: [] },
      { block_id: 'board_design.0', kind: 'board_design', label_zh: '板书设计', text: '定义与标准方程对照', items: [] },
      { block_id: 'homework.0', kind: 'homework', label_zh: '作业布置', text: '完成课本练习 1-3 题', items: [] },
      { block_id: 'reflection.0', kind: 'reflection', label_zh: '教学反思', text: '关注学生对焦点位置的理解', items: [] },
    ],
    block_count: 6,
    lineage: {},
    recent_change_log: [],
  }
}

/* ── PPT 课件页签 ────────────────────────────────────────────────────── */

describe('ArtifactDeckTab（PPT 课件）', () => {
  beforeEach(() => {
    const prep = usePrepSessionStore()
    prep.current = snapshot({ artifact: { ...snapshot().artifact, teaching_deck: deckArtifact() } })
  })

  it('从工作区快照同步 deck，渲染页码 / 缩略图 / 选中态 / 当前页标题', async () => {
    const w = track(mount(ArtifactDeckTab))
    await nextTick()
    const deckStore = useDeckEditorStore()
    expect(deckStore.pageCount).toBe(3)
    expect(w.findAll('[data-testid="deck-thumb"]')).toHaveLength(3)
    expect(w.get('[data-testid="deck-pager"]').text()).toContain('1 / 3')
    expect(w.findAll('[data-testid="deck-thumb"]')[0].classes()).toContain('is-active')
    expect(w.get('[data-testid="deck-title"]').text()).toContain('椭圆的定义')

    deckStore.selectPage(1)
    await nextTick()
    expect(w.findAll('[data-testid="deck-thumb"]')[1].classes()).toContain('is-active')
    expect(w.get('[data-testid="deck-pager"]').text()).toContain('2 / 3')
    expect(w.get('[data-testid="deck-title"]').text()).toContain('椭圆的标准方程')
  })

  it('点击缩略图 emit select-page；点击「打开 PPT 编辑器」emit open-editor', async () => {
    const w = track(mount(ArtifactDeckTab))
    await nextTick()
    await w.findAll('[data-testid="deck-thumb"]')[1].trigger('click')
    expect(w.emitted('select-page')?.at(-1)).toEqual([1])
    await w.get('[data-testid="deck-open-editor"]').trigger('click')
    expect(w.emitted('open-editor')).toBeTruthy()
  })

  it('「本次修改」无真实 patch 信息时诚实显示 尚未修改', async () => {
    const w = track(mount(ArtifactDeckTab))
    await nextTick()
    expect(w.get('[data-testid="deck-change"]').text()).toContain('尚未修改')
  })

  it('存在真实 change_log 时展示最近一次修改摘要', async () => {
    const w = track(mount(ArtifactDeckTab))
    await nextTick()
    const deckStore = useDeckEditorStore()
    deckStore.deck = {
      ...(deckStore.deck as DeckArtifact),
      change_log: [{ revision: 3, summary: 'AI 充实第 2 页推导' }],
    }
    await nextTick()
    expect(w.get('[data-testid="deck-change"]').text()).toContain('AI 充实第 2 页推导')
    expect(w.get('[data-testid="deck-change"]').text()).not.toContain('尚未修改')
  })
})

/* ── 教案页签 ────────────────────────────────────────────────────────── */

describe('ArtifactPlanTab（教案）', () => {
  beforeEach(() => {
    vi.mocked(listSessionSpecs).mockResolvedValue({ items: [planSummaryFixture()], total: 1 })
    vi.mocked(fetchLessonPlanSpec).mockResolvedValue(planViewFixture())
  })

  it('取最新 spec 并渲染标题 / revision / 六章标题与摘要', async () => {
    const w = track(mount(ArtifactPlanTab, { props: { sessionId: 's1' } }))
    await flushPromises()
    expect(listSessionSpecs).toHaveBeenCalledWith('s1', expect.anything())
    expect(fetchLessonPlanSpec).toHaveBeenCalledWith('spec-1', expect.anything())
    expect(w.get('[data-testid="plan-title"]').text()).toContain('椭圆的简单几何性质')
    expect(w.get('[data-testid="plan-revision"]').text()).toContain('v3')

    const chapters = w.findAll('[data-testid="plan-chapter"]')
    expect(chapters).toHaveLength(6)
    const text = chapters.map((c) => c.text())
    for (const label of ['教学目标', '教学重难点', '教学过程', '板书设计', '作业布置', '教学反思']) {
      expect(text.some((t) => t.includes(label))).toBe(true)
    }
    expect(text[0]).toContain('理解椭圆的定义与标准方程')
  })

  it('点击「打开教案编辑器」emit open-editor', async () => {
    const w = track(mount(ArtifactPlanTab, { props: { sessionId: 's1' } }))
    await flushPromises()
    await w.get('[data-testid="plan-open-editor"]').trigger('click')
    expect(w.emitted('open-editor')).toBeTruthy()
  })

  it('无 spec 时显示诚实空态', async () => {
    vi.mocked(listSessionSpecs).mockResolvedValue({ items: [], total: 0 })
    const w = track(mount(ArtifactPlanTab, { props: { sessionId: 's1' } }))
    await flushPromises()
    expect(w.find('[data-testid="artifact-empty"]').exists()).toBe(true)
    expect(w.text()).toContain('教案尚未生成')
  })

  it('读取失败时错误可见且可重试', async () => {
    vi.mocked(fetchLessonPlanSpec).mockRejectedValue(new Error('boom'))
    const w = track(mount(ArtifactPlanTab, { props: { sessionId: 's1' } }))
    await flushPromises()
    expect(w.find('[data-testid="plan-error"]').exists()).toBe(true)
    expect(w.text()).not.toContain('boom')
  })
})

/* ── 教学设计页签 ────────────────────────────────────────────────────── */

describe('ArtifactDesignTab（教学设计）', () => {
  beforeEach(() => {
    usePrepSessionStore().current = snapshot({
      artifact: {
        ...snapshot().artifact,
        blueprint: {
          blueprint_id: 'bp-1',
          status: 'approved',
          revision: 2,
          body: {
            title: '椭圆的简单几何性质',
            lesson_flow: [
              {
                stage: 'intro',
                title: '课堂导入',
                duration_minutes: 5,
                summary: '从生活实例引入椭圆',
                items: [{ text: '观察椭圆', source_ref: 'tb#1' }],
                teacher_questions: [{ text: '生活中哪些图形像椭圆？' }],
                student_activities: [{ text: '举例交流' }],
                board_notes: [{ text: '椭圆的定义' }],
                hints: [],
              },
              {
                stage: 'concept',
                title: '概念建构',
                duration_minutes: 12,
                summary: '归纳椭圆定义',
                items: [{ text: '归纳定义', source_ref: 'tb#2' }],
                teacher_questions: [],
                student_activities: [{ text: '小组讨论' }],
                board_notes: [],
                hints: [],
              },
              {
                stage: 'practice',
                title: '巩固练习',
                duration_minutes: null,
                summary: '标准方程的应用',
                items: [],
                teacher_questions: [],
                student_activities: [],
                board_notes: [],
                hints: [],
              },
            ],
          },
        },
      },
    })
  })

  it('渲染真实时间轴：序号 / 标题 / 时长 / 摘要 / 教材依据数', () => {
    const w = track(mount(ArtifactDesignTab))
    const nodes = w.findAll('[data-testid="design-node"]')
    expect(nodes).toHaveLength(3)
    expect(nodes[0].text()).toContain('01')
    expect(nodes[0].text()).toContain('课堂导入')
    expect(nodes[0].text()).toContain('5 min')
    expect(nodes[0].text()).toContain('从生活实例引入椭圆')
    expect(nodes[0].text()).toContain('1 条教材依据')
    expect(nodes[2].text()).toContain('—')
  })

  it('点击节点展开教师提问 / 学生活动 / 板书要点', async () => {
    const w = track(mount(ArtifactDesignTab))
    expect(w.find('[data-testid="design-detail"]').exists()).toBe(false)
    await w.findAll('[data-testid="design-node"]')[0].trigger('click')
    const detail = w.get('[data-testid="design-detail"]')
    expect(detail.text()).toContain('生活中哪些图形像椭圆？')
    expect(detail.text()).toContain('举例交流')
    expect(detail.text()).toContain('椭圆的定义')
  })

  it('无蓝图时显示诚实空态', () => {
    const prep = usePrepSessionStore()
    prep.current = snapshot()
    const w = track(mount(ArtifactDesignTab))
    expect(w.find('[data-testid="artifact-empty"]').exists()).toBe(true)
    expect(w.text()).toContain('教学流程尚未生成')
  })
})

/* ── 教材依据页签 ────────────────────────────────────────────────────── */

describe('ArtifactSourcesTab（教材依据）', () => {
  beforeEach(() => {
    usePrepSessionStore().current = snapshot({
      artifact: { ...snapshot().artifact, context: contextFixture() },
      evidence: [
        { ref: 'tb:chunk:001', kind: 'textbook_slice', title: '椭圆的定义', snippet: '平面内到两个定点距离之和等于常数' },
        { ref: 'tb:chunk:002', kind: 'textbook_slice', title: '标准方程', snippet: '焦点在 x 轴上的标准方程' },
      ],
    })
  })

  it('渲染真实 evidence 条数与教材 / 章节锚点', () => {
    const w = track(mount(ArtifactSourcesTab))
    expect(w.findAll('[data-testid="source-evidence-item"]')).toHaveLength(2)
    expect(w.text()).toContain('苏教版 · 高中数学 · 选择性必修第一册')
    expect(w.text()).toContain('椭圆的简单几何性质')
    expect(w.text()).toContain('平面内到两个定点距离之和等于常数')
    expect(w.text()).toContain('tb:chunk:001')
  })

  it('无命中时显示「尚未匹配教材依据」而不是伪造 chunk', () => {
    usePrepSessionStore().current = snapshot()
    const w = track(mount(ArtifactSourcesTab))
    expect(w.find('[data-testid="artifact-empty"]').exists()).toBe(true)
    expect(w.text()).toContain('尚未匹配教材依据')
    expect(w.findAll('[data-testid="source-evidence-item"]')).toHaveLength(0)
  })
})

/* ── 底部 footer ─────────────────────────────────────────────────────── */

describe('ArtifactFooter（底部状态与主按钮）', () => {
  it('显示真实保存时间与状态，点击主按钮 emit primary', async () => {
    const w = track(
      mount(ArtifactFooter, {
        props: { savedAt: '2026-12-01T09:30:00', statusText: '正在保存…', primaryLabel: '打开 PPT 编辑器' },
      }),
    )
    expect(w.get('[data-testid="artifact-footer"]').text()).toContain('已保存 09:30')
    expect(w.get('[data-testid="artifact-footer"]').text()).toContain('正在保存…')
    await w.get('[data-testid="artifact-footer-primary"]').trigger('click')
    expect(w.emitted('primary')).toBeTruthy()
  })

  it('无保存时间 / 状态 / 主按钮时诚实隐藏', () => {
    const w = track(mount(ArtifactFooter, { props: { savedAt: null, statusText: '', primaryLabel: null } }))
    expect(w.find('[data-testid="artifact-footer-status"]').exists()).toBe(false)
    expect(w.find('[data-testid="artifact-footer-primary"]').exists()).toBe(false)
  })
})

/* ── 壳层接驳：四页签空态 + footer 路由 ──────────────────────────────── */

describe('ArtifactPane（四页签接驳）', () => {
  beforeEach(() => {
    vi.mocked(listSessionSpecs).mockResolvedValue({ items: [], total: 0 })
  })

  it.each(['ppt', 'plan', 'classroom', 'materials'] as const)('%s 无产物时渲染诚实空态', async (tab) => {
    const w = track(mount(ArtifactPane, { props: { sessionId: 's1', tab } }))
    await flushPromises()
    expect(w.find('[data-testid="artifact-empty"]').exists()).toBe(true)
  })

  it('PPT 页 footer 主按钮跳转 /pptedit，缩略图点击驱动 deckStore 选中页', async () => {
    const prep = usePrepSessionStore()
    prep.current = snapshot({ artifact: { ...snapshot().artifact, teaching_deck: deckArtifact() } })
    const w = track(mount(ArtifactPane, { props: { sessionId: 's1', tab: 'ppt' } }))
    await flushPromises()
    await w.findAll('[data-testid="deck-thumb"]')[2].trigger('click')
    expect(useDeckEditorStore().currentIndex).toBe(2)
    await w.get('[data-testid="artifact-footer-primary"]').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith('/teacher-v3/prep/w/s1/pptedit')
  })

  it('教案页 footer 主按钮跳转 /planedit', async () => {
    const w = track(mount(ArtifactPane, { props: { sessionId: 's1', tab: 'plan' } }))
    await flushPromises()
    await w.get('[data-testid="artifact-footer-primary"]').trigger('click')
    expect(routerMock.push).toHaveBeenCalledWith('/teacher-v3/prep/w/s1/planedit')
  })
})
