// Round2 视觉补拍：高考真题库详情弹层（1440/1280/800）与教案图带。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const OUT = path.join(ROOT, 'docs/superpowers/evidence/teacher-prep-student-aligned/round2')
const BASE = process.env.BASE || 'http://127.0.0.1:5178'
const PHONE = process.env.PHONE || '13800001007'
const SESSION = process.env.SESSION || 'd25c4077-367d-4a14-a6c1-82e47d18c622'
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
  acceptDownloads: true,
})
const page = await context.newPage()
page.on('console', (m) => {
  if (m.type() === 'error') console.error('console:', m.text().slice(0, 300))
})
const errors = []
const report = {}
const api = []
page.on('response', (r) => {
  const url = r.url()
  if (url.includes('/lesson-plan/sync-figures') || url.includes('/exports')) {
    api.push({ url: url.replace(BASE, ''), status: r.status(), method: r.request().method() })
  }
})

async function shot(name) {
  const file = path.join(OUT, `${name}.png`)
  await page.screenshot({ path: file })
  return file
}

try {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 5 && !demo; attempt++) {
    await page.getByRole('button', { name: /获取验证码|秒后重试/ }).click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch {
      await page.waitForTimeout(18000)
    }
  }
  if (!demo) throw new Error('未拿到演示验证码')
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })

  await page.goto(`${BASE}/teacher-v3/bank/real-exams`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.real-exam-row', { timeout: 30000 })
  await page.waitForTimeout(1500)
  await page.locator('.real-exam-row').nth(1).click()
  await page.waitForSelector('[data-testid="real-exam-detail"]', { timeout: 15000 })
  await page.waitForTimeout(700)
  await shot('r2-20-bank-detail-1440')
  await page.locator('[data-testid="real-exam-detail"] button', { hasText: '关闭' }).click()
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.waitForTimeout(500)
  await page.locator('.real-exam-row').nth(1).click()
  await page.waitForSelector('[data-testid="real-exam-detail"]', { timeout: 15000 })
  await page.waitForTimeout(500)
  await shot('r2-21-bank-detail-1280')
  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(500)
  await shot('r2-22-bank-detail-800')

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/planedit`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.pc-doc', { timeout: 45000 })
  await page.waitForTimeout(1500)
  const before = await page.locator('[data-section="figures"] img').count()
  await page.getByRole('button', { name: '同步图片' }).click()
  await page.waitForTimeout(2500)
  const after = await page.locator('[data-section="figures"] img').count()
  await page.locator('[data-section="figures"]').scrollIntoViewIfNeeded()
  await page.waitForFunction(
    () => {
      const imgs = [...document.querySelectorAll('[data-section="figures"] img')]
      return imgs.length > 0 && imgs.every((i) => i.complete && i.naturalWidth > 0)
    },
    { timeout: 30000 },
  )
  await shot('r2-23-plan-figures-view')

  // 同步后 revision 必须已刷新：导出应一次 200，不再出现 409。
  await page.getByRole('button', { name: '导出', exact: true }).first().click()
  await page.waitForSelector('[role="dialog"][aria-label="导出课件与教案"]', { timeout: 15000 })
  const planCard = page.locator('.pc-export__card', { hasText: '教案 PDF' })
  await planCard.getByRole('button', { name: '开始导出' }).click()
  const downloadBtn = planCard.getByRole('button', { name: '下载文件' })
  await downloadBtn.waitFor({ state: 'visible', timeout: 180000 })
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 30000 }),
    downloadBtn.click(),
  ])
  const pdfPath = path.join(OUT, 'teacher-prep-round2-plan-after-reconcile.pdf')
  await download.saveAs(pdfPath)
  Object.assign(report, { before, after, pdf_bytes: fs.statSync(pdfPath).size, api })
} catch (e) {
  errors.push(e instanceof Error ? `${e.message}\n${e.stack}` : String(e))
  await shot('r2-visual-error').catch(() => {})
  process.exitCode = 1
} finally {
  fs.writeFileSync(
    path.join(OUT, 'round2-visual.json'),
    JSON.stringify({ errors, report }, null, 2),
  )
  await browser.close()
}
