// 复用已完成的 v4 大题会话，复查动态图标签与读数（不重新求解、不注入答案）。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/big-problem'
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(90000)

await page.goto(`${base}/login`, { waitUntil: 'networkidle' })
await page.locator('#preferred-role').selectOption('student')
const smsTab = page.getByRole('tab', { name: '验证码登录' })
if (await smsTab.count()) await smsTab.click()
await page.locator('input.input[placeholder="请输入中国大陆手机号"]').fill('13800001001')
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

const conv = process.env.CONV
if (conv) {
  await page.goto(`${base}/dialog/${conv}`, { waitUntil: 'networkidle' })
} else {
  await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1200)
  const row = page.getByText('请带我一步步解图片中的题', { exact: false }).last()
  if (await row.count()) await row.click().catch(() => {})
}
await page.waitForTimeout(2500)

const figure = page.locator('.math-figure').last()
if (await figure.count()) {
  await figure.scrollIntoViewIfNeeded().catch(() => {})
  const dragBtn = page.getByText('可拖动', { exact: false }).last()
  if (await dragBtn.count()) await dragBtn.click().catch(() => {})
  await page.waitForTimeout(1200)
}
const fci = page.locator('.fci').last()
let text = ''
if (await fci.count()) {
  await fci.scrollIntoViewIfNeeded().catch(() => {})
  text = (await fci.textContent().catch(() => '')) || ''
  await fci.screenshot({ path: path.join(OUT, '09-figure-labels-fixed.png') }).catch(() => {})
}
console.log(JSON.stringify({ hasFigure: await figure.count(), text, url: page.url() }, null, 2))
await browser.close()
