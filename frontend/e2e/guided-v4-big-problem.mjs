// G3 最终大题黑箱验收：真实登录 → 上传 2014 浙江理 21 原图 → 读题 → 两段引导 → 动态图。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/big-problem'
const FIXTURE = 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/fixtures/2014-zhejiang-q21.png'
const PHONE = process.env.PHONE || '13800001001'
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
    const choices = pick('.soc-choices').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const waits = pick('.soc-wait').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const bridge = pick('.soc-bridge').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const figures = pick('.math-figure').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const conic = pick('.fci').length
    const complete = pick('.soc-complete').length || /本次引导完成/.test(document.body.innerText)
    const body = document.querySelector('.dialog-messages')?.textContent?.replace(/\s+/g, ' ').trim() || ''
    return {
      choices, waits, bridge, figures, conic, complete,
      choiceCards: choices.length,
      bodyTail: body.slice(-1400),
    }
  })
}

async function shot(name) {
  await page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: false })
}

// ---------- 登录（demo SMS，真实 UI） ----------
await page.goto(`${base}/login`, { waitUntil: 'networkidle' })
await page.locator('#preferred-role').selectOption('student')
const smsTab = page.getByRole('tab', { name: '验证码登录' })
if (await smsTab.count()) await smsTab.click()
await page.locator('input.input[placeholder="请输入中国大陆手机号"]').fill(PHONE)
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
if (String(page.url()).includes('/onboarding/student')) {
  await page.locator('#nickname').fill('大题验收')
  await page.locator('#stage').selectOption('高中')
  await page.locator('#grade').fill('高二')
  await page.getByRole('button', { name: /进入学习空间/ }).click()
  await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
}

// ---------- 上传最终大题原图 ----------
await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)
await page.locator('input[type=file]').first().setInputFiles(FIXTURE)
await page.waitForTimeout(1500)
for (let i = 0; i < 60; i += 1) {
  const waiting = await page.locator('.ci-hint-wait').count()
  const failed = await page.locator('.ci-hint-err').count()
  if (!waiting || failed) break
  await page.waitForTimeout(1000)
}
await shot('01-uploaded')
const uploadErr = await page.locator('.ci-hint-err').textContent().catch(() => '')
if (uploadErr) {
  console.log(JSON.stringify({ blocked: 'upload_error', uploadError: uploadErr.trim().slice(0, 200) }, null, 2))
  await browser.close()
  process.exit(2)
}
await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 90000 }).catch(() => {})
const t0 = Date.now()
await page.locator('.ci-ta').fill('请带我一步步解这道题，图片里有两个小问。')
await page.locator('.ci-send').click()

// ---------- 读题两幕（学生主权跳过，不注入答案） ----------
let observed = null
for (let i = 0; i < 180; i += 1) {
  await page.waitForTimeout(1000)
  observed = await observe()
  if (observed.waits.length) break
  const liveCard = page.locator('.soc-ix:not(.used)').last()
  if (await liveCard.count()) {
    const form = (await liveCard.getAttribute('data-soc-ix-form').catch(() => '')) || ''
    if (form === 'restate_check') {
      await liveCard.locator('.ix-rs-all').click().catch(() => {})
      await liveCard.locator('.ix-submit').click().catch(() => {})
    } else {
      const skipBtn = liveCard.locator('.si-skip')
      if (await skipBtn.count()) await skipBtn.click().catch(() => {})
    }
    await page.waitForTimeout(1500)
    continue
  }
}
await shot('02-wait')

if (observed.waits.length) {
  const waitCard = page.locator('.soc-wait').last()
  for (let i = 0; i < 150; i += 1) {
    await page.waitForTimeout(1000)
    if (await waitCard.getAttribute('data-wait-ready').catch(() => null) === '1') break
  }
  await shot('03-wait-ready')
  const primary = waitCard.locator('.sw-btn.primary')
  if (await primary.count()) await primary.click().catch(() => {})
}

// ---------- 两段引导 + 动态图 ----------
let bridgeClicked = false
let figureOpened = false
for (let round = 0; round < 24; round += 1) {
  await page.waitForTimeout(1500)
  observed = await observe()
  if (observed.complete) break
  if (observed.bridge.length && !bridgeClicked) {
    await shot(`04-bridge-${round}`)
    const bridgeBtn = page.locator('.soc-bridge button').last()
    if (await bridgeBtn.count()) await bridgeBtn.click().catch(() => {})
    bridgeClicked = true
    await page.waitForTimeout(2000)
    continue
  }
  if (observed.figures.length && !figureOpened) {
    const figEl = page.locator('.math-figure').last()
    await figEl.scrollIntoViewIfNeeded().catch(() => {})
    await figEl.screenshot({ path: path.join(OUT, `05-figure-${round}.png`) }).catch(() => {})
    const dragBtn = page.getByText('可拖动', { exact: false }).last()
    if (await dragBtn.count()) await dragBtn.click().catch(() => {})
    await page.waitForTimeout(1200)
    const fci = page.locator('.fci').last()
    if (await fci.count()) {
      await fci.scrollIntoViewIfNeeded().catch(() => {})
      await fci.screenshot({ path: path.join(OUT, `06-figure-interactive-${round}.png`) }).catch(() => {})
      const pt = fci.locator('.fci-svg circle').last()
      const pb = await pt.boundingBox().catch(() => null)
      if (pb) {
        await page.mouse.move(pb.x + pb.width / 2, pb.y + pb.height / 2)
        await page.mouse.down()
        await page.mouse.move(pb.x + pb.width / 2 + 60, pb.y + pb.height / 2 - 30, { steps: 8 })
        await page.mouse.up()
      }
      await fci.screenshot({ path: path.join(OUT, `07-figure-dragged-${round}.png`) }).catch(() => {})
    }
    figureOpened = true
    continue
  }
  if (observed.choices.length) {
    const before = observed.choices.length
    const lastChoices = page.locator('.soc-choices').last()
    const firstOption = lastChoices.locator('.soc-choice').first()
    if (await firstOption.count()) await firstOption.click().catch(() => {})
    for (let i = 0; i < 45; i += 1) {
      await page.waitForTimeout(1000)
      const now = await observe()
      if (now.bridge.length || now.choices.length > before || now.complete) {
        observed = now
        break
      }
    }
    await shot(`07-round-${round}`)
  }
}
await shot('08-final')
console.log(JSON.stringify({
  elapsedMs: Date.now() - t0,
  bridgeClicked,
  figureOpened,
  observed,
  errors,
}, null, 2))
await browser.close()
