// 理解检查“懂了，继续”不再原地循环的实测。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/understanding-advance-2026-12-04'
const PHONE = '13800001001'
const QUESTION = '已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，A 是右顶点，P 是双曲线上一点，满足 |FA|=|FP|，∠FAP=30°，则双曲线离心率为（）'
fs.mkdirSync(OUT, { recursive: true })
const report = { steps: [], consoleErrors: [], httpErrors: [], fatal: null }
const browser = await chromium.launch({ headless: true, executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const ch = await context.request.post(`${BASE}/api/auth/challenges/sms`, { data: { phone: PHONE, purpose: 'login' } })
const cb = await ch.json()
const login = await context.request.post(`${BASE}/api/auth/login/sms`, {
  data: { phone: PHONE, code: cb?.data?.demo_code || '123456', challenge_id: cb?.data?.challenge_id, preferred_role: 'student', remember: false },
})
if ((await login.json()).code !== 0) throw new Error('login failed')
const page = await context.newPage()
page.setDefaultTimeout(120000)
page.on('console', (m) => { if (m.type() === 'error') report.consoleErrors.push(m.text().slice(0, 300)) })
page.on('response', (r) => { if (r.status() >= 500) report.httpErrors.push(`${r.status()} ${r.url()}`) })
const sleep = (ms) => page.waitForTimeout(ms)
async function waitIdle() {
  const deadline = Date.now() + 220000
  let saw = false
  const first = Date.now() + 7000
  while (Date.now() < first) { if (await page.locator('.ci-stop').count()) { saw = true; break } await sleep(250) }
  while (Date.now() < deadline) {
    const streaming = (await page.locator('.ci-stop').count()) > 0
    if (saw && !streaming) return true
    if (!saw && Date.now() > first + 8000) return true
    await sleep(600)
  }
  return false
}
async function snap() {
  return page.evaluate(() => {
    const text = (e) => (e?.textContent || '').replace(/\s+/g, ' ').trim()
    const lastAi = [...document.querySelectorAll('.msg-row.ai')].pop()
    return {
      text: lastAi ? text(lastAi).slice(0, 700) : '',
      choices: lastAi ? [...lastAi.querySelectorAll('.soc-choices button')].map((b) => text(b)) : [],
      ix: lastAi ? lastAi.querySelectorAll('.soc-ix').length : 0,
      complete: lastAi ? lastAi.querySelectorAll('.soc-complete').length : 0,
      milestone: document.querySelector('[data-journey-card]')?.getAttribute('data-milestone') || '',
    }
  })
}
async function send(text) {
  await page.locator('.ci-ta').fill(text)
  await page.locator('.ci-send').first().click()
  await waitIdle(); await sleep(1200)
}
try {
  await page.goto(`${BASE}/dialog`, { waitUntil: 'networkidle' }); await sleep(1500)
  const nb = page.getByRole('button', { name: /新对话/ }).first()
  if (await nb.count()) { await nb.click(); await sleep(1000) }
  const sw = page.locator('[data-ci-journey-toggle]').first()
  if ((await sw.getAttribute('aria-checked')) !== 'true') await sw.click()
  await sleep(300)
  await send(QUESTION)
  await send('直接帮我算出来')
  await page.screenshot({ path: path.join(OUT, '01-check.png') })
  report.steps.push({ step: 'check', ...(await snap()) })
  const understood = page.locator('.msg-row.ai').last().getByRole('button', { name: '懂了，继续' })
  if (await understood.count()) {
    await understood.click(); await waitIdle(); await sleep(1200)
    await page.screenshot({ path: path.join(OUT, '02-understood.png') })
    report.steps.push({ step: 'understood', ...(await snap()) })
  } else {
    report.steps.push({ step: 'understood', skipped: 'button missing' })
  }
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2))
  console.log('ADVANCE_AUDIT', JSON.stringify({ steps: report.steps.map((s) => ({ step: s.step, choices: s.choices, ix: s.ix, complete: s.complete, milestone: s.milestone, text: (s.text || '').slice(0, 220) })), consoleErrors: report.consoleErrors.slice(0, 5), httpErrors: report.httpErrors.slice(0, 5) }))
} catch (e) {
  report.fatal = String(e?.stack || e)
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2))
  await page.screenshot({ path: path.join(OUT, 'fatal.png') }).catch(() => {})
  console.error('ADVANCE_ERROR', report.fatal.slice(0, 700))
} finally { await context.close(); await browser.close() }
