#!/usr/bin/env node
/**
 * 演示会话清理 / 重命名工具（走 8080 真实 API，用 Playwright 页面 fetch 携带 HttpOnly 会话 Cookie）
 *
 * 用法（PowerShell，先设置 $env:DEMO_ADMIN_PASSWORD）：
 *   # 按 timeline.json 里记录到的会话 ID / 问题标题删除（推荐：只删本次录制产生的会话）
 *   node scripts/demo/cleanup_demo_sessions.mjs --delete-from-timeline=D:/Temp/llm-compass-demo-work/take-1/timeline.json
 *   # 只列出当前管理员的会话（不删除）
 *   node scripts/demo/cleanup_demo_sessions.mjs --list
 *   # 按 ID 删除
 *   node scripts/demo/cleanup_demo_sessions.mjs --delete-ids=id1,id2
 *   # 清空当前管理员的全部会话（仅在确认库内只有演示会话时使用；会打印将删除的标题）
 *   node scripts/demo/cleanup_demo_sessions.mjs --delete-all
 *   # 把指定会话改名为更自然的标题（可重复 --rename=id=标题）
 *   node scripts/demo/cleanup_demo_sessions.mjs --rename=id1=BM25 的 b 参数与 RRF 融合
 *
 * 可选参数：--base-url、--chrome、--playwright、--user（默认 admin）。
 * 密码只从环境变量 DEMO_ADMIN_PASSWORD 读取，不打印、不落盘。
 */
import { createRequire } from 'node:module'
import fs from 'node:fs'
import process from 'node:process'

function parseArgv(argv) {
  const out = { rename: [] }
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (!arg.startsWith('--')) continue
    const eq = arg.indexOf('=')
    let key
    let value
    if (eq > 0) {
      key = arg.slice(2, eq)
      value = arg.slice(eq + 1)
    } else {
      key = arg.slice(2)
      const next = argv[i + 1]
      if (next !== undefined && !next.startsWith('--')) {
        value = next
        i += 1
      } else {
        value = 'true'
      }
    }
    if (key === 'rename') out.rename.push(value)
    else out[key] = value
  }
  return out
}

const args = parseArgv(process.argv.slice(2))
const baseUrl = args['base-url'] || 'http://127.0.0.1:8080/'
const chrome = args.chrome || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const playwrightPath =
  args.playwright || 'D:/Orca/datapilot/frontend/node_modules/playwright-core'
const user = args.user || 'admin'
const password = process.env.DEMO_ADMIN_PASSWORD || ''
if (!password) {
  console.error('缺少环境变量 DEMO_ADMIN_PASSWORD（不回显、不落盘）。')
  process.exit(2)
}

let deleteIds = []
let deleteTitles = []
if (args['delete-ids']) {
  deleteIds = String(args['delete-ids'])
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}
if (args['delete-from-timeline']) {
  const timeline = JSON.parse(fs.readFileSync(args['delete-from-timeline'], 'utf8'))
  const ids = new Set()
  for (const qa of timeline.qa || []) {
    const id = qa.final && qa.final.conversation_id
    if (id) ids.add(id)
  }
  for (const e of timeline.events || []) {
    if (e.conversation_id) ids.add(e.conversation_id)
  }
  deleteIds = Array.from(new Set([...deleteIds, ...ids]))
  // timeline.qa 可能为空（录制脚本只记录事件），会话标题就是首问文本，按问题标题兜底匹配
  const questions = timeline.questions || {}
  deleteTitles = Object.values(questions).filter((q) => typeof q === 'string' && q.trim())
}
const deleteAll = args['delete-all'] === 'true'
const listOnly = args.list === 'true'
const renames = []
for (const spec of args.rename) {
  const idx = spec.indexOf('=')
  if (idx <= 0) {
    console.error(`--rename 格式应为 id=标题：${spec}`)
    process.exit(2)
  }
  renames.push({ id: spec.slice(0, idx), title: spec.slice(idx + 1) })
}

if (!listOnly && !deleteAll && deleteIds.length === 0 && deleteTitles.length === 0 && renames.length === 0) {
  console.error('未指定任何操作：请用 --list / --delete-from-timeline / --delete-ids / --delete-all / --rename。')
  process.exit(2)
}

const require = createRequire(import.meta.url)
const { chromium } = require(playwrightPath)

const browser = await chromium.launch({ executablePath: chrome, headless: true })
try {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    locale: 'zh-CN',
  })
  const page = await context.newPage()
  await page.goto(baseUrl, { waitUntil: 'domcontentloaded' })
  const result = await page.evaluate(
    async ({ user, password, deleteIds, deleteTitles, deleteAll, listOnly, renames }) => {
      const json = async (path, init) => {
        const res = await fetch(path, {
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          ...init,
        })
        const text = await res.text()
        let body = null
        try {
          body = text ? JSON.parse(text) : null
        } catch {
          body = text
        }
        return { status: res.status, ok: res.ok, body }
      }
      const login = await json('/login', {
        method: 'POST',
        body: JSON.stringify({ username: user, password }),
      })
      if (!login.ok) return { error: `登录失败：HTTP ${login.status}`, code: login.body && login.body.code }
      const listed = await json('/conversations', { method: 'GET' })
      if (!listed.ok) {
        await json('/logout', { method: 'POST' })
        return { error: `读取会话列表失败：HTTP ${listed.status}` }
      }
      const conversations = Array.isArray(listed.body) ? listed.body : []
      const titleSet = new Set(deleteTitles)
      const matchedByTitle = conversations
        .filter((c) => titleSet.has(c.title) || deleteTitles.some((t) => c.title && c.title.startsWith(t)))
        .map((c) => c.id)
      const idsToDelete = listOnly ? [] : deleteAll ? conversations.map((c) => c.id) : Array.from(new Set([...deleteIds, ...matchedByTitle]))
      const deleted = []
      const failed = []
      for (const id of idsToDelete) {
        const target = conversations.find((c) => c.id === id)
        const res = await json(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
        if (res.ok) deleted.push({ id, title: target ? target.title : '(已不存在)', created_at: target ? target.created_at : null })
        else if (res.status !== 404) failed.push({ id, status: res.status, body: res.body })
      }
      const renamed = []
      for (const item of renames) {
        const res = await json(`/conversations/${encodeURIComponent(item.id)}`, {
          method: 'PATCH',
          body: JSON.stringify({ title: item.title }),
        })
        if (res.ok) renamed.push({ id: item.id, title: res.body && res.body.title })
        else failed.push({ id: item.id, status: res.status, action: 'rename', body: res.body })
      }
      await json('/logout', { method: 'POST' })
      return {
        totalConversations: conversations.length,
        conversations: conversations.map((c) => ({ id: c.id, title: c.title, messages: c.message_count, created_at: c.created_at })),
        deleted,
        renamed,
        failed,
      }
    },
    { user, password, deleteIds, deleteTitles, deleteAll, listOnly, renames },
  )
  console.log(JSON.stringify(result, null, 2))
  if (result && result.error) process.exitCode = 1
  if (result && result.failed && result.failed.length) process.exitCode = 1
  await context.close()
} finally {
  await browser.close()
}
