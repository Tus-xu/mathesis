// v4 黑箱烟测：真实登录 → 发纯文字题 → 完成读题两幕 → 观察 v4 首卡/等待/选项。
//
// 2026-11-27 three-part lane 测试脚本修复（只改脚本，不改产品）：
//   1) 读题卡按真实产品动作推进：triage 的 truth 不下发前端，黑盒无法保证分拣正确，
//      错误分拣会触发 retry_act1 反复重来；这里使用产品自带的「我读完了，直接开始」
//      跳过动作（允许跳过是读题卡的真实出口）。restate_check 先尝试「全部正确」提交，
//      失败再跳过；annotate 跳过。所有点击短超时，避免默认 60s 超时把流程拖死。
//   2) AUTO_CORRECT 只点未使用选项卡的首选项；桥接票只消费一次；等待卡 ready 后点继续；
//      记录 bridge 文本与下段首卡，证明下段不重复读题。
//   3) 输出 readingForms / readingActions / segment2FirstCard / bridgeSeen / completeText。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/smoke'
const phone = process.env.PHONE || '13800001001'
// 读题卡出现后可选停留（模拟学生真实读题时间，让后台求解先完成）；默认 0 不改变时序。
const READ_HOLD_MS = Math.max(0, Number(process.env.READ_HOLD_MS || 0))
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({ viewport: { width: 1500, height: 980 }, locale: 'zh-CN' })
const page = await ctx.newPage()
page.setDefaultTimeout(60000)
const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 200)) })

async function observe() {
  return page.evaluate(() => {
    const pick = (sel) => [...document.querySelectorAll(sel)]
    const statuses = pick('.sb-item').map((e) => e.textContent.trim()).slice(-8)
    const waits = pick('.soc-wait').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const waitReady = pick('.soc-wait').map((e) => e.getAttribute('data-wait-ready'))
    const choices = pick('.soc-choices').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const liveChoices = pick('.soc-choices:not(.used)').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const interactions = pick('.soc-ix:not(.used)').map((e) => e.getAttribute('data-soc-ix-form'))
    const thinking = pick('.soc-thinking').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const bridge = pick('.soc-bridge').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const qa = pick('[data-soc-qa]').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const resume = pick('[data-soc-resume]').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const backtrack = pick('.soc-backtrack').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const complete = pick('.soc-complete').map((e) => e.textContent.replace(/\s+/g, ' ').trim())
    const body = document.querySelector('.dialog-messages')?.textContent?.replace(/\s+/g, ' ').trim() || ''
    return {
      statuses, waits, waitReady, choices, liveChoices, interactions, thinking,
      bridge, qa, resume, backtrack, complete, bodyTail: body.slice(-1600),
    }
  })
}

// ---------- 读题交互（reading act1/act2）只用真实产品动作推进 ----------
const readingForms = []
const readingActions = []
const handledIxIds = new Set()
let readingCardSeen = 0
let clickedSkip = 0
let clickedRestate = 0

async function handleLiveInteractionCard() {
  const live = page.locator('.soc-ix:not(.used)')
  const count = await live.count()
  if (!count) return false
  // 已用态 class 可能晚于后端响应才落到 DOM；按 interaction_id 去重，
  // 防止同一张读题卡被连续 skip 多次（会多发真实消息，污染会话节奏）。
  let card = null
  let ixId = ''
  for (let i = count - 1; i >= 0; i -= 1) {
    const candidate = live.nth(i)
    const candidateId = (await candidate.getAttribute('data-soc-ix-id')) || ''
    if (candidateId && handledIxIds.has(candidateId)) continue
    card = candidate
    ixId = candidateId
    break
  }
  if (!card) return false
  if (ixId) handledIxIds.add(ixId)
  const form = (await card.getAttribute('data-soc-ix-form')) || ''
  readingCardSeen += 1
  readingForms.push(form)
  let action = 'none'
  if (readingCardSeen === 1) {
    await page.screenshot({ path: path.join(OUT, 'reading-card.png'), fullPage: false }).catch(() => {})
    if (READ_HOLD_MS > 0) await page.waitForTimeout(READ_HOLD_MS)
  }
  // 复述-批改反转：点「全部正确」再提交（挑错错误也不惩罚、仍然推进；真错会由后端自我修正）。
  if (form === 'restate_check') {
    const all = card.locator('.ix-rs-all')
    if (await all.count()) await all.click({ timeout: 5000 }).catch(() => {})
    const submit = card.locator('.ix-submit:not([disabled])')
    if (await submit.count()) {
      await submit.click({ timeout: 5000 }).catch(() => {})
      action = 'restate_all_correct'
      clickedRestate += 1
    }
  }
  // 其余读题卡（annotate / triage / 未知）走产品自带跳过出口。triage 分拣真值不下发前端，
  // 黑盒强行分拣会被判 miss 并 retry_act1 死循环，因此用「我读完了，直接开始」。
  if (action === 'none') {
    const skip = card.locator('.si-skip')
    if (await skip.count()) {
      await skip.click({ timeout: 5000 }).catch(() => {})
      action = 'skip'
      clickedSkip += 1
    }
  }
  // 兜底：没有 skip 时才尝试安全位置分拣（避开左上角已预放的示范卡）。
  if (action === 'none' && form === 'triage') {
    const cards = card.locator('.ix-tr-card')
    const bins = card.locator('.ix-tr-bin')
    for (let k = 0; k < 20 && (await cards.count()); k += 1) {
      await cards.first().click({ timeout: 3000 }).catch(() => {})
      await bins.first().click({ position: { x: 8, y: 8 }, timeout: 3000 }).catch(() => {})
    }
    const submit = card.locator('.ix-submit:not([disabled])')
    if (await submit.count()) {
      await submit.click({ timeout: 3000 }).catch(() => {})
      action = 'triage_submit'
    }
  }
  readingActions.push({ form, action })
  if (ixId && action !== 'none') {
    await page.waitForFunction(
      (id) => {
        const el = document.querySelector(`.soc-ix[data-soc-ix-id="${id}"]`)
        return !el || el.classList.contains('used')
      },
      ixId,
      { timeout: 12000 },
    ).catch(() => {})
  }
  await page.waitForTimeout(1200)
  return true
}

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

// 新手机号首次登录会落在 /onboarding/student（路由守卫会把 /dialog 重定向回来），
// 黑箱测试需要先补齐学习档案，否则永远等不到 .ci-ta。
if (String(page.url()).includes('/onboarding')) {
  await page.locator('#nickname').fill(process.env.NICKNAME || 'hard验收')
  await page.locator('#stage').selectOption('高中')
  await page.locator('#grade').fill('高二')
  await page.getByRole('button', { name: /进入学习空间/ }).click()
  await page.waitForURL((u) => !String(u).includes('/onboarding'), { timeout: 30000 })
}

await page.goto(`${base}/dialog`, { waitUntil: 'networkidle' })
await page.waitForTimeout(800)
const q = process.env.QUESTION
  || '已知函数 f(x)=x^2-2x。 (1) 求 f(x) 的最小值； (2) 求 f(x) 的单调区间。'
const t0 = Date.now()
await page.locator('.ci-ta').waitFor({ timeout: 60000 })
await page.locator('.ci-ta').fill(q)
await page.locator('.ci-send:not([disabled])').waitFor({ timeout: 30000 })
await page.locator('.ci-send').click()

let observed = null
for (let i = 0; i < 300; i += 1) {
  await page.waitForTimeout(1000)
  observed = await observe()
  if (observed.choices.length || observed.waits.length || observed.bridge.length) break
  if (await handleLiveInteractionCard()) continue
}
await page.screenshot({ path: path.join(OUT, 'guiding-state.png'), fullPage: false })

if (observed.waits.length) {
  const waitCard = page.locator('.soc-wait').last()
  for (let i = 0; i < 180; i += 1) {
    await page.waitForTimeout(1000)
    const ready = await waitCard.getAttribute('data-wait-ready').catch(() => null)
    if (ready === '1') break
    observed = await observe()
    if (observed.complete.length) break
  }
  await page.screenshot({ path: path.join(OUT, 'wait-ready.png'), fullPage: false })
  if (!observed.complete.length) {
    const primary = waitCard.locator('.sw-btn.primary')
    if (await primary.count()) await primary.click().catch(() => {})
    for (let i = 0; i < 90; i += 1) {
      await page.waitForTimeout(1000)
      observed = await observe()
      if (observed.choices.length || observed.bridge.length || observed.complete.length) break
      if (await handleLiveInteractionCard()) continue
    }
    await page.screenshot({ path: path.join(OUT, 'after-wait.png'), fullPage: false })
  }
}

// 等一次点击后的真实推进：新未使用选项卡 / 新桥接 / 等待卡 / 完成 / 恢复卡。
async function waitForProgress(prevBridgeCount, maxMs = 120000) {
  const start = Date.now()
  let snap = observed
  while (Date.now() - start < maxMs) {
    await page.waitForTimeout(1000)
    snap = await observe()
    if (snap.complete.length || snap.liveChoices.length) return snap
    if (snap.bridge.length > prevBridgeCount) return snap
    if (snap.resume.length) return snap
    if (snap.waits.length > waitHandled) return snap
  }
  return snap
}

let bridgeClicked = 0
let bridgeText = ''
let segment2FirstCard = null
const autoShots = []
// 历史等待卡会一直留在 transcript 里：按条数只消费“新出现”的等待卡，
// 否则 AUTO 循环会反复点旧卡的「继续引导」，把预算烧光且永远不答选项卡。
let waitHandled = await page.locator('.soc-wait').count()
if (process.env.AUTO_CORRECT === '1') {
  const deadline = Date.now() + Math.max(60000, Number(process.env.AUTO_TIMEOUT_MS || 900000))
  while (Date.now() < deadline) {
    observed = await observe()
    if (observed.complete.length) {
      await page.screenshot({ path: path.join(OUT, 'complete.png'), fullPage: false })
      break
    }
    // 只有新出现的等待卡才视为当前动作；旧等待卡是历史消息。
    const waitCount = await page.locator('.soc-wait').count()
    if (waitCount > waitHandled) {
      const waitCard = page.locator('.soc-wait').last()
      const ready = await waitCard.getAttribute('data-wait-ready').catch(() => null)
      if (ready === '1') {
        const primary = waitCard.locator('.sw-btn.primary')
        if (await primary.count()) {
          await primary.click({ timeout: 5000 }).catch(() => {})
          waitHandled = waitCount
          await page.waitForTimeout(1200)
          continue
        }
      }
      await page.waitForTimeout(1500)
      continue
    }
    // 桥接票只消费一次；消费后记录下段首卡（必须是引导卡，不是重新读题）。
    if (observed.bridge.length > bridgeClicked) {
      bridgeText = observed.bridge[observed.bridge.length - 1] || ''
      await page.screenshot({ path: path.join(OUT, 'bridge.png'), fullPage: false })
      const bridgeBtn = page.locator('.soc-bridge').last().locator('.sbr-btn:not([disabled])')
      if (await bridgeBtn.count()) await bridgeBtn.click({ timeout: 10000 }).catch(() => {})
      bridgeClicked = observed.bridge.length
      await page.waitForTimeout(1500)
      const before = await observe()
      observed = await waitForProgress(observed.bridge.length, 90000)
      segment2FirstCard = {
        live_choices: observed.liveChoices.length,
        live_reading_interactions: await page.locator('.soc-ix:not(.used)[data-soc-ix-form]').count(),
        wait_cards: observed.waits.length,
        complete: observed.complete.length,
        choice_text: (observed.liveChoices[0] || '').slice(0, 400),
        bridge_body_tail: before.bodyTail.slice(-400),
      }
      await page.screenshot({ path: path.join(OUT, 'segment2-first-card.png'), fullPage: false })
      continue
    }
    // 只点「未使用」的选项卡；首选项是引擎本轮给出的首选方向。
    const liveChoices = page.locator('.soc-choices:not(.used)').last()
    if (await liveChoices.count()) {
      const firstOption = liveChoices.locator('.soc-choice:not([disabled])').first()
      if (await firstOption.count()) {
        const prevBridge = observed.bridge.length
        await firstOption.click({ timeout: 10000 }).catch(() => {})
        await page.waitForTimeout(600)
        autoShots.push(autoShots.length)
        await page.screenshot({ path: path.join(OUT, `auto-${autoShots.length - 1}.png`), fullPage: false })
        observed = await waitForProgress(prevBridge)
        continue
      }
    }
    // 兜底：错选触发的回溯/恢复卡（v4 首选项通常正确，此处仅防御）。
    const resume = page.locator('.soc-resume .srs-btn:not([disabled])').last()
    if (await resume.count()) {
      await resume.click({ timeout: 5000 }).catch(() => {})
      await page.waitForTimeout(1200)
      continue
    }
    await page.waitForTimeout(1500)
  }
  if (!observed?.complete?.length) {
    observed = await observe()
    if (observed.complete.length) {
      await page.screenshot({ path: path.join(OUT, 'complete.png'), fullPage: false })
    }
  }
}

console.log(JSON.stringify({
  elapsedMs: Date.now() - t0,
  clickedSkip,
  clickedRestate,
  readingForms,
  readingActions,
  bridgeClicked,
  bridgeText,
  segment2FirstCard,
  autoRounds: autoShots.length,
  observed,
  errors,
}, null, 2))
await browser.close()
