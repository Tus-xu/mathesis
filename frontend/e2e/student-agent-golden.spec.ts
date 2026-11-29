import { test, expect, type Page } from '@playwright/test'
import fs from 'node:fs'

/**
 * 学生端单 Agent：真实后端视觉验收（设计 §8.3）。
 * 运行：
 *   E2E_BASE_URL=http://127.0.0.1:5176 pnpm exec playwright test -c playwright.visual.config.ts
 *
 * 认证：走真实密码登录（httpOnly refresh cookie + csrf cookie，request fixture 与
 * browser context 共享 cookie）。测试账号由本地 dev DB 预置（onboarding=completed）。
 *
 * 每场景截四态：01-initial / 02-typed / 03-streaming / 04-result，并记录 console 错误。
 * 截图只作视觉证据；DB 终态断言由 services/api/tests/test_student_agent_integration.py 承担。
 */

const PHONE = '13800001001'
const PASSWORD = 'MathArenaDemo2026!'
const OUT = 'e2e/visual_acceptance'

async function login(page: Page): Promise<void> {
  const r = await page.context().request.post('/api/auth/login/password', {
    data: { phone: PHONE, password: PASSWORD, preferred_role: 'student' },
  })
  const j = await r.json().catch(() => ({}))
  expect(r.ok() && j?.code === 0, `password login failed: ${JSON.stringify(j).slice(0, 200)}`).toBeTruthy()
}

async function sendAndCapture(page: any, dir: string, message: string) {
  fs.mkdirSync(dir, { recursive: true })
  const errors: string[] = []
  page.on('console', (m: any) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  page.on('pageerror', (e: any) => errors.push(String(e)))
  await page.goto('/dialog', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('#app')
  await page.waitForSelector('textarea', { timeout: 30_000 })
  await page.screenshot({ path: `${dir}/01-initial.png`, fullPage: false })
  await page.locator('textarea').first().fill(message)
  await page.screenshot({ path: `${dir}/02-typed.png`, fullPage: false })
  await page.locator('.ci-send').click()
  await page.waitForSelector('.dialog-messages .msg-row', { timeout: 30_000 })
  // 流式开始：发送键被「停止」按钮替换；截流式态后再等它消失（生成结束）。
  await page.waitForSelector('.ci-stop', { timeout: 30_000 })
  await page.screenshot({ path: `${dir}/03-streaming.png`, fullPage: false })
  await page.waitForSelector('.ci-stop', { state: 'detached', timeout: 200_000 })
  await page.waitForTimeout(800)
  await page.screenshot({ path: `${dir}/04-result.png`, fullPage: false })
  const bubbles = await page.locator('.dialog-messages .msg-row').count()
  expect(bubbles).toBeGreaterThan(0)
  fs.writeFileSync(`${dir}/console-errors.json`, JSON.stringify(errors, null, 2))
  const fatal = errors.filter((e) => /Uncaught|TypeError|ReferenceError/.test(e))
  expect(fatal, fatal.join('\n')).toHaveLength(0)
}

test.describe.configure({ mode: 'serial' })

test('G01 引导起步：真实后端四态视觉 + console 无致命错误', async ({ page }) => {
  await login(page)
  await sendAndCapture(page, `${OUT}/g01_guided_start`, '我想先自己想：解方程 x^2-5x+6=0，先给点提示别直接给答案')
})

test('G03 知识检索：工具进度面板可见（真实后端）', async ({ page }) => {
  await login(page)
  await sendAndCapture(page, `${OUT}/g03_knowledge_tool`, '先查一下教材里一元二次方程求根公式的说明，只查资料，不要直接解题')
})

test('G12 韧性：懒加载失败可恢复，最终不白屏（真实后端）', async ({ page }) => {
  await login(page)
  const dir = `${OUT}/g12_no_white_screen`
  fs.mkdirSync(dir, { recursive: true })
  await page.goto('/dialog', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('#app')
  // 若命中"页面未能加载"兜底（chunk 失败自愈屏），点击重新进入并等待真实内容恢复。
  const fallback = page.getByText('页面未能加载')
  if (await fallback.count()) {
    await page.screenshot({ path: `${dir}/00-chunk-fallback.png` })
    await page.getByRole('button', { name: /重新进入/ }).click().catch(() => {})
  }
  await page.waitForSelector('textarea', { timeout: 30_000 })
  const children = await page.locator('#app').evaluate((el: Element) => el.children.length)
  expect(children).toBeGreaterThan(0)
  await page.screenshot({ path: `${dir}/01-initial.png` })
})


async function sendOne(page: any, message: string) {
  await page.locator('textarea').first().fill(message)
  await page.locator('.ci-send').click()
  await page.waitForSelector('.ci-stop', { timeout: 30_000 })
  await page.waitForSelector('.ci-stop', { state: 'detached', timeout: 200_000 })
  await page.waitForTimeout(300)
}

test('KB 真检索：命中本人资料并给出出处', async ({ page }) => {
  await login(page)
  await sendAndCapture(page, `${OUT}/kb_retrieve_real`, '从我的资料里找一下一元二次方程求根公式的原文，并给出出处。')
})

test('知识图谱：查询前置知识链', async ({ page }) => {
  await login(page)
  await sendAndCapture(page, `${OUT}/graph_prereq`, '用知识图谱查一下「一元二次方程求根公式」这个知识点，需要先掌握哪些前置知识？')
})

test('高强度多轮对话：连续 6 轮上下文连续、无报错', async ({ page }) => {
  await login(page)
  const dir = `${OUT}/multiturn_6`
  fs.mkdirSync(dir, { recursive: true })
  const errors: string[] = []
  page.on('console', (m: any) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e: any) => errors.push(String(e)))
  await page.goto('/dialog', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('textarea', { timeout: 30_000 })
  const turns = [
    '从我的资料里找一下一元二次方程求根公式。',
    '那判别式大于0代表什么？',
    '举个判别式等于0的例子。',
    '用一句话总结判别式的作用。',
    '回到 x^2-5x+6=0，用因式分解怎么做？',
    '帮我出一道同类型的变式题练练。',
  ]
  for (const m of turns) await sendOne(page, m)
  await page.screenshot({ path: `${dir}/final.png`, fullPage: false })
  const threadText = await page.locator('.dialog-messages').innerText()
  expect(threadText).not.toContain('服务繁忙')
  expect(threadText).not.toContain('全部模型调用失败')
  const bubbles = await page.locator('.dialog-messages .msg-row').count()
  expect(bubbles).toBeGreaterThanOrEqual(10)
  fs.writeFileSync(`${dir}/console-errors.json`, JSON.stringify(errors, null, 2))
  expect(errors.filter((e) => /Uncaught|TypeError|ReferenceError/.test(e)), errors.join('\n')).toHaveLength(0)
})

test('知识图谱页面：/me?tab=graph 渲染', async ({ page }) => {
  await login(page)
  const dir = `${OUT}/graph_page`
  fs.mkdirSync(dir, { recursive: true })
  await page.goto('/me?tab=graph', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('#app')
  await page.waitForTimeout(2500)
  await page.screenshot({ path: `${dir}/01-graph.png`, fullPage: false })
})


test('变式出题：真实生成题卡', async ({ page }) => {
  await login(page)
  const dir = `${OUT}/practice_variant`
  fs.mkdirSync(dir, { recursive: true })
  const errors: string[] = []
  page.on('console', (m: any) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e: any) => errors.push(String(e)))
  await page.goto('/dialog', { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('textarea', { timeout: 30_000 })
  await sendOne(page, '帮我出一道同类型的变式题练练。')
  const text = await page.locator('.dialog-messages').innerText()
  await page.screenshot({ path: `${dir}/04-result.png`, fullPage: false })
  fs.writeFileSync(`${dir}/console-errors.json`, JSON.stringify(errors, null, 2))
  expect(text).not.toContain('服务繁忙')
  expect(errors.filter((e) => /Uncaught|TypeError|ReferenceError/.test(e)), errors.join('\n')).toHaveLength(0)
})
