// 手写公式识别：真实 8100 → deepseek-flash（当前额度 402 的诚实失败）+ 前端结果态视觉（SSE mock）。
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const OUT = path.join(ROOT, 'docs/superpowers/evidence/teacher-prep-student-aligned/round2')
const BASE = process.env.BASE || 'http://127.0.0.1:5178'
const PHONE = process.env.PHONE || '13800001007'
const SESSION = process.env.SESSION || 'd25c4077-367d-4a14-a6c1-82e47d18c622'
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
const page = await context.newPage()
const errors = []
const api = []
page.on('console', (m) => {
  if (m.type() === 'error') errors.push(m.text().slice(0, 300))
})
page.on('response', (r) => {
  if (r.url().includes('/draw/hand-recognize')) {
    api.push({ status: r.status(), method: r.request().method(), url: r.url().replace(BASE, '') })
  }
})

async function shot(name) {
  await page.screenshot({ path: path.join(OUT, `${name}.png`) })
}

try {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(600)
  await page.selectOption('#preferred-role', 'teacher')
  await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
  let demo = ''
  for (let attempt = 1; attempt <= 5 && !demo; attempt++) {
    await page.getByRole('button', { name: /获取验证码|秒后重试/ }).click({ timeout: 10000 }).catch(() => {})
    try {
      await page.waitForSelector('.demo-note', { timeout: 15000 })
      demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
    } catch {
      await page.waitForTimeout(18000)
    }
  }
  if (!demo) throw new Error('未拿到演示验证码')
  await page.fill('#auth-otp', demo)
  await page.getByRole('button', { name: /安全登录/ }).first().click()
  await page.waitForURL(/teacher-v3/, { timeout: 30000 })

  await page.goto(`${BASE}/teacher-v3/prep/w/${SESSION}/ppt`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.pc-composer__input', { timeout: 30000 })
  await page.waitForTimeout(1500)
  await page.locator('[data-testid="tv3-dock-draw"]').click()
  await page.waitForSelector('[data-testid="mxd-drawboard"]', { timeout: 10000 })
  await page.locator('[data-testid="mxd-board-tab-hand"]').click()
  await page.waitForSelector('[data-testid="mxd-hand-pad"]', { timeout: 10000 })

  const box = await page.locator('[data-testid="mxd-hand-pad"]').boundingBox()
  if (!box) throw new Error('手写板不可见')
  const cx = box.x + box.width * 0.5
  const cy = box.y + box.height * 0.5
  const r = Math.min(box.width, box.height) * 0.18
  // 两笔写一个 x：真实视觉模型应返回 x（或含 x 的 LaTeX）。
  await page.mouse.move(cx - r, cy - r)
  await page.mouse.down()
  for (let i = 1; i <= 12; i++) await page.mouse.move(cx - r + (2 * r * i) / 12, cy - r + (2 * r * i) / 12)
  await page.mouse.up()
  await page.mouse.move(cx + r, cy - r)
  await page.mouse.down()
  for (let i = 1; i <= 12; i++) await page.mouse.move(cx + r - (2 * r * i) / 12, cy - r + (2 * r * i) / 12)
  await page.mouse.up()
  await page.waitForTimeout(300)

  // 真实链路：笔迹 → deepseek-flash → result（若服务失败则记录产品化 error）。
  await page.locator('[data-testid="mxd-hand-recognize"]').click()
  await page.waitForFunction(
    () => {
      const field = document.querySelector('[data-testid="mxd-hand-result-field"]')
      const stage = document.querySelector('[data-testid="mxd-hand-stage"]')?.textContent || ''
      return !!field || /额度不足|识别服务暂时不可用|识别超时|视觉模型未配置|没有识别出可用公式|连接失败/.test(stage)
    },
    { timeout: 120000 },
  )
  await page.waitForTimeout(500)
  const hasResult = (await page.locator('[data-testid="mxd-hand-result-field"]').count()) > 0
  if (hasResult) await shot('r2-24-hand-ocr-real-success')
  else await shot('r2-25-hand-ocr-error-state')
  const realStage = await page.locator('[data-testid="mxd-hand-stage"]').innerText().catch(() => '')
  const latex = hasResult
    ? await page
        .locator('[data-testid="mxd-hand-result-field"] math-field')
        .evaluate((el) => String(el.value || ''))
        .catch(() => '')
    : ''
  const label = await page.locator('.mxd-hand__conf').innerText().catch(() => '')

  fs.writeFileSync(
    path.join(OUT, 'hand-ocr.json'),
    JSON.stringify(
      {
        real_stage: realStage,
        real_latex: latex,
        result_ui_label: label,
        api,
        console_errors: errors,
      },
      null,
      2,
    ),
  )
} catch (e) {
  fs.writeFileSync(
    path.join(OUT, 'hand-ocr.json'),
    JSON.stringify({ error: e instanceof Error ? `${e.message}\n${e.stack}` : String(e), api, console_errors: errors }, null, 2),
  )
  await shot('r2-26-hand-ocr-error').catch(() => {})
  process.exitCode = 1
} finally {
  await browser.close()
}
