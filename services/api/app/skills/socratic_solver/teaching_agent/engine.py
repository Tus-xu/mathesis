"""teaching_agent_v1 回合引擎与 SSE（Task 6）。

单回合链路::

    build_messages → executor._chat(scene="socratic_ta_turn")
    → parse/validate（失败降温重试一次；仍失败只发 FALLBACK_TEXT）
    → 工具循环（≤2 个工具，追加真实结果后再调用一次模型）
    → 披露守卫 → token / figure / socratic_interaction / socratic_step_choice /
      socratic_knowledge / socratic_complete

教学纪律（对应设计 §5.2/§5.4/§5.5/§5.6）：
- 不默认发选择题：只有模型明确请求 ``choice`` 才生成 ``socratic_step_choice``；
  正确 ids 只进 ``st["pending_interaction"]["private"]``，卡片永不下发。
- 任何 wrong 都不自动知识回溯，也不发“回到这道题”恢复卡；错因反馈由模型给出。
- 学生插问不改变 ``pending_interaction``；只有真实作答/新卡才替换它。
- 完成只认 ``state.evaluate_finish``：模型 ``finish_proposal`` 只是提议，无学生
  证据/讲授记录时忽略并追加“还差……”提示，绝不伪造 complete。
- 状态经 ``executor._write_plan_merge`` 原子写入 ``plan["ta"]``，随后
  ``_set_plan_committed`` + ``ctx.db.commit()``。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import structlog

from .. import interactions
from ..ix_judge import strip_private
from . import contracts, prompts
from .context import append_turn_summary, build_messages
from .disclosure import guard_visible_text
from .judge import apply_assessment, judge_free_text, judge_interaction
from .knowledge_card import build_card as build_knowledge_card
from .state import (
    ENGINE,
    evaluate_finish,
    load_state,
    mark_revealed,
    new_state,
    persist_payload,
    seed_milestones,
)
from .tools import execute_tool

logger = structlog.get_logger(__name__)

ALLOWED_FORMS = frozenset(interactions.ALL_FORMS)
_TURN_SCENE = "socratic_ta_turn"
_TURN_TEMPERATURE = 0.35
_TURN_MAX_TOKENS = 900
_RETRY_TEMPERATURE = 0.1

# 公开 spec 中必须剔除的私有判答键（选择题 correct ids / 填空答案 / 评分 rubric 等）。
_PRIVATE_SPEC_KEYS = frozenset(
    {
        "private",
        "correct",
        "correct_ids",
        "correct_id",
        "correct_index",
        "_correct",
        "expected",
        "answer",
        "answers",
        "solution",
        "final_answer",
        "rubric",
    }
)

_PARTIAL_HINT = "还差一些关键结论还没有由你独立写出，我们把它们逐个补上。"


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _has_fact_claim(output: contracts.TurnOutput) -> bool:
    """模型评估是否提出了可被事实判答的事实结论（策略不算）。"""
    return any(
        _text(item.claim) and _text(item.kind) == "fact"
        for item in (output.assessment.evidence or [])
    )


def _has_evidence_claim(output: contracts.TurnOutput) -> bool:
    return any(_text(item.claim) for item in (output.assessment.evidence or []))


def is_ta_session(session: Any) -> bool:
    """会话是否由 teaching_agent_v1 接管（只认 ``plan["engine"]``）。"""
    return _text((getattr(session, "plan", None) or {}).get("engine")) == ENGINE


def initial_plan_payload(question: str, image_sha: str | None = None) -> dict:
    """新会话 plan 初始化载荷：引擎标记 + 完整 ``ta`` 状态（不生成教学步骤）。"""
    from ..guided_v4.engine import extract_sub_questions  # noqa: PLC0415 - 复用现有拆题

    sub_questions = extract_sub_questions(question or "")
    st = new_state(question or "", image_sha=image_sha, sub_questions=sub_questions)
    return persist_payload(st)


def _token(text: str) -> dict:
    return {"type": "token", "data": {"text": text}}


def _card(card: dict) -> dict:
    return {"type": "card", "data": card}


def _material_chat(executor: Any, ctx: Any):
    """把 executor._chat 绑定 ctx，适配 ``chat_fn(messages, *, ...)`` 契约。"""

    async def _fn(
        messages: list[dict],
        *,
        temperature: float,
        max_tokens: int,
        thinking: bool,
        scene: str,
    ) -> str | None:
        return await executor._chat(
            ctx,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            scene=scene,
        )

    return _fn


def _output_payload(output: contracts.TurnOutput) -> dict:
    """TurnOutput → JSON 可序列化 dict（仅用于工具回填的 assistant 消息）。"""
    assessment = output.assessment
    interaction = output.interaction
    return {
        "reply_md": output.reply_md,
        "assessment": {
            "status": assessment.status,
            "observed": assessment.observed,
            "evidence": [
                {"claim": item.claim, "kind": item.kind, "confidence": item.confidence}
                for item in assessment.evidence
            ],
        },
        "focus": output.focus,
        "active_method": output.active_method,
        "milestone_updates": list(output.milestone_updates),
        "interaction": (
            {
                "form": interaction.form,
                "prompt": interaction.prompt,
                "spec": interaction.spec,
                "allow_text_fallback": interaction.allow_text_fallback,
            }
            if interaction is not None
            else None
        ),
        "tool_requests": [
            {"name": request.name, "args": request.args} for request in output.tool_requests
        ],
        "knowledge_request": output.knowledge_request,
        "figure_request": output.figure_request,
        "finish_proposal": output.finish_proposal,
    }


async def _attempt_turn(
    executor: Any, ctx: Any, messages: list[dict], *, temperature: float
) -> contracts.TurnOutput | None:
    try:
        raw = await executor._chat(
            ctx,
            messages,
            temperature=temperature,
            max_tokens=_TURN_MAX_TOKENS,
            thinking=False,
            scene=_TURN_SCENE,
        )
    except Exception as exc:  # noqa: BLE001 - LLM 故障走重试/安全兜底
        logger.warning("teaching_agent.turn_chat_failed", error=str(exc)[:200])
        return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    output = contracts.parse_turn_output(raw)
    if output is None:
        return None
    output, _reason = contracts.validate_turn_output(output, ALLOWED_FORMS)
    return output


async def _generate_turn(
    executor: Any, ctx: Any, messages: list[dict]
) -> contracts.TurnOutput | None:
    """解析失败重试一次（降温 0.1）；仍失败返回 None（引擎只发安全文本）。"""
    output = await _attempt_turn(executor, ctx, messages, temperature=_TURN_TEMPERATURE)
    if output is not None:
        return output
    retry_messages = [
        *messages,
        {
            "role": "user",
            "content": (
                "上一轮输出未通过回合协议校验。请严格输出单个 JSON 对象："
                "reply_md 必填且非空，assessment.status 合法，interaction.form 在目录内，"
                "tool_requests 不超过 2 条。不要输出代码围栏或额外解释。"
            ),
        },
    ]
    return await _attempt_turn(executor, ctx, retry_messages, temperature=_RETRY_TEMPERATURE)


async def _run_tools(
    executor: Any,
    session: Any,
    ctx: Any,
    st: dict,
    plan: dict,
    output: contracts.TurnOutput,
) -> tuple[list[dict], list[dict]]:
    """执行最多 2 个工具请求；返回 ``(results, figure_payloads)``。"""
    results: list[dict] = []
    figures: list[dict] = []
    chat_fn = _material_chat(executor, ctx)
    for request in output.tool_requests[:2]:
        try:
            result = await execute_tool(
                request.name,
                request.args,
                ctx=ctx,
                session=session,
                st=st,
                plan=plan,
                chat_fn=chat_fn,
            )
        except Exception as exc:  # noqa: BLE001 - 工具失败必须诚实降级，不中断回合
            logger.warning("teaching_agent.tool_failed", tool=request.name, error=str(exc)[:200])
            result = {
                "ok": False,
                "tool": request.name,
                "result": None,
                "reason": "tool_failed",
            }
        results.append(result)
        st["budget"]["tool_calls"] = int(st["budget"].get("tool_calls") or 0) + 1
        if (
            result.get("ok")
            and result.get("tool") == "make_figure"
            and isinstance(result.get("result"), dict)
        ):
            figures.append(result["result"])
    return results, figures


def _tool_messages(
    messages: list[dict], output: contracts.TurnOutput, results: list[dict]
) -> list[dict]:
    return [
        *messages,
        {
            "role": "assistant",
            "content": json.dumps(_output_payload(output), ensure_ascii=False, default=str),
        },
        {
            "role": "user",
            "content": (
                "工具执行结果（服务端注入，必须诚实使用；失败/unknown 时在 reply_md 中说明降级，"
                "不得伪造成功或引用）：\n" + json.dumps(results, ensure_ascii=False, default=str)
            ),
        },
    ]


def _public_spec(value: Any) -> Any:
    """递归剔除私有判答键与 ``_`` 前缀键，只保留可下发前端的 spec。"""
    if isinstance(value, dict):
        return {
            key: _public_spec(item)
            for key, item in value.items()
            if not str(key).startswith("_") and str(key) not in _PRIVATE_SPEC_KEYS
        }
    if isinstance(value, list):
        return [_public_spec(item) for item in value]
    return value


def _choice_texts(spec: dict) -> list[str]:
    options = spec.get("options")
    if not isinstance(options, list):
        return []
    texts: list[str] = []
    for option in options:
        if isinstance(option, dict):
            text = _text(option.get("text")) or _text(option.get("label"))
            if text:
                texts.append(text)
        elif isinstance(option, str) and option.strip():
            texts.append(option.strip())
    return texts


def _pending_from(interaction: contracts.InteractionProposal) -> dict:
    form = _text(interaction.form)
    spec = dict(interaction.spec or {})
    public = strip_private(_public_spec(spec))
    private = dict(spec)
    private["interaction_id"] = f"ta_{uuid.uuid4().hex[:12]}"
    return {
        "form": form,
        "prompt": _text(interaction.prompt),
        "spec": public if isinstance(public, dict) else {},
        "allow_text_fallback": bool(interaction.allow_text_fallback),
        "private": private,
    }


def _interaction_card(session: Any, st: dict, pending: dict) -> dict:
    form = _text(pending.get("form"))
    private = pending.get("private") if isinstance(pending.get("private"), dict) else {}
    if form == "choice":
        spec = pending.get("spec") if isinstance(pending.get("spec"), dict) else {}
        return {
            "card_type": "socratic_step_choice",
            "session_id": str(session.id),
            "engine": ENGINE,
            "lead": _text(pending.get("prompt")) or "选一个方向，或直接打字说你的想法",
            "options": _choice_texts(spec),
        }
    return {
        "card_type": "socratic_interaction",
        "session_id": str(session.id),
        "engine": ENGINE,
        "step_no": int((st.get("budget") or {}).get("turns") or 0),
        "interaction_id": _text(private.get("interaction_id")),
        "form": form,
        "prompt_lead": _text(pending.get("prompt")) or "写下你的这一步",
        "spec": pending.get("spec") if isinstance(pending.get("spec"), dict) else {},
        "allow_text_fallback": bool(pending.get("allow_text_fallback", True)),
    }


def _complete_card(session: Any, st: dict, plan: dict, gate: dict, *, reason: str) -> dict:
    disclosed = _text(gate.get("status")) == "revealed"
    milestones = [
        {
            "id": item.get("id"),
            "label": item.get("label"),
            "status": item.get("status"),
            "assistance": item.get("assistance"),
        }
        for item in (st.get("milestones") or [])
        if isinstance(item, dict)
    ]
    return {
        "card_type": "socratic_complete",
        "session_id": str(session.id),
        "engine": ENGINE,
        "completed": bool(gate.get("allowed")),
        "status": _text(gate.get("status")) or "partial",
        "reason": reason,
        "final_answer": _text(plan.get("final_answer")) if disclosed else "",
        "milestones": milestones,
        # 只给公开状态，不带 required_facts 原文（可能是后续答案）。
        "pending_goals": [
            {"id": item["id"], "label": item["label"]}
            for item in milestones
            if item.get("status") != "done" and item.get("assistance") != "revealed"
        ],
    }


def _submitted_interaction(
    st: dict, message: str, tutor_action: str | None, tutor_interaction: dict | None
) -> tuple[dict | None, bool]:
    """解析本轮是否为结构化交互提交；返回 ``(judge_result, submitted)``。"""
    pending = st.get("pending_interaction")
    pending = pending if isinstance(pending, dict) else None
    if _text(tutor_action) == "interact":
        ix = tutor_interaction if isinstance(tutor_interaction, dict) else {}
        form = _text(pending.get("form")) if pending else ""
        form = form or _text(ix.get("form"))
        private = (
            pending.get("private") if pending and isinstance(pending.get("private"), dict) else {}
        )
        pending_ix_id = _text(private.get("interaction_id"))
        submitted_ix_id = _text(ix.get("interaction_id"))
        if pending_ix_id and submitted_ix_id and pending_ix_id != submitted_ix_id:
            # 防伪失败（过期/伪造卡片）→ 按普通文本处理，不误判、不撤销当前卡。
            return None, False
        payload = ix.get("payload") if isinstance(ix.get("payload"), dict) else {}
        judge_result = judge_interaction(form, private, payload)
        judge_result["source"] = "interaction"
        return judge_result, True
    if pending and _text(pending.get("form")) == "choice" and message:
        private = pending.get("private") if isinstance(pending.get("private"), dict) else {}
        candidate = judge_interaction("choice", private, {"text": message})
        if candidate.get("verdict") != "unknown":
            candidate["source"] = "interaction"
            return candidate, True
    return None, False


def _apply_finish(st: dict, message_id: str, finish: dict | None) -> tuple[dict | None, str]:
    """处理模型 finish 提议；返回 ``(complete_card_gate, 追加文本)``。

    只有 ``state.evaluate_finish`` 允许 complete 才算完成；revealed 只结束会话，
    不等于掌握。
    """
    if not isinstance(finish, dict):
        return None, ""
    status = _text(finish.get("status"))
    if status == "revealed":
        milestone_ids = [
            _text(item.get("id"))
            for item in (st.get("milestones") or [])
            if isinstance(item, dict) and _text(item.get("id"))
        ]
        mark_revealed(st, milestone_ids, message_id)
        st["status"] = "revealed"
        return evaluate_finish(st), ""
    if status == "complete":
        gate = evaluate_finish(st)
        if gate.get("allowed"):
            for milestone in st.get("milestones") or []:
                if isinstance(milestone, dict) and milestone.get("assistance") != "revealed":
                    milestone["status"] = "done"
            st["status"] = "complete"
            return gate, ""
        if _text(gate.get("status")) == "revealed":
            return gate, ""
        return None, _PARTIAL_HINT
    return None, ""


async def _persist_ta(executor: Any, session: Any, ctx: Any, st: dict, plan: dict) -> None:
    payload = persist_payload(st)
    with ctx.db.no_autoflush:
        await executor._write_plan_merge(ctx.db, session.id, payload)
    executor._set_plan_committed(session, {**(session.plan or plan or {}), **payload})
    await ctx.db.commit()


async def _seed_milestones_before_turn(executor: Any, ctx: Any, st: dict, plan: dict) -> None:
    """参考解就绪后、回合前播种一次里程碑。

    首回合不等待后台求解（steps 未就绪直接跳过）；播种失败保持未播种，
    完成闸门会拒绝 ``complete``，绝不伪造可完成状态。
    """
    if int((st.get("budget") or {}).get("turns") or 0) < 1:
        return
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        return
    try:
        seeded = await seed_milestones(st, plan, chat_fn=_material_chat(executor, ctx))
    except Exception as exc:  # noqa: BLE001 - 播种失败不阻塞教学回合
        logger.warning("teaching_agent.seed_milestones_failed", error=str(exc)[:200])
        return
    if seeded:
        logger.info(
            "teaching_agent.milestones_seeded",
            count=len([m for m in (st.get("milestones") or []) if isinstance(m, dict)]),
        )


async def _turn_events(
    executor: Any,
    session: Any,
    ctx: Any,
    st: dict,
    plan: dict,
    *,
    student_message: str,
    message_id: str,
    judge_result: dict | None,
    record_student: bool,
) -> AsyncGenerator[dict, None]:
    context_plan = {**(plan or {}), "ta": st}
    await _seed_milestones_before_turn(executor, ctx, st, context_plan)
    messages = build_messages(
        st, context_plan, student_message=student_message, judge_result=judge_result
    )
    output = await _generate_turn(executor, ctx, messages)

    figures: list[dict] = []
    if output is not None and output.tool_requests:
        results, figures = await _run_tools(executor, session, ctx, st, context_plan, output)
        output = await _generate_turn(executor, ctx, _tool_messages(messages, output, results))

    if output is None:
        reply = prompts.FALLBACK_TEXT
        st["budget"]["turns"] = int(st["budget"].get("turns") or 0) + 1
        append_turn_summary(
            st,
            student=student_message if record_student else "",
            tutor=reply,
        )
        await _persist_ta(executor, session, ctx, st, plan)
        yield _token(reply)
        return

    # 服务端判答：
    # - 交互提交已由 judge_interaction 判定；
    # - 自由文本只在模型评估包含事实结论（kind=fact）时才做事实判答；
    # - 纯策略（如“先展开 sin2x”）绝不能按当前焦点的事实标准判错——模型认可
    #   该策略即记为 valid strategy 证据，避免复刻 V4“合法路线被判错”的缺陷。
    effective_judge = judge_result
    if (
        effective_judge is None
        and record_student
        and student_message
        and _text(output.assessment.status) == "attempt"
    ):
        if _has_fact_claim(output):
            try:
                effective_judge = await judge_free_text(
                    student_message,
                    focus=_text(st.get("focus")),
                    plan=context_plan,
                    chat_fn=_material_chat(executor, ctx),
                )
            except Exception as exc:  # noqa: BLE001 - 判答失败不得中断回合
                logger.warning("teaching_agent.free_text_judge_failed", error=str(exc)[:200])
                effective_judge = None
        elif _has_evidence_claim(output):
            effective_judge = {
                "verdict": "valid",
                "feedback": "",
                "evidence": [],
                "misconception": None,
                "via": "model_strategy",
                "source": "model",
            }

    try:
        apply_assessment(
            st,
            message_id=message_id,
            assessment=output,
            judge_result=effective_judge,
        )
    except Exception as exc:  # noqa: BLE001 - 证据写回失败不伪造成功
        logger.warning("teaching_agent.apply_assessment_failed", error=str(exc)[:200])

    if _text(output.focus):
        st["focus"] = _text(output.focus)
    if _text(output.active_method):
        st["active_method"] = _text(output.active_method)

    # finish 先处理：学生明确查看解答（revealed）时，后续披露守卫不应再拦截终答；
    # 完成提议被闸门拒绝时把“还差……”拼进同一条回复。
    finish_gate, finish_text = _apply_finish(st, message_id, output.finish_proposal)
    reply, _blocked = guard_visible_text(output.reply_md, st=st, plan=context_plan)
    if finish_text:
        reply = f"{reply.rstrip()}\n\n{finish_text}" if reply.strip() else finish_text

    st["budget"]["turns"] = int(st["budget"].get("turns") or 0) + 1
    append_turn_summary(st, student=student_message if record_student else "", tutor=reply)

    # 交互卡：只有模型明确请求时才发；choice 单独用 socratic_step_choice。
    interaction = output.interaction
    pending_card: dict | None = None
    if interaction is not None:
        pending = _pending_from(interaction)
        st["pending_interaction"] = pending
        pending_card = _interaction_card(session, st, pending)
    else:
        submitted = _text((effective_judge or {}).get("source")) == "interaction"
        if submitted or _text(output.assessment.status) == "attempt":
            st["pending_interaction"] = None

    complete_card: dict | None = None
    if finish_gate is not None:
        complete_card = _complete_card(
            session,
            st,
            context_plan,
            finish_gate,
            reason=_text((output.finish_proposal or {}).get("reason")) or "gate",
        )
        if finish_gate.get("allowed"):
            if hasattr(session, "status"):
                session.status = "completed"
            if hasattr(session, "completed_at"):
                from datetime import UTC, datetime

                session.completed_at = datetime.now(UTC)

    # 先持久化再下发：客户端流式中途断连时，本轮证据/预算/待作答卡仍可恢复。
    await _persist_ta(executor, session, ctx, st, plan)
    yield _token(reply)

    # 图形：figure_request 与工具 make_figure 统一走工具的渲染结果。
    figure_request = output.figure_request
    if isinstance(figure_request, dict) and figure_request:
        args = {
            "type": figure_request.get("type"),
            "params": (
                figure_request.get("params")
                if isinstance(figure_request.get("params"), dict)
                else {}
            ),
            "caption": _text(figure_request.get("caption")),
        }
        try:
            figure_result = await execute_tool(
                "make_figure",
                args,
                ctx=ctx,
                session=session,
                st=st,
                plan=context_plan,
                chat_fn=_material_chat(executor, ctx),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("teaching_agent.figure_request_failed", error=str(exc)[:200])
            figure_result = {"ok": False}
        if figure_result.get("ok") and isinstance(figure_result.get("result"), dict):
            figures.append(figure_result["result"])
    for figure in figures:
        yield {"type": "figure", "data": figure}

    knowledge_request = output.knowledge_request
    if isinstance(knowledge_request, dict) and knowledge_request:
        try:
            card = await build_knowledge_card(
                ctx, st, knowledge_request, _material_chat(executor, ctx)
            )
        except Exception as exc:  # noqa: BLE001 - 无内容就不发卡，绝不发明引用
            logger.warning("teaching_agent.knowledge_card_failed", error=str(exc)[:200])
            card = None
        if isinstance(card, dict) and _text(card.get("body_md")):
            card.setdefault("card_type", "socratic_knowledge")
            card["session_id"] = str(session.id)
            yield _card(card)

    if pending_card is not None:
        yield _card(pending_card)
    if complete_card is not None:
        yield _card(complete_card)


async def enter_guided(
    executor: Any, session: Any, ctx: Any, meta: dict
) -> AsyncGenerator[dict, None]:
    """TA 新会话的第一个教学回合：直接进入数学，不复述、不圈画、不默认选择题。"""
    plan = getattr(session, "plan", None) or {}
    st = load_state(plan)
    if not _text((st.get("problem") or {}).get("text")):
        st = new_state(_text(getattr(session, "question_text", "")))
    async for event in _turn_events(
        executor,
        session,
        ctx,
        st,
        plan,
        student_message="（新会话开始：请直接开始引导这道题，不要复述题目，也不要圈画。）",
        message_id=f"enter-{getattr(session, 'id', '')}",
        judge_result=None,
        record_student=False,
    ):
        yield event
    meta.update(
        {
            "engine": ENGINE,
            "session_id": str(getattr(session, "id", "")),
            "turn": int((st.get("budget") or {}).get("turns") or 0),
        }
    )


async def handle_message(
    executor: Any,
    session: Any,
    message: str,
    tutor_action: str | None,
    ctx: Any,
    meta: dict,
    *,
    tutor_interaction: dict | None = None,
    client_msg_id: str | None = None,
    attachment_text: str = "",
    image_file_ids: list[str] | None = None,
) -> AsyncGenerator[dict, None]:
    """学生消息统一入口（作答 / 提问 / 插话 / 交互提交都走这里）。"""
    plan = getattr(session, "plan", None) or {}
    st = load_state(plan)
    if not _text((st.get("problem") or {}).get("text")):
        st = new_state(_text(getattr(session, "question_text", "")))

    message_text = _text(message) or _text(attachment_text)
    message_id = (
        _text(client_msg_id)
        or _text(getattr(ctx, "message_id", ""))
        or f"ta-turn-{int((st.get('budget') or {}).get('turns') or 0) + 1}"
    )

    judge_result, _submitted = _submitted_interaction(
        st, message_text, tutor_action, tutor_interaction
    )
    async for event in _turn_events(
        executor,
        session,
        ctx,
        st,
        plan,
        student_message=message_text,
        message_id=message_id,
        judge_result=judge_result,
        record_student=True,
    ):
        yield event
    meta.update(
        {
            "engine": ENGINE,
            "session_id": str(getattr(session, "id", "")),
            "turn": int((st.get("budget") or {}).get("turns") or 0),
        }
    )


__all__ = ["ENGINE", "enter_guided", "handle_message", "initial_plan_payload", "is_ta_session"]
