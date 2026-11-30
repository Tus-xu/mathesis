// ⚠️ LEGACY COMPAT ONLY：本脚本只验证 guided_v4 旧链路。
// 运行前必须设置 TEACHING_AGENT_ENABLED=0 + GUIDED_ENGINE_V4=1；不要用它验收新会话。
// 当前新会话验收请使用 frontend/e2e/teaching-agent-*.mjs。
//
// guided-v4 批量黑箱回归（公开 API 等价链路，不注入答案、不按题号分支）。
//
// 题目来源（全部真实，禁止自拟）：
//   1) services/api/eval/problems_20.json 每个 tier 取前 3 题（12 题）；
//   2) DB math_arena_t03 chunks 表 6 条含“## 练习”的教材切片，按编号取第 1 题（6 题）。
// 合计 18 题。answer/check 仅写入 sources.json 供事后数学核对，绝不进入聊天请求。
//
// 每题：新 conversation → 真实 /api/agent/chat → 处理读题交互（annotate/triage/restate_check）
//      → 等待快照 ready → wait_continue → 记录首卡 → 知识动作（问答/回溯）→ 作答首选卡
//      → DB 校验 g4_problem/g4_budget/g4_evidence.retrieval_trace。
//
// 用法：
//   node frontend/e2e/guided-v4-batch.mjs                 # 全量 18 题
//   LIMIT=2 CONCURRENCY=1 node frontend/e2e/guided-v4-batch.mjs
//   ONLY=eval:basic-1,kb:... 可局部重跑（仅调试；正式批量不传）
//
// 环境：API=http://127.0.0.1:8000，PHONE=13800001002。

import fs from 'node:fs'
import path from 'node:path'
import { execFileSync } from 'node:child_process'

const API = process.env.API || 'http://127.0.0.1:8000'
const PHONE = process.env.PHONE || '13800001002'
const SMS_CODE = process.env.SMS_CODE || '123456'
const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/batch'
const PROBLEMS = process.env.PROBLEMS || 'D:/zxsy-math-arena/services/api/eval/problems_20.json'
const DB = process.env.DB || 'math_arena_t03'
const CONTAINER = process.env.PG_CONTAINER || 'zxsy-postgres'
const CONCURRENCY = Math.max(1, Number(process.env.CONCURRENCY || 2))
const LIMIT = process.env.LIMIT ? Number(process.env.LIMIT) : 0
const ONLY = process.env.ONLY ? new Set(process.env.ONLY.split(',').map((s) => s.trim()).filter(Boolean)) : null
const CHAT_TIMEOUT_MS = Number(process.env.CHAT_TIMEOUT_MS || 240000)
const MAX_ANSWERS = Math.max(1, Number(process.env.MAX_ANSWERS || 3))
const WAIT_READY_TIMEOUT_MS = Number(process.env.WAIT_READY_TIMEOUT_MS || 300000)

fs.mkdirSync(OUT, { recursive: true })
const LOG_FILE = path.join(OUT, 'run.log')
function log(...args) {
  const line = `[${new Date().toISOString()}] ${args.join(' ')}`
  console.log(line)
  fs.appendFileSync(LOG_FILE, line + '\n')
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const now = () => Date.now()
const uid = (prefix) => `${prefix}-${now()}-${Math.random().toString(36).slice(2, 10)}`

// --------------------------------------------------------------------------- //
// 认证：真实手机号 + 开发环境固定验证码。只登录一次；access token 过期用
// cookie 刷新，刷新失败才重新登录（带 60s 限流退避）。
// --------------------------------------------------------------------------- //

class Auth {
  constructor() {
    this.token = null
    this.cookies = new Map()
    this.refreshing = null
    this.loginPromise = null
    this.loginCount = 0
    this.refreshCount = 0
  }

  _absorbCookies(resp) {
    let list = []
    if (typeof resp.headers.getSetCookie === 'function') list = resp.headers.getSetCookie()
    else if (resp.headers.get('set-cookie')) list = [resp.headers.get('set-cookie')]
    for (const raw of list) {
      const first = String(raw).split(';')[0]
      const eq = first.indexOf('=')
      if (eq > 0) this.cookies.set(first.slice(0, eq).trim(), first.slice(eq + 1).trim())
    }
  }

  _cookieHeader() {
    return [...this.cookies.entries()].map(([k, v]) => `${k}=${v}`).join('; ')
  }

  _csrf() {
    return (
      this.cookies.get('ma_csrf_student') ||
      this.cookies.get('ma_csrf') ||
      this.cookies.get('ma_csrf_teacher') ||
      ''
    )
  }

  async _raw(pathname, body) {
    const resp = await fetch(API + pathname, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    })
    this._absorbCookies(resp)
    const text = await resp.text()
    let data
    try {
      data = JSON.parse(text)
    } catch {
      data = { raw: text }
    }
    return { status: resp.status, data }
  }

  async login() {
    for (let attempt = 0; attempt < 5; attempt += 1) {
      const sms = await this._raw('/api/auth/sms-code', { phone: PHONE })
      if (sms.data?.code === 42901) {
        log(`auth: sms rate-limited, backoff 61s (attempt ${attempt + 1})`)
        await sleep(61000)
        continue
      }
      const login = await this._raw('/api/auth/login', { phone: PHONE, code: SMS_CODE })
      if (login.data?.code === 0 && login.data?.data?.token) {
        this.token = login.data.data.token
        this.loginCount += 1
        log(`auth: login ok phone=${PHONE} login_count=${this.loginCount}`)
        return this.token
      }
      log(`auth: login failed code=${login.data?.code} message=${login.data?.message}`)
      await sleep(61000)
    }
    throw new Error('auth login failed after retries')
  }

  async refresh() {
    if (this.refreshing) return this.refreshing
    this.refreshing = (async () => {
      const resp = await fetch(API + '/api/auth/token/refresh', {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          cookie: this._cookieHeader(),
          'x-csrf-token': this._csrf(),
          'x-auth-scope': 'student',
        },
      })
      this._absorbCookies(resp)
      const text = await resp.text()
      let data
      try {
        data = JSON.parse(text)
      } catch {
        data = {}
      }
      if (resp.ok && data?.code === 0 && data?.data?.access_token) {
        this.token = data.data.access_token
        this.refreshCount += 1
        log(`auth: token refreshed refresh_count=${this.refreshCount}`)
        return this.token
      }
      log(`auth: refresh failed status=${resp.status}, falling back to re-login`)
      return this.login()
    })().finally(() => {
      this.refreshing = null
    })
    return this.refreshing
  }

  async ensure() {
    if (this.token) return this.token
    if (!this.loginPromise) {
      this.loginPromise = this.login().finally(() => {
        this.loginPromise = null
      })
    }
    return this.loginPromise
  }
}

const auth = new Auth()

async function fetchWithAuth(url, options = {}, { retry = true } = {}) {
  await auth.ensure()
  const headers = { ...(options.headers || {}), authorization: `Bearer ${auth.token}` }
  const resp = await fetch(url, { ...options, headers })
  if (resp.status === 401 && retry) {
    await auth.refresh()
    const headers2 = { ...(options.headers || {}), authorization: `Bearer ${auth.token}` }
    return fetch(url, { ...options, headers: headers2 })
  }
  return resp
}

// --------------------------------------------------------------------------- //
// SSE 解析
// --------------------------------------------------------------------------- //

function parseSSEBlock(block) {
  if (!block || block.startsWith(':')) return null
  const ev = { event: 'message', data: '' }
  const dataLines = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event: ')) ev.event = line.slice(7).trim()
    else if (line.startsWith('data: ')) dataLines.push(line.slice(6))
  }
  ev.data = dataLines.join('\n')
  return ev
}

function jsonOf(ev) {
  try {
    return JSON.parse(ev.data)
  } catch {
    return null
  }
}

async function chat({ conversationId, message, context, label }) {
  const body = { conversation_id: conversationId, message, context }
  const t0 = now()
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), CHAT_TIMEOUT_MS)
  let resp
  try {
    resp = await fetchWithAuth(API + '/api/agent/chat', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    })
  } catch (err) {
    clearTimeout(timer)
    return {
      ok: false,
      httpStatus: 0,
      error: controller.signal.aborted ? 'chat_timeout' : String(err?.message || err),
      elapsedMs: now() - t0,
      events: [],
      cards: [],
      tokens: [],
      statuses: [],
      thinking: [],
      sseErrors: [],
      done: null,
      meta: null,
    }
  }
  if (!resp.ok || !resp.body) {
    clearTimeout(timer)
    const text = await resp.text().catch(() => '')
    return {
      ok: false,
      httpStatus: resp.status,
      error: `http_${resp.status}:${text.slice(0, 240)}`,
      elapsedMs: now() - t0,
      events: [],
      cards: [],
      tokens: [],
      statuses: [],
      thinking: [],
      sseErrors: [],
      done: null,
      meta: null,
    }
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  const events = []
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      let idx
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, idx)
        buf = buf.slice(idx + 2)
        const ev = parseSSEBlock(block)
        if (ev) events.push(ev)
      }
    }
  } catch (err) {
    clearTimeout(timer)
    return {
      ok: false,
      httpStatus: resp.status,
      error: `stream_error:${String(err?.message || err)}`,
      elapsedMs: now() - t0,
      events,
      cards: events.filter((e) => e.event === 'card').map(jsonOf).filter(Boolean),
      tokens: events.filter((e) => e.event === 'token').map(jsonOf).filter(Boolean),
      statuses: events.filter((e) => e.event === 'status').map(jsonOf).filter(Boolean),
      thinking: events.filter((e) => e.event === 'thinking').map(jsonOf).filter(Boolean),
      sseErrors: events.filter((e) => e.event === 'error').map(jsonOf).filter(Boolean),
      done: null,
      meta: null,
    }
  }
  clearTimeout(timer)

  const cards = events.filter((e) => e.event === 'card').map(jsonOf).filter(Boolean)
  const tokens = events.filter((e) => e.event === 'token').map(jsonOf).filter(Boolean)
  const statuses = events.filter((e) => e.event === 'status').map(jsonOf).filter(Boolean)
  const thinking = events.filter((e) => e.event === 'thinking').map(jsonOf).filter(Boolean)
  const sseErrors = events.filter((e) => e.event === 'error').map(jsonOf).filter(Boolean)
  const done = events.filter((e) => e.event === 'done').map(jsonOf).filter(Boolean).at(-1) || null

  return {
    ok: sseErrors.length === 0,
    httpStatus: resp.status,
    error: sseErrors.length ? `sse_error:${JSON.stringify(sseErrors[0]).slice(0, 240)}` : null,
    elapsedMs: now() - t0,
    events,
    cards,
    tokens,
    statuses,
    thinking,
    sseErrors,
    done,
    meta: done?.meta || null,
  }
}

// --------------------------------------------------------------------------- //
// 题目来源
// --------------------------------------------------------------------------- //

function psql(sql) {
  const out = execFileSync(
    'docker',
    ['exec', CONTAINER, 'psql', '-U', 'postgres', '-d', DB, '-At', '-F', '|', '-c', sql],
    { encoding: 'utf8', timeout: 30000 },
  )
  return out.trim()
}

const KB_PICKS = [
  { chunk_id: '73a79c97-dc2a-48bf-948f-5ad0e2e245fd', topic: '等比数列求和（乒乓球反弹）' },
  { chunk_id: 'ff983c1e-aac1-4b35-94e7-99433deac6a3', topic: '超几何分布（饮料有奖券）' },
  { chunk_id: 'c3684da1-d019-4ac7-bd0c-6aa56de47305', topic: '导数判断单调性' },
  { chunk_id: '1ea2bbdd-cb71-4e36-9329-03323e6f35c1', topic: '条件概率' },
  { chunk_id: '85316d6f-d1c0-4c9c-93b5-cccc78d470b7', topic: '解三角形' },
  { chunk_id: '4359b1cc-ff60-4e42-acfb-b94dfe083b86', topic: '圆锥表面积' },
]

function extractFirstNumberedItem(content) {
  const lines = String(content || '').split(/\r?\n/)
  let inPractice = false
  let start = -1
  let itemNo = null
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i]
    if (/^\s*##\s*(练习|例题)/.test(line)) {
      inPractice = true
      continue
    }
    if (!inPractice) continue
    if (/^\s*#/.test(line)) break
    const m = line.match(/^\s*(\d+)\s*[.．、]\s*(.*)$/)
    if (m) {
      if (start < 0) {
        start = i
        itemNo = Number(m[1])
        continue
      }
      break
    }
  }
  if (start < 0) return null
  const body = []
  for (let i = start; i < lines.length; i += 1) {
    const line = lines[i]
    if (i > start && /^\s*#/.test(line)) break
    if (i > start && /^\s*\d+\s*[.．、]\s*/.test(line)) break
    body.push(line)
  }
  const text = body
    .join('\n')
    .replace(/\s+/g, ' ')
    .replace(/^\s*\d+\s*[.．、]\s*/, '')
    .trim()
  if (!text) return null
  return { item_no: itemNo, text }
}

function buildSources() {
  const raw = JSON.parse(fs.readFileSync(PROBLEMS, 'utf8'))
  const tiers = ['basic', 'medium', 'gaokao', 'contest']
  const evalSources = []
  for (const tier of tiers) {
    const picks = raw.filter((p) => p.tier === tier).slice(0, 3)
    for (const p of picks) {
      evalSources.push({
        id: p.id,
        source_id: `eval:${p.id}`,
        source_type: 'eval',
        tier,
        question: p.question,
        answer: p.answer,
        check: p.check,
      })
    }
  }
  const kbSources = []
  for (const pick of KB_PICKS) {
    const row = psql(
      `select c.id, c.chunk_index, d.title, c.content from chunks c ` +
        `join knowledge_docs d on d.id = c.doc_id ` +
        `where c.id = '${pick.chunk_id}' and c.deleted_at is null limit 1`,
    )
    if (!row) throw new Error(`kb chunk not found: ${pick.chunk_id}`)
    const [chunkId, chunkIndex, docTitle, ...rest] = row.split('|')
    const content = rest.join('|')
    if (!/##\s*(练习|例题)/.test(content)) {
      throw new Error(`kb chunk ${pick.chunk_id} has no 练习/例题 section`)
    }
    const item = extractFirstNumberedItem(content)
    if (!item) throw new Error(`kb chunk ${pick.chunk_id} has no numbered item`)
    kbSources.push({
      source_id: `kb:${chunkId.slice(0, 8)}`,
      source_type: 'kb',
      tier: 'textbook',
      chunk_id: chunkId,
      chunk_index: Number(chunkIndex),
      doc_title: docTitle,
      topic: pick.topic,
      item_no: item.item_no,
      question: item.text,
      ground_truth: null,
    })
  }
  return { generated_at: new Date().toISOString(), eval: evalSources, kb: kbSources, all: [...evalSources, ...kbSources] }
}

// --------------------------------------------------------------------------- //
// 单题链路
// --------------------------------------------------------------------------- //

const WATCH_FORMS = new Set(['annotate', 'triage', 'restate_check'])

function firstSessionId(cards) {
  for (const c of cards) {
    if (c && (c.session_id || c.sessionId)) return String(c.session_id || c.sessionId)
  }
  return null
}

function summarizeCards(cards) {
  return cards.map((c) => ({
    card_type: c.card_type || null,
    form: c.form || null,
    stage: c.stage || null,
    kind: c.kind || null,
    options: Array.isArray(c.options) ? c.options.length : null,
    interaction_id: c.interaction_id || null,
    session_id: c.session_id || null,
    reason: c.reason || c.interaction_reason || null,
  }))
}

function detectRawReasoning(events) {
  const hits = []
  let thinkingEvents = 0
  for (const ev of events) {
    if (ev.event === 'thinking') {
      thinkingEvents += 1
      if (hits.length < 3) hits.push(`thinking:${String(ev.data).slice(0, 160)}`)
      continue
    }
    if (ev.event === 'card' || ev.event === 'token' || ev.event === 'meta' || ev.event === 'done') {
      if (/reasoning_content|"reasoning"\s*:/.test(ev.data)) {
        hits.push(`${ev.event}:${String(ev.data).slice(0, 160)}`)
      }
    }
  }
  return { seen: thinkingEvents > 0 || hits.length > 0, thinking_events: thinkingEvents, hits }
}

async function snapshot(sessionId) {
  const resp = await fetchWithAuth(
    `${API}/api/agent/tutor/sessions/${encodeURIComponent(sessionId)}/state`,
  )
  let data = null
  try {
    data = await resp.json()
  } catch {
    data = null
  }
  return { status: resp.status, data: data?.data || null }
}

async function waitUntilReady(sessionId, timeoutMs = WAIT_READY_TIMEOUT_MS) {
  const t0 = now()
  let last = null
  while (now() - t0 < timeoutMs) {
    last = await snapshot(sessionId)
    const readiness = last?.data?.readiness
    if (readiness === 'ready') return { ready: true, elapsed_ms: now() - t0, snapshot: last.data }
    if (readiness === 'failed') return { ready: false, failed: true, elapsed_ms: now() - t0, snapshot: last.data }
    await sleep(2000)
  }
  return { ready: false, timeout: true, elapsed_ms: now() - t0, snapshot: last?.data || null }
}

function dbCheck(sessionId) {
  const safe = String(sessionId).replace(/[^0-9a-fA-F-]/g, '')
  const sql = [
    `select plan->>'engine'`,
    `, plan ? 'g4_problem'`,
    `, plan ? 'g4_budget'`,
    `, plan ? 'g4_evidence'`,
    `, coalesce(jsonb_array_length(plan->'g4_evidence'->'retrieval_trace'), -1)`,
    `, coalesce(jsonb_array_length(plan->'g4_evidence'->'citations'), -1)`,
    `, plan->'g4_dialogue'->>'state'`,
    `, plan->'g4_budget'->>'moves_used'`,
    `, plan->'g4_budget'->>'difficulty'`,
    `, jsonb_array_length(coalesce(plan->'g4_moves', '[]'::jsonb))`,
    `, left(coalesce(plan->'g4_problem'->>'text',''), 120)`,
    ` from tutor_sessions where id = '${safe}' limit 1`,
  ].join('')
  const row = psql(sql)
  if (!row) return { found: false }
  const [engine, hasProblem, hasBudget, hasEvidence, traceLen, citationsLen, dialogueState, movesUsed, difficulty, moves, problemText] =
    row.split('|')
  return {
    found: true,
    engine,
    has_g4_problem: hasProblem === 't',
    has_g4_budget: hasBudget === 't',
    has_g4_evidence: hasEvidence === 't',
    retrieval_trace_len: Number(traceLen),
    evidence_citations_len: Number(citationsLen),
    dialogue_state: dialogueState,
    moves_used: Number(movesUsed || 0),
    difficulty: difficulty || null,
    committed_moves: Number(moves || 0),
    problem_text_head: problemText || '',
  }
}

function baseContext(extra = {}) {
  return {
    workspace: 'student',
    page: 'dialog',
    client_msg_id: uid('batch'),
    skills: ['socratic_solver'],
    thinking: false,
    ...extra,
  }
}

async function runOne(source) {
  const t0 = now()
  const seenCardTypes = new Set()
  const trackCards = (resp) => {
    for (const c of resp?.cards || []) if (c?.card_type) seenCardTypes.add(c.card_type)
  }
  const record = {
    source_id: source.source_id,
    source_type: source.source_type,
    tier: source.tier,
    question: source.question,
    chunk_id: source.chunk_id || null,
    ground_truth: source.source_type === 'kb' ? null : undefined,
    conversation_id: null,
    session_id: null,
    first_card: null,
    first_card_kind: null,
    first_choice_options: 0,
    wait_ready_ms: null,
    wait_ready: null,
    reading_forms: [],
    reading_actions: [],
    knowledge_action: null,
    answer: null,
    bridge_seen: false,
    complete_seen: false,
    degraded_seen: false,
    raw_reasoning: { seen: false, thinking_events: 0, hits: [] },
    errors: [],
    db_check: null,
    snapshot: null,
    elapsed_ms: 0,
    status: 'FAIL',
  }

  try {
    const convResp = await fetchWithAuth(API + '/api/agent/conversations', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ workspace: 'student' }),
    })
    const convJson = await convResp.json().catch(() => null)
    if (convResp.status !== 200 || convJson?.code !== 0) {
      record.errors.push(`create_conversation:http_${convResp.status}`)
      record.elapsed_ms = now() - t0
      return record
    }
    const conversationId = convJson.data.id
    record.conversation_id = conversationId

    // 1) 发送纯题面（不带答案/check；不按题号分支）
    let r = await chat({
      conversationId,
      message: source.question,
      context: baseContext(),
      label: 'start',
    })
    trackCards(r)
    record.raw_reasoning = detectRawReasoning(r.events)
    if (!r.ok && r.httpStatus !== 200) record.errors.push(`start:${r.error}`)
    const sid = firstSessionId(r.cards)
    if (!sid) {
      record.errors.push('start:no_session_id')
      record.snapshot = null
      record.elapsed_ms = now() - t0
      return record
    }
    record.session_id = sid

    // 2) 读题交互：处理所有 reading/step0 的 socratic_interaction（skip 也是真实协议动作）
    for (let round = 0; round < 8; round += 1) {
      const ix = r.cards.find(
        (c) =>
          c.card_type === 'socratic_interaction' &&
          (WATCH_FORMS.has(c.form) || c.stage === 'reading' || c.step_no === 0),
      )
      if (!ix) break
      record.reading_forms.push(ix.form || 'unknown')
      const skipLabel =
        ix.form === 'restate_check'
          ? '看不出来，直接开始'
          : ix.form === 'triage'
            ? '我读完了，直接开始'
            : '我读完了，直接开始'
      const rr = await chat({
        conversationId,
        message: skipLabel,
        context: baseContext({
          tutor_session_id: sid,
          tutor_action: 'interact',
          tutor_interaction: {
            interaction_id: ix.interaction_id,
            form: ix.form,
            payload: { skipped: true },
          },
        }),
        label: `reading-${round}`,
      })
      record.reading_actions.push({
        form: ix.form,
        interaction_id: ix.interaction_id,
        http: rr.httpStatus,
        cards: summarizeCards(rr.cards),
        error: rr.ok ? null : rr.error,
      })
      trackCards(rr)
      const rrReason = detectRawReasoning(rr.events)
      if (rrReason.seen) record.raw_reasoning = mergeReasoning(record.raw_reasoning, rrReason)
      if (!rr.ok && rr.httpStatus !== 200) record.errors.push(`reading_${round}:${rr.error}`)
      r = rr
    }

    // 3) 等待真实快照 ready，再点“继续引导”
    let waitCycles = 0
    while (waitCycles < 3) {
      const hasWait = r.cards.some((c) => c.card_type === 'socratic_wait')
      const snap = await snapshot(sid)
      const readiness = snap?.data?.readiness
      const needWait = hasWait || (readiness !== 'ready' && readiness !== 'failed')
      if (!needWait) break
      if (record.wait_ready_ms == null) {
        const waited = await waitUntilReady(sid)
        record.wait_ready = waited.ready
        record.wait_ready_ms = waited.elapsed_ms
        if (waited.snapshot) record.snapshot = waited.snapshot
        if (!waited.ready) {
          record.errors.push(waited.failed ? 'belief:failed' : 'belief:wait_timeout')
          break
        }
      }
      const cont = await chat({
        conversationId,
        message: '继续引导',
        context: baseContext({ tutor_session_id: sid, tutor_action: 'wait_continue' }),
        label: `continue-${waitCycles}`,
      })
      trackCards(cont)
      if (!cont.ok && cont.httpStatus !== 200) record.errors.push(`continue_${waitCycles}:${cont.error}`)
      const contReason = detectRawReasoning(cont.events)
      if (contReason.seen) record.raw_reasoning = mergeReasoning(record.raw_reasoning, contReason)
      r = cont
      waitCycles += 1
    }

    let choice = r.cards.find((c) => c.card_type === 'socratic_step_choice')
    if (!choice) {
      // 兼容 enter_guiding 直接发 complete/degraded，或再发一张交互卡
      const fallback = r.cards.find(
        (c) => c.card_type && !['socratic_start', 'socratic_interaction'].includes(c.card_type),
      )
      record.first_card = fallback?.card_type || (r.cards.at(-1)?.card_type ?? null)
    } else {
      record.first_card = 'socratic_step_choice'
      record.first_card_kind = choice.kind || null
      record.first_choice_options = Array.isArray(choice.options) ? choice.options.length : 0
    }

    // 4) 知识动作：真实提问 → 记录 QA/回溯卡 citations → 恢复原卡
    const knowledgeResp = await chat({
      conversationId,
      message: '这一步为什么要这样做？教材里对应的知识点是什么？',
      context: baseContext({ tutor_session_id: sid, tutor_action: 'attempt' }),
      label: 'knowledge',
    })
    const qa = knowledgeResp.cards.find((c) => c.card_type === 'socratic_qa')
    const backtrack = knowledgeResp.cards.find((c) => c.card_type === 'socratic_backtrack')
    const resume = knowledgeResp.cards.find((c) => c.card_type === 'socratic_resume')
    record.knowledge_action = {
      attempted: true,
      http: knowledgeResp.httpStatus,
      qa: qa
        ? {
            answer_head: String(qa.answer || '').slice(0, 200),
            citations: (qa.citations || []).map((c) => ({
              chunk_id: c.chunk_id,
              doc_title: c.doc_title,
              quote_head: String(c.quote || '').slice(0, 120),
            })),
          }
        : null,
      backtrack: backtrack
        ? {
            degraded: Boolean(backtrack.plan?.degraded),
            layers: (backtrack.plan?.layers || []).length,
            title: backtrack.plan?.title || null,
            citations: (backtrack.plan?.layers || []).flatMap((layer) => layer?.citations || []),
          }
        : null,
      resume_ticket: resume?.resume_ticket || null,
      cards: summarizeCards(knowledgeResp.cards),
      error: knowledgeResp.ok ? null : knowledgeResp.error,
    }
    trackCards(knowledgeResp)
    const kReason = detectRawReasoning(knowledgeResp.events)
    if (kReason.seen) record.raw_reasoning = mergeReasoning(record.raw_reasoning, kReason)
    if (!knowledgeResp.ok && knowledgeResp.httpStatus !== 200) {
      record.errors.push(`knowledge:${knowledgeResp.error}`)
    }

    if (resume?.resume_ticket) {
      const back = await chat({
        conversationId,
        message: '回到这道题',
        context: baseContext({
          tutor_session_id: sid,
          tutor_action: 'resume_goal',
          tutor_interaction: { ticket: resume.resume_ticket },
        }),
        label: 'resume',
      })
      trackCards(back)
      const backReason = detectRawReasoning(back.events)
      if (backReason.seen) record.raw_reasoning = mergeReasoning(record.raw_reasoning, backReason)
      if (!back.ok && back.httpStatus !== 200) record.errors.push(`resume:${back.error}`)
      const backChoice = back.cards.find((c) => c.card_type === 'socratic_step_choice')
      if (backChoice) choice = backChoice
      r = back
    } else {
      const kChoice = knowledgeResp.cards.find((c) => c.card_type === 'socratic_step_choice')
      if (kChoice) choice = kChoice
    }

    // 5) 至少作答一次首选卡（选项是“思路方向”，不是答案；第一项为引擎首选）。
    // 若作答后引擎继续发新选项，再答 1~2 次，直到 bridge/complete/degraded 出现，
    // 用于真实覆盖收束路径；全程只点首选项，不做题号特判。
    const answers = []
    if (choice && Array.isArray(choice.options) && choice.options.length) {
      let currentChoice = choice
      for (let round = 0; round < MAX_ANSWERS; round += 1) {
        const picked = currentChoice.options[0]
        const answerResp = await chat({
          conversationId,
          message: picked,
          context: baseContext({ tutor_session_id: sid, tutor_action: 'attempt' }),
          label: `answer-${round}`,
        })
        trackCards(answerResp)
        const answerReason = detectRawReasoning(answerResp.events)
        if (answerReason.seen) {
          record.raw_reasoning = mergeReasoning(record.raw_reasoning, answerReason)
        }
        answers.push({
          picked,
          http: answerResp.httpStatus,
          verdict: answerResp.meta?.verdict || null,
          cards: summarizeCards(answerResp.cards),
          tokens_tail: answerResp.tokens.slice(-3).map((t) => String(t.text || '').slice(0, 160)),
          error: answerResp.ok ? null : answerResp.error,
        })
        if (!answerResp.ok && answerResp.httpStatus !== 200) {
          record.errors.push(`answer_${round}:${answerResp.error}`)
        }
        if (
          seenCardTypes.has('socratic_bridge') ||
          seenCardTypes.has('socratic_complete') ||
          seenCardTypes.has('socratic_degraded') ||
          seenCardTypes.has('socratic_error')
        ) {
          break
        }
        const nextChoice = answerResp.cards.find((c) => c.card_type === 'socratic_step_choice')
        if (!nextChoice || !Array.isArray(nextChoice.options) || !nextChoice.options.length) break
        currentChoice = nextChoice
      }
      record.answer = answers[0]
      record.answers = answers
      record.bridge_seen = seenCardTypes.has('socratic_bridge')
      record.complete_seen = seenCardTypes.has('socratic_complete')
      record.degraded_seen = seenCardTypes.has('socratic_degraded') || seenCardTypes.has('socratic_error')
    } else {
      record.errors.push('answer:no_step_choice')
      record.bridge_seen = seenCardTypes.has('socratic_bridge')
      record.complete_seen = seenCardTypes.has('socratic_complete')
      record.degraded_seen = seenCardTypes.has('socratic_degraded') || seenCardTypes.has('socratic_error')
    }

    // 6) 真实 DB / 快照校验
    try {
      record.db_check = dbCheck(sid)
    } catch (err) {
      record.errors.push(`db_check:${String(err?.message || err).slice(0, 160)}`)
    }
    const finalSnap = await snapshot(sid)
    record.snapshot = finalSnap.data || record.snapshot
    record.elapsed_ms = now() - t0
    record.status = record.errors.length ? 'PARTIAL' : 'PASS'
  } catch (err) {
    record.errors.push(`exception:${String(err?.stack || err).slice(0, 400)}`)
    record.elapsed_ms = now() - t0
    record.status = 'FAIL'
  }
  return record
}

function mergeReasoning(a, b) {
  return {
    seen: Boolean(a?.seen || b?.seen),
    thinking_events: Number(a?.thinking_events || 0) + Number(b?.thinking_events || 0),
    hits: [...(a?.hits || []), ...(b?.hits || [])].slice(0, 5),
  }
}

// --------------------------------------------------------------------------- //
// 并发池 + 增量落盘
// --------------------------------------------------------------------------- //

async function writeResults(sources, results, meta) {
  const summary = {
    target_total: sources.all.length,
    eval_target: sources.eval.length,
    kb_target: sources.kb.length,
    completed: results.length,
    pass: results.filter((r) => r.status === 'PASS').length,
    partial: results.filter((r) => r.status === 'PARTIAL').length,
    fail: results.filter((r) => r.status === 'FAIL').length,
    eval_completed: results.filter((r) => r.source_type === 'eval').length,
    kb_completed: results.filter((r) => r.source_type === 'kb').length,
    tiers: Object.fromEntries(
      ['basic', 'medium', 'gaokao', 'contest', 'textbook'].map((tier) => [
        tier,
        results.filter((r) => r.tier === tier).length,
      ]),
    ),
    knowledge_actions: results.filter((r) => r.knowledge_action?.attempted).length,
    knowledge_with_citations: results.filter(
      (r) =>
        (r.knowledge_action?.qa?.citations || []).length > 0 ||
        (r.knowledge_action?.backtrack?.citations || []).length > 0,
    ).length,
    db_g4_ok: results.filter(
      (r) =>
        r.db_check?.found &&
        r.db_check?.has_g4_problem &&
        r.db_check?.has_g4_budget &&
        r.db_check?.has_g4_evidence,
    ).length,
    bridge_sessions: results.filter((r) => r.bridge_seen).length,
    complete_sessions: results.filter((r) => r.complete_seen).length,
    raw_reasoning_sessions: results.filter((r) => r.raw_reasoning?.seen).length,
    error_sessions: results.filter((r) => (r.errors || []).length > 0).length,
  }
  const payload = {
    generated_at: new Date().toISOString(),
    api: API,
    phone: PHONE,
    engine_expected: 'guided_v4',
    note:
      '题目来自 services/api/eval/problems_20.json（每 tier 前 3）与 DB chunks 教材切片（每片第 1 题）；' +
      'answer/check 仅写入 sources.json 供事后核对，未进入聊天请求。',
    ...meta,
    summary,
    results,
  }
  fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(payload, null, 2), 'utf8')
  return payload
}

async function main() {
  log(`batch start api=${API} phone=${PHONE} concurrency=${CONCURRENCY} out=${OUT}`)
  const sources = buildSources()
  fs.writeFileSync(path.join(OUT, 'sources.json'), JSON.stringify(sources, null, 2), 'utf8')
  log(`sources: eval=${sources.eval.length} kb=${sources.kb.length} total=${sources.all.length}`)

  let selected = sources.all
  if (ONLY) selected = selected.filter((s) => ONLY.has(s.source_id))
  if (LIMIT) selected = selected.slice(0, LIMIT)
  log(`selected: ${selected.length} (${selected.map((s) => s.source_id).join(', ')})`)

  await auth.login()
  const results = []
  let cursor = 0
  async function worker(workerId) {
    while (true) {
      const index = cursor
      cursor += 1
      if (index >= selected.length) return
      const source = selected[index]
      log(`worker${workerId} start ${source.source_id} (${index + 1}/${selected.length})`)
      const rec = await runOne(source)
      results.push(rec)
      log(
        `worker${workerId} done ${source.source_id} status=${rec.status} ` +
          `first_card=${rec.first_card} sid=${rec.session_id} elapsed=${rec.elapsed_ms}ms ` +
          `errors=${rec.errors.length}`,
      )
      await writeResults(sources, results, { running: true, started_at: t0Batch })
    }
  }

  const t0Batch = new Date().toISOString()
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, selected.length) }, (_, i) => worker(i + 1)))
  const payload = await writeResults(sources, results, { running: false, started_at: t0Batch, finished_at: new Date().toISOString() })
  log(`batch finished: ${JSON.stringify(payload.summary)}`)
}

main().catch((err) => {
  log(`fatal: ${String(err?.stack || err)}`)
  process.exit(1)
})
