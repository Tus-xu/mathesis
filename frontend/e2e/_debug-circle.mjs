// 手动排障脚本（不属于 CI / Playwright e2e 套件）：
// 学生登录 → 打开对话页 → 打印可见输入控件、页面文本与控制台错误 → 截图。
// 用途：圈画/对话页 UI 异常时快速确认页面是否挂载、选择器是否变化。
// 运行：BASE=http://127.0.0.1:5176 PHONE=13800001006 OUTDIR=... node e2e/_debug-circle.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const phone = process.env.PHONE || '13800001006'
const outdir = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/circle'
fs.mkdirSync(outdir, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
const logs = []
page.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') logs.push(`${m.type()}: ${m.text()}`) })
page.on('pageerror', (e) => logs.push(`pageerror: ${e.message}`))
page.setDefaultTimeout(30000)

await page.goto(`${base}/login`, { waitUntil: 'networkidle' })
await page.locator('#preferred-role').selectOption('student')
const smsTab = page.getByRole('tab', { name: '验证码登录' })
if (await smsTab.count()) await smsTab.click()
await page.locator('input.input[placeholder="请输入中国大陆手机号"]').fill(phone)
await page.getByRole('button', { name: '获取验证码' }).click()
const demoNote = page.locator('.demo-note')
await demoNote.waitFor({ timeout: 8000 })
const demoCode = (await demoNote.textContent()).replace(/\D/g, '').slice(0, 6)
console.log('code', demoCode)
await page.locator('#auth-otp').fill(demoCode)
await page.getByRole('button', { name: /安全登录/ }).click()
await page.waitForURL((u) => !String(u).includes('/login'), { timeout: 30000 })
console.log('after login url', page.url())

await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)
console.log('dialog url', page.url())
console.log('inputs', await page.locator('input[type=file]').count(), 'ci-ta', await page.locator('.ci-ta').count(), 'chatinput', await page.locator('.chat-input').count())
console.log('body text head', (await page.locator('body').innerText()).slice(0, 800).replace(/\s+/g, ' '))
await page.screenshot({ path: path.join(outdir, '_debug-dialog.png') })
console.log('console logs', JSON.stringify(logs.slice(-20), null, 2))

await browser.close()
