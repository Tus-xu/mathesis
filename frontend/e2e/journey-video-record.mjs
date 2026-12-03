// 完整学习旅程 · 真实浏览器全链路录屏（无配音）
//
// 目的：从一道未见题开始，真实走完 引导 → 个性化课堂 → 返回 → 真题变式 → 判答 → 报告，
// 录成 webm（可用 ffmpeg 转 mp4）。每一步等待真实模型/后端回执，不使用 mock。
//
// 前置：API 8000、前端 5176；运行前由外部脚本写入 sms:13800001001=123456。
// 用法：cd frontend && node e2e/journey-video-record.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/video'
const PHONE = process.env.PHONE || '13800001001'
const QUESTION = process.env.QUESTION
  || '已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，A 是右顶点，P 是双曲线上一点，满足 |FA|=|FP|，∠FAP=30°，则双曲线离心率为（）'
const COMPLETE_TEXT = process.env.COMPLETE_TEXT
  || '完整结论：F(-c,0)，A(a,0)，|FA|=a+c，c^2=a^2+b^2；|FA|=|FP|，|AP|=√3(a+c)；P(-(a+3c)/2, √3(a+c)/2)；代入得 3e^3+2e^2-5e-4=0，即 (3e-4)(e+1)^2=0；由 e>1 得 e=4/3。以上关键结论都已写出，请结束本题并给出最终答案。'

fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  locale: 'zh-CN',
  recordVideo: { dir: OUT, size: { width: 1440, height: 900 } },
})
const login = await context.request.post(`${BASE}/api/auth/login`, {
  data: { phone: PHONE, code: '123456' },
})
const lb = await login.json()
if (lb.code !== 0) throw new Error(`login failed: ${JSON.stringify(lb)}`)
const page = await context.newPage()
page.setDefaultTimeout(90000)
const video = page.video()

async function sleep(ms) { await page.waitForTimeout(ms) }
async function waitIdle() {
  const deadline = Date.now() + 200000
  let saw = false
  const first = Date.now() + 6000
  while (Date.now() < first) {
    if (await page.locator('.ci-stop').count()) { saw = true; break }
    await sleep(250)
  }
  while (Date.now() < deadline) {
    const streaming = (await page.locator('.ci-stop').count()) > 0
    if (saw && !streaming) return true
    if (!saw && Date.now() > first + 6000) return true
    await sleep(600)
  }
  return false
}

async function ensureJourneyOn() {
  const sw = page.locator('[data-ci-journey-toggle]').first()
  if ((await sw.getAttribute('aria-checked')) !== 'true') await sw.click()
  await sleep(250)
}

async function snapshot() {
  return page.evaluate(() => {
    const text = (e) => (e?.textContent || '').replace(/\s+/g, ' ').trim()
    return {
      forms: [...document.querySelectorAll('.soc-ix:not(.used)')].map((e) => ({
        form: e.getAttribute('data-soc-ix-form'),
        prompt: text(e).slice(0, 600),
      })),
      choices: [...document.querySelectorAll('.soc-choices:not(.used)')].map((e) => text(e).slice(0, 600)),
      cards: [...document.querySelectorAll('[data-journey-card]')].map((e) => ({
        milestone: e.getAttribute('data-milestone'),
        stage: text(e.querySelector('[data-journey-stage]')),
        buttons: [...e.querySelectorAll('[data-journey-action]')].map((b) => b.getAttribute('data-journey-action')),
      })),
      streaming: !!document.querySelector('.ci-stop'),
      complete: !!document.querySelector('.soc-complete'),
    }
  })
}

function answerFor(prompt) {
  const p = String(prompt || '')
  if (/AFP|∠AFP/.test(p)) return '120'
  if (/\|FA\|/.test(p) && !/\|FP\|/.test(p)) return 'a+c'
  if (/\|FP\|/.test(p) && !/AP/.test(p)) return 'a+c'
  // 余弦定理先问平方：|AP|^2 = 3(a+c)^2
  if (/\|AP\|\s*\^?2|AP\|\^2|\|AP\|²|AP 的平方|AP的平方/.test(p)) return '3(a+c)^2'
  if (/几个|多少个/.test(p) && /\(a\+c\)/.test(p)) return '3'
  if (/分量/.test(p)) return '(-(a+c)/2, √3(a+c)/2)'
  if (/\|AP\|/.test(p)) return '√3(a+c)'
  if (/P.*坐标|坐标.*P/.test(p)) return '(-(a+3c)/2, √3(a+c)/2)'
  if (/去分母/.test(p)) return '9e^4+6e^3-15e^2-12e=0'
  if (/三次方程/.test(p)) return '3e^3+2e^2-5e-4=0'
  if (/因式分解/.test(p)) return '(3e-4)(e+1)^2=0'
  if (/同除以|关于 e 的方程|关于e的方程/.test(p)) return '(1+3e)^2/4 - 3(1+e)^2/[4(e^2-1)] = 1'
  return '4/3'
}

async function answerLive(step) {
  const live = await snapshot()
  if (live.forms.length) {
    const form = page.locator('.soc-ix:not(.used)').last()
    const info = live.forms[live.forms.length - 1]
    if (info.form === 'binary') {
      const opts = form.locator('[data-sbj-option]')
      if (await opts.count()) await opts.first().click()
      await sleep(250)
      const submit = form.locator('.ix-submit').last()
      if (await submit.count()) await submit.click()
    } else {
      const input = form.locator('input[data-soc-expr-input], input.ix-ei-input, textarea').first()
      if (await input.count()) {
        await input.fill(answerFor(info.prompt))
        await sleep(250)
        const submit = form.locator('.ix-submit').last()
        if (await submit.count()) await submit.click()
      } else {
        await sendText(COMPLETE_TEXT)
        return
      }
    }
    await waitIdle()
    await sleep(800)
    return
  }
  if (live.choices.length) {
    const prompt = live.choices[live.choices.length - 1]
    const buttons = page.locator('.soc-choices:not(.used) button')
    let idx = 0
    if (/最容易卡住/.test(prompt)) idx = Math.min(2, (await buttons.count()) - 1)
    await buttons.nth(idx).click()
    await waitIdle()
    await sleep(800)
    return
  }
  if (live.complete) return
  if (step >= 10) {
    await sendText(COMPLETE_TEXT)
  } else {
    await sendText('我继续按上面的思路做。')
  }
}

async function sendText(text) {
  await page.locator('.ci-ta').fill(text)
  await page.locator('.ci-send').first().click()
  await waitIdle()
  await sleep(900)
}

async function hasMilestone(milestone) {
  return page.evaluate((m) => [...document.querySelectorAll('[data-journey-card]')]
    .some((e) => e.getAttribute('data-milestone') === m), milestone)
}

async function waitMilestone(milestone, timeoutMs) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await hasMilestone(milestone)) return true
    await sleep(3000)
  }
  return false
}

try {
  // 标题页（录屏开头，便于观看者知道演示内容）
  await page.setContent(`<!doctype html><html lang="zh"><head><meta charset="utf-8">
    <style>body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
    background:linear-gradient(135deg,#eef2ff,#ecfeff);font-family:'Microsoft YaHei',sans-serif;color:#0f172a}
    .t{text-align:center}.h{font-size:42px;font-weight:900}.s{font-size:18px;color:#4f46e5;margin-top:16px}</style>
    </head><body><div class="t"><div class="h">Mathesis · 完整学习旅程</div>
    <div class="s">一道题：引导式解题 → 个性化双师课堂 → 真题变式 → 判答与报告</div></div></body></html>`)
  await sleep(3000)

  await page.goto(`${BASE}/dialog`, { waitUntil: 'networkidle' })
  await sleep(1200)
  if (page.url().includes('/login')) throw new Error('not logged in')
  if (page.url().includes('/onboarding')) throw new Error('onboarding required')
  // 每次都开新对话：避免复用上一轮已 revealed 的 TA 会话，录到半途卡住的旧旅程。
  const newBtn = page.getByRole('button', { name: /新对话/ }).first()
  if (await newBtn.count()) {
    await newBtn.click()
    await sleep(1000)
  }
  await ensureJourneyOn()
  await page.locator('.ci-ta').fill(QUESTION)
  await page.locator('.ci-send').first().click()
  await waitIdle()
  await sleep(1200)

  // 引导阶段：根据当前卡片/表单/选项真实作答
  for (let step = 0; step < 12; step += 1) {
    if (await hasMilestone('guided_completed')) break
    await answerLive(step)
    if (await hasMilestone('guided_completed')) break
  }
  if (!(await hasMilestone('guided_completed'))) {
    await sendText(COMPLETE_TEXT)
  }
  await waitMilestone('guided_completed', 120000)
  await sleep(1200)

  // 准备并等待课堂
  const prepare = page.locator('[data-journey-action="prepare"]').last()
  if (await prepare.count()) {
    await prepare.click()
    await sleep(1500)
  }
  const ready = await waitMilestone('classroom_ready', 600000)
  if (!ready) {
    // 失败时录制真实失败卡，不伪造完成
    await sleep(3000)
    throw new Error('classroom not ready')
  }
  await page.locator('[data-journey-action="enter"]').last().click()
  await page.waitForURL(/\/dual\//, { timeout: 30000 })
  await sleep(3000)

  // 逐页浏览课堂
  for (let i = 0; i < 8; i += 1) {
    await sleep(2800)
    await page.keyboard.press('ArrowRight')
  }
  await sleep(1500)
  const complete = page.locator('[data-journey-complete]').last()
  if (await complete.count()) {
    await complete.click()
    await page.waitForURL(/\/dialog\//, { timeout: 30000 })
    await sleep(2000)
  }

  // 变式
  const variant = page.locator('[data-journey-action="variant"]').last()
  if (await variant.count()) {
    await variant.click()
    await page.waitForSelector('[data-journey-variant] .jc-option', { timeout: 180000 }).catch(() => {})
    await sleep(2000)
    const opts = page.locator('[data-journey-variant] .jc-option')
    if (await opts.count()) {
      await opts.first().click()
      await sleep(500)
      await page.locator('[data-journey-action="submit"]').last().click()
      await sleep(4000)
    }
  }

  // 报告
  const report = page.locator('[data-journey-action="report"]').last()
  if (await report.count()) {
    await report.click()
    await sleep(4000)
  }
  await sleep(2500)
} catch (e) {
  console.error('VIDEO RUN ERROR:', String(e?.stack || e))
  await page.screenshot({ path: path.join(OUT, 'video-run-error.png') }).catch(() => {})
} finally {
  await context.close()
  await browser.close()
  if (video) {
    const src = await video.path()
    const dest = path.join(OUT, 'journey-full-chain.webm')
    fs.copyFileSync(src, dest)
    console.log('VIDEO_SAVED', dest, fs.statSync(dest).size)
  }
}
