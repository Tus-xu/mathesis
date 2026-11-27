// v4 插问优先黑箱验收：引导中问知识点 → 先回答/回溯 → 按钮恢复原题 → 不消耗步数。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/interrupt'
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(90000)
const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 200)) })

async function observe() {
  return page.evaluate(() => {
    const pick = (sel) => [...document.querySelectorAll(sel)]
    return {
      choices: pick('.soc-choices').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      waits: pick('.soc-wait').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      qa: pick('[data-soc-qa]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      resume: pick('[data-soc-resume]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      backtrack: pick('.soc-backtrack').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      backtrackPanel: (document.querySelector('.sb-panel')?.textContent || '')
        .replace(/\s+/g, ' ').trim(),
      bodyTail: (document.querySelector('.dialog-messages')?.textContent || '')
        .replace(/\s+/g, ' ').trim().slice(-1200),
    }
  })
}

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

await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)
await page.locator('.ci-ta').fill('已知椭圆 C: x^2/25 + y^2/9 = 1，求椭圆 C 的离心率。')
await page.locator('.ci-send').click()

let observed = null
for (let i = 0; i < 180; i += 1) {
  await page.waitForTimeout(1000)
  observed = await observe()
  if (observed.waits.length) break
  const liveAnnotate = page.locator('.soc-ix:not(.used)[data-soc-ix-form="annotate"]').last()
  if (await liveAnnotate.count()) {
    const skipBtn = liveAnnotate.locator('.si-skip')
    if (await skipBtn.count()) {
      await skipBtn.click().catch(() => {})
      await page.waitForTimeout(1500)
      continue
    }
  }
  const liveRestate = page.locator('.soc-ix:not(.used)[data-soc-ix-form="restate_check"]').last()
  if (await liveRestate.count()) {
    await liveRestate.locator('.ix-rs-all').click().catch(() => {})
    await liveRestate.locator('.ix-submit').click().catch(() => {})
    await page.waitForTimeout(1500)
    continue
  }
}
if (observed.waits.length) {
  const waitCard = page.locator('.soc-wait').last()
  for (let i = 0; i < 150; i += 1) {
    await page.waitForTimeout(1000)
    if (await waitCard.getAttribute('data-wait-ready').catch(() => null) === '1') break
  }
  const primary = waitCard.locator('.sw-btn.primary')
  if (await primary.count()) await primary.click().catch(() => {})
}
for (let i = 0; i < 60; i += 1) {
  await page.waitForTimeout(1000)
  observed = await observe()
  if (observed.choices.length) break
}
await page.screenshot({ path: path.join(OUT, '01-before-question.png'), fullPage: false })

const movesBefore = observed.choices.length
await page.locator('.ci-ta').fill('离心率怎么求？')
await page.locator('.ci-send').click()
for (let i = 0; i < 90; i += 1) {
  await page.waitForTimeout(1000)
  observed = await observe()
  if (observed.qa.length || observed.backtrack.length) break
}
if (observed.backtrack.length) {
  const expand = page.getByRole('button', { name: /展开看看|再看一次/ }).last()
  if (await expand.count()) await expand.click().catch(() => {})
  await page.waitForTimeout(1200)
  observed = await observe()
  await page.screenshot({ path: path.join(OUT, '02b-backtrack-open.png'), fullPage: false })
}
await page.screenshot({ path: path.join(OUT, '02-question-answered.png'), fullPage: false })

let resumed = false
if (observed.resume.length || observed.backtrack.length) {
  const modalResume = page.locator('.sb-panel [data-sb-action="resume"]').last()
  if (await modalResume.count()) {
    await modalResume.click().catch(() => {})
  } else {
    const resumeBtn = page.locator('[data-soc-resume] .srs-btn').last()
    if (await resumeBtn.count()) await resumeBtn.click().catch(() => {})
  }
  for (let i = 0; i < 60; i += 1) {
    await page.waitForTimeout(1000)
    observed = await observe()
    if (observed.choices.length > movesBefore) { resumed = true; break }
  }
}
await page.screenshot({ path: path.join(OUT, '03-after-resume.png'), fullPage: false })
console.log(JSON.stringify({
  movesBefore,
  answered: observed.qa.length > 0 || observed.backtrack.length > 0,
  resumeOffered: observed.resume.length > 0,
  resumed,
  observed,
  errors,
}, null, 2))
await browser.close()
