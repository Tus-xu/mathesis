// 打开已完成精学报告并截图（验证“本题回顾”/名称）
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const CONV = process.env.CONV || '8dd070ac-cab1-4dae-a4b4-1db03f29a198'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/ux-audit-2026-12-04-r6'
fs.mkdirSync(OUT, { recursive: true })
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const login = await context.request.post(`${BASE}/api/auth/login`, { data: { phone: '13800001001', code: '123456' } })
const lb = await login.json()
if (lb.code !== 0) throw new Error(JSON.stringify(lb))
const page = await context.newPage()
await page.goto(`${BASE}/dialog/${CONV}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)
const report = page.locator('[data-journey-action="report"]').last()
console.log('report buttons', await report.count())
if (await report.count()) {
  await report.click()
  await page.waitForTimeout(2000)
  await page.locator('[data-journey-report]').last().scrollIntoViewIfNeeded()
  await page.screenshot({ path: path.join(OUT, 'report-completed.png') })
  console.log('TEXT', (await page.locator('[data-journey-report]').last().textContent()).slice(0, 500))
}
await context.close()
await browser.close()
