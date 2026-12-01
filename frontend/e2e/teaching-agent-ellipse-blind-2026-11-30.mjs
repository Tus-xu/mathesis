// Teaching Agent v1 · 2014 浙江理椭圆题真实浏览器盲测
//
// 题目：椭圆 x²/a² + y²/b² = 1 (a>b>0)，动直线 l 与椭圆只有一个公共点 P，
//       P 在第一象限；(1) 斜率 k，用 a,b,k 表示 P；(2) 过 O 且垂直 l 的 l1，
//       证明 P 到 l1 距离最大值为 a-b。
//
// 真实链路：登录学生 → 新对话 → 发送题目 → 按 AI 卡片/回复逐步作答
// → 中途主动请求椭圆知识卡（验证 KB/KG/知识卡/动态图）→ 直到完成卡。
// 每回合截图 + DOM 快照 + console/console error + 可见 LaTeX 异常计数。
//
// 运行前：API 8000、前端 5176 已启动；PHONE 使用 demo 允许号码。
// 用法：cd frontend && PHONE=13800000000 node e2e/teaching-agent-ellipse-blind-2026-11-30.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/teaching-agent-v1/ellipse-blind-2026-11-30'
const phone = process.env.PHONE || '13800000000'
const MAX_TURNS = Number(process.env.MAX_TURNS || 36)
const QUESTION = [
  '【例3】（2014浙江卷·理）设椭圆 C: x^2/a^2 + y^2/b^2 = 1 (a>b>0)，',
  '动直线 l 与椭圆只有一个公共点 P，且 P 在第一象限。',
  '(1) 已知直线 l 的斜率为 k，用 a,b,k 表示点 P 的坐标；',
  '(2) 若过原点 O 的直线 l1 与 l 垂直，证明：点 P 到直线 l1 的距离最大值为 a-b。',
].join('')
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(90000)
const consoleErrors = []
const badResponses = []
page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 400)) })
page.on('pageerror', (e) => consoleErrors.push('pageerror: ' + String(e).slice(0, 400)))
page.on('response', (r) => { if (r.status() >= 400) badResponses.push(`${r.status()} ${r.url()}`) })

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
    await page.locator('#nickname').fill(process.env.NICKNAME || '椭圆盲测学生')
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
  // Vite HMR / 会话跳转会让执行上下文短暂销毁；测试夹具自愈，避免整轮盲测被一次
  // navigation 打断（这不是产品逻辑，真实用户只会看到页面重载）。
  for (let attempt = 0; attempt < 6; attempt += 1) {
    try {
      return await observeOnce()
    } catch (err) {
      if (!/Execution context was destroyed|Target closed|navigat/i.test(String(err))) throw err
      await sleep(800)
    }
  }
  throw new Error('observe failed after navigation retries')
}

async function observeOnce() {
  return page.evaluate(() => {
    const all = (sel, root = document) => [...root.querySelectorAll(sel)]
    const text = (e) => (e?.textContent || '').replace(/\s+/g, ' ').trim()
    // KaTeX 输出的 MathML annotation 会保留源码，直接 textContent 会把它误报成
    // “页面显示源码”。只检查可见层（去掉 katex-mathml/annotation）。
    const visibleText = (e) => {
      const clone = e.cloneNode(true)
      clone.querySelectorAll('.katex-mathml, annotation').forEach((n) => n.remove())
      return text(clone)
    }
    const visibleRawLatex = all('.ai-bubble .md-body, .soc-ix .si-lead, .ix-ei-prompt, .ix-cz-body, .ix-cz-opt, .ix-bj-q, .ix-bj-label')
      .map((e) => visibleText(e))
      .filter((t) => /\\frac|\\boxed|\\begin\{|\\sin|\\cos|\\sqrt/.test(t))
    const knowledge = all('.soc-knowledge').map((x) => ({
      title: text(x.querySelector('.sk-title')).slice(0, 180),
      source: x.getAttribute('data-soc-knowledge-source') || '',
      sourceLabel: text(x.querySelector('.sk-source')).slice(0, 100),
      layers: all('.sk-node', x).length,
      hasFigure: all('.sk-visual .math-figure', x).length > 0,
      curriculum: all('[data-soc-curriculum]', x).map(text).join(' / ').slice(0, 500),
      text: text(x).slice(0, 1600),
    }))
    const ai = all('.ai-bubble').map((e) => text(e))
    return {
      aiCount: ai.length,
      lastAi: ai.at(-1) || '',
      liveForms: all('.soc-ix:not(.used)').map((x) => x.getAttribute('data-soc-ix-form')).filter(Boolean),
      formLead: text(all('.soc-ix:not(.used) .si-lead').at(-1)).slice(0, 500),
      liveChoices: all('.soc-choices:not(.used)').map((x) => text(x).slice(0, 700)),
      knowledgeCount: all('.soc-knowledge').length,
      knowledge,
      knowledgeCard: knowledge.at(-1) || null,
      knowledgeFigureCount: all('.soc-knowledge .sk-visual .math-figure').length,
      knowledgeChainCount: all('.soc-knowledge .sk-chain').length,
      figureCount: all('.math-figure, .graph-block').length,
      completeCount: all('.soc-complete').length,
      completionText: text(all('.soc-complete').at(-1)).slice(0, 1800),
      katexErrorCount: all('.katex-error').length,
      rawLatex: visibleRawLatex.slice(0, 6),
      inputDisabled: !!document.querySelector('.ci-ta')?.disabled,
      streaming: !!document.querySelector('.ci-stop'),
      thinkingToggle: (() => {
        const el = document.querySelector('[data-ci-thinking-toggle]')
        return el ? el.getAttribute('aria-checked') : null
      })(),
    }
  })
}

async function waitIdle(prev) {
  let lastText = prev?.lastAi || ''
  let stable = 0
  for (let i = 0; i < 150; i += 1) {
    await sleep(1000)
    const snap = await observe()
    if (snap.lastAi && snap.lastAi === lastText && !snap.inputDisabled && !snap.streaming) stable += 1
    else stable = 0
    lastText = snap.lastAi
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

function answerFor(lead, aiText) {
  // 卡片自己的 prompt 是当前真正要回答的对象；AI 文本会同时提到前后多个量，
  // 只能在没有卡片 prompt 时回退到 AI 文本，否则容易把 x0 题答成 y0² 题。
  const t = (String(lead || '').trim() || String(aiText || '').trim())
  if (
    (/把\s*x_?0\s*用/.test(t) && /y_?0/.test(t))
    || /只含\s*k\s*与\s*y_?0|x_?0\s*用\s*k\s*和\s*y_?0/.test(t)
  ) {
    return 'x0=-k a^2 y0/b^2'
  }
  if (/分子上还剩什么|约分后分子|约掉.*剩下|分子相减|合并后分子|分子剩下/.test(t)) {
    return 'b^2'
  }
  if (/切线的?斜率|斜率表达式|写出.*斜率/.test(t)) {
    return 'k=-b^2 x0/(a^2 y0)'
  }
  // 第(2)问后半段的 d(t)/完整 d/最值专项必须放在通用“距离”之前，
  // 否则会把“写出 d(t)”答成上一轮的“距离公式 + 最大值 a-b”。
  if (/d\s*\(\s*t\s*\)|只含\s*t|化为只含|t\s*=\s*-k|代入.*d/.test(t)) {
    return 'd(t)=(a^2-b^2)t/(√(a^2t^2+b^2)√(1+t^2))'
  }
  if (/完整的\s*d|拼出完整的|分母照抄|写出完整的/.test(t)) {
    return 'd=(a^2-b^2)(-k)/(√(a^2k^2+b^2)√(1+k^2))'
  }
  if (/x_?0\s*\+\s*k\s*\*?\s*y_?0|分子.*(合并|通分|得到)/.test(t)) {
    return 'x0+k y0=-k(a^2-b^2)/√(a^2k^2+b^2)'
  }
  if (/约去.*a\^?2?\s*k|化简.*y_?0|y_?0\s*等于多少|写出.*y_?0.*结果/.test(t)) {
    return 'y0=b^2/√(a^2k^2+b^2)'
  }
  if (/a\^?2?\s*k\^?2?\s*-\s*\(b\^?2?\s*\+\s*a\^?2?\s*k\^?2?\)|抵消.*剩下|去掉括号/.test(t)) {
    return '-b^2'
  }
  if (/y_?0\s*[²^]?2?\s*\/\s*b\s*[²^]?2?|y_?0.*除以.*b|第二项.*y_?0|y_?0.*写成.*x_?0/.test(t)) {
    return 'b^2 x0^2/(a^4 k^2)'
  }
  if (/系数合并|合并成一个分数|合并后的方程/.test(t)) {
    return '(k^2 a^4/b^4 + 1/b^2)y0^2=1'
  }
  if (/通分/.test(t)) {
    return '(a^2k^2+b^2)/(a^4k^2)'
  }
  if (/x_?0\s*[²^]?2?.*等于什么|解出\s*x_?0\s*[²^]?2?|x_?0\s*[²^]?2?\s*=/.test(t)) {
    return 'x0^2=a^4k^2/(a^2k^2+b^2)'
  }
  if (/代回.*x_?0|y_?0.*表示.*x_?0|把.*y_?0.*用.*x_?0/.test(t)) {
    return 'x0=-k a^2/b^2 y0'
  }
  if (/最终.*x_?0|x_?0.*最终|x_?0.*用.*a,?b,?k/.test(t)) {
    return 'x0=-a^2k/√(a^2k^2+b^2)'
  }
  if (/第\(1\)问收尾|完整的.*P.*坐标|写出完整的 P|P 的坐标/.test(t)) {
    return 'P=(-a^2k/√(a^2k^2+b^2), b^2/√(a^2k^2+b^2))'
  }
  if (/完全平方/.test(t)) {
    return '(a t^2-b)^2'
  }
  if (/展开|t\s*[\^⁴]?4|常数项|三项/.test(t)) {
    return 'a^2 t^4-2ab t^2+b^2'
  }
  if (/等号|取到|t\s*=|k\s*=\s*-?\s*b\s*\/\s*a/.test(t)) {
    return 't=b/a，即 k=-b/a，此时 d=a-b。'
  }
  if (/证明|不等式|最大值|≤|平方/.test(t)) {
    return '由 (a^2-b^2)^2t^2≤(a-b)^2(a^2t^2+b^2)(1+t^2) 得 d(t)≤a-b，等号在 t=b/a 时成立。'
  }
  if (/切点横坐标|横坐标.*x_?0|x_?0.*表示/.test(t)) {
    return 'x0=-a^2k/√(a^2k^2+b^2)'
  }
  if (/切点纵坐标|纵坐标.*y_?0|y_?0.*表示/.test(t)) {
    return 'y0=b^2/√(a^2k^2+b^2)'
  }
  if (/x_?0.*(表达式|结果)|写出.*x_?0/.test(t)) {
    return 'x0=-a^2k/√(a^2k^2+b^2)'
  }
  if (/y_?0.*(表达式|结果)|写出.*y_?0/.test(t)) {
    return 'y0=b^2/√(a^2k^2+b^2)'
  }
  if (/提取公因式|公因式|括号里剩下|括号内/.test(t)) {
    return '-a^2+b^2'
  }
  if (/m\s*\^?\s*2|m\s*²|m²|m\s*的平方|解出\s*m/.test(t)) {
    return 'm^2=a^2k^2+b^2'
  }
  if (/y_?0.*(平方|\^2|²)|纵坐标.*平方|解出.*y_?0/.test(t)) {
    return 'y0^2=b^4/(a^2k^2+b^2)'
  }
  if (/x_?0.*(平方|\^2|²)|横坐标.*平方|解出.*x_?0/.test(t)) {
    return 'x0^2=a^4k^2/(a^2k^2+b^2)'
  }
  if (/x_?0\s*\+\s*k\s*y_?0|分子.*合并|合并.*分子/.test(t)) {
    return 'x0+k y0=-k(a^2-b^2)/√(a^2k^2+b^2)'
  }
  // 卡片/回复里可能同时出现“切线”和“l1”，先按本轮真正问的对象分流，
  // 否则会把 l1 题答成切线题。
  if (/垂直|l1|法线|斜率之积/.test(t)) {
    return 'l1 的斜率是 -1/k，方程是 x + k y = 0。'
  }
  if (/距离|最大值|a-b|点到直线/.test(t)) {
    return 'P 到 l1 的距离 d=|x0+k y0|/√(1+k^2)，代入后最大值为 a-b。'
  }
  if (/P\s*(点)?\s*坐标|用\s*a\s*,\s*b\s*,\s*k|横坐标|纵坐标/.test(t)) {
    return 'P=(-a^2 k/√(a^2 k^2+b^2), b^2/√(a^2 k^2+b^2))'
  }
  if (/x_?0.*表达式|写出.*x_?0|x_?0\s*的结果/.test(t) && !/平方|\^2/.test(t)) {
    return 'x0=-a^2k/√(a^2k^2+b^2)'
  }
  if (/y_?0.*表达式|写出.*y_?0|y_?0\s*的结果/.test(t) && !/平方|\^2/.test(t)) {
    return 'y0=b^2/√(a^2k^2+b^2)'
  }
  if (/切线|只有一个公共点|相切|判别式|斜率.*关系/.test(t)) {
    return '切线为 x x0/a^2 + y y0/b^2 = 1，斜率 k=-b^2 x0/(a^2 y0)。'
  }
  if (/距离|最大值|a-b|点到直线/.test(t)) {
    return 'P 到 l1 的距离 d=|x0+k y0|/√(1+k^2)，代入后最大值为 a-b。'
  }
  if (/焦点|长轴|短轴|a,b,c|a、b、c/.test(t)) {
    return '椭圆中 a^2=b^2+c^2，焦点到中心距离是 c，长半轴 a、短半轴 b。'
  }
  return '我先把椭圆在 P 点的切线写成 x x0/a^2 + y y0/b^2 = 1，再继续代入。'
}

async function submitLiveForm(answer) {
  const live = page.locator('.soc-ix:not(.used)').last()
  if (!(await live.count())) return false
  const form = await live.getAttribute('data-soc-ix-form')
  const expr = live.locator('.ix-ei-input')
  if ((form === 'expr_input' || form === 'free_text') && (await expr.count())) {
    await expr.fill(answer)
    await live.locator('.ix-submit:not([disabled])').click({ timeout: 5000 }).catch(() => {})
    return true
  }
  if (form === 'binary') {
    const opts = live.locator('.ix-bj-opt')
    if (await opts.count()) {
      await opts.first().click().catch(() => {})
      await live.locator('.ix-submit').click().catch(() => {})
      return true
    }
  }
  if (form === 'cloze') {
    const blanks = live.locator('.ix-cz-blank, [data-cz-blank]')
    const count = await blanks.count()
    // 两轮：某些纯数学 \htmlData 空位在第一轮点击后会被 Vue 重渲染替换，
    // 第二轮补点仍未填的空位；这是测试夹具的稳健性，不改变产品逻辑。
    for (let pass = 0; pass < 2; pass += 1) {
      for (let i = 0; i < count; i += 1) {
        const progress = await live.locator('.ix-cz-progress').textContent().catch(() => '')
        if (progress && /^\d+\/\d+/.test(progress.trim())) {
          const [got, total] = progress.trim().split('/').map((x) => Number(x))
          if (Number.isFinite(got) && Number.isFinite(total) && got >= total) break
        }
        await blanks.nth(i).evaluate((el) => el.click()).catch(() => {})
        await page.waitForTimeout(220)
        const opts = live.locator('.ix-cz-opt')
        if (!(await opts.count())) continue
        const texts = (await opts.allTextContents()).map((s) => s.trim())
        const wanted = String(answer || '')
        const hit = texts.findIndex((s) => s && (wanted.includes(s) || s.includes(wanted) ||
          (s.includes('a') && s.includes('b') && wanted.includes('a'))))
        await opts.nth(hit >= 0 ? hit : 0).evaluate((el) => el.click()).catch(() => {})
        await page.waitForTimeout(160)
      }
    }
    await live.locator('.ix-submit:not([disabled])').click().catch(() => {})
    return true
  }
  const fallback = live.locator('.si-fallback input')
  if (await fallback.count()) {
    await fallback.fill(answer)
    await live.locator('.si-fallback .si-send').click().catch(() => {})
    return true
  }
  return false
}

await login()
const t0 = Date.now()
await page.locator('.ci-ta').waitFor({ timeout: 60000 })
await shot('00-initial')
await send(QUESTION)
let snap = await waitIdle(null)
await shot('01-first-turn')

const steps = []
let lastReply = ''
let sameReplyCount = 0
let knowledgeRequested = false
let memoryProbe = null

for (let turn = 1; turn <= MAX_TURNS; turn += 1) {
  const aiText = snap.lastAi || ''
  if (aiText && aiText === lastReply) sameReplyCount += 1
  else { sameReplyCount = 0; lastReply = aiText }
  if (sameReplyCount >= 3) {
    steps.push({ turn, kind: 'stuck', aiTail: aiText.slice(-1400) })
    break
  }
  steps.push({
    turn,
    aiTail: aiText.slice(-1800),
    liveForms: snap.liveForms,
    formLead: snap.formLead,
    liveChoices: snap.liveChoices,
    knowledgeCount: snap.knowledgeCount,
    knowledgeCard: snap.knowledgeCard,
    knowledgeFigureCount: snap.knowledgeFigureCount,
    knowledgeChainCount: snap.knowledgeChainCount,
    figureCount: snap.figureCount,
    complete: snap.completeCount,
    completionText: snap.completionText,
    katexErrorCount: snap.katexErrorCount,
    rawLatex: snap.rawLatex,
    thinkingToggle: snap.thinkingToggle,
  })
  await shot(`turn-${String(turn).padStart(2, '0')}`)
  if (snap.completeCount > 0) break

  // 中途知识卡：验证椭圆主题的 KB/KG/知识卡/动态图，不影响后续回题。
  if (!knowledgeRequested && turn >= 2) {
    knowledgeRequested = true
    await send('老师，我有点忘了椭圆焦点和长轴、短轴的关系，先给我一张知识卡看看，我看完再回来做这题。')
    snap = await waitIdle(snap)
    const card = page.locator('.soc-knowledge').last()
    if (await card.count()) {
      await card.scrollIntoViewIfNeeded().catch(() => {})
      await page.waitForTimeout(400)
      await card.screenshot({ path: path.join(OUT, `${stamp()}-knowledge-card-crop.png`) }).catch(() => {})
    }
    await shot('knowledge-card')
    steps.push({
      turn: turn + 0.2,
      kind: 'knowledge',
      knowledge: snap.knowledgeCount,
      knowledgeCard: snap.knowledgeCard,
      knowledgeFigureCount: snap.knowledgeFigureCount,
      knowledgeChainCount: snap.knowledgeChainCount,
      katexErrorCount: snap.katexErrorCount,
      rawLatex: snap.rawLatex,
    })
    if (snap.completeCount > 0) break
    continue
  }

  // 上下文记忆探针。
  if (!memoryProbe && turn >= 4) {
    memoryProbe = { turn }
    await send('老师，你还记得我最开始让你用 a,b,k 表示 P 点坐标吗？')
    snap = await waitIdle(snap)
    memoryProbe = { ...memoryProbe, aiTail: (snap.lastAi || '').slice(-1400), remembered: /a.*b.*k|坐标|记得/.test(snap.lastAi || '') }
    await shot('memory-probe')
    steps.push({ turn: turn + 0.25, kind: 'memory-probe', ...memoryProbe })
    if (snap.completeCount > 0) break
    continue
  }

  const answer = answerFor(snap.formLead, aiText)
  if (snap.liveForms.length && (await submitLiveForm(answer))) {
    snap = await waitIdle(snap)
    continue
  }
  if (snap.liveChoices.length) {
    const choices = page.locator('.soc-choices:not(.used) .soc-choice')
    const texts = (await choices.allTextContents()).map((s) => s.replace(/\s+/g, ' ').trim())
    let pick = texts.findIndex((s) => /切线|坐标|距离|垂直|a-b|焦点|长轴|短轴/.test(s))
    if (pick < 0) pick = 0
    await choices.nth(pick).click().catch(() => {})
    snap = await waitIdle(snap)
    continue
  }
  await send(answer)
  snap = await waitIdle(snap)
}

const final = await observe()
if (final.completeCount > 0) {
  const card = page.locator('.soc-complete').last()
  await card.scrollIntoViewIfNeeded().catch(() => {})
  await card.screenshot({ path: path.join(OUT, `${stamp()}-complete-card-crop.png`) }).catch(() => {})
  await shot('final-complete')
}
await page.evaluate(() => document.querySelector('.dialog-messages')?.scrollTo(0, 0))
await page.waitForTimeout(400)
await shot('final-top')
await page.evaluate(() => document.querySelector('.dialog-messages')?.scrollTo(0, 999999))
await page.waitForTimeout(400)
await shot('final-bottom')

const results = {
  question: QUESTION,
  phone,
  durationMs: Date.now() - t0,
  steps,
  final,
  memoryProbe,
  knowledgeCard: steps.filter((x) => x.kind === 'knowledge').at(-1)?.knowledgeCard || null,
  consoleErrors,
  badResponses,
  formsSeen: [...new Set(steps.flatMap((x) => x.liveForms || []))],
  completed: final.completeCount > 0,
  katexErrorCount: final.katexErrorCount,
  rawLatex: final.rawLatex,
}
fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(results, null, 2))
console.log(JSON.stringify({
  turns: steps.length,
  completed: results.completed,
  formsSeen: results.formsSeen,
  knowledgeCards: final.knowledgeCount,
  knowledgeFigures: final.knowledgeFigureCount,
  katexErrorCount: final.katexErrorCount,
  rawLatex: final.rawLatex,
  consoleErrors: consoleErrors.length,
  badResponses: badResponses.length,
  durationMs: results.durationMs,
  out: OUT,
}, null, 2))
await browser.close()
