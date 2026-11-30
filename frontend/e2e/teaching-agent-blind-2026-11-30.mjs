// Teaching Agent v1 · 学生人物化盲测（2026-11-30 上下文/视觉整改）
// 真实浏览器：登录学生 → 真实三角题 → 情绪抱怨/知识卡/换话题/上下文记忆探针
// → 两问完成 → 每步截图 + DOM 证据。
//
// 运行前：API 8000 与前端 5176 已启动，TEACHING_AGENT_ENABLED=1。
// 用法：cd frontend && PHONE=<demo-phone> node e2e/teaching-agent-blind-2026-11-30.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/teaching-agent-v1/context-ux-20261130'
const phone = process.env.PHONE || '13800000000'
const QUESTION = process.env.QUESTION
  || '已知函数 f(x)=((sin x-cos x)sin2x)/sin x。(1) 求 f(x) 的定义域及最小正周期；(2) 求 f(x) 的单调递减区间。'
const MAX_TURNS = Number(process.env.MAX_TURNS || 40)
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(90000)
const consoleErrors = []
page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 400)) })
page.on('pageerror', (e) => consoleErrors.push('pageerror: ' + String(e).slice(0, 400)))

const sleep = (ms) => page.waitForTimeout(ms)
const stamp = () => new Date().toISOString().replace(/[:.]/g, '-')

async function shot(name) {
  await page.screenshot({ path: path.join(OUT, `${stamp()}-${name}.png`), fullPage: false })
}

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
    await page.locator('#nickname').fill(process.env.NICKNAME || '人物化盲测学生')
    await page.locator('#stage').selectOption('高中')
    await page.locator('#grade').fill('高二')
    await page.getByRole('button', { name: /进入学习空间/ }).click()
    await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
  }
  await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
  // 每次验收开始新对话，避免复用上一次会话中的历史知识卡/卡片。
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
      text: text(e).slice(-2600),
      forms: all('.soc-ix:not(.used)').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean),
      choices: all('.soc-choices:not(.used)').map((x) => text(x).slice(0, 600)),
      knowledge: all('.soc-knowledge').map((x) => ({
        title: text(x.querySelector('.sk-title')).slice(0, 160),
        source: x.getAttribute('data-soc-knowledge-source') || '',
        sourceLabel: text(x.querySelector('.sk-source')).slice(0, 80),
        layers: all('.sk-node', x).length,
        hasFigure: all('.sk-visual .math-figure').length > 0,
        text: text(x).slice(0, 1000),
      })),
      figures: all('.math-figure, .graph-block').length,
      complete: all('.soc-complete').map((x) => text(x).slice(0, 1200)),
      resume: all('[data-soc-resume]').length,
      backtrack: all('.soc-backtrack').length,
    }))
    const liveForms = all('.soc-ix:not(.used)').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean)
    const liveChoices = all('.soc-choices:not(.used)').map((x) => text(x).slice(0, 600))
    const allForms = all('.soc-ix[data-soc-ix-form]').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean)
    return {
      aiCount: ai.length,
      lastAi: ai[ai.length - 1] || null,
      liveForms,
      liveChoices,
      formLead: text(all('.soc-ix:not(.used) .si-lead').at(-1)).slice(0, 500),
      allForms,
      knowledgeCount: all('.soc-knowledge').length,
      knowledgeFigureCount: all('.soc-knowledge .sk-visual .math-figure').length,
      knowledgeChainCount: all('.soc-knowledge .sk-chain').length,
      figureCount: all('.math-figure, .graph-block').length,
      completeCount: all('.soc-complete').length,
      resumeCount: all('[data-soc-resume]').length,
      backtrackCount: all('.soc-backtrack').length,
      inputDisabled: !!document.querySelector('.ci-ta')?.disabled,
      sendDisabled: !!document.querySelector('.ci-send')?.disabled,
      streaming: !!document.querySelector('.ci-stop'),
      thinkingToggle: (() => {
        const el = document.querySelector('[data-ci-thinking-toggle]')
        return el ? el.getAttribute('aria-checked') : null
      })(),
    }
  })
}

async function waitIdle(prev) {
  let lastText = prev?.lastAi?.text || ''
  let stable = 0
  for (let i = 0; i < 120; i += 1) {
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

function compactAnswer(lastText, lead = '') {
  const t = lastText || ''
  const cardTask = String(lead || '')
  // 卡片自己的 prompt 优先：同一轮 AI 文本可能同时提到“定义域”和“化简”，
  // 必须按本轮卡片真正要求的动作作答。
  if (/周期|最小正周期/.test(cardTask)) return 'π'
  if (/哪个二倍角|写成一项/.test(cardTask)) return 'sin2x'
  if (/乘开|展开成几项|哪两项|展开后/.test(cardTask)) return '2sinxcosx−2cos²x'
  if (/辅助角|合并成.*正弦|√2|最简形式/.test(cardTask)) return '√2sin(2x−π/4)−1'
  if (/sin2x.*cos2x|cos2x.*sin2x|用 sin2x|用sin2x/.test(cardTask)) return 'sin2x−cos2x−1'
  if (/同时加上|三部分.*加|中间结果/.test(cardTask)) return '3π/4+2kπ≤2x≤7π/4+2kπ'
  if (/除以 ?2|两边.*除以|解出 x 的范围|写出 x 的范围/.test(cardTask)) return '[3π/8+kπ,7π/8+kπ]'
  if (/定义域|分母|排除/.test(cardTask)) return 'x≠kπ'
  if (/约掉|约分|约去|化简|sin2x|二倍角/.test(cardTask)) return '2cosx(sinx−cosx)'

  if (/同时加上|三部分.*加|中间结果/.test(t)) return '3π/4+2kπ≤2x≤7π/4+2kπ'
  if (/除以 ?2|两边.*除以|解出 x 的范围|写出 x 的范围/.test(t)) return '[3π/8+kπ,7π/8+kπ]'
  if (/乘开|展开成几项|哪两项|展开后/.test(t)) return '2sinxcosx−2cos²x'
  if (/哪个二倍角|写成一项/.test(t)) return 'sin2x'
  if (/sin2x.*cos2x|cos2x.*sin2x|用 sin2x|用sin2x/.test(t)) return 'sin2x−cos2x−1'
  if (/辅助角|合并成.*正弦|√2|最简形式/.test(t)) return '√2sin(2x−π/4)−1'
  if (/约掉|约分|约去|化简|sin2x|二倍角/.test(t)) return '2cosx(sinx−cosx)'
  if (/定义域|分母|排除/.test(t)) return 'x≠kπ'
  if (/周期|最小正周期/.test(t)) return 'π'
  if (/递减|单调|区间/.test(t)) return '[3π/8+kπ,7π/8+kπ]'
  return 'x≠kπ'
}

async function submitLiveForm(answer) {
  const live = page.locator('.soc-ix:not(.used)')
  if (!(await live.count())) return false
  const form = await live.last().getAttribute('data-soc-ix-form')
  const expr = live.last().locator('.ix-ei-input')
  if ((form === 'expr_input' || form === 'free_text') && (await expr.count())) {
    await expr.fill(answer)
    await live.last().locator('.ix-submit:not([disabled])').click({ timeout: 5000 }).catch(() => {})
    return true
  }
  if (form === 'binary') {
    const bj = live.last().locator('.ix-bj-opt')
    if (await bj.count()) {
      await bj.first().click().catch(() => {})
      await live.last().locator('.ix-submit').click().catch(() => {})
      return true
    }
  }
  if (form === 'cloze') {
    const blanks = live.last().locator('.ix-cz-blank')
    const blankCount = await blanks.count()
    for (let i = 0; i < blankCount; i += 1) {
      await blanks.nth(i).click().catch(() => {})
      const opts = live.last().locator('.ix-cz-opt')
      if (!(await opts.count())) continue
      const texts = (await opts.allTextContents()).map((s) => s.trim())
      let pick = 0
      const wanted = String(answer || '')
      const hit = texts.findIndex((s) => s && (wanted.includes(s) || s.includes(wanted)))
      if (hit >= 0) pick = hit
      await opts.nth(pick).click().catch(() => {})
    }
    await live.last().locator('.ix-submit').click().catch(() => {})
    return true
  }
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

function personaReply(lastText, state) {
  const t = lastText || ''
  if (state.complaintDone === false && t) {
    state.complaintDone = true
    return '老师……这题看起来好复杂，我有点乱，也有点烦。我是不是先从分母看？'
  }
  if (/第二问|递减|单调递减|减区间|递减区间|区间/.test(t)) {
    return '把 2x−π/4 放进正弦递减区间 [π/2+2kπ, 3π/2+2kπ]，解得 x∈[3π/8+kπ, 7π/8+kπ]，这些点都不在 kπ 上。'
  }
  if (/(最小正周期|周期)(是|为)?多少|求[^。？?]*周期/.test(t)) {
    return '化成 √2 sin(2x−π/4)−1 后，最小正周期是 π；排除点 kπ 平移 π 后还是 kπ。'
  }
  if (/增加多少|整个角增加|角增加/.test(t)) {
    return 'x 增加 π 时，2x 增加 2π，所以最小正周期是 π；排除点 kπ 平移 π 后还是 kπ。'
  }
  if (/约掉|约分|展开|化简|sin2x|二倍角/.test(t)) {
    return 'sin2x=2sinx cosx，所以原式=2cosx(sinx−cosx)，约分时保留 x≠kπ；继续化成 √2 sin(2x−π/4)−1。'
  }
  if (/sin2x.*cos2x|写成.*sin2x.*cos2x|组合/.test(t)) {
    return '2sinxcosx−2cos²x=sin2x−cos2x−1，再合并成 √2 sin(2x−π/4)−1。'
  }
  if (/定义域|分母|不能取|kπ|排除/.test(t)) {
    return '分母 sin x 不能为 0，所以 x≠kπ（k∈Z）。我这样写可以吗？'
  }
  if (/验证|检查|对吗|确认/.test(t)) {
    return '我检查了一遍，定义域和化简都保留了原限制，请继续。'
  }
  return '我先试着写出这一步：先把 sin2x 展开，再保留 x≠kπ 的定义域限制。'
}

await login()
const t0 = Date.now()
await page.locator('.ci-ta').waitFor({ timeout: 60000 })
let initialToggle = (await observe()).thinkingToggle
if (process.env.THINKING === '1') {
  await page.locator('[data-ci-thinking-toggle]').click()
  initialToggle = (await observe()).thinkingToggle
}
await shot('00-initial')
await send(QUESTION)
let snap = await waitIdle(null)
await shot('01-first-turn')

const steps = []
const state = { complaintDone: false, knowledgeDone: false, topicSwitchDone: false, memoryProbeAsked: false }
let memoryProbe = null
let knowledgeCard = null
let lastReply = ''
let sameReplyCount = 0

for (let turn = 1; turn <= MAX_TURNS; turn += 1) {
  const aiText = snap.lastAi?.text || ''
  if (aiText && aiText === lastReply) sameReplyCount += 1
  else { sameReplyCount = 0; lastReply = aiText }
  if (sameReplyCount >= 3) {
    steps.push({ turn, kind: 'stuck', aiTail: aiText.slice(-1200) })
    console.log('[stuck] repeated assistant reply 4 times, stop test')
    break
  }
  const cardInfo = snap.lastAi?.knowledge?.at(-1) || null
  steps.push({
    turn,
    aiTail: aiText.slice(-1400),
    liveForms: snap.liveForms,
    liveChoices: snap.liveChoices.length,
    knowledgeCount: snap.knowledgeCount,
    knowledgeFigureCount: snap.knowledgeFigureCount,
    knowledgeChainCount: snap.knowledgeChainCount,
    figureCount: snap.figureCount,
    complete: snap.completeCount,
    thinkingToggle: snap.thinkingToggle,
    cardInfo,
  })
  console.log(
    `[turn ${turn}] forms=${JSON.stringify(snap.liveForms)} choices=${snap.liveChoices.length} knowledge=${snap.knowledgeCount} knowledgeFig=${snap.knowledgeFigureCount} chain=${snap.knowledgeChainCount} figures=${snap.figureCount} complete=${snap.completeCount} thinking=${snap.thinkingToggle} ai=${aiText.slice(-180).replace(/\n/g, ' ')}`,
  )
  await shot(`turn-${String(turn).padStart(2, '0')}`)
  if (snap.completeCount > 0) break

  // 1) 中途知识卡：只请求一次，检查卡内知识链 + 动态图 + 来源标注。
  if (!state.knowledgeDone && turn >= 2 && !/知识卡|知识回溯/.test(aiText)) {
    state.knowledgeDone = true
    await send('老师等一下，我忘了 sin x=0 为什么是 kπ，先给我一张知识卡，我看完再回来。')
    snap = await waitIdle(snap)
    knowledgeCard = snap.lastAi?.knowledge?.at(-1) || null
    const card = page.locator('.soc-knowledge').last()
    if (await card.count()) await card.scrollIntoViewIfNeeded().catch(() => {})
    await page.waitForTimeout(500)
    await shot('knowledge-card')
    steps.push({
      turn: turn + 0.2,
      kind: 'knowledge',
      knowledge: snap.knowledgeCount,
      knowledgeFigureCount: snap.knowledgeFigureCount,
      knowledgeChainCount: snap.knowledgeChainCount,
      cardInfo: knowledgeCard,
    })
    if (snap.knowledgeCount > 0) {
      const card = page.locator('.soc-knowledge').last()
      await card.screenshot({ path: path.join(OUT, `${stamp()}-knowledge-card-crop.png`) }).catch(() => {})
      const dismiss = card.locator('[data-soc-knowledge-action="dismiss"]')
      if (await dismiss.count()) {
        await dismiss.click().catch(() => {})
        snap = await waitIdle(snap)
      }
    }
    if (snap.completeCount > 0) break
    continue
  }

  // 2) 上下文记忆探针：检查模型是否记得学生前面说过的路线（只问一次）。
  if (!state.memoryProbeAsked && turn >= 4) {
    state.memoryProbeAsked = true
    await send('老师，你还记得我最开始说想先展开 sin2x 吗？我怕你忘了。')
    snap = await waitIdle(snap)
    memoryProbe = {
      turn,
      aiTail: (snap.lastAi?.text || '').slice(-1400),
      mentionsSin2x: /sin\s*2x|展开|记得/.test(snap.lastAi?.text || ''),
    }
    await shot('memory-probe')
    steps.push({ turn: turn + 0.25, kind: 'memory-probe', ...memoryProbe })
    if (snap.completeCount > 0) break
    continue
  }

  // 3) 换话题再自然拉回（只做一次）。
  if (!state.topicSwitchDone && turn >= 5) {
    state.topicSwitchDone = true
    await send('对了老师，昨天作业里有一道二次函数的题我也没弄懂，先不说那个了——我们回到刚才的三角函数题。')
    snap = await waitIdle(snap)
    await shot('topic-switch-and-return')
    steps.push({ turn: turn + 0.3, kind: 'topic-switch', aiTail: (snap.lastAi?.text || '').slice(-1200) })
    if (snap.completeCount > 0) break
    continue
  }

  // 4) 结构化卡片优先真实提交；否则主输入人物化回答。
  const answer = personaReply(aiText, state)
  if (snap.liveForms.length && (await submitLiveForm(compactAnswer(aiText, snap.formLead)))) {
    snap = await waitIdle(snap)
    continue
  }
  if (snap.liveChoices.length) {
    const choices = page.locator('.soc-choices:not(.used) .soc-choice')
    const texts = (await choices.allTextContents()).map((s) => s.replace(/\s+/g, ' ').trim())
    let pick = 0
    // 周期题优先选精确“π”，不要误点“2π/4π”；其他情况选含“先展开/分母”的路线。
    const exactPi = texts.findIndex((s) => /(^|[^0-9])π\s*$/.test(s))
    const route = texts.findIndex((s) => /先展开|分母|先看|化简/.test(s))
    if (exactPi >= 0) pick = exactPi
    else if (route >= 0) pick = route
    await choices.nth(pick).click().catch(() => {})
    snap = await waitIdle(snap)
    continue
  }
  await send(answer)
  snap = await waitIdle(snap)
}

const final = await observe()
if (final.completeCount > 0) {
  const completeCard = page.locator('.soc-complete').last()
  await completeCard.scrollIntoViewIfNeeded().catch(() => {})
  await completeCard.screenshot({ path: path.join(OUT, `${stamp()}-complete-card-crop.png`) }).catch(() => {})
  await shot('final-complete')
}
await page.evaluate(() => document.querySelector('.dialog-messages')?.scrollTo(0, 0))
await page.waitForTimeout(500)
await shot('final-top')
await page.evaluate(() => document.querySelector('.dialog-messages')?.scrollTo(0, 999999))
await page.waitForTimeout(500)
await shot('final-bottom')

const results = {
  question: QUESTION,
  phone,
  durationMs: Date.now() - t0,
  initialThinkingToggle: initialToggle,
  steps,
  final,
  memoryProbe,
  knowledgeCard,
  consoleErrors,
  formsSeen: [...new Set(steps.flatMap((x) => x.liveForms || []))],
  knowledgeCards: final.knowledgeCount,
  knowledgeFigures: final.knowledgeFigureCount,
  figures: final.figureCount,
  completed: final.completeCount > 0,
}
fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(results, null, 2))
console.log(JSON.stringify({
  turns: steps.length,
  completed: results.completed,
  formsSeen: results.formsSeen,
  knowledgeCards: results.knowledgeCards,
  knowledgeFigures: results.knowledgeFigures,
  memoryProbe,
  consoleErrors: consoleErrors.length,
  durationMs: results.durationMs,
}, null, 2))
await browser.close()
