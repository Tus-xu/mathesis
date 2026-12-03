// 完整学习旅程 · 真实浏览器单步驱动（盲测用）
//
// 目的：让测试者在每一步看到真实模型输出后再决定下一条自然语言/操作，
// 而不是用预录脚本走固定对话。每次调用只执行一个动作并保存截图 + DOM 快照。
//
// 前置：API 8000、前端 5176 已启动；学生账号已完成 onboarding。
// 用法：
//   node e2e/journey-driver.mjs login
//   node e2e/journey-driver.mjs send "题目……"
//   node e2e/journey-driver.mjs journey prepare
//   node e2e/journey-driver.mjs state
//   node e2e/journey-driver.mjs shot 03-after-choice
//
// 环境变量：PHONE（默认 13800001001）、BASE（默认 http://127.0.0.1:5176）、
//           OUTDIR（证据目录）。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/run'
const PHONE = process.env.PHONE || '13800001001'
const STATE_FILE = path.join(OUT, 'driver-state.json')
const STORAGE_FILE = path.join(OUT, 'driver-storage.json')
fs.mkdirSync(OUT, { recursive: true })

function loadState() {
  try { return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')) } catch { return {} }
}
function saveState(s) { fs.writeFileSync(STATE_FILE, JSON.stringify(s, null, 2)) }
function stamp() { return new Date().toISOString().replace(/[:.]/g, '-') }

const state = loadState()
const step = (state.step || 0) + 1
state.step = step

async function newContext(browser) {
  const opts = {
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
  }
  if (fs.existsSync(STORAGE_FILE)) opts.storageState = STORAGE_FILE
  const ctx = await browser.newContext(opts)
  const req = ctx.request
  // 已登录探测；失败再用演示验证码登录（新用户不能是 onboarding 未完成状态）
  let ok = false
  try {
    const me = await req.get(`${BASE}/api/auth/me`)
    ok = me.ok() && ((await me.json()).code === 0)
  } catch { ok = false }
  if (!ok) {
    let sms = await req.post(`${BASE}/api/auth/sms-code`, { data: { phone: PHONE } })
    let body = await sms.json().catch(() => ({}))
    if (body.code === 42901) {
      console.log('[driver] sms rate limited, wait 62s')
      await new Promise((r) => setTimeout(r, 62000))
      sms = await req.post(`${BASE}/api/auth/sms-code`, { data: { phone: PHONE } })
      body = await sms.json().catch(() => ({}))
    }
    if (body.code !== 0) throw new Error(`sms-code failed: ${JSON.stringify(body)}`)
    const login = await req.post(`${BASE}/api/auth/login`, {
      data: { phone: PHONE, code: '123456' },
    })
    const lb = await login.json()
    if (lb.code !== 0) throw new Error(`login failed: ${JSON.stringify(lb)}`)
    console.log('[driver] logged in', PHONE, lb?.data?.user?.id)
  }
  await ctx.storageState({ path: STORAGE_FILE })
  return ctx
}

async function openDialog(page) {
  const url = state.conversationUrl || `${BASE}/dialog`
  await page.goto(url, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
}

async function ensureJourneyOn(page) {
  const sw = page.locator('[data-ci-journey-toggle]').first()
  if (!(await sw.count())) throw new Error('journey toggle not found')
  const checked = await sw.getAttribute('aria-checked')
  if (checked !== 'true') {
    await sw.click()
    await page.waitForTimeout(200)
  }
  return (await sw.getAttribute('aria-checked')) === 'true'
}

async function waitIdle(page) {
  // 流式结束：先等 stop 按钮出现（最多 5s），再等它消失；若从未出现，按 5s 兜底。
  const deadline = Date.now() + 170000
  let sawStreaming = false
  const firstSeen = Date.now() + 5000
  while (Date.now() < firstSeen) {
    if (await page.locator('.ci-stop').count()) { sawStreaming = true; break }
    await page.waitForTimeout(250)
  }
  while (Date.now() < deadline) {
    const streaming = (await page.locator('.ci-stop').count()) > 0
    if (sawStreaming && !streaming) return true
    if (!sawStreaming && Date.now() > firstSeen + 5000) return true
    await page.waitForTimeout(600)
  }
  return false
}

async function observe(page) {
  return page.evaluate(() => {
    const text = (e) => (e?.textContent || '').replace(/\s+/g, ' ').trim()
    const cards = [...document.querySelectorAll('[data-journey-card]')].map((el) => ({
      journeyId: el.getAttribute('data-journey-card'),
      milestone: el.getAttribute('data-milestone'),
      stage: text(el.querySelector('[data-journey-stage]')).slice(0, 120),
      reason: text(el.querySelector('[data-journey-reason]')).slice(0, 200),
      error: text(el.querySelector('[data-journey-error]')).slice(0, 200),
      buttons: [...el.querySelectorAll('[data-journey-action]')].map((b) => ({
        action: b.getAttribute('data-journey-action'),
        label: text(b).slice(0, 30),
        disabled: !!b.disabled,
      })),
      variant: text(el.querySelector('[data-journey-variant]')).slice(0, 600),
      result: text(el.querySelector('[data-journey-result]')).slice(0, 500),
      report: text(el.querySelector('[data-journey-report]')).slice(0, 1200),
    }))
    const bubbles = [...document.querySelectorAll('.ai-bubble')].slice(-3).map((e) => text(e).slice(-1600))
    const forms = [...document.querySelectorAll('.soc-ix:not(.used)')].map((e) => e.getAttribute('data-soc-ix-form'))
    const choices = [...document.querySelectorAll('.soc-choices:not(.used)')].map((e) => text(e).slice(0, 400))
    const complete = [...document.querySelectorAll('.soc-complete')].map((e) => text(e).slice(0, 600))
    return {
      url: location.href,
      cards,
      bubbles,
      forms,
      choices,
      completeCount: complete.length,
      complete,
      switchState: [...document.querySelectorAll('[role=switch]')].map((e) => ({
        label: text(e).slice(0, 30),
        checked: e.getAttribute('aria-checked'),
      })),
      streaming: !!document.querySelector('.ci-stop'),
      bodyText: text(document.body).slice(0, 4000),
    }
  })
}

async function main() {
  const cmd = process.argv[2] || 'state'
  const arg1 = process.argv[3] || ''
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  })
  const ctx = await newContext(browser)
  const page = await ctx.newPage()
  page.setDefaultTimeout(90000)
  const consoleErrors = []
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 400)) })
  page.on('pageerror', (e) => consoleErrors.push('pageerror: ' + String(e).slice(0, 400)))
  let result = { cmd, arg1, step }
  try {
    if (cmd === 'login') {
      await openDialog(page)
      await ensureJourneyOn(page)
      result.ok = true
    } else if (cmd === 'send' || cmd === 'answer') {
      await openDialog(page)
      const on = await ensureJourneyOn(page)
      await page.locator('.ci-ta').fill(arg1)
      await page.locator('.ci-send').first().click()
      const idle = await waitIdle(page)
      await page.waitForTimeout(1200)
      result = { ...result, journeyOn: on, idle, ...(await observe(page)) }
    } else if (cmd === 'journey') {
      await openDialog(page)
      const sel = `[data-journey-action="${arg1}"]`
      const btn = page.locator(sel).last()
      if (!(await btn.count())) throw new Error(`journey action not found: ${arg1}`)
      await btn.click()
      await page.waitForTimeout(arg1 === 'variant' ? 3000 : 1200)
      if (arg1 === 'enter') await waitIdle(page)
      result = { ...result, ...(await observe(page)) }
    } else if (cmd === 'select') {
      await openDialog(page)
      const btns = page.locator('[data-journey-variant] .jc-option')
      const idx = Number(arg1 || 0)
      if (!(await btns.count())) throw new Error('no variant options')
      await btns.nth(idx).click()
      await page.waitForTimeout(200)
      result = { ...result, ...(await observe(page)) }
    } else if (cmd === 'click') {
      await openDialog(page)
      await page.locator(arg1).last().click()
      await page.waitForTimeout(1000)
      result = { ...result, ...(await observe(page)) }
    } else if (cmd === 'nav') {
      await page.goto(arg1.startsWith('http') ? arg1 : BASE + arg1, { waitUntil: 'networkidle' })
      await page.waitForTimeout(1200)
      result = { ...result, ...(await observe(page)) }
    } else if (cmd === 'shot') {
      if (arg1.startsWith('/')) await page.goto(BASE + arg1, { waitUntil: 'networkidle' })
      else await openDialog(page)
      await page.waitForTimeout(800)
      result = { ...result, ...(await observe(page)) }
    } else {
      await openDialog(page)
      result = { ...result, ...(await observe(page)) }
    }
    if (page.url().includes('/dialog/')) state.conversationUrl = page.url()
    const shotName = `${String(step).padStart(2, '0')}-${cmd}${arg1 ? '-' + arg1.replace(/[^\w\u4e00-\u9fa5-]+/g, '_').slice(0, 30) : ''}-${stamp()}.png`
    await page.screenshot({ path: path.join(OUT, shotName), fullPage: false })
    result.screenshot = shotName
    result.consoleErrors = consoleErrors
    saveState(state)
    const logFile = path.join(OUT, `${String(step).padStart(2, '0')}-${cmd}.json`)
    fs.writeFileSync(logFile, JSON.stringify(result, null, 2))
    console.log(JSON.stringify({
      step, cmd, screenshot: shotName,
      url: result.url,
      cards: result.cards,
      choices: result.choices,
      forms: result.forms,
      lastBubble: result.bubbles?.at(-1)?.slice(0, 800),
      consoleErrors,
    }, null, 2))
  } catch (e) {
    result.error = String(e?.stack || e)
    result.consoleErrors = consoleErrors
    await page.screenshot({ path: path.join(OUT, `ERR-${step}-${cmd}.png`) }).catch(() => {})
    fs.writeFileSync(path.join(OUT, `ERR-${step}-${cmd}.json`), JSON.stringify(result, null, 2))
    console.error(result.error)
    process.exitCode = 1
  } finally {
    await browser.close()
  }
}

main()
