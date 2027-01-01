#!/usr/bin/env node
/**
 * 用真实 Chrome 把 cards/title.html、cards/outro.html 渲染成 1920x1080 PNG（不用 drawtext 硬排中文）。
 *
 * 用法：
 *   node scripts/demo/render_cards.mjs
 *   node scripts/demo/render_cards.mjs --out-dir=D:/Temp/llm-compass-demo-work/cards
 *
 * 参数：--out-dir（默认 D:/Temp/llm-compass-demo-work/cards）、--chrome、--playwright。
 */
import { createRequire } from 'node:module'
import fs from 'node:fs'
import path from 'node:path'
import process from 'node:process'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))

function parseArgv(argv) {
  const out = {}
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (!arg.startsWith('--')) continue
    const eq = arg.indexOf('=')
    if (eq > 0) out[arg.slice(2, eq)] = arg.slice(eq + 1)
    else {
      const key = arg.slice(2)
      const next = argv[i + 1]
      if (next !== undefined && !next.startsWith('--')) {
        out[key] = next
        i += 1
      } else out[key] = 'true'
    }
  }
  return out
}

const args = parseArgv(process.argv.slice(2))
const outDir = args['out-dir'] || 'D:/Temp/llm-compass-demo-work/cards'
const chrome = args.chrome || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const playwrightPath =
  args.playwright || 'D:/Orca/datapilot/frontend/node_modules/playwright-core'

fs.mkdirSync(outDir, { recursive: true })

const require = createRequire(import.meta.url)
const { chromium } = require(playwrightPath)

const CARDS = [
  { html: 'title.html', png: 'title.png' },
  { html: 'outro.html', png: 'outro.png' },
]

const browser = await chromium.launch({
  executablePath: chrome,
  headless: true,
  args: ['--force-device-scale-factor=1', '--hide-scrollbars', '--disable-features=Translate'],
})
try {
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
    locale: 'zh-CN',
  })
  const page = await context.newPage()
  for (const card of CARDS) {
    const htmlPath = path.join(here, 'cards', card.html)
    if (!fs.existsSync(htmlPath)) throw new Error(`找不到卡片模板：${htmlPath}`)
    await page.goto(pathToFileURL(htmlPath).href, { waitUntil: 'load' })
    await page.evaluate(() => (document.fonts ? document.fonts.ready : null))
    await page.waitForTimeout(350)
    const outPath = path.join(outDir, card.png)
    await page.screenshot({ path: outPath })
    const size = fs.statSync(outPath).size
    console.log(`[card] ${card.html} → ${outPath} (${size} bytes)`)
  }
  await context.close()
} finally {
  await browser.close()
}
