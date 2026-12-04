// 理解检查卡实测：示范后点“再讲一遍”“我想自己试”，验证控制信号。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/understanding-check-2026-12-04'
const PHONE = process.env.PHONE || '13800001001'
const QUESTION = '已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，A 是右顶点，P 是双曲线上一点，满足 |FA|=|FP|，∠FAP=30°，则双曲线离心率为（）'
fs.mkdirSync(OUT, { recursive: true })
const report = { steps: [], consoleErrors: [], httpErrors: [], fatal: null }

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const challenge = await context.request.post(`${BASE}/api/auth/challenges/sms`, {
  data: { phone: PHONE, purpose: 'login' },
})
const cb = await challenge.json()
const challengeId = cb?.data?.challenge_id || cb?.challenge_id
const code = cb?.data?.demo_code || '123456'
const login = await context.request.post(`${BASE}/api/auth/login/sms`, {
  data: { phone: PHONE, code, challenge_id: challengeId, preferred_role: 'student', remember: false },
})
const lb = await login.json()
if (lb.code !== 0) throw new Error(`login failed: ${JSON.stringify(lb)}`)
const page = await context.newPage()
page.setDefaultTimeout(120000)
page.on('console', (m) => { if (m.type() === 'error') report.consoleErrors.push(m.text().slice(0, 300)) })
page.on('response', (r) => { if (r.status() >= 500) report.httpErrors.push(`${r.status()} ${r.url()}`) })
const sleep = (ms) => page.waitForTimeout(ms)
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
    return {
      lastAiText: lastAi ? text(lastAi).slice(0, 900) : '',
      choices: lastAi ? [...lastAi.querySelectorAll('.soc-choices button')].map((b) => text(b)) : [],
      ix: lastAi ? lastAi.querySelectorAll('.soc-ix').length : 0,
      knowledge: lastAi ? lastAi.querySelectorAll('.soc-knowledge').length : 0,
      complete: lastAi ? lastAi.querySelectorAll('.soc-complete').length : 0,
      milestone: document.querySelector('[data-journey-card]')?.getAttribute('data-milestone') || '',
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
  const newBtn = page.getByRole('button', { name: /新对话/ }).first()
  if (await newBtn.count()) { await newBtn.click(); await sleep(1000) }
  const sw = page.locator('[data-ci-journey-toggle]').first()
  if ((await sw.getAttribute('aria-checked')) !== 'true') await sw.click()
  await sleep(300)
  await sendText(QUESTION)
  await sendText('直接帮我算出来')
  await page.screenshot({ path: path.join(OUT, '01-after-demo.png') })
  report.steps.push({ step: 'after-demo', ...(await snapshot()) })

  const reexplain = page.locator('.msg-row.ai').last().getByRole('button', { name: '再讲一遍' })
  if (await reexplain.count()) {
    await reexplain.click()
    await waitIdle()
    await sleep(1200)
    await page.screenshot({ path: path.join(OUT, '02-reexplain.png') })
    report.steps.push({ step: 'reexplain', ...(await snapshot()) })
  }

  const trySelf = page.locator('.msg-row.ai').last().getByRole('button', { name: '我想自己试' })
  if (await trySelf.count()) {
    await trySelf.click()
    await waitIdle()
    await sleep(1200)
    await page.screenshot({ path: path.join(OUT, '03-try-self.png') })
    report.steps.push({ step: 'try-self', ...(await snapshot()) })
  }

  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2))
  console.log('UNDERSTANDING_AUDIT', JSON.stringify({
    steps: report.steps.map((s) => ({ step: s.step, choices: s.choices, ix: s.ix, knowledge: s.knowledge, complete: s.complete, milestone: s.milestone, text: (s.lastAiText || '').slice(0, 180) })),
    consoleErrors: report.consoleErrors.slice(0, 5),
    httpErrors: report.httpErrors.slice(0, 5),
  }))
} catch (e) {
  report.fatal = String(e?.stack || e)
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2))
  await page.screenshot({ path: path.join(OUT, 'fatal.png') }).catch(() => {})
  console.error('UNDERSTANDING_ERROR', report.fatal.slice(0, 800))
} finally {
  await context.close()
  await browser.close()
}
