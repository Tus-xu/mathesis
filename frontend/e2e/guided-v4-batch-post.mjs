// guided-v4 批量回归的事后数学核对（不注入引擎）。
// 读取 batch/results.json 与 sources.json，查 DB 的 plan.final_answer / verified，
// 与 sources.json 中的 answer 并排记录，供人工/后续脚本核对；不做等价性判定。
//
// 用法：node frontend/e2e/guided-v4-batch-post.mjs

import fs from 'node:fs'
import path from 'node:path'
import { execFileSync } from 'node:child_process'

const OUT = process.env.OUTDIR || 'D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/batch'
const DB = process.env.DB || 'math_arena_t03'
const CONTAINER = process.env.PG_CONTAINER || 'zxsy-postgres'

const resultsPath = path.join(OUT, 'results.json')
const sourcesPath = path.join(OUT, 'sources.json')
const results = JSON.parse(fs.readFileSync(resultsPath, 'utf8'))
const sources = JSON.parse(fs.readFileSync(sourcesPath, 'utf8'))
const byId = new Map(sources.all.map((s) => [s.source_id, s]))

function psql(sql) {
  return execFileSync(
    'docker',
    ['exec', CONTAINER, 'psql', '-U', 'postgres', '-d', DB, '-At', '-F', '|', '-c', sql],
    { encoding: 'utf8', timeout: 30000 },
  ).trim()
}

const mathRows = []
for (const r of results.results) {
  if (!r.session_id) continue
  const safe = String(r.session_id).replace(/[^0-9a-fA-F-]/g, '')
  const raw = psql(
    `select json_build_object(` +
      `'final_answer', coalesce(plan->>'final_answer',''), ` +
      `'verified', coalesce(plan->>'verified',''), ` +
      `'job_status', coalesce(plan->'g4_job'->>'status',''), ` +
      `'belief_status', coalesce(plan->'g4_belief'->>'status',''), ` +
      `'problem_text', coalesce(plan->'g4_problem'->>'text','')` +
      `)::text from tutor_sessions where id='${safe}' limit 1`,
  )
  let dbRow = {}
  try {
    dbRow = JSON.parse(raw || '{}')
  } catch {
    dbRow = {}
  }
  const finalAnswer = dbRow.final_answer || ''
  const verified = dbRow.verified || ''
  const jobStatus = dbRow.job_status || ''
  const beliefStatus = dbRow.belief_status || ''
  const problemText = dbRow.problem_text || ''
  r.db_check = {
    ...(r.db_check || {}),
    final_answer: finalAnswer || null,
    verified: verified === 'true' || verified === 't',
    g4_job_status: jobStatus || null,
    g4_belief_status: beliefStatus || null,
    problem_text_head: (problemText || r.db_check?.problem_text_head || '').slice(0, 160),
  }
  const src = byId.get(r.source_id) || {}
  mathRows.push({
    source_id: r.source_id,
    source_type: r.source_type,
    tier: r.tier,
    question: r.question,
    source_answer: r.source_type === 'eval' ? src.answer ?? null : null,
    source_check: r.source_type === 'eval' ? src.check ?? null : null,
    ground_truth: r.source_type === 'kb' ? null : undefined,
    engine_final_answer: finalAnswer || null,
    engine_verified: verified === 'true' || verified === 't',
    g4_job_status: jobStatus || null,
    g4_belief_status: beliefStatus || null,
    note: 'answer 仅用于事后数学核对，未进入引擎；本文件不做等价性自动判定。',
  })
}

const finalAnswerCount = mathRows.filter((m) => m.engine_final_answer).length
results.summary = {
  ...results.summary,
  db_final_answer_present: finalAnswerCount,
}
results.math_check_file = 'math-check.json'
fs.writeFileSync(resultsPath, JSON.stringify(results, null, 2), 'utf8')
fs.writeFileSync(
  path.join(OUT, 'math-check.json'),
  JSON.stringify(
    {
      generated_at: new Date().toISOString(),
      total: mathRows.length,
      engine_final_answer_present: finalAnswerCount,
      rows: mathRows,
    },
    null,
    2,
  ),
  'utf8',
)
console.log(
  JSON.stringify(
    { total: mathRows.length, engine_final_answer_present: finalAnswerCount },
    null,
    2,
  ),
)
