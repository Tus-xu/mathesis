// 双师课堂运行态复核：固定音色 + 2D 圆锥曲线渲染 + TTS 真实回执
//
// 前置：API 8000 / 前端 5176；Redis 已写入 sms:{PHONE}=123456。
// 用法：
//   JOURNEY_ID=<uuid> OUTDIR=<dir> node e2e/journey-classroom-verify.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5176'
const OUT = process.env.OUTDIR
  || 'D:/zxsy-math-arena/docs/superpowers/evidence/learning-journey-2026-12-03/classroom-runtime'
const PHONE = process.env.PHONE || '13800001001'
const JOURNEY_ID = process.env.JOURNEY_ID
if (!JOURNEY_ID) throw new Error('JOURNEY_ID required')
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const login = await context.request.post(`${BASE}/api/auth/login`, {
  data: { phone: PHONE, code: '123456' },
})
const lb = await login.json()
if (lb.code !== 0) throw new Error(`login failed: ${JSON.stringify(lb)}`)
const token = lb.data?.access_token || lb.data?.token || ''
const authHeaders = token ? { Authorization: `Bearer ${token}` } : {}

const page = await context.newPage()
page.setDefaultTimeout(60000)
const report = { journeyId: JOURNEY_ID, tts: null, conicPages: [], consoleErrors: [] }
page.on('console', (msg) => { if (msg.type() === 'error') report.consoleErrors.push(msg.text().slice(0, 300)) })

try {
  const jr = await context.request.get(`${BASE}/api/journeys/${JOURNEY_ID}`, {
    headers: authHeaders,
  })
  const jb = await jr.json()
  const journey = jb.data?.journey || jb.data || {}
  const classroomId = journey.classroom_session_id || journey.classroom?.id
  if (!classroomId) throw new Error(`no classroom_session_id: ${JSON.stringify(jb).slice(0, 500)}`)
  report.classroomId = classroomId

  await page.goto(`${BASE}/dual/${classroomId}`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(3000)

  // 设置菜单：音色必须是固定的晓晓，且没有可切换下拉。
  await page.locator('button[title="讲解设置"]').first().click()
  await page.waitForTimeout(500)
  report.voiceLabel = (await page.locator('.dcx-voice-fixed').first().textContent())?.trim()
  report.voiceSelects = await page.locator('.dcx-menu select').count()
  await page.screenshot({ path: path.join(OUT, '01-voice-fixed.png') })
  await page.locator('.dcx-clickmask').click({ position: { x: 5, y: 5 } }).catch(() => {})
  await page.waitForTimeout(300)

  // 真实播放：捕获 /api/classroom/tts 的请求与响应。
  const ttsReq = page.waitForRequest((r) => r.url().includes('/api/classroom/tts'), { timeout: 30000 }).catch(() => null)
  const ttsResp = page.waitForResponse((r) => r.url().includes('/api/classroom/tts'), { timeout: 30000 }).catch(() => null)
  const play = page.locator('button[title*="开始讲解"]').first()
  await play.click()
  const req = await ttsReq
  const resp = await ttsResp
  if (req) report.tts = { requestVoice: req.postDataJSON()?.voice, status: resp?.status(), contentType: resp?.headers()['content-type'] }
  if (resp) {
    const body = await resp.body()
    report.tts = { ...(report.tts || {}), bytes: body.length, magic: body.subarray(0, 3).toString('hex') }
  }
  await page.waitForTimeout(5000)
  await page.screenshot({ path: path.join(OUT, '02-tts-playing.png') })
  await page.locator('button[title="停止讲解"]').first().click().catch(() => {})

  // 逐页截图含圆锥曲线的页面（课堂会恢复上次 slide_index，先回到第 1 页；
  // 点空白处，确保方向键不被按钮/菜单截获）。
  await page.locator('body').click({ position: { x: 20, y: 420 } }).catch(() => {})
  for (let i = 0; i < 12; i += 1) {
    await page.keyboard.press('ArrowLeft')
    await page.waitForTimeout(120)
  }
  await page.waitForTimeout(400)
  for (let i = 0; i < 9; i += 1) {
    const conic = page.locator('.dcx-conic2d')
    if (await conic.count()) {
      const paths = conic.locator('path[stroke="#1a5fb4"]')
      const n = await paths.count()
      const xs = []
      for (let j = 0; j < n; j += 1) {
        const d = await paths.nth(j).getAttribute('d')
        const first = String(d || '').match(/[ML]([-\d.]+),/)
        if (first) xs.push(Number(first[1]))
      }
      report.conicPages.push({ page: i + 1, paths: n, firstXs: xs })
      await page.screenshot({ path: path.join(OUT, `03-conic-page-${i + 1}.png`) })
    }
    await page.keyboard.press('ArrowRight')
    await page.waitForTimeout(900)
  }
  await page.screenshot({ path: path.join(OUT, '04-classroom-last.png') })
  fs.writeFileSync(path.join(OUT, 'classroom-verify.json'), JSON.stringify(report, null, 2))
  console.log('CLASSROOM_VERIFY', JSON.stringify(report))
} catch (e) {
  report.error = String(e?.stack || e)
  fs.writeFileSync(path.join(OUT, 'classroom-verify.json'), JSON.stringify(report, null, 2))
  await page.screenshot({ path: path.join(OUT, 'error.png') }).catch(() => {})
  console.error('VERIFY ERROR', report.error)
} finally {
  await context.close()
  await browser.close()
}
