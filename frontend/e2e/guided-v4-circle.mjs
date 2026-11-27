// 图片圈画正负对照（真实上传 + 原图 lasso + 后端判定），不注入答案。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/circle'
const FIXTURE = 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/fixtures/2014-zhejiang-q21.png'
const phone = process.env.PHONE || '13800001001'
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

// 新号码首次登录会强制进学习档案；脚本侧补全，保证能到达 /dialog（不改产品）
async function completeOnboardingIfNeeded() {
  if (!String(page.url()).includes('/onboarding/student')) return
  await page.locator('#nickname').fill('视觉验收学生')
  await page.locator('#stage').selectOption('高中')
  await page.locator('#grade').fill('高二')
  await page.getByRole('button', { name: '进入学习空间' }).click()
  await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
}
await completeOnboardingIfNeeded()

async function snapshot() {
  return page.evaluate(() => ({
    body: (document.querySelector('.dialog-messages')?.textContent || '')
      .replace(/\s+/g, ' ').trim().slice(-1000),
    lassoCount: document.querySelectorAll('.ix-an-lasso:not(.drafting)').length,
    form: document.querySelector('.soc-ix:not(.used)')?.getAttribute('data-soc-ix-form') || null,
  }))
}

async function runCase(label, box) {
  await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(700)
  await page.locator('input[type=file]').first().setInputFiles(FIXTURE)
  await page.waitForTimeout(1200)
  for (let i = 0; i < 60; i += 1) {
    if (!(await page.locator('.ci-hint-wait').count())) break
    await page.waitForTimeout(1000)
  }
  await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 90000 }).catch(() => {})
  await page.locator('.ci-ta').fill('请带我一步步解这道题。')
  await page.locator('.ci-send').click()
  const wrap = page.locator('.ix-an-imgwrap').last()
  await wrap.waitFor({ timeout: 60000 })
  await page.waitForTimeout(800)
  const bb = await wrap.boundingBox()
  if (!bb) throw new Error('lasso wrap has no box')
  const x1 = bb.x + bb.width * box[0]
  const y1 = bb.y + bb.height * box[1]
  const x2 = bb.x + bb.width * (box[0] + box[2])
  const y2 = bb.y + bb.height * (box[1] + box[3])
  await page.mouse.move(x1, y1)
  await page.mouse.down()
  await page.mouse.move(x2, y2, { steps: 10 })
  await page.mouse.up()
  await page.waitForTimeout(500)
  const card = page.locator('.soc-ix:not(.used)[data-soc-ix-form="annotate"]').last()
  await card.locator('.ix-submit').click().catch(() => {})
  // 先抓圈画判定刚返回时的正文（随后流程可能自动进入 triage，冲掉判定文案）
  await page.waitForTimeout(2200)
  const immediate = await snapshot()
  await page.waitForTimeout(5000)
  const snap = await snapshot()
  await page.screenshot({ path: path.join(OUT, `${label}.png`), fullPage: false })
  return { ...snap, annotateFeedback: immediate.body.slice(-700) }
}

const positive = process.env.ONLY_NEG ? { skipped: true } : await runCase('01-positive-circle', [0.06, 0.06, 0.82, 0.46])
const negative = await runCase('02-negative-blank', [0.01, 0.45, 0.09, 0.30])
console.log(JSON.stringify({ positive, negative, errors: [] }, null, 2))
await browser.close()
