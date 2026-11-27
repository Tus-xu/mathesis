// 打开既有会话，滚动到完成卡并单独截图（视觉验收证据补拍；不改产品）。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/complete-shots'
const phone = process.env.PHONE || '13800001005'
const conv = process.env.CONV || ''
fs.mkdirSync(OUT, { recursive: true })
if (!conv) throw new Error('CONV is required')

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(60000)

await page.goto(`${base}/login`, { waitUntil: 'networkidle' })
await page.locator('#preferred-role').selectOption('student')
const smsTab = page.getByRole('tab', { name: '验证码登录' })
if (await smsTab.count()) await smsTab.click()
await page.locator('input.input[placeholder="请输入中国大陆手机号"]').fill(phone)
const demoNote = page.locator('.demo-note')
let demoCode = ''
for (let attempt = 0; attempt < 3 && !demoCode; attempt += 1) {
  await page.getByRole('button', { name: '获取验证码' }).click()
  try {
    await demoNote.waitFor({ timeout: 5000 })
    demoCode = (await demoNote.textContent()).replace(/\D/g, '').slice(0, 6)
  } catch {
    await page.waitForTimeout(65000)
  }
}
if (!demoCode) throw new Error('demo sms code not received')
await page.locator('#auth-otp').fill(demoCode)
await page.getByRole('button', { name: /安全登录/ }).click()
await page.waitForURL((u) => !String(u).includes('/login'), { timeout: 30000 })

await page.goto(`${base}/dialog/${conv}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(1500)
const card = page.locator('.soc-complete').last()
await card.waitFor({ timeout: 30000 })
await card.scrollIntoViewIfNeeded().catch(() => {})
await page.waitForTimeout(500)
await card.screenshot({ path: path.join(OUT, 'complete-card.png') }).catch(() => {})
await page.screenshot({ path: path.join(OUT, 'complete-viewport.png'), fullPage: false })
const text = await card.textContent().catch(() => '')
fs.writeFileSync(path.join(OUT, 'complete-card.txt'), text || '')
console.log(JSON.stringify({ ok: true, conv, chars: (text || '').length }, null, 2))
await browser.close()
