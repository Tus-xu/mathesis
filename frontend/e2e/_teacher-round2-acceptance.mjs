// Round2 验收：绘图工作台 → Studio 附件 → Agent 插入；编辑器直插；教案同步图示；
// 高考真题库检索/详情/导入。真实 5178 + 8100 + 8200 + MinIO + DeepSeek。
// 用法：node frontend/e2e/_teacher-round2-acceptance.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const OUT = path.join(ROOT, 'docs/superpowers/evidence/teacher-prep-student-aligned/round2')
const BASE = process.env.BASE || 'http://127.0.0.1:5178'
const PHONE = process.env.PHONE || '13800001007'
const SESSION = process.env.SESSION || 'd25c4077-367d-4a14-a6c1-82e47d18c622'
// 每次运行画不同的像素，确保走真实“新资产”路径，而不是同一 SHA 的幂等命中。
const RUN_VARIANT = Date.now() % 997
fs.mkdirSync(OUT, { recursive: true })

const evidence = {
  started_at: new Date().toISOString(),
  base: BASE,
  session: SESSION,
  steps: [],
  checks: {},
  console_errors: [],
  network_errors: [],
  api: [],
}
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
  acceptDownloads: true,
})
const page = await context.newPage()
page.on('dialog', (d) => d.accept().catch(() => {}))
page.on('console', (m) => {
  if (m.type() === 'error') evidence.console_errors.push(m.text().slice(0, 600))
})
page.on('response', (r) => {
  const url = r.url()
  if (url.includes('/api/teacher-v3/') || url.includes('/prep/')) {
    const item = { url: url.replace(BASE, ''), status: r.status(), method: r.request().method() }
    if (
      url.includes('drawing') ||
      url.includes('sync-figures') ||
      url.includes('real-exams') ||
      url.includes('export')
    ) {
      evidence.api.push({ ...item, at: new Date().toISOString() })
    }
    if (r.status() >= 400) evidence.network_errors.push(item)
  }
})

async function shot(name, fullPage = false) {
  const file = path.join(OUT, `${name}.png`)
  await page.screenshot({ path: file, fullPage })
  evidence.steps.push({ step: name, file, at: new Date().toISOString() })
  return file
}

function check(name, value, detail) {
  evidence.checks[name] = { value, detail, at: new Date().toISOString() }
  if (!value) console.error(`CHECK FAILED: ${name}`, detail ?? '')
}

async function login() {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 5 && !demo; attempt++) {
    const btn = page.getByRole('button', { name: /获取验证码|秒后重试/ })
    await btn.click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch {
      await page.waitForTimeout(18000)
    }
  }
  if (!demo) throw new Error('未拿到演示验证码（可能被频控）')
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })
  await page.waitForTimeout(800)
}

async function openStudio() {
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/ppt`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.pc-composer__input', { timeout: 30000 })
  await page.waitForTimeout(1800)
}

async function openDrawBoard() {
  const dock = page.locator('[data-testid="tv3-dock-draw"]')
  if (!(await dock.isVisible().catch(() => false))) {
    // 窄屏收起态：先展开
    await page.locator('[data-testid="tv3-companion-dock"] button').first().click().catch(() => {})
    await page.waitForTimeout(300)
  }
  await dock.click({ timeout: 10000 })
  await page.waitForSelector('[data-testid="mxd-drawboard"]', { timeout: 10000 })
  await page.waitForTimeout(500)
}

async function waitAttachmentReady() {
  await page.waitForSelector(
    '[data-testid="composer-attachments"] .pc-composer__attachment.is-ready',
    { timeout: 60000 },
  )
}

async function removeAllAttachments() {
  while (await page.locator('[data-testid^="attachment-remove-"]').count()) {
    await page.locator('[data-testid^="attachment-remove-"]').first().click()
    await page.waitForTimeout(150)
  }
}

async function drawOn(selector, points = 12, variant = 0) {
  const box = await page.locator(selector).boundingBox()
  if (!box) throw new Error(`${selector} 不可见`)
  const wobble = ((RUN_VARIANT + variant * 31) % 17) / 17
  const x0 = box.x + box.width * (0.16 + wobble * 0.03)
  const y0 = box.y + box.height * (0.58 + wobble * 0.05)
  const x1 = box.x + box.width * 0.84
  const y1 = box.y + box.height * (0.34 + wobble * 0.03)
  await page.mouse.move(x0, y0)
  await page.mouse.down()
  for (let i = 1; i <= points; i++) {
    const t = i / points
    const x = x0 + (x1 - x0) * t
    const y = y0 + (y1 - y0) * t - Math.sin(t * Math.PI) * box.height * 0.22
    await page.mouse.move(x, y)
  }
  await page.mouse.up()
  await page.waitForTimeout(200)
}

try {
  await login()
  evidence.checks.login = { value: true }
  await openStudio()
  await page.waitForFunction(() => document.body.innerText.includes('PPT 课件'), { timeout: 20000 })
  await shot('r2-00-studio-initial')

  // ── 1. 自由画布 → Studio 附件 ─────────────────────────────────────────
  await openDrawBoard()
  await page.locator('[data-testid="mxd-board-tab-free"]').click()
  await page.waitForSelector('[data-testid="mxd-free-board"]', { timeout: 10000 })
  await page.waitForTimeout(500)
  await drawOn('[data-testid="mxd-free-board"]')
  await shot('r2-01-drawboard-free')
  await page.locator('[data-testid="mxd-free-insert"]').click()
  await waitAttachmentReady()
  const draft = await page.locator('.pc-composer__input').inputValue()
  check('studio-attachment-draft-prefilled', draft.includes('请把这张图插入到'), draft)
  await shot('r2-02-composer-attachment')

  const pageBefore = await page.locator('.pc-deck__item, [data-testid="studio-slide-thumb"]').count().catch(() => 0)
  await page.locator('.pc-composer__input').fill('请把这张图插入到第 4 页「描点作正弦曲线与五点法」，作为作图步骤的示意图。')
  await page.getByRole('button', { name: '发送给 AI' }).click()
  // 只认“最后一条 AI 消息”，避免历史消息让断言假通过。
  await page.waitForFunction(
    () => {
      const nodes = [...document.querySelectorAll('.pc-msg--ai')]
      const last = nodes[nodes.length - 1]
      return !!last && /已把绘图插入第 4 页/.test(last.textContent || '')
    },
    { timeout: 90000 },
  )
  await page.waitForTimeout(1200)
  const lastAi = await page.locator('.pc-msg--ai').last().innerText()
  check('studio-drawing-inserted-message', lastAi.includes('已把绘图插入第 4 页'), lastAi.slice(0, 160))
  check('studio-attachment-cleared', (await page.locator('[data-testid="composer-attachments"] .pc-composer__attachment').count()) === 0)
  await shot('r2-03-sent-inserted')

  // ── 2. 手写公式笔迹图 → 附件 ─────────────────────────────────────────
  await openDrawBoard()
  await page.locator('[data-testid="mxd-board-tab-hand"]').click()
  await page.waitForSelector('[data-testid="mxd-hand-pad"]', { timeout: 10000 })
  await drawOn('[data-testid="mxd-hand-pad"]', 10)
  await page.waitForTimeout(200)
  await page.locator('[data-testid="mxd-hand-insert-image"]').click()
  await waitAttachmentReady()
  check('hand-attachment-ready', true)
  await shot('r2-04-hand-attachment')
  await removeAllAttachments()

  // ── 3. 构图导演 → 附件 ───────────────────────────────────────────────
  await openDrawBoard()
  await page.locator('[data-testid="mxd-board-tab-director"]').click()
  await page.locator('[data-testid="gdir-task-cube-section"]').click()
  await page.waitForSelector('[data-testid="gdir-preview"]', { timeout: 15000 })
  await page.waitForTimeout(900)
  await shot('r2-05-director')
  await page.locator('[data-testid="gdir-insert"]').click()
  await waitAttachmentReady()
  check('director-attachment-ready', true)
  await shot('r2-06-director-attachment')
  await removeAllAttachments()

  // ── 4. 函数绘图 → 附件（含参数滑杆与快照） ───────────────────────────
  await openDrawBoard()
  await page.locator('[data-testid="mxd-board-tab-fx"]').click()
  await page.waitForSelector('[data-testid="mxd-fx"]', { timeout: 10000 })
  await page.waitForTimeout(1000)
  await page.getByRole('button', { name: 'y=a·sin(bx+c)+d' }).click()
  await page.waitForTimeout(900)
  await page.locator('[data-testid="mxd-fx-insert"]').click()
  await waitAttachmentReady()
  check('fx-attachment-ready', true)
  await shot('r2-07-fx-attachment')
  await removeAllAttachments()

  // ── 5. PPT 编辑器：直接插入当前页 ─────────────────────────────────────
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/pptedit`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="deck-draw-button"]', { timeout: 30000 })
  await page.waitForTimeout(1800)
  const items = page.locator('.pc-deck__item')
  const n = await items.count()
  if (n >= 8) {
    await items.nth(7).click()
    await page.waitForTimeout(600)
  }
  await shot('r2-08-editor-before')
  await page.locator('[data-testid="deck-draw-button"]').click()
  await page.waitForSelector('[data-testid="mxd-drawboard"]', { timeout: 10000 })
  await page.locator('[data-testid="mxd-board-tab-free"]').click()
  await page.waitForSelector('[data-testid="mxd-free-board"]', { timeout: 10000 })
  await page.waitForTimeout(500)
  await drawOn('[data-testid="mxd-free-board"]', 12, 2)
  await page.locator('[data-testid="mxd-free-insert"]').click()
  await page.waitForFunction(
    () => document.body.innerText.includes('绘图已插入当前页') || document.body.innerText.includes('绘图已替换当前页图形'),
    { timeout: 60000 },
  )
  await page.waitForTimeout(1200)
  check('editor-direct-insert', true)
  await shot('r2-09-editor-inserted')

  // ── 6. 教案同步 PPT 图片（图带在深度编辑器，不在 Studio 摘要页） ──────
  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/planedit`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-section="figures"], .pc-doc', { timeout: 45000 })
  await page.waitForTimeout(1500)
  const beforeFigs = await page.locator('[data-section="figures"] img').count()
  await page.getByRole('button', { name: '同步图片' }).click()
  await page.waitForTimeout(2500)
  await page.waitForFunction(
    () => !document.body.innerText.includes('同步中'),
    { timeout: 30000 },
  ).catch(() => {})
  const afterFigs = await page.locator('[data-section="figures"] img').count()
  check('plan-figures-visible', afterFigs >= 2, { beforeFigs, afterFigs })
  // 图带在文档下方且 img 为 lazy：先滚入视口，等真实字节解码完成再判定。
  await page.locator('[data-section="figures"]').scrollIntoViewIfNeeded()
  await page.waitForFunction(
    () => {
      const imgs = [...document.querySelectorAll('[data-section="figures"] img')]
      return imgs.length > 0 && imgs.every((i) => i.complete && i.naturalWidth > 0)
    },
    { timeout: 30000 },
  )
  const loaded = await page.locator('[data-section="figures"] img').evaluateAll((imgs) =>
    imgs.map((i) => ({ w: i.naturalWidth, h: i.naturalHeight, src: i.currentSrc.slice(0, 80) })),
  )
  check('plan-figure-bytes-loaded', loaded.length > 0 && loaded.every((i) => i.w > 0), loaded)
  await shot('r2-10-plan-figures', true)
  await shot('r2-10b-plan-figures-view')

  // ── 7. 教案 PDF 导出（真实产物） ─────────────────────────────────────
  await page.getByRole('button', { name: '导出', exact: true }).first().click()
  await page.waitForSelector('[role="dialog"][aria-label="导出课件与教案"]', { timeout: 15000 })
  await shot('r2-11-export-dialog')
  const planCard = page.locator('.pc-export__card', { hasText: '教案 PDF' })
  await planCard.getByRole('button', { name: '开始导出' }).click()
  const downloadBtn = planCard.getByRole('button', { name: '下载文件' })
  await downloadBtn.waitFor({ state: 'visible', timeout: 180000 })
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 30000 }),
    downloadBtn.click(),
  ])
  const pdfPath = path.join(OUT, 'teacher-prep-round2-plan-with-figures.pdf')
  await download.saveAs(pdfPath)
  const size = fs.statSync(pdfPath).size
  check('plan-pdf-downloaded', size > 2000, { size, suggested: download.suggestedFilename() })
  await shot('r2-12-export-done')
  await page.locator('[role="dialog"][aria-label="导出课件与教案"] .pc-export__close').click()

  // ── 8. 高考真题库 ────────────────────────────────────────────────────
  await page.goto(`${BASE}/teacher-v3/bank/real-exams`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="real-exam-list"]', { timeout: 30000 })
  await page.waitForTimeout(1800)
  const totalText = await page.locator('text=/共 \\d+ 题/').first().innerText().catch(() => '')
  const rows = await page.locator('.real-exam-row').count()
  check('real-exam-list-loaded', rows > 0, { rows, totalText })
  await shot('r2-13-bank-list')
  await page.locator('.real-exam-row').nth(1).click()
  await page.waitForSelector('[data-testid="real-exam-detail"]', { timeout: 15000 })
  await page.waitForTimeout(600)
  const detailText = await page.locator('[data-testid="real-exam-detail"]').innerText()
  check('real-exam-detail-modal', detailText.includes('高考真题详情') && detailText.length > 60, detailText.slice(0, 200))
  await shot('r2-14-bank-detail')
  await page.locator('[data-testid="real-exam-import"]').click()
  await page.waitForURL(/\/teacher-v3\/bank$/, { timeout: 30000 })
  await page.waitForTimeout(1000)
  check('real-exam-imported', true)
  await shot('r2-15-bank-imported')

  // ── 9. 响应式视觉 ────────────────────────────────────────────────────
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto(`${BASE}/teacher-v3/bank/real-exams`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.real-exam-row', { timeout: 30000 })
  await page.waitForTimeout(1000)
  await shot('r2-16-bank-1280')
  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(800)
  await shot('r2-17-bank-800')
  await page.setViewportSize({ width: 1280, height: 900 })
  await openStudio()
  await shot('r2-18-studio-1280')
  await page.setViewportSize({ width: 800, height: 900 })
  await page.waitForTimeout(800)
  await shot('r2-19-studio-800')
} catch (e) {
  evidence.error = e instanceof Error ? `${e.message}\n${e.stack}` : String(e)
  await shot('r2-error').catch(() => {})
  process.exitCode = 1
} finally {
  evidence.finished_at = new Date().toISOString()
  fs.writeFileSync(path.join(OUT, 'round2-acceptance.json'), JSON.stringify(evidence, null, 2))
  await browser.close()
}
