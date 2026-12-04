/**
 * Task 11 · 教育科研 landing 入口 + Agent 面板真实浏览器验收。
 *
 * 运行方式（本机）：
 *   1. 前端 dev server 需带 `VITE_EDUCATION_RESEARCH_ENABLED=1` 启动；
 *   2. `E2E_MOCK=0 pnpm exec playwright test e2e/research-education.spec.ts`
 *      （E2E_MOCK=0 关闭 Playwright 自带 mock webServer，复用已启动的 Vite）。
 *
 * 本 spec 用 `page.route` 模拟 `/api/auth/*` 与 `/api/research-vnext/*`，
 * 只验证**前端真实渲染与路由**；截图写入 SDD evidence 目录（不提交）。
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

async function installMocks(page: Page) {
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
      return json(route, { items: [DATASET] })
    }
    if (p === '/api/research-vnext/projects/p1/edu/analyses') {
      return json(route, { items: [] })
    }
    if (p === '/api/research-vnext/projects/p1/edu/findings') {
      return json(route, { items: [] })
    }
    if (p === '/api/research-vnext/projects/p1/edu/knowledge-packs') {
      return json(route, { items: [] })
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

    // 其他端点一律诚实空列表（本 spec 只验证入口与面板，不伪造数字）。
    return json(route, { items: [] })
  })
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
})
