// 练题中心 · 真题题库接入视觉复核
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/practice-bank-2026-12-04'
fs.mkdirSync(OUT, { recursive: true })
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const login = await context.request.post(`${BASE}/api/auth/login`, {
  data: { phone: '13800001001', code: '123456' },
})
const lb = await login.json()
if (lb.code !== 0) throw new Error(JSON.stringify(lb))
const page = await context.newPage()
const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 200)) })
try {
  await page.goto(`${BASE}/practice`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(2500)
  await page.screenshot({ path: path.join(OUT, 'practice-home.png') })
  await page.getByRole('button', { name: /自己选题/ }).first().click()
  await page.waitForTimeout(800)
  await page.locator('details.kp-catalog summary').click()
  await page.waitForTimeout(500)
  const rows = await page.locator('details.kp-catalog div').allTextContents()
  const withBank = rows.filter((x) => /真题\s*\d+/.test(x)).slice(0, 10)
  await page.screenshot({ path: path.join(OUT, 'practice-kp-catalog.png') })
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify({ withBank, errors }, null, 2))
  console.log('PRACTICE_BANK', JSON.stringify({ withBank: withBank.slice(0, 5), errors }))
} catch (e) {
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify({ error: String(e), errors }, null, 2))
  await page.screenshot({ path: path.join(OUT, 'error.png') }).catch(() => {})
  console.error('PRACTICE_ERROR', String(e))
} finally {
  await context.close()
  await browser.close()
}
