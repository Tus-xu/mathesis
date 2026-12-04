// 知识点精学 · 真实浏览器 UX 审查（2026-12-04）
//
// 目的：验证 A 公式/【式子】、B 每步交互卡、C 知识卡、D 学情注入、
// E 准备课堂动画、F 名称与本题总结；每一步保存截图 + DOM 摘要。
//
// 用法：cd frontend && OUTDIR=<dir> node e2e/journey-ux-audit.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/ux-audit-2026-12-04'
const PHONE = process.env.PHONE || '13800001001'
const QUESTION = process.env.QUESTION
  || '已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，A 是右顶点，P 是双曲线上一点，满足 |FA|=|FP|，∠FAP=30°，则双曲线离心率为（）'
const COMPLETE_TEXT = process.env.COMPLETE_TEXT
  || '完整结论：F(-c,0)，A(a,0)，|FA|=a+c，c^2=a^2+b^2；|FA|=|FP|，|AP|=√3(a+c)；P(-(a+3c)/2, √3(a+c)/2)；代入得 3e^3+2e^2-5e-4=0，即 (3e-4)(e+1)^2=0；由 e>1 得 e=4/3。以上关键结论都已写出，请结束本题并给出最终答案。'

fs.mkdirSync(OUT, { recursive: true })
const report = { steps: [], knowledgeSeen: 0, profile: null, prep: [], errors: [], consoleErrors: [] }

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const login = await context.request.post(`${BASE}/api/auth/login`, {
  data: { phone: PHONE, code: '123456' },
})
const lb = await login.json()
if (lb.code !== 0) throw new Error(`login failed: ${JSON.stringify(lb)}`)
const page = await context.newPage()
page.setDefaultTimeout(90000)
page.on('console', (msg) => {
  if (msg.type() === 'error') report.consoleErrors.push(msg.text().slice(0, 300))
})
page.on('response', (resp) => {
  if (resp.status() >= 500) report.errors.push(`${resp.status()} ${resp.url()}`)
})

async function sleep(ms) { await page.waitForTimeout(ms) }
async function waitIdle() {
  const deadline = Date.now() + 200000
  let saw = false
  const first = Date.now() + 7000
  while (Date.now() < first) {
    if (await page.locator('.ci-stop').count()) { saw = true; break }
    await sleep(250)
  }
  while (Date.now() < deadline) {
    const streaming = (await page.locator('.ci-stop').count()) > 0
    if (saw && !streaming) return true
    if (!saw && Date.now() > first + 8000) return true
    await sleep(600)
  }
  return false
}

async function snapshot() {
  return page.evaluate(() => {
    const text = (e) => (e?.textContent || '').replace(/\s+/g, ' ').trim()
    const knowledge = [...document.querySelectorAll('[data-soc-knowledge]')].map((e) => text(e).slice(0, 200))
    const profile = document.querySelector('[data-journey-profile]')
    const prep = document.querySelector('[data-journey-prep]')
    return {
      forms: [...document.querySelectorAll('.soc-ix:not(.used)')].map((e) => ({
        form: e.getAttribute('data-soc-ix-form'),
        prompt: text(e).slice(0, 700),
        inputValue: e.querySelector('input')?.value || '',
      })),
      choices: [...document.querySelectorAll('.soc-choices:not(.used)')].length,
      knowledge,
      profile: profile ? text(profile) : '',
      prep: prep ? text(prep) : '',
      cards: [...document.querySelectorAll('[data-journey-card]')].map((e) => ({
        milestone: e.getAttribute('data-milestone'),
        stage: text(e.querySelector('[data-journey-stage]')).slice(0, 200),
        buttons: [...e.querySelectorAll('[data-journey-action]')].map((b) => b.getAttribute('data-journey-action')),
      })),
      complete: !!document.querySelector('.soc-complete'),
      streaming: !!document.querySelector('.ci-stop'),
    }
  })
}

function answerFor(prompt) {
  const p = String(prompt || '')
  if (/AFP|∠AFP/.test(p)) return '120'
  if (/\|FA\|/.test(p) && !/\|FP\|/.test(p)) return 'a+c'
  if (/\|FP\|/.test(p) && !/AP/.test(p)) return 'a+c'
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

async function sendText(text) {
  await page.locator('.ci-ta').fill(text)
  await page.locator('.ci-send').first().click()
  await waitIdle()
  await sleep(1000)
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
        await sendText(step >= 10 ? COMPLETE_TEXT : '我继续按上面的思路做。')
        return
      }
    }
    await waitIdle()
    await sleep(900)
    return
  }
  if (live.choices) {
    const buttons = page.locator('.soc-choices:not(.used) button')
    if (await buttons.count()) await buttons.first().click()
    await waitIdle()
    await sleep(900)
    return
  }
  if (live.complete) return
  await sendText(step >= 9 ? COMPLETE_TEXT : '我继续按上面的思路做。')
}

try {
  await page.goto(`${BASE}/dialog`, { waitUntil: 'networkidle' })
  await sleep(1200)
  if (page.url().includes('/login')) throw new Error('not logged in')
  const newBtn = page.getByRole('button', { name: /新对话/ }).first()
  if (await newBtn.count()) { await newBtn.click(); await sleep(1000) }
  const sw = page.locator('[data-ci-journey-toggle]').first()
  if ((await sw.getAttribute('aria-checked')) !== 'true') await sw.click()
  await sleep(300)
  await page.locator('.ci-ta').fill(QUESTION)
  await page.locator('.ci-send').first().click()
  await waitIdle()
  await sleep(1200)

  for (let step = 0; step < 14; step += 1) {
    const live = await snapshot()
    const shot = path.join(OUT, `step-${String(step + 1).padStart(2, '0')}.png`)
    await page.screenshot({ path: shot })
    report.steps.push({ step: step + 1, ...live })
    if (live.knowledge.length) report.knowledgeSeen += 1
    if (live.profile && !report.profile) report.profile = live.profile
    if ((live.cards || []).some((c) => c.milestone === 'guided_completed')) break
    await answerLive(step)
    if ((await snapshot()).cards.some((c) => c.milestone === 'guided_completed')) break
  }

  let guidedDone = (await snapshot()).cards.some((c) => c.milestone === 'guided_completed')
  if (!guidedDone) {
    await sendText(COMPLETE_TEXT)
    await waitIdle()
    await sleep(1200)
    await page.screenshot({ path: path.join(OUT, 'guided-final.png') })
    guidedDone = (await snapshot()).cards.some((c) => c.milestone === 'guided_completed')
    report.guidedCompletedAfterNudge = guidedDone
  }

  // 准备课堂：点击后采样真实 SSE 面板
  const prepare = page.locator('[data-journey-action="prepare"]').last()
  if (await prepare.count()) {
    await prepare.click()
    for (let i = 0; i < 60; i += 1) {
      await sleep(1000)
      const live = await snapshot()
      if (live.prep) report.prep.push({ t: i, text: live.prep })
      if (i === 1) await page.screenshot({ path: path.join(OUT, 'prep-early.png') })
      if (!live.prep && (live.cards || []).some((c) => ['classroom_ready', 'classroom_pending'].includes(c.milestone))) break
      if ((live.cards || []).some((c) => c.milestone === 'classroom_ready')) break
    }
    await page.screenshot({ path: path.join(OUT, 'prep-late.png') })
  }

  // 课堂入口与报告（若已就绪）
  const enter = page.locator('[data-journey-action="enter"]').last()
  if (await enter.count()) {
    await enter.click()
    await page.waitForURL(/\/dual\//, { timeout: 30000 })
    await sleep(2500)
    await page.screenshot({ path: path.join(OUT, 'classroom-page-1.png') })
    for (let i = 0; i < 3; i += 1) {
      await page.keyboard.press('ArrowRight')
      await sleep(900)
    }
    await page.screenshot({ path: path.join(OUT, 'classroom-page-4.png') })
    const complete = page.locator('[data-journey-complete]').last()
    if (await complete.count()) {
      await complete.click()
      await page.waitForURL(/\/dialog\//, { timeout: 30000 }).catch(() => {})
      await sleep(1800)
      const reportBtn = page.locator('[data-journey-action="report"]').last()
      if (await reportBtn.count()) {
        await reportBtn.click()
        await sleep(1800)
        await page.screenshot({ path: path.join(OUT, 'report.png') })
      }
    }
  }

  report.final = await snapshot()
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 2))
  console.log('UX_AUDIT', JSON.stringify({
    steps: report.steps.length,
    knowledgeSeen: report.knowledgeSeen,
    profile: report.profile,
    prep: report.prep.slice(0, 4),
    consoleErrors: report.consoleErrors,
    errors: report.errors,
  }))
} catch (e) {
  report.fatal = String(e?.stack || e)
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 2))
  await page.screenshot({ path: path.join(OUT, 'fatal.png') }).catch(() => {})
  console.error('UX_AUDIT_ERROR', report.fatal)
} finally {
  await context.close()
  await browser.close()
}
