// 引导式解题 v4 · 课标知识链接 + 教材回溯验收（kb-problem-linking Task 11）。
//
// 真实浏览器 / 真实 /api/agent/chat / 真实 DB，不注入答案、不伪造卡片。
//
// 链路：
//   1) 纯文字概率题（分布列 + 数学期望）走真实 UI 发送；
//   2) 读题交互按产品出口处理（只点卡面已有选项，不填答案）；
//   3) 等待后台求解就绪（≤240s），轮询 DB 等后台课标标注落盘（≤90s）；
//   4) 继续引导，出现步骤选项时故意选非第一项（真实作答）；
//   5) 引导中插问「这一步为什么要这样算？」逼出 socratic_backtrack + socratic_resume；
//   6) 断言回溯卡带层数与教材引用、恢复卡正常渲染、无 GenericCard 原始 JSON；
//   7) 刷新页面重开会话，断言历史里回溯/恢复卡仍按卡片渲染（Task 9 回归）。
//
// DB 只作为标注落盘的后置证据（Python/asyncpg 只读查询）；UI 路径全程真实。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { spawnSync } from 'node:child_process'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/kb-linking'
const PHONE = process.env.PHONE || '13800001010'
const FALLBACK_PHONE = process.env.FALLBACK_PHONE || '13800001001'
const PYTHON = process.env.PYTHON || 'D:/zxsy-math-arena/services/api/.venv/Scripts/python.exe'
const PG_DSN = process.env.PG_DSN || 'postgresql://postgres:postgres@localhost:54329/math_arena_t03'
const QUESTION = process.env.QUESTION || (
  '袋中有3个红球和2个白球，每次有放回地取1个球，共取3次。'
  + '设X为取到红球的次数。(1) 求X的分布列；(2) 求X的数学期望E(X)。'
)
const MID_QUESTION = process.env.MID_QUESTION || '这一步为什么要这样算？'
const MID_FOLLOWUP = process.env.MID_FOLLOWUP || '离散型随机变量的均值是怎么算的？'
// Controller ruling (Task 11 fix round): the tagger's actual set for this problem is
// {cnm_h250 分布列, cnm_h255 二项分布, cnm_h256 二项分布的均值与方差}. h252 (general
// discrete-RV mean) is not required; h256 is the direct binomial-mean topic.
const EXPECTED_TOPIC_SET = (process.env.EXPECTED_TOPIC_SET || 'cnm_h250,cnm_h255,cnm_h256')
  .split(',').map((s) => s.trim()).filter(Boolean)
const MEAN_TOPIC_SET = (process.env.MEAN_TOPIC_SET || 'cnm_h252,cnm_h256')
  .split(',').map((s) => s.trim()).filter(Boolean)
const EXPECTED_TOPIC_NAME = process.env.EXPECTED_TOPIC_NAME || '离散型随机变量的均值'
const WAIT_SOLVE_SEC = Number(process.env.WAIT_SOLVE_SEC || 240)
const WAIT_TAG_SEC = Number(process.env.WAIT_TAG_SEC || 90)
const WAIT_CARD_SEC = Number(process.env.WAIT_CARD_SEC || 120)
fs.mkdirSync(OUT, { recursive: true })

const startedAt = new Date().toISOString()
const consoleErrors = []
const networkErrors = []

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(90000)
page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 240)) })
page.on('response', (r) => {
  if (r.status() >= 500 && r.url().includes('/api/')) {
    networkErrors.push({ status: r.status(), url: r.url().slice(0, 200) })
  }
})

/* ----------------------------- 登录 / 入学档案 ----------------------------- */

async function overlayText() {
  return page.evaluate(() => {
    const o = document.querySelector('vite-error-overlay')
    if (!o) return ''
    return (o.shadowRoot?.textContent || o.textContent || '').replace(/\s+/g, ' ').slice(0, 1200)
  })
}

async function loginWith(phone) {
  await page.goto(`${base}/login`, { waitUntil: 'networkidle' })
  const overlay = await overlayText()
  if (overlay) throw new Error(`vite error overlay: ${overlay}`)
  await page.locator('#preferred-role').selectOption('student')
  const smsTab = page.getByRole('tab', { name: '验证码登录' })
  if (await smsTab.count()) await smsTab.click()
  await page.locator('input.input[placeholder="请输入中国大陆手机号"]').fill(phone)
  const demoNote = page.locator('.demo-note')
  let demoCode = ''
  for (let attempt = 0; attempt < 2 && !demoCode; attempt += 1) {
    await page.getByRole('button', { name: '获取验证码' }).click()
    try {
      await demoNote.waitFor({ timeout: 7000 })
      demoCode = (await demoNote.textContent()).replace(/\D/g, '').slice(0, 6)
    } catch {
      await page.waitForTimeout(3000)
    }
  }
  if (!demoCode) return false
  await page.locator('#auth-otp').fill(demoCode)
  await page.getByRole('button', { name: /安全登录/ }).click()
  await page.waitForURL((u) => !String(u).includes('/login'), { timeout: 30000 })
  return true
}

let phoneUsed = PHONE
if (!(await loginWith(PHONE))) {
  phoneUsed = FALLBACK_PHONE
  if (!(await loginWith(FALLBACK_PHONE))) throw new Error('demo sms code not received')
}

if (String(page.url()).includes('/onboarding/student')) {
  await page.locator('#nickname').fill('课标验收学生')
  await page.locator('#stage').selectOption('高中')
  await page.locator('#grade').fill('高二')
  await page.getByRole('button', { name: '进入学习空间' }).click()
  await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
}
const loginConsoleErrors = consoleErrors.splice(0)
const loginNetworkErrors = networkErrors.splice(0)
await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)

/* ------------------------------- DB 后置证据 ------------------------------- */

const DB_SNIPPET = `
import asyncio, asyncpg, json, sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

async def main():
    dsn, conv = sys.argv[1], sys.argv[2]
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            "select id::text as session_id, question_text, status, "
            "plan->'g4_problem' as problem "
            "from tutor_sessions "
            "where conversation_id=$1::uuid and plan->>'engine'='guided_v4' "
            "and deleted_at is null order by created_at desc limit 1",
            conv,
        )
        if row is None:
            print(json.dumps({"found": False}))
            return
        problem = row["problem"] or {}
        if isinstance(problem, str):
            problem = json.loads(problem)
        print(json.dumps({
            "found": True,
            "session_id": row["session_id"],
            "question_text": row["question_text"],
            "status": row["status"],
            "topics": problem.get("topics") or [],
            "topic_queries": problem.get("topic_queries") or [],
        }, ensure_ascii=False))
    finally:
        await conn.close()

asyncio.run(main())
`

function dbSession(conversationId) {
  if (!conversationId) return { found: false, error: 'no conversation id' }
  const result = spawnSync(
    PYTHON,
    ['-I', '-c', DB_SNIPPET, PG_DSN, conversationId],
    { encoding: 'utf-8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } },
  )
  if (result.status !== 0) {
    return { found: false, error: String(result.stderr || '').slice(-600) }
  }
  const lines = String(result.stdout || '').trim().split(/\r?\n/).filter(Boolean)
  try {
    return JSON.parse(lines[lines.length - 1])
  } catch {
    return { found: false, error: String(result.stdout || '').slice(-600) }
  }
}

function conversationIdFromUrl() {
  const m = String(page.url()).match(/\/dialog\/([0-9a-f-]{36})/i)
  return m ? m[1] : ''
}

/* -------------------------------- DOM 快照 -------------------------------- */

async function snapshot() {
  return page.evaluate(() => {
    const pick = (sel) => [...document.querySelectorAll(sel)]
    const body = document.querySelector('.dialog-messages')?.textContent?.replace(/\s+/g, ' ').trim() || ''
    return {
      body,
      bodyTail: body.slice(-1800),
      url: location.pathname,
      waits: pick('.soc-wait').map((e) => ({
        ready: e.getAttribute('data-wait-ready'),
        text: e.textContent.replace(/\s+/g, ' ').trim().slice(0, 160),
      })),
      choices: pick('.soc-choices:not(.used)').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      interactions: pick('.soc-ix:not(.used)').map((e) => e.getAttribute('data-soc-ix-form')),
      backtrack: pick('[data-soc-backtrack]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      resume: pick('[data-soc-resume]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      qa: pick('[data-soc-qa]').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      errorAnalysis: pick('.soc-error-analysis, [data-soc-error]').length,
      complete: pick('.soc-complete').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
      genericRaw: pick('.generic-card').map((e) => e.textContent.replace(/\s+/g, ' ').trim()),
    }
  })
}

/* ---------------------------- 读题交互（真实出口） ---------------------------- */

async function handleReadingForm() {
  const cards = page.locator('.soc-ix:not(.used)')
  if (!(await cards.count())) return false
  const card = cards.last()
  const form = (await card.getAttribute('data-soc-ix-form')) || ''

  if (form === 'restate_check') {
    // 复述检查：点“三句都对”这一产品内选项，再提交
    const all = card.locator('.ix-rs-all')
    if (await all.count()) await all.click({ timeout: 5000 }).catch(() => {})
  } else if (form === 'triage') {
    // 条件分拣：按“第一张卡 → 第一个栏”的产品交互逐张放，直到可提交
    for (let i = 0; i < 24; i += 1) {
      if (await card.locator('.ix-submit:not([disabled])').count()) break
      const item = card.locator('.ix-tr-card').first()
      if (!(await item.count())) break
      await item.click({ timeout: 4000 }).catch(() => {})
      const bin = card.locator('.ix-tr-bin').first()
      if (await bin.count()) await bin.click({ timeout: 4000 }).catch(() => {})
    }
  } else {
    // 通用：先点卡面第一个选项按钮，不注入任何答案文本
    const opt = card.locator('.si-body button').first()
    if (await opt.count()) await opt.click({ timeout: 4000 }).catch(() => {})
  }

  const submit = card.locator('.ix-submit:not([disabled])')
  if (await submit.count()) {
    await submit.click({ timeout: 5000 }).catch(() => {})
    await page.waitForTimeout(900)
    return true
  }
  const skip = card.locator('.si-skip')
  if (await skip.count()) {
    await skip.click({ timeout: 5000 }).catch(() => {})
    await page.waitForTimeout(900)
    return true
  }
  return false
}

async function settleCards(maxSeconds, { handleReading = true } = {}) {
  const deadline = Date.now() + maxSeconds * 1000
  let snap = await snapshot()
  while (Date.now() < deadline) {
    snap = await snapshot()
    if (snap.waits.length || snap.choices.length || snap.complete.length) return snap
    if (handleReading) {
      const handled = await handleReadingForm()
      if (handled) continue
    }
    await page.waitForTimeout(1000)
  }
  return snap
}

/* ------------------------------ 等待后台求解 ------------------------------ */

async function waitForSolveReady(maxSeconds) {
  const waitCard = page.locator('.soc-wait').last()
  const started = Date.now()
  for (let i = 0; i < maxSeconds; i += 1) {
    const ready = await waitCard.getAttribute('data-wait-ready').catch(() => null)
    if (ready === '1') return { ready: true, ms: Date.now() - started }
    const text = (await waitCard.textContent().catch(() => '')) || ''
    if (text.includes('后台求解没有完成')) {
      // 失败态有真实“重试求解”出口；只点一次，避免循环重试
      const retry = waitCard.locator('[data-wait-action="retry"]')
      if (await retry.count()) await retry.click().catch(() => {})
    }
    await page.waitForTimeout(1000)
  }
  return { ready: false, ms: Date.now() - started }
}

/* ------------------------------ 点击非首选项 ------------------------------ */

async function pickNonFirstChoice() {
  const card = page.locator('.soc-choices:not(.used)').last()
  if (!(await card.count())) return null
  const options = card.locator('.soc-choice:not([disabled])')
  const count = await options.count()
  if (!count) return null
  const index = count > 1 ? 1 : 0
  const option = options.nth(index)
  const text = ((await option.textContent()) || '').replace(/\s+/g, ' ').trim().slice(0, 160)
  await option.click({ timeout: 10000 }).catch(() => {})
  await page.waitForTimeout(1800)
  return { index, text, optionCount: count }
}

/* --------------------------------- 主流程 --------------------------------- */

await page.locator('.ci-ta').waitFor({ timeout: 60000 })
await page.locator('.ci-ta').fill(QUESTION)
await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 30000 })
await page.locator('.ci-send').click()

let snap = await settleCards(WAIT_SOLVE_SEC)
await page.screenshot({ path: path.join(OUT, '01-after-send-reading.png'), fullPage: false })

let waitMs = 0
let solveReady = null
if (snap.waits.length) {
  solveReady = await waitForSolveReady(WAIT_SOLVE_SEC)
  waitMs = solveReady.ms
  await page.screenshot({ path: path.join(OUT, '02-wait-ready.png'), fullPage: false })
}

const conversationId = conversationIdFromUrl()

// 后台课标标注在求解事务 commit 之后才跑；先等它落盘再点“继续引导”，
// 避免继续回合用旧的 in-memory g4_problem 覆盖刚写入的 topics。
let tagInfo = { found: false }
const tagDeadline = Date.now() + WAIT_TAG_SEC * 1000
while (Date.now() < tagDeadline) {
  tagInfo = dbSession(conversationId)
  const topics = Array.isArray(tagInfo.topics) ? tagInfo.topics : []
  if (topics.length) break
  if (tagInfo.found === false && tagInfo.error) break
  await page.waitForTimeout(3000)
}
const initialTopicCodes = (Array.isArray(tagInfo.topics) ? tagInfo.topics : [])
  .map((t) => String(t.code || '')).filter(Boolean)

if (snap.waits.length && solveReady?.ready) {
  const cont = page.locator('.soc-wait').last().locator('[data-wait-action="continue"]')
  if (await cont.count()) await cont.click({ timeout: 10000 }).catch(() => {})
  // 旧的等待卡仍留在消息列表里，不能把 `.soc-wait` 当“本回合结束”信号；
  // 明确等“新的步骤选项/完成卡”，期间处理新出现的读题交互。
  const deadline = Date.now() + WAIT_CARD_SEC * 1000
  while (Date.now() < deadline) {
    const s = await snapshot()
    if (s.choices.length || s.complete.length) { snap = s; break }
    if (await page.locator('.soc-ix:not(.used)').count()) {
      if (await handleReadingForm()) continue
    }
    await page.waitForTimeout(1000)
  }
  // 等流结束，保证选项卡已完整挂载
  for (let i = 0; i < 20; i += 1) {
    if (!(await page.locator('.ci-send[disabled]').count())) break
    await page.waitForTimeout(500)
  }
}
await page.screenshot({ path: path.join(OUT, '03-first-guidance.png'), fullPage: false })

/* ---------------------- 非首选项（真实作答）→ 确定性回溯 ---------------------- */

async function waitForNewCard(before, maxSeconds) {
  const deadline = Date.now() + maxSeconds * 1000
  let s = await snapshot()
  while (Date.now() < deadline) {
    s = await snapshot()
    if (
      s.backtrack.length > before.backtrack
      || s.resume.length > before.resume
      || s.qa.length > before.qa
    ) return s
    await page.waitForTimeout(1000)
  }
  return s
}

const beforeChoice = await snapshot()
const choicePick = await pickNonFirstChoice()
const afterChoice = choicePick
  ? await waitForNewCard(beforeChoice, WAIT_CARD_SEC)
  : await snapshot()
await page.waitForTimeout(2500)
await page.screenshot({ path: path.join(OUT, '04-non-first-choice.png'), fullPage: false })

/* ---------------------- 打开回溯弹层：层数 + 教材引用 ---------------------- */

async function readBacktrackPanel(fileName = '05-backtrack-open.png') {
  const root = page.locator('[data-soc-backtrack]').last()
  if (!(await root.count())) return null
  const reopen = root.locator('.sb-reopen-btn')
  if (await reopen.count()) {
    await reopen.click({ timeout: 8000 }).catch(() => {})
    await page.waitForTimeout(1200)
  }
  const detail = await page.evaluate(() => {
    const tabs = [...document.querySelectorAll('.sb-panel .sb-tab')]
    const cites = [...document.querySelectorAll('.sb-panel .sb-cite')].map((e) => ({
      title: (e.querySelector('.sb-cite-title')?.textContent || '').replace(/\s+/g, ' ').trim(),
      quote: (e.querySelector('.sb-cite-quote')?.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 220),
    }))
    const panel = document.querySelector('.sb-panel')
    return {
      open: !!panel,
      layerCount: tabs.length,
      layerLabels: tabs.map((e) => (e.querySelector('.sb-tab-label')?.textContent || '').replace(/\s+/g, ' ').trim()),
      kicker: (document.querySelector('.sb-panel .sb-kicker')?.textContent || '').replace(/\s+/g, ' ').trim(),
      title: (document.querySelector('.sb-panel .sb-title')?.textContent || '').replace(/\s+/g, ' ').trim(),
      cites,
      panelText: (panel?.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 2400),
    }
  })
  await page.screenshot({ path: path.join(OUT, fileName), fullPage: false })
  const close = page.locator('.sb-panel .sb-close')
  if (await close.count()) await close.click().catch(() => {})
  await page.waitForTimeout(400)
  return detail
}

const backtrackDetail = await readBacktrackPanel()

/* --------------------- 引导中插问 → QA + socratic_resume --------------------- */

async function askAndWait(question) {
  const before = await snapshot()
  await page.locator('.ci-ta').fill(question)
  await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 30000 })
  await page.locator('.ci-send').click()
  const started = Date.now()
  let s = await waitForNewCard(before, WAIT_CARD_SEC)
  // 等流结束，避免提前导航把请求取消（会触发后端 Cancel + DetachedInstance）
  for (let i = 0; i < 30; i += 1) {
    if (!(await page.locator('.ci-send[disabled]').count())) break
    await page.waitForTimeout(1000)
    s = await snapshot()
  }
  await page.waitForTimeout(1200)
  return {
    ms: Date.now() - started,
    backtracks: s.backtrack.length - before.backtrack.length,
    resumes: s.resume.length - before.resume.length,
    qa: s.qa.length - before.qa.length,
  }
}

const mid = await askAndWait(MID_QUESTION)
await page.screenshot({ path: path.join(OUT, '06-mid-question.png'), fullPage: false })

// 若固定问句只出 QA（没有新的回溯），再用真实 UI 补一个知识点问句；
// 两个问句都原样记录，不做任何注入。
let followup = null
if (mid.backtracks <= 0) {
  followup = await askAndWait(MID_FOLLOWUP)
  await page.screenshot({ path: path.join(OUT, '06b-mid-followup.png'), fullPage: false })
}
const followupBacktrackDetail = (followup && followup.backtracks > 0)
  ? await readBacktrackPanel('06b-followup-backtrack-open.png')
  : null

const after = await snapshot()
const genericRawText = after.genericRaw.join('\n')
const resumeRawJson = /socratic_resume|"card_type"|\{"plan":/.test(genericRawText)

// 第一屏断言
const firstPass = await page.evaluate(() => {
  const backtracks = [...document.querySelectorAll('[data-soc-backtrack]')]
  const resumes = [...document.querySelectorAll('[data-soc-resume]')]
  const generics = [...document.querySelectorAll('.generic-card')]
  const genericText = generics.map((e) => e.textContent || '').join('\n')
  return {
    backtrackCount: backtracks.length,
    resumeCount: resumes.length,
    backtrackText: backtracks.map((e) => (e.textContent || '').replace(/\s+/g, ' ').trim()).join(' | '),
    resumeText: resumes.map((e) => (e.textContent || '').replace(/\s+/g, ' ').trim()).join(' | '),
    genericCount: generics.length,
    genericHasResume: /socratic_resume/.test(genericText),
    genericHasRawJson: /"card_type"|\{"plan":|\\"card_type\\"/.test(genericText),
  }
})
await page.screenshot({ path: path.join(OUT, '07-cards.png'), fullPage: false })

// 刷新并重开会话：历史路径必须仍按卡片渲染（Task 9 回归）
let historyPass = null
if (conversationId) {
  await page.goto(`${base}/dialog/${conversationId}`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1500)
  for (let i = 0; i < 30; i += 1) {
    const has = await page.locator('[data-soc-resume], [data-soc-backtrack]').count()
    if (has) break
    await page.waitForTimeout(1000)
  }
  historyPass = await page.evaluate(() => {
    const backtracks = [...document.querySelectorAll('[data-soc-backtrack]')]
    const resumes = [...document.querySelectorAll('[data-soc-resume]')]
    const generics = [...document.querySelectorAll('.generic-card')]
    const genericText = generics.map((e) => e.textContent || '').join('\n')
    return {
      backtrackCount: backtracks.length,
      resumeCount: resumes.length,
      backtrackText: backtracks.map((e) => (e.textContent || '').replace(/\s+/g, ' ').trim()).join(' | '),
      resumeText: resumes.map((e) => (e.textContent || '').replace(/\s+/g, ' ').trim()).join(' | '),
      genericCount: generics.length,
      genericHasResume: /socratic_resume/.test(genericText),
      genericHasRawJson: /"card_type"|\{"plan":|\\"card_type\\"/.test(genericText),
    }
  })
  await page.screenshot({ path: path.join(OUT, '08-history-reload.png'), fullPage: false })
}

// 标注最终确认（回溯/恢复卡出现后后台标注应早已落盘，再取一次快照）
const finalTag = dbSession(conversationId)
const finalTopics = Array.isArray(finalTag.topics) ? finalTag.topics : []
const topicCodes = finalTopics.map((t) => String(t.code || '')).filter(Boolean)

const combinedBacktrackText = [
  firstPass.backtrackText,
  backtrackDetail?.panelText || '',
  backtrackDetail?.title || '',
  ...(backtrackDetail?.cites || []).map((c) => `${c.title} ${c.quote}`),
].join(' ')

const hasTopicOrCitation = (
  combinedBacktrackText.includes(EXPECTED_TOPIC_NAME)
  || /《[^》]+》/.test(combinedBacktrackText)
  || (backtrackDetail?.cites || []).length > 0
)

const result = {
  timestamp: startedAt,
  finished_at: new Date().toISOString(),
  base,
  phone: phoneUsed,
  question: QUESTION,
  mid_question: MID_QUESTION,
  mid_followup: followup ? MID_FOLLOWUP : null,
  expected_topic_set: EXPECTED_TOPIC_SET,
  mean_topic_set: MEAN_TOPIC_SET,
  expected_topic_name: EXPECTED_TOPIC_NAME,
  conversation_id: conversationId || null,
  tutor_session_id: finalTag.session_id || tagInfo.session_id || null,
  solve_ready: solveReady ? solveReady.ready : false,
  wait_ms: waitMs,
  tag_wait_initial_codes: initialTopicCodes,
  topic_codes: topicCodes,
  topic_tags: finalTopics,
  topic_queries: finalTag.topic_queries || tagInfo.topic_queries || [],
  h252_present_diagnostic: topicCodes.includes('cnm_h252'),
  choice_pick: choicePick,
  mid: { ms: mid.ms, backtracks: mid.backtracks, resumes: mid.resumes, qa: mid.qa },
  followup: followup
    ? { ms: followup.ms, backtracks: followup.backtracks, resumes: followup.resumes, qa: followup.qa }
    : null,
  backtrack_layers: backtrackDetail?.layerCount ?? firstPass.backtrackCount,
  backtrack_layer_labels: backtrackDetail?.layerLabels || [],
  backtrack_title: backtrackDetail?.title || '',
  backtrack_kicker: backtrackDetail?.kicker || '',
  citations: backtrackDetail?.cites || [],
  citation_count: (backtrackDetail?.cites || []).length,
  followup_backtrack: followupBacktrackDetail
    ? {
        layers: followupBacktrackDetail.layerCount,
        layer_labels: followupBacktrackDetail.layerLabels,
        title: followupBacktrackDetail.title,
        citations: followupBacktrackDetail.cites,
      }
    : null,
  backtrack_text_has_topic_or_citation: hasTopicOrCitation,
  resume_raw_json: resumeRawJson,
  first_screen: firstPass,
  history_reload: historyPass,
  login_console_errors: loginConsoleErrors,
  login_network_errors: loginNetworkErrors,
  console_errors: consoleErrors,
  network_errors: networkErrors,
  assertions: {
    backtrack_card_visible: firstPass.backtrackCount > 0,
    resume_card_visible: firstPass.resumeCount > 0,
    backtrack_layers_ge_2: (backtrackDetail?.layerCount ?? 0) >= 2,
    citations_gt_0: (backtrackDetail?.cites || []).length > 0,
    backtrack_text_has_topic_or_citation: hasTopicOrCitation,
    no_generic_resume_json: !firstPass.genericHasResume && !resumeRawJson,
    history_resume_rendered: (historyPass?.resumeCount || 0) > 0,
    history_backtrack_rendered: (historyPass?.backtrackCount || 0) > 0,
    history_no_generic_resume_json: !!historyPass && !historyPass.genericHasResume && !historyPass.genericHasRawJson,
    mid_resume_emitted: mid.resumes > 0,
    mid_question_backtrack_emitted: mid.backtracks > 0 || (followup?.backtracks || 0) > 0,
    topic_tag_present: topicCodes.length > 0,
    expected_topic_set_hit: topicCodes.some((code) => EXPECTED_TOPIC_SET.includes(code)),
    mean_topic_present: topicCodes.some((code) => MEAN_TOPIC_SET.includes(code)),
  },
}

result.assertion_failures = Object.entries(result.assertions)
  .filter(([, v]) => v !== true)
  .map(([k]) => k)
result.ok = result.assertion_failures.length === 0

fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(result, null, 2), 'utf-8')
fs.writeFileSync(
  path.join(OUT, 'run.log'),
  `${JSON.stringify({
    timestamp: result.timestamp,
    phone: phoneUsed,
    conversation_id: conversationId,
    tutor_session_id: result.tutor_session_id,
    topic_codes: topicCodes,
    ok: result.ok,
    exit_code: result.ok ? 0 : 1,
    assertion_failures: result.assertion_failures,
    console_errors: consoleErrors,
    network_errors: networkErrors,
  }, null, 2)}\n`,
  'utf-8',
)
console.log(JSON.stringify(result, null, 2))
await browser.close()
if (!result.ok) process.exitCode = 1
