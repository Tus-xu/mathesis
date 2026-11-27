// 长题 + 插问压力验收（真实浏览器 / 真实 API，不注入答案、不改产品）。
//
// 目标：
//   1) 200 字左右的三小问文本题走完读题 → 等待 → 继续 → 首个引导动作；
//   2) 引导中插入一个概念问题，观察 QA/知识回溯/恢复卡；
//   3) 断言无白屏、无原始 reasoning/内部 JSON、QA 正文有界、无 5xx / 未捕获 console error。
// 截断注入不是本脚本的职责：真实 provider 未触发 length 时，details 里如实说明。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/long-output'
const phone = process.env.PHONE || '13800001007'
fs.mkdirSync(OUT, { recursive: true })

const QUESTION = process.env.QUESTION || (
  '已知函数 f(x)=x^3-3x^2+2，其定义域为 R。 '
  + '(1) 求函数 f(x) 的单调区间，并说明每个单调区间上函数值的变化趋势； '
  + '(2) 求函数 f(x) 的极大值与极小值，并判断当关于 x 的方程 f(x)=m 有三个不同实根时，实数 m 的取值范围； '
  + '(3) 设 g(x)=f(x)-kx，若 g(x) 在区间 [0,2] 上单调递减，求实数 k 的取值范围，并说明取等号时是否仍满足条件。'
)
const MID_QUESTION = process.env.MID_QUESTION || '这一步为什么要先判断导数的符号？'

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(60000)
const consoleErrors = []
const networkErrors = []
page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 240)) })
page.on('response', (r) => {
  if (r.status() >= 500 && r.url().includes('/api/')) {
    networkErrors.push({ status: r.status(), url: r.url().slice(0, 180) })
  }
})

async function login() {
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
  if (String(page.url()).includes('/onboarding/student')) {
    await page.locator('#nickname').fill('长输出验收')
    await page.locator('#stage').selectOption('高中')
    await page.locator('#grade').fill('高二')
    await page.getByRole('button', { name: /进入学习空间/ }).click()
    await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
  }
  await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
}

async function snapshot() {
  return page.evaluate(() => {
    const pick = (sel) => [...document.querySelectorAll(sel)]
    const body = document.querySelector('.dialog-messages')?.textContent?.replace(/\s+/g, ' ').trim() || ''
    return {
      body,
      bodyTail: body.slice(-1600),
      waits: pick('.soc-wait').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      waitReady: pick('.soc-wait').map((e) => e.getAttribute('data-wait-ready')),
      choices: pick('.soc-choices:not(.used)').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      qa: pick('[data-soc-qa]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      qaAnswer: pick('[data-soc-qa] .sq-answer').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      backtrack: pick('.soc-backtrack').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      resume: pick('[data-soc-resume]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      complete: pick('.soc-complete').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      interactions: pick('.soc-ix:not(.used)').map((e) => e.getAttribute('data-soc-ix-form')),
      problemTextPresent: body.includes('已知函数 f(x)=x^3-3x^2+2'),
    }
  })
}

async function handleReading() {
  const live = page.locator('.soc-ix:not(.used)')
  if (!(await live.count())) return false
  const card = live.last()
  const form = (await card.getAttribute('data-soc-ix-form')) || ''
  if (form === 'restate_check') {
    const all = card.locator('.ix-rs-all')
    if (await all.count()) await all.click({ timeout: 5000 }).catch(() => {})
    const submit = card.locator('.ix-submit:not([disabled])')
    if (await submit.count()) await submit.click({ timeout: 5000 }).catch(() => {})
  } else {
    const skip = card.locator('.si-skip')
    if (await skip.count()) await skip.click({ timeout: 5000 }).catch(() => {})
  }
  await page.waitForTimeout(1000)
  return true
}

await login()
const t0 = Date.now()
await page.locator('.ci-ta').waitFor({ timeout: 60000 })
await page.locator('.ci-ta').fill(QUESTION)
await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 30000 })
await page.locator('.ci-send').click()

// 读题：annotate/triage/restate 都走产品自带出口
let snap = await snapshot()
for (let i = 0; i < 180; i += 1) {
  await page.waitForTimeout(1000)
  snap = await snapshot()
  if (snap.waits.length || snap.choices.length || snap.complete.length) break
  if (await handleReading()) continue
}
await page.screenshot({ path: path.join(OUT, '01-after-reading.png'), fullPage: false })

// 等待后台求解
let waitMs = 0
if (snap.waits.length) {
  const waitCard = page.locator('.soc-wait').last()
  const waitStart = Date.now()
  for (let i = 0; i < 240; i += 1) {
    await page.waitForTimeout(1000)
    const ready = await waitCard.getAttribute('data-wait-ready').catch(() => null)
    if (ready === '1') break
    snap = await snapshot()
    if (snap.complete.length) break
  }
  waitMs = Date.now() - waitStart
  await page.screenshot({ path: path.join(OUT, '02-wait-ready.png'), fullPage: false })
  if (!snap.complete.length) {
    const primary = waitCard.locator('.sw-btn.primary')
    if (await primary.count()) await primary.click().catch(() => {})
    for (let i = 0; i < 120; i += 1) {
      await page.waitForTimeout(1000)
      snap = await snapshot()
      if (snap.choices.length || snap.complete.length) break
      if (await handleReading()) continue
    }
  }
}

// 先作答一次，产生真实引导推进
let firstChoice = ''
if (snap.choices.length) {
  const card = page.locator('.soc-choices:not(.used)').last()
  const option = card.locator('.soc-choice:not([disabled])').first()
  if (await option.count()) {
    firstChoice = ((await option.textContent()) || '').trim().slice(0, 120)
    await option.click({ timeout: 10000 }).catch(() => {})
    await page.waitForTimeout(1500)
  }
}
await page.screenshot({ path: path.join(OUT, '03-first-choice.png'), fullPage: false })

// 引导中插问
const qaStart = Date.now()
await page.locator('.ci-ta').fill(MID_QUESTION)
await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 30000 })
await page.locator('.ci-send').click()
let qaMs = 0
let qaSnap = null
for (let i = 0; i < 120; i += 1) {
  await page.waitForTimeout(1000)
  qaSnap = await snapshot()
  if (qaSnap.qa.length || qaSnap.backtrack.length || qaSnap.resume.length) break
}
qaMs = Date.now() - qaStart
await page.screenshot({ path: path.join(OUT, '04-mid-question.png'), fullPage: false })

const finalSnap = await snapshot()
const rawReasoningPatterns = [
  'reasoning_content',
  '"reasoning"',
  '系统提示词',
  '内部推理',
  '"steps":',
  '"claims":',
]
const rawHits = rawReasoningPatterns.filter((p) => finalSnap.body.includes(p))
const qaText = (finalSnap.qaAnswer[0] || finalSnap.qa[0] || '')
  .replace(MID_QUESTION, '').trim()
const qaAnswerChars = qaText.length
const whiteScreen = finalSnap.body.length < 30 || !finalSnap.problemTextPresent

const result = {
  elapsedMs: Date.now() - t0,
  waitMs,
  qaMs,
  firstChoice,
  questionChars: QUESTION.length,
  midQuestion: MID_QUESTION,
  cardTypes: {
    wait: finalSnap.waits.length,
    choice: finalSnap.choices.length,
    qa: finalSnap.qa.length,
    backtrack: finalSnap.backtrack.length,
    resume: finalSnap.resume.length,
    complete: finalSnap.complete.length,
  },
  qaAnswerChars,
  qaAnswerBounded: qaAnswerChars > 0 && qaAnswerChars <= 600,
  whiteScreen,
  rawReasoningHits: rawHits,
  rawReasoningFree: rawHits.length === 0,
  consoleErrors,
  networkErrors,
  bodyTail: finalSnap.bodyTail,
  note: '真实 provider 未触发 length 截断注入；本 lane 验证长题/长思考下的可读、有界与无推理泄漏。',
}
fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(result, null, 2))
console.log(JSON.stringify(result, null, 2))
await browser.close()
