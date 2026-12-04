// 知识点精学 · 收敛策略实测（2026-12-04）
//
// 验证 A'：
// 1) 首轮有交互卡；
// 2) 学生说“直接帮我算出来”后，导师完整示范且本轮不新发卡；
// 3) “直接看答案”结构化求助同样不发卡；
// 4) 全程无 500/console error。
//
// 用法：cd frontend && node e2e/convergence-audit.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/convergence-audit-2026-12-04'
const PHONE = process.env.PHONE || '13800001001'
const QUESTION = process.env.QUESTION
  || '已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，A 是右顶点，P 是双曲线上一点，满足 |FA|=|FP|，∠FAP=30°，则双曲线离心率为（）'

fs.mkdirSync(OUT, { recursive: true })
const report = { steps: [], consoleErrors: [], httpErrors: [], fatal: null }

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
// Demo 环境：先申请验证码 challenge，再带 challenge_id 登录（123456 直接登录已过期）。
const challenge = await context.request.post(`${BASE}/api/auth/challenges/sms`, {
  data: { phone: PHONE, purpose: 'login' },
})
const cb = await challenge.json()
const challengeId = cb?.data?.challenge_id || cb?.challenge_id
const code = cb?.data?.demo_code || '123456'
if (!challengeId) throw new Error(`challenge failed: ${JSON.stringify(cb)}`)
const login = await context.request.post(`${BASE}/api/auth/login/sms`, {
  data: { phone: PHONE, code, challenge_id: challengeId, preferred_role: 'student', remember: false },
})
const lb = await login.json()
if (lb.code !== 0) throw new Error(`login failed: ${JSON.stringify(lb)}`)
const page = await context.newPage()
page.setDefaultTimeout(120000)
page.on('console', (m) => { if (m.type() === 'error') report.consoleErrors.push(m.text().slice(0, 300)) })
page.on('response', (r) => { if (r.status() >= 500) report.httpErrors.push(`${r.status()} ${r.url()}`) })

async function sleep(ms) { await page.waitForTimeout(ms) }
async function waitIdle() {
  const deadline = Date.now() + 220000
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
    const lastAi = [...document.querySelectorAll('.msg-row.ai')].pop()
    const cards = lastAi
      ? {
          ix: lastAi.querySelectorAll('.soc-ix').length,
          choices: lastAi.querySelectorAll('.soc-choices').length,
          knowledge: lastAi.querySelectorAll('.soc-knowledge').length,
          complete: lastAi.querySelectorAll('.soc-complete').length,
        }
      : null
    return {
      lastAiText: lastAi ? text(lastAi).slice(0, 700) : '',
      lastAiCards: cards,
      allIx: document.querySelectorAll('.soc-ix').length,
      allChoices: document.querySelectorAll('.soc-choices').length,
      journeyMilestone: document.querySelector('[data-journey-card]')?.getAttribute('data-milestone') || '',
      journeyStage: text(document.querySelector('[data-journey-stage]')),
      streaming: !!document.querySelector('.ci-stop'),
    }
  })
}

async function sendText(text) {
  await page.locator('.ci-ta').fill(text)
  await page.locator('.ci-send').first().click()
  await waitIdle()
  await sleep(1200)
}

try {
  await page.goto(`${BASE}/dialog`, { waitUntil: 'networkidle' })
  await sleep(1500)
  if (page.url().includes('/login')) throw new Error('not logged in')
  const newBtn = page.getByRole('button', { name: /新对话/ }).first()
  if (await newBtn.count()) { await newBtn.click(); await sleep(1000) }
  const sw = page.locator('[data-ci-journey-toggle]').first()
  if ((await sw.getAttribute('aria-checked')) !== 'true') await sw.click()
  await sleep(300)

  await page.locator('.ci-ta').fill(QUESTION)
  await page.locator('.ci-send').first().click()
  await waitIdle()
  await sleep(1500)
  await page.screenshot({ path: path.join(OUT, '01-first-turn.png') })
  report.steps.push({ step: 'first-turn', ...(await snapshot()) })

  // 学生要求直接算：预期本轮完整示范、不新发卡。
  await sendText('直接帮我算出来')
  await page.screenshot({ path: path.join(OUT, '02-skip-request.png') })
  report.steps.push({ step: 'skip-request', ...(await snapshot()) })

  // 结构化“直接看答案”：预期同样切示范、不发卡。
  const answerBtn = page.locator('.msg-row.ai').last().getByRole('button', { name: '直接看答案' })
  if (await answerBtn.count()) {
    await answerBtn.click()
    await waitIdle()
    await sleep(1200)
    await page.screenshot({ path: path.join(OUT, '03-answer-action.png') })
    report.steps.push({ step: 'answer-action', ...(await snapshot()) })
  } else {
    report.steps.push({ step: 'answer-action', skipped: 'button missing' })
  }

  // 收口探测：继续一句，确认不会无限循环。
  await sendText('继续')
  await page.screenshot({ path: path.join(OUT, '04-continue.png') })
  report.steps.push({ step: 'continue', ...(await snapshot()) })

  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2))
  console.log('CONVERGENCE_AUDIT', JSON.stringify({
    steps: report.steps.map((s) => ({
      step: s.step,
      cards: s.lastAiCards,
      milestone: s.journeyMilestone,
      text: (s.lastAiText || '').slice(0, 160),
    })),
    consoleErrors: report.consoleErrors.slice(0, 5),
    httpErrors: report.httpErrors.slice(0, 5),
  }))
} catch (e) {
  report.fatal = String(e?.stack || e)
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2))
  await page.screenshot({ path: path.join(OUT, 'fatal.png') }).catch(() => {})
  console.error('CONVERGENCE_AUDIT_ERROR', report.fatal.slice(0, 800))
} finally {
  await context.close()
  await browser.close()
}
