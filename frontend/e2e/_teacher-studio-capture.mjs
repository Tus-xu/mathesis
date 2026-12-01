// Studio 真实数据截图：登录 → 指定会话四页签（1440×900）。
// 用法：SESSION=<id> PHONE=13800001007 node frontend/e2e/_teacher-studio-capture.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/teacher-studio'
const PHONE = process.env.PHONE || '13800001007'
const SESSION = process.env.SESSION || 'a589db22-553e-4baf-babf-23423ed02a00'
const WIDTH = Number(process.env.WIDTH || 1440)
const HEIGHT = Number(process.env.HEIGHT || 900)
const TAG = process.env.TAG || 'S2-real'
fs.mkdirSync(OUT, { recursive: true })

const evidence = { session: SESSION, phone: PHONE, width: WIDTH, height: HEIGHT, steps: [], errors: [], checks: {} }
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT }, deviceScaleFactor: 1 })
page.on('console', (m) => { if (m.type() === 'error') evidence.errors.push(m.text().slice(0, 300)) })
page.on('response', (r) => { if (r.status() >= 500) evidence.errors.push(`HTTP ${r.status()} ${r.url()}`) })

async function shot(name) {
  const file = path.join(OUT, `${TAG}-${name}.png`)
  await page.screenshot({ path: file, fullPage: false })
  evidence.steps.push({ step: name, file })
}

try {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 3 && !demo; attempt++) {
    await page.getByRole('button', { name: /获取验证码|秒后重试/ }).click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch { await page.waitForTimeout(20000) }
  }
  if (!demo) throw new Error('未拿到演示验证码')
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })

  for (const tab of ['ppt', 'plan', 'classroom', 'materials']) {
    await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/${tab}`, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('[data-testid="artifact-pane"]', { state: 'attached', timeout: 20000 })
    await page.waitForTimeout(2500)
    // 窄屏：先展开成果抽屉再截图，证明该页签内容真实可看（不是聊天页伪证）。
    let opened = false
    if (WIDTH <= 900) {
      const toggle = page.locator('[data-testid="studio-drawer-toggle"]')
      if (await toggle.count()) {
        await toggle.click()
        await page.waitForTimeout(600)
        opened = true
      }
    }
    await shot(WIDTH <= 900 ? `${tab}-drawer` : tab)
    if (opened) {
      await page.keyboard.press('Escape')
      await page.waitForTimeout(400)
    }
  }

  // 窄屏：成果抽屉开合（关闭后焦点/内容恢复）
  if (WIDTH <= 900) {
    await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/ppt`, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('[data-testid="artifact-pane"]', { state: 'attached', timeout: 20000 })
    await page.waitForTimeout(1200)
    const toggle = page.locator('[data-testid="studio-drawer-toggle"]')
    if (await toggle.count()) {
      await toggle.click()
      await page.waitForTimeout(500)
      await shot('drawer-open')
      await page.keyboard.press('Escape')
      await page.waitForTimeout(400)
      await shot('drawer-closed')
    }
  }

  // 侧栏与 composer 几何（当前会话页）
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/ppt`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="artifact-pane"]', { state: 'attached', timeout: 20000 })
  await page.waitForTimeout(1500)
  const geo = await page.evaluate(() => {
    const nav = document.querySelector('.tv3-nav')
    const composer = document.querySelector('.pc-composer')
    const pane = document.querySelector('[data-testid="artifact-pane"]')
    const r = (el) => el ? el.getBoundingClientRect().toJSON() : null
    const navRect = r(nav)
    let navHit = null
    if (navRect) {
      const el = document.elementFromPoint(navRect.left + navRect.width / 2, navRect.top + 120)
      navHit = !!el && !!el.closest('.tv3-nav')
    }
    return { nav: navRect, composer: r(composer), pane: r(pane), navHit, scrollW: document.documentElement.scrollWidth, clientW: document.documentElement.clientWidth }
  })
  evidence.checks.geometry = geo
  await shot('geometry')
} catch (e) {
  evidence.fatal = String(e)
  await shot('failure').catch(() => {})
} finally {
  fs.writeFileSync(path.join(OUT, `${TAG}-evidence.json`), JSON.stringify(evidence, null, 2))
  await browser.close()
}
console.log(JSON.stringify(evidence, null, 2).slice(0, 5000))
