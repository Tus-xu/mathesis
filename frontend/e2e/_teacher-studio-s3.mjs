// S3 对话内派生卡 + composer 列内 sticky 浏览器证据。
// 用法：node frontend/e2e/_teacher-studio-s3.mjs
// 覆盖：1440×900 Studio / chat 全宽；800×900；800×900 @200%（400×450 CSS，DPR2）；
// 检查 composer 不进入平台侧栏矩形、侧栏 elementFromPoint 命中自身、computed position=sticky。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const OUT = path.join(ROOT, 'docs/superpowers/evidence/teacher-studio')
const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const PHONE = process.env.PHONE || '13800001006'
let SESSION_ID = process.env.SESSION_ID || 'aec25d82-ac82-42cc-9354-69fc762b86ee'
fs.mkdirSync(OUT, { recursive: true })

const evidence = {
  started_at: new Date().toISOString(),
  base: BASE,
  session_id: SESSION_ID,
  steps: [],
  checks: {},
  errors: [],
  network_errors: [],
}
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
})
const page = await context.newPage()
page.on('console', (m) => {
  if (m.type() === 'error') evidence.errors.push(m.text().slice(0, 400))
})
page.on('response', (r) => {
  const url = r.url()
  if (
    r.status() >= 400 &&
    (url.includes('/api/teacher-v3/prep/') || url.includes('/api/auth/'))
  ) {
    evidence.network_errors.push({ url: url.replace(BASE, ''), status: r.status() })
  }
})

async function shot(p, name, opts = {}) {
  const file = path.join(OUT, `${name}.png`)
  await p.screenshot({ path: file, fullPage: false, ...opts })
  evidence.steps.push({ step: name, file, at: new Date().toISOString() })
}

async function login(p) {
  await p.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await p.waitForTimeout(600)
  await p.selectOption('#preferred-role', 'teacher')
  await p.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 4 && !demo; attempt++) {
    const btn = p.getByRole('button', { name: /获取验证码|秒后重试/ })
    await btn.click({ timeout: 10000 }).catch(() => {})
    try {
      await p.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await p.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch {
      await p.waitForTimeout(20000)
    }
  }
  if (!demo) throw new Error('未拿到演示验证码（可能被频控）')
  await p.fill('#auth-otp', demo)
  await p.getByRole('button', { name: /安全登录/ }).first().click()
  await p.waitForURL(/teacher-v3/, { timeout: 30000 })
}

/** composer / 平台侧栏几何与命中检查。 */
async function geometry(p, label) {
  const data = await p.evaluate(() => {
    const nav = document.querySelector('.tv3-nav')
    const composer = document.querySelector('.pc-composer')
    const pill = document.querySelector('.pc-composer__pill')
    const conv = document.querySelector('.pc-studio__conversation, .pc-chat3__main')
    const rect = (el) => {
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom }
    }
    const navRect = rect(nav)
    const hit =
      navRect && navRect.width > 0
        ? document.elementFromPoint(
            navRect.x + Math.min(60, navRect.width / 2),
            Math.min(window.innerHeight - 10, navRect.y + 120),
          )
        : null
    return {
      nav: navRect,
      composer: rect(composer),
      pill: rect(pill),
      conv: rect(conv),
      composerPosition: composer ? getComputedStyle(composer).position : null,
      composerBottom: composer ? getComputedStyle(composer).bottom : null,
      navHitInsideNav: !!(nav && hit && nav.contains(hit)),
      navDisplay: nav ? getComputedStyle(nav).display : null,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      chipText: (document.querySelector('[data-testid="current-reference-chip"]')?.textContent || '')
        .replace(/\s+/g, ' ')
        .trim(),
      previewTitle:
        (document.querySelector('[data-testid="slide-preview-card"] .pc-slidepreview__title')
          ?.textContent || '').trim(),
      progressText:
        (document.querySelector('[data-testid="generation-progress"]')?.textContent || '')
          .replace(/\s+/g, ' ')
          .trim(),
    }
  })
  evidence.checks[label] = data
  const failures = []
  if (!data.composer) failures.push('composer 不存在')
  if (data.composer && data.nav && data.nav.width > 0) {
    if (data.composer.x < data.nav.right - 1) failures.push('composer 进入平台侧栏矩形')
    if (!data.navHitInsideNav) failures.push('平台侧栏 elementFromPoint 未命中自身')
  }
  if (data.composer && data.composerPosition === 'fixed') failures.push('composer 仍为 fixed')
  if (data.composer && data.composerPosition !== 'sticky') {
    failures.push(`composer position=${data.composerPosition}（期望 sticky）`)
  }
  if (data.composer && data.composer.right > data.innerWidth + 1) {
    failures.push('composer 超出视口右缘')
  }
  data.failures = failures
  return data
}

/** 在最近备课中寻找真实已有 deck 的会话（仅用于截取页预览卡真实状态）。 */
async function findSessionWithDeck(p) {
  try {
    const token = await p.evaluate(async () => {
      const part = document.cookie
        .split(';')
        .map((s) => s.trim())
        .find((s) => s.startsWith('ma_csrf_teacher='))
      const csrf = part ? decodeURIComponent(part.slice('ma_csrf_teacher='.length)) : ''
      const r = await fetch('/api/auth/token/refresh', {
        method: 'POST',
        credentials: 'include',
        headers: { 'X-CSRF-Token': csrf, 'X-Auth-Scope': 'teacher' },
      })
      const j = await r.json().catch(() => null)
      return j?.data?.access_token || ''
    })
    if (!token) return null
    const list = await p.evaluate(async (t) => {
      const r = await fetch('/api/teacher-v3/prep/sessions', {
        headers: { Authorization: `Bearer ${t}` },
      })
      return r.json()
    }, token)
    const items = list?.data?.items || list?.items || []
    for (const it of items.slice(0, 10)) {
      const ws = await p.evaluate(async ({ t, id }) => {
        const r = await fetch(`/api/teacher-v3/prep/conversations/${id}`, {
          headers: { Authorization: `Bearer ${t}` },
        })
        return r.json()
      }, { t: token, id: it.session_id })
      const deck = ws?.data?.artifact?.teaching_deck ?? ws?.artifact?.teaching_deck
      const slides = Array.isArray(deck?.slides)
        ? deck.slides
        : Array.isArray(deck?.pages)
          ? deck.pages
          : []
      if (slides.length) return { id: it.session_id, title: it.title, slides: slides.length }
    }
  } catch (e) {
    evidence.checks.deck_lookup_error = String(e)
  }
  return null
}

async function openStudio(p, tab = 'ppt') {
  await p.goto(`${BASE}/teacher-v3/prep/w/${SESSION_ID}/${tab}`, {
    waitUntil: 'domcontentloaded',
  })
  await p.waitForSelector('[data-testid="studio-layout"]', { timeout: 30000 })
  await p.waitForSelector('.pc-composer', { timeout: 20000 })
  await p.waitForTimeout(1600)
}

try {
  await login(page)
  // 登录验证码频控属测试夹具重试，不计产品错误。
  const smsRetries = evidence.network_errors.filter(
    (e) => e.url.includes('/api/auth/challenges/sms') && e.status === 429,
  ).length
  if (smsRetries) {
    evidence.checks.login_sms_429_retries = smsRetries
    evidence.network_errors = evidence.network_errors.filter(
      (e) => !(e.url.includes('/api/auth/challenges/sms') && e.status === 429),
    )
    evidence.errors = evidence.errors.filter((text) => !text.includes('429'))
  }
  evidence.checks.login = { url: page.url() }

  const deckSession = await findSessionWithDeck(page)
  evidence.checks.deck_session = deckSession
  if (deckSession?.id) {
    SESSION_ID = deckSession.id
    evidence.session_id = SESSION_ID
  }

  // ── 1440×900 Studio（PPT 页签）────────────────────────────────────
  await openStudio(page, 'ppt')
  const g1440 = await geometry(page, 'studio_1440')
  if (g1440.failures?.length) throw new Error(`1440: ${g1440.failures.join('；')}`)
  await shot(page, 'S3-1440-studio-composer')

  // 页预览卡（仅当真实 deck 存在）：翻页并截图；没有 deck 则诚实记录 absent。
  const preview = page.locator('[data-testid="slide-preview-card"]')
  const hasPreview = await preview.count()
  evidence.checks.preview_card_present_1440 = hasPreview > 0
  if (hasPreview) {
    const before = (await preview.locator('.pc-slidepreview__title').innerText()).trim()
    const next = page.locator('[data-testid="slide-preview-next"]')
    const canNext = await next.isEnabled().catch(() => false)
    if (canNext) {
      await next.click()
      await page.waitForTimeout(400)
      const after = (await preview.locator('.pc-slidepreview__title').innerText()).trim()
      const chip = (await page.locator('[data-testid="current-reference-chip"]').innerText())
        .replace(/\s+/g, ' ')
        .trim()
      evidence.checks.preview_page_flip = { before, after, chip }
      if (before === after) throw new Error('1440: 页预览翻页未改变标题')
      if (!chip.includes('当前引用')) throw new Error('1440: 翻页后 composer chip 未同步当前引用')
    } else {
      evidence.checks.preview_page_flip = { before, after: before, note: '仅 1 页，无可翻页' }
    }
    await shot(page, 'S3-1440-slide-preview-selected')
  }

  // ── 1440×900 chat 全宽（composer 在中栏内，不压教材依据）───────────
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION_ID}/chat`, {
    waitUntil: 'domcontentloaded',
  })
  await page.waitForSelector('.pc-chat3', { timeout: 30000 })
  await page.waitForSelector('.pc-composer', { timeout: 20000 })
  await page.waitForTimeout(1000)
  const gChat = await geometry(page, 'chat_1440')
  if (gChat.failures?.length) throw new Error(`chat1440: ${gChat.failures.join('；')}`)
  if (gChat.composer && gChat.conv) {
    if (
      gChat.composer.x < gChat.conv.x - 1 ||
      gChat.composer.right > gChat.conv.right + 1
    ) {
      throw new Error('chat1440: composer 越出中栏（可能压住教材依据面板）')
    }
  }
  await shot(page, 'S3-1440-chat-composer')

  // ── 800×900 Studio ────────────────────────────────────────────────
  await openStudio(page, 'ppt')
  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(900)
  const g800 = await geometry(page, 'studio_800')
  if (g800.failures?.length) throw new Error(`800: ${g800.failures.join('；')}`)
  await shot(page, 'S3-800-studio-composer')

  // ── 800×900 @200%（CSS viewport 400×450，DPR2 → 800×900 物理像素）──
  const cookies = await context.cookies()
  const context2 = await browser.newContext({
    viewport: { width: 400, height: 450 },
    deviceScaleFactor: 2,
  })
  await context2.addCookies(cookies)
  const page2 = await context2.newPage()
  page2.on('console', (m) => {
    if (m.type() === 'error') evidence.errors.push(`[zoom200] ${m.text().slice(0, 400)}`)
  })
  await page2.goto(`${BASE}/teacher-v3/prep/w/${SESSION_ID}/ppt`, {
    waitUntil: 'domcontentloaded',
  })
  await page2.waitForSelector('[data-testid="studio-layout"]', { timeout: 30000 })
  await page2.waitForSelector('.pc-composer', { timeout: 20000 })
  await page2.waitForTimeout(1400)
  const gZoom = await geometry(page2, 'studio_800_zoom200')
  if (gZoom.failures?.length) throw new Error(`zoom200: ${gZoom.failures.join('；')}`)
  await shot(page2, 'S3-800-zoom200-composer')
  await context2.close()
} catch (e) {
  evidence.fatal = String(e)
  await shot(page, 'S3-99-failure').catch(() => {})
} finally {
  fs.writeFileSync(path.join(OUT, 'S3-checks.json'), JSON.stringify(evidence, null, 2))
  await context.close()
  await browser.close()
}

const summary = {
  fatal: evidence.fatal,
  checks: evidence.checks,
  errors: evidence.errors.slice(0, 10),
  network_errors: evidence.network_errors.slice(0, 10),
  shots: evidence.steps.map((s) => s.file),
}
console.log(JSON.stringify(summary, null, 2))
process.exitCode = evidence.fatal ? 1 : 0
