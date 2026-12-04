/**
 * Task 11 · 教育科研 Agent 预设、上下文文案与 landing 入口。
 *
 * 锁住四条纪律：
 *   1. `presetsFor('education')` 返回四项教育科研能力，且教育文案不复用 READ/WRITE；
 *   2. `educationAgentMessage` 只拼聚合维度 / 样本量 / 摘要，手机号、user_id、
 *      question_text、姓名等 PII 一律不得进入消息；
 *   3. landing 第四卡「教育科研」只在 `VITE_EDUCATION_RESEARCH_ENABLED` 显式开启时
 *      出现，点击进入 `/research-workspace/{id}/education`；
 *   4. 教育科研预设走**现有 Research Agent 对话**与 `createPack`，绝不调用
 *      `runPreset`（那是后端 READ/WRITE preset 任务），也不新建第二个 Agent。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

const io = vi.hoisted(() => ({
  listProjects: vi.fn(),
  createProject: vi.fn(),
}))

vi.mock('@/features/research-workspace/api/projects', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/research-workspace/api/projects')>()
  return {
    ...actual,
    listProjects: io.listProjects,
    createProject: io.createProject,
  }
})

import { educationAgentMessage } from '@/features/research-workspace/agent/educationAgent'
import {
  EDUCATION_PRESETS,
  presetLabel,
  presetsFor,
} from '@/features/research-workspace/agent/useAgentTask'
import ResearchAgentPanel from '@/features/research-workspace/agent/ResearchAgentPanel.vue'
import ResearchLanding from '@/features/research-workspace/landing/ResearchLanding.vue'
import { useRwAgentStore } from '@/features/research-workspace/stores/agent'
import { useEducationStore } from '@/features/research-workspace/stores/education'
import type { EduFinding, EduPack } from '@/features/research-workspace/api/types'

function freshPinia() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return pinia
}

function makeFinding(overrides: Partial<EduFinding> = {}): EduFinding {
  return {
    id: 'finding-1',
    project_id: 'p1',
    analysis_id: 'analysis-1',
    title: '辅助角公式缺口',
    claim: '辅助角公式的掌握度低于年级均值。',
    evidence: [{ analysis_id: 'analysis-1', metric: 'mastery', value: 0.31 }],
    applicability: '高一三角函数复习',
    suggestions: ['增加辅助角公式的变式练习'],
    limitations: ['仅覆盖本学期样本'],
    status: 'draft',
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
    title: '辅助角公式缺口',
    claim: '辅助角公式的掌握度低于年级均值。',
    evidence: [],
    applicability: '高一三角函数复习',
    suggestions: [],
    limitations: [],
    review_checks: {},
    status: 'draft',
    reviewer: '',
    knowledge_doc_id: null,
    created_at: '2026-12-03T00:00:00+00:00',
    updated_at: '2026-12-03T00:00:00+00:00',
    ...overrides,
  }
}

function makeLandingRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/research-workspace', name: 'test-landing', component: { template: '<div />' } },
      {
        path: '/research-workspace/:projectId/:mode',
        name: 'test-workspace',
        component: { template: '<div />' },
      },
    ],
  })
}

beforeEach(() => {
  io.listProjects.mockReset()
  io.createProject.mockReset()
  io.listProjects.mockResolvedValue([])
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

describe('education presets · 预设与消息构造', () => {
  it('returns education presets and builds PII-free agent context', () => {
    expect(EDUCATION_PRESETS).toEqual([
      'education_interpret',
      'education_hypothesis',
      'education_bias',
      'education_pack',
    ])
    expect(presetsFor('education')).toEqual(EDUCATION_PRESETS)
    expect(presetLabel('education_interpret', 'education')).toBe('解读分析')
    expect(presetLabel('education_pack', 'education')).not.toBe('推断检查')

    const msg = educationAgentMessage({
      kind: 'gaps',
      sampleSize: 412,
      summary: '辅助角公式缺口 0.31',
    })
    expect(msg).toContain('N=412')
    expect(msg).toContain('gaps')
    expect(msg).toContain('辅助角公式缺口 0.31')
    expect(msg).not.toContain('138')
    expect(msg).not.toContain('user_id')
    expect(msg).not.toContain('question_text')
  })

  it('scrubs phone / user_id / question_text even if they leak into the summary', () => {
    const msg = educationAgentMessage({
      kind: 'errors',
      sampleSize: 30,
      summary: '学生 13800000000 的 user_id=u_123 question_text=求 sin 的值 姓名=张三',
    })
    expect(msg).toContain('N=30')
    expect(msg).not.toContain('13800000000')
    expect(msg).not.toContain('u_123')
    expect(msg).not.toContain('求 sin 的值')
    expect(msg).not.toContain('张三')
  })
})

describe('ResearchLanding · 教育科研入口', () => {
  const project = {
    id: 'p1',
    name: '高中数学学情研究',
    description: null,
    revision: 1,
    counts: { papers: 2, drafts: 1, notes: 3 },
  }

  async function mountLanding(flag: '0' | '1') {
    vi.stubEnv('VITE_EDUCATION_RESEARCH_ENABLED', flag)
    io.listProjects.mockResolvedValue([project])
    localStorage.setItem('ma_research_last_project', 'p1')
    localStorage.setItem('ma_research_last_workspace', 'read')

    const pinia = freshPinia()
    const router = makeLandingRouter()
    await router.push('/research-workspace')
    await router.isReady()

    const wrapper = mount(ResearchLanding, {
      global: {
        plugins: [pinia, router],
        stubs: {
          ResearchHomeHeader: { template: '<header data-home-header-stub />' },
        },
      },
    })
    await flushPromises()
    return { wrapper, router }
  }

  it('flag off：第四卡不存在，文案保持「三种开始方式」', async () => {
    const { wrapper } = await mountLanding('0')
    expect(wrapper.find('[data-test="education-entry"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('三种开始方式')
    expect(wrapper.text()).not.toContain('四种开始方式')
  })

  it('flag on：出现教育科研入口，点击进入 /education', async () => {
    const { wrapper, router } = await mountLanding('1')
    const entry = wrapper.get('[data-test="education-entry"]')
    expect(entry.text()).toContain('教育科研')
    expect(wrapper.text()).toContain('四种开始方式')

    await entry.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/research-workspace/p1/education')
  })

  it('flag on：项目卡的「教育科研」动作也进入教育科研工作区', async () => {
    const { wrapper, router } = await mountLanding('1')
    const action = wrapper
      .findAll('.rl-project-actions button')
      .find((b) => b.text() === '教育科研')
    expect(action).toBeTruthy()
    await action!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/research-workspace/p1/education')
  })
})

describe('ResearchAgentPanel · 教育科研预设分发', () => {
  function mountPanel(
    opts: { selection?: string; findings?: EduFinding[]; loaded?: boolean } = {},
  ) {
    const pinia = freshPinia()
    const agent = useRwAgentStore()
    const education = useEducationStore()
    // 生产态进入教育科研时 datasets 已成功加载；需要“未就绪”的用例显式传 false。
    education.loaded = opts.loaded ?? true
    if (opts.findings) education.findings = opts.findings
    agent.setContext({
      mode: 'education',
      selection: opts.selection ?? '',
      education: {
        datasetId: 'ds-1',
        sampleSize: 412,
        summary: '辅助角公式缺口 0.31',
      },
    })
    const sendChat = vi.spyOn(agent, 'sendChat').mockResolvedValue(null)
    const runPreset = vi.spyOn(agent, 'runPreset').mockResolvedValue(null)
    // 默认按当前 store 返回；各用例可按需改成“懒加载后出现一条发现”。
    const loadFindings = vi
      .spyOn(education, 'loadFindings')
      .mockImplementation(async () => [...education.findings])
    vi.spyOn(agent, 'restoreLatest').mockResolvedValue(undefined)

    const wrapper = mount(ResearchAgentPanel, {
      props: { projectId: 'p1' },
      global: { plugins: [pinia] },
    })
    return { wrapper, agent, education, sendChat, runPreset, loadFindings }
  }

  it('展示教育副标题、四项能力，上下文 chips 是数据集/分析/样本', () => {
    const { wrapper } = mountPanel()
    expect(wrapper.text()).toContain('基于数据集、分析与成果知识包')
    const prompts = wrapper.findAll('.rw-agent__prompt')
    expect(prompts).toHaveLength(4)
    expect(prompts.map((p) => p.text())).toEqual(
      expect.arrayContaining([expect.stringContaining('解读分析')]),
    )
    const chips = wrapper.findAll('.rw-ctx__chip').map((c) => c.text())
    expect(chips.join(' ')).toContain('数据集')
    expect(chips.join(' ')).toContain('分析')
    expect(chips.join(' ')).toContain('样本 N=412')
    expect(chips.join(' ')).not.toContain('main.tex')
    expect(chips.join(' ')).not.toContain('当前 Section')
  })

  it('解读/假设/偏差 → 走 sendChat，不调用 runPreset', async () => {
    const { wrapper, sendChat, runPreset } = mountPanel()
    const prompts = wrapper.findAll('.rw-agent__prompt')

    for (const index of [0, 1, 2]) {
      await prompts[index].trigger('click')
      await flushPromises()
    }

    expect(sendChat).toHaveBeenCalledTimes(3)
    for (const call of sendChat.mock.calls) {
      expect(call[0]).toBe('p1')
      expect(call[1]).toContain('N=412')
      expect(call[1]).toContain('辅助角公式缺口 0.31')
    }
    expect(runPreset).not.toHaveBeenCalled()
  })

  it('残留 READ 选区被忽略：不渲染 READ 快捷动作，四项能力都绝不调用 runPreset', async () => {
    const { wrapper, sendChat, runPreset } = mountPanel({ selection: '论文里的一段原文' })

    expect(wrapper.find('.rw-agent__ready').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('评判这段')
    expect(wrapper.text()).not.toContain('找证据')

    const prompts = wrapper.findAll('.rw-agent__prompt')
    expect(prompts).toHaveLength(4)
    for (const prompt of prompts) {
      await prompt.trigger('click')
      await flushPromises()
    }
    expect(runPreset).not.toHaveBeenCalled()
    expect(sendChat).toHaveBeenCalledTimes(3)
  })

  it('整理知识包 → 先按需 loadFindings，再用加载到的发现 createPack', async () => {
    const finding = makeFinding()
    const { wrapper, education, sendChat, runPreset, loadFindings } = mountPanel()
    loadFindings.mockImplementation(async () => {
      education.findings = [finding]
      return [finding]
    })
    const createPack = vi.spyOn(education, 'createPack').mockResolvedValue(makePack())

    await wrapper.findAll('.rw-agent__prompt')[3].trigger('click')
    await flushPromises()

    expect(loadFindings).toHaveBeenCalledWith('p1')
    expect(createPack).toHaveBeenCalledTimes(1)
    expect(createPack.mock.calls[0][0]).toBe('p1')
    expect(createPack.mock.calls[0][1]).toMatchObject({
      finding_id: finding.id,
      title: finding.title,
      claim: finding.claim,
    })
    expect(sendChat).not.toHaveBeenCalled()
    expect(runPreset).not.toHaveBeenCalled()
  })

  it('按需加载后仍无发现 → 本地提示先保存发现，不发对话、不伪造 pack', async () => {
    const { wrapper, education, sendChat, runPreset, loadFindings } = mountPanel()
    loadFindings.mockImplementation(async () => {
      education.findings = []
      return []
    })
    const createPack = vi.spyOn(education, 'createPack')

    await wrapper.findAll('.rw-agent__prompt')[3].trigger('click')
    await flushPromises()

    expect(loadFindings).toHaveBeenCalledWith('p1')
    expect(createPack).not.toHaveBeenCalled()
    expect(sendChat).not.toHaveBeenCalled()
    expect(runPreset).not.toHaveBeenCalled()
    expect(wrapper.find('.rw-agent__feedback').text()).toContain(
      '还没有可整理为知识包的发现',
    )
  })

  it('研究数据未就绪（datasets 失败、loaded=false）→ 本地提示，保留错误，不调用 loadFindings', async () => {
    const { wrapper, education, sendChat, runPreset, loadFindings } = mountPanel({
      loaded: false,
    })
    const datasetError = {
      code: 500,
      status: 500,
      message: 'AI 服务暂时不可用。',
      retryable: true,
    }
    education.error = datasetError
    const createPack = vi.spyOn(education, 'createPack')

    await wrapper.findAll('.rw-agent__prompt')[3].trigger('click')
    await flushPromises()

    // 绝不能在 datasets 失败时调用 loadFindings：它会清 error 但 loaded 仍 false。
    expect(loadFindings).not.toHaveBeenCalled()
    expect(createPack).not.toHaveBeenCalled()
    expect(sendChat).not.toHaveBeenCalled()
    expect(runPreset).not.toHaveBeenCalled()
    expect(education.error).toEqual(datasetError)
    expect(wrapper.find('.rw-agent__feedback').text()).toContain('研究数据尚未就绪')
    expect(wrapper.find('.rw-agent__feedback').text()).toContain('重试加载数据集')
  })
})
