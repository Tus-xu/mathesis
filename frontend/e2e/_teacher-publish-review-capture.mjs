// 发布审阅对话框真实截图：登录 → /overview → 打开发布 → 断言 review 渲染。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = 'D:/zxsy-math-arena/docs/superpowers/evidence/teacher-studio'
const PHONE = process.env.PHONE || '13800001007'
const SESSION = process.env.SESSION || 'a589db22-553e-4baf-babf-23423ed02a00'
fs.mkdirSync(OUT, { recursive: true })
const evidence = { steps: [], errors: [] }
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
page.on('console', (m) => { if (m.type() === 'error') evidence.errors.push(m.text().slice(0, 300)) })

try {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let i = 0; i < 3 && !demo; i++) {
    await page.getByRole('button', { name: /获取验证码|秒后重试/ }).click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch { await page.waitForTimeout(20000) }
  }
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })

  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/overview`, { waitUntil: 'domcontentloaded' })
  // 等当前会话加载完成（背景课时必须与审阅对象一致，避免旧会话残影）。
  await page.waitForFunction(() => document.body.innerText.includes('5.4.1 正弦函数'), { timeout: 30000 })
  await page.waitForSelector('[data-testid="ov-publish"]', { timeout: 20000 })
  await page.getByTestId('ov-publish').click()
  await page.waitForSelector('[data-testid="publish-dialog"]', { timeout: 10000 })
  await page.waitForSelector('[data-testid="publish-review"]', { timeout: 15000 })
  await page.waitForTimeout(1500)
  const reviewText = await page.getByTestId('publish-review').innerText()
  evidence.reviewText = reviewText.slice(0, 800)
  const submitDisabled = await page.getByTestId('publish-submit').isDisabled()
  evidence.submitDisabled = submitDisabled
  await page.screenshot({ path: path.join(OUT, 'S6-publish-review.png') })
  evidence.steps.push({ step: 'publish-review', file: path.join(OUT, 'S6-publish-review.png') })
} catch (e) {
  evidence.fatal = String(e)
  await page.screenshot({ path: path.join(OUT, 'S6-publish-review-failure.png') }).catch(() => {})
} finally {
  fs.writeFileSync(path.join(OUT, 'S6-publish-review-evidence.json'), JSON.stringify(evidence, null, 2))
  await browser.close()
}
console.log(JSON.stringify(evidence, null, 2).slice(0, 4000))
