// S4 图片附件端到端浏览器证据（真实 8100 + MinIO + LLM）。
// 用法：node frontend/e2e/_teacher-studio-s4-attachments.mjs
// 流程：登录 → Studio → 选择图片上传 → chip → 发送 → 等待 AI 回复与识别结果
//       → 展开识别结果 → 刷新确认缩略图仍在；截图与 console/network 摘要存档。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const OUT = path.join(ROOT, 'docs/superpowers/evidence/teacher-studio')
const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const PHONE = process.env.PHONE || '13800001007'
const SESSION = process.env.SESSION || 'a589db22-553e-4baf-babf-23423ed02a00'
const IMAGE =
  process.env.IMAGE || 'D:/zxsy教师端PPT+教案生成改造方案/evidence-scripts/trig-question.png'
const MESSAGE = process.env.MESSAGE || '这是我上传的例题图，请结合当前课件说明怎么讲'
fs.mkdirSync(OUT, { recursive: true })

const evidence = {
  started_at: new Date().toISOString(),
  base: BASE,
  phone: PHONE,
  session: SESSION,
  image: IMAGE,
  steps: [],
  checks: {},
  console_errors: [],
  network: [],
  network_errors: [],
}
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
const page = await context.newPage()
page.on('console', (m) => {
  if (m.type() === 'error') evidence.console_errors.push(m.text().slice(0, 500))
})
page.on('response', (r) => {
  const url = r.url()
  if (
    url.includes('/api/teacher-v3/upload/') ||
    url.includes('/prep/conversations/')
  ) {
    const item = { url: url.replace(BASE, ''), status: r.status(), method: r.request().method() }
    evidence.network.push(item)
    if (r.status() >= 400) evidence.network_errors.push(item)
  }
})

async function shot(name) {
  const file = path.join(OUT, `${name}.png`)
  await page.screenshot({ path: file, fullPage: false })
  evidence.steps.push({ step: name, file, at: new Date().toISOString() })
  return file
}

async function login() {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 4 && !demo; attempt++) {
    const btn = page.getByRole('button', { name: /获取验证码|秒后重试/ })
    await btn.click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch {
      await page.waitForTimeout(20000)
    }
  }
  if (!demo) throw new Error('未拿到演示验证码（可能被频控）')
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })
}

try {
  await login()
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/ppt`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.pc-composer__input', { timeout: 30000 })
  await page.waitForTimeout(2000)
  await shot('S4-00-initial')

  // 1) 选择图片 → 真实上传 → ready chip
  await page.setInputFiles('[data-testid="composer-file-input"]', IMAGE)
  await page.waitForSelector('[data-testid="composer-attachments"] .pc-composer__attachment.is-ready', {
    timeout: 60000,
  })
  const chipText = (await page.locator('[data-testid="composer-attachments"]').innerText())
    .replace(/\s+/g, ' ')
    .trim()
  evidence.checks.chipText = chipText
  await shot('S4-01-upload-chip')

  // 2) 发送带图消息（记录发送前 AI 消息数）
  const aiBefore = await page.locator('.pc-msg--ai').count()
  await page.fill('.pc-composer__input', MESSAGE)
  await page.getByRole('button', { name: '发送给 AI' }).click()
  await page.waitForSelector('.pc-msg--user [data-testid="attachment-card"]', { timeout: 30000 })
  const userMsg = page.locator('.pc-msg--user').last()
  await userMsg.scrollIntoViewIfNeeded()
  await page.waitForTimeout(400)
  await shot('S4-02-sent-optimistic')
  await userMsg.screenshot({ path: path.join(OUT, 'S4-02b-user-attachment.png') })
  evidence.steps.push({ step: 'S4-02b-user-attachment', file: path.join(OUT, 'S4-02b-user-attachment.png') })

  // 3) 等待 AI 回复（真实链路，最长 5 分钟）
  await page.waitForFunction(
    (before) => {
      const nodes = [...document.querySelectorAll('.pc-msg')]
      const lastUser = nodes.map((n) => n.classList.contains('pc-msg--user')).lastIndexOf(true)
      const after = nodes.slice(lastUser + 1).filter((n) => n.classList.contains('pc-msg--ai'))
      return after.length > 0 && after.length + before > before
    },
    aiBefore,
    { timeout: 300000 },
  )
  await page.waitForTimeout(1500)
  await page.locator('.pc-msg--ai').last().scrollIntoViewIfNeeded()
  await shot('S4-03-ai-reply')

  // 4) 等待附件识别结果（done/failed 都必须真实上屏）
  let status = ''
  try {
    await page.waitForFunction(
      () => {
        const els = [...document.querySelectorAll('[data-testid="attachment-status"]')]
        const last = els[els.length - 1]
        if (!last) return false
        const text = last.textContent || ''
        return text.includes('已识别') || text.includes('未识别')
      },
      { timeout: 180000 },
    )
  } catch {
    /* 记录现状，不伪造 */
  }
  status = (
    await page
      .locator('[data-testid="attachment-status"]')
      .last()
      .innerText()
      .catch(() => '')
  ).trim()
  evidence.checks.analysisStatus = status

  const toggle = page.locator('[data-testid="attachment-analysis-toggle"]').last()
  if (await toggle.count()) {
    await toggle.click()
    await page.waitForSelector('[data-testid="attachment-analysis"]', { timeout: 10000 })
    evidence.checks.analysisText = (
      await page.locator('[data-testid="attachment-analysis"]').last().innerText()
    )
      .replace(/\s+/g, ' ')
      .slice(0, 600)
    await page.locator('[data-testid="attachment-card"]').last().scrollIntoViewIfNeeded()
    await shot('S4-04-analysis-expanded')
    await page
      .locator('[data-testid="attachment-card"]')
      .last()
      .screenshot({ path: path.join(OUT, 'S4-04b-attachment-analysis.png') })
    evidence.steps.push({ step: 'S4-04b-attachment-analysis', file: path.join(OUT, 'S4-04b-attachment-analysis.png') })
  }

  // 5) 刷新：缩略图仍在（读取时重签 URL），识别状态持久化
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="attachment-card"]', { timeout: 30000 })
  await page.waitForTimeout(2500)
  const refresh = await page.evaluate(() => {
    const card = document.querySelector('[data-testid="attachment-card"]')
    const img = card?.querySelector('[data-testid="attachment-image"]')
    const statusEl = card?.querySelector('[data-testid="attachment-status"]')
    return {
      exists: !!card,
      imgSrc: img?.getAttribute('src') || null,
      imgLoaded: img ? img.complete && img.naturalWidth > 0 : false,
      status: (statusEl?.textContent || '').trim(),
      items: card?.querySelectorAll('[data-testid="attachment-item"]').length || 0,
    }
  })
  evidence.checks.afterRefresh = refresh
  await page.locator('[data-testid="attachment-card"]').last().scrollIntoViewIfNeeded()
  await shot('S4-05-after-refresh')
  await page
    .locator('[data-testid="attachment-card"]')
    .last()
    .screenshot({ path: path.join(OUT, 'S4-05b-card-after-refresh.png') })
  evidence.steps.push({ step: 'S4-05b-card-after-refresh', file: path.join(OUT, 'S4-05b-card-after-refresh.png') })

  const failures = []
  if (!refresh.exists) failures.push('刷新后附件卡不存在')
  if (!refresh.imgSrc || !refresh.imgSrc.startsWith('http')) failures.push('刷新后无签名缩略图 URL')
  if (!refresh.imgLoaded) failures.push('刷新后缩略图未加载')
  if (!/已识别|未识别/.test(refresh.status)) failures.push('刷新后识别状态缺失')
  if (evidence.network_errors.some((n) => n.url.includes('/upload/file')))
    failures.push('上传接口出现 >=400')
  evidence.checks.failures = failures
  evidence.checks.pass = failures.length === 0
} catch (e) {
  evidence.fatal = String(e)
  await shot('S4-failure').catch(() => {})
} finally {
  fs.writeFileSync(path.join(OUT, 'S4-evidence.json'), JSON.stringify(evidence, null, 2))
  await browser.close()
}
console.log(JSON.stringify({ pass: evidence.checks.pass, failures: evidence.checks.failures, status: evidence.checks.analysisStatus, afterRefresh: evidence.checks.afterRefresh, network_errors: evidence.network_errors, console_errors: evidence.console_errors.slice(0, 5), fatal: evidence.fatal }, null, 2))
