// S1 Studio 壳层浏览器证据：登录 → 最近备课 → 四页签 1440×900 → 800px 成果抽屉。
// 用法：node frontend/e2e/_teacher-studio-baseline.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const OUT = path.join(ROOT, 'docs/superpowers/evidence/teacher-studio')
const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const PHONE = process.env.PHONE || '13800001006'
fs.mkdirSync(OUT, { recursive: true })

const evidence = {
  started_at: new Date().toISOString(),
  base: BASE,
  phone: PHONE,
  steps: [],
  checks: {},
  errors: [],
  network_errors: [],
}
const network = []
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
page.on('console', (m) => {
  if (m.type() === 'error') evidence.errors.push(m.text().slice(0, 400))
})
page.on('response', (r) => {
  const url = r.url()
  if (r.status() >= 400 && (url.includes('/api/teacher-v3/prep/') || url.includes('/api/auth/'))) {
    evidence.network_errors.push({ url: url.replace(BASE, ''), status: r.status() })
  }
})

async function shot(name) {
  const file = path.join(OUT, `${name}.png`)
  await page.screenshot({ path: file, fullPage: false })
  evidence.steps.push({ step: name, file, at: new Date().toISOString() })
}

async function login() {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 4 && !demo; attempt++) {
    const btn = page.getByRole('button', { name: /获取验证码|秒后重试/ })
    await btn.click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch {
      await page.waitForTimeout(20000)
    }
  }
  if (!demo) throw new Error('未拿到演示验证码（可能被频控）')
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })
}

async function openRecentSession() {
  await page.goto(`${BASE}/teacher-v3/prep`, { waitUntil: 'domcontentloaded' })
  const row = page.locator('.pc-home__row').first()
  let title = ''
  const hasRow = await row.waitFor({ state: 'visible', timeout: 15000 }).then(() => true).catch(() => false)
  if (hasRow) {
    title = (await page.locator('.pc-home__row-title').first().innerText()).trim()
    await row.click()
  } else {
    // 账号暂无备课记录：走真实 NL 创建链路（与首页「发送给 AI 开始备课」一致）。
    const message = '椭圆及其标准方程 第一课时 45分钟'
    await page.fill('textarea[aria-label="描述你今天想准备的课"]', message)
    await page.getByRole('button', { name: '发送给 AI 开始备课' }).click()
    title = message
    await page.waitForURL(/\/teacher-v3\/prep\/w\//, { timeout: 240000 })
  }
  await page.waitForURL(/\/teacher-v3\/prep\/w\//, { timeout: 30000 })
  await page.waitForSelector('[data-testid="studio-layout"]', { timeout: 30000 })
  await page.waitForTimeout(1500)
  return { title, url: page.url(), created: !hasRow }
}

function shellTab(label) {
  return page.locator('.pc-header__tabs [role="tab"]').filter({ hasText: label }).first()
}

async function switchStudioTab(label, expectedKey) {
  await shellTab(label).click()
  await page.waitForURL(new RegExp(`/${expectedKey}(?:$|[?#])`), { timeout: 15000 })
  await page.waitForTimeout(500)
  const selected = await page
    .locator('.pc-header__tabs [role="tab"][aria-selected="true"]')
    .innerText()
  evidence.checks[`tab_${expectedKey}`] = { url: page.url(), aria_selected: selected.trim() }
}

async function studioGeometry(label) {
  const geometry = await page.evaluate(() => {
    const nav = document.querySelector('.tv3-nav')
    const studio = document.querySelector('[data-testid="studio-layout"]')
    const artifact = document.querySelector('[data-testid="studio-artifact"]')
    const rect = (el) => {
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom }
    }
    const navRect = rect(nav)
    const navHit = navRect
      ? document.elementFromPoint(navRect.x + Math.min(30, navRect.width / 2), navRect.y + 120)
      : null
    return {
      nav: navRect,
      studio: rect(studio),
      artifact: rect(artifact),
      navHitInsideNav: !!nav && !!navHit && nav.contains(navHit),
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }
  })
  evidence.checks[`geometry_${label}`] = geometry
  return geometry
}

try {
  await login()
  // 登录验证码频控：脚本在演示码未出现时的重试会触发 429，属测试夹具行为，不计入产品错误。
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
  const session = await openRecentSession()
  evidence.checks.session = session

  // 四页签：初始为 classroom（openSession 落点），再依次切到 PPT / 教案 / 教学设计 / 教材依据。
  await shot('S1-1440-classroom')
  const geom1440 = await studioGeometry('1440')
  if (!geom1440.studio) throw new Error('1440: studio-layout 不存在')
  if (geom1440.studio.x < (geom1440.nav?.right ?? 0)) throw new Error('1440: Studio 覆盖平台侧栏')
  if (!geom1440.navHitInsideNav) throw new Error('1440: 平台侧栏命中异常')
  if (geom1440.scrollWidth > geom1440.innerWidth) throw new Error('1440: 出现横向滚动')

  await switchStudioTab('PPT 课件', 'ppt')
  await shot('S1-1440-ppt')
  await switchStudioTab('教案', 'plan')
  await shot('S1-1440-plan')
  await switchStudioTab('教学设计', 'classroom')
  await shot('S1-1440-classroom-again')
  await switchStudioTab('教材依据', 'materials')
  await shot('S1-1440-materials')

  // 缺省路由（/w/:id 无 tab）：与右栏一致默认 PPT 课件。
  const sessionBase = session.url.replace(/\/[^/]+$/, '')
  const sessionPath = new URL(sessionBase).pathname
  await page.goto(`${BASE}${sessionPath}`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="studio-layout"]', { timeout: 20000 })
  await page.waitForTimeout(600)
  const defaultSelected = (
    await page.locator('.pc-header__tabs [role="tab"][aria-selected="true"]').innerText()
  ).trim()
  evidence.checks.default_tab = { url: page.url(), aria_selected: defaultSelected }
  if (defaultSelected !== 'PPT 课件') throw new Error('缺省路由未落在 PPT 课件')
  await shot('S1-1440-default-ppt')

  // 编辑路由：全宽旧编辑器 + 顶栏「返回成果」→ 回到对应成果页签。
  await page.goto(`${BASE}${sessionPath}/pptedit`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.pc-header__back', { timeout: 20000 })
  await page.waitForTimeout(800)
  await shot('S1-1440-pptedit')
  await page.locator('.pc-header__back').click()
  await page.waitForURL(/\/teacher-v3\/prep\/w\/[^/]+\/ppt$/, { timeout: 15000 })
  evidence.checks.edit_back = { url: page.url(), label: '返回成果' }
  await page.locator('.pc-header__tabs [role="tab"]').filter({ hasText: '教材依据' }).first().click()
  await page.waitForURL(/\/materials$/, { timeout: 15000 })
  await page.waitForTimeout(400)

  // 800px：右栏收为抽屉；展开后覆盖内容区但不覆盖平台侧栏。
  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(800)
  const toggle = page.locator('[data-testid="studio-drawer-toggle"]')
  await toggle.waitFor({ state: 'visible', timeout: 10000 })
  if (!(await toggle.innerText()).includes('展开成果')) throw new Error('800: 抽屉入口文案异常')
  await shot('S1-800-drawer-closed')
  const closedVisible = await page.locator('[data-testid="studio-artifact"]').isVisible()
  evidence.checks.drawer_closed_artifact_visible = closedVisible
  if (closedVisible) throw new Error('800: 抽屉关闭时成果栏仍可见')

  await toggle.click()
  await page.waitForTimeout(400)
  const artifact = page.locator('[data-testid="studio-artifact"]')
  if (!(await artifact.isVisible())) throw new Error('800: 展开后成果抽屉不可见')
  await shot('S1-800-drawer')
  const geom800 = await studioGeometry('800')
  if (!geom800.artifact) throw new Error('800: 抽屉 bounding box 缺失')
  if (geom800.artifact.x < (geom800.nav?.right ?? 0)) throw new Error('800: 抽屉覆盖平台侧栏')
  if (geom800.artifact.right > geom800.innerWidth + 1) throw new Error('800: 抽屉超出内容区')
  if (!geom800.navHitInsideNav) throw new Error('800: 抽屉打开后平台侧栏命中异常')
  // 800px 页面横向溢出属既有全局固定 composer / 顶栏动作组（Task 3 改为列内 sticky），
  // 本卡只记录诊断，不把它误判成 Studio 抽屉越界。
  evidence.checks.overflow_800 = await page.evaluate(() => {
    const vw = window.innerWidth
    const offenders = Array.from(document.querySelectorAll('body *'))
      .map((el) => ({ el, r: el.getBoundingClientRect() }))
      .filter(({ r }) => r.width > 0 && r.right > vw + 1)
      .map(({ el, r }) => ({
        tag: el.tagName,
        cls: String(el.className || '').slice(0, 80),
        right: Math.round(r.right),
      }))
      .slice(0, 8)
    return { viewport: vw, scrollWidth: document.documentElement.scrollWidth, offenders }
  })

  // Escape 收起 + 焦点恢复。
  await page.keyboard.press('Escape')
  await page.waitForTimeout(400)
  evidence.checks.drawer_closed_after_escape = !(await artifact.isVisible())
  if (!evidence.checks.drawer_closed_after_escape) throw new Error('800: Escape 未收起抽屉')
  evidence.checks.focus_after_close = await page.evaluate(() => {
    const el = document.activeElement
    return el ? { tag: el.tagName, testid: el.getAttribute('data-testid'), text: (el.textContent || '').trim().slice(0, 20) } : null
  })
  if (evidence.checks.focus_after_close?.testid !== 'studio-drawer-toggle') {
    throw new Error('800: 关闭抽屉后焦点未回到「展开成果」')
  }
  await shot('S1-800-drawer-closed-after-escape')

  // ≤760px：抽屉覆盖内容区（不覆盖平台侧栏）。
  await page.setViewportSize({ width: 720, height: 900 })
  await page.waitForTimeout(600)
  const toggle720 = page.locator('[data-testid="studio-drawer-toggle"]')
  await toggle720.waitFor({ state: 'visible', timeout: 10000 })
  await toggle720.click()
  await page.waitForTimeout(400)
  const geom720 = await studioGeometry('720')
  if (!geom720.artifact) throw new Error('720: 抽屉 bounding box 缺失')
  if (geom720.artifact.x < (geom720.nav?.right ?? 0)) throw new Error('720: 抽屉覆盖平台侧栏')
  if (geom720.artifact.right > geom720.innerWidth + 1) throw new Error('720: 抽屉超出内容区')
  if (Math.abs(geom720.artifact.width - (geom720.innerWidth - (geom720.nav?.right ?? 0))) > 1) {
    throw new Error('720: 抽屉未覆盖内容区宽度')
  }
  if (!geom720.navHitInsideNav) throw new Error('720: 平台侧栏命中异常')
  await shot('S1-720-drawer')
} catch (e) {
  evidence.fatal = String(e)
  await shot('S1-99-failure').catch(() => {})
} finally {
  fs.writeFileSync(path.join(OUT, 'S1-checks.json'), JSON.stringify(evidence, null, 2))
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
