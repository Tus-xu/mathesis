/**
 * Task 11 · 教育科研 landing 入口 + Agent 面板 + 端到端旅程真实浏览器验收。
 *
 * 运行方式（本机）：
 *   1. 前端 dev server 需带 `VITE_EDUCATION_RESEARCH_ENABLED=1` 启动；
 *   2. `E2E_MOCK=0 E2E_BASE_URL=http://127.0.0.1:<port> pnpm exec playwright test e2e/research-education.spec.ts`
 *      （E2E_MOCK=0 关闭 Playwright 自带 mock webServer，复用已启动的 Vite）。
 *
 * 本 spec 用 `page.route` 模拟 `/api/auth/*` 与 `/api/research-vnext/*`，
 * 验证**真实前端渲染、路由、写链路与状态更新**；截图写入 SDD evidence 目录（不提交）。
 *
 * 旅程覆盖两个由 UI 发起的写动作（final review I11）：
 *   - 研究数据集「新建快照」（真实 `POST /edu/datasets` → 列表出现新行）；
 *   - 分析结果「保存为发现」（真实 `POST /edu/findings` → 成果视图出现新发现）。
 * 其余知识包 / 审核 / 发布仍走真实 `createPack` → `reviewPack` → `publishPack` 链路。
 */
import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type Page, type Route } from '@playwright/test'

const PROJECT = {
  id: 'p1',
  name: '高中数学学情研究',
  description: '基于匿名聚合学情的教育科研项目',
  revision: 1,
  counts: { papers: 2, drafts: 1, notes: 3 },
}

const DATASET = {
  id: 'ds-1',
  project_id: 'p1',
  name: '天津高一学情快照',
  source: 'student_learning',
  window_start: '2026-09-01T00:00:00+00:00',
  window_end: '2026-11-01T00:00:00+00:00',
  sample_size: 412,
  record_count: 980,
  kps_count: 18,
  variables: [
    { name: 'kp_code', type: 'string', description: '知识点编码' },
    { name: 'mastery', type: 'number', description: '掌握度均值' },
  ],
  aggregates: {
    kps: [
      { kp_code: 'MATH-01', mastery: 0.62, sample: 412 },
      { kp_code: 'MATH-02', mastery: 0.48, sample: 398 },
    ],
    errors: [{ type: '符号错误', ratio: 0.31 }],
    gaps: [{ from: 'MATH-01', to: 'MATH-03', gap: 0.22 }],
    trend: {},
  },
  version: 'v1',
  status: 'ready',
  created_at: '2026-11-02T00:00:00+00:00',
  updated_at: '2026-11-02T00:00:00+00:00',
}

const DATASET_2 = {
  ...DATASET,
  id: 'ds-2',
  name: '十一月学情快照',
  sample_size: 358,
  record_count: 842,
  version: 'v2',
  aggregates: {
    ...DATASET.aggregates,
    kps: [{ kp_code: 'MATH-07', mastery: 0.71, sample: 358 }],
  },
  created_at: '2026-12-01T00:00:00+00:00',
  updated_at: '2026-12-01T00:00:00+00:00',
}

const FINDING = {
  id: 'finding-1',
  project_id: 'p1',
  analysis_id: 'analysis-1',
  title: '辅助角公式缺口',
  claim: '辅助角公式掌握度低于年级均值，建议增加变式练习。',
  evidence: [{ analysis_id: 'analysis-1', metric: 'gap', value: 0.31 }],
  applicability: '高一三角函数复习',
  suggestions: ['增加辅助角公式的变式练习'],
  limitations: ['仅覆盖本学期样本'],
  status: 'draft',
  created_at: '2026-12-03T00:00:00+00:00',
  updated_at: '2026-12-03T00:00:00+00:00',
}

type Json = Record<string, any>

interface MockState {
  datasets: Json[]
  analyses: Json[]
  findings: Json[]
  packs: Json[]
}

function emptyState(): MockState {
  return { datasets: [DATASET, DATASET_2], analyses: [], findings: [], packs: [] }
}

const EVIDENCE_DIR = path.resolve(
  process.cwd(),
  '..',
  '.superpowers',
  'sdd',
  '2026-12-04-education-research-integration',
  'evidence',
)

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

function nowIso(): string {
  return new Date().toISOString()
}

async function installMocks(page: Page, state: MockState = emptyState()) {
  const baseURL = process.env.E2E_BASE_URL || `http://localhost:${process.env.E2E_PORT || 5176}`
  await page.context().addCookies([
    { name: 'ma_csrf_researcher', value: 'e2e-csrf', url: baseURL },
  ])

  // 只拦截真正的 API 请求；`**/api/**` 会误伤 Vite 的 `/src/api/*.js` 模块请求。
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    async (route) => {
      const url = new URL(route.request().url())
      const p = url.pathname
      const method = route.request().method()

      if (p === '/api/auth/token/refresh') {
        return json(route, {
          code: 0,
          data: { access_token: 'e2e-access-token', active_role: 'researcher' },
        })
      }
      if (p === '/api/auth/me') {
        return json(route, {
          code: 0,
          data: {
            id: 'u-researcher',
            nickname: '研究者',
            active_role: 'researcher',
            onboarding_status: 'completed',
            roles: [{ role: 'researcher', status: 'approved' }],
          },
        })
      }

      if (p === '/api/research-vnext/projects' && method === 'GET') {
        return json(route, { items: [PROJECT] })
      }
      if (p === '/api/research-vnext/projects/p1') {
        return json(route, { project: PROJECT })
      }
      if (p === '/api/research-vnext/projects/p1/edu/datasets') {
        if (method === 'POST') {
          const input = route.request().postDataJSON() as Json
          const dataset: Json = {
            ...DATASET,
            id: `ds-${state.datasets.length + 1}`,
            name: input.name,
            window_start: input.window_start,
            window_end: input.window_end,
            version: 'v1',
            status: 'ready',
            created_at: nowIso(),
            updated_at: nowIso(),
          }
          state.datasets = [dataset, ...state.datasets]
          return json(route, { dataset }, 201)
        }
        return json(route, { items: state.datasets })
      }

      const root = '/api/research-vnext/projects/p1/edu'
      if (p === `${root}/analyses`) {
        if (method === 'POST') {
          const input = route.request().postDataJSON() as Json
          const analysis: Json = {
            id: 'analysis-1',
            project_id: 'p1',
            dataset_id: input.dataset_id,
            kind: input.kind,
            params: input.params ?? {},
            result: {
              kind: input.kind,
              status: 'ok',
              summary: '辅助角公式缺口 0.31，建议增加变式练习。',
              series: [
                { from: 'MATH-01', to: 'MATH-03', gap: 0.31, count: 412 },
              ],
              findings: ['辅助角公式缺口 0.31'],
              limitations: ['仅覆盖本学期样本'],
            },
            status: 'ok',
            created_at: nowIso(),
          }
          state.analyses = [analysis]
          return json(route, { analysis })
        }
        return json(route, { items: state.analyses })
      }

      if (p === `${root}/findings`) {
        if (method === 'POST') {
          const input = route.request().postDataJSON() as Json
          const finding = { ...FINDING, ...input, id: 'finding-1', updated_at: nowIso() }
          state.findings = [finding]
          return json(route, { finding })
        }
        return json(route, { items: state.findings })
      }

      if (p === `${root}/knowledge-packs`) {
        if (method === 'POST') {
          const input = route.request().postDataJSON() as Json
          const pack: Json = {
            id: 'pack-1',
            project_id: 'p1',
            finding_id: input.finding_id,
            title: input.title,
            claim: input.claim,
            evidence: input.evidence ?? [],
            applicability: input.applicability ?? '',
            suggestions: input.suggestions ?? [],
            limitations: input.limitations ?? [],
            review_checks: {},
            status: 'draft',
            reviewer: '',
            knowledge_doc_id: null,
            created_at: nowIso(),
            updated_at: nowIso(),
          }
          state.packs = [pack]
          return json(route, { pack })
        }
        return json(route, { items: state.packs })
      }

      if (p === `${root}/knowledge-packs/pack-1/review`) {
        const input = route.request().postDataJSON() as Json
        const pack = {
          ...state.packs[0],
          review_checks: input.checks ?? {},
          status: input.decision === 'approve' ? 'approved' : 'rejected',
          reviewer: '当前研究者',
          updated_at: nowIso(),
        }
        state.packs = [pack]
        return json(route, { pack })
      }

      if (p === `${root}/knowledge-packs/pack-1/publish`) {
        const pack = {
          ...state.packs[0],
          status: 'published',
          knowledge_doc_id: 'doc-edu-1',
          updated_at: nowIso(),
        }
        state.packs = [pack]
        return json(route, { knowledge_doc_id: 'doc-edu-1', pack_id: 'pack-1' })
      }

      if (p === '/api/research-vnext/projects/p1/agent/chat') {
        if (method === 'POST') {
          return json(route, { session_id: 's1', reply: null, timeline: [] })
        }
        return json(route, { session_id: null, timeline: [] })
      }
      if (p === '/api/research-vnext/projects/p1/agent/tasks') {
        return json(route, { items: [] })
      }

      // 其他端点一律诚实空列表（本 spec 只验证入口 / 面板 / 已 mock 的成果链路）。
      return json(route, { items: [] })
    },
  )
}

function collectConsoleErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(`console: ${msg.text()}`)
  })
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`))
  return errors
}

async function openLanding(page: Page) {
  await page.goto('/research-workspace', { waitUntil: 'domcontentloaded' })
  await expect(page.locator('[data-test="education-entry"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.rl-path')).toHaveCount(4)
}

async function captureLanding(page: Page, name: string) {
  await page.locator('.rl-start').scrollIntoViewIfNeeded()
  await page.locator('.rl-start').screenshot({ path: path.join(EVIDENCE_DIR, name) })
}

test.describe('education research · landing + agent', () => {
  test.beforeAll(() => {
    fs.mkdirSync(EVIDENCE_DIR, { recursive: true })
  })

  test('landing 第四卡「教育科研」在 1440 / 1672 可见并进入教育科研工作区', async ({ page }) => {
    const errors = collectConsoleErrors(page)
    await installMocks(page)

    for (const width of [1440, 1672]) {
      await page.setViewportSize({ width, height: 960 })
      await openLanding(page)
      const entry = page.locator('[data-test="education-entry"]')
      await expect(entry).toContainText('教育科研')
      await expect(page.locator('.rl-start .rl-section-head')).toContainText('四种开始方式')
      await captureLanding(page, `landing-education-${width}.png`)
    }

    await page.setViewportSize({ width: 1440, height: 960 })
    await page.locator('[data-test="education-entry"]').click()
    await expect(page).toHaveURL(/\/research-workspace\/p1\/education$/)
    expect(errors).toEqual([])
  })

  test('教育科研 Agent 面板：四项教育预设 + 数据集/分析/样本 chips，无 console 错误', async ({ page }) => {
    const errors = collectConsoleErrors(page)
    await installMocks(page)

    for (const width of [1440, 1672]) {
      await page.setViewportSize({ width, height: 960 })
      await page.goto('/research-workspace/p1/education', { waitUntil: 'domcontentloaded' })

      const panel = page.locator('[data-rw-agent]')
      await expect(panel).toBeVisible({ timeout: 20_000 })
      await expect(panel).toContainText('基于数据集、分析与成果知识包')

      const prompts = panel.locator('.rw-agent__prompt')
      await expect(prompts).toHaveCount(4, { timeout: 20_000 })
      await expect(prompts.nth(0)).toContainText('解读分析')
      await expect(prompts.nth(1)).toContainText('提出假设')
      await expect(prompts.nth(2)).toContainText('偏差检查')
      await expect(prompts.nth(3)).toContainText('整理知识包')

      const chips = panel.locator('.rw-ctx__chip')
      await expect(chips.filter({ hasText: '数据集' })).toHaveCount(1)
      await expect(chips.filter({ hasText: '当前分析' })).toHaveCount(1)
      await expect(chips.filter({ hasText: '样本 N=412' })).toHaveCount(1)
      await expect(panel).not.toContainText('main.tex')
      await expect(panel).not.toContainText('当前 Section')

      await panel.screenshot({ path: path.join(EVIDENCE_DIR, `education-agent-${width}.png`) })
    }

    expect(errors).toEqual([])
  })

  test('完整成果链路：选快照 → 分析 → 发现 → 知识包 → 审核 → 发布 → 消费预览', async ({ page }) => {
    const errors = collectConsoleErrors(page)
    const state = emptyState()
    await installMocks(page, state)
    await page.setViewportSize({ width: 1440, height: 960 })
    await page.goto('/research-workspace/p1/education', { waitUntil: 'domcontentloaded' })

    // 1. 数据集：先通过 UI「新建快照」（真实 POST /edu/datasets），再选第二份 ready 快照
    await page.locator('[data-edu-nav]').nth(1).click()
    await expect(page.locator('[data-edu-view="datasets"]')).toBeVisible({ timeout: 20_000 })
    const snapshots = page.locator('[data-edu-snapshot]')
    await expect(snapshots).toHaveCount(2)

    await page.locator('[data-test="new-snapshot"]').click()
    await page.locator('[data-test="snapshot-name"]').fill('十二月学情快照')
    await page.locator('[data-test="snapshot-submit"]').click()
    await expect(snapshots).toHaveCount(3, { timeout: 20_000 })
    await expect(
      page.locator('[data-edu-snapshot]').filter({ hasText: '十二月学情快照' }),
    ).toHaveCount(1)

    await snapshots.filter({ hasText: '十一月学情快照' }).click()
    await expect(page.locator('[data-edu-dataset-detail]')).toContainText('十一月学情快照')
    await page.locator('[data-edu-create-analysis]').click()

    // 2. 分析：第二份快照 + 前置缺口 → 运行分析（真实 POST /analyses）
    await expect(page.locator('[data-edu-view="analysis"]')).toBeVisible()
    await expect(page.locator('[data-test="dataset-select"]')).toHaveValue('ds-2')
    await page.locator('[data-test="kind-gaps"]').click()
    await page.locator('[data-test="run-analysis"]').click()
    await expect(page.locator('[data-test="analysis-row"]')).toHaveCount(1, { timeout: 20_000 })
    await expect(page.locator('.rw-analysis__summary')).toContainText('辅助角公式缺口 0.31')
    await expect(page.locator('[data-test="gap-row"]')).toHaveCount(1)

    // 3. 发现：分析结果「保存为发现」（真实 POST /findings），保存后自动进入成果视图
    await page.locator('[data-test="save-finding"]').click()
    await expect(page.locator('[data-edu-view="findings"]')).toBeVisible({ timeout: 20_000 })
    await expect(page.locator('[data-test="finding-row"]')).toHaveCount(1, { timeout: 20_000 })
    await expect(page.locator('[data-test="finding-detail"]')).toContainText('辅助角公式缺口')

    // 4. 知识包：用当前发现创建（真实 POST /knowledge-packs）
    await page.locator('[data-test="create-pack"]').click()
    await expect(page.locator('[data-test="pack-detail"]')).toBeVisible({ timeout: 20_000 })
    await expect(page.locator('[data-test="review-panel"]')).toBeVisible()

    // 5. 审核：三项检查全真 → 通过（真实 POST /review）
    await page.locator('[data-test="check-authenticity"]').check()
    await page.locator('[data-test="check-math_correctness"]').check()
    await page.locator('[data-test="check-applicability"]').check()
    await expect(page.locator('[data-test="approve"]')).toBeEnabled()
    await page.locator('[data-test="approve"]').click()
    await expect(page.locator('[data-test="review-panel"]')).toContainText('已通过', { timeout: 20_000 })
    await expect(page.locator('[data-test="publish"]')).toBeEnabled()

    // 6. 发布：写知识库回调后 store 就地变为 published（真实 POST /publish）
    await page.locator('[data-test="publish"]').click()
    await expect(page.locator('[data-test="knowledge-doc"]')).toContainText('doc-edu-1', {
      timeout: 20_000,
    })

    // 7. 消费预览：同一 pack 字段派生学生 / 教师预览
    const preview = page.locator('[data-test="consumption-preview"]')
    await expect(preview).toBeVisible()
    await expect(preview).toContainText('已进入知识库')
    await expect(page.locator('[data-test="student-card"]')).toContainText('辅助角公式缺口')
    // 适用范围来自「保存为发现」时的分析快照，而不是任何硬编码文案。
    await expect(page.locator('[data-test="teacher-card"]')).toContainText('十一月学情快照')
    await preview.screenshot({
      path: path.join(EVIDENCE_DIR, 'education-journey-consumption-1440.png'),
    })

    await page.locator('[data-edu-view="findings"]').screenshot({
      path: path.join(EVIDENCE_DIR, 'education-journey-published-1440.png'),
    })
    expect(errors).toEqual([])
  })
})
