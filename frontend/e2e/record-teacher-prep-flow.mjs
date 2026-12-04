/**
 * 教师端完整备课流程录制（无配音）。
 *
 * 真实链路：登录 → 首页输入主题 → 教材/章节选择 → 蓝图确认 → PPT/教案生成预览
 * → 教材库知识图谱引用 → 图片题目上传并要求补例题 → 绘图工作台真实画图插入
 * → 绘图交给 AI → AI 修改建议 → PPT/教案最终预览。
 *
 * 运行：cd frontend && node e2e/record-teacher-prep-flow.mjs
 * 输出：docs/superpowers/evidence/teacher-prep-student-aligned/teacher-prep-full-flow.webm
 */
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const BASE = process.env.BASE || 'http://127.0.0.1:5178'
const PHONE = process.env.PHONE || '13800001007'
const OUT = 'D:/mathesis-teacher-ui/docs/superpowers/evidence/teacher-prep-student-aligned'
const QUESTION = path.join(OUT, 'question-upload.png')
fs.mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  recordVideo: { dir: OUT, size: { width: 1440, height: 900 } },
})
const page = await context.newPage()
const evidence = { steps: [], errors: [] }
page.on('console', (m) => { if (m.type() === 'error') evidence.errors.push(m.text().slice(0, 300)) })

async function step(name, fn, timeout = 180000) {
  const started = Date.now()
  try {
    await fn()
    evidence.steps.push({ name, ok: true, ms: Date.now() - started })
    console.log(`[ok] ${name} ${Date.now() - started}ms`)
  } catch (e) {
    evidence.steps.push({ name, ok: false, ms: Date.now() - started, error: String(e).slice(0, 600) })
    console.log(`[FAIL] ${name}: ${String(e).slice(0, 400)}`)
    throw e
  }
}

async function waitText(text, timeout = 120000) {
  await page.waitForFunction((t) => document.body.innerText.includes(t), text, { timeout })
}

async function confirmBlueprint() {
  // 会话可能保留多张历史确认卡；必须点**最新**那张，否则会把旧蓝图再确认一次，
  // 新提案一直停在 proposal，后续 PPT/教案就还是旧版。
  const btn = page.getByText('确认，继续生成', { exact: false }).last()
  if (await btn.count()) {
    await btn.click()
    await page.waitForTimeout(1500)
    return true
  }
  return false
}

async function syncProject() {
  // 同步按钮只在 PPT/教案页签出现；先切到 PPT 页签再点。
  await page.getByRole('tab', { name: /PPT 课件/ }).first().click().catch(() => {})
  await page.waitForTimeout(1200)
  const more = page.locator('button.pc-header__more')
  if (await more.count()) {
    await more.click()
    const item = page.getByText('同步到教案', { exact: true }).first()
    if (await item.count()) {
      await item.click()
      return
    }
    await page.keyboard.press('Escape')
  }
  const direct = page.getByRole('button', { name: /同步到教案|同步到课件/ }).first()
  if (await direct.count()) await direct.click()
}

async function generateFromDesign() {
  const cta = page.locator('[data-testid="design-generate-cta"]')
  if (await cta.count()) {
    await cta.locator('button').click()
    await page.waitForFunction(
      () => !document.querySelector('[data-testid="design-generate-cta"]'),
      null,
      { timeout: 300000 },
    )
    await page.waitForTimeout(3000)
    return
  }
  // 兼容当前无 CTA 的历史会话：PPT 页签 → 打开编辑器 → 空态生成课件
  await page.getByRole('tab', { name: /PPT 课件/ }).first().click().catch(() => {})
  await page.waitForTimeout(1000)
  const open = page.getByText('打开 PPT 编辑器', { exact: false }).first()
  if (await open.count()) {
    await open.click()
    await page.waitForURL(/\/pptedit/, { timeout: 30000 })
    await page.waitForTimeout(5000)
    const gen = page.getByRole('button', { name: /生成课件/ }).first()
    if (await gen.count()) {
      await gen.click()
      await page.waitForFunction(
        () => document.body.innerText.includes('已保存') || document.body.innerText.includes('幻灯片 1 /'),
        null,
        { timeout: 300000 },
      )
    }
  }
}

try {
  await step('登录教师端', async () => {
    await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(600)
    await page.selectOption('#preferred-role', 'teacher')
    await page.fill('#auth-phone, input[placeholder*="手机"]', PHONE)
    let demo = ''
    for (let i = 0; i < 3 && !demo; i++) {
      await page.getByRole('button', { name: /获取验证码|秒后重试/ }).click({ timeout: 10000 }).catch(() => {})
      try {
        await page.waitForSelector('.demo-note', { timeout: 15000 })
        demo = (await page.locator('.demo-note').innerText()).match(/(\d{6})/)?.[1] || ''
      } catch { await page.waitForTimeout(15000) }
    }
    await page.fill('#auth-otp', demo)
    await page.getByRole('button', { name: /安全登录/ }).first().click()
    await page.waitForURL(/teacher-v3/, { timeout: 30000 })
    await waitText('今天想准备什么')
  })

  await step('首页输入主题并创建会话', async () => {
    await page.fill('.pc-home__nl-input', '帮我准备 5.4.1 正弦函数、余弦函数的图象')
    await page.click('.pc-home__nl-send')
    await page.waitForURL(/\/prep\/w\//, { timeout: 90000 })
    await page.waitForTimeout(2500)
  })

  await step('选择教材与章节', async () => {
    await waitText('人教A版', 90000)
    await page.getByText('人教A版 · 2019 · 高一 · 必修第一册', { exact: false }).first().click()
    await page.waitForTimeout(2500)
    await waitText('第 5 章', 90000)
    const chapter = page.getByText('5.4.1 正弦函数、余弦函数的图象', { exact: true }).last()
    await chapter.click()
    await waitText('备课信息确认', 150000)
    await page.waitForTimeout(1000)
  })

  await step('确认蓝图并生成课件/教案', async () => {
    await confirmBlueprint()
    await page.waitForTimeout(2500)
    await generateFromDesign()
    await page.waitForTimeout(2000)
  })

  await step('预览生成的 PPT', async () => {
    await page.getByRole('tab', { name: /PPT 课件/ }).first().click().catch(() => {})
    await page.waitForTimeout(1800)
    await page.screenshot({ path: path.join(OUT, 'video-ppt-preview.png') })
  })

  await step('教材库知识图谱引用', async () => {
    await page.locator('[data-testid="tv3-dock-resource"]').click()
    await page.waitForSelector('[data-testid="textbook-library-panel"]', { timeout: 10000 })
    await page.getByRole('tab', { name: '知识图谱' }).click()
    await page.waitForTimeout(2200)
    const search = page.locator('[data-testid="textbook-library-panel"] input').first()
    await search.fill('正弦')
    await page.waitForTimeout(800)
    const node = page.locator('.pc-lib__kg-node').first()
    await node.click()
    await page.waitForTimeout(1800)
    const quote = page.getByRole('button', { name: '引用到对话' }).first()
    await quote.click()
    await page.waitForTimeout(800)
    const value = await page.locator('.pc-composer__input').inputValue().catch(() => '')
    if (!value.includes('知识图谱')) throw new Error('KG citation not inserted into composer')
    // 展示“真实引用写入输入框”；不发送，避免在例题修改前再触发一张蓝图。
    await page.waitForTimeout(1000)
  })

  await step('上传图片题目并要求增加例题', async () => {
    const beforeCards = await page.locator('.pc-confirm').count()
    await page.locator('[data-testid="composer-file-input"]').setInputFiles(QUESTION)
    await page.waitForTimeout(3500)
    await page.locator('.pc-composer__input').fill('请根据这道题再补充一道同类例题，并说明解题思路，插入到当前教学流程的例题环节。')
    await page.locator('.pc-composer__send').click()
    await page.waitForFunction(
      (n) => document.querySelectorAll('.pc-confirm').length > n,
      beforeCards,
      { timeout: 180000 },
    )
    await confirmBlueprint()
    await page.waitForTimeout(2500)
    await syncProject()
    await page
      .waitForFunction(() => document.body.innerText.includes('已同步到教案与课件'), null, { timeout: 240000 })
      .catch(() => {})
    await page.waitForTimeout(8000)
  })

  await step('图片更新后的 PPT/教案预览', async () => {
    await page.getByRole('tab', { name: /PPT 课件/ }).first().click().catch(() => {})
    await page.waitForTimeout(1500)
    await page.getByRole('tab', { name: '教案' }).first().click().catch(() => {})
    await page.waitForTimeout(1800)
    await page.screenshot({ path: path.join(OUT, 'video-plan-preview.png') })
    await page.getByRole('tab', { name: /PPT 课件/ }).first().click().catch(() => {})
    await page.waitForTimeout(800)
  })

  await step('打开 PPT 编辑器并绘图插入', async () => {
    await page.getByText('打开 PPT 编辑器', { exact: false }).first().click()
    await page.waitForURL(/\/pptedit/, { timeout: 30000 })
    await page.waitForTimeout(5000)
    // 选到「例1/同类例题」页：让手绘图、AI 讲解片段落在例题页，而不是学习目标页。
    const exampleItem = page.locator('.pc-deck__item').filter({ hasText: /例1|同类例题|例题/ }).first()
    if (await exampleItem.count()) {
      await exampleItem.click()
      await page.waitForTimeout(1000)
    }
    await page.locator('[data-testid="deck-draw-button"]').click()
    await page.waitForTimeout(900)
    await page.locator('[data-testid="mxd-board-tab-free"]').click()
    await page.waitForTimeout(500)
    const box = await page.locator('[data-testid="mxd-free-board"]').boundingBox()
    if (!box) throw new Error('drawing board not visible')
    // 画一条可辨认的正弦示意曲线（教师真实手绘路径，不是后台上传的图片）。
    await page.mouse.move(box.x + 90, box.y + 230)
    await page.mouse.down()
    await page.mouse.move(box.x + 150, box.y + 150, { steps: 12 })
    await page.mouse.move(box.x + 220, box.y + 100, { steps: 12 })
    await page.mouse.move(box.x + 290, box.y + 150, { steps: 12 })
    await page.mouse.move(box.x + 350, box.y + 230, { steps: 12 })
    await page.mouse.move(box.x + 420, box.y + 260, { steps: 12 })
    await page.mouse.move(box.x + 480, box.y + 210, { steps: 12 })
    await page.mouse.up()
    await page.waitForTimeout(500)
    await page.locator('[data-testid="mxd-free-insert"]').click()
    await page.waitForTimeout(8000)
    await page.screenshot({ path: path.join(OUT, 'video-drawing-inserted.png') })
  })

  await step('绘图交给 AI 并发送', async () => {
    await page.locator('[data-testid="deck-send-ai-button"]').click()
    // 先在当前页执行真实 AI 讲解 patch，成功后才会跳到对话页。
    await page.waitForURL(/\/classroom/, { timeout: 180000 })
    await page.waitForTimeout(3000)
    const chips = await page.locator('[data-testid="composer-attachments"]').count()
    if (!chips) throw new Error('drawing attachment did not reach the studio composer')
    await page.locator('.pc-composer__send').click()
    await page.waitForTimeout(22000)
  })

  await step('与 AI 讨论修改建议', async () => {
    await page.locator('.pc-composer__input').fill('例1怎么讲更简单？请说说理由。')
    await page.locator('.pc-composer__send').click()
    await page.waitForTimeout(25000)
  })

  await step('最终 PPT 与教案预览', async () => {
    await page.getByRole('tab', { name: /PPT 课件/ }).first().click().catch(() => {})
    await page.waitForTimeout(1600)
    await page.screenshot({ path: path.join(OUT, 'video-final-ppt.png') })

    // 当前页保持在刚插入绘图/AI 片段的例题页，直接留证，不强行跳到固定页码。
    await page.screenshot({ path: path.join(OUT, 'video-final-ppt-example.png') })

    const preview = page.getByText('预览演示', { exact: true }).first()
    if (await preview.count()) {
      await preview.click()
      await page.waitForTimeout(1800)
      await page.screenshot({ path: path.join(OUT, 'video-final-ppt-fullscreen.png') })
      await page.keyboard.press('Escape')
      await page.waitForTimeout(800)
    }

    await page.getByRole('tab', { name: '教案' }).first().click().catch(() => {})
    await page.waitForTimeout(1600)
    await page.screenshot({ path: path.join(OUT, 'video-final-plan.png') })
    const openPlan = page.getByText('打开教案编辑器', { exact: false }).first()
    if (await openPlan.count()) {
      await openPlan.click()
      await page.waitForURL(/\/planedit/, { timeout: 30000 })
      await page.waitForTimeout(5000)
      await page.screenshot({ path: path.join(OUT, 'video-final-plan-full.png') })
      await page.mouse.wheel(0, 900)
      await page.waitForTimeout(1200)
      await page.screenshot({ path: path.join(OUT, 'video-final-plan-full-2.png') })
    }
  })
} catch (e) {
  evidence.fatal = String(e)
  await page.screenshot({ path: path.join(OUT, 'video-failure.png') }).catch(() => {})
} finally {
  const video = page.video()
  await context.close()
  await browser.close()
  const source = video ? await video.path() : null
  if (source) {
    const target = path.join(OUT, 'teacher-prep-full-flow.webm')
    fs.copyFileSync(source, target)
    evidence.video = target
    evidence.video_bytes = fs.statSync(target).size
  }
  fs.writeFileSync(path.join(OUT, 'teacher-prep-full-flow.json'), JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence, null, 2).slice(0, 5000))
}
