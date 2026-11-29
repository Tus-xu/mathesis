import { defineConfig } from '@playwright/test'

/**
 * 视觉验收专用配置：走系统 Chrome（无需要下载 Playwright 自带 chromium）。
 * 运行：
 *   E2E_BASE_URL=http://127.0.0.1:5176 E2E_API_BASE=http://127.0.0.1:8000 \
 *   E2E_STUDENT_TOKEN=<token> pnpm exec playwright test -c playwright.visual.config.ts
 */
export default defineConfig({
  testDir: './e2e',
  testMatch: /student-agent-golden\.spec\.ts/,
  timeout: 240_000,
  retries: 0,
  workers: 1,
  reporter: [['list', { printSteps: true }]],
  use: {
    baseURL: process.env.E2E_BASE_URL || 'http://127.0.0.1:5176',
    channel: 'chrome',
    headless: true,
    viewport: { width: 1440, height: 900 },
    trace: 'off',
    screenshot: 'off',
  },
})
