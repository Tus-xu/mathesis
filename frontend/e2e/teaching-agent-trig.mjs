// Teaching Agent v1 真实浏览器全景验收：登录学生 → 真实三角题 → 合法路线/定义域/化简/周期/
// 中途插话/知识卡/第二问 → 逐步截图 + DOM 证据。
// 运行前：API 8000 与前端 5176 已启动，TEACHING_AGENT_ENABLED=1。
// 用法：cd frontend && node e2e/teaching-agent-trig.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/teaching-agent-v1/screens'
const phone = process.env.PHONE || '13800001001'
const QUESTION = process.env.QUESTION
  || '已知函数 f(x)=((sin x-cos x)sin2x)/sin x。(1) 求 f(x) 的定义域及最小正周期；(2) 求 f(x) 的单调递减区间。'
const MAX_TURNS = Number(process.env.MAX_TURNS || 36)
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(60000)
const consoleErrors = []
page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 300)) })
page.on('pageerror', (e) => consoleErrors.push('pageerror: ' + String(e).slice(0, 300)))

const sleep = (ms) => page.waitForTimeout(ms)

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
  if (String(page.url()).includes('/onboarding')) {
    await page.locator('#nickname').fill(process.env.NICKNAME || 'TA视觉验收')
    await page.locator('#stage').selectOption('高中')
    await page.locator('#grade').fill('高二')
    await page.getByRole('button', { name: /进入学习空间/ }).click()
    await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
  }
  await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
  const newConv = page.getByRole('button', { name: /新对话/ }).first()
  if (await newConv.count()) {
    await newConv.click().catch(() => {})
    await page.waitForTimeout(500)
  }
}

async function observe() {
  return page.evaluate(() => {
    const all = (sel) => [...document.querySelectorAll(sel)]
    const text = (e) => (e?.textContent || '').replace(/\s+/g, ' ').trim()
    const ai = all('.ai-bubble').map((e) => ({
      text: text(e).slice(-2200),
      forms: all('.soc-ix:not(.used)').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean),
      choices: all('.soc-choices:not(.used)').map((x) => text(x).slice(0, 500)),
      knowledge: all('.soc-knowledge').map((x) => text(x).slice(0, 900)),
      figures: all('.math-figure, .graph-block').length,
      complete: all('.soc-complete').map((x) => text(x).slice(0, 900)),
      resume: all('[data-soc-resume]').length,
      backtrack: all('.soc-backtrack').length,
    }))
    const liveForms = all('.soc-ix:not(.used)').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean)
    const liveChoices = all('.soc-choices:not(.used)').map((x) => text(x).slice(0, 500))
    const allForms = all('.soc-ix[data-soc-ix-form]').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean)
    return {
      aiCount: ai.length,
      lastAi: ai[ai.length - 1] || null,
      liveForms,
      liveChoices,
      allForms,
      knowledgeCount: all('.soc-knowledge').length,
      figureCount: all('.math-figure, .graph-block').length,
      completeCount: all('.soc-complete').length,
      resumeCount: all('[data-soc-resume]').length,
      backtrackCount: all('.soc-backtrack').length,
      inputDisabled: !!document.querySelector('.ci-ta')?.disabled,
      sendDisabled: !!document.querySelector('.ci-send')?.disabled,
      streaming: !!document.querySelector('.ci-stop'),
    }
  })
}

async function waitIdle(prev) {
  let lastText = prev?.lastAi?.text || ''
  let stable = 0
  for (let i = 0; i < 90; i += 1) {
    await sleep(1000)
    const snap = await observe()
    const t = snap.lastAi?.text || ''
    if (t && t === lastText && !snap.inputDisabled && !snap.streaming) stable += 1
    else stable = 0
    lastText = t
    if (stable >= 2) return snap
    if (snap.completeCount > 0 && !snap.streaming) return snap
  }
  return observe()
}

async function send(text) {
  await page.locator('.ci-ta').waitFor({ timeout: 30000 })
  await page.locator('.ci-ta').fill(text)
  await page.locator('.ci-send:not([disabled])').click()
  await sleep(1200)
}

async function submitLiveForm(answer) {
  const live = page.locator('.soc-ix:not(.used)')
  if (!(await live.count())) return false
  const form = await live.last().getAttribute('data-soc-ix-form')
  // expr_input：结构化式子输入
  const expr = live.last().locator('.ix-ei-input')
  if (form === 'expr_input' && (await expr.count())) {
    await expr.fill(answer)
    await live.last().locator('.ix-submit').click().catch(() => {})
    return true
  }
  // binary：点第一个判断项再提交（概念判断题）
  const bj = live.last().locator('.ix-bj-opt')
  if (form === 'binary' && (await bj.count())) {
    await bj.first().click().catch(() => {})
    await live.last().locator('.ix-submit').click().catch(() => {})
    return true
  }
  // 通用打字回退 / free_text 主通道
  const fallback = live.last().locator('.si-fallback input')
  if (await fallback.count()) {
    await fallback.fill(answer)
    await live.last().locator('.si-fallback .si-send').click().catch(() => {})
    return true
  }
  const main = live.last().locator('.si-input-main')
  if (await main.count()) {
    await main.fill(answer)
    await live.last().locator('.si-ft-actions .si-send').click().catch(() => {})
    return true
  }
  return false
}

/**
 * 依据导师最后一问选择真实数学回答；不依赖固定脚本顺序。
 */
function chooseAnswer(lastText) {
  const t = lastText || ''
  if (/知识卡|知识回溯|概念卡/.test(t)) {
    return '我忘了 sin x=0 的解，给我一张知识卡，看完我再回到题目继续。'
  }
  if (/单调|递减|递增|区间/.test(t) && /第[（(]?2[）)]?|第二|减区间|单调递减区间/.test(t)) {
    return '把 2x-π/4 放进正弦递减区间 [π/2+2kπ, 3π/2+2kπ]，解得 x∈[3π/8+kπ, 7π/8+kπ]，这些点都不在 kπ 上。'
  }
  if (/周期|最小正周期/.test(t)) {
    return '部分周期不能直接推出整体周期；化简后 f(x)=√2 sin(2x-π/4)-1，最小正周期是 π。排除点 kπ 平移 π 后仍是 kπ，所以定义域也保持。'
  }
  if (/化简|展开|sin2x|二倍角|约分/.test(t)) {
    return 'sin2x=2sinx cosx，所以 f(x)=2cosx(sinx-cosx)，约分时保留 x≠kπ；继续化成 √2 sin(2x-π/4)-1。'
  }
  if (/定义域|分母|不能取|kπ|排除/.test(t)) {
    return '分母 sin x 不能为 0，所以 x≠kπ；定义域是 D=R\\{kπ | k∈Z}。'
  }
  if (/先.*哪|从哪|打算|入手|方向|怎么想/.test(t)) {
    return '我想先把 sin2x 展开化简，约分时保留原来分母不为零的限制；你觉得这条路可以吗？'
  }
  if (/验证|检查|对吗|确认/.test(t)) {
    return '我检查了一遍，化简和定义域都保留了原限制，请继续下一步。'
  }
  return '我先写出这一步：先把 sin2x 展开，再保留 x≠kπ 的定义域限制。'
}

await login()
const t0 = Date.now()
await page.locator('.ci-ta').waitFor({ timeout: 60000 })
await send(QUESTION)
let snap = await waitIdle(null)
await page.screenshot({ path: path.join(OUT, 'turn-01-first.png'), fullPage: false })

const turns = []
let interruptionDone = false
let knowledgeRequested = false

for (let turn = 1; turn <= MAX_TURNS; turn += 1) {
  const aiText = snap.lastAi?.text || ''
  turns.push({
    turn,
    aiTail: aiText.slice(-1200),
    liveForms: snap.liveForms,
    liveChoices: snap.liveChoices.length,
    knowledge: snap.knowledgeCount,
    figures: snap.figureCount,
    complete: snap.completeCount,
    resume: snap.resumeCount,
    backtrack: snap.backtrackCount,
  })
  await page.screenshot({ path: path.join(OUT, `turn-${String(turn).padStart(2, '0')}.png`), fullPage: false })
  console.log(`[turn ${turn}] forms=${JSON.stringify(snap.liveForms)} choices=${snap.liveChoices.length} knowledge=${snap.knowledgeCount} figures=${snap.figureCount} complete=${snap.completeCount} ai=${aiText.slice(-160).replace(/\n/g, ' ')}`)
  if (snap.completeCount > 0) break

  // 中途插话（第 3 回合，未完成时）：验证不强制恢复卡、不丢当前题。
  if (!interruptionDone && turn >= 3) {
    interruptionDone = true
    await send('等一下，我还是不太明白：为什么这里要先保证分母不为零？')
    snap = await waitIdle(snap)
    await page.screenshot({ path: path.join(OUT, 'interrupt-question.png'), fullPage: false })
    turns.push({ turn: turn + 0.1, kind: 'interruption', aiTail: (snap.lastAi?.text || '').slice(-1200), resume: snap.resumeCount })
    if (snap.completeCount > 0) break
  }

  // 主动知识卡（在第 5 回合附近），只请求一次。
  if (!knowledgeRequested && process.env.SKIP_KNOWLEDGE !== '1' && turn >= 2 && !/知识卡/.test(aiText)) {
    knowledgeRequested = true
    await send('我忘了 sin x=0 的解是什么，先给我一张知识卡，我看完再回来。')
    snap = await waitIdle(snap)
    await page.screenshot({ path: path.join(OUT, 'knowledge-request.png'), fullPage: false })
    turns.push({ turn: turn + 0.2, kind: 'knowledge', aiTail: (snap.lastAi?.text || '').slice(-1200), knowledge: snap.knowledgeCount })
    if (snap.knowledgeCount > 0) {
      await page.locator('.soc-knowledge').last().screenshot({ path: path.join(OUT, 'knowledge-card.png') }).catch(() => {})
      const dismiss = page.locator('.soc-knowledge [data-soc-knowledge-action="dismiss"]').last()
      if (await dismiss.count()) {
        await dismiss.click().catch(() => {})
        snap = await waitIdle(snap)
      }
    }
    if (snap.completeCount > 0) break
    continue
  }

  // 若出现待作答交互卡，优先通过真实卡片提交；否则用主输入。
  if (snap.liveForms.length && (await submitLiveForm(chooseAnswer(aiText)))) {
    snap = await waitIdle(snap)
    continue
  }
  if (snap.liveChoices.length) {
    // 选择题只在概念辨析时出现；点第一个，避免把“点选=掌握”当成完成。
    await page.locator('.soc-choices:not(.used) .soc-choice').first().click().catch(() => {})
    snap = await waitIdle(snap)
    continue
  }

  await send(chooseAnswer(aiText))
  snap = await waitIdle(snap)
}

const final = await observe()
if (final.completeCount > 0) {
  const completeCard = page.locator('.soc-complete').last()
  await completeCard.scrollIntoViewIfNeeded().catch(() => {})
  await completeCard.screenshot({ path: path.join(OUT, 'complete-card.png') }).catch(() => {})
  await page.screenshot({ path: path.join(OUT, 'final-complete.png'), fullPage: false })
}
await page.evaluate(() => document.querySelector('.dialog-messages')?.scrollTo(0, 0))
await page.waitForTimeout(600)
await page.screenshot({ path: path.join(OUT, 'final-top.png'), fullPage: false })
await page.evaluate(() => document.querySelector('.dialog-messages')?.scrollTo(0, 999999))
await page.waitForTimeout(400)
await page.screenshot({ path: path.join(OUT, 'final.png'), fullPage: false })
const results = {
  question: QUESTION,
  durationMs: Date.now() - t0,
  turns,
  final,
  consoleErrors,
  formsSeen: [...new Set(turns.flatMap((x) => x.liveForms || []))],
  choiceCards: turns.reduce((n, x) => n + (x.liveChoices || 0), 0),
  knowledgeCards: final.knowledgeCount,
  figures: final.figureCount,
  completed: final.completeCount > 0,
  interrupted: interruptionDone,
}
fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(results, null, 2))
console.log(JSON.stringify({ turns: turns.length, completed: results.completed, formsSeen: results.formsSeen, choiceCards: results.choiceCards, knowledgeCards: results.knowledgeCards, figures: results.figures, consoleErrors: consoleErrors.length, durationMs: results.durationMs }, null, 2))
await browser.close()