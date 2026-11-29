/**
 * Task 12（R2）：前端工具事件与 socratic 兼容。
 *
 * 覆盖学生 Agent 新引擎下发的 tool_call / tool_result / plan 事件归约，
 * 以及 `meta.skill="student_agent"` 消息仍渲染既有 socratic 交互卡（兼容判定放宽）。
 *
 * 事件/信封形状逐字取自后端 gateway/agent_router.py Task 11：
 * - SSE tool_call  data: {tool_call_id,name,args_summary,status:"started"}
 * - SSE tool_result data: {tool_call_id,status,summary,object_ref?}
 * - SSE plan       data: {steps:[{tool,intent,status}]}
 * - envelope block {type:"tool", tool_event:"tool_call"|"tool_result", data:{...}}
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import MessageBubble from '@/components/chat/MessageBubble.vue'
import SocraticInteractionCard from '@/components/chat/SocraticInteractionCard.vue'
import { applySseEvent, fromHistory, newAssistantMsg } from '@/components/chat/messageModel'

const wrappers: Array<{ unmount: () => void }> = []
function track<T extends { unmount: () => void }>(w: T): T {
  wrappers.push(w)
  return w
}
afterEach(() => {
  for (const w of wrappers.splice(0)) {
    try { w.unmount() } catch { /* already gone */ }
  }
  document.body.innerHTML = ''
})

describe('applySseEvent · 工具事件归约', () => {
  it('tool_call 到达后 msg.toolCalls 长度为 1 且字段完整', () => {
    const msg: any = newAssistantMsg('cm-tool-1')
    applySseEvent(msg, 'tool_call', {
      tool_call_id: 'call_1',
      name: 'knowledge.retrieve',
      args_summary: '检索“二次函数顶点”',
      status: 'started',
    })
    expect(msg.toolCalls).toHaveLength(1)
    expect(msg.toolCalls[0]).toMatchObject({
      id: 'call_1',
      name: 'knowledge.retrieve',
      status: 'started',
      argsSummary: '检索“二次函数顶点”',
    })
  })

  it('tool_result 按 tool_call_id 更新已有条目状态与摘要', () => {
    const msg: any = newAssistantMsg('cm-tool-2')
    applySseEvent(msg, 'tool_call', { tool_call_id: 'call_2', name: 'problem.inspect', args_summary: '读题', status: 'started' })
    applySseEvent(msg, 'tool_result', { tool_call_id: 'call_2', status: 'completed', summary: '已识别 3 个条件' })

    expect(msg.toolCalls).toHaveLength(1)
    expect(msg.toolCalls[0]).toMatchObject({
      id: 'call_2',
      name: 'problem.inspect',
      status: 'completed',
      argsSummary: '读题',
      summary: '已识别 3 个条件',
    })
  })

  it('tool_result 无对应 tool_call 时安全新建一条', () => {
    const msg: any = newAssistantMsg('cm-tool-3')
    applySseEvent(msg, 'tool_result', { tool_call_id: 'call_3', status: 'failed', summary: '超时' })
    expect(msg.toolCalls).toHaveLength(1)
    expect(msg.toolCalls[0]).toMatchObject({ id: 'call_3', status: 'failed', summary: '超时' })
  })

  it('plan 事件把每个 step 累计为一条工具进度', () => {
    const msg: any = newAssistantMsg('cm-plan')
    applySseEvent(msg, 'plan', {
      steps: [
        { tool: 'knowledge.retrieve', intent: '检索教材', status: 'running' },
        { tool: 'tutor.start', intent: '开始引导', status: 'pending' },
      ],
    })
    expect(msg.toolCalls).toHaveLength(2)
    expect(msg.toolCalls[0]).toMatchObject({ name: 'knowledge.retrieve', argsSummary: '检索教材', status: 'running' })
    expect(msg.toolCalls[1]).toMatchObject({ name: 'tutor.start', status: 'pending' })
  })

  it('未知事件不抛错也不改变既有状态（向前兼容铁律）', () => {
    const msg: any = newAssistantMsg('cm-unknown')
    expect(() => applySseEvent(msg, 'mystery_event', { foo: 'bar' })).not.toThrow()
    expect(msg.toolCalls).toEqual([])
    expect(msg.status).toBe('streaming')
  })
})

describe('fromHistory · tool block 归约', () => {
  it('envelope type="tool" 块还原到 msg.toolCalls（不落入 unknownBlocks）', () => {
    const msg: any = fromHistory({
      id: 'm1',
      role: 'assistant',
      envelope: {
        msg_id: 'm1',
        meta: { skill: 'student_agent' },
        blocks: [
          { type: 'markdown', content: '我正在查资料并引导你。' },
          { type: 'tool', tool_event: 'tool_call', data: { tool_call_id: 'call_h1', name: 'knowledge.retrieve', args_summary: '检索', status: 'started' } },
          { type: 'tool', tool_event: 'tool_result', data: { tool_call_id: 'call_h1', status: 'completed', summary: '命中 2 条' } },
        ],
      },
    })
    expect(msg.skill).toBe('student_agent')
    expect(msg.toolCalls).toHaveLength(1)
    expect(msg.toolCalls[0]).toMatchObject({
      id: 'call_h1',
      name: 'knowledge.retrieve',
      status: 'completed',
      argsSummary: '检索',
      summary: '命中 2 条',
    })
    expect(msg.unknownBlocks).toHaveLength(0)
  })
})

describe('MessageBubble · student_agent 仍渲染 socratic 交互卡（R2）', () => {
  const envelopeCard = {
    card_type: 'socratic_interaction',
    session_id: 'sess-3',
    step_no: 3,
    interaction_id: 'ix_01J8TEST',
    form: 'assemble',
    move: 'elicit',
    stage: 'guiding',
    prompt_lead: '把这一步的变形拼出来',
    spec: { seed_latex: '2x - 3 = 7', slots: [{ id: 's1', kind: 'expr' }], palette: [], structure_hint: '等式两边同时 +3' },
    allow_text_fallback: true,
    allow_skip: true,
    skip_label: '不知道怎么拼',
    interaction_reason: 'guiding×elicit×T1×algebra→assemble[R9]',
  }

  it('skill=student_agent 的消息按 socratic 兼容渲染交互卡与求助入口', () => {
    const msg: any = newAssistantMsg('cm-agent')
    msg.status = 'done'
    msg.skill = 'student_agent'
    applySseEvent(msg, 'card', { ...envelopeCard })

    const w = track(mount(MessageBubble, { props: { msg } }))
    // 兼容判定放宽：is-socratic 生效 + 交互卡真实渲染 + 引导求助入口存在
    expect(w.find('.is-socratic').exists()).toBe(true)
    expect(w.findComponent(SocraticInteractionCard).exists()).toBe(true)
    expect(w.text()).toContain('来点提示')
  })

  it('socratic_solver 旧消息行为不变（回归保护）', () => {
    const msg: any = newAssistantMsg('cm-old')
    msg.status = 'done'
    msg.skill = 'socratic_solver'
    applySseEvent(msg, 'card', { ...envelopeCard })

    const w = track(mount(MessageBubble, { props: { msg } }))
    expect(w.find('.is-socratic').exists()).toBe(true)
    expect(w.findComponent(SocraticInteractionCard).exists()).toBe(true)
  })
})
