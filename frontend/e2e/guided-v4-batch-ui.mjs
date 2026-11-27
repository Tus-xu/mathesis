// guided-v4 批量回归的 UI 截图证据（同一真实链路，补充视觉证据）。
// 只读取 batch/sources.json 中的真实题目，不注入答案。
//
// 用法：node frontend/e2e/guided-v4-batch-ui.mjs
// 输出：docs/superpowers/evidence/guided-v4/batch/ui-*.png + ui-evidence.json

import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/batch'
const SOURCES = path.join(OUT, 'sources.json')
const PHONE = process.env.PHONE || '13800001002'
const CHROME = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
fs.mkdirSync(OUT, { recursive: true })

const evidence = { started_at: new Date().toISOString(), phone: PHONE, steps: [], errors: [] }
const shots = []
async function shot(page, name) {
  const file = path.join(OUT, `${name}.png`)
  await page.screenshot({ path: file, fullPage: false })
  shots.push(file)
  evidence.steps.push({ step: name, at: new Date().toISOString() })
}

function pickQuestion() {
  try {
    const data = JSON.parse(fs.readFileSync(SOURCES, 'utf8'))
    const kb = (data.kb || []).find((s) => s.source_id.startsWith('kb:ff983c1e')) || (data.kb || [])[0]
    if (kb?.question) return kb
  } catch {
    /* sources.json may not exist yet */
  }
  return { source_id: 'fallback', question: '解方程 $x^2-5x+6=0$' }
}

const source = pickQuestion()
evidence.source_id = source.source_id
evidence.question = source.question

const browser = await chromium.launch({ headless: true, executablePath: CHROME })
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(90000)
const consoleErrors = []
page.on('console', (m) => {
  if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 240))
})

async function observe() {
  return page.evaluate(() => {
    const txt = (el) => (el?.textContent || '').replace(/\s+/g, ' ').trim()
    return {
      interactions: [...document.querySelectorAll('.soc-ix:not(.used)')].map((el) => ({
        form: el.getAttribute('data-soc-ix-form'),
        id: el.getAttribute('data-soc-ix-id'),
        text: txt(el).slice(0, 200),
      })),
      waits: [...document.querySelectorAll('.soc-wait')].map((el) => ({
        ready: el.getAttribute('data-wait-ready'),
        text: txt(el).slice(0, 240),
      })),
      choices: [...document.querySelectorAll('.soc-choices')].map((el) => ({
        options: el.querySelectorAll('.soc-choice').length,
        text: txt(el).slice(0, 260),
      })),
      qa: [...document.querySelectorAll('[data-soc-qa]')].map((el) => txt(el).slice(0, 300)),
      backtrack: [...document.querySelectorAll('.soc-backtrack')].map((el) => txt(el).slice(0, 300)),
      citations: [...document.querySelectorAll('[data-soc-citations]')].map((el) => txt(el).slice(0, 300)),
      resume: [...document.querySelectorAll('[data-soc-resume]')].map((el) => txt(el).slice(0, 200)),
      bridge: [...document.querySelectorAll('.soc-bridge')].map((el) => txt(el).slice(0, 200)),
      complete: document.querySelectorAll('.soc-complete').length,
    }
  })
}

try {
  // ---------- 真实 UI 登录（demo SMS） ----------
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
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

  // 首次 UI 登录会强制补全学习档案（API 批量不受影响）。
  if (page.url().includes('/onboarding')) {
    await page.locator('#nickname').fill('批量回归')
    await page.locator('#stage').selectOption('高中')
    await page.locator('#grade').fill('高二')
    await page.getByRole('button', { name: /进入学习空间/ }).click()
    await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
    evidence.onboarding_completed = true
  }
  await shot(page, 'ui-00-logged-in')

  // ---------- 发真实题面 ----------
  await page.goto(`${BASE}/dialog`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
  await page.locator('.ci-ta').fill(source.question)
  await page.locator('.ci-send').click()

  let observed = null
  let shotReading = false
  for (let i = 0; i < 180; i += 1) {
    await page.waitForTimeout(1000)
    observed = await observe()
    if (observed.interactions.length) {
      if (!shotReading) {
        await shot(page, 'ui-01-reading-card')
        shotReading = true
      }
      const card = page.locator('.soc-ix:not(.used)').last()
      const skip = card.locator('.si-skip')
      if (await skip.count()) {
        await skip.click().catch(() => {})
      } else {
        // 兜底：不做结构化作答，等待下一张卡（真实 UI 允许跳过时按钮一定存在）
        await page.waitForTimeout(1500)
      }
      continue
    }
    if (observed.waits.length) break
    if (observed.choices.length) break
    if (observed.complete) break
  }

  if (observed?.waits?.length) {
    const waitCard = page.locator('.soc-wait').last()
    for (let i = 0; i < 180; i += 1) {
      const ready = await waitCard.getAttribute('data-wait-ready').catch(() => null)
      if (ready === '1') break
      await page.waitForTimeout(1000)
    }
    await shot(page, 'ui-02-wait-ready')
    const primary = waitCard.locator('.sw-btn.primary')
    if (await primary.count()) await primary.click().catch(() => {})
    for (let i = 0; i < 90; i += 1) {
      await page.waitForTimeout(1000)
      observed = await observe()
      if (observed.choices.length || observed.interactions.length) break
    }
  }

  if (observed?.interactions?.length) {
    const card = page.locator('.soc-ix:not(.used)').last()
    const skip = card.locator('.si-skip')
    if (await skip.count()) {
      await skip.click().catch(() => {})
      for (let i = 0; i < 90; i += 1) {
        await page.waitForTimeout(1000)
        observed = await observe()
        if (observed.choices.length) break
      }
    }
  }

  if (observed?.choices?.length) {
    await shot(page, 'ui-03-first-choice')
    evidence.first_choice = observed.choices.at(-1)
  } else {
    evidence.errors.push('first_choice_not_seen')
  }

  // ---------- 知识动作（真实提问，观察 citations/回溯） ----------
  if (observed?.choices?.length) {
    await page.locator('.ci-ta').fill('这一步为什么要这样做？教材里对应的知识点是什么？')
    await page.locator('.ci-send').click()
    for (let i = 0; i < 90; i += 1) {
      await page.waitForTimeout(1000)
      observed = await observe()
      if (observed.qa.length || observed.backtrack.length || observed.resume.length) break
    }
    await shot(page, 'ui-04-knowledge-action')
    evidence.knowledge = {
      qa: observed.qa,
      backtrack: observed.backtrack,
      citations: observed.citations,
      resume: observed.resume,
    }
    const resumeBtn = page.locator('[data-soc-resume] button').last()
    if (await resumeBtn.count()) {
      await resumeBtn.click().catch(() => {})
      for (let i = 0; i < 60; i += 1) {
        await page.waitForTimeout(1000)
        observed = await observe()
        if (observed.choices.length) break
      }
      await shot(page, 'ui-05-resumed')
    }
  }

  // ---------- 作答首选卡 ----------
  if (observed?.choices?.length) {
    const first = page.locator('.soc-choices').last().locator('.soc-choice').first()
    if (await first.count()) {
      await first.click().catch(() => {})
      for (let i = 0; i < 45; i += 1) {
        await page.waitForTimeout(1000)
        observed = await observe()
        if (observed.choices.length > 1 || observed.bridge.length || observed.complete) break
      }
      await shot(page, 'ui-06-first-answer')
      evidence.after_answer = observed
    }
  }

  evidence.console_errors = consoleErrors
  evidence.shots = shots
  evidence.finished_at = new Date().toISOString()
} catch (err) {
  evidence.errors.push(String(err?.stack || err))
  await shot(page, 'ui-99-error').catch(() => {})
} finally {
  fs.writeFileSync(path.join(OUT, 'ui-evidence.json'), JSON.stringify(evidence, null, 2), 'utf8')
  await browser.close()
}
