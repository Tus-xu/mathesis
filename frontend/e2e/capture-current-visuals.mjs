import { chromium } from '@playwright/test'
import path from 'node:path'

const BASE = 'http://127.0.0.1:5178'
const PHONE = '13800001007'
const SID = '111969d8-5f75-469e-b424-b106f8022a3e'
const OUT = 'D:/mathesis-teacher-ui/docs/superpowers/evidence/teacher-prep-student-aligned'
const shot = (name) => path.join(OUT, `current-${name}.png`)

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
const report = {}

async function login() {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let i = 0; i < 3 && !demo; i++) {
    await page.getByRole('button', { name: /获取验证码|秒后重试/ }).click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 12000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch { await page.waitForTimeout(12000) }
  }
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })
}

try {
  await login()
  await page.goto(`${BASE}/teacher-v3/prep`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(2500)
  await page.screenshot({ path: shot('home-1440') })
  report.homeFab = await page.locator('.tv3-fab, [class*="ai-fab"], [class*="AiFab"]').count()
  report.homeDock = await page.locator('[data-testid^="tv3-dock-"]').count()
  report.homeTopTag = await page.getByText('AI 助教已就绪').count()

  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(1200)
  await page.screenshot({ path: shot('home-800') })
  const homeComposer = await page.locator('.pc-home__composer-wrap').boundingBox()
  const homeDock = await page.locator('[data-testid^="tv3-dock-"]').last().boundingBox().catch(() => null)
  report.home800 = { composer: homeComposer, dock: homeDock }

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${BASE}/teacher-v3/prep/w/${SID}/classroom`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(7000)
  await page.screenshot({ path: shot('studio-1440') })
  report.studioFab = await page.locator('.tv3-fab, [class*="ai-fab"], [class*="AiFab"]').count()
  report.studioDock = await page.locator('[data-testid^="tv3-dock-"]').count()
  report.studioTopTag = await page.getByText('AI 助教已就绪').count()

  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(1400)
  await page.screenshot({ path: shot('studio-800') })
  const send = await page.locator('.pc-composer__send').last().boundingBox()
  const dock = await page.locator('[data-testid^="tv3-dock-"]').last().boundingBox().catch(() => null)
  const dockBook = await page.locator('[data-testid="tv3-dock-resource"]').boundingBox().catch(() => null)
  report.studio800 = { send, dock, dockBook }

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.waitForTimeout(500)
  await page.locator('[data-testid="tv3-dock-resource"]').click()
  await page.waitForSelector('[data-testid="textbook-library-panel"]', { timeout: 10000 })
  await page.waitForTimeout(2500)
  await page.screenshot({ path: shot('library-textbook-1440') })
  const panel = page.locator('[data-testid="textbook-library-panel"]')
  report.libraryBookTitle = await panel.locator('.pc-lib__book-title, [class*="book-title"]').first().innerText().catch(() => '')
  report.libraryDefaultBook = await panel.locator('.pc-lib__book.is-active, .pc-lib__book.is-selected, [class*="book"][class*="active"]').innerText().catch(() => '')
  await panel.getByRole('tab', { name: '知识库' }).click()
  await page.waitForTimeout(500)
  const kbInput = panel.locator('input').first()
  await kbInput.fill('正弦函数 图象')
  await page.waitForTimeout(3500)
  await page.screenshot({ path: shot('library-kb-1440') })
  report.kbCards = await panel.locator('[class*="chunk"], [class*="kb-"]').count()
  await panel.getByRole('tab', { name: '知识图谱' }).click()
  await page.waitForTimeout(2500)
  const kgInput = panel.locator('input').first()
  await kgInput.fill('正弦')
  await page.waitForTimeout(1000)
  await page.screenshot({ path: shot('library-kg-1440') })
  report.kgNodes = await panel.locator('.pc-lib__kg-node').count()
  await page.keyboard.press('Escape')
  await page.waitForTimeout(600)

  await page.goto(`${BASE}/teacher-v3/prep/w/${SID}/pptedit`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(7000)
  await page.screenshot({ path: shot('editor-1440') })
  report.editorDraw = await page.locator('[data-testid="deck-draw-button"]').count()
  report.editorSendAi = await page.locator('[data-testid="deck-send-ai-button"]').count()
  await page.locator('[data-testid="deck-draw-button"]').click()
  await page.waitForTimeout(1200)
  await page.screenshot({ path: shot('drawing-board-1440') })
  report.drawBoard = await page.locator('[data-testid="mxd-free-board"]').count()
} catch (e) {
  report.error = String(e)
} finally {
  await context.close()
  await browser.close()
  console.log(JSON.stringify(report, null, 2))
}
