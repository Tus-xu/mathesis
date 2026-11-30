// 最终附件视觉：紫色教师气泡内图片 + 识别结果展开（真实数据）。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
const BASE = 'http://127.0.0.1:5176'
const OUT = 'D:/zxsy-math-arena/docs/superpowers/evidence/teacher-studio'
const SESSION = 'a589db22-553e-4baf-babf-23423ed02a00'
const PHONE = '13800001007'
fs.mkdirSync(OUT, { recursive: true })
const ev = { steps: [], errors: [] }
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
page.on('console', (m) => { if (m.type() === 'error') ev.errors.push(m.text().slice(0, 200)) })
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
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/ppt`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="attachment-card"]', { timeout: 30000 })
  await page.getByTestId('attachment-card').first().scrollIntoViewIfNeeded()
  await page.waitForTimeout(800)
  const bubbleBg = await page.evaluate(() => {
    const b = document.querySelector('.pc-msg--user .pc-msg__bubble')
    return b ? getComputedStyle(b).backgroundColor : null
  })
  ev.bubbleBg = bubbleBg
  await page.screenshot({ path: `${OUT}/final-attachment-bubble.png` })
  ev.steps.push('final-attachment-bubble')
  const toggle = page.getByTestId('attachment-analysis-toggle').first()
  if (await toggle.count()) {
    await toggle.click()
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${OUT}/final-attachment-analysis.png` })
    ev.steps.push('final-attachment-analysis')
  }
} catch (e) {
  ev.fatal = String(e)
  await page.screenshot({ path: `${OUT}/final-attachment-failure.png` }).catch(() => {})
} finally {
  fs.writeFileSync(`${OUT}/final-attachment-evidence.json`, JSON.stringify(ev, null, 2))
  await browser.close()
}
console.log(JSON.stringify(ev, null, 2).slice(0, 2500))
