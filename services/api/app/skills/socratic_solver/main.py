"""socratic_solver skill — 学生端引导式解题统一入口。

路由（2026-11-30 起）：
- **新会话唯一默认**：``TEACHING_AGENT_ENABLED=1`` → ``plan.engine=teaching_agent_v1``，
  进入 ``teaching_agent/`` 的 prompt-first 教学引擎。新功能只允许加在这里。
- **旧会话兼容**：``plan.engine=guided_v4`` 的会话继续走 ``guided_v4/``；
  没有 engine 标记的历史会话继续走本文下方 V2/V3 policy。
- **LEGACY COMPAT ONLY**：``GUIDED_ENGINE_V4=1`` 只在 TA 关闭时用于显式回归/兼容，
  禁止作为新产品路线依赖。详见 ``docs/architecture/GUIDED-SOLVING-ROUTES.md``。

历史架构（仅供理解旧会话）：
1. draft：先查题库（RAG best-effort），命中的标准解析作为已验证底稿注入 solver。
2. solver：LLM 单路流式解题，支持 TIR 工具集成推理——算不动的步骤输出代码块，
   SymPy 沙箱执行后回填续解；截断续写 + 思考闩锁 + 解析重试，失败诚实降级。
3. verify：成稿即采信（单路深度推理），可信度由 prompt 纪律 + TIR 保障。
4. guide：参考解只作为隐藏上下文落 tutor_sessions.plan；V2/V3 policy 是旧会话的
   确定性策略层，不得再新增能力。
5. 防泄题：所有发给学生的引导/提示文本逐句经 find_leak 程序检查（滑窗），
   命中 → 严指令重生成一次 → 仍命中 → 零泄露兜底模板；复读闸门同构。
6. 学情接线：旧链路每步判答经 _update_mastery(weight) 写掌握度；TA 链路由
   teaching_agent/judge.py + state.py 驱动证据闭环。

SSE 事件纪律：yield status/token/card/figure/_result_meta/error，禁 yield meta/citation/badge/done。
_result_meta 每次 run 只在最后发一次（主链路是覆盖式处理）。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import uuid
from collections.abc import AsyncGenerator
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select

from app.models.tutor_session import (
    STATUS_ABANDONED,
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUS_DEGRADED,
    STATUS_REVEALED,
    TutorSession,
)
from app.providers.sandbox import check_equivalence, run_sandbox
from app.services.figure_renderer import derive_figure_frames, render_figure_frames
from app.services.kp_graph import GapResult
from app.services.kp_graph import locate_gap as kp_graph_locate_gap
from app.skills.base import SkillContext, SkillExecutor
from app.skills.socratic_solver import (
    interactions,
    ix_judge,
    ix_materials,
    mathcheck,
    policy,
    prompts,
    routing,
)
from app.skills.socratic_solver.figures import (
    merge_figures_into_plan,
    parse_figure_plan,
    should_plan_figures,
)
from app.skills.socratic_solver.interactions import FormDecision
from app.skills.socratic_solver.parsing import (
    GENERATE_INTENT_RE,
    extract_code_blocks,
    find_leak,
    parse_solver_output,
    problem_gate_score,
)
from app.skills.socratic_solver.problem_resolver import resolve_problem

logger = structlog.get_logger(__name__)


def _learning_journey_enabled() -> bool:
    """知识点精学 kill switch（每次动态读取，测试/回滚可即时生效）。"""
    from app.config import settings as _settings

    return bool(getattr(_settings, "learning_journey_enabled", False))


MAX_HINT_LEVEL = 3  # hint_level 列继续存 0-3 与旧语义兼容（五档在 plan.steps[].scaffold_pos）
_PARSE_RETRIES = 2  # solver 输出不合契约时的反馈重试次数
_TIR_MAX_ROUNDS = 2  # 单次求解最多回填执行代码的轮数
_TIR_MAX_BLOCKS = 2  # 每轮最多执行的代码块数
_TIR_BLOCK_TIMEOUT_MS = 6000
# v1.3 求解 token 预算（实测 2026-08-12：mimo-v2.5-pro 思考模型解 17 分三问证明题，
# 思考 6000 被吃光正文为零、直解 3000 也 finish_reason=length 截断——两档都不够，
# 重试又每次从零重想，5 分 17 秒 4 次调用零产出。改为：单档预算 + 截断续写）：
_SOLVE_THINKING_BUDGET = 6000  # 思考开：思考 2-3k + 正文余量
_SOLVE_DIRECT_BUDGET = 4000  # 思考关：单次正文预算（原 3000，长证明题不够）
_SOLVE_CONTINUATION_BUDGET = 4000  # 每次续写预算
_SOLVE_MAX_CONTINUATIONS = 3  # 截断续写上限（有效正文上限 ≈ 4k + 3×4k = 16k）
_MAX_RECENT_ATTEMPTS = 6  # plan.recent_attempts 环形缓冲上限
_SENTENCE_FLUSH_CHARS = 100  # 流式下发：无句号缓冲超过该长度强制 flush
# V2（DESIGN §3.3.5）：JUDGE 新增五个字段（含整句追问 probe_question）后 600 预算
# 大概率截断 → _parse_judge 解析失败率上升 → 频繁回落现状文案，错因分析卡会间歇缺席
_JUDGE_MAX_TOKENS = 900
# V2（DESIGN §3.6）：老师话语环形缓冲 2→4 条（复读闸门查重窗口）
_MAX_RECENT_TUTOR_MSGS = 4

# T05 二轮复审：plan 中由运行期（学生交互/状态机）拥有的键。后台求解写回只
# 合并这些键，不覆盖本次求解产物；求解等待后也用它把本轮已加载的运行状态
# 贴回最新 plan。tier_state/mastery_baseline/problem_source_sha256 是求解写回
# 的计算产物，不在此列（等待后以最新 plan 为准）。
RUNTIME_PLAN_KEYS = (
    "phase",
    "stage",
    "interaction_history",
    "wager",
    "reading",
    "replay",
    "form_features_disabled",
    "detours",
    "detour_blocked",
    "diagnosis",
    "streak_independent",
    "rounds_total",
    "repetition_blocked",
    "template_blocked",
    "round_budget",
    "recent_tutor_msgs",
    "recent_attempts",
    "interactions",
    "last_interaction_card",
    "last_help_signal",
)
# V2（DESIGN §4.3）：KC 标注硬超时。V3（CHAIN-DESIGN §3.1 ⑦） KC 挪到后台求解
# 写回点——不再阻塞首答（首交互延迟由 reading 程序化物料决定），超时红利放宽
# 3s→12s（实测真实 LLM KC 标注 3s 内不稳定超时 → kp 缺失 → detour/placement 空转）
_KC_TAG_TIMEOUT_S = 12.0
# V2（DESIGN §3.5）：detour 检验最多沿链回退层数之外的防御上限
_DETOUR_MATERIAL_TIMEOUT_S = 20.0
# V2（DESIGN §3.3.7 G5）：判答 LLM 硬超时——judge 延迟直接叠进每轮响应，
# 超时回落 partial（现状追问文案），绝不无限等待
_JUDGE_TIMEOUT_S = 15.0

_VERDICTS = {"correct", "partial", "wrong", "clarification", "new_problem", "off_topic"}
_MISCONCEPTIONS = {"concept", "formula", "calculation", "logic", "reading"}
_TEXTUAL_ANSWER_RE = re.compile(r"[一-鿿]")
_DRAFT_SOLUTION_RE = re.compile(r"(解|答|证明|步骤|解析)")
# 负向情绪措辞（受挫信号源之一，触发安抚降负 + gap 门控弱信号；V2 正则源迁至 policy）
_NEGATIVE_EMOTION_RE = policy.NEGATIVE_EMOTION_RE
# 短消息质疑/追问的确定性识别（v3.1 截图事故防复发："难道不对吗"曾被判 off_topic
# 后复读固定话术）。仅当消息很短且命中质疑/请求解释措辞时短路为 clarification；
# 带数学式的作答仍优先走 sympy 快速通道与 LLM 判答。
_CHALLENGE_RE = re.compile(
    r"难道|不对吗|不对吧|不是吗|真的吗|凭什么|为什么错|错在哪|哪里错|"
    r"我觉得没错|我没有错|我没错|我没说错|没错吧|这没错|为什么呀|为什么啊|"
    r"再讲讲|再讲一遍|再说一遍|没听懂|听不懂|什么意思"
)
_CHALLENGE_MAX_LEN = 40
# 句读切分：中文句末标点或换行
_SENTENCE_END_RE = re.compile(r".+?[。！？；\n]", re.DOTALL)


def _norm_detour_answer(text: str) -> str:
    """检验题答案归一化（哈希与比对面）：去空白/标点/花括号，大小写折叠"""
    return re.sub(r"[\s，。！？；：、,.!?;:~（）()【】\[\]{}$\\]+", "", (text or "")).lower()


def _clean_judge_str(value: Any) -> str | None:
    """judge V2 新字段的清洗：null/"null"/空串 → None（向后兼容回落现状文案）"""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "null":
        return None
    return text[:120]


def _is_pure_help(message: str, kind: str | None = None) -> bool:
    """纯求助（无任何作答内容）：不计错、不写错题本、不贴错因标签。

    「不知道怎么写 / 我没思路」是求助，不是错误作答；带数字/字母/运算符的
    消息（如「不会做，我算到 x=1」）仍按真实作答处理。
    """
    if (kind or policy.help_signal_kind(message)) != "strong":
        return False
    return not re.search(r"[0-9A-Za-z=+\-*/^<>]", message or "")


def _pop_complete_sentences(buffer: str) -> tuple[list[str], str]:
    """从缓冲切出完整句子（标点保留在句尾），返回 (句子列表, 剩余缓冲)"""
    sentences: list[str] = []
    pos = 0
    for m in _SENTENCE_END_RE.finditer(buffer):
        sentences.append(m.group(0))
        pos = m.end()
    return sentences, buffer[pos:]


def _as_uuid(value: Any) -> uuid.UUID | None:
    """尽力把上下文里的 str/UUID 转成 uuid.UUID；非法值返回 None（旅程增强静默跳过）。"""
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _attachment_text_needs_vision(text: str) -> bool:
    """OCR 文本过短或缺数学记号 → 视为残片，值得用视觉模型重读原图。

    实测（2026-12-04，2026 天津卷双曲线截图）：RapidOCR 只认出
    “2026_天津卷 / 9.已知双曲线 / 率为()”，公式与条件全部丢失；
    这类文本进入题目解析器必然无法还原题干。
    """
    t = (text or "").strip()
    if len(t) < 40:
        return True
    math_markers = re.findall(r"[=√∠|^_]|\\[a-zA-Z]+", t)
    return len(t) < 120 and len(math_markers) < 2


class SocraticSolverExecutor(SkillExecutor):
    """引导式解题 skill executor"""

    manifest = {
        "id": "socratic_solver",
        "name": "引导式解题",
        "description": (
            "引导式解题（苏格拉底式教学）。当用户发来一道数学题（含题目文本或公式）、"
            "请求求解/证明/讲解某道题、问某题怎么做、要解题思路或步骤、"
            "说“教我这道题”“带我做这道题”时使用。"
            "解题过程中的学生作答、要提示、要答案等多轮消息也在此技能内处理。"
        ),
        "version": "3.0.0",
        "roles": ["student"],
        "presentation": "card",
        "examples_positive": [
            "帮我解这道题",
            "这题怎么做",
            "x^2-2x-3=0 怎么解",
            "证明一下这个结论",
            "给我讲讲这道题",
        ],
        "examples_negative": ["给我出一套卷子", "帮我写作文"],
        "fallback": "chat",
    }

    # ========== 入口 ==========

    async def run(self, params: dict[str, Any], ctx: SkillContext) -> AsyncGenerator[dict, None]:
        question = (params.get("question") or params.get("message") or "").strip()
        tutor_action = params.get("tutor_action")
        tutor_step_no = params.get("tutor_step_no")
        regenerate = bool(params.get("_regenerate"))
        # 知识点精学（2026-12-03）：默认关；开启时新题入口创建/绑定 journey。
        # kill switch：LEARNING_JOURNEY_ENABLED=0 时即便前端仍传 journey_mode 也零变化。
        journey_mode = bool(params.get("journey_mode")) and _learning_journey_enabled()
        # V2（DESIGN §5.1）：client_msg_id 透传（学情事件幂等键 socratic_step:{sid}:{step}:{cmid}），
        # agent_router 三层 RouteDecision 分支都要带，漏任何一层该来源的幂等键缺失
        client_msg_id = str(params.get("client_msg_id") or "") or None
        meta: dict[str, Any] = {"skill": "socratic_solver"}

        # 会话解析优先级（M2.2 regenerate 修复）：
        # ① 调用方显式指定的 tutor_session_id（regenerate 从原消息 envelope 恢复）；
        # ② 动作消息粘连最近会话（含已结束：结束后点「直接看答案」应幂等重发完整解答，
        #    而不是掉进新题入口幻觉出题）；
        # ③ 常规 active 粘连（学生作答路径）。
        session = None
        if params.get("tutor_session_id"):
            session = await self._get_session_by_id(ctx, params["tutor_session_id"])
        if session is None:
            if tutor_action:
                session = await self._get_latest_session(ctx, include_ended=True)
            else:
                session = await self._get_active_session(ctx)

        if tutor_action:
            meta["tutor_action"] = tutor_action
        if tutor_action in ("interact", "transfer") and session is None:
            # V3（CHAIN-DESIGN §6.2）：新动作值——interact=交互卡结构化作答，
            # transfer=完成卡「考考 AI」出口。无会话时与其它动作同款诚实兜底。
            yield {"type": "token", "data": {"text": prompts.NO_SESSION_ACTION_TEXT}}
            meta["confidence"] = 0.3
            yield {"type": "_result_meta", "data": meta}
            return
        if session is not None:
            if regenerate:
                async for event in self._regenerate_followup(
                    session, question, tutor_action, ctx, meta, client_msg_id=client_msg_id
                ):
                    yield event
            else:
                async for event in self._followup(
                    session,
                    question,
                    tutor_action,
                    ctx,
                    meta,
                    tutor_step_no=tutor_step_no,
                    client_msg_id=client_msg_id,
                    tutor_interaction=params.get("tutor_interaction") or None,
                    attachment_text=str(params.get("attachment_context") or ""),
                    image_file_ids=list(params.get("image_file_ids") or []),
                    thinking=bool(params.get("thinking", False)),
                ):
                    yield event
        elif tutor_action:
            # 有动作无会话：诚实兜底，绝不幻觉出题
            yield {"type": "token", "data": {"text": prompts.NO_SESSION_ACTION_TEXT}}
            meta["confidence"] = 0.3
        elif not question and not (
            params.get("image_file_ids") or str(params.get("attachment_context") or "").strip()
        ):
            # V3（§9.1 入口①）：无题且无附件 → 门禁卡（四入口），绝不开始引导。
            # 只有图片、没有文字的消息必须继续走解析（图即题目），不能在这里被拦掉。
            yield {"type": "token", "data": {"text": prompts.NEED_PROBLEM_TEXT}}
            yield {"type": "card", "data": dict(prompts.NEED_PROBLEM_CARD)}
            meta["confidence"] = 0.3
            meta["problem_gate"] = "need_problem"
        else:
            _image_file_ids = list(params.get("image_file_ids") or [])
            _image_sha = (
                await self._original_image_sha(_image_file_ids, ctx) if _image_file_ids else None
            )
            attachment_text = str(params.get("attachment_context") or "")
            student_message = str(params.get("student_intent") or question or "")
            question_hint = str(params.get("question_text") or "")
            if (
                not question_hint
                and question
                and question != student_message
                and "<attachment>" not in question
            ):
                question_hint = question
            # 指代既有题：只查最近题卡作种子（不是题目判定，最终仍由 LLM 解析）
            if (
                not question_hint
                and not attachment_text
                and re.search(r"刚才|刚刚|这道|这题|那道|原题|上述|该题|错题", student_message)
            ):
                from app.skills.smart_quiz.main import recent_seed_question

                seed = await recent_seed_question(
                    getattr(ctx, "db", None), getattr(ctx, "conversation_id", None)
                )
                if seed:
                    question_hint = seed
            # 图片题视觉兜底：RapidOCR 对数学排版识别很差（实测只认出
            # “2026_天津卷 / 9.已知双曲线 / 率为()”）；OCR 文本过短或缺数学记号时，
            # 用多模态模型直接读原图，产出干净题干后再走解析。
            vision_text = ""
            if _image_file_ids and _attachment_text_needs_vision(attachment_text):
                vision_text = await self._read_problem_from_image(_image_file_ids, ctx) or ""
                if vision_text:
                    attachment_text = (
                        f"{attachment_text}\n\n[图片视觉转写]\n{vision_text}".strip()
                        if attachment_text.strip()
                        else vision_text
                    )
                    logger.info("socratic.problem_vision_read", chars=len(vision_text))
            # LLM-first 解析：消息 + 附件 OCR（+ 视觉转写）→ 意图 + 干净题干 + 读题引导。
            # 任何规则词表都不再决定“这是不是一道题”。
            resolution = await resolve_problem(
                self._material_chat(ctx),
                student_message=student_message,
                attachment_text=attachment_text,
                question_text=question_hint,
            )
            if resolution is None and _image_file_ids and not vision_text:
                # OCR 文本“看起来够长”却没通过题干校验：再用视觉重读一次原图。
                vision_text = await self._read_problem_from_image(_image_file_ids, ctx) or ""
                if vision_text:
                    merged = (
                        f"{attachment_text}\n\n[图片视觉转写]\n{vision_text}".strip()
                        if attachment_text.strip()
                        else vision_text
                    )
                    resolution = await resolve_problem(
                        self._material_chat(ctx),
                        student_message=student_message,
                        attachment_text=merged,
                        question_text=question_hint,
                    )
                    if resolution is not None:
                        attachment_text = merged
                        logger.info("socratic.problem_vision_read", chars=len(vision_text))
            intent = (resolution or {}).get("intent") or "provide_problem"
            # V3 契约只有 pass / route_quiz / need_problem；resolver intent 不能直接透出
            meta["problem_gate"] = "pass" if intent == "solve" else "need_problem"
            if resolution is None:
                # 解析器不可用/题干无法还原：有附件时说“收到但没读懂”，
                # 不复用“我还没看到题目”造成自相矛盾；绝不规则猜题。
                text = (
                    prompts.IMAGE_READ_FAILED_TEXT
                    if (_image_file_ids or attachment_text.strip())
                    else prompts.NEED_PROBLEM_TEXT
                )
                yield {"type": "token", "data": {"text": text}}
                yield {"type": "card", "data": dict(prompts.NEED_PROBLEM_CARD)}
                meta["confidence"] = 0.3
                yield {"type": "_result_meta", "data": meta}
                return
            if intent == "generate_problem":
                # 学生要 AI 新出题（不是求解已有题）→ smart_quiz 出题后回流引导
                yield {"type": "token", "data": {"text": prompts.ROUTE_QUIZ_TEXT}}
                meta["confidence"] = 0.4
                meta["problem_gate"] = "route_quiz"
                async for ev in self._delegate_quiz_events(student_message, ctx):
                    yield ev
                yield {"type": "_result_meta", "data": meta}
                return
            if intent != "solve":
                if intent == "provide_problem":
                    if _image_file_ids or attachment_text.strip():
                        # 附件已解析出文字但里面没有题 → 针对图片/文件澄清；
                        # 仍无文字时才说“还在解析”。绝不复用同一句造成自相矛盾。
                        text = (
                            prompts.IMAGE_NO_PROBLEM_TEXT
                            if attachment_text.strip()
                            else prompts.PROVIDE_PROBLEM_TEXT
                        )
                    else:
                        text = prompts.NEED_PROBLEM_TEXT
                else:
                    text = prompts.NEED_PROBLEM_TEXT
                yield {"type": "token", "data": {"text": text}}
                yield {"type": "card", "data": dict(prompts.NEED_PROBLEM_CARD)}
                meta["confidence"] = 0.3
                yield {"type": "_result_meta", "data": meta}
                return
            question = resolution["problem_text"]
            reading_plan = {
                "reading_lead": resolution.get("reading_lead") or "",
                "reading_task": resolution.get("reading_task") or "",
                "reading_focus": resolution.get("reading_focus") or [],
                "n_expected": resolution.get("n_expected") or 2,
                "topic": resolution.get("topic") or "",
            }
            meta["problem_chars"] = len(question)
            async for event in self._new_problem(
                # 迭代15 B7a 延迟治理：默认快速模式（实测 thinking 开 37s→关 ~10s），
                # 前端「思考模式」开关显式传 True 时才深度推理
                question,
                ctx,
                meta,
                thinking=params.get("thinking", False),
                image_file_ids=_image_file_ids,
                image_sha=_image_sha,
                reading_plan=reading_plan,
                journey_mode=journey_mode,
            ):
                yield event

        yield {"type": "_result_meta", "data": meta}

    # ========== V3（CHAIN-DESIGN §9.1）：题目门禁——无题不引导 ==========

    _GATE_LLM_TIMEOUT_S = 10.0
    # 后台求解看门狗：provider 挂起时不能让学生永远停在“已等 299 秒”。
    # 到点由外层异常兜底写 solve_failed + g4_job failed，等待卡可见失败并可重试。
    _BG_SOLVE_TIMEOUT_S = 240.0
    # 课标标注（后台增强）独立预算：绝不能延长/拖垮求解写回。
    _TOPIC_TAG_TIMEOUT_S = 8.0

    async def _problem_gate(
        self, question: str, image_file_ids: list[str] | None, ctx: SkillContext
    ) -> str:
        """正向闸门（§9.1）：pass / route_quiz / need_problem。

        ① image_file_ids 非空 → PASS（图即题目，上传讲解能力 KEEP）；
        ② 确定性出题意图（GENERATE_INTENT_RE 共享常量）且无题干特征 → ROUTE_TO_QUIZ；
        ③ 确定性题干打分 ≥4 → PASS；
        ④ <4 → LLM 四分类（solve/ask_concept/request_problem/chat，10s 超时按
           NEED_PROBLEM——宁可多问一句，绝不无题引导）。
        """
        q = (question or "").strip()
        if image_file_ids:
            return "pass"
        if not q:
            return "need_problem"
        if GENERATE_INTENT_RE.search(q) and problem_gate_score(q) < 4:
            return "route_quiz"
        if problem_gate_score(q) >= 4:
            return "pass"
        try:
            raw = await asyncio.wait_for(
                self._chat(
                    ctx,
                    [
                        {"role": "system", "content": prompts.PROBLEM_GATE_LLM_SYSTEM},
                        {"role": "user", "content": q[:300]},
                    ],
                    temperature=0.0,
                    max_tokens=120,
                    thinking=False,
                    scene="socratic_problem_gate",
                ),
                timeout=self._GATE_LLM_TIMEOUT_S,
            )
        except Exception as e:
            logger.info("socratic.problem_gate_llm_failed", error=str(e)[:120])
            return prompts.PROBLEM_GATE_TIMEOUT_VERDICT  # need_problem
        if raw:
            try:
                m = re.search(r"\{.*\}", raw, re.DOTALL)
                data = json.loads(m.group(0)) if m else {}
                intent = str(data.get("intent") or "")
            except (json.JSONDecodeError, TypeError):
                intent = ""
            if intent == "solve":
                return "pass"
            if intent == "request_problem":
                return "route_quiz"
        return "need_problem"

    async def _delegate_quiz_events(self, question: str, ctx: SkillContext):
        """出题意图转告 smart_quiz（§9.1②：先出题，题卡带「带我一步步解」回流按钮）。
        事件白名单透传（token/card/figure/status），meta/done 由本技能统一收尾；
        quiz_set 卡注入 guide_hook 供前端渲染回流入口。"""
        try:
            from app.skills.registry import get_skill_registry

            quiz = get_skill_registry().get("smart_quiz")
            if quiz is None:
                return
            async for ev in quiz.run({"question": question}, ctx):
                if ev.get("type") not in ("token", "card", "figure", "status"):
                    continue
                if (
                    ev.get("type") == "card"
                    and isinstance(ev.get("data"), dict)
                    and ev["data"].get("card_type") == "quiz_set"
                ):
                    ev = {**ev, "data": {**ev["data"], "guide_hook": True}}
                yield ev
        except Exception as e:  # noqa: BLE001 转告失败不阻断（门禁文案已给出入口）
            logger.info("socratic.delegate_quiz_failed", error=str(e)[:120])

    # ========== 新题入口 ==========

    # V3（§3.1 编排改造）：后台求解 task 表（实例级；drain 供测试/观测等待）
    _bg_solve_tasks: dict[str, asyncio.Task] = {}

    async def drain_background_solves(self) -> None:
        """等待全部后台求解 task 落定（测试与运维观测用；生产链路不依赖）。"""
        tasks = [t for t in self._bg_solve_tasks.values() if not t.done()]
        for t in tasks:
            with contextlib.suppress(Exception):
                await t

    # ========== 知识点精学（2026-12-03，默认关闭） ==========
    # 只做状态交接：创建/绑定 journey、写 plan["journey"]、发 journey_status 卡。
    # 不复制教学策略、不读写答案；任何失败只记日志，不阻断原回答。

    @staticmethod
    def _journey_card_data(journey: Any) -> dict[str, Any]:
        """journey_status SSE 卡：公开快照 + 卡片标识（永不含答案/解析）。"""
        from app.services.learning_journey import public_snapshot

        return {
            "type": "journey_status",
            "card_type": "journey_status",
            **public_snapshot(journey),
        }

    async def _attach_learning_profile(self, journey: Any, ctx: SkillContext) -> None:
        """把真实学情摘要写进 journey.evidence，供前端展示“已结合学情”。

        只存安全摘要（掌握度/薄弱点/近期错题 brief），不存完整画像文本；TA 侧
        会独立用 learning_profile 服务懒加载完整画像。无数据/失败静默跳过。
        """
        try:
            evidence = dict(getattr(journey, "evidence", None) or {})
            if evidence.get("learning_profile"):
                return
            from app.services.learning_profile import get_learning_profile_service  # noqa: PLC0415

            card = await get_learning_profile_service().build_profile_card(
                ctx.db,
                ctx.user_id,
                role=getattr(ctx, "user_role", None) or "student",
            )
            if not card:
                evidence["learning_profile"] = {
                    "available": False,
                    "reason": "no_profile_data",
                }
                journey.evidence = evidence
                await ctx.db.flush()
                return
            weak = [
                {
                    "name": str(item.get("name") or item.get("code") or ""),
                    "mastery": item.get("mastery"),
                    "error_count": item.get("error_count"),
                }
                for item in (card.get("weak_top3") or [])[:3]
                if isinstance(item, dict)
            ]
            summary = {
                "available": True,
                "mastery_avg": card.get("mastery_avg"),
                "mastery_delta_7d": card.get("mastery_delta_7d"),
                "weak_top3": weak,
                "error_total": int(card.get("error_total") or 0),
                "error_recent": int(card.get("error_recent") or 0),
                "streak_current": int(card.get("streak_current") or 0),
                "error_items": [
                    {
                        "brief": str(item.get("brief") or "")[:80],
                        "wrong": int(item.get("wrong") or 1),
                    }
                    for item in (card.get("error_items") or [])[:3]
                    if isinstance(item, dict) and item.get("brief")
                ],
            }
            evidence["learning_profile"] = summary
            journey.evidence = evidence
            await ctx.db.flush()
        except Exception as exc:  # noqa: BLE001 - 学情是增强，不阻断 journey
            logger.warning("socratic.journey_profile_failed", error=str(exc)[:160])

    async def _create_journey_for_problem(
        self,
        session: TutorSession,
        question: str,
        ctx: SkillContext,
        *,
        image_file_ids: list[str] | None = None,
        image_sha: str | None = None,
    ) -> Any:
        """TutorSession 落库后创建/复用 journey，并用 JSONB 原子合并写 plan["journey"]。

        - 原题图引用写入 ``problem_image_ref``（review-findings #9）；
        - 幂等键按 tutor_session 固定：同一题重复调用不重复建旅程（#3）；
        - kill switch 关闭时返回 None，不创建任何旅程。
        """
        from app.services.learning_journey import create_journey

        if not _learning_journey_enabled():
            return None
        user_id = _as_uuid(ctx.user_id)
        conversation_id = _as_uuid(ctx.conversation_id)
        if user_id is None or conversation_id is None:
            raise ValueError("journey requires valid user/conversation ids")
        problem_image_ref: dict[str, Any] | None = None
        if image_file_ids:
            problem_image_ref = {
                "file_ids": [str(item) for item in image_file_ids],
                "sha256": image_sha,
            }
        journey = await create_journey(
            ctx.db,
            user_id=user_id,
            conversation_id=conversation_id,
            tutor_session_id=session.id,
            problem_text=question,
            problem_image_ref=problem_image_ref,
            idempotency_key=f"tutor:{session.id}",
        )
        await self._write_plan_merge(ctx.db, session.id, {"journey": {"id": str(journey.id)}})
        await ctx.db.commit()
        # 同步内存 plan：后续 `_touch_plan`/整列提交不得用旧 plan 覆盖刚写入的
        # journey 键（SQL 合并后内存 plan 仍是旧副本）。
        plan = dict(session.plan or {})
        plan["journey"] = {"id": str(journey.id)}
        session.plan = plan
        self._set_plan_committed(session, plan)
        return journey

    async def _advance_journey_after_ta(
        self, session: TutorSession, ctx: SkillContext
    ) -> dict[str, Any] | None:
        """TA 会话真实结束后推进 journey 到 guided_completed；无旅程/已推进返回 None。"""
        from app.models.learning_journey import MILESTONE_GUIDING, LearningJourney
        from app.models.learning_journey import STATUS_ACTIVE as JOURNEY_STATUS_ACTIVE
        from app.services.learning_journey import advance_after_guided

        # kill switch：旅程关闭时不再推进、不再发 journey_status 卡（review-findings #8）。
        if not _learning_journey_enabled():
            return None
        user_id = _as_uuid(ctx.user_id)
        if user_id is None:
            return None
        result = await ctx.db.execute(
            select(LearningJourney)
            .where(
                LearningJourney.tutor_session_id == session.id,
                LearningJourney.deleted_at.is_(None),
            )
            .order_by(LearningJourney.created_at.desc())
            .limit(1)
        )
        journey = result.scalar_one_or_none()
        if (
            journey is None
            or journey.status != JOURNEY_STATUS_ACTIVE
            or journey.milestone != MILESTONE_GUIDING
        ):
            # 已结束（paused/exited/completed）或已推进的旅程不再发卡；暂停不推进。
            return None
        advanced = await advance_after_guided(ctx.db, user_id=user_id, tutor_session_id=session.id)
        if advanced is None:
            return None
        await ctx.db.commit()
        return self._journey_card_data(advanced)

    async def _new_problem(
        self,
        question: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        thinking: bool = False,
        image_file_ids: list[str] | None = None,
        image_sha: str | None = None,
        reading_plan: dict | None = None,
        journey_mode: bool = False,
    ) -> AsyncGenerator[dict, None]:
        """V3（CHAIN-DESIGN §3.1）编排改造：`_gate_and_open` 两段化——

        ① RAG 底稿（保留 2.5s 超时）；
        ② 先建 TutorSession（plan={"solve_pending": true}）→ 立即 commit（断流保护）；
        ③ 发 start 卡（stage=reading）；
        ④ 读题第一幕即发（题干切分纯程序化，毫秒级；targets 轻标 5s 超时→词表兜底）；
        ⑤ 求解启动为 asyncio.Task 后台跑（KC/基线/tier/起步档随写回一并完成）——
          SSE return 不再被 95~108s 求解阻塞（W1 零等待开场）。
        诚实降级：task 失败 → 写回 solve_failed + status=degraded，学生下一交互点
        收到 degraded 卡（不假进度，§14 风险表承诺）。
        """
        # ① 题库底稿（RAG 可用时；SRS F1 第一层供给）
        draft = None
        knowledge_pack = None
        if ctx.rag is not None:
            yield {
                "type": "status",
                "data": {"stage": "kb_search", "text": "正在检索题库，看有没有匹配的标准解析…"},
            }
            draft, knowledge_pack = await self._retrieve_draft(question, ctx)

        # ①.5 本地题库精确匹配（R1）：命中则优先用官方解析做底稿，并把官方答案带进
        # solver plan。只读本地 question_bank，不联网、不额外调用模型；未命中完全走
        # 现有求解，不增加成本。
        try:
            from app.skills.socratic_solver.problem_lookup import lookup_question_bank

            kb_match = await lookup_question_bank(ctx.db, question)
        except Exception as exc:  # noqa: BLE001 - 匹配失败不得阻断新题入口
            logger.info("socratic.kb_match_failed", error=str(exc)[:160])
            kb_match = None
        if kb_match:
            analysis = str(kb_match.get("analysis") or "").strip()
            if len(analysis) >= 50:
                draft = {
                    "content": analysis[:2500],
                    "source": f"题库·{kb_match.get('source') or '真题'}",
                    "score": kb_match.get("score"),
                    "official_answer": kb_match.get("answer"),
                }

        # ② 会话先建 + 立即持久化（plan.solve_pending 断流保护）
        plan: dict[str, Any] = {
            "steps": [],
            "final_answer": None,
            "verified": False,
            "solve_pending": True,
            "solve_attempts": 0,
            "consistency": False,
            "leak_blocked": 0,
            "step_stats": {},
            "figures_planned": 0,
        }
        # TA / v4：只初始化题面/空 agenda/预算，不生成任何教学步骤；旧会话无此键。
        # TA 优先于 V4：两者都开启时新会话走 teaching_agent_v1。
        ta_mode = False
        try:
            from app.config import settings as _settings

            if getattr(_settings, "teaching_agent_enabled", False):
                from app.skills.socratic_solver.teaching_agent import engine as ta_engine

                plan.update(ta_engine.initial_plan_payload(question, image_sha))
                ta_mode = plan.get("engine") == ta_engine.ENGINE
            elif getattr(_settings, "guided_engine_v4", False):
                # LEGACY COMPAT ONLY：新会话不得再选择 v4；这里只服务旧链路回归。
                logger.warning(
                    "socratic.legacy_guided_engine_enabled",
                    engine="guided_v4",
                    note="LEGACY COMPAT ONLY; new sessions should use teaching_agent_v1",
                )
                from app.skills.socratic_solver.guided_v4.engine import initial_plan_payload

                plan.update(initial_plan_payload(question, image_sha))
        except Exception as _init_exc:  # noqa: BLE001
            logger.warning("socratic.engine_init_failed", error=str(_init_exc)[:160])
        if knowledge_pack:
            # 首回合知识候选：题目级 RAG 切片 + 图谱前置；只作模型可选输入，
            # 不自动发知识卡，不改变当前焦点/解法路线。
            plan["knowledge_pack"] = knowledge_pack
        if image_sha:
            plan["problem_source_sha256"] = image_sha
        if image_file_ids:
            # 失败重试时仍需原图上下文（v4 retry_belief 会重新后台求解）
            plan["image_file_ids"] = list(image_file_ids)
        policy.ensure_state(plan)
        if not ta_mode:
            policy.set_phase(plan, policy.PHASE_OPENING)
            policy.set_stage(plan, policy.STAGE_READING)
            plan["reading"] = {"act": 1}
        if reading_plan:
            plan["reading_plan"] = reading_plan
        session = TutorSession(
            user_id=ctx.user_id,
            conversation_id=ctx.conversation_id,
            question_text=question,
            status=STATUS_ACTIVE,
            plan=plan,
            current_step=1,
            hint_level=0,
            attempts_on_step=0,
            hint_counts={"point": 0, "teach": 0, "bottom_out": 0},
            answer_requests=0,
            awaiting_attempt=False,
        )
        ctx.db.add(session)
        await ctx.db.flush()
        await ctx.db.commit()

        # ③ start 卡（steps_count 后台求解就绪前未知——前端卡片字段全防御渲染）
        stage = "" if ta_mode else policy.STAGE_READING
        start_data = {
            "card_type": "socratic_start",
            "session_id": str(session.id),
            "steps_count": None,
            "verified": False,
            "draft_source": "llm",
            "phase": policy.get_phase(plan),
            "stage": stage,
        }
        if ta_mode:
            # 前端据此标记 TA 会话（旧 V3/V4 卡不带该字段）。
            start_data["engine"] = plan.get("engine") or ""
        yield {"type": "card", "data": start_data}
        meta.update(
            {
                "confidence": 0.9,
                "session_id": str(session.id),
                "solve_pending": True,
                "phase": policy.get_phase(plan),
                "stage": stage,
            }
        )

        # ③.5 知识点精学：TutorSession 已落库后创建/绑定 journey，写 plan["journey"]，
        # 并在 socratic_start 之后下发 journey_status 卡。默认关 → 零变化。
        # 旅程失败只记日志，绝不阻断原引导回答（卡片可缺，回答必须成功）。
        if journey_mode:
            try:
                journey = await self._create_journey_for_problem(
                    session,
                    question,
                    ctx,
                    image_file_ids=image_file_ids or [],
                    image_sha=image_sha,
                )
                if journey is not None:
                    meta["journey_id"] = str(journey.id)
                    yield {"type": "card", "data": self._journey_card_data(journey)}
            except Exception as exc:  # noqa: BLE001 - 旅程是增强能力，不得阻断教学
                logger.warning(
                    "socratic.journey_bind_failed",
                    session_id=str(session.id),
                    error=str(exc)[:200],
                )
                with contextlib.suppress(Exception):
                    await ctx.db.rollback()

        # ④ TA 会话：跳过旧读题第一/二幕；有 golden 参考解时不启动后台求解。
        if ta_mode:
            meta["thinking"] = bool(thinking)
            if plan.get("reference_source") == "golden":
                meta["solve_pending"] = False
            else:
                self._launch_background_solve(
                    session,
                    question,
                    draft,
                    ctx,
                    thinking=thinking,
                    image_file_ids=image_file_ids or [],
                )
            from app.skills.socratic_solver.teaching_agent import engine as ta_engine

            async for event in ta_engine.enter_guided(self, session, ctx, meta):
                yield event
            # 引擎已用 JSONB 原子合并写回 plan["ta"]；这里只合并运行键并释放行锁，
            # 绝不整列回写内存 plan（否则可能覆盖后台求解刚写回的 steps）。
            try:
                await self._commit_plan_safely(session, ctx)
            except Exception as exc:  # noqa: BLE001
                logger.warning("socratic.ta_commit_failed", error=str(exc)[:150])
                with contextlib.suppress(Exception):
                    await ctx.db.rollback()
            return

        # ⑤ 读题第一幕（先动笔，绝不先发选项——红线 a）
        async for event in self._emit_reading_act1(
            session, ctx, image_file_ids=image_file_ids or []
        ):
            yield event
        # 统一 commit（断流保护 + 释放行锁防后台写回死锁；幂等——子路径已 commit 时 no-op）
        self._touch_plan(session)
        with contextlib.suppress(Exception):
            await ctx.db.commit()

        # ⑥ 求解后台化（KC/基线/tier/起步档在写回点一并完成——§3.1 ⑦⑧）
        self._launch_background_solve(
            session, question, draft, ctx, thinking=thinking, image_file_ids=image_file_ids or []
        )

    # ---------- V3 后台求解（§3.1 ⑤ / §14 断流保护） ----------

    def _launch_background_solve(
        self,
        session: TutorSession,
        question: str,
        draft: dict | None,
        ctx: SkillContext,
        *,
        thinking: bool,
        image_file_ids: list[str],
    ) -> None:
        sid = str(session.id)
        # 绑定请求 engine（而非全局生产 factory）：生产=请求所在事件循环的生产引擎；
        # 测试=NullPool 测试引擎——避免跨事件循环的池化连接复用（asyncpg 连接绑 loop）
        bind = getattr(ctx.db, "bind", None)
        task = asyncio.create_task(
            self._bg_solve_and_writeback(
                sid,
                question,
                draft,
                ctx,
                bind=bind,
                thinking=thinking,
                image_file_ids=image_file_ids,
            )
        )
        self._bg_solve_tasks[sid] = task

        def _done(_t, sid=sid) -> None:
            self._bg_solve_tasks.pop(sid, None)

        task.add_done_callback(_done)

    @staticmethod
    def _bg_session_factory(bind: Any):
        from sqlalchemy.ext.asyncio import async_sessionmaker

        if bind is not None:
            return async_sessionmaker(bind=bind, expire_on_commit=False)
        from app.models.database import async_session_factory

        return async_session_factory

    # F5：g4_problem 的同 revision 标注保留必须发生在**执行时**。`begin_nested()`
    # 进入嵌套事务时会先 flush 本轮未提交的 plan（SQLAlchemy 2.1.6
    # `SessionTransaction._take_snapshot`），任何「Python 预读 → 合并」读到的都是
    # 自己 tag-less 的写。这条 UPDATE 让 PostgreSQL 在写入瞬间读当前行：
    #   1. 先合并其它顶层键（rest，不含 g4_problem）；
    #   2. 再 jsonb_set 合并 g4_problem。浅合并本身会保留 DB 独有键，所以 CASE
    #      显式接管标注键：
    #      - DB 同 revision 已有 topics 且本轮没有自带非空 topics → 追加 DB 标注；
    #      - revision 变化（或缺失）而 DB 仍有 topics → 清空为**本轮**的
    #        topics/topic_queries（绝不复用旧题标注）。
    _MERGE_G4_PROBLEM_SQL = (
        "UPDATE tutor_sessions "
        "SET plan = jsonb_set("
        "coalesce(plan, '{}'::jsonb) || CAST(:rest AS jsonb), "
        "'{g4_problem}', "
        "coalesce(plan->'g4_problem', '{}'::jsonb) "
        "|| CAST(:problem AS jsonb) "
        "|| CASE "
        # ① 同 revision：保留后台标注
        "WHEN jsonb_exists(coalesce(plan->'g4_problem', '{}'::jsonb), 'topics') "
        "AND NOT ("
        "jsonb_exists(CAST(:problem AS jsonb), 'topics') "
        "AND jsonb_typeof(CAST(:problem AS jsonb)->'topics') = 'array' "
        "AND jsonb_array_length(CAST(:problem AS jsonb)->'topics') > 0"
        ") "
        "AND CAST(:rev AS text) <> '' "
        "AND coalesce(plan->'g4_problem'->>'revision', '') = CAST(:rev AS text) "
        "THEN jsonb_build_object("
        "'topics', coalesce(plan#>'{g4_problem,topics}', '[]'::jsonb), "
        "'topic_queries', coalesce(plan#>'{g4_problem,topic_queries}', '[]'::jsonb)) "
        # ② 换题 / revision 缺失：旧标注一律不复用
        "WHEN jsonb_exists(coalesce(plan->'g4_problem', '{}'::jsonb), 'topics') "
        "AND NOT ("
        "jsonb_exists(CAST(:problem AS jsonb), 'topics') "
        "AND jsonb_typeof(CAST(:problem AS jsonb)->'topics') = 'array' "
        "AND jsonb_array_length(CAST(:problem AS jsonb)->'topics') > 0"
        ") "
        "THEN jsonb_build_object("
        "'topics', coalesce(CAST(:problem AS jsonb)->'topics', '[]'::jsonb), "
        "'topic_queries', coalesce(CAST(:problem AS jsonb)->'topic_queries', '[]'::jsonb)) "
        "ELSE '{}'::jsonb "
        "END"
        ") "
        "WHERE id = :sid"
    )

    @staticmethod
    async def _merge_plan_json(db: Any, session_id: str, payload: dict) -> None:
        """SQL 级 JSONB 原子合并（含 g4_problem 同 revision 标注保留）。

        无 g4_problem：与旧的 ``plan = coalesce(plan,'{}') || payload`` 完全相同。
        有 g4_problem：一条 UPDATE 完成「其它顶层键 + g4_problem」，标注保留由
        ``_MERGE_G4_PROBLEM_SQL`` 在 PostgreSQL 侧判断——没有预读、savepoint 或
        ``FOR UPDATE``，所以不会被本轮未提交的 ORM plan flush 干扰（F5）。
        """
        from sqlalchemy import text

        payload = payload or {}
        sid = uuid.UUID(str(session_id))
        problem = payload.get("g4_problem")
        if not isinstance(problem, dict):
            await db.execute(
                text(
                    "UPDATE tutor_sessions "
                    "SET plan = coalesce(plan, '{}'::jsonb) || CAST(:payload AS jsonb) "
                    "WHERE id = :sid"
                ),
                {
                    "payload": json.dumps(payload, ensure_ascii=False, default=str),
                    "sid": sid,
                },
            )
            return
        rest = {key: value for key, value in payload.items() if key != "g4_problem"}
        revision = problem.get("revision")
        await db.execute(
            text(SocraticSolverExecutor._MERGE_G4_PROBLEM_SQL),
            {
                "rest": json.dumps(rest, ensure_ascii=False, default=str),
                "problem": json.dumps(problem, ensure_ascii=False, default=str),
                "rev": "" if revision in (None, "") else str(revision),
                "sid": sid,
            },
        )

    @staticmethod
    async def _write_plan_merge(db: Any, session_id: str, payload: dict) -> None:
        """SQL 级 JSONB 原子合并：plan = coalesce(plan,'{}') || payload。

        T05 竞态根治：后台求解与请求提交各自只写自己拥有的键，绝不整列覆盖。
        两侧键集不相交，PostgreSQL 行锁只串行化两条短 UPDATE——不会出现
        「读旧 plan → 整列提交」覆盖对方刚写入的状态，也不会形成
        「请求未提交 UPDATE ↔ 后台 commit」锁环。

        F5：payload 带 g4_problem 时改由 ``_merge_plan_json`` 走标注保留 SQL，
        所有调用方共用同一条合并路径。
        """
        await SocraticSolverExecutor._merge_plan_json(db, session_id, payload)

    @staticmethod
    def _set_plan_committed(session: Any, plan: dict) -> None:
        """把内存 plan 标记为「已提交」，阻止 ORM 在 commit 时整列回写旧 plan。

        F5：标注保留在 SQL 侧完成，内存 plan 仍是 tag-less 版本；若让它保持 dirty，
        下一次 flush/commit 会把整列写回，把刚保留的标注再次擦掉。非 ORM 对象
        （单测替身）没有 instrumented state，直接赋值即可。
        """
        from sqlalchemy import inspect as sa_inspect

        if sa_inspect(session, raiseerr=False) is None:
            session.plan = plan
            return
        from sqlalchemy.orm.attributes import set_committed_value

        set_committed_value(session, "plan", plan)

    async def _write_v4_belief(
        self,
        bg_db: Any,
        session_id: str,
        merged: dict | None,
        *,
        status: str,
        error: str | None = None,
    ) -> None:
        """后台求解完成时把 claim 证据/job 状态写给 v4 会话（只写 g4_belief/g4_job）。

        查询 plan engine 后再写，旧会话零影响；belief 构建失败时只写 job 状态，
        v4 前台仍可从 steps 兜底构建，不伪造 claim。
        """
        from sqlalchemy import text

        try:
            row = await bg_db.execute(
                text(
                    "SELECT plan->>'engine' AS engine, plan->'g4_job' AS job, "
                    "plan->'g4_problem'->'sub_questions' AS subqs, "
                    "plan->'g4_agenda'->'goals' AS agenda_goals "
                    "FROM tutor_sessions WHERE id=:sid"
                ),
                {"sid": uuid.UUID(str(session_id))},
            )
            rec = row.first()
            if not rec or str(rec.engine or "") != "guided_v4":
                return
            job = rec.job or {}
            if isinstance(job, str):
                with contextlib.suppress(Exception):
                    job = json.loads(job)
            job = dict(job) if isinstance(job, dict) else {}
            truncated = bool(
                merged
                and any(
                    "截断" in str(s)[:80] or "续写" in str(s)[:80]
                    for s in (merged.get("solve_status_log") or [])
                )
            )
            job.update(
                {
                    "status": status,
                    "status_seq": int(job.get("status_seq") or 0) + 1,
                    "stage_text": (
                        "题目已经解完，正在组织下一步引导"
                        if status == "ready"
                        else "求解没有完成，已保留核对过的部分"
                    ),
                    "error_code": error,
                    "truncated": truncated,
                }
            )
            payload: dict[str, Any] = {"g4_job": job}
            if status == "ready" and merged is not None:
                try:
                    from app.skills.socratic_solver.guided_v4.belief import build_belief

                    subqs = rec.subqs or []
                    if isinstance(subqs, str):
                        subqs = json.loads(subqs)
                    belief = build_belief(merged, subqs if isinstance(subqs, list) else [])
                    # 引擎可能已经把 hard 目标拆成 4/6 个；后台写回不能把它
                    # 覆盖回“每个小问一个”的原始 goals。保留 agenda.goals，
                    # 只并入 claims 的 required_claim_ids 归属。
                    agenda_goals = rec.agenda_goals or []
                    if isinstance(agenda_goals, str):
                        with contextlib.suppress(Exception):
                            agenda_goals = json.loads(agenda_goals)
                    if isinstance(agenda_goals, list) and agenda_goals:
                        by_id = {g.get("id"): g for g in belief.get("goals") or []}
                        merged_goals: list[dict] = []
                        for raw_goal in agenda_goals:
                            if not isinstance(raw_goal, dict):
                                continue
                            goal = dict(raw_goal)
                            src = by_id.get(goal.get("id")) or {}
                            if not goal.get("required_claim_ids"):
                                goal["required_claim_ids"] = src.get("required_claim_ids") or []
                            goal.setdefault("status", "pending")
                            goal.setdefault("moves_used", 0)
                            goal.setdefault("max_moves", 4)
                            merged_goals.append(goal)
                        if merged_goals:
                            belief["goals"] = merged_goals
                    belief["status"] = (
                        "ready"
                        if all(c.get("verified") for c in belief.get("claims", []))
                        else "partial"
                    )
                    belief["version"] = int(belief.get("version") or 0) + 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("socratic.v4_belief_failed", error=str(exc)[:160])
                    belief = {"status": "ready", "version": 1, "claims": [], "goals": []}
                payload["g4_belief"] = belief
            await self._write_plan_merge(bg_db, session_id, payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("socratic.v4_belief_write_failed", error=str(exc)[:160])

    @staticmethod
    async def _tag_and_merge_plan(
        session_factory: Any,
        session_id: str,
        problem_text: str,
        *,
        chat_fn: Any,
        tag_fn: Any = None,
        taxonomy_version: str | None = None,
    ) -> None:
        """后台题目 → 课标概念标注，只把 tags 合并进 `g4_problem`。

        标注跑在**独立 session** 上，绝不占用求解的 `bg_db` 事务。PostgreSQL 中任何
        语句错误都会中止整条事务（即使 Python catch 也无法恢复），而 `tag_problem`
        会把 DB 错误吞掉后返回 empty；若与求解共用事务，后续 commit 会静默回滚已验证
        的求解写回。因此：

        Phase 1：独立 session 读 plan + 标注（8s 超时），session 结束即丢弃其事务；
        Phase 2：只有拿到 topic 才再开一个全新 session 写回并显式 commit。

        任一步失败（含超时 / 被吞掉的 DB 错误 / 写回失败）只记
        `socratic.topic_tag_failed`，绝不触碰或回滚求解事务。
        """
        from sqlalchemy import text

        try:
            if not problem_text:
                return
            if tag_fn is None or taxonomy_version is None:
                from app.services.curriculum_topic_linker import (
                    DEFAULT_TAXONOMY_VERSION,
                    tag_problem,
                )

                tag_fn = tag_fn or tag_problem
                taxonomy_version = taxonomy_version or DEFAULT_TAXONOMY_VERSION

            problem: dict = {}
            result: Any = None
            # Phase 1：专用 session。无论标注成功、抛错还是被吞成 empty，都随
            # `async with` 关闭并回滚，不会污染求解事务。
            async with session_factory() as tag_db:
                row = await tag_db.execute(
                    text(
                        "SELECT plan->>'engine' AS engine, plan->'g4_problem' AS problem "
                        "FROM tutor_sessions WHERE id=:sid"
                    ),
                    {"sid": uuid.UUID(str(session_id))},
                )
                rec = row.first()
                if not rec or str(rec.engine or "") != "guided_v4":
                    return
                raw_problem = rec.problem or {}
                if isinstance(raw_problem, str):
                    with contextlib.suppress(Exception):
                        raw_problem = json.loads(raw_problem)
                if not isinstance(raw_problem, dict):
                    return
                problem = raw_problem
                result = await asyncio.wait_for(
                    tag_fn(tag_db, chat_fn, problem_text, taxonomy_version=taxonomy_version),
                    timeout=SocraticSolverExecutor._TOPIC_TAG_TIMEOUT_S,
                )
                # tag_problem 会把 ok/low_confidence 结果写入 problem_topic_tags 缓存；
                # 在独立 session 上 best-effort 提交（旧实现靠 bg_db.commit 落缓存）。
                # 提交失败只丢缓存；若事务已被语句错误中止，commit 会静默回滚，均不影响
                # 求解事务或后续 Phase 2 的 plan 写入。
                with contextlib.suppress(Exception):
                    await tag_db.commit()

            # 空 / error 结果保持旧 tags 不动，也不开写 session。
            if result is None or not getattr(result, "topics", None):
                return

            from app.services.curriculum_topic_linker import merge_topic_tags

            merged = merge_topic_tags({"g4_problem": problem}, result)
            annotated = merged["g4_problem"]
            # Phase 2：全新 session 写回并 commit；失败同样只影响它自己。
            # 只嵌套合并标注键（topics/topic_queries）：Phase 1 读到的 g4_problem
            # 可能已被请求侧 `_persist` 更新（focus/题面等），整体写回会把它擦掉。
            # 也不能用顶层浅合并——那会整块替换 g4_problem。
            async with session_factory() as write_db:
                await write_db.execute(
                    text(
                        "UPDATE tutor_sessions "
                        "SET plan = jsonb_set("
                        "plan, '{g4_problem}', "
                        "COALESCE(plan->'g4_problem', '{}'::jsonb) "
                        "|| jsonb_build_object("
                        "'topics', CAST(:topics AS jsonb), "
                        "'topic_queries', CAST(:queries AS jsonb))) "
                        "WHERE id = :sid"
                    ),
                    {
                        "topics": json.dumps(
                            annotated.get("topics") or [], ensure_ascii=False, default=str
                        ),
                        "queries": json.dumps(
                            annotated.get("topic_queries") or [],
                            ensure_ascii=False,
                            default=str,
                        ),
                        "sid": uuid.UUID(str(session_id)),
                    },
                )
                await write_db.commit()
        except Exception as exc:  # noqa: BLE001 - 标注失败不得影响求解写回
            logger.warning(
                "socratic.topic_tag_failed",
                session_id=session_id,
                error=str(exc)[:160],
            )

    async def _bg_solve_and_writeback(
        self,
        session_id: str,
        question: str,
        draft: dict | None,
        ctx: SkillContext,
        *,
        bind: Any = None,
        thinking: bool,
        image_file_ids: list[str],
    ) -> None:
        """后台求解 + 写回（独立 db session——请求级 ctx.db 随 SSE 结束不可用）。
        写回内容：求解 plan 键 + KC 标注 + mastery_baseline + tier（learner_snapshot）
        + 起步档（V2 §5.3 起点规则原样搬移）。任何失败 → solve_failed/solve_error
        落 plan + status=degraded（学生下一交互点收到诚实降级）。"""
        sol_plan: dict | None = None
        calls = 0
        reason = ""
        status_log: list[str] = []
        try:
            factory = self._bg_session_factory(bind)
            async with factory() as bg_db:
                bg_ctx = SkillContext(
                    user_id=ctx.user_id,
                    user_role=ctx.user_role,
                    conversation_id=ctx.conversation_id,
                    request_id=ctx.request_id or f"bg-{session_id[:8]}",
                    db=bg_db,
                    llm=ctx.llm,
                    rag=ctx.rag,
                )
                async with asyncio.timeout(self._BG_SOLVE_TIMEOUT_S):
                    async for ev in self._solve_verified(
                        question, draft, bg_ctx, thinking=thinking, image_file_ids=image_file_ids
                    ):
                        if ev["type"] == "_solve_done":
                            sol_plan = ev["data"]["plan"]
                            calls = ev["data"]["calls"]
                            reason = ev["data"]["reason"] or "llm_unavailable"
                        elif ev["type"] == "status":
                            # V3：后台求解的 status 事件不再外发（SSE 已结束）——收集为
                            # plan.solve_status_log 观测（续写/闩锁/TIR 阶段可回放，测试同源）
                            status_log.append(str((ev.get("data") or {}).get("text") or "")[:60])
                if sol_plan is None:
                    # 失败写回也只合并求解键，运行键（reading/interactions）不动。
                    await self._write_plan_merge(
                        bg_db,
                        session_id,
                        {
                            "solve_pending": False,
                            "solve_failed": True,
                            "degrade_reason": reason,
                            "solve_attempts": calls,
                            "solve_status_log": status_log[-12:],
                        },
                    )
                    await self._write_v4_belief(
                        bg_db, session_id, None, status="failed", error=reason
                    )
                    from sqlalchemy import text

                    await bg_db.execute(
                        text(
                            "UPDATE tutor_sessions SET status=:st, completed_at=:ts "
                            "WHERE id=:sid"
                        ),
                        {
                            "st": STATUS_DEGRADED,
                            "ts": datetime.now(UTC),
                            "sid": uuid.UUID(session_id),
                        },
                    )
                    await bg_db.commit()
                    logger.info(
                        "socratic.degraded",
                        session_id=session_id,
                        reason=reason,
                        solve_calls=calls,
                    )
                    return
                merged = dict(sol_plan)
                merged["solve_pending"] = False
                merged["solve_failed"] = False
                merged["solve_status_log"] = status_log[-12:]
                policy.ensure_state(merged)
                # ---- KC 标注 + mastery_baseline + tier + 起步档（V2 §5.3 原样搬移，
                # 从首答路径挪到写回点——不劣化首交互且 planning 门槛前全部就绪）----
                kc = await self._kc_tag(question, merged["steps"], bg_ctx)
                logger.info(
                    "socratic.kc_tag_done",
                    session_id=session_id,
                    ok=bool(kc),
                    steps_tagged=len(kc),
                    steps_total=len(merged["steps"]),
                )
                if kc:
                    for idx, kp_name in kc.items():
                        if 1 <= idx <= len(merged["steps"]):
                            resolved = await self._resolve_kp(bg_ctx, kp_name)
                            merged["steps"][idx - 1]["kp_name"] = kp_name
                            if resolved:
                                merged["steps"][idx - 1]["kp_code"] = resolved
                    merged["mastery_baseline"] = await self._mastery_baseline(
                        bg_ctx, merged["steps"]
                    )
                weak_names = await self._weak_top3_names(bg_ctx)
                pos_first = await self._starting_scaffold_pos(bg_ctx, merged, weak_names=weak_names)
                if merged["steps"]:
                    merged["steps"][0]["scaffold_pos"] = pos_first
                    merged["steps"][0]["max_scaffold_reached"] = pos_first
                # tier 四源分层（§7.2）：learner_snapshot 单点接入
                tier = await self._compute_initial_tier(bg_ctx, merged)
                policy.transition_tier(merged, tier, reason="initial_snapshot", round_no=0)
                # T05 竞态根治：SQL JSONB 原子合并，只写求解键。求解期间学生写入
                # 的 reading/interactions/phase 等运行键原样保留；也不再需要
                # “先读最新 plan 再整列提交”，因此没有丢失更新与锁环。
                # 求解侧拥有的全部键（consistency/tool_calls/figures_planned/
                # problem_source_sha256/…）都要写回；运行键（phase/stage/
                # reading/interactions/…）由请求侧拥有，绝不能出现在这里。
                solve_payload: dict = {
                    k: v for k, v in merged.items() if k not in RUNTIME_PLAN_KEYS
                }
                solve_payload.update(
                    {
                        "solve_pending": False,
                        "solve_failed": False,
                        "degrade_reason": None,
                        "solve_attempts": calls,
                        "solve_status_log": status_log[-12:],
                    }
                )
                await self._write_plan_merge(bg_db, session_id, solve_payload)
                await self._write_v4_belief(bg_db, session_id, merged, status="ready")
                # 先提交求解事务：写回一旦提交就对标注失败免疫；同时释放 g4 行的
                # 行锁——Phase 2 的独立 session 也要 UPDATE 同一行，若在此 commit 前
                # 写标注会与 bg_db 的未提交行锁自锁。
                await bg_db.commit()
                # 课标标注：flag 开 + 非空题面才尝试；helper 内部再确认 guided_v4。
                # 标注用独立 session（factory），绝不与求解的 bg_db 共事务——
                # DB 级失败 / 超时只毁掉标注会话，不影响已提交的求解写回。
                from app.config import settings as _settings

                if _settings.curriculum_topic_linking and question:
                    await self._tag_and_merge_plan(
                        factory,
                        session_id,
                        question,
                        chat_fn=self._material_chat(bg_ctx),
                    )
                logger.info(
                    "socratic.bg_solve_done",
                    session_id=session_id,
                    steps=len(merged["steps"]),
                    tier=tier,
                    kc_ok=bool(kc),
                )
        except Exception as e:  # noqa: BLE001 后台任务异常兜底为诚实降级
            is_timeout = isinstance(e, TimeoutError)
            degrade_reason = "timeout" if is_timeout else "llm_unavailable"
            logger.warning(
                "socratic.bg_solve_failed",
                session_id=session_id,
                reason=degrade_reason,
                error=str(e)[:200],
            )
            try:
                factory2 = self._bg_session_factory(bind)
                async with factory2() as db2:
                    await self._write_plan_merge(
                        db2,
                        session_id,
                        {
                            "solve_pending": False,
                            "solve_failed": True,
                            "degrade_reason": degrade_reason,
                        },
                    )
                    await self._write_v4_belief(
                        db2, session_id, None, status="failed", error=degrade_reason
                    )
                    from sqlalchemy import text

                    await db2.execute(
                        text(
                            "UPDATE tutor_sessions SET status=:st, completed_at=:ts "
                            "WHERE id=:sid"
                        ),
                        {
                            "st": STATUS_DEGRADED,
                            "ts": datetime.now(UTC),
                            "sid": uuid.UUID(session_id),
                        },
                    )
                    await db2.commit()
            except Exception as e2:  # noqa: BLE001
                logger.error("socratic.bg_solve_writeback_failed", error=str(e2)[:150])

    async def _starting_scaffold_pos(
        self, ctx: SkillContext, plan: dict, *, weak_names: list[str] | None = None
    ) -> int:
        """V2 §5.3 起步档（原 _new_problem 内联逻辑搬移）：weak 命中→1；有基线→按掌握度；
        有档案无记录→0；新用户→1。tier 就绪后与 TIER_RULES.start_scaffold 对齐取 max。"""
        weak_names = weak_names if weak_names is not None else await self._weak_top3_names(ctx)
        steps = plan.get("steps") or []
        if not steps:
            return 1
        first = steps[0]
        weak_hit_first = self._weak_hit(weak_names, first.get("kp_name"))
        baseline = (
            (plan.get("mastery_baseline") or {}).get(first.get("kp_code"))
            if first.get("kp_code")
            else None
        )
        if weak_hit_first:
            pos_first = 1
        elif baseline is not None:
            pos_first = policy.starting_scaffold(
                mastery=baseline, weak_hit=False, prereq_risk=False, streak_independent=0
            )
        elif await self._user_has_mastery_records(ctx):
            pos_first = 0
        else:
            pos_first = 1
        # 注：TIER_RULES.start_scaffold（§7.2 表）与 V2 起步规则并存时以 V2 口径为准
        # （区分「有档案的新 kp→0」与「新用户→1」，颗粒度更细；tier 的档位旋钮作用
        # 在 hint 深度/面板宽度/cloze 空位，不重复管起步档——A8 存量行为不回退）
        return pos_first

    async def _compute_initial_tier(self, ctx: SkillContext, plan: dict) -> int:
        """tier 四源分层（§7.1/§7.2）：learner_snapshot → policy.tier_of；
        快照失败 fail-open 保守 T1。"""
        try:
            from app.services.learning_profile import learner_snapshot

            kp_codes = sorted(
                {s.get("kp_code") for s in plan.get("steps") or [] if s.get("kp_code")}
            )
            snap = await learner_snapshot(ctx.db, ctx.user_id, kp_codes=kp_codes or None)
            tier = policy.tier_of(snap)
            plan["tier_snapshot"] = {
                "mastery": snap.get("mastery"),
                "bkt_p": snap.get("bkt_p"),
                "fsrs_r": snap.get("fsrs_r"),
                "weak_hit": bool(snap.get("weak_hit")),
                "prereq_gap": bool(snap.get("prereq_gap")),
                "answer_count": snap.get("answer_count"),
                "form_pref": snap.get("form_pref"),
            }
            return tier
        except Exception as e:
            logger.info("socratic.tier_snapshot_failed", error=str(e)[:120])
            return policy.TIER_EMERGING

    async def _await_solve_ready(
        self, session: TutorSession, ctx: SkillContext, *, timeout_s: float = 150.0
    ) -> bool:
        """等待后台求解写回（§3.1 ⑦）。返回 True=就绪；False=失败/超时（调用方走 degraded）。"""
        sid = str(session.id)
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout_s
        task = self._bg_solve_tasks.get(sid)
        if task is not None and not task.done():
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    asyncio.shield(task),
                    timeout=max(0.0, deadline - loop.time()),
                )
        while loop.time() < deadline:
            try:
                await ctx.db.refresh(session)
            except Exception:  # noqa: BLE001
                return False
            plan = session.plan or {}
            if not plan.get("solve_pending"):
                return not plan.get("solve_failed")
            await asyncio.sleep(0.3)
        return False

    # ---------- V3 reading 三幕（§3.2，红线 a 落地） ----------

    def _issue_interaction(
        self,
        session: TutorSession,
        *,
        decision: Any,
        spec: dict,
        prompt_lead: str = "",
        step_no: int = 0,
        allow_skip: bool = True,
        skip_label: str = "跳过这一步",
        last_resort: dict | None = None,
        hints: dict | None = None,
        citations: list | None = None,
        degraded: dict | None = None,
        form_source: str = "router",
        entry_kind: str = "",
    ) -> dict:
        """统一交互信封下发 + plan.interactions 登记（interaction_id 防伪取回依据）。
        spec 存完整版（含 `_` 答案键），下发剥离（§5.10 防作弊纪律）。
        V4（DESIGN §3.2）：信封扩展字段全 optional——form_source/last_resort/hints/
        citations/degraded/routing_reason；旧卡片（无新字段）渲染零改动。
        entry_kind：登记特殊交互类别（如 twin=孪生题），_on_interact 按此分流。"""
        plan = session.plan
        plan.setdefault("interactions", {})
        interaction_id = f"ix_{uuid.uuid4().hex[:12]}"
        form = decision.form
        # 复述卡无掺错时不得仍说「藏了一处错误」（真实会话实测文案矛盾）
        if (
            form == interactions.FORM_RESTATE
            and isinstance(spec, dict)
            and spec.get("flawed") is False
        ):
            prompt_lead = "我按读到的题意复述一遍——你看看有没有读错；都准确就点「全部正确」"
        public_spec = ix_judge.strip_private(spec)
        plan["interactions"][interaction_id] = {
            "form": form,
            "move": decision.move,
            "step": step_no,
            "spec": spec,
            "issued_at": datetime.now(UTC).isoformat(),
        }
        if entry_kind:
            plan["interactions"][interaction_id]["kind"] = entry_kind
        # 登记留最近 40 张（原 8 张在真实 27 轮会话里会把「回原题」要用的原卡挤掉；
        # 只存 spec 体积可控，40 足以覆盖单步长会话）
        if len(plan["interactions"]) > 40:
            for k in list(plan["interactions"].keys())[:-40]:
                plan["interactions"].pop(k, None)
        policy.record_interaction(
            plan, step_no, {"form": form, "reason": decision.reason, "move": decision.move}
        )
        card = {
            "card_type": "socratic_interaction",
            "session_id": str(session.id),
            "step_no": step_no,
            "interaction_id": interaction_id,
            "form": form,
            "move": decision.move,
            "stage": policy.get_stage(plan) or None,
            "prompt_lead": prompt_lead or prompts.IX_LEADS.get(form, ""),
            "spec": public_spec,
            "allow_text_fallback": True,
            "allow_skip": allow_skip,
            "skip_label": skip_label,
            "interaction_reason": decision.reason,
            # ---- V4 扩展（全 optional，DESIGN §3.2）----
            "form_source": form_source,
            "routing_reason": decision.reason,
        }
        if last_resort is not None:
            card["last_resort"] = last_resort
        if hints is not None:
            card["hints"] = hints
        if citations:
            card["citations"] = citations
        if degraded is not None:
            card["degraded"] = degraded
        # nudge_resume 聚焦未答交互卡的数据源（Z2/Z3 收尾卡 → 重发本卡）
        plan["last_interaction_card"] = deepcopy(card)
        return card

    def _traits_of(self, session: TutorSession, step: dict | None) -> dict:
        """题目/本步特征（choose_form D4 输入；V4 增 is_sign_judgment/
        has_interval_semantics——R-judge「判断时刻必按钮」的识别面）"""
        plan = session.plan or {}
        question = session.question_text or ""
        steps = plan.get("steps") or []
        fig = None
        if step is not None and isinstance(step, dict):
            fig = step.get("figure")
        blob = ""
        if step is not None and isinstance(step, dict):
            blob = str(step.get("assertion") or "") + str(step.get("reason") or "")
        # V5 A1：f'(x)=… + 单调/符号语境 → 用 sympy 真值表确认可发 numline(sign)
        _deriv_sign_ready = bool(
            "f'(x)" in blob
            and re.search(r"单调|符号|正负|区间", blob)
            and isinstance(step, dict)
            and ix_materials._sign_table_from_assertion(step) is not None
        )
        return {
            # T05 P1：has_figure 只看**本步**是否真有图。plan 级 figures_planned /
            # problem_source_sha256 只说明整题有图计划，若混入会让无图步骤选
            # annotate(figure)/figure_probe，物料失败后整步降级 expr_input。
            "has_figure": bool(fig),
            "is_wordy": len(question) >= 60 or question.count("，") + question.count(",") >= 4,
            "is_algebraic": bool(
                re.search(r"[a-zA-Z]\s*[=<>]|\^|\\frac|\\sqrt|[0-9]x|x[0-9]", question)
            ),
            "is_geometric": bool(
                re.search(r"三角形|△|圆|椭圆|双曲线|抛物线|棱|锥|几何|向量", question)
            ),
            "multi_solution": bool(plan.get("alt_solution")),
            "steps_count": len(steps),
            # ---- V4（DESIGN §4.2）：符号判断特征（词表单一事实源在 ix_materials）----
            "is_sign_judgment": bool(
                ix_materials.SIGN_JUDGMENT_RE.search(blob) or _deriv_sign_ready
            ),
            "has_interval_semantics": bool(
                ix_materials._INTERVAL_SEMANTICS_RE.search(blob) or _deriv_sign_ready
            ),
            # V5 P0-3：figure_probe 只在「function 图 + 有可点目标」时可下发
            # （FigureProbe 只采样 function 曲线，见 P3 Critic §1.2）
            "figure_probe_ready": bool(
                fig
                and ix_materials.figure_kind_of(fig) == "function"
                and ix_materials.figure_probe_points(fig)
            ),
            # V5 P4 §8.5：表征偏好（只用于等价候选排序，不覆盖安全规则）
            "pref_family": (plan.get("tier_snapshot") or {}).get("form_pref"),
        }

    def _last_perf_of(self, plan: dict, step_no: int) -> dict:
        """上一步表现（choose_form D5 输入；V4 补 stall_count/latency_ms/fragile）"""
        hist = plan.get("interaction_history") or []
        last_form = str((hist[-1] or {}).get("form") or "") if hist else ""
        node = routing.step_node(plan, step_no)
        return {
            "verdict": str(plan.get("last_verdict") or ""),
            "uptake": plan.get("last_uptake"),
            "form_used": last_form,
            "consecutive_same_form": policy.consecutive_same_form(plan) if last_form else 0,
            "hint_count": int((policy.step_state(plan, step_no) or {}).get("help_count") or 0),
            "hypothesis_stuck": policy.hypothesis_stuck(plan, step_no),
            "misconception": plan.get("last_misconception"),
            # ---- V4（DESIGN §5.1 D5 落实现）----
            "stall_count": int(node.get("stall_count") or 0),
            "latency_ms": int(plan.get("last_spent_ms") or 0),
            "fragile": bool(node.get("fragile")),
            # 2026-10-28：求助态随上一轮进 choose_form——熟手撤架/自由文本不得吃掉求助学生
            "help_signal": bool(plan.get("last_help_signal")),
            # V5 快速通道：easy+T2+ 答对后不再追加 selfex 寒暄
            "fast_path": bool(plan.get("fast_path")),
        }

    async def _emit_reading_act1(
        self, session: TutorSession, ctx: SkillContext, *, image_file_ids: list[str] | None = None
    ) -> AsyncGenerator[dict, None]:
        """读题第一幕「把题读进眼睛」：R1-R3 按题目特征三选一——有图→annotate(figure)；
        纯文字长题→triage；短题→annotate(tokens)。绝不发选项卡（红线 a）。"""
        plan = session.plan
        question = session.question_text or ""
        reading_plan = plan.get("reading_plan") or {}
        reading_lead = str(reading_plan.get("reading_lead") or "")
        reading_task = str(reading_plan.get("reading_task") or "") or reading_lead
        reading_focus = [
            str(x) for x in (reading_plan.get("reading_focus") or []) if str(x).strip()
        ]
        reading_n = int(reading_plan.get("n_expected") or len(reading_focus) or 2)
        tier = policy.current_tier(plan)
        traits = self._traits_of(session, None)
        # 学生上传了原题图：读题第一幕优先在原图上圈画（lasso），
        # 不再把 OCR 文本用正则切成词块冒充“LLM 读题”。
        if image_file_ids:
            traits = {**traits, "has_figure": True}
        decision = interactions.choose_form(
            phase=policy.PHASE_OPENING,
            stage=policy.STAGE_READING,
            move="mark",
            tier=tier,
            traits=traits,
            last_perf=self._last_perf_of(plan, 0),
            history=plan.get("interaction_history"),
        )
        yield {
            "type": "status",
            "data": {"stage": "reading", "text": "正在读题…"},
        }
        spec = None
        try:
            if (
                decision.form == interactions.FORM_ANNOTATE
                and decision.params.get("mode") == "figure"
                and image_file_ids
            ):
                # R1 有图题：上传原题照片上圈画（lasso——多模态判定在 _on_interact 层）
                spec = {
                    "mode": "lasso",
                    "canvas": {"type": "image", "file_id": image_file_ids[0]},
                    "targets_hint": reading_focus
                    or ["题目告诉你的位置", "关键点/线", "要求的对象"],
                    "n_expected": reading_n,
                    "_targets": [],
                }
            elif spec is None and decision.form == interactions.FORM_TRIAGE:
                spec = await ix_materials.build_triage_spec(
                    self._material_chat(ctx),
                    question,
                    plan=plan,
                    current_step=1,
                    distractors=int(decision.params.get("distractors") or 1),
                    pre_sorted=int(decision.params.get("pre_sorted") or 0),
                )
            if spec is None:
                # 回落 R3 tokens 划选（triage 失败/短题/无图）
                decision = interactions.choose_form(
                    phase=policy.PHASE_OPENING,
                    stage=policy.STAGE_READING,
                    move="mark",
                    tier=tier,
                    traits={**traits, "has_figure": False, "is_wordy": False},
                    last_perf=self._last_perf_of(plan, 0),
                    history=plan.get("interaction_history"),
                )
                spec = await ix_materials.build_annotate_tokens_spec(
                    self._material_chat(ctx),
                    question,
                    plan=plan,
                    current_step=1,
                    reading_plan=reading_plan,
                )
        except Exception as e:  # noqa: BLE001 物料失败 fail-open（§14：词表兜底已在 materials 内）
            logger.info("socratic.reading_act1_material_failed", error=str(e)[:120])
            spec = None
        plan.setdefault("reading", {})
        plan["reading"]["act"] = 1
        if spec is None:
            # 物料全失败（题干过短等）：直接进第二幕复述反转（读题理解仍发生）
            plan["reading"]["act"] = 2
            self._touch_plan(session)
            await self._commit_plan_safely(session, ctx)
            async for ev in self._emit_reading_act2(session, ctx):
                yield ev
            return
        card = self._issue_interaction(
            session,
            decision=decision,
            spec=spec,
            prompt_lead=reading_task,
            step_no=0,
            allow_skip=True,
            skip_label="我读完了，直接开始",
        )
        # 立即提交（断流保护 + 释放行锁）。求解未完成时只合并运行键，绝不整列写
        # plan——后台求解的 steps 由它自己的原子合并拥有。
        await self._commit_plan_safely(session, ctx)
        yield {
            "type": "token",
            "data": {"text": reading_lead or prompts.IX_LEADS.get(decision.form, "")},
        }
        yield {"type": "card", "data": card}

    async def _emit_reading_act2(
        self, session: TutorSession, ctx: SkillContext
    ) -> AsyncGenerator[dict, None]:
        """读题第二幕「我读到的题意，你来当老师」（W2 复述-批改反转）：
        AI 复述题意故意掺 1 处轻度误读，学生点错句——每会话 ≤1 次掺错。"""
        plan = session.plan
        reading = plan.setdefault("reading", {})
        inject = not reading.get("no_flaw") and not reading.get("flaw_used")
        spec = None
        try:
            spec = await ix_materials.build_restate_spec(
                self._material_chat(ctx),
                session.question_text or "",
                None,
                plan=plan,
                current_step=1,
                rng_seed=int(reading.get("retry_count") or 0) + int(session.current_step or 1),
                inject_flaw=inject,
            )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.reading_act2_material_failed", error=str(e)[:120])
        if spec is None:
            # 画像也失败：读题不设门槛惩罚——直接进 planning（§2.2 状态图 miss 语义）
            reading["act"] = 3
            self._touch_plan(session)
            await self._commit_plan_safely(session, ctx)
            async for ev in self._enter_planning(session, ctx, {}):
                yield ev
            return
        if inject and spec.get("flawed"):
            reading["flaw_used"] = True
        reading["act"] = 2
        reading["flawed"] = bool(spec.get("flawed"))
        decision = interactions.choose_form(
            phase=policy.PHASE_OPENING,
            stage=policy.STAGE_READING,
            move="clarify",
            tier=policy.current_tier(plan),
            traits=self._traits_of(session, None),
            last_perf=self._last_perf_of(plan, 0),
            history=plan.get("interaction_history"),
        )
        card = self._issue_interaction(
            session,
            decision=decision,
            spec=spec,
            step_no=0,
            allow_skip=True,
            skip_label="看不出来，直接开始",
        )
        self._touch_plan(session)
        await self._commit_plan_safely(session, ctx)
        yield {
            "type": "token",
            "data": {
                "text": (
                    "我把读到的题意复述一遍——里面有一处我故意读歪了，你来当老师挑错："
                    if spec.get("flawed")
                    else "我把读到的题意复述一遍——你看看有没有读错；都准确就点「全部正确」："
                )
            },
        }
        yield {"type": "card", "data": card}

    async def _on_reading_interact(
        self,
        session: TutorSession,
        verdict: str,
        judge: dict,
        form: str,
        ctx: SkillContext,
        meta: dict[str, Any],
    ) -> AsyncGenerator[dict, None]:
        """reading 应答推进（§3.2 判定质量 → advance_reading_stage）"""
        plan = session.plan
        reading = plan.setdefault("reading", {})
        act = int(reading.get("act") or 1)
        if act == 1:
            quality = {"correct": "complete", "partial": "partial"}.get(verdict, "miss")
            nxt = policy.advance_reading_stage(plan, quality)
            if nxt == "retry_act1":
                reading["retry_count"] = int(reading.get("retry_count") or 0) + 1
                self._touch_plan(session)
                await self._commit_plan_safely(session, ctx)
                yield {
                    "type": "token",
                    "data": {"text": "条件还没抓全——没关系，我们把题再读一遍，这次我不再绕弯子。"},
                }
                async for ev in self._emit_reading_act1(session, ctx):
                    yield ev
                return
            if nxt == "act2":
                # V5 快速通道：solve 已就绪且 easy∧T2+ → 跳过复述/planning，直接首步
                if not plan.get("solve_pending") and policy.should_fast_path(
                    plan, policy.current_tier(plan)
                ):
                    plan["fast_path"] = True
                    meta["routing_reason"] = "rt_fast_path"
                    self._touch_plan(session)
                    await self._commit_plan_safely(session, ctx)
                    yield {
                        "type": "token",
                        "data": {"text": "条件抓到了。这题你有底子，直接上手；卡住我再拆。"},
                    }
                    async for ev in self._enter_planning(session, ctx, meta):
                        yield ev
                    return
                self._touch_plan(session)
                await self._commit_plan_safely(session, ctx)
                yield {
                    "type": "token",
                    "data": {"text": "不错，条件基本都在你眼里了。现在轮到你当老师——"},
                }
                async for ev in self._emit_reading_act2(session, ctx):
                    yield ev
                return
        if act == 2 and form == interactions.FORM_RESTATE:
            flawed = bool(reading.get("flawed"))
            if verdict == "correct":
                reading["act"] = 3
                self._touch_plan(session)
                await self._commit_plan_safely(session, ctx)
                yield {
                    "type": "token",
                    "data": {
                        "text": (
                            "抓到了！那一处确实容易看歪。读题这关你过了——我们开始拆解思路。"
                            if flawed
                            else "确认无误——这次我读得全对，你也核对过了。读题这关过了，我们开始拆解思路。"
                        )
                    },
                }
                async for ev in self._enter_planning(session, ctx, meta):
                    yield ev
                return
            # 没挑出（wrong/partial）：AI 自我修正 + 解释，不计 wrong（防挫败）；
            # 该误读 = 第一次学情采样（reading 误概念证据，挂首步假设队列）。
            # 无掺错时学生属于「误报」，不写 reading 误概念种子。
            reading["act"] = 3
            if flawed:
                reading["hypothesis_seed"] = {
                    "misconception": "reading",
                    "error_move": "复述挑错未命中（读题偏差）",
                }
            self._touch_plan(session)
            await self._commit_plan_safely(session, ctx)
            yield {
                "type": "token",
                "data": {
                    "text": (
                        "其实我刚才有一句读歪了——正是那处最容易看错的地方（这正是很多人栽跟头的点）。"
                        "我把它修正了。这关不算你错，我们进下一步。"
                        if flawed
                        else "其实这次我没有读错——你指的那句是准确的。愿意逐句核对是好事，我们进下一步。"
                    )
                },
            }
            async for ev in self._enter_planning(session, ctx, meta):
                yield ev
            return
        # 非预期阶段：防御性放行 planning
        reading["act"] = 3
        self._touch_plan(session)
        async for ev in self._enter_planning(session, ctx, meta):
            yield ev

    # ---------- V3 planning（§3.2 第三幕：拆解建模） ----------

    async def _enter_planning(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """planning 门槛：等待求解就绪（§3.1 ⑦）→ detour/placement 门控（⑧）→
        按 tier 发 planning 形式（T0 worked example→cloze / T1-T2 sequence /
        T3 route_commit 或免排直接进 guiding）。"""
        plan = session.plan
        # v4：在线 move 引擎接管，不再等整题求解后按 steps 索引发 planning 卡
        from app.skills.socratic_solver.guided_v4.engine import enter_guiding, is_v4_session

        if is_v4_session(session):
            async for ev in enter_guiding(self, session, ctx, meta):
                yield ev
            return
        # ① 等待求解（有界；未完成先给诚实 status，超时走 degraded）
        if plan.get("solve_pending"):
            # T05 三轮复审：先提交本轮运行键并释放行锁，再等待后台写回。否则
            # 请求未提交的 plan UPDATE 会阻塞后台 commit，后台又在等请求 drain，
            # 形成生产 150s+150s 的锁环。提交走 JSONB 运行键合并，不碰 steps。
            await self._commit_plan_safely(session, ctx)
            plan = session.plan or {}
            yield {
                "type": "status",
                "data": {
                    "stage": "solving",
                    "text": "老师也在做自己的解法——你先排思路骨架，我马上回来。",
                },
            }
            ready = await self._await_solve_ready(session, ctx)
            if not ready:
                session.status = STATUS_DEGRADED
                session.completed_at = datetime.now(UTC)
                await ctx.db.flush()
                reason = (session.plan or {}).get("degrade_reason") or "llm_unavailable"
                yield {
                    "type": "token",
                    "data": {"text": prompts.DEGRADED_TEXTS.get(reason, prompts.DEGRADED_TEXT)},
                }
                yield {
                    "type": "card",
                    "data": {
                        "card_type": "socratic_degraded",
                        "session_id": str(session.id),
                        "reason": reason,
                    },
                }
                meta.update({"degraded": True, "degrade_reason": reason, "confidence": 0.3})
                return
            plan = session.plan
        if plan.get("solve_failed"):
            reason = plan.get("degrade_reason") or "llm_unavailable"
            session.status = STATUS_DEGRADED
            session.completed_at = datetime.now(UTC)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": prompts.DEGRADED_TEXTS.get(reason, prompts.DEGRADED_TEXT)},
            }
            yield {
                "type": "card",
                "data": {
                    "card_type": "socratic_degraded",
                    "session_id": str(session.id),
                    "reason": reason,
                },
            }
            meta.update({"degraded": True, "degrade_reason": reason})
            return
        meta.update(
            {
                "steps_count": len(plan.get("steps") or []),
                "verified": bool(plan.get("verified")),
                "difficulty": plan.get("difficulty", "medium"),
            }
        )
        # reading 误概念种子挂首步假设队列（steps 现在就绪）
        seed = (plan.get("reading") or {}).get("hypothesis_seed")
        if (
            seed
            and plan.get("steps")
            and policy.record_hypothesis(plan, 1, seed.get("misconception"), seed.get("error_move"))
        ):
            (plan.get("reading") or {}).pop("hypothesis_seed", None)
        # ② 开场 detour 门控 / placement（原 _opening_gate_detour，V2 §3.5 触发器 1 KEEP）。
        # 防重发守卫：placement/detour 已 active 时不重复触发（由既有分流收束状态）
        first_kp = (plan.get("steps") or [{}])[0]
        if (
            self._active_placement(plan) is None
            and policy.active_detour(plan) is None
            and (first_kp.get("kp_name") or first_kp.get("kp_code"))
        ):
            detour_events = await self._opening_gate_detour(session, ctx)
            if detour_events is not None:
                self._touch_plan(session)
                await ctx.db.flush()
                for ev in detour_events:
                    yield ev
                return
        tier = policy.current_tier(plan)
        # V5 简单题快速通道（P4 §8.4）：easy∧T2+ 跳过 planning，直接进首步；
        # 读题第二幕若已跳过（solve 就绪时），整题交互从 6+ 降到 ≤3。
        if policy.should_fast_path(plan, tier):
            plan["fast_path"] = True
            meta["routing_reason"] = "rt_fast_path"
            yield {
                "type": "token",
                "data": {"text": "这题你有底子，直接做；卡住我再拆小。"},
            }
            async for ev in self._enter_guiding_first_step(session, ctx):
                yield ev
            return
        policy.set_stage(plan, policy.STAGE_PLANNING)
        traits = self._traits_of(session, None)
        steps = plan.get("steps") or []
        if len(steps) < 2:
            # 单步题：无思路地图可排——直接进 guiding（planning 无意义）
            async for ev in self._enter_guiding_first_step(session, ctx):
                yield ev
            return
        move = (
            "demonstrate"
            if tier == policy.TIER_COLD
            else ("commit" if tier == policy.TIER_PROFICIENT else "sequence")
        )
        decision = interactions.choose_form(
            phase=policy.PHASE_OPENING,
            stage=policy.STAGE_PLANNING,
            move=move,
            tier=tier,
            traits=traits,
            last_perf=self._last_perf_of(plan, 0),
            history=plan.get("interaction_history"),
        )
        spec = None
        try:
            if decision.form == interactions.FORM_SEQUENCE:
                spec = await ix_materials.build_sequence_spec(
                    self._material_chat(ctx),
                    session.question_text or "",
                    steps,
                    plan=plan,
                    current_step=1,
                    distractors=int(decision.params.get("distractors") or 1),
                )
            elif decision.form == interactions.FORM_ROUTE:
                spec = await ix_materials.build_route_commit_spec(
                    self._material_chat(ctx),
                    session.question_text or "",
                    plan=plan,
                    current_step=1,
                    alt_solution=str(plan.get("alt_solution") or ""),
                )
            elif decision.form == interactions.FORM_CLOZE:
                spec = ix_materials.build_cloze_spec(
                    steps[0],
                    blanks=int(decision.params.get("blanks") or 2),
                    mode=str(decision.params.get("mode") or ""),
                    plan=plan,
                    current_step=1,
                )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.planning_material_failed", error=str(e)[:120])
            spec = None
        if spec is None:
            # T05 review：planning 物料失败（多公式断言被唯一式守卫降级后，
            # worked-example cloze 会返回 None）不能静默跳过 planning 直接进
            # guiding——否则本轮学生文本会被当成第 1 步作答判分并推进，实测
            # figure 旅程因此多出 1 个 figure、步骤提前一步。改为发 free_text
            # 规划卡：下一轮文本按既有规则进 guiding 首步，不判分、不计步。
            reason = prompts.LAST_RESORT_REASONS.get("rt_material_failed") or {}
            yield {
                "type": "token",
                "data": {"text": "动笔前先用一句话说说你打算先做什么、再做什么。"},
            }
            yield {
                "type": "card",
                "data": self._issue_interaction(
                    session,
                    decision=FormDecision(
                        form=interactions.FORM_FREE_TEXT,
                        move=move,
                        reason=f"{decision.reason}→free_text[planning_material_failed]",
                    ),
                    spec={"prompt": "说说这道题你打算先做什么、再做什么。"},
                    step_no=0,
                    allow_skip=True,
                    skip_label="直接开始做",
                    last_resort={
                        "reason_code": "rt_material_failed",
                        "reason_zh": reason.get("reason_zh") or "这一小步的互动材料没准备好",
                        "keypad": reason.get("keypad") or [],
                    },
                    form_source="fallback",
                ),
            }
            return
        self._touch_plan(session)
        await ctx.db.flush()
        yield {
            "type": "token",
            "data": {
                "text": "题目读透了。动笔前先把思路排个队——想通再算，少走弯路（也可以点「直接开始做」）。"
            },
        }
        yield {
            "type": "card",
            "data": self._issue_interaction(
                session,
                decision=decision,
                spec=spec,
                step_no=0,
                allow_skip=True,
                skip_label="直接开始做",
            ),
        }

    async def _on_planning_interact(
        self,
        session: TutorSession,
        verdict: str,
        judge: dict,
        form: str,
        ctx: SkillContext,
        meta: dict[str, Any],
    ) -> AsyncGenerator[dict, None]:
        """planning 应答：sequence/route_commit/cloze 判定 → 通过进 guiding；partial 追问。"""
        plan = session.plan
        if form == interactions.FORM_ROUTE:
            detail = judge.get("form_detail") or {}
            policy.record_wager(plan, str(detail.get("wager") or ""), detail.get("reason_index"))
            # §5.5：reason 错选 → 心智模型编码入 hypotheses（押注不判分，理由选偏是证据；
            # 挂 steps[0]——planning 无独立步槽，进 guiding 首步由剧本消费）
            if detail.get("reason_ok") is False and detail.get("maps_to"):
                policy.record_hypothesis(plan, 1, detail.get("maps_to"), "押注理由选偏")
            self._touch_plan(session)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "押注记下了——我们沿你押的路线实走，走不通再回头看这个决定。"},
            }
            async for ev in self._enter_guiding_first_step(session, ctx):
                yield ev
            return
        if verdict == "correct":
            yield {"type": "token", "data": {"text": "思路链是通的——开始动手，一步一步来。"}}
            async for ev in self._enter_guiding_first_step(session, ctx):
                yield ev
            return
        if verdict == "partial":
            # §5.4：误选干扰卡 → 该卡绑定误概念入 hypotheses（判定器已给
            # misconception=logic + picked_distractors；挂 steps[0] 供 guiding 剧本消费）
            if (judge.get("form_detail") or {}).get("picked_distractors") and judge.get(
                "misconception"
            ):
                policy.record_hypothesis(
                    plan, 1, judge.get("misconception"), "把弯路卡排进了推理链"
                )
                self._touch_plan(session)
            probe = judge.get("probe_question") or "推理链在哪断了？把那张卡往前挪一位试试。"
            yield {"type": "token", "data": {"text": probe}}
            yield {"type": "card", "data": await self._progress_card(session, "partial", ctx)}
            return
        # wrong：planning 失败不惩罚——直接进 guiding（在推导中修正思路）
        yield {"type": "token", "data": {"text": "顺序有点问题——没关系，我们在做题里把它捋顺。"}}
        async for ev in self._enter_guiding_first_step(session, ctx):
            yield ev

    async def _enter_guiding_first_step(
        self, session: TutorSession, ctx: SkillContext
    ) -> AsyncGenerator[dict, None]:
        """planning 通过/跳过后进 guiding 首步：choose_form 决定形式（红线 b——
        替换原「引导文本+选项单发」硬编码路径；choice 形式走既有 socratic_step_choice 协议）。"""
        plan = session.plan
        policy.set_stage(plan, "")
        policy.set_phase(
            plan, policy.PHASE_OPENING
        )  # 首次真实作答被判定时才进 guiding（KEEP 语义）
        steps = plan.get("steps") or []
        if not steps:
            yield {"type": "token", "data": {"text": prompts.DETOUR_UNAVAILABLE_TEXT}}
            # RC2（无卡回合清零）：无步可进也是对话回合——nudge 卡收尾（不裸文本结束）
            async for ev in self._nudge_card_events(session, lead="先看看题目本身"):
                yield ev
            return
        step = steps[0]
        tier = policy.current_tier(plan)
        decision = interactions.choose_form(
            phase=policy.PHASE_OPENING,
            stage="",
            move="elicit",
            tier=tier,
            traits=self._traits_of(session, step),
            scaffold_pos=int(step.get("scaffold_pos") or 0),
            last_perf=self._last_perf_of(plan, 1),
            history=plan.get("interaction_history"),
        )
        yield {"type": "status", "data": {"stage": "guiding", "text": "开始解题——第 1 步。"}}
        profile = await self._profile_text(ctx)
        teaching = await self._teaching_context(session, step, ctx)
        async for event in self._stream_student_text(
            ctx,
            session,
            messages=[
                {
                    "role": "user",
                    "content": self._guide_content(
                        prompts.GUIDE_OPENING.format(
                            question=session.question_text,
                            profile=profile,
                            teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                            assertion=step["assertion"],
                            reason=step["reason"],
                            leak_rule=prompts.LEAK_RULE,
                        ),
                        session,
                        1,
                    ),
                }
            ],
            fallback=prompts.FALLBACK_GUIDE_TEXT,
            scene="socratic_guide",
            extra_note=prompts.GUIDE_HARD_NOTE if plan.get("difficulty") == "hard" else "",
        ):
            yield event
        async for event in self._figure_events(session, 1, frame_limit=1):
            yield event
        async for event in self._issue_step_interaction(session, step, 1, decision, ctx):
            yield event
        self._touch_plan(session)
        await ctx.db.flush()

    async def _issue_step_interaction(
        self, session: TutorSession, step: dict, step_no: int, decision: Any, ctx: SkillContext
    ) -> AsyncGenerator[dict, None]:
        """按 choose_form 决策发本步作答交互（R9/R10/R11 assemble/annotate/cloze、
        V4 R-judge binary/numline 等）；
        choice → 既有 socratic_step_choice 协议（下发权收编进选择器，组件协议 KEEP）。
        V4（DESIGN §3.4 REPLACE main.py:1419）：物料失败 → 依序降级重试 build_* 链 →
        终极兜底 build_expr_input_spec（程序化，从断言提目标式）→ 仍失败才发 free_text
        卡（带 last_resort.reason_code=rt_material_failed + keypad）——「spec is None
        → return 不发卡」行为被 R1 废除：判定回合结构化卡出现率必须 100%。"""
        plan = session.plan
        # 全局教材切片：每张步骤卡带 1-2 条真实教材出处（RAG 失败 fail-open）
        citations = await self._step_citations(session, step, step_no, ctx)
        # 入场即初始化本步 BKT 节点（p_known 首值 = tier_snapshot 掌握，无记录 0.3）
        routing.init_step_node(plan, step_no, self._p_known_prior(plan))
        if policy.form_disabled(plan, decision.form):
            # RC2（无卡回合清零）：单形态熔断命中不再裸 return——避选一次（把被禁
            # 形式注入 D5 输入触发 R20 反疲劳轮换），仍命中 → T18 降级链必发卡
            decision = interactions.choose_form(
                phase=policy.get_phase(plan),
                stage=policy.get_stage(plan),
                move=decision.move,
                tier=policy.current_tier(plan),
                traits=self._traits_of(session, step),
                scaffold_pos=int(step.get("scaffold_pos") or 0),
                last_perf={
                    **self._last_perf_of(plan, step_no),
                    "form_used": decision.form,
                    "consecutive_same_form": 1,
                },
                history=plan.get("interaction_history"),
            )
            if policy.form_disabled(plan, decision.form):
                async for ev in self._issue_t18_fallback(
                    session, step, step_no, decision, citations=citations
                ):
                    yield ev
                return
        spec = None
        effective_form = decision.form  # V4：降级链改变形式时卡面/判定必须用实际形式
        try:
            if decision.form == interactions.FORM_ASSEMBLE:
                prev = (plan.get("steps") or [])[step_no - 2] if step_no >= 2 else None
                spec = ix_materials.build_assemble_spec(
                    step,
                    prev,
                    palette_size=int(decision.params.get("palette_size") or 8),
                    plan=plan,
                    current_step=step_no,
                )
            elif decision.form == interactions.FORM_CLOZE:
                spec = ix_materials.build_cloze_spec(
                    step,
                    blanks=int(decision.params.get("blanks") or 2),
                    mode=str(decision.params.get("mode") or ""),
                    plan=plan,
                    current_step=step_no,
                )
            elif decision.form == interactions.FORM_BINARY:
                spec = ix_materials.build_binary_spec(step, plan=plan, current_step=step_no)
                if spec is None:
                    # 判断时刻物料失败 → numline → cloze 降级链（保持判断语义）
                    spec = ix_materials.build_numline_spec(step, plan=plan, current_step=step_no)
                    if spec is not None:
                        effective_form = interactions.FORM_NUMLINE
                if spec is None:
                    spec = ix_materials.build_cloze_spec(
                        step, blanks=1, plan=plan, current_step=step_no
                    )
                    if spec is not None:
                        effective_form = interactions.FORM_CLOZE
            elif decision.form == interactions.FORM_NUMLINE:
                spec = ix_materials.build_numline_spec(
                    step,
                    mode=str(decision.params.get("mode") or "sign"),
                    plan=plan,
                    current_step=step_no,
                )
                if spec is None:
                    spec = ix_materials.build_binary_spec(step, plan=plan, current_step=step_no)
                    if spec is not None:
                        effective_form = interactions.FORM_BINARY
            elif decision.form == interactions.FORM_FIGURE_PROBE:
                fig = step.get("figure") if isinstance(step.get("figure"), dict) else None
                spec = ix_materials.build_figure_probe_spec(
                    step, fig, plan=plan, current_step=step_no
                )
                if spec is None:
                    spec = ix_materials.build_numline_spec(step, plan=plan, current_step=step_no)
                    if spec is not None:
                        effective_form = interactions.FORM_NUMLINE
            elif decision.form == interactions.FORM_EXPR_INPUT:
                spec = ix_materials.build_expr_input_spec(step, plan=plan, current_step=step_no)
            elif decision.form == interactions.FORM_CHOICE:
                choices = await self._step_choices(session.question_text or "", step, ctx)
                if choices:
                    st = policy.step_state(plan, step_no)
                    st["choice_issued"] = True
                    st["choices"] = choices
                    yield {
                        "type": "card",
                        "data": {
                            "card_type": "socratic_step_choice",
                            "session_id": str(session.id),
                            "step_no": step_no,
                            "options": choices,
                            "single_issue": True,
                            "kind": "opener",
                        },
                    }
                else:
                    # choice 物料失败 → 不落裸文本，走 T18 降级链出结构化卡
                    async for ev in self._issue_t18_fallback(
                        session, step, step_no, decision, citations=citations
                    ):
                        yield ev
                return
        except Exception as e:  # noqa: BLE001
            logger.info(
                "socratic.step_interaction_material_failed", form=decision.form, error=str(e)[:120]
            )
            spec = None
        if spec is None:
            if decision.form == interactions.FORM_FREE_TEXT:
                # §3.3 四语境之一：R13/R14 熟手撤架（rt_expert_withdraw）——
                # free_text 卡必带 last_resort 理由标签（keypad 空）
                reason = prompts.LAST_RESORT_REASONS.get("rt_expert_withdraw") or {}
                yield {
                    "type": "card",
                    "data": self._issue_interaction(
                        session,
                        decision=decision,
                        # T05 P0：不得把断言（本步答案）截断后当学生可见 prompt
                        spec={"prompt": f"写出第 {step_no} 步的完整结论（文字或式子都可以）"},
                        step_no=step_no,
                        allow_skip=True,
                        skip_label="让我再想想",
                        last_resort={
                            "reason_code": "rt_expert_withdraw",
                            "reason_zh": reason.get("reason_zh")
                            or "你已经连续独立做对几步——这次直接用自己的话说思路",
                            "keypad": reason.get("keypad") or [],
                        },
                        form_source="fallback",
                        citations=citations,
                    ),
                }
                return
            # V4 T18 降级链（§3.4）：自由文本直返已被 R1 废除
            async for ev in self._issue_t18_fallback(
                session, step, step_no, decision, citations=citations
            ):
                yield ev
            return
        yield {
            "type": "card",
            "data": self._issue_interaction(
                session,
                decision=(
                    decision
                    if effective_form == decision.form
                    else FormDecision(
                        form=effective_form,
                        move=decision.move,
                        reason=f"{decision.reason}→{effective_form}",
                    )
                ),
                spec=spec,
                step_no=step_no,
                allow_skip=True,
                skip_label="不知道怎么"
                + ("拼" if effective_form == interactions.FORM_ASSEMBLE else "做"),
                citations=citations,
            ),
        }

    def _p_known_prior(self, plan: dict) -> float | None:
        """BKT 节点先验：tier_snapshot 的 bkt_p/mastery（开场已算），无则 None→0.3。"""
        snap = plan.get("tier_snapshot") if isinstance(plan.get("tier_snapshot"), dict) else {}
        return snap.get("bkt_p") or snap.get("mastery") if snap else None

    async def _issue_t18_fallback(
        self,
        session: TutorSession,
        step: dict,
        step_no: int,
        decision: Any,
        *,
        citations: list[dict] | None = None,
    ) -> AsyncGenerator[dict, None]:
        """T18 物料链全败兜底（DESIGN §3.3/§3.4）：expr_input（程序化，从断言提
        目标式，按题裁剪 keypad）→ 仍失败才落 free_text 卡，必带 last_resort
        理由标签（rt_material_failed）。这是 R1 唯一合法的打字主通道之一。"""
        plan = session.plan
        spec = None
        try:
            spec = ix_materials.build_expr_input_spec(step, plan=plan, current_step=step_no)
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.t18_expr_input_failed", error=str(e)[:120])
        if spec is not None:
            yield {
                "type": "card",
                "data": self._issue_interaction(
                    session,
                    decision=FormDecision(
                        form=interactions.FORM_EXPR_INPUT,
                        move=decision.move,
                        reason="T18→expr_input[rt_material_failed]",
                    ),
                    spec=spec,
                    citations=citations,
                    step_no=step_no,
                    allow_skip=True,
                    skip_label="不知道怎么写",
                ),
            }
            return
        # T05 P1：T18 物料失败必须可观测——至少记录为何落到 free_text，
        # 否则线上只有 rt_material_failed 一个笼统标签。
        logger.info(
            "socratic.t18_free_text_fallback",
            session_id=str(session.id),
            step_no=step_no,
            assertion_len=len(str(step.get("assertion") or "")),
            has_explicit_answer=bool(step.get("answer") or step.get("expr")),
        )
        reason = prompts.LAST_RESORT_REASONS.get("rt_material_failed") or {}
        yield {
            "type": "card",
            "data": self._issue_interaction(
                session,
                decision=FormDecision(
                    form=interactions.FORM_FREE_TEXT,
                    move=decision.move,
                    reason="T18→free_text[rt_material_failed]",
                ),
                citations=citations,
                # T05 P0：free_text prompt 不能截断言——断言就是本步答案，[:60]
                # 既泄题又把公式截断。用通用指令，判答由 LLM 对照完整断言完成。
                spec={"prompt": f"写出第 {step_no} 步的完整结论（文字或式子都可以）"},
                step_no=step_no,
                allow_skip=True,
                skip_label="跳过这一步",
                last_resort={
                    "reason_code": "rt_material_failed",
                    "reason_zh": reason.get("reason_zh") or "这一步需要你写出想法",
                    "keypad": reason.get("keypad") or [],
                },
                form_source="fallback",
            ),
        }

    # ========== 多轮跟进状态机 ==========

    async def _followup(
        self,
        session: TutorSession,
        message: str,
        tutor_action: str | None,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        _record: bool = True,
        tutor_step_no: int | None = None,
        client_msg_id: str | None = None,
        tutor_interaction: dict | None = None,
        attachment_text: str = "",
        image_file_ids: list[str] | None = None,
        thinking: bool = False,
    ) -> AsyncGenerator[dict, None]:
        plan = session.plan or {}
        # V2：幂等初始化策略状态（旧会话无 phase → 缺省 guiding，零迁移；DESIGN §6.5.6）
        policy.ensure_state(plan)
        meta["thinking"] = bool(thinking)
        # TA：所有后续消息（作答 / 提问 / 插话 / 交互提交）统一交给新引擎，
        # 必须在 V4 / policy 分支之前拦截；只认 plan.engine。
        from app.skills.socratic_solver.teaching_agent import engine as ta_engine

        if ta_engine.is_ta_session(session):
            async for ev in ta_engine.handle_message(
                self,
                session,
                message,
                tutor_action,
                ctx,
                meta,
                tutor_interaction=tutor_interaction,
                client_msg_id=client_msg_id,
                attachment_text=attachment_text,
                image_file_ids=image_file_ids or [],
            ):
                yield ev
            # 知识点精学：TA 真实收口（completed=掌握；revealed=看过答案）且
            # 旅程仍处于 guiding 时推进；旅程失败只记日志，绝不阻断原回答。
            if session.status in (STATUS_COMPLETED, STATUS_REVEALED):
                journey_card: dict[str, Any] | None = None
                try:
                    journey_card = await self._advance_journey_after_ta(session, ctx)
                except Exception as exc:  # noqa: BLE001 - 旅程是增强能力
                    logger.warning(
                        "socratic.journey_advance_failed",
                        session_id=str(session.id),
                        error=str(exc)[:200],
                    )
                    with contextlib.suppress(Exception):
                        await ctx.db.rollback()
                if journey_card:
                    yield {"type": "card", "data": journey_card}
            return
        # v4：reading 阶段仍由旧读题链路处理；读完进入 v4 后所有后续回合由新引擎接管
        from app.skills.socratic_solver.guided_v4.engine import handle_followup, is_v4_session

        if is_v4_session(session) and policy.get_stage(plan) != policy.STAGE_READING:
            async for ev in handle_followup(
                self,
                session,
                message,
                tutor_action,
                ctx,
                meta,
                tutor_interaction=tutor_interaction,
                client_msg_id=client_msg_id,
                attachment_text=attachment_text,
                image_file_ids=image_file_ids or [],
            ):
                yield ev
            return
        # T05 三轮复审：不在入口等待求解（生产求解按 95~108s 设计，等待只会
        # 超时后继续用旧 plan）。求解未完成时，本轮提交走 `_commit_plan_safely`
        # 的 JSONB 运行键原子合并——不会覆盖后台已写回的 steps；后台写回也只
        # 合并求解键。真正需要 steps 的 planning 门槛会在**提交释放行锁之后**
        # 等待求解（_enter_planning），因此不存在“请求持锁等后台”的锁环。
        # T05 P1-8：graded_step_no / _graded_form 不在此处冻结（interaction_history[-1]
        # 是「最后下发的新卡」，不是本轮实际判定形式）。由真正的判分点写入：
        # _on_attempt（interaction_form or free_text）与 _on_interact（登记卡的 form）。

        if tutor_action == "backtrack":
            async for event in self._on_backtrack(session, ctx, meta, tutor_step_no):
                yield event
            meta.update(
                {
                    "current_step": session.current_step,
                    "status": session.status,
                    "leak_blocked": int(plan.get("leak_blocked") or 0),
                }
            )
            self._merge_meta_socratic(meta, session.plan or {}, verdict=None)
            try:
                await self._commit_plan_safely(session, ctx)
            except Exception as e:  # noqa: BLE001
                logger.warning("socratic.followup_commit_failed", error=str(e)[:150])
                with contextlib.suppress(Exception):
                    await ctx.db.rollback()
            return

        # T05 二轮复审：planning 阶段的普通文本/规划卡主输入不是「第 1 步作答」。
        # 前端 free_text 卡固定发 tutor_action='attempt'，旧分流守卫要求
        # not tutor_action，导致规划文字被 _on_attempt 按 steps[0] 判分、写学情、
        # 消费轮次。这里在判答前截住，直接进 guiding 首步（不判分、不计步）。
        if (
            policy.get_stage(plan) == policy.STAGE_PLANNING
            and policy.get_phase(plan) == policy.PHASE_OPENING
            and tutor_action in (None, "attempt")
            and not tutor_interaction
        ):
            async for event in self._enter_guiding_first_step(session, ctx):
                yield event
            meta.update(
                {
                    "current_step": session.current_step,
                    "status": session.status,
                    "leak_blocked": int(plan.get("leak_blocked") or 0),
                }
            )
            self._merge_meta_socratic(meta, session.plan or {}, verdict=None)
            try:
                await self._commit_plan_safely(session, ctx)
            except Exception as e:  # noqa: BLE001
                logger.warning("socratic.followup_commit_failed", error=str(e)[:150])
                with contextlib.suppress(Exception):
                    await ctx.db.rollback()
            return

        # V3（CHAIN-DESIGN §5.10）：交互卡结构化作答判定网关——ix_judge 确定性判定
        # → 与 _on_attempt 同构 verdict 进 _on_attempt 既有分流（优先级不变）。未登记
        # interaction_id（防伪失败）→ 按普通文本走 _judge（兜底线，永不白屏）。
        if tutor_action == "interact":
            async for event in self._on_interact(
                session,
                message,
                ctx,
                meta,
                tutor_interaction=tutor_interaction or {},
                _record=_record,
                client_msg_id=client_msg_id,
            ):
                yield event
            meta.update(
                {
                    "current_step": session.current_step,
                    "hint_level": session.hint_level,
                    "status": session.status,
                    "leak_blocked": int(plan.get("leak_blocked") or 0),
                }
            )
            self._merge_meta_socratic(meta, session.plan or {}, verdict=meta.get("verdict"))
            try:
                await self._commit_plan_safely(session, ctx)
            except Exception as e:  # noqa: BLE001
                logger.warning("socratic.followup_commit_failed", error=str(e)[:150])
                with contextlib.suppress(Exception):
                    await ctx.db.rollback()
            return
        # V3（W7）：完成卡「出一道考考 AI」出口——会话复活进 transfer
        if tutor_action == "transfer":
            async for event in self._on_transfer_start(session, ctx, meta):
                yield event
            meta.update(
                {
                    "current_step": session.current_step,
                    "hint_level": session.hint_level,
                    "status": session.status,
                    "leak_blocked": int(plan.get("leak_blocked") or 0),
                }
            )
            self._merge_meta_socratic(meta, session.plan or {}, verdict=meta.get("verdict"))
            try:
                await self._commit_plan_safely(session, ctx)
            except Exception as e:  # noqa: BLE001
                logger.warning("socratic.followup_commit_failed", error=str(e)[:150])
                with contextlib.suppress(Exception):
                    await ctx.db.rollback()
            return

        # V3（§3.2 学生主权）：reading/planning 阶段的自由文本——不是交互回传时，
        # 明确的解题意图（含式子/够长）跳过读题拆解直接判答（与「直接开始做」按钮同款）；
        # 短确认/寒暄则温和提醒完成当前交互。旧会话（stage=""）零影响。
        stage = policy.get_stage(plan)
        if (
            stage in (policy.STAGE_READING, policy.STAGE_PLANNING)
            and policy.get_phase(plan) == policy.PHASE_OPENING
            and not tutor_action
        ):
            redirect = self._reading_text_redirect(message)
            if redirect == "guide":
                # 学生主权跳过读题——reading 首次长文本 → 进 planning 门槛（求解就绪 +
                # detour/placement 门控仍生效，冷启动诊断不被文本跳过绕过）；
                # planning 已在门内时再次长文本 = 明确要做题 → 直接进 guiding 首步
                # （防 planning 卡循环重发）
                if stage == policy.STAGE_READING:
                    if self._active_placement(plan) is not None:
                        # placement 已 active：文本作答走 _on_attempt 的 placement
                        # 分流判答（不得重发 placement 卡——防每轮重复开前测）
                        async for event in self._on_attempt(
                            session, message, ctx, meta, client_msg_id=client_msg_id
                        ):
                            yield event
                    else:
                        async for event in self._enter_planning(session, ctx, {}):
                            yield event
                else:
                    async for event in self._enter_guiding_first_step(session, ctx):
                        yield event
                meta.update(
                    {
                        "current_step": session.current_step,
                        "status": session.status,
                        "leak_blocked": int((session.plan or {}).get("leak_blocked") or 0),
                    }
                )
                self._merge_meta_socratic(meta, session.plan or {}, verdict=None)
                try:
                    await self._commit_plan_safely(session, ctx)
                except Exception as e:  # noqa: BLE001
                    logger.warning("socratic.followup_commit_failed", error=str(e)[:150])
                    with contextlib.suppress(Exception):
                        await ctx.db.rollback()
                return
            if redirect == "nudge":
                yield {
                    "type": "token",
                    "data": {
                        "text": "先把上面这一小步完成——点一点就行，30 秒的事。也可以点「跳过」。"
                    },
                }
                meta.update({"current_step": session.current_step, "status": session.status})
                self._merge_meta_socratic(meta, session.plan or {}, verdict=None)
                return

        meta.update(
            {
                "session_id": str(session.id),
                "steps_count": len(plan.get("steps") or []),
                "verified": bool(plan.get("verified")),
                "difficulty": plan.get("difficulty", "medium"),
            }
        )

        # 学生在已完成/已揭示的引导卡上回点历史选项：精确回到被点击的步骤继续，
        # 不能拿选项去开一道新题，也不能用最终步骤误判。
        if tutor_action == "attempt" and tutor_step_no and session.status != STATUS_ACTIVE:
            steps = plan.get("steps") or []
            if steps:
                session.status = STATUS_ACTIVE
                session.completed_at = None
                session.current_step = max(1, min(int(tutor_step_no), len(steps)))
                meta["resumed_step"] = session.current_step
                # V2（DESIGN §3.6 选项单发）：历史回点重放「当步已用过的」选项而非新生成
                if plan.get("phase") not in (policy.PHASE_WRAPPED,):
                    policy.set_phase(plan, policy.PHASE_GUIDING)
                replay = (policy.step_state(plan, session.current_step) or {}).get("choices")
                if replay:
                    yield {
                        "type": "card",
                        "data": {
                            "card_type": "socratic_step_choice",
                            "session_id": str(session.id),
                            "step_no": session.current_step,
                            "options": replay,
                            "single_issue": True,
                            "kind": "replay",
                        },
                    }
                    meta["replayed_choices"] = True
                    return
        elif (
            tutor_action == "attempt"
            and tutor_step_no
            and session.status == STATUS_ACTIVE
            and int(tutor_step_no) != session.current_step
        ):
            # 活跃会话里点了历史步骤的选项：不误判当前步骤，重放该步已用过的选项卡
            # （V2 单发纪律：绝不新生成）
            steps = plan.get("steps") or []
            if steps and 1 <= int(tutor_step_no) <= len(steps):
                replay = (policy.step_state(plan, session.current_step) or {}).get("choices")
                yield {
                    "type": "token",
                    "data": {"text": f"我们先聚焦当前第 {session.current_step} 步。"},
                }
                if replay:
                    yield {
                        "type": "card",
                        "data": {
                            "card_type": "socratic_step_choice",
                            "session_id": str(session.id),
                            "step": session.current_step,
                            "options": replay,
                            "single_issue": True,
                            "kind": "replay",
                        },
                    }
                else:
                    # 该步从未发过选项（如选项生成失败）：诚实聚焦文案收尾，不新生成
                    yield {
                        "type": "token",
                        "data": {"text": "这一步可以从哪儿入手？结合题目条件说说你的想法。"},
                    }
                meta["refocused_step"] = session.current_step
                return

        if tutor_action in ("hint", "answer", "answer_confirm") and session.status != STATUS_ACTIVE:
            # 已结束会话（revealed/completed）上的动作：幂等重发完整解答。
            # 纯读路径——不进入提示/确认状态机、不改 status/completed_at
            # （completed 会话不被改写成 revealed，outcome 与用时不被污染）；
            # 这是「结束后又点直接看答案」幻觉出题的修复分支（M2.2）。
            outcome = (
                "revealed"
                if session.status == STATUS_REVEALED
                else ("independent" if self._is_independent(session) else "guided")
            )
            async for event in self._stream_summary(session, outcome=outcome, ctx=ctx):
                yield event
            yield {"type": "card", "data": self._complete_card(session, outcome=outcome)}
            meta.update(
                {
                    "outcome": outcome,
                    "answer_requests": session.answer_requests,
                    "reemitted": True,
                }
            )
        elif tutor_action == "skip":
            # 2026-10-28：卡片跳过是阶段推进，不是作答（见 _on_skip_action）
            async for event in self._on_skip_action(session, message, ctx, meta):
                yield event
        elif tutor_action == "help":
            # V4（DESIGN A14/B6 ⑩）：「我没思路」按钮结构化求助——强信号等价接线：
            # 转为确定性求助文本走 _on_attempt（HELP_REQUEST_RE 命中 strong →
            # help_count+1 → bypass(T0b) 出口优先 → 未命中则 T4 求助诊断
            # （detour probe 先探测不放水）。决策表 reason 可回放（meta.routing_reason）。
            meta["help_action"] = True
            async for event in self._on_attempt(
                session,
                message or "我没思路",
                ctx,
                meta,
                _record=_record,
                client_msg_id=client_msg_id,
            ):
                yield event
        elif tutor_action == "nudge_resume":
            # V4（Z2/Z3/Z5）：nudge 卡「回到这一步」——聚焦未答交互卡（无对错判定）
            async for event in self._on_nudge_resume(session, ctx, meta):
                yield event
        elif tutor_action == "nudge_hint":
            # V4（Z2/Z3）：nudge 卡「给我点提示」——接既有 hint 通道
            async for event in self._on_nudge_hint(session, ctx, meta):
                yield event
        elif tutor_action == "demo_confirm":
            # V4（Z4/T-DEMO）：示范确认——进示范交互链（L3 子交互形式）
            async for event in self._on_demo_confirm(session, ctx, meta):
                yield event
        elif tutor_action == "demo_retry":
            # V4（T-DEMO 有限拒绝）：demo_deferrals+1（限 1 次）→ 再试一轮
            async for event in self._on_demo_retry(session, ctx, meta):
                yield event
        elif tutor_action == "hint":
            async for event in self._on_hint(session, ctx, meta):
                yield event
        elif tutor_action == "answer":
            # _record=False（regenerate）：只重放确认话术，不重复计数/写埋点事件
            if _record:
                session.answer_requests += 1
                # answer_request 事件落 events 表（ADR-033 / SSOT §8.7：计入提示依赖度，迭代05 B-P1-16）
                try:
                    from app.models.event import Event

                    ctx.db.add(
                        Event(
                            user_id=uuid.UUID(ctx.user_id),
                            event="answer_request",
                            props={
                                "session_id": str(session.id),
                                "count": session.answer_requests,
                                "current_step": session.current_step,
                            },
                        )
                    )
                except Exception as e:  # 埋点失败不阻断主链路
                    logger.warning("socratic.answer_request_event_failed", error=str(e)[:100])
                await ctx.db.flush()
            yield {"type": "token", "data": {"text": prompts.CONFIRM_ANSWER_TEXT}}
            yield {
                "type": "card",
                "data": {"card_type": "socratic_confirm_answer", "session_id": str(session.id)},
            }
            meta["answer_requests"] = session.answer_requests
        elif tutor_action == "answer_confirm":
            async for event in self._on_reveal(session, ctx, meta, _record=_record):
                yield event
        elif tutor_action == "detour_skip":
            # V2（DESIGN §6.1）：补课卡「跳过，看这步怎么做」→ detour=skipped →
            # 回原步强制工作示例档（不强迫绕行）。
            # G8：placement（开前测）active 时「跳过」= 跳过微评估 → 进 detour
            placement = self._active_placement(session.plan or {})
            if placement is not None:
                async for event in self._on_placement_skip(session, placement, ctx, meta):
                    yield event
            else:
                async for event in self._on_detour_skip(session, ctx, meta):
                    yield event
        elif tutor_action == "resume":
            # V2（DESIGN §6.1）：补课卡「回原题」→ detour 结束回原步（保持当前档）。
            # G8：placement active 时「回原题」= 不测也不补，直接开始做题（学生主权，
            # 受挫/求助门控仍兜底）——与 detour_skip（进 detour）语义区分
            placement = self._active_placement(session.plan or {})
            if placement is not None:
                async for event in self._on_placement_resume(session, placement, ctx, meta):
                    yield event
            else:
                async for event in self._on_detour_resume(session, ctx, meta):
                    yield event
        else:
            async for event in self._on_attempt(
                session, message, ctx, meta, _record=_record, client_msg_id=client_msg_id
            ):
                yield event

        meta.update(
            {
                "current_step": session.current_step,
                "hint_level": session.hint_level,
                "status": session.status,
                "leak_blocked": int(plan.get("leak_blocked") or 0),
            }
        )
        self._merge_meta_socratic(meta, session.plan or {}, verdict=meta.get("verdict"))
        # V2：policy 层对 plan/steps 的就地写入统一在此触发持久化（JSONB 原地变更
        # 不被追踪，见 _touch_plan）
        # 判答/提示/揭示后的状态推进持久化（断流保护，语义同 _new_problem 的提交点）
        try:
            await self._commit_plan_safely(session, ctx)
        except Exception as e:  # noqa: BLE001
            # 回滚防止事务进入 failed 态（后续 flush 会 PendingRollbackError，
            # 污染 _regenerate_followup 的快照恢复 flush）
            logger.warning("socratic.followup_commit_failed", error=str(e)[:150])
            with contextlib.suppress(Exception):
                await ctx.db.rollback()
            return
        # 评审修复：错因 AI 回填在主事务 commit 之后调度（_async_error_analysis 用
        # 独立 session，read committed 下必须等提交；learning-events 原模式即
        # BackgroundTasks=事务完成后执行）。任务失败不阻塞（其内部已吞异常）。
        pending_ids = meta.get("pending_error_analysis") or []
        if pending_ids:
            import asyncio as _asyncio

            from app.gateway.student_router import _async_error_analysis

            for rid in pending_ids:
                _asyncio.create_task(_async_error_analysis(str(rid)))
            meta.pop("pending_error_analysis", None)

    # ---------- V3 判定网关与 transfer（§5.10 / W7） ----------

    _INTERACT_MARK_RE = re.compile(
        r"^\s*[\[【](圈画|分拣|挑错|排序|押注|拼装|填空|找错|解释|跳过|作答)"
    )

    @staticmethod
    def _reading_text_redirect(message: str) -> str | None:
        """reading/planning 阶段自由文本分流：'guide'（解题意图→跳读题直接判答）/
        'nudge'（极短确认→提醒完成交互）/ None（正常进既有 followup 分流）。"""
        msg = (message or "").strip()
        if not msg:
            return None
        if len(msg) >= 8 or re.search(r"[=<>^√]|\d\s*[xXyY]|[xXyY]\s*\d", msg):
            return "guide"
        if len(msg) <= 2 and re.fullmatch(r"[好嗯哦啊呀行okOK]+", msg):
            return "nudge"
        return None

    async def _on_interact(
        self,
        session: TutorSession,
        message: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        tutor_interaction: dict,
        _record: bool = True,
        client_msg_id: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """交互卡结构化作答统一入口（§5.10）：interaction_id 防伪取回 → ix_judge
        确定性判定（assemble sympy 异步升级 / lasso 多模态在此层）→ 按 stage 分流：
        reading/planning/reflecting/transfer 状态机 或 _on_attempt 既有分流。"""
        plan = session.plan or {}
        plan["last_help_signal"] = False  # 结构化作答不是求助文本（2026-10-28 choose_form D5 输入）
        ix = tutor_interaction if isinstance(tutor_interaction, dict) else {}
        interaction_id = str(ix.get("interaction_id") or "")
        payload = ix.get("payload") if isinstance(ix.get("payload"), dict) else {}
        entry = (plan.get("interactions") or {}).get(interaction_id)
        stage = policy.get_stage(plan)
        phase = policy.get_phase(plan)
        if entry is None:
            # 防伪失败：按普通文本走 _judge（兜底线）；交互摘要标记剥离后仍是可判文本
            logger.info("socratic.interact_not_registered", interaction_id=interaction_id[:16])
            async for event in self._on_attempt(
                session, message, ctx, meta, _record=_record, client_msg_id=client_msg_id
            ):
                yield event
            return
        form = str(entry.get("form") or ix.get("form") or "")
        spec = entry.get("spec") or {}
        spent_ms = int(ix.get("spent_ms") or 0)
        # 跳过语义（allow_skip）：折半证据——wrong 但走温和追问（不惩罚路径）
        skipped = bool(payload.get("skipped"))
        verdict_dict = ix_judge.judge(form, spec, payload)
        if skipped:
            verdict_dict = {
                **verdict_dict,
                "verdict": "partial",
                "feedback_hint": "学生跳过了该交互——降粒度继续",
                "form_detail": {**(verdict_dict.get("form_detail") or {}), "skipped": True},
            }
        # assemble/cloze/expr_input 不匹配时的 sympy 异步升级（§5.6 hybrid：判定器确定性优先；
        # V4：expr_input 复用 _symbolic_upgrade 通道——归一化不等 → mathcheck.exprs_equivalent）
        detail = verdict_dict.get("form_detail") or {}
        if (
            form
            in (interactions.FORM_ASSEMBLE, interactions.FORM_CLOZE, interactions.FORM_EXPR_INPUT)
            and verdict_dict.get("verdict") in ("wrong", "partial")
            and (detail.get("needs_symbolic") or form == interactions.FORM_ASSEMBLE)
        ):
            upgraded = await self._symbolic_upgrade(form, spec, payload)
            if upgraded:
                verdict_dict = upgraded
        # annotate lasso 多模态判定（15s 超时回落 clarification；§5.1）
        if verdict_dict.get("verdict") == "clarification" and form == interactions.FORM_ANNOTATE:
            verdict_dict = await self._lasso_judge(session, spec, payload, ctx) or verdict_dict
        verdict = str(verdict_dict.get("verdict") or "partial")
        # V5 P6/B4：最小 artifact 回写（回原题/下一步复用产物的事实源）。
        # 不改变 current_step/scaffold，只在当前步留 payload/verdict 快照。
        try:
            _steps = plan.get("steps") or []
            if 1 <= int(session.current_step) <= len(_steps) and isinstance(
                _steps[session.current_step - 1], dict
            ):
                _arts = _steps[session.current_step - 1].setdefault("artifacts", [])
                _arts.append(
                    {
                        "interaction_id": interaction_id,
                        "form": form,
                        "payload": payload if isinstance(payload, dict) else {},
                        "verdict": verdict,
                        "form_detail": verdict_dict.get("form_detail") or {},
                        "produced_at": datetime.now(UTC).isoformat(),
                    }
                )
                if len(_arts) > 20:
                    del _arts[:-20]
        except Exception as e:  # noqa: BLE001 artifact 写入失败不阻塞主链
            logger.info("socratic.artifact_record_failed", error=str(e)[:120])
        # 学情遥测（§4.3 / §7.3）：verdict/uptake/misconception 记 plan 供 choose_form D5
        plan["last_verdict"] = verdict
        plan["last_uptake"] = verdict_dict.get("uptake")
        plan["last_misconception"] = verdict_dict.get("misconception")
        # V4（§5.6 数据飞轮）：spent_ms/edit_count 记 plan——record_step_outcome 与
        # 脆弱判定的输入（_on_attempt 的 bkt_turn 挂点消费）
        plan["last_spent_ms"] = int(spent_ms or 0)
        _edit_raw = payload.get("edit_count") if isinstance(payload, dict) else 0
        try:
            plan["last_edit_count"] = max(0, int(_edit_raw or 0))
        except (TypeError, ValueError):
            plan["last_edit_count"] = 0
        plan["last_feedback_hint"] = verdict_dict.get("feedback_hint")
        meta["verdict"] = verdict
        meta["misconception"] = verdict_dict.get("misconception")
        meta["error_move"] = verdict_dict.get("error_move")
        meta["interaction_form"] = form
        # T05 P1-8：本轮实际判定形式 = 登记的交互卡 form（不是最后下发的新卡）。
        # graded_step_no 只在卡片确实属于某个教学步骤（entry.step>=1）时写；
        # reading/planning 卡登记 step=0，不能冒充「刚判定了第 1 步」。
        if form:
            entry_step = int(entry.get("step") or 0)
            if entry_step >= 1:
                meta["graded_step_no"] = entry_step
            meta["_graded_form"] = form
            meta["_graded_form_reason"] = next(
                (
                    h.get("reason")
                    for h in reversed(plan.get("interaction_history") or [])
                    if isinstance(h, dict)
                    and h.get("form") == form
                    and int(h.get("step") or 0) == entry_step
                ),
                None,
            )
        meta["interaction_reason"] = next(
            (
                h.get("reason")
                for h in reversed(plan.get("interaction_history") or [])
                if isinstance(h, dict)
            ),
            None,
        )
        text_msg = message or ix_materials.text_summary(form, payload)
        logger.info(
            "socratic.interact_judged",
            session_id=str(session.id),
            form=form,
            verdict=verdict,
            stage=stage,
            skipped=skipped,
        )

        # ---- stage 分流 ----
        if str(entry.get("kind") or "") == "twin":
            # RC4/A8：孪生题交互回流（隔离判答——不落原步 recent_attempts/预算；
            # 通过 → 回归原步重发交互卡）
            async for ev in self._on_twin_attempt(
                session,
                entry,
                verdict,
                judge=verdict_dict,
                ctx=ctx,
                meta=meta,
                _record=_record,
                client_msg_id=client_msg_id,
                interaction_form=form,
            ):
                yield ev
            return
        if stage == policy.STAGE_READING and phase == policy.PHASE_OPENING:
            async for ev in self._on_reading_interact(
                session, verdict, verdict_dict, form, ctx, meta
            ):
                yield ev
            return
        if stage == policy.STAGE_PLANNING and phase == policy.PHASE_OPENING:
            async for ev in self._on_planning_interact(
                session, verdict, verdict_dict, form, ctx, meta
            ):
                yield ev
            return
        if phase == policy.PHASE_CONVERGING:
            # reflecting：selfex/回放后的任何回应放行（KEEP _on_soft_confirm 语义）；
            # selfex 结果记入 self_explanation；错选 maps_to 记假设（不惩罚）
            if verdict == "wrong" and (verdict_dict.get("form_detail") or {}).get("maps_to"):
                st = policy.step_state(plan, session.current_step)
                if st:
                    policy.record_hypothesis(
                        plan,
                        session.current_step,
                        verdict_dict.get("misconception"),
                        "复盘自我解释选偏",
                    )
            if form == interactions.FORM_SELFEX and verdict == "correct":
                opts = spec.get("options") or []
                chosen = payload.get("chosen")
                if isinstance(chosen, int) and 0 <= chosen < len(opts):
                    plan["self_explanation"] = str(opts[chosen].get("text") or "")[:200]
            async for ev in self._on_soft_confirm(session, text_msg, ctx, meta, _record=_record):
                yield ev
            return
        if stage == policy.STAGE_TRANSFER:
            async for ev in self._on_transfer_interact(
                session, verdict, verdict_dict, form, payload, ctx, meta
            ):
                yield ev
            return
        # guiding / detour：进 _on_attempt 既有分流（pre_judged 跳过 LLM 判答；
        # 分流优先级 detour > converging > placement > 出口短路 > 判答 全部不变）
        async for event in self._on_attempt(
            session,
            text_msg,
            ctx,
            meta,
            _record=_record,
            client_msg_id=client_msg_id,
            pre_judged=(verdict, verdict_dict),
            interaction_form=form,
            interaction_payload=payload,
            spent_ms=spent_ms,
        ):
            yield event

    async def _symbolic_upgrade(self, form: str, spec: dict, payload: dict) -> dict | None:
        """assemble/cloze/expr_input 的 sympy 异步升级（§5.6：normalize 不等时走沙箱等价再判一次）"""
        answers = spec.get("_answers") or {}
        try:
            if form == interactions.FORM_ASSEMBLE:
                got = payload.get("s1") or {}
                latex = str((got.get("latex") if isinstance(got, dict) else got) or "").strip()
                expect = str(answers.get("s1") or "")
                if latex and expect:
                    eq = await mathcheck.exprs_equivalent(
                        latex, expect, equivalence_fn=check_equivalence
                    )
                    if eq:
                        return {
                            "verdict": "correct",
                            "misconception": None,
                            "feedback_hint": None,
                            "error_move": None,
                            "evidence_quote": None,
                            "probe_question": None,
                            "uptake": "absorbed",
                            "hypothesis_kp": None,
                            "via": "ix_assemble+sympy",
                            "form_detail": {"symbolic_upgraded": True},
                        }
            elif form == interactions.FORM_EXPR_INPUT:
                # V4（§4.1 expr_input）：latex 归一化不等 → CAS 等价升级（同一判定服务）
                latex = str(payload.get("latex") or "").strip()
                expect = str(answers.get("expr") or "")
                if latex and expect:
                    eq = await mathcheck.exprs_equivalent(
                        latex, expect, equivalence_fn=check_equivalence
                    )
                    if eq:
                        return {
                            "verdict": "correct",
                            "misconception": None,
                            "feedback_hint": None,
                            "error_move": None,
                            "evidence_quote": None,
                            "probe_question": None,
                            "uptake": "absorbed",
                            "hypothesis_kp": None,
                            "via": "ix_expr_input+sympy",
                            "form_detail": {"symbolic_upgraded": True},
                        }
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.symbolic_upgrade_failed", error=str(e)[:120])
        return None

    async def _lasso_judge(
        self, session: TutorSession, spec: dict, payload: dict, ctx: SkillContext
    ) -> dict | None:
        """lasso 圈画多模态判定（15s 硬超时回落 clarification；§5.1/§14）。
        视觉通道不可用/失败 → None（调用方保持 clarification 温和回退）。"""
        canvas = spec.get("canvas") or {}
        file_id = str(canvas.get("file_id") or "")
        boxes = payload.get("lasso") or []
        if not file_id or not boxes:
            return None
        try:
            import httpx

            from app.config import settings as _settings
            from app.services.geogebra_figure import resolve_image_data_uri

            channel = _settings.vision_channel()
            if channel is None:
                return None
            url, key, model = channel
            data_uri = await resolve_image_data_uri(
                ctx.db, uuid.UUID(file_id), uuid.UUID(ctx.user_id)
            )
            if not data_uri:
                return None
            n_expected = int(spec.get("n_expected") or 3)
            # v4 §9.1：必须把真实 bbox 画到原图上再判，不能只告诉模型“圈了几处”
            import base64
            import io

            from PIL import Image, ImageDraw

            header, _, b64 = data_uri.partition(",")
            raw = base64.b64decode(b64 or data_uri)
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            width, height = image.size
            draw = ImageDraw.Draw(image)
            norm_boxes: list[list[float]] = []
            for item in boxes:
                bbox = (
                    (item.get("bbox") or item.get("bbox_norm") or [])
                    if isinstance(item, dict)
                    else []
                )
                if len(bbox) != 4:
                    continue
                try:
                    x, y, bw, bh = (float(v) for v in bbox)
                except (TypeError, ValueError):
                    continue
                x2, y2 = min(1.0, x + bw), min(1.0, y + bh)
                if x2 <= x or y2 <= y:
                    continue
                draw.rectangle(
                    [x * width, y * height, x2 * width, y2 * height],
                    outline=(220, 30, 40),
                    width=max(2, int(min(width, height) * 0.012)),
                )
                norm_boxes.append([round(x, 3), round(y, 3), round(x2 - x, 3), round(y2 - y, 3)])
            if not norm_boxes:
                return None
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            overlay_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
            prompt = (
                f"这是学生圈画后的题目图片，红框是学生实际圈出的区域，归一化坐标 {norm_boxes}（原图 {width}x{height}）。"
                f"题目要求圈出关键条件（预期约 {n_expected} 处）。请只看红框内实际内容判断："
                "如果红框覆盖了题目条件/关键文字，判 correct 或 partial；"
                "如果红框落在空白、图形装饰或无关区域，即使数量对也判 wrong。"
                '只输出 JSON：{"verdict": "correct | partial | wrong", "note": "一句话说明红框里是什么"}'
            )
            payload_req = {
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": overlay_uri}},
                        ],
                    }
                ],
                "temperature": 0.1,
                "max_tokens": 400,
                **({} if _settings.llm_omit_thinking_field else {"thinking": {"type": "disabled"}}),
            }
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    url, json=payload_req, headers={"Authorization": f"Bearer {key}"}
                )
                resp.raise_for_status()
                text = ((resp.json().get("choices") or [{}])[0].get("message") or {}).get(
                    "content"
                ) or ""
            m = re.search(r"\{.*\}", text, re.DOTALL)
            data = json.loads(m.group(0)) if m else {}
            v = str(data.get("verdict") or "")
            if v in ("correct", "partial", "wrong"):
                return {
                    "verdict": v,
                    "misconception": None if v != "wrong" else "reading",
                    "feedback_hint": str(data.get("note") or "")[:80] or None,
                    "error_move": None,
                    "evidence_quote": None,
                    "probe_question": None,
                    "uptake": "absorbed" if v == "correct" else None,
                    "hypothesis_kp": None,
                    "via": "ix_annotate+vision",
                    "form_detail": {"vision": True},
                }
            return None
        except Exception as e:  # noqa: BLE001 视觉判定失败 → clarification 回退（永不白屏）
            logger.info("socratic.lasso_judge_failed", error=str(e)[:120])
            return None

    async def _on_transfer_start(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """W7 出题反转入口：完成卡「出一道考考 AI」→ 会话临时复活（与历史回点复活
        同款机制）→ transfer_pose 改条件点选卡。不改条件即结束：四出口现状不变。"""
        plan = session.plan
        session.status = STATUS_ACTIVE
        session.completed_at = None
        policy.set_stage(plan, policy.STAGE_TRANSFER)
        policy.set_phase(
            plan, policy.PHASE_WRAPPED
        )  # phase 停留 wrapped（终态语义），stage 标记 transfer
        spec = None
        try:
            spec = await ix_materials.build_transfer_mods(
                self._material_chat(ctx), session.question_text or ""
            )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.transfer_mods_failed", error=str(e)[:120])
        await ctx.db.flush()
        if spec is None:
            yield {
                "type": "token",
                "data": {
                    "text": "改条件的选项没生成出来——你直接打字告诉我：想改哪个条件、怎么改？我做完你来批改。"
                },
            }
            meta["transfer_started"] = True
            return
        yield {"type": "token", "data": {"text": prompts.TRANSFER_POSE_TEXT}}
        decision = interactions.choose_form(
            phase=policy.PHASE_WRAPPED,
            stage=policy.STAGE_TRANSFER,
            move="problem_pose",
            tier=policy.current_tier(plan),
            traits=self._traits_of(session, None),
            last_perf=self._last_perf_of(plan, 0),
            history=plan.get("interaction_history"),
        )
        yield {
            "type": "card",
            "data": self._issue_interaction(
                session,
                decision=decision,
                spec=spec,
                step_no=0,
                allow_skip=True,
                skip_label="不改了，结束",
            ),
        }
        self._touch_plan(session)
        meta["transfer_started"] = True

    async def _on_transfer_interact(
        self,
        session: TutorSession,
        verdict: str,
        judge: dict,
        form: str,
        payload: dict,
        ctx: SkillContext,
        meta: dict[str, Any],
    ) -> AsyncGenerator[dict, None]:
        """transfer 应答：改条件提交 → 真实重解（新 _solve_verified 调用）→ AI 解法卡 +
        errorhunt 批改（程序注入一处小瑕疵）→ 批改判定 → socratic_transfer 事件 + 回 completed。"""
        plan = session.plan
        # 已在批改阶段（errorhunt）：判定 → 事件 + 结束
        if form == interactions.FORM_ERRORHUNT:
            try:
                from app.models.learning_event import LearningEvent

                ctx.db.add(
                    LearningEvent(
                        user_id=uuid.UUID(ctx.user_id),
                        event_type="socratic_transfer",
                        source_type="chat",
                        source_id=str(session.id),
                        payload={
                            "session_id": str(session.id),
                            "critique_verdict": verdict,
                            "bad_line_ok": (judge.get("form_detail") or {}).get("cause_ok"),
                        },
                        idempotency_key=f"socratic_transfer:{session.id}",
                    )
                )
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.transfer_event_failed", error=str(e)[:120])
            policy.set_stage(plan, "")
            session.status = STATUS_COMPLETED
            session.completed_at = datetime.now(UTC)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "批改收工——出题、改题、批改一条龙，这道题算是被你盘透了。"},
            }
            meta["transfer_done"] = True
            return
        # 改条件提交（choice.pose payload {mod_index, option_index}）→ 真实重解
        mods_spec = (list((plan.get("interactions") or {}).values()) or [{}])[-1].get("spec") or {}
        mods = mods_spec.get("mods") or []
        mi = payload.get("mod_index")
        oi = payload.get("option_index")
        modification = ""
        if isinstance(mi, int) and isinstance(oi, int) and 0 <= mi < len(mods):
            opts = mods[mi].get("options") or []
            if 0 <= oi < len(opts):
                modification = f"{mods[mi].get('target')}：改为「{opts[oi]}」"
        if not modification:
            modification = str(payload.get("text") or "学生自由改条件")[:60]
        new_question = f"{session.question_text}\n【学生修改的条件】{modification}"
        yield {
            "type": "status",
            "data": {"stage": "solving", "text": "收到你的改编——我来做这道新题，你准备批改。"},
        }
        # 真实重解（W7 验收：新 _solve_verified 调用记录，解法结构变化）
        sol_plan = None
        async for ev in self._solve_verified(new_question, None, ctx, thinking=False):
            if ev["type"] == "_solve_done":
                sol_plan = ev["data"]["plan"]
        if sol_plan is None:
            yield {
                "type": "token",
                "data": {
                    "text": "这版改编我做不动（生成的解法不完整）——换个改法再试？或直接打字告诉我你想怎么改。"
                },
            }
            return
        plan["transfer_solution"] = {
            "modification": modification,
            "steps_count": len(sol_plan.get("steps") or []),
            "final_answer": sol_plan.get("final_answer"),
        }
        meta["transfer_resolved"] = True
        steps_text = "\n".join(
            f"{i}. {s.get('assertion')}" for i, s in enumerate(sol_plan.get("steps") or [], start=1)
        )
        summary = f"我按你的改编做了一遍：\n{steps_text}\n最终答案：{sol_plan.get('final_answer')}"
        yield {"type": "token", "data": {"text": summary[:600]}}
        # 批改卡：AI 解法行 + 程序注入一处「不致命小瑕疵」（末行省略一个限制条件说明）
        lines = [
            {"id": f"L{i}", "latex": "", "text": str(s.get("assertion") or "")[:70]}
            for i, s in enumerate(sol_plan.get("steps") or [], start=1)
        ][:5]
        if len(lines) >= 2:
            flaw_idx = len(lines) - 1
            lines[flaw_idx]["text"] += "（此处我悄悄略过了一个该交代的限定条件）"
            spec = {
                "lines": lines,
                "ask": "我的解法哪里偷懒了？",
                "cause_options": [
                    {"text": "末行漏了限定条件的交代", "misconception": "logic"},
                    {"text": "第一步的变形就错了", "misconception": "formula"},
                ],
                "_bad_line": f"L{flaw_idx + 1}",
                "_cause_correct_index": 0,
            }
            decision = interactions.choose_form(
                phase=policy.PHASE_WRAPPED,
                stage=policy.STAGE_TRANSFER,
                move="critique",
                tier=policy.current_tier(plan),
                traits=self._traits_of(session, None),
                last_perf=self._last_perf_of(plan, 0),
                history=plan.get("interaction_history"),
            )
            yield {
                "type": "token",
                "data": {"text": "轮到你批改：我的做法里有一处不严谨，找出来。"},
            }
            yield {
                "type": "card",
                "data": self._issue_interaction(
                    session,
                    decision=decision,
                    spec=spec,
                    step_no=0,
                    allow_skip=True,
                    skip_label="看不出问题",
                ),
            }
            self._touch_plan(session)
            return
        # 单步解法无批改素材 → 直接收尾
        policy.set_stage(plan, "")
        session.status = STATUS_COMPLETED
        session.completed_at = datetime.now(UTC)
        await ctx.db.flush()
        meta["transfer_done"] = True

    async def _apply_tier_shift(
        self,
        session: TutorSession,
        ctx: SkillContext,
        *,
        direction: str,
        trigger: str,
    ) -> AsyncGenerator[dict, None]:
        """§7.3 显式换挡：transition_tier 唯一入口 + socratic_tier_shift 卡 +
        LearningEvent(socratic_tier_shift)（W5 三重断言的产出点）。"""
        plan = session.plan
        prev = policy.current_tier(plan)
        nxt = prev + 1 if direction == "up" else prev - 1
        policy.transition_tier(
            plan, nxt, reason=trigger, round_no=int(plan.get("rounds_total") or 0)
        )
        text = (
            prompts.TIER_SHIFT_UP_TEXT if direction == "up" else prompts.TIER_SHIFT_DOWN_TEXT
        ).format(
            from_label=policy.TIER_LABELS.get(prev, prev),
            to_label=policy.TIER_LABELS.get(nxt, nxt),
        )
        yield {"type": "token", "data": {"text": text}}
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_tier_shift",
                "session_id": str(session.id),
                "direction": direction,
                "from": prev,
                "to": nxt,
                "text": text,
            },
        }
        try:
            from app.models.learning_event import LearningEvent

            # SAVEPOINT 隔离：幂等键冲突（同档位往复换挡）不污染主事务；
            # 键含会话轮次——升降往复同档位多次宣告各有其键
            async with ctx.db.begin_nested():
                ctx.db.add(
                    LearningEvent(
                        user_id=uuid.UUID(ctx.user_id),
                        event_type="socratic_tier_shift",
                        source_type="chat",
                        source_id=str(session.id),
                        payload={
                            "session_id": str(session.id),
                            "from": prev,
                            "to": nxt,
                            "direction": direction,
                            "reason": trigger,
                        },
                        idempotency_key=(
                            f"socratic_tier_shift:{session.id}:{trigger}:{nxt}"
                            f":{int(plan.get('rounds_total') or 0)}"
                        ),
                    )
                )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.tier_shift_event_failed", error=str(e)[:120])
        logger.info(
            "socratic.tier_shift",
            session_id=str(session.id),
            direction=direction,
            frm=prev,
            to=nxt,
            trigger=trigger,
        )

    async def _probe_interaction_events(
        self,
        session: TutorSession,
        step: dict,
        ctx: SkillContext,
        *,
        move: str,
    ) -> list[dict]:
        plan = session.plan
        step_no = session.current_step
        tier = policy.current_tier(plan)
        play = policy.play_next(plan, step_no)
        events: list[dict] = []
        # R15 剧本 conflict 幕：假设卡死 → errorhunt（calculation=教师卡壳剧场 W4）
        if play and play.get("phase") == policy.PLAY_CONFLICT:
            spec = None
            try:
                recent = [
                    a.get("text")
                    for a in (plan.get("recent_attempts") or [])
                    if a.get("step") == step_no
                ]
                spec = await ix_materials.build_errorhunt_spec(
                    self._material_chat(ctx),
                    question=session.question_text or "",
                    plan=plan,
                    current_step=step_no,
                    mode=(
                        "teacher_stuck"
                        if play.get("misconception") == "calculation"
                        else "conflict"
                    ),
                    misconception=play.get("misconception"),
                    error_move=play.get("error_move"),
                    student_answer=str(recent[-1]) if recent else None,
                )
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.play_conflict_material_failed", error=str(e)[:120])
            if spec is not None:
                decision = interactions.choose_form(
                    phase=policy.get_phase(plan),
                    stage=policy.get_stage(plan),
                    move="counter_example",
                    tier=tier,
                    traits=self._traits_of(session, step),
                    scaffold_pos=int(step.get("scaffold_pos") or 0),
                    last_perf={
                        **self._last_perf_of(plan, step_no),
                        "hypothesis_stuck": True,
                        "verdict": "wrong",
                        "misconception": play.get("misconception"),
                    },
                    history=plan.get("interaction_history"),
                )
                if decision.form == interactions.FORM_ERRORHUNT:
                    events.append(
                        {
                            "type": "card",
                            "data": self._issue_interaction(
                                session,
                                decision=decision,
                                spec=spec,
                                step_no=step_no,
                                allow_skip=True,
                                skip_label="不找了，直接讲",
                            ),
                        }
                    )
                    self._touch_plan(session)
                    return events
        # 常规 choose_form（R16 公式缺口 cloze / R19 降格等）
        decision = interactions.choose_form(
            phase=policy.get_phase(plan),
            stage=policy.get_stage(plan),
            move=move,
            tier=tier,
            traits=self._traits_of(session, step),
            scaffold_pos=int(step.get("scaffold_pos") or 0),
            last_perf=self._last_perf_of(plan, step_no),
            history=plan.get("interaction_history"),
        )
        # V4（DESIGN §3.4 REPLACE main.py:2348-2349）：free_text/choice 不再零卡直返——
        # 决策表必然给出可下发形式；free_text 仅 §3.3 四语境（此处=R13/R14 熟手撤架）
        # 允许且带 last_resort 载荷；choice 走既有 socratic_step_choice 协议。
        if decision.form == interactions.FORM_FREE_TEXT:
            reason = prompts.LAST_RESORT_REASONS.get("rt_expert_withdraw") or {}
            events.append(
                {
                    "type": "card",
                    "data": self._issue_interaction(
                        session,
                        decision=decision,
                        # T05 P0：不得把断言（本步答案）截断后当学生可见 prompt
                        spec={"prompt": f"写出第 {step_no} 步的完整结论（文字或式子都可以）"},
                        step_no=step_no,
                        allow_skip=True,
                        skip_label="让我再想想",
                        last_resort={
                            "reason_code": "rt_expert_withdraw",
                            "reason_zh": reason.get("reason_zh")
                            or "你已经连续独立做对几步——这次直接用自己的话说思路",
                            "keypad": reason.get("keypad") or [],
                        },
                        form_source="fallback",
                    ),
                }
            )
            self._touch_plan(session)
            return events
        if decision.form == interactions.FORM_CHOICE:
            choices = (policy.step_state(plan, step_no) or {}).get("choices")
            if not choices and not (policy.step_state(plan, step_no) or {}).get("choice_issued"):
                try:
                    choices = await self._step_choices(session.question_text or "", step, ctx)
                except Exception as e:  # noqa: BLE001
                    logger.info("socratic.probe_choice_material_failed", error=str(e)[:120])
                    choices = None
            if choices:
                st = policy.step_state(plan, step_no)
                if st:
                    st["choice_issued"] = True
                    st["choices"] = choices
                events.append(
                    {
                        "type": "card",
                        "data": {
                            "card_type": "socratic_step_choice",
                            "session_id": str(session.id),
                            "step_no": step_no,
                            "options": choices,
                            "single_issue": True,
                            "kind": "probe",
                        },
                    }
                )
                self._touch_plan(session)
                return events
            # choice 物料失败 → 换结构化形式重选（不再零卡返回）
            decision = interactions.choose_form(
                phase=policy.get_phase(plan),
                stage=policy.get_stage(plan),
                move="probe_cause",
                tier=tier,
                traits=self._traits_of(session, step),
                scaffold_pos=int(step.get("scaffold_pos") or 0),
                last_perf={**self._last_perf_of(plan, step_no), "form_used": "choice"},
                history=plan.get("interaction_history"),
            )
            if decision.form in (interactions.FORM_FREE_TEXT, interactions.FORM_CHOICE):
                # RC2（无卡回合清零）：重选仍落 free_text/choice → T18 降级链必发卡
                # （不再零卡返回）
                async for ev in self._issue_t18_fallback(session, step, step_no, decision):
                    events.append(ev)
                self._touch_plan(session)
                return events
        # 借用 _issue_step_interaction 的物料装配（不递归 generator——内联物料构建）
        spec = None
        try:
            if decision.form == interactions.FORM_CLOZE:
                spec = ix_materials.build_cloze_spec(
                    step,
                    blanks=int(decision.params.get("blanks") or 2),
                    mode=str(decision.params.get("mode") or ""),
                    plan=plan,
                    current_step=step_no,
                )
            elif decision.form == interactions.FORM_ASSEMBLE:
                prev = (plan.get("steps") or [])[step_no - 2] if step_no >= 2 else None
                spec = ix_materials.build_assemble_spec(
                    step,
                    prev,
                    palette_size=int(decision.params.get("palette_size") or 8),
                    plan=plan,
                    current_step=step_no,
                )
            elif decision.form == interactions.FORM_SELFEX:
                spec = await ix_materials.build_selfex_spec(
                    self._material_chat(ctx),
                    question_stem=str(step.get("assertion") or "")[:120],
                    n_options=3,
                    plan=plan,
                    current_step=step_no,
                )
            elif decision.form == interactions.FORM_BINARY:
                spec = ix_materials.build_binary_spec(step, plan=plan, current_step=step_no)
                if spec is None:
                    spec = ix_materials.build_numline_spec(step, plan=plan, current_step=step_no)
                    if spec is not None:
                        decision = FormDecision(
                            form=interactions.FORM_NUMLINE,
                            move=decision.move,
                            reason=f"{decision.reason}→numline",
                        )
            elif decision.form == interactions.FORM_NUMLINE:
                spec = ix_materials.build_numline_spec(
                    step,
                    mode=str(decision.params.get("mode") or "sign"),
                    plan=plan,
                    current_step=step_no,
                )
                if spec is None:
                    spec = ix_materials.build_binary_spec(step, plan=plan, current_step=step_no)
                    if spec is not None:
                        decision = FormDecision(
                            form=interactions.FORM_BINARY,
                            move=decision.move,
                            reason=f"{decision.reason}→binary",
                        )
            elif decision.form == interactions.FORM_FIGURE_PROBE:
                fig = step.get("figure") if isinstance(step.get("figure"), dict) else None
                spec = ix_materials.build_figure_probe_spec(
                    step, fig, plan=plan, current_step=step_no
                )
                if spec is None:
                    spec = ix_materials.build_numline_spec(step, plan=plan, current_step=step_no)
                    if spec is not None:
                        decision = FormDecision(
                            form=interactions.FORM_NUMLINE,
                            move=decision.move,
                            reason=f"{decision.reason}→numline",
                        )
            elif decision.form == interactions.FORM_ERRORHUNT:
                # R15 剧本常规路径（conflict 幕）——此前仅 stuck 分支构建物料
                spec = await ix_materials.build_errorhunt_spec(
                    self._material_chat(ctx),
                    question=session.question_text or "",
                    plan=plan,
                    current_step=step_no,
                    mode="conflict",
                    misconception=plan.get("last_misconception"),
                )
            elif decision.form == interactions.FORM_EXPR_INPUT:
                spec = ix_materials.build_expr_input_spec(step, plan=plan, current_step=step_no)
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.probe_material_failed", form=decision.form, error=str(e)[:120])
        if spec is None:
            # V4（§3.4 REPLACE main.py:2380-2381）：物料失败走 T18 降级链，不再零卡直返
            async for ev in self._issue_t18_fallback(session, step, step_no, decision):
                events.append(ev)
            self._touch_plan(session)
            return events
        if policy.form_disabled(plan, decision.form):
            # RC2（无卡回合清零）：熔断形式不再静默 return——避选一次（被禁形式注入
            # D5 触发轮换），仍命中 → T18 降级链必发卡（判定回合结构化卡出现率 100%）
            decision = interactions.choose_form(
                phase=policy.get_phase(plan),
                stage=policy.get_stage(plan),
                move=move,
                tier=tier,
                traits=self._traits_of(session, step),
                scaffold_pos=int(step.get("scaffold_pos") or 0),
                last_perf={
                    **self._last_perf_of(plan, step_no),
                    "form_used": decision.form,
                    "consecutive_same_form": 1,
                },
                history=plan.get("interaction_history"),
            )
            if policy.form_disabled(plan, decision.form) or decision.form in (
                interactions.FORM_FREE_TEXT,
                interactions.FORM_CHOICE,
            ):
                async for ev in self._issue_t18_fallback(session, step, step_no, decision):
                    events.append(ev)
                self._touch_plan(session)
                return events
        # T5 首错 L1 高亮线索随卡下发（hints 字段，不改交互形式）
        hints = None
        if int(routing.step_node(plan, step_no).get("stall_count") or 0) == 1:
            hints = {
                "level": 1,
                "text": str(plan.get("last_feedback_hint") or "")[:60]
                or "回到这一步的条件逐句对照你的选择",
            }
        events.append(
            {
                "type": "card",
                "data": self._issue_interaction(
                    session,
                    decision=decision,
                    spec=spec,
                    step_no=step_no,
                    allow_skip=True,
                    skip_label="不知道",
                    hints=hints,
                ),
            }
        )
        self._touch_plan(session)
        return events

    async def _regenerate_followup(
        self,
        session: TutorSession,
        message: str,
        tutor_action: str | None,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        client_msg_id: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """重新生成语义：按原参数装配重跑状态机，但会话状态快照后恢复——
        重新生成是「同一输入的另一种回答」，不得重复计数（提示级别/答案请求）、
        不得推进状态机（步进/完成时间）、不得新建或放弃会话（M2.2 防状态污染）。
        V2 状态（phase/scaffold/detours）全部在 plan 内，deepcopy 快照自动恢复（DESIGN §3.2）。"""
        snapshot = {
            "status": session.status,
            "current_step": session.current_step,
            "hint_level": session.hint_level,
            "awaiting_attempt": session.awaiting_attempt,
            "attempts_on_step": session.attempts_on_step,
            "answer_requests": session.answer_requests,
            "hint_counts": deepcopy(session.hint_counts),
            "plan": deepcopy(session.plan),
            "completed_at": session.completed_at,
        }
        try:
            async for event in self._followup(
                session,
                message,
                tutor_action,
                ctx,
                meta,
                _record=False,
                client_msg_id=client_msg_id,
            ):
                yield event
        finally:
            snapshot_plan = snapshot.get("plan") or {}
            for field, value in snapshot.items():
                setattr(session, field, value)
            # T05 四轮复审：不能整列恢复快照 plan——求解可能在本请求期间写回
            # steps，整列 flush 会把 steps 覆盖回空。只恢复运行键，solve 键保留
            # DB 当前值；随后 commit 只写被恢复的 ORM 列（plan 标记为已提交）。
            await self._restore_plan_runtime(session, ctx, snapshot_plan)

    async def _on_backtrack(
        self,
        session: TutorSession,
        ctx: SkillContext,
        meta: dict[str, Any],
        step_no: int | None = None,
    ) -> AsyncGenerator[dict, None]:
        """知识回溯：按真实教材 RAG + approved 图谱前置链生成 2-3 层讲解计划。"""
        from app.skills.socratic_solver.backtrack import build_backtrack_plan

        plan = session.plan or {}
        steps = plan.get("steps") or []
        no = int(step_no or session.current_step or 1)
        if not 1 <= no <= len(steps):
            yield {
                "type": "token",
                "data": {"text": "这一步没有可回溯的上下文，我们先回到当前步骤。"},
            }
            return
        step = steps[no - 1]
        judge = {
            "error_move": plan.get("last_error_move") or plan.get("last_feedback_hint") or "",
            "hypothesis_kp": plan.get("last_hypothesis_kp") or "",
        }
        data = await build_backtrack_plan(
            chat_fn=self._material_chat(ctx),
            db=ctx.db,
            rag=ctx.rag,
            question=session.question_text or "",
            step=step,
            judge=judge,
        )
        if not data:
            yield {
                "type": "token",
                "data": {
                    "text": "这次没有在教材里找到可教学的前置链——我们先留在原题，换一种提示方式再试。"
                },
            }
            return
        updated = dict(plan)
        updated["last_backtrack"] = data
        session.plan = updated
        self._touch_plan(session)
        meta["backtrack_layers"] = len(data.get("layers") or [])
        meta["backtrack_source"] = data.get("source")
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_backtrack",
                "session_id": str(session.id),
                "step_no": no,
                "plan": data,
            },
        }

    async def _on_hint(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        plan = session.plan
        step = plan["steps"][session.current_step - 1]
        # 防提示滥用：给过提示后需先作答，再要提示只反问、不升级
        if session.awaiting_attempt:
            yield {"type": "token", "data": {"text": prompts.ASK_ATTEMPT_FIRST_TEXT}}
            meta["hint_blocked"] = True
            return

        # V2（DESIGN §3.4/§6.5.2）：hint 动作 = 脚手架 +1 档（权变升降的显式求助路径）。
        # 上限档 3（示范 + 复述）——档 4 只作预算耗尽出口且需学生确认，绝不因连点提示自动揭示；
        # hint_level 列继续存 0-3 与旧语义兼容
        cur_pos = int(step.get("scaffold_pos") or 0)
        new_pos = policy.set_scaffold(
            plan, session.current_step, min(cur_pos + 1, policy.HINT_ACTION_MAX)
        )
        session.hint_level = min(new_pos, MAX_HINT_LEVEL)
        hint_key = prompts.SCAFFOLD_HINT_KEY.get(new_pos, "point")
        counts = dict(session.hint_counts or {})
        counts[hint_key] = counts.get(hint_key, 0) + 1
        session.hint_counts = counts
        level_name = prompts.LEVEL_NAMES.get(session.hint_level, "point")
        session.awaiting_attempt = True
        self._bump_step_stat(session, "hints")
        policy.bump_round(plan, session.current_step)  # 提示计入每步轮次预算
        # G6：hint 动作计入步内求助计数（bypass「求助 ≥2 次无 correct」判据）
        _hst = policy.step_state(plan, session.current_step)
        if _hst:
            _hst["help_count"] = int(_hst.get("help_count") or 0) + 1

        template = {
            0: prompts.HINT_POINT,
            1: prompts.HINT_POINT,
            2: prompts.GUIDE_COMPLETION,
            3: prompts.HINT_BOTTOM,
        }[new_pos]
        teaching = await self._teaching_context(session, step, ctx)
        async for event in self._stream_student_text(
            ctx,
            session,
            messages=[
                {
                    "role": "user",
                    "content": self._guide_content(
                        template.format(
                            question=session.question_text,
                            step_no=session.current_step,
                            teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                            assertion=step["assertion"],
                            reason=step["reason"],
                            leak_rule=prompts.LEAK_RULE,
                        ),
                        session,
                        session.current_step,
                    ),
                }
            ],
            fallback=prompts.FALLBACK_GUIDE_TEXT,
            scene="socratic_hint",
            extra_note=(
                prompts.GUIDE_HARD_NOTE if session.plan.get("difficulty") == "hard" else ""
            ),
        ):
            yield event
        # F13：本步配图（仅构图帧，各档提示均不给答案性标注）
        async for event in self._figure_events(session, session.current_step, frame_limit=1):
            yield event
        await ctx.db.flush()
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_hint",
                "session_id": str(session.id),
                "level": session.hint_level,
                "level_name": level_name,
                # V2 卡片族扩展（DESIGN §6.2）：五档名（前端兼容旧 1-3 级标签）
                "scaffold_label": policy.SCAFFOLD_LABELS.get(new_pos),
            },
        }

    async def _on_reveal(
        self,
        session: TutorSession,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        _record: bool = True,
    ) -> AsyncGenerator[dict, None]:
        """揭示整题；regenerate（_record=False）只重放总结与完成卡——
        不推进 phase/status/completed_at、不重复写沉淀（M2.2 幂等语义）。"""
        if _record:
            policy.set_phase(session.plan, policy.PHASE_WRAPPED)
            session.status = STATUS_REVEALED
            session.completed_at = datetime.now(UTC)
            await ctx.db.flush()
            # V2（DESIGN §5.3 沉淀五动作，fail-open）：socratic_completed 事件 + butler emit
            await self._sediment_session(session, ctx, outcome="revealed")
        async for event in self._stream_summary(session, outcome="revealed", ctx=ctx):
            yield event
        yield {
            "type": "card",
            "data": self._complete_card(session, outcome="revealed"),
        }
        meta.update({"outcome": "revealed", "answer_requests": session.answer_requests})
        if _record:
            meta["phase"] = policy.PHASE_WRAPPED

    async def _on_soft_confirm(
        self,
        session: TutorSession,
        message: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        _record: bool = True,
    ) -> AsyncGenerator[dict, None]:
        """V2（DESIGN §3.2 S4→S5）：收敛确认轮的回应——任何回应都放行、不计分、
        不判对错（soft confirm），其内容注入总结 prompt；随后进 wrapped 沉淀。
        regenerate（_record=False）只重放总结与完成卡——不推进状态、不重复写沉淀
        （否则快照恢复后出现「会话仍 active 却已产生 completed 学情事件」的错位）。"""
        plan = session.plan
        if _record:
            plan["self_explanation"] = (message or "")[:500]
            policy.set_phase(plan, policy.PHASE_WRAPPED)
            session.status = STATUS_COMPLETED
            session.completed_at = datetime.now(UTC)
            session.awaiting_attempt = False
            await ctx.db.flush()
        outcome = "independent" if self._is_independent(session) else "guided"
        meta["outcome"] = outcome
        if _record:
            meta["phase"] = policy.PHASE_WRAPPED
            # V2（DESIGN §5.3 沉淀五动作，fail-open）
            await self._sediment_session(session, ctx, outcome=outcome)
        async for event in self._stream_summary(session, outcome=outcome, ctx=ctx):
            yield event
        yield {
            "type": "card",
            "data": self._complete_card(session, outcome=outcome),
        }

    async def _on_attempt(
        self,
        session: TutorSession,
        message: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        _record: bool = True,
        client_msg_id: str | None = None,
        pre_judged: tuple[str, dict] | None = None,
        interaction_form: str | None = None,
        interaction_payload: dict | None = None,
        spent_ms: int = 0,
    ) -> AsyncGenerator[dict, None]:
        if not message:
            yield {"type": "token", "data": {"text": "说说你的想法吧，哪怕只有一点思路也行。"}}
            return

        plan = session.plan
        steps = plan.get("steps") or []
        if not steps and plan.get("solve_pending"):
            # 后台求解尚未写回：不能把「暂无步骤」误判成「已走完」（真实会话竞态）
            yield {
                "type": "status",
                "data": {"stage": "solving", "text": "老师还在解这道题，稍等一下…"},
            }
            ready = await self._await_solve_ready(session, ctx)
            plan = session.plan
            steps = plan.get("steps") or []
            if not ready:
                yield {
                    "type": "token",
                    "data": {"text": "这道题的解法还没准备好，请稍后再试或换一道题。"},
                }
                return
        if not steps or session.current_step > len(steps):
            yield {"type": "token", "data": {"text": "这道题我们已经走完了，要不要再换一道试试？"}}
            return

        # V2（DESIGN §3.5 分流规格，评审关键项）：detour active 时检验题作答在进入
        # guiding 分支**之前**分流——防检验题答案被当原步作答（verdict 写入原步
        # recent_attempts/hypotheses/轮次预算/step_stats、答对推进原步、最后一步直接
        # completed 都是「原题进度冻结」违约）。分支优先级：detour > converging > guiding。
        # V4：interact 结构化判定（pre_judged/form/payload/spent_ms）透传进五段状态机。
        if policy.get_phase(plan) == policy.PHASE_DETOUR:
            detour = policy.active_detour(plan)
            if detour is not None:
                async for ev in self._on_detour_attempt(
                    session,
                    detour,
                    message,
                    ctx,
                    meta,
                    _record=_record,
                    pre_judged=pre_judged,
                    interaction_form=interaction_form,
                    interaction_payload=interaction_payload,
                    spent_ms=spent_ms,
                    client_msg_id=client_msg_id,
                ):
                    yield ev
                return

        # V2（DESIGN §3.2 S4）：收敛确认轮——任何回应都放行、不计分，其内容注入总结
        if policy.get_phase(plan) == policy.PHASE_CONVERGING:
            async for ev in self._on_soft_confirm(session, message, ctx, meta, _record=_record):
                yield ev
            return

        # G8（DESIGN §3.5）：placement active（opening 阶段的开前测）→ 作答先进微评估
        # 判定（合成步隔离，原步轮次预算/作答记录/错题本全部不动）
        placement = self._active_placement(plan)
        if placement is not None and policy.get_phase(plan) == policy.PHASE_OPENING:
            async for ev in self._on_placement_attempt(
                session,
                placement,
                message,
                ctx,
                meta,
                _record=_record,
                client_msg_id=client_msg_id,
                interaction_form=interaction_form,
            ):
                yield ev
            return

        step = steps[session.current_step - 1]

        # V2（DESIGN §3.4/§3.6）：预算耗尽后的出口选择待确认——确认词先于判答短路
        # （学生确认揭示，学生确认制，绝不自动揭示）
        if step.get("exit_offer") and policy.EXIT_CONFIRM_RE.match(message.strip()):
            async for ev in self._reveal_step_exit(session, step, ctx, meta):
                yield ev
            return

        # V3（§5.10）：interact 判定产物 pre_judged 直接进分流（零 LLM 判答）；
        # 文本作答走 _judge（sympy 快速通道已抽 mathcheck.judge_fastpath，KEEP 语义）
        if pre_judged is not None:
            verdict, judge = pre_judged
        else:
            verdict, judge = await self._judge(session, step, message, ctx)
        meta["verdict"] = verdict
        # V2（CONTRACT §4.3）：信封携带错因定位（评测与历史回显的事实源）
        meta["misconception"] = judge.get("misconception")
        meta["error_move"] = judge.get("error_move")
        # V3（§4.1/§5.9）：selfex 错选不进惩罚路径——记假设 + 温和纠正文本，
        # 不写学情（自我解释轮不计分，沿 CONVERGE_INVITE「不计分」语义）
        if verdict == "wrong" and (judge.get("form_detail") or {}).get("no_penalty"):
            plan.setdefault("steps", [])
            policy.record_hypothesis(
                plan,
                session.current_step,
                judge.get("misconception"),
                "自我解释选偏（对应已知误概念）",
            )
            plan["last_verdict"] = verdict
            plan["last_misconception"] = judge.get("misconception")
            self._touch_plan(session)
            # V4（DESIGN §3.4b Z1 / 决策表 T3b REPLACE）：误解辨析改发结构化卡
            # （经 _probe_interaction_events 下发，文本 probe_question 转卡的
            # prompt_lead；物料失败回落既有文本追问——永不白屏）
            probe_text = judge.get("probe_question") or (
                "这个解释其实对应一种常见的误解——再想想：这一步成立的真正依据是什么？"
            )
            meta["routing_reason"] = "rt_misconception_recheck"
            card_issued = False
            if _record:
                async for ev in self._misconception_recheck_events(
                    session, step, ctx, prompt_lead=probe_text
                ):
                    if ev.get("type") == "card":
                        card_issued = True
                    yield ev
            if not card_issued:
                yield {"type": "token", "data": {"text": probe_text}}
            return
        # 跑题连击计数：任何有效回应都清零（连续跑题时拉回文案逐级升级的依据）
        if verdict != "off_topic" and (session.plan or {}).get("off_topic_streak"):
            self._set_plan_key(session, "off_topic_streak", 0)
        if verdict not in {"clarification", "off_topic"}:
            self._record_attempt(session, message, verdict)
            self._bump_step_stat(session, "attempts")
            # 注意：_record_attempt/_bump_step_stat 会浅拷贝替换 session.plan 顶层——
            # 重新绑定引用，防止后续对陈旧 dict 的顶层写（phase/计数）丢失
            # （steps 等嵌套对象共享，不受影响）
            plan = session.plan
            # V2（DESIGN §3.6）：每步轮次预算（含提示与点选，排除 off_topic 拉回）
            policy.bump_round(plan, session.current_step)
            # V2（DESIGN §3.2 S0→S3）：第一次真实作答被判定 → opening 进入 guiding
            if policy.get_phase(plan) == policy.PHASE_OPENING:
                policy.set_phase(plan, policy.PHASE_GUIDING)
        # G6 数据源：本步 uptake 序列（wrong/partial 轮追加，环形 4 条——bypass 检测用）
        if verdict in {"wrong", "partial"} and judge.get("uptake"):
            _st = policy.step_state(plan, session.current_step)
            if _st:
                ups = list(_st.get("uptakes") or [])
                ups.append(str(judge["uptake"]))
                _st["uptakes"] = ups[-4:]
        # ---- V4（DESIGN §5.1）回合管线挂点：② BKT 在线更新 + stall/同形式连败计数 ----
        # （③ 持久回写 record_step_outcome 在各 verdict 分支既有挂点；④ 规则路由在
        #  bypass/help 之后、verdict 分支之前消费——T0b/T4 优先级由代码顺序保证）
        if verdict in {"correct", "wrong", "partial"}:
            try:
                routing.init_step_node(plan, session.current_step, self._p_known_prior(plan))
                meta["p_before"] = float(
                    routing.step_node(plan, session.current_step).get("p_known") or 0.0
                )
                _p_after, _fragile = routing.bkt_turn(
                    plan,
                    step_no=session.current_step,
                    verdict=verdict,
                    form=str(interaction_form or "free_text"),
                    spent_ms=int(spent_ms or plan.get("last_spent_ms") or 0),
                    edit_count=int(plan.get("last_edit_count") or 0),
                )
                meta["p_after"] = _p_after
                meta["fragile"] = _fragile
                # 文本作答路径（无 interact payload）的耗时近似不可得——spent_ms=0 不判脆弱
                routing.record_stall(
                    plan,
                    session.current_step,
                    verdict,
                    form=str(interaction_form or "free_text"),
                )
                if verdict == "correct":
                    routing.step_node(plan, session.current_step)["ladder"] = 1  # 答对阶梯归位
                # record_step_outcome 的 payload 数据源（p_before / 路由理由透传）
                plan["_last_p_before"] = meta["p_before"]
                plan["_last_routing_reason"] = plan.get("last_routing_reason") or None
            except Exception as e:  # noqa: BLE001 路由状态故障不阻塞引导
                logger.info("socratic.routing_state_update_failed", error=str(e)[:120])
        logger.info(
            "socratic.judged",
            session_id=str(session.id),
            step=session.current_step,
            verdict=verdict,
            misconception=judge.get("misconception"),
            error_move=(judge.get("error_move") or "")[:60] or None,
            uptake=judge.get("uptake"),
        )

        if verdict == "new_problem" and _record and not self._looks_like_new_problem(message):
            # new_problem 硬闸：judge 偶发把"思路选项描述短句"误判成新题
            # （实测事故：点选"建立空间直角坐标系…"被当新题，弃 session 重规划，
            # plan 失败连锁降级）。无完整题干特征的消息一律降级为 partial 继续引导。
            logger.info(
                "socratic.new_problem_overruled",
                session_id=str(session.id),
                message=message[:60],
            )
            verdict, judge = "partial", {
                "verdict": "partial",
                "misconception": None,
                "feedback_hint": "学生选择了下一步思路，按方向可行性继续引导",
            }

        # T05 P1-8：只有真正判分的轮次写 graded_*；form 取本次判定路径
        # （文本作答 interaction_form=None → free_text），不是最后下发的卡。
        # 此点 session.current_step 尚未推进（_on_correct 之后才 ++），即被判步号。
        if verdict in {"correct", "partial", "wrong"}:
            meta["graded_step_no"] = int(session.current_step or 0)
            meta["_graded_form"] = str(interaction_form or "free_text")

        if verdict == "new_problem":
            if not _record:
                # 重新生成语义：不真放弃旧会话、不新建会话（防状态污染），
                # 诚实告知需单独发新题，不重复跑题话术（v3.1 反复读改造）
                yield {"type": "token", "data": {"text": prompts.NEW_PROBLEM_REGEN_TEXT}}
                return
            # 旧会话 abandoned，按新题入口流程处理
            session.status = STATUS_ABANDONED
            session.completed_at = datetime.now(UTC)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "这是一道新题目，我们先把刚才的放下，来分析这道题。"},
            }
            async for event in self._new_problem(message, ctx, meta):
                yield event
            return

        # V2（DESIGN §3.5 触发器 3）：显式求助（「我没思路」按钮）是强信号——
        # 评审2：强信号是确定性判定，**不受 judge verdict 分类门控**——LLM 把求助
        # 文本误判成 wrong/off_topic 时门控同样触发（此前只在 clarification/partial
        # 分支检查，分类一偏强信号即丢，偏离设计「不设门槛」）；唯一例外 correct
        # （sympy/judge 已证实答对是真实进展，不劫持去补课）。自发负向输入（弱信号）
        # 维持原判定：clarification/partial 分类 + scaffold_pos ≥ 2 门槛。
        # G6：步内求助计数（hint 动作在 _on_hint 计，显式求助在此计）——bypass 判据
        _help_kind = policy.help_signal_kind(message)
        _help_signal = (
            _help_kind == "strong" and verdict in {"wrong", "partial", "clarification", "off_topic"}
        ) or (
            _help_kind == "weak"
            and verdict in {"clarification", "partial"}
            and int(step.get("scaffold_pos") or 0) >= 2
        )
        plan["last_help_signal"] = bool(_help_signal)
        if _help_signal:
            _hst = policy.step_state(plan, session.current_step)
            if _hst:
                _hst["help_count"] = int(_hst.get("help_count") or 0) + 1

        # G6（DESIGN §3.6 / A18）：bypass 出口——连续 2 轮 uptake=not_absorbed，或步内
        # 求助 ≥2 次仍无一次答对 → 老师主动提出揭示该步（复用出口机制，学生确认制），
        # 不再继续追问（Khanmigo 弃用教训：纯禁答会流失学生）。先于 gap 门控：
        # 求助 ≥2 次时出口优先于再次诊断；预算出口另有链路，避免双出口竞争。
        if (
            _record
            and verdict in {"wrong", "partial", "clarification"}
            and not step.get("exit_offer")
            and not step.get("was_revealed")
            and not step.get("demo_issued")
            and not policy.round_exhausted(plan, session.current_step)
            and policy.bypass_detected(plan, session.current_step)
        ):
            if _record and verdict in {"wrong", "partial"}:
                await self.record_step_outcome(
                    session,
                    step,
                    verdict,
                    judge,
                    ctx,
                    client_msg_id=client_msg_id,
                    interaction_form=interaction_form,
                )
                policy.record_hypothesis(
                    plan, session.current_step, judge.get("misconception"), judge.get("error_move")
                )
                policy.mark_probe_unresolved(plan, session.current_step)
                if len((message or "").strip()) >= 4:
                    rid = await self._record_attempt_error(
                        session, message, ctx, judge=judge, step=step
                    )
                    if rid:
                        meta.setdefault("pending_error_analysis", []).append(rid)
            step["exit_offer"] = True
            meta["bypass_exit"] = True
            meta["routing_reason"] = "rt_bypass_exit"  # V4 T0b：出口先于再次诊断（G6 语义）
            logger.info(
                "socratic.bypass_exit_offered",
                session_id=str(session.id),
                step=session.current_step,
                verdict=verdict,
            )
            yield {
                "type": "token",
                "data": {"text": self._exit_offer_text(plan, session.current_step)},
            }
            # V4（T0b/Z4 同款协议）：出口确认按钮卡（学生确认制，绝不自动揭示）
            yield {"type": "card", "data": self._exit_offer_card(session)}
            yield {"type": "card", "data": await self._progress_card(session, verdict, ctx)}
            return

        if _help_signal:
            detour_events, started = await self._try_start_detour(
                session,
                step,
                origin="help",
                ctx=ctx,
                meta=meta,
                hypothesis_kp=judge.get("hypothesis_kp"),
            )
            if started:
                for ev in detour_events:
                    yield ev
                return
            # 无可回溯前置/零邻接/物料失败：降级为强制档 3 工作示例兜底
            # （绝不静默空转冒充绕行；DESIGN §9 Failure UX）
            forced = policy.set_scaffold(
                plan, session.current_step, max(int(step.get("scaffold_pos") or 0), 3)
            )
            self._sync_hint_level(session, forced)
            yield {"type": "token", "data": {"text": prompts.DETOUR_UNAVAILABLE_TEXT}}
            # RC2（DETOUR_UNAVAILABLE_TEXT 降级必带卡）：clarification/off_topic verdict
            # 的 fallthrough 只有 nudge 收尾——此处立即补卡，降级回合不以裸文本中转；
            # wrong/partial verdict 由 fallthrough 的结构化追问卡链收尾
            # （_probe_interaction_events 修复后必出卡）
            if verdict in {"clarification", "off_topic"}:
                async for ev in self._nudge_card_events(session, lead="先从这一步的条件再试一次"):
                    yield ev

        # ---- V4（DESIGN §5.1④）规则路由：每回合 解析→BKT→route_turn 决策表 ----
        # T0b（bypass 出口）已在上分支先于本表返回（出口优先于再次诊断，G6 语义）；
        # T4（求助诊断）已由上方 help 分流承担——本处消费 T5/T6/T8/T9 反应轮。
        _directive = None
        if verdict in {"wrong", "partial"}:
            try:
                _inputs = routing.routing_inputs_from_plan(
                    plan,
                    session.current_step,
                    verdict=verdict,
                    form=str(interaction_form or "free_text"),
                    bypass=False,  # bypass 未命中才会走到这里（T0b 已先返回）
                    help_signal=bool(_help_signal),
                    budget_used=policy.round_exhausted(plan, session.current_step),
                    detour_available=policy.detour_budget_left(plan),
                    detour_done=any(
                        isinstance(d, dict) and d.get("origin_step") == session.current_step
                        for d in plan.get("detours") or []
                    ),
                    misconception=judge.get("misconception"),
                    hypothesis_stuck=policy.hypothesis_stuck(plan, session.current_step),
                    traits=self._traits_of(session, step),
                )
                _directive = routing.route_turn(_inputs)
                meta["routing_reason"] = _directive.reason_code
                plan["last_routing_reason"] = _directive.reason_code
                if _directive.action == "ladder_up":
                    routing.step_node(plan, session.current_step)["ladder"] = int(_directive.ladder)
            except Exception as e:  # noqa: BLE001 路由故障回落既有路径
                logger.info("socratic.route_turn_failed", error=str(e)[:120])
            if _directive is not None and _directive.reason_code == "rt_gap_detour":
                # T6：无效轮 stall≥2 → KG 溯源微补救（探测→教材讲解→检验→迁移→回归）
                meta["route_detour_attempted"] = True  # 同回合防受挫门控重复 locate_gap
                detour_events, started = await self._try_start_detour(
                    session,
                    step,
                    origin="stall",
                    ctx=ctx,
                    meta=meta,
                    hypothesis_kp=judge.get("hypothesis_kp"),
                )
                if started:
                    for ev in detour_events:
                        yield ev
                    return
                # detour 不可用（零邻接/blocked/预算尽/物料失败）→ 落入 T7/T8 常规路径
            elif _directive is not None and _directive.reason_code == "rt_twin":
                # T9：L4 同构不同数孪生题（RC4/A8：确定性程序化换数 + sympy 重算，
                # 过泄题检查，完整交互后回归原步——不再复用完整 detour 状态机）
                async for ev in self._start_twin(session, step, ctx, meta):
                    yield ev
                return
            elif _directive is not None and _directive.action == "ladder_up":
                # T8：阶梯升级 → L2 概念卡（教材溯源讲解，先卡后练）
                async for ev in self._issue_concept_card(session, step, ctx):
                    yield ev

        if verdict == "correct":
            if _record:  # regenerate（_record=False）不写学情（快照语义：不得重复计数）
                await self.record_step_outcome(
                    session,
                    step,
                    verdict,
                    judge,
                    ctx,
                    client_msg_id=client_msg_id,
                    interaction_form=interaction_form,
                )
            # V3（§7.3 W5）：连续 2 次 correct∧absorbed∧零提示∧生成式 → 显式升档宣告
            shift = policy.band_shift(
                plan,
                verdict="correct",
                uptake=judge.get("uptake"),
                hint_used=False,
                elapsed_ms=spent_ms,
                form=interaction_form,
                step_no=session.current_step,
            )
            if shift == "up" and policy.current_tier(plan) < policy.TIER_PROFICIENT:
                async for ev in self._apply_tier_shift(
                    session, ctx, direction="up", trigger="consecutive_absorbed"
                ):
                    yield ev
            async for event in self._on_correct(session, steps, ctx, meta, judge=judge):
                yield event
        elif verdict == "partial":
            plan["fast_path"] = False  # 首步未过 → 退出快速通道，回正常阶梯
            # V2（DESIGN §3.3）：错因假设驱动的追问——判答后的引导文本针对 top-1
            # 错因假设，不再重发「新一批选项」
            policy.record_hypothesis(
                plan, session.current_step, judge.get("misconception"), judge.get("error_move")
            )
            _pure_help = _is_pure_help(message, _help_kind)
            if _record and not _pure_help:  # 纯求助不写学情（求助不是错误作答）
                await self.record_step_outcome(
                    session,
                    step,
                    verdict,
                    judge,
                    ctx,
                    client_msg_id=client_msg_id,
                    interaction_form=interaction_form,
                )
            session.awaiting_attempt = False
            # G1（DESIGN §3.4 / A17 take-up 双向权变）：partial 且 uptake=not_absorbed
            # → 升 1 档（take-up 不止看对错，还看是否真的吸收）
            if judge.get("uptake") == "not_absorbed":
                raised = policy.set_scaffold(
                    plan,
                    session.current_step,
                    policy.adjust_scaffold(
                        int(step.get("scaffold_pos") or 0), verdict="partial", uptake="not_absorbed"
                    ),
                )
                self._sync_hint_level(session, raised)
            # G2：本轮追问后假设未被排除 → 未排除轮数 +1；同一假设连续 2 轮未排除
            # → 升脚手架档而非换问法（DESIGN §3.3.4c，上限档 3 示范）
            policy.mark_probe_unresolved(plan, session.current_step)
            stuck = policy.hypothesis_stuck(plan, session.current_step)
            if stuck and not step.get("was_revealed"):
                raised = policy.set_scaffold(
                    plan,
                    session.current_step,
                    min(int(step.get("scaffold_pos") or 0) + 1, policy.HINT_ACTION_MAX),
                )
                self._sync_hint_level(session, raised)
                logger.info(
                    "socratic.hypothesis_stuck_raised",
                    session_id=str(session.id),
                    step=session.current_step,
                    scaffold=raised,
                )
            await ctx.db.flush()
            if _record and not _pure_help and len((message or "").strip()) >= 4:
                rid = await self._record_attempt_error(
                    session, message, ctx, judge=judge, step=step
                )
                if rid:
                    meta.setdefault("pending_error_analysis", []).append(rid)
            teaching = await self._teaching_context(session, step, ctx)
            top = policy.top_hypothesis(plan, session.current_step)
            # G2（DESIGN §3.3.4a）：追问靶点显式对齐 top-1 假设——probe 缺失时按
            # top-1 的 error_move 构造靶点，而非泛化 feedback_hint
            probe_hint = judge.get("probe_question")
            if not probe_hint and top and (top.get("error_move") or "").strip():
                probe_hint = f"围绕「{top['error_move']}」追问一个可核对的具体问题"
            if not probe_hint:
                probe_hint = judge.get("feedback_hint") or "把他的含糊点变成一个具体问题"
            async for event in self._stream_student_text(
                ctx,
                session,
                messages=[
                    {
                        "role": "user",
                        "content": self._guide_content(
                            prompts.PARTIAL_FOLLOWUP.format(
                                question=session.question_text,
                                step_no=session.current_step,
                                student_answer=message,
                                attempts_history=self._attempts_block(session),
                                feedback_hint=judge.get("feedback_hint") or "表述不完整",
                                probe_hint=probe_hint,
                                hypothesis_block=self._hypothesis_block(top),
                                teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                                assertion=step["assertion"],
                                reason=step["reason"],
                                leak_rule=prompts.LEAK_RULE,
                            ),
                            session,
                            session.current_step,
                        ),
                    }
                ],
                fallback="方向对了一半——能把你的想法再说具体一点吗？你打算对哪个式子动手？",
                scene="socratic_guide",
            ):
                yield event
            async for event in self._figure_events(session, session.current_step, frame_limit=1):
                yield event
            if not _pure_help:
                yield {
                    "type": "card",
                    "data": self._error_analysis_card(session, step, verdict, judge),
                }
            # V3（§4.1 move 显式命名 + §8 剧本）：partial 追问出口挂 choose_form——
            # 探因形式由规则引擎定（R16 公式缺口→cloze 等），free_text 不发卡
            plan["last_verdict"] = "partial"
            plan["last_misconception"] = judge.get("misconception")
            plan["last_error_move"] = judge.get("error_move")
            plan["last_hypothesis_kp"] = judge.get("hypothesis_kp")
            # 预算耗尽兜底（partial 也算无进展）：必须在发下一张追问卡之前消费——
            # 2026-10-28 修复：此前 partial 分支先 probe 再查预算，且 demo_issued 后
            # 没有出口分支，导致 27/8 轮仍可无限追问（真实会话实测）。
            _exhausted = policy.round_exhausted(plan, session.current_step)
            if _exhausted or step.get("exit_offer"):
                if _exhausted and not step.get("demo_issued") and not step.get("exit_offer"):
                    if int(step.get("demo_deferrals") or 0) == 0 and not step.get(
                        "demo_offer_issued"
                    ):
                        meta["routing_reason"] = "rt_demo_confirm"
                        async for ev in self._demo_confirm_events(session, step):
                            yield ev
                    else:
                        meta["routing_reason"] = "rt_demo_declined_exit"
                        step["exit_offer"] = True
                        yield {
                            "type": "token",
                            "data": {"text": self._exit_offer_text(plan, session.current_step)},
                        }
                        yield {"type": "card", "data": self._exit_offer_card(session)}
                    return
                # 已示范仍不过 / 出口已提出未确认：出口确认卡（T10）
                step["exit_offer"] = True
                meta["routing_reason"] = "rt_exit_offer"
                yield {
                    "type": "token",
                    "data": {"text": self._exit_offer_text(plan, session.current_step)},
                }
                yield {"type": "card", "data": self._exit_offer_card(session)}
                return
            for ev in await self._probe_interaction_events(session, step, ctx, move="probe_cause"):
                yield ev
        elif verdict == "wrong":
            async for event in self._on_wrong(
                session,
                step,
                message,
                judge,
                ctx,
                meta,
                client_msg_id=client_msg_id,
                _record=_record,
                interaction_form=interaction_form,
                spent_ms=spent_ms,
            ):
                yield event
        elif verdict == "clarification":
            # G2（DESIGN §3.3.4b）：学生反驳/质疑 → 轮转下一假设（后续追问切换靶点）；
            # challenge 确定性短路（_is_challenge → judge 返回 clarification）同在此覆盖
            rotated = policy.rotate_hypothesis(plan, session.current_step)
            if rotated is not None:
                logger.info(
                    "socratic.hypothesis_rotated",
                    session_id=str(session.id),
                    step=session.current_step,
                    to=(rotated.get("error_move") or "")[:60] or None,
                )
            teaching = await self._teaching_context(session, step, ctx)
            async for event in self._stream_student_text(
                ctx,
                session,
                messages=[
                    {
                        "role": "user",
                        "content": self._guide_content(
                            prompts.CLARIFICATION_FOLLOWUP.format(
                                question=session.question_text,
                                step_no=session.current_step,
                                student_message=message,
                                attempts_history=self._attempts_block(session),
                                teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                                assertion=step["assertion"],
                                reason=step["reason"],
                                leak_rule=prompts.LEAK_RULE,
                            ),
                            session,
                            session.current_step,
                        ),
                    }
                ],
                fallback="你是在追问刚才的判断。先回到这一步的条件：它和你刚才说的理由能直接对应吗？",
                scene="socratic_guide",
            ):
                yield event
            # V2（DESIGN §3.6 选项单发）：澄清后不再补发选项——每步 choice_issued
            # 置位后 partial/clarification/wrong/回归分支一律不再生成选项。
            # V4（§3.4b Z2 / T3c）：澄清文本回答保留（对话语义），收尾追加 nudge
            # 按钮卡——对话回合不再以裸文本结束（[回到这一步] 聚焦未答交互卡）。
            meta["routing_reason"] = "rt_clarify_nudge"
            async for ev in self._nudge_card_events(session, lead="回到这一步继续作答"):
                yield ev
        else:  # off_topic —— 人性化拉回，绝不连续重复同一句（截图事故防复发）
            streak = int((session.plan or {}).get("off_topic_streak") or 0) + 1
            self._set_plan_key(session, "off_topic_streak", streak)
            last_tutor_msg = self._last_tutor_question(session)
            text = ""
            if streak == 1:
                # 第一次跑题：LLM 生成带上下文的自然拉回（非流式短文本，便于查重）
                text = (
                    await self._chat(
                        ctx,
                        [
                            {
                                "role": "user",
                                "content": prompts.OFF_TOPIC_REANCHOR_USER.format(
                                    question=session.question_text,
                                    tutor_last_question=last_tutor_msg or "（刚提出引导问题）",
                                    student_message=message[:200],
                                    assertion=step["assertion"],
                                    reason=step["reason"],
                                    leak_rule=prompts.LEAK_RULE,
                                ),
                            }
                        ],
                        temperature=0.6,
                        max_tokens=300,
                        thinking=False,
                        scene="socratic_reanchor",
                    )
                    or ""
                ).strip()
            # 反重复闸门：生成失败/输出为空/疑似 JSON/与上一句复读 → 确定性轮换文案
            if (
                not text
                or text.startswith("{")
                or self._norm_reply(text) == self._norm_reply(last_tutor_msg)
            ):
                text = self._off_topic_variant(streak)
            yield {"type": "token", "data": {"text": text}}
            # V4（§3.4b Z3 / T3d）：拉回文本保留，收尾追加 nudge 按钮卡——
            # 对话回合不再以裸文本结束
            meta["routing_reason"] = "rt_offtopic_nudge"
            async for ev in self._nudge_card_events(session, lead="先做完这道题，马上就能聊别的"):
                yield ev

        # T05 P1：converging 轮 _on_correct 已发“converging”进度卡，这里不再补
        # “correct”，避免同一轮两张 socratic_progress；其它 verdict 仍由这里兜底。
        already_converging = (
            verdict == "correct" and policy.get_phase(plan) == policy.PHASE_CONVERGING
        )
        if verdict != "new_problem" and not already_converging:
            yield {"type": "card", "data": await self._progress_card(session, verdict, ctx)}

    async def _on_correct(
        self,
        session: TutorSession,
        steps: list[dict],
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        judge: dict | None = None,
    ) -> AsyncGenerator[dict, None]:
        plan = session.plan
        step_no = session.current_step
        cur_state = policy.step_state(plan, step_no)
        prev_max = int(cur_state.get("max_scaffold_reached") or 0)
        # V2（DESIGN §3.4）：独立答对（低档）累计 streak；替代旧「答对硬归零 hint_level」
        if int(cur_state.get("scaffold_pos") or 0) <= 1:
            plan["streak_independent"] = int(plan.get("streak_independent") or 0) + 1
        else:
            plan["streak_independent"] = 0
        # G1（DESIGN §3.4 / A17 take-up 双向权变）：correct 且 uptake=absorbed → 同步降 1 档
        # （fading 主路径，补齐「成功降档」半边）；在 streak 判定之后执行——
        # 本轮按作答时的档位计独立口径，降档影响的是下一轮的显示与起点
        uptake = (judge or {}).get("uptake")
        if uptake == "absorbed":
            lowered = policy.set_scaffold(
                plan,
                step_no,
                policy.adjust_scaffold(
                    int(cur_state.get("scaffold_pos") or 0), verdict="correct", uptake="absorbed"
                ),
            )
            self._sync_hint_level(session, lowered)
            logger.info(
                "socratic.scaffold_lowered_on_absorbed",
                session_id=str(session.id),
                step=step_no,
                scaffold=lowered,
            )
        # G2/G6 状态归位：答对视为当前假设被排除 + 本步答对计数（bypass「无 correct」判据）
        policy.resolve_hypotheses(plan, step_no)
        if cur_state:
            cur_state["correct_count"] = int(cur_state.get("correct_count") or 0) + 1
        session.attempts_on_step = 0
        session.awaiting_attempt = False

        if step_no >= len(steps):
            # 最后一步完成 → V3 reflecting 轨迹回放（W6：程序化数据，禁套话）→
            # 收敛确认轮（DESIGN §3.2 S4 KEEP：任何回应放行不计分）；complete 卡延后到 wrapped
            policy.set_phase(plan, policy.PHASE_CONVERGING)
            policy.set_stage(plan, policy.STAGE_REFLECTING)
            session.awaiting_attempt = True  # 收敛轮仍需等待学生回应（复用既有闸门语义）
            await ctx.db.flush()
            meta["phase"] = policy.PHASE_CONVERGING
            # W6 排期收口：回放卡复习排期与 FSRS 同源（learner_snapshot.fsrs_days
            # = days_until(max stability)）——fail-open：快照失败不带排期，不阻塞回放
            fsrs_days = None
            try:
                from app.services.learning_profile import learner_snapshot

                _kp_codes = [
                    s.get("kp_code") for s in steps if isinstance(s, dict) and s.get("kp_code")
                ]
                fsrs_days = (
                    await learner_snapshot(ctx.db, ctx.user_id, kp_codes=_kp_codes or None)
                ).get("fsrs_days")
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.replay_fsrs_unavailable", error=str(e)[:120])
            replay = ix_materials.build_replay_data(plan, session, fsrs_days=fsrs_days)
            if replay is not None:
                yield {"type": "token", "data": {"text": prompts.REFLECT_REPLAY_LEAD}}
                yield {
                    "type": "card",
                    "data": {
                        "card_type": "socratic_replay",
                        "session_id": str(session.id),
                        "replay": replay,
                    },
                }
            # reflecting 自我解释卡（choose_form：stage=reflecting → selfex；
            # 选项数随 tier：T0 2 项 → T3 4 项）
            selfex_spec = None
            try:
                selfex_spec = await ix_materials.build_selfex_spec(
                    self._material_chat(ctx),
                    question_stem=(steps[-1].get("assertion") or "")[:120],
                    n_options=2 + min(policy.current_tier(plan), 2),
                    plan=plan,
                    current_step=step_no,
                )
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.reflect_selfex_failed", error=str(e)[:120])
            async for event in self._stream_student_text(
                ctx,
                session,
                messages=[
                    {
                        "role": "user",
                        "content": prompts.CONVERGE_INVITE.format(
                            question=session.question_text,
                            steps_count=len(steps),
                        ),
                    }
                ],
                fallback="全部做完了！说说看，这道题的关键是哪一步、为什么那一步要这么做？",
                scene="socratic_guide",
            ):
                yield event
            if selfex_spec is not None:
                decision = interactions.choose_form(
                    phase=policy.PHASE_CONVERGING,
                    stage=policy.STAGE_REFLECTING,
                    move="self_explain",
                    tier=policy.current_tier(plan),
                    traits=self._traits_of(session, steps[-1]),
                    last_perf=self._last_perf_of(plan, step_no),
                    history=plan.get("interaction_history"),
                )
                if decision.form == interactions.FORM_SELFEX:
                    yield {
                        "type": "card",
                        "data": self._issue_interaction(
                            session,
                            decision=decision,
                            spec=selfex_spec,
                            step_no=0,
                            allow_skip=True,
                            skip_label="我想直接结束",
                        ),
                    }
            yield {"type": "card", "data": await self._progress_card(session, "converging", ctx)}
            self._touch_plan(session)
            return

        done_step = step_no
        session.current_step += 1
        # V4（§5.1）：步切换是 learner_snapshot 刷新三时机之一（重算 tier_snapshot
        # + tier_of 显式换挡； fragile_hit 封顶在此生效）
        await self._refresh_tier(session, ctx)
        # V2（DESIGN §3.4 自适应渐退）：下一步起点 = max(0, 上一步实际到达的最高档 − 1)
        start_pos = policy.next_step_start_pos(prev_max)
        next_state = policy.step_state(plan, session.current_step)
        if not next_state.get("max_scaffold_reached"):
            policy.set_scaffold(plan, session.current_step, start_pos)
        session.hint_level = min(int(next_state.get("scaffold_pos") or 0), MAX_HINT_LEVEL)
        await ctx.db.flush()
        next_step = steps[session.current_step - 1]
        teaching = await self._teaching_context(session, next_step, ctx)
        async for event in self._stream_student_text(
            ctx,
            session,
            messages=[
                {
                    "role": "user",
                    "content": self._guide_content(
                        prompts.GUIDE_NEXT_STEP.format(
                            question=session.question_text,
                            done_step=done_step,
                            step_no=session.current_step,
                            steps_count=len(steps),
                            teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                            assertion=next_step["assertion"],
                            reason=next_step["reason"],
                            leak_rule=prompts.LEAK_RULE,
                        ),
                        session,
                        session.current_step,
                    ),
                }
            ],
            fallback=prompts.FALLBACK_GUIDE_TEXT,
            scene="socratic_guide",
            extra_note=(
                prompts.GUIDE_HARD_NOTE if session.plan.get("difficulty") == "hard" else ""
            ),
        ):
            yield event
        # F13：先展示刚完成步骤的完整图形（视觉确认，答对后不再有泄题约束），
        # 再给下一步的构图帧（引导阶段仅构图）
        async for event in self._figure_events(session, done_step, frame_limit=None):
            yield event
        async for event in self._figure_events(session, session.current_step, frame_limit=1):
            yield event
        # V3（§4.1 红线 b）：下一步作答形式由 choose_form 决定（替换 V2 固定选项单发）——
        # choice 形式走既有 socratic_step_choice 协议（组件 KEEP，下发权收编进选择器）；
        # assemble/cloze 等发 socratic_interaction；free_text 不发卡。
        if not next_state.get("choice_issued"):
            next_decision = interactions.choose_form(
                phase=policy.get_phase(plan),
                stage=policy.get_stage(plan),
                move="confirm" if judge and judge.get("uptake") == "absorbed" else "elicit",
                tier=policy.current_tier(plan),
                traits=self._traits_of(session, next_step),
                scaffold_pos=int(next_state.get("scaffold_pos") or 0),
                last_perf=self._last_perf_of(plan, done_step),
                history=plan.get("interaction_history"),
            )
            async for event in self._issue_step_interaction(
                session, next_step, session.current_step, next_decision, ctx
            ):
                yield event

    async def _record_attempt_error(
        self,
        session: TutorSession,
        message: str,
        ctx: SkillContext,
        *,
        judge: dict | None = None,
        step: dict | None = None,
    ) -> None:
        """om5 修复轮 D1：引导判错（wrong/partial）自动入错题本，带会话/消息溯源。

        partial 也收录：方法对结论错同样是错题；收录失败绝不阻塞引导主流程。
        V2（DESIGN §5.3.1 错题归因补全）：补传 error_type=judge.misconception、
        kp_code=step.kp_code（KC 标注解析后的学情侧编码）。
        返回新建记录 id（仅当需要 AI 错因回填时），由调用方在主事务 commit 后
        调度 _async_error_analysis——独立 session 读不到未提交行，不能在此同步 await。
        """
        try:
            from app.gateway.student_router import _upsert_error_record

            judge = judge or {}
            error_type = judge.get("misconception")
            kp_code = (step or {}).get("kp_code")
            record, created = await _upsert_error_record(
                ctx.db,
                uuid.UUID(ctx.user_id),
                question_text=session.question_text,
                answer_text=(message or "")[:500],
                source_channel="auto_judge",
                error_type=error_type,
                kp_code=kp_code,
                conversation_id=uuid.UUID(ctx.conversation_id),
                message_id=session.message_id,
                origin="socratic",
            )
            await ctx.db.flush()
            # 评审修复：错因 AI 回填（_async_error_analysis 用独立 session 读已提交行）
            # 不能在主事务 commit 前同步 await（read committed 读不到未提交行→静默失效）；
            # 返回 record_id 由 _followup 在主事务 commit 之后以 create_task 调度
            return str(record.id) if created and error_type is None else None
        except Exception as e:
            logger.warning("socratic_error_record_failed", error=str(e)[:120])
            return None

    async def _on_wrong(
        self,
        session: TutorSession,
        step: dict,
        message: str,
        judge: dict,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        client_msg_id: str | None = None,
        _record: bool = True,
        interaction_form: str | None = None,
        spent_ms: int = 0,
    ) -> AsyncGenerator[dict, None]:
        plan = session.plan
        plan["fast_path"] = False  # 答错 → 退出快速通道，进入正常阶梯（不惩罚）
        session.attempts_on_step += 1
        # V2（DESIGN §3.4 take-up 权变升降，替换按错误次数机械封顶）：
        # wrong/uptake=not_absorbed → 升 1 档（G1 接线：升降统一走 policy.adjust_scaffold，
        # 上限受出口规则约束，见下）
        new_pos = policy.set_scaffold(
            plan,
            session.current_step,
            policy.adjust_scaffold(
                int(step.get("scaffold_pos") or 0), verdict="wrong", uptake=judge.get("uptake")
            ),
        )
        self._sync_hint_level(session, new_pos)
        level_name = prompts.LEVEL_NAMES.get(min(new_pos, MAX_HINT_LEVEL)) or "point"
        counts = dict(session.hint_counts or {})
        hint_key = prompts.SCAFFOLD_HINT_KEY.get(new_pos, "point")
        counts[hint_key] = counts.get(hint_key, 0) + 1
        session.hint_counts = counts
        session.awaiting_attempt = True
        self._bump_step_stat(session, "hints")
        await ctx.db.flush()

        # V2（DESIGN §5.1/§5.3.1）：软正确信号写掌握度（wrong 以 correct=False、
        # weight=1.0——错误也是证据）+ 错题归因补全（error_type/kp_code）；
        # regenerate（_record=False）不写学情（快照语义：不得重复计数）；
        # 纯求助（「不知道怎么写」）不是错误作答，不写学情/错题本、不发错因卡。
        _pure_help = _is_pure_help(message)
        if _record and not _pure_help:
            await self.record_step_outcome(
                session,
                step,
                "wrong",
                judge,
                ctx,
                client_msg_id=client_msg_id,
                interaction_form=interaction_form,
            )
            rid = await self._record_attempt_error(session, message, ctx, judge=judge, step=step)
            if rid:
                meta.setdefault("pending_error_analysis", []).append(rid)

        # V2（DESIGN §3.3）：错因假设入队（misconception × error_move 去重）
        policy.record_hypothesis(
            plan, session.current_step, judge.get("misconception"), judge.get("error_move")
        )
        # G2：本轮追问后 top-1 假设未被排除 → 计数 +1（连续 2 轮未排除 → 升档，
        # wrong 路径每轮 +1 已由权变规则承担，此处记观测日志）
        policy.mark_probe_unresolved(plan, session.current_step)
        if policy.hypothesis_stuck(plan, session.current_step):
            logger.info(
                "socratic.hypothesis_stuck_raised",
                session_id=str(session.id),
                step=session.current_step,
                scaffold=new_pos,
            )

        # V2（DESIGN §3.5 触发器 2 受挫门控，主路径）：同步 concept/reading 连错 2 次
        # 或 wrong 累计 3 次 → 前置绕行补课（无可回溯前置时降级加档兜底）；
        # G3：judge.hypothesis_kp 作为行为信号透传（命中前置链时优先作为绕行目标）
        if policy.frustration_gate_hit(
            plan, session.current_step, verdict="wrong", misconception=judge.get("misconception")
        ):
            # V3（§7.3 W5）：wrong_count 已累积——先做降档判定（同卡点 2 错/假设卡死）
            shift = policy.band_shift(
                plan,
                verdict="wrong",
                uptake=judge.get("uptake"),
                hint_used=True,
                elapsed_ms=spent_ms,
                form=interaction_form,
                step_no=session.current_step,
            )
            if shift == "down" and policy.current_tier(plan) > policy.TIER_COLD:
                async for ev in self._apply_tier_shift(
                    session, ctx, direction="down", trigger="wrong_streak_or_stuck"
                ):
                    yield ev
            # V4：同回合 T6（stall≥2 路由）已尝试 detour → 不重复 locate_gap
            # （T6 失败的降级兜底仍由下方 forced 档 3 承担——Failure UX 纪律一致）
            if meta.pop("route_detour_attempted", False):
                detour_events, started = [], False
            else:
                detour_events, started = await self._try_start_detour(
                    session,
                    step,
                    origin="frustration",
                    ctx=ctx,
                    meta=meta,
                    hypothesis_kp=judge.get("hypothesis_kp"),
                )
            if started:
                for ev in detour_events:
                    yield ev
                return
            # 启动失败（无可回溯前置/零邻接/物料失败/物料泄题）→ 降级为强制档 3
            # 工作示例兜底（DESIGN §9 Failure UX：补课失败 → 原步强制档 3）
            forced = policy.set_scaffold(
                plan, session.current_step, max(int(step.get("scaffold_pos") or 0), 3)
            )
            self._sync_hint_level(session, forced)

        # 连续受挫 ≥2 次 → 注入安抚降负指引（SRS §3.1.7）
        negative_signal = bool(_NEGATIVE_EMOTION_RE.search(message or ""))
        extra_note = (
            prompts.SOOTHE_NOTE if (session.attempts_on_step >= 2 or negative_signal) else ""
        )
        if session.plan.get("difficulty") == "hard":
            extra_note += prompts.GUIDE_HARD_NOTE

        # V3（§5.5 W3）：押注读消费——被押路线实走失败（wrong）首次触发
        # 「回看你的押注」话术（一次性；押注不判分，实走验证在引导中兑现）
        wager_due = policy.wager_review_due(plan)
        if wager_due is not None:
            policy.mark_wager_reviewed(plan)
            yield {
                "type": "token",
                "data": {
                    "text": (
                        f"回头看你 planning 时押的路线 {wager_due.get('wager')}——"
                        "实走在这里卡住了。回看当时选它的理由，对照这步找走岔的位置，"
                        "再决定是沿原路线修，还是换一条。"
                    )
                },
            }

        # V2（DESIGN §3.6 轮次预算硬闸）：8 轮无进展 → 出口（示范 → 复述 → 学生确认制揭示），
        # 永不无限追问；档 3 后不再追问（封顶出口规则与预算耗尽同一条规则）
        # V4（§3.4b Z4 / T-DEMO / T-DEMO2 / T10 REPLACE）：示范改为确认制按钮卡——
        # 首耗尽 → socratic_confirm（demo_retry 限 1 次）；拒绝后再耗尽 → 强制出口卡；
        # 已示范仍不过 → 出口确认按钮卡（T10）。均以可点选卡收尾，绝不自动揭示。
        exhausted = policy.round_exhausted(plan, session.current_step)
        if step.get("exit_offer"):
            # 出口选择已提出而学生未确认继续答错：重发出口选择（确定性文案，绝不追问）
            yield {
                "type": "token",
                "data": {"text": self._exit_offer_text(plan, session.current_step)},
            }
            yield {"type": "card", "data": self._exit_offer_card(session)}
            return
        if exhausted and not step.get("demo_issued"):
            if int(step.get("demo_deferrals") or 0) == 0 and not step.get("demo_offer_issued"):
                meta["routing_reason"] = "rt_demo_confirm"
                async for ev in self._demo_confirm_events(session, step):
                    yield ev
                return
            meta["routing_reason"] = "rt_demo_declined_exit"
            step["exit_offer"] = True
            yield {
                "type": "token",
                "data": {"text": self._exit_offer_text(plan, session.current_step)},
            }
            yield {"type": "card", "data": self._exit_offer_card(session)}
            yield {"type": "card", "data": await self._progress_card(session, "wrong", ctx)}
            return
        if exhausted and step.get("demo_issued"):
            # 已示范仍复述不过 → 出口选择（T10；非最后一步档 4 揭示该步 / 最后一步
            # 既有 answer→confirm 整题揭示——find_leak 对最后一步的档 4 必拦截）
            step["exit_offer"] = True
            meta["routing_reason"] = "rt_exit_offer"
            yield {
                "type": "token",
                "data": {"text": self._exit_offer_text(plan, session.current_step)},
            }
            yield {"type": "card", "data": self._exit_offer_card(session)}
            yield {"type": "card", "data": await self._progress_card(session, "wrong", ctx)}
            return

        level_desc, level_task = prompts.WRONG_LEVEL_TASK.get(
            min(new_pos, MAX_HINT_LEVEL), prompts.WRONG_LEVEL_TASK[MAX_HINT_LEVEL]
        )
        teaching = await self._teaching_context(session, step, ctx)
        # G2（DESIGN §3.3.4a）：追问靶点显式对齐 top-1 假设——probe 缺失时按 top-1 的
        # error_move 构造靶点，而非泛化 feedback_hint
        top = policy.top_hypothesis(plan, session.current_step)
        probe_hint = judge.get("probe_question")
        if not probe_hint and top and (top.get("error_move") or "").strip():
            probe_hint = f"围绕「{top['error_move']}」追问一个可核对的具体问题"
        if not probe_hint:
            probe_hint = judge.get("feedback_hint") or "针对他的错因发一个具体问题"
        feedback_extra = extra_note + (prompts.RETELL_NOTE if new_pos >= 3 else "")
        async for event in self._stream_student_text(
            ctx,
            session,
            messages=[
                {
                    "role": "user",
                    "content": self._guide_content(
                        prompts.WRONG_FEEDBACK.format(
                            question=session.question_text,
                            step_no=session.current_step,
                            student_answer=message,
                            attempts_history=self._attempts_block(session),
                            misconception=judge.get("misconception") or "未分类",
                            error_move=judge.get("error_move") or "（未定位到具体动作）",
                            evidence_quote=judge.get("evidence_quote") or "（无）",
                            probe_hint=probe_hint,
                            hypothesis_block=self._hypothesis_block(top),
                            teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                            assertion=step["assertion"],
                            reason=step["reason"],
                            leak_rule=prompts.LEAK_RULE,
                            level_desc=level_desc,
                            level_task=level_task,
                        ),
                        session,
                        session.current_step,
                    ),
                }
            ],
            fallback=prompts.FALLBACK_GUIDE_TEXT,
            scene="socratic_hint",
            extra_note=feedback_extra,
        ):
            yield event
        # F13：本步配图（仅构图帧——答错纠偏同样不给答案性标注）
        async for event in self._figure_events(session, session.current_step, frame_limit=1):
            yield event
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_hint",
                "session_id": str(session.id),
                "level": min(new_pos, MAX_HINT_LEVEL),
                "level_name": level_name,
                # V2 卡片族扩展（DESIGN §6.2）：五档脚手架名
                "scaffold_label": policy.SCAFFOLD_LABELS.get(new_pos),
            },
        }
        # V2（DESIGN §6.2 新卡）：错因分析卡——verdict/misconception/error_move/
        # evidence_quote/kp_name/probe_question，前端渲染「错在哪 + 追问」；
        # 纯求助不贴错因标签（学生只是卡住，不是做错）。
        if not _pure_help:
            yield {"type": "card", "data": self._error_analysis_card(session, step, "wrong", judge)}
        # V2（DESIGN §3.6 选项单发）：wrong 后不再补发选项——杀死循环靠「不重发」
        # V3（§8 剧本）：wrong 追问出口挂 choose_form+误概念剧本（expose→conflict
        # 教师卡壳→transfer 快检）；free_text 不发卡（R17 wrong 后禁 choice）
        plan["last_verdict"] = "wrong"
        plan["last_misconception"] = judge.get("misconception")
        plan["last_error_move"] = judge.get("error_move")
        plan["last_hypothesis_kp"] = judge.get("hypothesis_kp")
        for ev in await self._probe_interaction_events(
            session,
            step,
            ctx,
            move=(
                "counter_example"
                if policy.hypothesis_stuck(plan, session.current_step)
                else "probe_cause"
            ),
        ):
            yield ev

    # ========== V2 对话策略引擎：学情接线 / KC 标注 / detour / 沉淀 ==========

    def _sync_hint_level(self, session: TutorSession, scaffold_pos: int) -> None:
        """hint_level 列与五档脚手架同步（列继续存 0-3 与旧语义兼容，DESIGN §3.4）"""
        session.hint_level = min(max(int(scaffold_pos), 0), MAX_HINT_LEVEL)

    async def _weak_top3_names(self, ctx: SkillContext) -> list[str]:
        """画像薄弱 Top3 名称（fail-open）：优先学情画像聚合，回退基础档案 weak_points"""
        try:
            from app.services.learning_profile import get_learning_profile_service

            svc = get_learning_profile_service()
            profile = await svc.get_profile(ctx.db, ctx.user_id)
            data = getattr(profile, "to_card_data", None)
            if callable(data):
                card = data()
                names = [
                    str(w.get("kp_name") or w.get("name") or "")
                    for w in (card.get("weak_points") or [])
                ]
                return [n for n in names if n][:3]
        except Exception:
            pass
        try:
            from app.models.user_profile import UserProfile

            result = await ctx.db.execute(
                select(UserProfile).where(UserProfile.user_id == ctx.user_id)
            )
            profile = result.scalar_one_or_none()
            return [str(w) for w in (profile.weak_points or []) if w][:3] if profile else []
        except Exception:
            return []

    async def _user_has_mastery_records(self, ctx: SkillContext) -> bool:
        """§5.3 冷启动判别：用户是否已有任何 mastery_records（有档案 vs 新用户）。
        查询失败 → False（按新用户冷启动起步 1 保守处理，fail-open）。"""
        try:
            from sqlalchemy import literal_column

            from app.models.coursework import MasteryRecord

            rs = await ctx.db.execute(
                select(literal_column("1"))
                .select_from(MasteryRecord)
                .where(MasteryRecord.user_id == uuid.UUID(ctx.user_id))
                .limit(1)
            )
            return rs.first() is not None
        except Exception as e:
            logger.warning("socratic.has_mastery_records_failed", error=str(e)[:120])
            return False

    @staticmethod
    def _weak_hit(weak_names: list[str], kp_name: str | None) -> bool:
        """画像 weak_top3 是否命中本步 kp 名称（双向子串模糊匹配，fail-open 宽松）"""
        if not kp_name or not weak_names:
            return False
        kp = kp_name.strip()
        return any(bool(kp) and (kp in w or w in kp) for w in weak_names if w)

    async def _resolve_kp(self, ctx: SkillContext, kp_name: str) -> str | None:
        """知识点名称 → 学情侧编码（复用 student_router._resolve_kp_code，单一口径）"""
        try:
            from app.gateway.student_router import _resolve_kp_code

            return await _resolve_kp_code(ctx.db, None, kp_name)
        except Exception as e:
            logger.warning("socratic.resolve_kp_failed", name=kp_name[:40], error=str(e)[:120])
            return None

    async def _mastery_baseline(self, ctx: SkillContext, steps: list[dict]) -> dict:
        """本题 kp 集合的初始掌握度（完成卡 before 唯一取数源，DESIGN §3.2 S0）。
        MasterySnapshot 同日覆盖为最新后验值——会话末现查只能得到 after。"""
        codes = sorted({s.get("kp_code") for s in steps if s.get("kp_code")})
        if not codes:
            return {}
        try:
            from app.models.coursework import MasteryRecord
            from app.models.knowledge_point import KnowledgePoint

            rs = await ctx.db.execute(
                select(KnowledgePoint.code, KnowledgePoint.id).where(KnowledgePoint.code.in_(codes))
            )
            code_to_id = dict(rs.all())
            base: dict[str, Any] = {}
            for code in codes:
                kp_id = code_to_id.get(code)
                if kp_id is None:
                    base[code] = None
                    continue
                mr = await ctx.db.get(MasteryRecord, (uuid.UUID(ctx.user_id), kp_id))
                base[code] = float(mr.mastery) if mr is not None else None
            return base
        except Exception as e:
            logger.warning("socratic.mastery_baseline_failed", error=str(e)[:150])
            return {}

    async def _kp_candidates_block(self, ctx: SkillContext, *, limit: int = 80) -> str:
        """RC1（kp_code 归一断裂修复）：DB KP 候选表（「名称 编码」行集）注入 KC
        标注 prompt——让 LLM 从候选中选名称而非自由命名（自由名无法回填 kp_code，
        是 KG 路由全链在真实环境失效的总根源）。查询失败 → 空串（fail-open，
        prompt 中候选表段为空，KC 标注退回自由命名+后端归一兜底）。"""
        try:
            from app.models.knowledge_point import KnowledgePoint

            rows = (
                await ctx.db.execute(
                    select(KnowledgePoint.code, KnowledgePoint.name).order_by(KnowledgePoint.code)
                )
            ).all()
            lines = [f"{(r[1] or '').strip()} {r[0]}" for r in rows if r[0]][:limit]
            return "\n".join(lines)
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.kp_candidates_query_failed", error=str(e)[:120])
            return ""

    async def _kc_tag(self, question: str, steps: list[dict], ctx: SkillContext) -> dict[int, str]:
        """KC 标注（DESIGN §4.3）：题目/步骤 → 知识点名称。一次结构化调用，
        ≤3s 硬超时；异常/超时/解析失败 → 空 dict（步骤无 kp，优雅降级为现状行为）。
        RC1：user prompt 注入 DB KP 候选表（名称+编码），LLM 从候选中选。"""
        try:
            steps_block = "\n".join(
                f"第{i}步：{s['assertion']}" for i, s in enumerate(steps, start=1)
            )
            kp_candidates = await self._kp_candidates_block(ctx)
            raw = await asyncio.wait_for(
                self._chat(
                    ctx,
                    [
                        {"role": "system", "content": prompts.KC_TAG_SYSTEM},
                        {
                            "role": "user",
                            "content": prompts.KC_TAG_USER.format(
                                question=question[:1500],
                                steps_block=steps_block,
                                kp_candidates=kp_candidates or "（候选表不可用——按通用名称命名）",
                            ),
                        },
                    ],
                    temperature=0.1,
                    max_tokens=400,
                    thinking=False,
                    scene="socratic_kc_tag",
                ),
                timeout=_KC_TAG_TIMEOUT_S,
            )
        except Exception as e:
            logger.info("socratic.kc_tag_failed", error=str(e)[:150])
            return {}
        if not raw:
            return {}
        try:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            data = json.loads(m.group(0)) if m else None
        except (json.JSONDecodeError, TypeError):
            data = None
        if not isinstance(data, dict):
            return {}
        out: dict[int, str] = {}
        q_kp = str(data.get("question_kp") or "").strip()
        if q_kp and steps:
            out[1] = q_kp  # 题目级 kp 兜底记到首步
        for item in data.get("steps") or []:
            if not isinstance(item, dict):
                continue
            try:
                no = int(item.get("step"))
            except (TypeError, ValueError):
                continue
            name = str(item.get("kp") or "").strip()
            if 1 <= no <= len(steps) and name:
                out[no] = name
        return out

    async def _opening_gate_detour(
        self, session: TutorSession, ctx: SkillContext
    ) -> list[dict] | None:
        """V2 开场门控（DESIGN §3.5 触发器 1）：首步 kp 前置链上存在掌握度 <0.4 的祖先
        → 不进 S0 追问，直接给「先补 5 分钟」提议卡。无可回溯前置/零邻接/物料失败 →
        返回 None（正常开场，后续受挫/求助门控兜底），绝不静默空转冒充已绕行。

        G8（DESIGN §3.5 / §10.3 步骤 10）：**无任何 mastery_records 的新用户**不做
        直接 detour——locate_gap 把未学按 0 计会让前置链全部祖先成 gap，每题开场必绕行，
        与「未学 ≠ 不会」（KST 语义）矛盾。改为微评估提议（placement）：1 道该 kp 的
        30 秒级检验题（复用 detour 物料管线），答对记中性后验正常开场；答错/跳过 →
        进 detour。有部分掌握度记录的用户维持现状。
        """
        plan = session.plan
        step = plan["steps"][0]
        kp_code = step.get("kp_code")
        if not kp_code:
            return None
        try:
            user_id = uuid.UUID(ctx.user_id)
            gap = await kp_graph_locate_gap(ctx.db, user_id, kp_code)
        except Exception as e:
            logger.warning("socratic.opening_gate_failed", error=str(e)[:150])
            return None
        if gap is None or gap.gap_kp is None:
            return None  # 全链达标 / 零邻接（kp_graph 已 ERROR 告警，不绕行）
        if not await self._user_has_mastery_records(ctx):
            return await self._start_placement(session, gap, ctx)
        # V5 修复（真实会话）：已有学情的学生不在开场被前置链打断。
        # 当前图谱边没有 conceptual/curricular 分型，课程顺序边会把「集合」当成
        # 导数的前置，开场直接插入无关探测。溯源只在学生卡住（stall≥2）或主动
        # 求助时触发——符合「前置知识运行时化」的触发条件。
        return None

    async def _start_placement(
        self, session: TutorSession, gap: Any, ctx: SkillContext
    ) -> list[dict] | None:
        """G8 冷启动微评估（placement）：复用 detour 物料管线生成检验题（kind=placement
        缓存），只下发题目不下发工作示例（评估不能先看答案）；答错/跳过时工作示例
        随 placement 状态留存，直接转正式补课卡（不再二次生成）。失败返回 None 走正常开场。"""
        plan = session.plan
        material = await self._detour_material(
            session, gap, ctx, use_cache=True, prior_question=None, kind="placement"
        )
        if not material:
            return None
        # 泄题红线同 detour 物料（工作示例此刻不下发，但留存复用，同样必须过检）
        leak = self._detour_material_leak(session, material)
        if leak is not None:
            logger.info(
                "socratic.placement_material_leak_blocked",
                session_id=str(session.id),
                leak=leak,
            )
            retried = await self._detour_material(
                session,
                gap,
                ctx,
                use_cache=False,
                prior_question=material["check_question"],
                kind="placement",
            )
            if not retried or self._detour_material_leak(session, retried) is not None:
                return None
            material = retried
        await self._detour_cache_store(ctx, gap, material, kind="placement")
        placement = {
            "status": "active",
            "kp_code": gap.gap_kp,
            "kp_name": gap.gap_name or gap.gap_kp,
            "check_question": material["check_question"],
            "check_answer": material["check_answer"],
            "check_answer_hash": hashlib.sha256(
                _norm_detour_answer(material["check_answer"]).encode()
            ).hexdigest()[:16],
            "worked_example": material["worked_example"],
        }
        plan["placement"] = placement
        # phase 保持 opening——微评估是诊断开场的一部分，不占 detour 名额（G9 预算不计）
        await ctx.db.flush()
        ask = prompts.PLACEMENT_ASK_TEXT.format(kp_name=placement["kp_name"])
        self._record_tutor_msg(session, ask)
        meta_payload = {
            "type": "token",
            "data": {"text": ask},
        }
        card = {
            "type": "card",
            "data": {
                "card_type": "socratic_detour",
                "kind": "placement",
                "session_id": str(session.id),
                "detour_id": f"placement-{uuid.uuid4().hex[:8]}",
                "kp_code": placement["kp_code"],
                "kp_name": placement["kp_name"],
                "worked_example": "",
                "check_question": placement["check_question"],
                "origin_step": 1,
                "reason": prompts.PLACEMENT_CHECK_LABEL,
            },
        }
        return [meta_payload, card]

    def _active_placement(self, plan: dict) -> dict | None:
        p = (plan or {}).get("placement")
        return p if isinstance(p, dict) and p.get("status") == "active" else None

    async def _placement_to_detour(
        self,
        session: TutorSession,
        placement: dict,
        *,
        origin: str,
        ctx: SkillContext,
        meta: dict[str, Any],
    ) -> list[dict]:
        """G8：placement 答错/跳过 → 进 detour。复用 placement 已留存的物料直接
        激活补课卡（零二次生成）；物料缺失时 fail-open 返回空列表（调用方走正常开场）。
        占用 G9 detour 名额（placement 本身不占）。"""
        material = {
            "worked_example": str(placement.get("worked_example") or ""),
            "check_question": str(placement.get("check_question") or ""),
            "check_answer": str(placement.get("check_answer") or ""),
        }
        if not (material["check_question"] and material["check_answer"]):
            return []
        gap = GapResult(
            kp_code=str(placement.get("kp_code") or ""),
            gap_kp=placement.get("kp_code"),
            gap_name=placement.get("kp_name"),
        )
        events, started = await self._open_detour(
            session, gap, material, origin=origin, ctx=ctx, meta=meta
        )
        if started:
            placement["status"] = "skipped"
        return events if started else []

    async def _on_placement_attempt(
        self,
        session: TutorSession,
        placement: dict,
        message: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        _record: bool = True,
        client_msg_id: str | None = None,
        interaction_form: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """G8：placement 作答的隔离判答（DESIGN §3.5 分流规格同款）——合成步判答，
        verdict 不写原步 recent_attempts/hypotheses/轮次预算/step_stats、不入错题本。
        答对 → weight=0.3 记中性后验 + 正常开场（S0）；答错 → 转 detour。"""
        plan = session.plan
        synthetic_step = {
            "assertion": str(placement.get("check_answer") or ""),
            "reason": f"{prompts.PLACEMENT_CHECK_LABEL}：{str(placement.get('check_question') or '')[:80]}",
            "kp_name": placement.get("kp_name"),
            "kp_code": placement.get("kp_code"),
            "scaffold_pos": 0,
        }
        verdict, judge = await self._judge(session, synthetic_step, message, ctx)
        meta["verdict"] = verdict
        meta["misconception"] = judge.get("misconception")
        meta["placement"] = True
        placement["rounds"] = int(placement.get("rounds") or 0) + 1
        logger.info(
            "socratic.placement_judged",
            session_id=str(session.id),
            kp_code=placement.get("kp_code"),
            verdict=verdict,
        )

        if verdict == "new_problem" and not self._looks_like_new_problem(message):
            verdict, judge = "partial", {"verdict": "partial", "misconception": None}

        if verdict == "new_problem":
            # 过闸真新题：placement 作废走新题入口（与 detour 同款，绕行不跨题）
            placement["status"] = "skipped"
            await ctx.db.flush()
            if not _record:
                yield {"type": "token", "data": {"text": prompts.NEW_PROBLEM_REGEN_TEXT}}
                return
            session.status = STATUS_ABANDONED
            session.completed_at = datetime.now(UTC)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "这是一道新题目，我们先把刚才的放下，来分析这道题。"},
            }
            async for event in self._new_problem(message, ctx, meta):
                yield event
            return

        if verdict == "correct":
            # 答对：中性后验 weight=0.3 写 gap_kp（与 detour 通过同路径）→ 正常开场
            placement["status"] = "passed"
            if _record:
                await self.record_step_outcome(
                    session,
                    synthetic_step,
                    "correct",
                    judge,
                    ctx,
                    kp_code_override=placement.get("kp_code"),
                    correct_override=True,
                    weight_override=0.3,
                    client_msg_id=client_msg_id,
                    interaction_form=interaction_form,
                )
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {
                    "text": prompts.PLACEMENT_PASS_TEXT.format(kp_name=placement.get("kp_name"))
                },
            }
            # 复位 opening（S0 未完成——首次真实作答被判定时才进 guiding，DESIGN §3.2）
            policy.set_phase(plan, policy.PHASE_OPENING)
            async for event in self._enter_planning(session, ctx, {}):
                yield event
            yield {"type": "card", "data": await self._progress_card(session, "correct", ctx)}
            return

        if verdict in {"wrong", "partial"}:
            # 答错 → 进 detour（复用留存的物料；detour 启动失败则回正常开场兜底）
            placement["status"] = "skipped"
            events = await self._placement_to_detour(
                session, placement, origin="placement_failed", ctx=ctx, meta=meta
            )
            await ctx.db.flush()
            if events:
                yield {
                    "type": "token",
                    "data": {
                        "text": prompts.PLACEMENT_FAIL_TEXT.format(kp_name=placement.get("kp_name"))
                    },
                }
                for ev in events:
                    yield ev
                yield {"type": "card", "data": await self._progress_card(session, verdict, ctx)}
                return
            # 物料缺失/泄题不可用 → 诚实降级为正常开场（受挫/求助门控后续兜底）
            policy.set_phase(plan, policy.PHASE_OPENING)
            yield {"type": "token", "data": {"text": prompts.DETOUR_UNAVAILABLE_TEXT}}
            async for event in self._enter_planning(session, ctx, {}):
                yield event
            return

        if verdict == "clarification":
            async for event in self._stream_student_text(
                ctx,
                session,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            "你是耐心的高中数学老师。学生正在做你布置的开前测小题（不是考试），现在有疑问。\n\n"
                            f"【小题】{placement.get('check_question')}\n"
                            f"【学生的疑问】{message[:200]}\n\n"
                            "【本轮任务】先直接回应疑问（不许给出小题答案），再用一句话请他给出答案；"
                            "一次只问一个问题。"
                        ),
                    }
                ],
                fallback="先说说你的答案，对不对都没关系，我据此决定从哪儿讲起。",
                scene="socratic_guide",
            ):
                yield event
            # RC2（Z5 同款口径）：placement 澄清子环文本保留，nudge 卡收尾
            meta["routing_reason"] = "rt_detour_clarify_nudge"
            async for ev in self._nudge_card_events(session, lead="继续作答这道小题"):
                yield ev
            return

        # off_topic：带 placement 语境拉回
        streak = int((session.plan or {}).get("off_topic_streak") or 0) + 1
        self._set_plan_key(session, "off_topic_streak", streak)
        yield {
            "type": "token",
            "data": {"text": "先看看这道小题——" + self._off_topic_variant(streak)},
        }
        # RC2（Z3 同款口径）：placement 跑题拉回后 nudge 卡收尾（对话回合不裸文本结束）
        async for ev in self._nudge_card_events(session, lead="先做完这道小题"):
            yield ev

    async def _on_placement_skip(
        self, session: TutorSession, placement: dict, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """G8：跳过微评估 → 进 detour（DESIGN §3.5 G8「答错/跳过 → 进 detour」——
        学生没有用小题证明掌握，按缺口处理；detour 启动失败回正常开场兜底）。"""
        placement["status"] = "skipped"
        meta["placement_skipped"] = True
        events = await self._placement_to_detour(
            session, placement, origin="placement_skip", ctx=ctx, meta=meta
        )
        await ctx.db.flush()
        if events:
            yield {"type": "token", "data": {"text": prompts.PLACEMENT_SKIPPED_TEXT}}
            for ev in events:
                yield ev
            return
        policy.set_phase(session.plan, policy.PHASE_OPENING)
        yield {"type": "token", "data": {"text": prompts.DETOUR_UNAVAILABLE_TEXT}}
        async for event in self._enter_planning(session, ctx, {}):
            yield event

    async def _on_placement_resume(
        self, session: TutorSession, placement: dict, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """G8：「回原题」= 不测了也不补，直接开始做题（学生主权；受挫/求助门控仍兜底）。
        与 detour_skip（进 detour）语义区分。"""
        placement["status"] = "skipped"
        meta["placement_resumed"] = True
        policy.set_phase(session.plan, policy.PHASE_OPENING)
        await ctx.db.flush()
        yield {"type": "token", "data": {"text": prompts.PLACEMENT_RESUMED_TEXT}}
        async for event in self._enter_planning(session, ctx, {}):
            yield event

    async def _step_citations(
        self, session: TutorSession, step: dict, step_no: int, ctx: SkillContext
    ) -> list[dict]:
        """本步教材出处（全局知识库 RAG，1-2 条；失败 fail-open 返回空）。

        每一步智能体讲解/作答卡都必须能回溯教材：优先按本步 kp_code 过滤，
        无 kp 时用断言+理由检索。缓存进 plan.step_citations，完成卡的
        知识追溯直接复用，避免重复检索。
        """
        plan = session.plan or {}
        cache = plan.get("step_citations") if isinstance(plan.get("step_citations"), dict) else {}
        key = str(step_no)
        if key in cache:
            return list(cache.get(key) or [])
        if ctx.rag is None:
            return []
        query = f"{step.get('assertion') or ''} {step.get('reason') or ''}".strip()
        if not query:
            return []
        kp_code = str(step.get("kp_code") or "").strip() or None
        try:
            res = await asyncio.wait_for(
                ctx.rag.retrieve(
                    query,
                    db=ctx.db,
                    content_type="textbook",
                    scope="student",
                    # 检索主体 ACL（Task 3）：排除同 scope 其他学生的私有上传
                    viewer_id=ctx.user_id,
                ),
                timeout=2.5,
            )
            citations: list[dict] = []
            seen: set[str] = set()
            for c in list(getattr(res, "chunks", []) or [])[:2]:
                meta = getattr(c, "meta", None) or {}
                cid = str(getattr(c, "chunk_id", "") or meta.get("chunk_id") or "")
                if cid and cid in seen:
                    continue
                seen.add(cid)
                citations.append(
                    {
                        "doc_title": getattr(c, "doc_title", "") or meta.get("book_name") or "教材",
                        "chunk_id": cid,
                        "quote": re.sub(r"\s+", " ", str(getattr(c, "content", "") or "")).strip()[
                            :220
                        ],
                        "kp_codes": (
                            [str(meta.get("kp_code") or kp_code or "").strip()]
                            if (meta.get("kp_code") or kp_code)
                            else []
                        ),
                    }
                )
            updated = dict(plan)
            updated.setdefault("step_citations", {})[key] = citations
            session.plan = updated
            self._touch_plan(session)
            return citations
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.step_citations_failed", step=step_no, error=str(e)[:120])
            return []

    async def _teaching_context(self, session: TutorSession, step: dict, ctx: SkillContext) -> str:
        """V2（DESIGN §5.2 完整版）：每轮教学上下文块（≤150 token，fail-open 查询失败留空）——
        画像薄弱 Top3 一行 + 本步 kp 掌握档 + 最近未掌握前置祖先 + 本步轮次/档位 +
        最近作答一句摘要。前置祖先与掌握度按 kp_graph 服务层口径（approved 边、
        _MASTERY_LOW=0.4）；零邻接/编码未对齐时留空（不臆断，告警由 locate_gap 记）。"""
        try:
            parts: list[str] = []
            plan = session.plan or {}
            kp_name = step.get("kp_name")
            kp_code = step.get("kp_code")
            weak = await self._weak_top3_names(ctx)
            if weak:
                parts.append("【学生】薄弱点：" + "、".join(weak[:3]))
            # V3（§7.2 / B7⑧）：tier 分层与误概念剧本注入教学上下文——讲解粒度
            # （类比降负/架桥/常规/撤架）由 TIER_RULES.explain_grain 给出
            tier = policy.current_tier(plan)
            rules = policy.TIER_RULES.get(tier) or {}
            grain = {
                "analogy_first": "类比降负：避开术语、锚定学生已会的前置来讲",
                "bridge_to_known": "架桥：新知识锚定旧知识，定位到具体式子",
                "standard": "常规讲解",
                "withdraw_scaffold": "撤架：引用一手定义，邀请学生批判你的说法",
            }.get(str(rules.get("explain_grain") or ""), "")
            parts.append(f"【支持强度】T{tier}（{rules.get('label', '')}）{grain}")
            play = policy.play_next(plan, session.current_step, commit=False)
            if play:
                play_note = prompts.MISCONCEPTION_PLAYS.get(
                    play.get("misconception") or "", {}
                ).get("note")
                if play_note:
                    parts.append(f"【纠错剧本·{play['phase']}】{play_note}")
            if kp_name:
                state = "未学"
                prereq_part = ""
                if kp_code:
                    try:
                        from app.services.kp_graph import load_mastery_by_code, locate_gap

                        mastery_map = await load_mastery_by_code(ctx.db, uuid.UUID(ctx.user_id))
                        m = mastery_map.get(kp_code)
                        state = (
                            "未学"
                            if m is None
                            else ("已掌握" if m >= 0.7 else ("巩固中" if m >= 0.4 else "薄弱"))
                        )
                        # §5.2：【前置】最近未掌握祖先（掌握度 <0.4 的最近祖先，
                        # 与 detour locate_gap 同口径；全链达标/零邻接 → 留空不臆断）
                        gap = await locate_gap(ctx.db, uuid.UUID(ctx.user_id), kp_code)
                        if gap.gap_kp is not None:
                            pname = gap.gap_name or gap.gap_kp
                            pm = gap.gap_mastery
                            prereq_part = f"（前置「{pname}」未掌握{f'，约 {pm:.0%}' if pm is not None else ''}）"
                    except Exception:
                        state = state or "未学"
                parts.append(f"【本步知识点】{kp_name}（{state}）{prereq_part}")
            used = policy.rounds_used(plan, session.current_step)
            pos = int(step.get("scaffold_pos") or 0)
            parts.append(
                f"【本步】第 {used + 1} 轮 · 当前提示档 {policy.SCAFFOLD_LABELS_ZH.get(pos, pos)}"
            )
            recent = [
                a
                for a in (plan.get("recent_attempts") or [])
                if a.get("step") == session.current_step
            ]
            if recent:
                parts.append(f"【最近作答】{str(recent[-1].get('text') or '')[:60]}")
            text = " ".join(parts)
            return text[:340]
        except Exception as e:
            logger.warning("socratic.teaching_context_failed", error=str(e)[:120])
            return ""

    # V3（CHAIN-DESIGN §5.0 权重表）：交互形式维度证据权重——掌握度更新第一次
    # 区分「会」与「猜对」（乘在既有档位 weight 上；free_text/None=1.0 现状不变）
    # V4（DESIGN §4.3）：扩 5 新形式列（binary 0.55 判断/numline 0.8 标注/
    # figure_probe 0.8/figure_slider 0.6 试探/expr_input 1.0 构造）
    FORM_EVIDENCE_WEIGHT: dict[str, float] = {
        "annotate": 1.0,
        "triage": 0.9,
        "restate_check": 0.8,
        "sequence": 0.9,
        "route_commit": 0.5,
        "assemble": 1.0,
        "cloze": 0.7,
        "errorhunt": 1.0,
        "selfex": 0.5,
        "choice": 0.5,
        "free_text": 1.0,
        "binary": 0.55,
        "numline": 0.8,
        "figure_probe": 0.8,
        "figure_slider": 0.6,
        "expr_input": 1.0,
    }

    @staticmethod
    def _step_outcome_idempotency_key(
        session: TutorSession,
        *,
        verdict: str,
        judge: dict,
        interaction_form: str | None,
        client_msg_id: str | None,
    ) -> str:
        """socratic_step 幂等键（P1-4）：有 cmid 用 cmid；缺失时用判定内容摘要。

        T05 之前 cmid 缺失会 `uuid.uuid4()` 铸新键——重放（resend/resume、
        detour/twin/placement 未透传）每次都生成新键，幂等形同虚设。确定性回退
        键保证同一判定内容的重放（同 session/step/verdict/form/证据）命中同键。
        """
        anchor = str(client_msg_id or "").strip()
        if not anchor:
            seed = "|".join(
                (
                    str(verdict or ""),
                    str(interaction_form or ""),
                    str((judge or {}).get("evidence_quote") or ""),
                    str((judge or {}).get("error_move") or ""),
                    str((judge or {}).get("misconception") or ""),
                )
            )
            anchor = "auto:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]
        return f"socratic_step:{session.id}:{session.current_step}:{anchor}"

    async def record_step_outcome(
        self,
        session: TutorSession,
        step: dict,
        verdict: str,
        judge: dict,
        ctx: SkillContext,
        *,
        client_msg_id: str | None = None,
        kp_code_override: str | None = None,
        weight_override: float | None = None,
        correct_override: bool | None = None,
        interaction_form: str | None = None,
    ) -> None:
        """V2（DESIGN §5.1）：每步判答完成后写掌握度（软正确信号 → weight）与
        LearningEvent(socratic_step)。挂点在 _on_attempt 判答后、统一 commit 点前；
        写入失败 log 不阻塞（fail-open）。verdict ∉ {correct, partial, wrong} 或
        was_revealed 不写；kp 未解析/kp 未入库仍写事件（mastery_skipped=true），
        只跳过掌握度写回（T05 P0-2/P2-3）。

        P1-4 幂等/事务纪律：幂等键优先用 client_msg_id，缺失时用判定内容确定性
        摘要（重放不铸新键）；写入前先查同键事件；掌握度写回与事件插入同在一个
        savepoint 内，唯一键冲突只回滚 savepoint，外层请求事务不进入 failed 态。

        weight 表：独立答对（档≤1）1.0 / 档2 辅助 0.7 / 档3 示范后 0.5 /
        partial 0.5 / wrong 以 correct=False weight=1.0（错误也是证据）/ 补课检验 0.3。
        V3（§5.0）：form 维度权重乘在档位 weight 上（selfex/choice 0.5——点选证据
        弱于生成式；assemble/errorhunt 1.0——完整证据）。

        V4 权重口径声明（DESIGN §7.2）：**两语境由 correct_override/weight_override
        显式参数区分**——检验/迁移语境（detour 合成步）统一 0.3（与既有 detour 通过
        weight_override=0.3 对称：合成步低 stakes，答对答错同权重，靠 correct 布尔
        而非 weight 区分方向；检验失败也写 correct_override=False）；主环 wrong=1.0
        口径（「错误也是证据」）不变——它是原题步的口径。

        V4 payload 扩列（§5.1③/R5 数据飞轮）：spent_ms/edit_count/fragile/
        p_before/p_after/routing_reason 随 LearningEvent 落库（BKT 每回合生效的
        验收面 A10/A11）。
        """
        if verdict not in {"correct", "partial", "wrong"}:
            return
        if step.get("was_revealed"):
            return  # 揭示后答对含复制成分，不计掌握度（DESIGN §3.1.7）
        kp_code = kp_code_override or step.get("kp_code")
        # T05 P0：kp 未解析时不能把整条 socratic_step 吞掉——否则任何未种子库
        # 都没有逐步学习事件（CONTRACT §5 FAIL）。改为：事件照写（kp_code=null，
        # 保留 kp_name/verdict），只跳过掌握度写回，避免写孤儿掌握记录。
        has_kp = bool(kp_code)
        idem = self._step_outcome_idempotency_key(
            session,
            verdict=verdict,
            judge=judge,
            interaction_form=interaction_form,
            client_msg_id=client_msg_id,
        )
        try:
            from sqlalchemy.exc import IntegrityError

            from app.gateway.student_router import _update_mastery
            from app.models.learning_event import LearningEvent

            # P1-4 幂等预检：同键事件已存在（同 cmid 重放 / detour·twin·placement
            # 的确定性回退键）→ 不二次写掌握度与事件。no_autoflush 防止预检查询
            # 提前冲刷本事务里的其它待写行（那会在 savepoint 之外污染事务）。
            with ctx.db.no_autoflush:
                existing = (
                    await ctx.db.execute(
                        select(LearningEvent.id)
                        .where(LearningEvent.idempotency_key == idem)
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if existing is not None:
                logger.info(
                    "socratic.step_outcome_replayed",
                    session_id=str(session.id),
                    step=session.current_step,
                    idempotency_key=idem,
                )
                return

            scaffold_pos = int(step.get("scaffold_pos") or 0)
            if correct_override is not None:
                correct = correct_override
                weight = weight_override if weight_override is not None else 1.0
            elif verdict == "correct":
                correct = True
                weight = {0: 1.0, 1: 1.0, 2: 0.7}.get(scaffold_pos, 0.5)
            elif verdict == "partial":
                correct = True
                weight = 0.5
            else:  # wrong
                correct = False
                weight = 1.0
            form_w = self.FORM_EVIDENCE_WEIGHT.get(str(interaction_form or ""), 1.0)
            weight = max(0.1, round(weight * form_w, 4))
            mastery_skipped = not has_kp
            updated = False
            try:
                # P1-4：掌握度写回 + 事件插入放进同一个 savepoint——唯一键冲突
                # （并发重放/预检与写入之间的 race）只回滚本 savepoint，外层请求
                # 事务仍可继续提交本轮其它状态，不会丢掉整轮。事件插入失败时
                # savepoint 一并回滚掌握度写回（mastery 只在事件落库后保留）。
                async with ctx.db.begin_nested():
                    if has_kp:
                        updated = bool(
                            await _update_mastery(
                                ctx.db,
                                uuid.UUID(ctx.user_id),
                                kp_code,
                                correct=correct,
                                hint_count=0,
                                weight=weight,
                            )
                        )
                        # P2-3：kp_code 非空但库里无此 KP（_update_mastery=False）
                        # 同样如实上报 mastery_skipped，并跳过前置传播/画像失效。
                        mastery_skipped = not updated
                    node = routing.step_node(session.plan or {}, session.current_step)
                    ctx.db.add(
                        LearningEvent(
                            user_id=uuid.UUID(ctx.user_id),
                            event_type="socratic_step",
                            source_type="chat",
                            source_id=str(session.id),
                            payload={
                                "session_id": str(session.id),
                                "step_no": session.current_step,
                                "kp_code": kp_code or None,
                                "kp_name": step.get("kp_name"),
                                "mastery_skipped": mastery_skipped,
                                "verdict": verdict,
                                "misconception": judge.get("misconception"),
                                "error_move": judge.get("error_move"),
                                "scaffold_pos": scaffold_pos,
                                "attempts": session.attempts_on_step,
                                "was_revealed": bool(step.get("was_revealed")),
                                "weight": weight,
                                # V3 §5.0：证据形式进事件；文本作答没有 interaction_form，
                                # 用 free_text 明确记录，避免 form=null 的遥测缺口。
                                "form": interaction_form or "free_text",
                                # ---- V4 §5.1③ / R5：数据飞轮字段 ----
                                "spent_ms": int((session.plan or {}).get("last_spent_ms") or 0),
                                "edit_count": int((session.plan or {}).get("last_edit_count") or 0),
                                "fragile": bool(node.get("fragile")),
                                "p_before": (
                                    float((session.plan or {}).get("_last_p_before") or 0) or None
                                ),
                                "p_after": (
                                    float(node.get("p_known"))
                                    if node.get("p_known") is not None
                                    else None
                                ),
                                "routing_reason": (session.plan or {}).get("_last_routing_reason"),
                            },
                            idempotency_key=idem,
                        )
                    )
                    await ctx.db.flush()
            except IntegrityError:
                # 唯一键冲突 = 同键事件已落库（并发重放）。savepoint 已回滚
                # （含本次掌握度写回），外层事务保持可用；本轮其余状态照常提交。
                logger.info(
                    "socratic.step_outcome_duplicate",
                    session_id=str(session.id),
                    step=session.current_step,
                    idempotency_key=idem,
                )
                return
            # G11（DESIGN §5.1）：correct 一跳前置掌握度传播——仅限真实引导答对
            # （detour/placement 通过走 correct_override，gap_kp 已按 weight=0.3 直写，
            # 不再二次传播）；wrong 不惩罚前置。P2-3：掌握度未真正写回（kp 未入库）
            # 时不传播。
            if has_kp and updated and correct and correct_override is None:
                await self._propagate_prereq_credit(ctx, kp_code, session=session)
            # G4a（DESIGN §5.2）：学情已变 → 失效画像 60s 缓存（fail-open），否则
            # 同窗口内连续两题的 teaching 块/开场画像读旧掌握度。
            # kp 未解析/未入库时没有掌握度变化，不失效画像。
            if has_kp and updated:
                await self._invalidate_profile_cache(ctx)
        except Exception as e:  # 写入失败不阻塞引导主链路（同既有埋点纪律）
            logger.warning("socratic.record_step_outcome_failed", error=str(e)[:150])

    async def _propagate_prereq_credit(
        self, ctx: SkillContext, kp_code: str, *, session: TutorSession | None = None
    ) -> None:
        """G11（DESIGN §5.1）：correct 时对当前 kp 的直接前置（approved 一跳邻域）中
        掌握度 <0.4 的节点 +policy.PREREQ_CREDIT credit（GKT 规则化近似，一跳不递归；
        wrong 不惩罚前置）。只加给**既有** MasteryRecord——无记录=未学，「未学 ≠ 不会」
        不臆造记录（同 G8 语义）。悬空边（编码未对齐）跳过；写失败 log 不阻塞。"""
        try:
            from app.models.coursework import MasteryRecord
            from app.models.growth import KpPrerequisite
            from app.models.knowledge_point import KnowledgePoint

            rs = await ctx.db.execute(
                select(KpPrerequisite.prereq_code).where(
                    KpPrerequisite.kp_code == kp_code,
                    KpPrerequisite.status == "approved",
                )
            )
            prereq_codes = [r[0] for r in rs.all()]
            if not prereq_codes:
                return
            kp_rs = await ctx.db.execute(
                select(KnowledgePoint.code, KnowledgePoint.id).where(
                    KnowledgePoint.code.in_(prereq_codes)
                )
            )
            id_by_code = dict(kp_rs.all())
            bumped: list[str] = []
            for code in prereq_codes:
                kp_id = id_by_code.get(code)
                if kp_id is None:
                    continue  # 悬空边（A15 未对齐）跳过，绝不写孤儿
                mr = await ctx.db.get(MasteryRecord, (uuid.UUID(ctx.user_id), kp_id))
                if mr is None or mr.mastery is None:
                    continue  # 未学不臆造记录
                if float(mr.mastery) >= policy.MASTERY_LOW:
                    continue  # 已达标的前置不加
                mr.mastery = min(1.0, float(mr.mastery) + policy.PREREQ_CREDIT)
                bumped.append(code)
            if bumped:
                logger.info(
                    "socratic.prereq_credit",
                    session_id=str(session.id) if session else None,
                    kp_code=kp_code,
                    bumped=bumped,
                    credit=policy.PREREQ_CREDIT,
                )
        except Exception as e:  # fail-open：传播失败不影响主答写路径
            logger.warning("socratic.prereq_credit_failed", error=str(e)[:150])

    async def _invalidate_profile_cache(self, ctx: SkillContext) -> None:
        """G4a（DESIGN §5.2）：学情写入后失效画像聚合缓存（60s TTL）——
        learning_profile.invalidate 原本在引导链零调用，连续两题会读旧掌握度。fail-open。"""
        try:
            from app.services.learning_profile import get_learning_profile_service

            await get_learning_profile_service().invalidate(ctx.user_id)
        except Exception as e:
            logger.info("socratic.profile_invalidate_failed", error=str(e)[:120])

    # ---------- detour：前置绕行补课（DESIGN §3.5） ----------

    async def _try_start_detour(
        self,
        session: TutorSession,
        step: dict,
        *,
        origin: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        attempt_no: int = 1,
        exclude_kps: set[str] | frozenset[str] = frozenset(),
        hypothesis_kp: str | None = None,
    ) -> tuple[list[dict], bool]:
        """启动前置绕行：locate_gap 定位缺口 → 生成补课物料 → detour 卡。
        attempt_no：第几次绕行尝试（1 起，用于沿链退层重试的终止判定，
        与链长无关——chain_depth 是 BFS 链总长，不能冒充回退层数）；
        exclude_kps：已试过的缺口集合（locate_gap 排除，防退层重试返回同一 gap
        → 学生重做同一道检验题）；
        hypothesis_kp：G3（DESIGN §4.4）判答行为信号（judge.hypothesis_kp）——归一后
        命中该 kp 的 approved 前置链时优先作为绕行目标（行为信号 > 静默掌握度）。
        返回 (事件列表, 是否成功启动)。失败/零邻接/全链达标/物料泄题 → ([], False)——
        调用方降级为强制加档兜底，绝不静默空转冒充已绕行。"""
        plan = session.plan
        kp_code = step.get("kp_code")
        if not kp_code:
            # RC1/RC2（原空 kp_code 无日志静默 return）：先做名称归一兜底（无 KG 依赖
            # ——kp_name → 学情侧编码，_resolve_kp_code 单一口径），解析失败才放弃；
            # 放弃时记 warning（调用方降级路径带卡兜底，不再静默空转）
            _kp_name = str(step.get("kp_name") or "").strip()
            logger.warning(
                "socratic.detour_missing_kp_code",
                session_id=str(session.id),
                step=session.current_step,
                kp_name=_kp_name[:40],
            )
            resolved = await self._resolve_kp(ctx, _kp_name) if _kp_name else None
            if not resolved:
                return [], False
            kp_code = resolved
            step["kp_code"] = resolved
        # G9（DESIGN §3.5 / A20）硬边界：单会话 detour 启动总额 ≤2——超出不再启动
        if not policy.detour_budget_left(plan):
            logger.info(
                "socratic.detour_budget_exhausted",
                session_id=str(session.id),
                started=len([d for d in plan.get("detours") or [] if isinstance(d, dict)]),
            )
            return [], False
        # G3：行为信号归一（名称 → 学情侧编码；指向本题 kp 自身则无前置语义，忽略）
        prefer = None
        if hypothesis_kp:
            prefer = await self._resolve_kp(ctx, hypothesis_kp)
            if prefer == kp_code:
                prefer = None
        try:
            gap = await kp_graph_locate_gap(
                ctx.db,
                uuid.UUID(ctx.user_id),
                kp_code,
                exclude=set(exclude_kps),
                prefer_kp=prefer,
            )
        except Exception as e:
            logger.warning("socratic.locate_gap_failed", error=str(e)[:150])
            return [], False
        if gap.gap_kp is None:
            if not gap.zero_adjacency and gap.chain:
                # 全链 ≥0.4（或可用祖先已试尽）→ 不绕行，直接强制档 2/3（DESIGN §3.5 ①）
                policy.set_scaffold(
                    plan, session.current_step, max(int(step.get("scaffold_pos") or 0), 2)
                )
            return [], False
        # G9：缺口命中 blocked 集合（同 kp failed/skipped ≥2）→ 不再绕行同一缺口
        if gap.gap_kp in set(plan.get("detour_blocked") or []):
            logger.info(
                "socratic.detour_gap_blocked",
                session_id=str(session.id),
                gap_kp=gap.gap_kp,
            )
            return [], False
        material = await self._detour_material(
            session, gap, ctx, use_cache=(attempt_no <= 1), prior_question=None
        )
        if not material:
            return [], False  # fail-open：物料生成失败/泄题 → 跳过绕行回原步加档
        # 泄题红线（CONTRACT §4.4.6：find_leak 程序保证，非 prompt 自觉）：
        # 工作示例/检验题/probe 探测题对原题 plan 检查，命中 → 换角度重生成一次 → 仍命中 → 跳过绕行
        leak = self._detour_material_leak(session, material)
        if leak is not None:
            logger.info(
                "socratic.detour_material_leak_blocked",
                session_id=str(session.id),
                leak=leak,
            )
            retried = await self._detour_material(
                session,
                gap,
                ctx,
                use_cache=False,
                prior_question=material["check_question"],
            )
            if not retried or self._detour_material_leak(session, retried) is not None:
                return [], False
            material = retried
        # ---- V4（§7.1）：probe 段——先探测后讲解（根因证实才 teach）----
        # probe 题由 LLM 单题生成（gap KP 无断言可程序化提取）；生成失败/泄题 →
        # fail-open 跳过 probe 直接 teach（probe 是证实根因的手段不是闸门）
        probe: dict | None = None
        try:
            probe_spec = await ix_materials.build_probe_spec(
                self._material_chat(ctx),
                gap_kp_name=str(gap.gap_name or gap.gap_kp),
                misconception=meta.get("misconception"),
                mastery_desc=(f"{gap.gap_mastery:.0%}" if gap.gap_mastery is not None else "未学"),
                plan=plan,
                current_step=session.current_step,
            )
            if probe_spec is not None:
                probe_leak = self._detour_material_leak(
                    session, {"probe_question": probe_spec.get("question")}
                )
                if probe_leak is None:
                    probe = {
                        "form": interactions.FORM_BINARY,
                        "spec": probe_spec,
                        "question": str(probe_spec.get("question") or "")[:160],
                    }
                else:
                    logger.info(
                        "socratic.detour_probe_leak_blocked",
                        session_id=str(session.id),
                        leak=probe_leak,
                    )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.detour_probe_build_failed", error=str(e)[:120])
        return await self._open_detour(
            session,
            gap,
            material,
            origin=origin,
            ctx=ctx,
            meta=meta,
            attempt_no=attempt_no,
            exclude_kps=exclude_kps,
            probe=probe,
        )

    async def _open_detour(
        self,
        session: TutorSession,
        gap: GapResult | Any,
        material: dict,
        *,
        origin: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        attempt_no: int = 1,
        exclude_kps: set[str] | frozenset[str] = frozenset(),
        probe: dict | None = None,
    ) -> tuple[list[dict], bool]:
        """物料就绪后的 detour 激活（缓存写 + detour 记录 + 卡片事件）。
        _try_start_detour 与 G8 placement→detour 共用；物料由调用方保证已过泄题检查。
        V4（§7.1 五段状态机）：detour dict 扩 stage（probing→checking→transferring，
        teach 卡随 issuing 隐含完成）/check_rounds/probe/citations/degraded。"""
        plan = session.plan
        # 检验形式必须结构化（§7.2）：构建失败 → fail-open 放弃 detour（检验绝不放水）
        check_form, check_spec = self._detour_check_interaction(material, plan)
        if not check_form or check_spec is None:
            logger.info(
                "socratic.detour_check_spec_unavailable",
                session_id=str(session.id),
                gap_kp=gap.gap_kp,
            )
            return [], False
        # 泄题检查通过后才写缓存（泄题物料绝不入库复用）；SAVEPOINT 隔离唯一键冲突
        await self._detour_cache_store(ctx, gap, material)
        detour_id = uuid.uuid4().hex[:12]
        detour = {
            "detour_id": detour_id,
            "kp_code": gap.gap_kp,
            "kp_name": gap.gap_name or gap.gap_kp,
            "origin_step": session.current_step,
            "status": "active",
            "rounds": 0,
            "origin": origin,
            # 沿链退层重试语义（DESIGN §3.5③）：attempt_no 是本会话内第几次绕行尝试，
            # tried_kps 是已试过的缺口链（下轮 locate_gap 排除）
            "attempt_no": attempt_no,
            "tried_kps": sorted(set(exclude_kps) | {gap.gap_kp}),
            "check_question": material["check_question"],
            "check_answer": material["check_answer"],
            "check_answer_hash": hashlib.sha256(
                _norm_detour_answer(material["check_answer"]).encode()
            ).hexdigest()[:16],
            "worked_example": material["worked_example"],
            "behavior_signal": bool(getattr(gap, "behavior_signal", False)),
            # ---- V4 五段状态机（§7.1）----
            "stage": "probing" if probe else "checking",
            "check_rounds": 0,
            "form_used_cycle": [],
            "probe": probe,
            "citations": list(material.get("citations") or []),
            "degraded": material.get("degraded"),
            "material_source": str(material.get("source") or "llm"),
        }
        plan.setdefault("detours", []).append(detour)
        policy.set_phase(plan, policy.PHASE_DETOUR)
        await ctx.db.flush()
        meta["detour_started"] = detour_id
        logger.info(
            "socratic.detour_started",
            session_id=str(session.id),
            detour_id=detour_id,
            gap_kp=gap.gap_kp,
            origin=origin,
            attempt_no=attempt_no,
            probe=bool(probe),
            behavior_signal=bool(getattr(gap, "behavior_signal", False)),
        )
        if probe:
            # probe 段卡：先 30 秒结构化探测（binary 查表判定），无讲解内容
            # （teach 在 probe 证实根因之后——T12）
            probe_decision = FormDecision(
                form=interactions.FORM_BINARY,
                move="probe",
                reason="T6→probe[binary]",
            )
            probe_card = self._issue_interaction(
                session,
                decision=probe_decision,
                spec=dict(probe.get("spec") or {}),
                prompt_lead=str(probe.get("question") or "")[:120],
                step_no=0,
                allow_skip=True,
                skip_label="跳过探测，直接讲",
            )
        else:
            probe_card = None
        events = [
            {
                "type": "token",
                "data": {
                    "text": f"你卡在这一步，多半是「{detour['kp_name']}」还没打牢。先花几分钟补上它，马上回来。"
                },
            },
        ]
        if probe_card is not None:
            events.append({"type": "card", "data": probe_card})
        events.append(
            {
                "type": "card",
                "data": {
                    "card_type": "socratic_detour",
                    "session_id": str(session.id),
                    "detour_id": detour_id,
                    "kp_code": gap.gap_kp,
                    "kp_name": detour["kp_name"],
                    "worked_example": material["worked_example"] if not probe else "",
                    "check_question": material["check_question"],
                    "origin_step": session.current_step,
                    "reason": f"前置缺口（掌握度 {gap.gap_mastery if gap.gap_mastery is not None else '未学'}）",
                    "check_form": check_form,
                    "check_spec": ix_judge.strip_private(check_spec),
                    # ---- V4 扩展（§6.2⑥ / §7.1）----
                    "stage": detour["stage"],
                    "probe": (
                        {
                            "question": probe.get("question"),
                            "form": probe.get("form"),
                            "interaction_id": (
                                probe_card.get("interaction_id") if probe_card else None
                            ),
                        }
                        if probe
                        else None
                    ),
                    "citations": detour["citations"],
                    "degraded": detour["degraded"],
                },
            },
        )
        return events, True

    def _detour_check_interaction(self, material: dict, plan: dict) -> tuple[str, dict | None]:
        """V4（§7.2 REPLACE main.py:4431-4432）：检验题形式一律走结构化选择——
        **删除 tier>TIER_EMERGING → free_text 直返**（R1 违例；「(x-4)(x+4) 打字」
        即此路径）。形式按检验内容定（认知动作表）：因式分解/求值 → cloze（程序化
        挖空样板 KEEP）；符号/单调判断 → binary；求解式 → assemble → expr_input。
        全部失败返回 ("", None)——调用方 fail-open 放弃 detour（检验绝不放水）。"""
        import hashlib as _hl

        try:
            answer = str(material.get("check_answer") or "")
            q = str(material.get("check_question") or "")
            if not answer or not q:
                return "", None
            blob = f"{q} {answer}"
            # ① 符号/单调判断内容 → binary（R-二元必二元）
            if ix_materials.SIGN_JUDGMENT_RE.search(blob) or re.search(
                r"正|负|是否成立|对不对|大于|小于", q
            ):
                binary = ix_materials.build_binary_spec(
                    {"assertion": answer, "reason": q}, plan=plan
                )
                if binary is not None:
                    return interactions.FORM_BINARY, binary
            # ② 默认：程序化 cloze（答案整体作一个空位，面板=答案 + 形态干扰）
            distractors: list[str] = []
            for cand in (
                answer.replace("-", ""),
                "-" + answer.lstrip("-"),
            ):
                if cand and cand != answer:
                    distractors.append(cand)
            palette = [answer] + distractors[:2]
            # 稳定伪随机排列（防正确项恒在首位）
            order = sorted(
                range(len(palette)), key=lambda i: _hl.md5((answer + str(i)).encode()).hexdigest()
            )
            spec = {
                "body": f"{q}\n你的答案：$□_1$",
                "blanks": [{"id": "b1", "answer_kind": "expr"}],
                "palette_by_blank": {"b1": [palette[i] for i in order]},
                "_answers": {"b1": answer},
            }
            return interactions.FORM_CLOZE, spec
        except Exception:  # noqa: BLE001
            return "", None

    def _cloze_spec_from_qa(self, question: str, answer: str, plan: dict) -> dict | None:
        """QA → cloze spec（迁移题/检验题共用包装；答案整体作空位 + 形态干扰面板）。"""
        import hashlib as _hl

        try:
            answer = str(answer or "").strip()
            question = str(question or "").strip()
            if not answer or not question:
                return None
            palette = [answer]
            for cand in (answer.replace("-", ""), "-" + answer.lstrip("-")):
                if cand and cand != answer and len(palette) < 3:
                    palette.append(cand)
            order = sorted(
                range(len(palette)), key=lambda i: _hl.md5((answer + str(i)).encode()).hexdigest()
            )
            return {
                "body": f"{question}\n你的答案：$□_1$",
                "blanks": [{"id": "b1", "answer_kind": "expr"}],
                "palette_by_blank": {"b1": [palette[i] for i in order]},
                "_answers": {"b1": answer},
            }
        except Exception:  # noqa: BLE001
            return None

    async def _detour_cache_store(
        self, ctx: SkillContext, gap: Any, material: dict, *, kind: str = "detour_unit"
    ) -> None:
        """可选缓存写入（DESIGN §7.2）：SAVEPOINT 隔离唯一键冲突（同 kp 重试后再生成
        或并发），写失败不影响链路；仅存通过泄题检查的物料。kind 区分补课单元与
        G8 placement 开前测物料（(kp_code, kind) 唯一）。
        V4（§6.2⑤）：payload 扩 citations/degraded 键；source 扩枚举
        kb（有真实出处）/ llm_fallback（降级）/ llm（存量）——无 schema 迁移。"""
        try:
            from app.models.growth import KpResource

            source = str(material.get("source") or "llm")
            if source not in ("kb", "llm_fallback", "llm"):
                source = "llm"
            async with ctx.db.begin_nested():
                ctx.db.add(
                    KpResource(
                        kp_code=gap.gap_kp,
                        kind=kind,
                        payload={
                            "content_md": material["worked_example"],
                            "check_question": material["check_question"],
                            "check_answer": material["check_answer"],
                            "citations": list(material.get("citations") or []),
                            "degraded": material.get("degraded"),
                        },
                        source=source,
                        status="active",
                    )
                )
        except Exception as e:
            logger.info("socratic.detour_cache_write_failed", error=str(e)[:120])

    @staticmethod
    def _detour_material_leak(session: TutorSession, material: dict) -> str | None:
        """补课物料的程序化泄题检查（CONTRACT §4.4.6：find_leak 程序保证）——
        工作示例、检验题题干与 **probe 探测题题干（V4 §7.1 扩列）** 都必须对原题
        plan 过 find_leak（原题当前步未完成，物料与本应无关，命中即模型复述了原题
        信息）。check_answer 不下发学生，不做学生可见检查。"""
        for field in ("worked_example", "check_question", "probe_question"):
            leak = find_leak(str(material.get(field) or ""), session.plan, session.current_step)
            if leak is not None:
                return f"{field}:{leak}"
        return None

    @staticmethod
    def _detour_chain_block(gap: Any) -> str:
        """G10（DESIGN §3.5）：由 chain_detail 组装前置链衔接块——
        「从你已会的 X 讲到不会的 Y」；无可用链信息（零邻接/空链）返回空串。"""
        detail = list(getattr(gap, "chain_detail", None) or [])
        if not detail:
            return ""
        from app.services.kp_graph import MASTERY_LOW as _KP_MASTERY_LOW

        known: list[str] = []
        weak: list[str] = []
        for node in detail:
            if not isinstance(node, dict):
                continue
            name = str(node.get("kp_name") or node.get("kp_code") or "").strip()
            if not name:
                continue
            m = node.get("mastery")
            val = float(m) if m is not None else 0.0
            (known if val >= _KP_MASTERY_LOW else weak).append(name)
        if not weak:
            return ""
        if known:
            return prompts.DETOUR_CHAIN_BLOCK.format(
                known_names="」「".join(known[:3]), weak_names="」「".join(weak[:3])
            )
        # 无已掌握前置：显式要求从最基础讲起（不假装衔接）
        return (
            "\n【前置链衔接（工作示例必须显式做到）】\n"
            f"该知识点的前置学生都还没打牢，请从最基础的一步讲起，讲到「{weak[0]}」，"
            "让学生看到每一步从哪里来。\n"
        )

    def _refresh_detour_blocked(self, plan: dict) -> None:
        """G9：detour 终态（failed/skipped）落定后刷新 plan.detour_blocked 集合。"""
        plan["detour_blocked"] = sorted(policy.detour_blocked_kps(plan))

    async def _detour_material(
        self,
        session: TutorSession,
        gap: Any,
        ctx: SkillContext,
        *,
        use_cache: bool = True,
        prior_question: str | None = None,
        kind: str = "detour_unit",
    ) -> dict | None:
        """补课物料（V4 §6 教材溯源）：优先 kp_resource 缓存命中（仅首次尝试，退层
        重试必须换题），未命中 → **kb/RAG 真实内容检索（kp_content 服务）→ grounded
        生成（LLM 仅围绕检索内容组织，citations_used 契约）**；检索 0 命中/门槛不达/
        服务异常 → 显式降级 LLM 直出（degraded=True，绝不静默编造出处）；
        prior_question 非空时注入重试禁令（禁止复用上一轮检验题）；
        kind 区分 detour_unit / placement（G8）缓存槽位；
        任何失败返回 None（fail-open）。下发前的泄题拦截在 _try_start_detour。"""
        if use_cache:
            try:
                from app.models.growth import KpResource

                rs = await ctx.db.execute(
                    select(KpResource).where(
                        KpResource.kp_code == gap.gap_kp,
                        KpResource.kind == kind,
                        KpResource.status == "active",
                    )
                )
                cached = rs.scalar_one_or_none()
                if cached is not None:
                    cached.use_count = int(cached.use_count or 0) + 1
                    await ctx.db.flush()
                    payload = cached.payload or {}
                    if payload.get("check_question") and payload.get("check_answer"):
                        return {
                            "worked_example": str(payload.get("content_md") or ""),
                            "check_question": str(payload["check_question"]),
                            "check_answer": str(payload["check_answer"]),
                            "citations": list(payload.get("citations") or []),
                            "degraded": payload.get("degraded"),
                            "source": str(cached.source or "llm"),
                        }
            except Exception as e:
                logger.info("socratic.detour_cache_miss", error=str(e)[:120])
        # 评审修复：origin_context 不再注入当前步断言（未完成步的隐藏结论）——
        # 只给无结论的步号语境，泄题红线从 prompt 自觉升级为程序保证
        retry_note = prompts.DETOUR_RETRY_NOTE if prior_question else ""
        # G10（DESIGN §3.5）：前置链上下文——微课显式「从你已会的 X 讲到不会的 Y」
        chain_block = self._detour_chain_block(gap)
        origin_context = f"学生卡在原题第 {session.current_step} 步（该步内容对他隐藏），正在补前置"
        # ---- V4（§6.2）：kb 真实内容检索（同一 RAG 管线，kp_codes 过滤 + student 端隔离）----
        grounded_chunks_block = ""
        citations: list[dict] = []
        degraded: dict | None = {
            "why": "kb_no_hit",
            "zh": "未找到教材原文，本讲解由 AI 生成，仅供参考",
        }
        try:
            from app.services.kp_content import get_kp_teaching_content

            content = await get_kp_teaching_content(
                ctx.db,
                kp_codes=[gap.gap_kp] if gap.gap_kp else None,
                query=f"{gap.gap_name or gap.gap_kp} 定义 性质 例题",
            )
            if not content.get("degraded"):
                grounded_chunks_block = content.get("chunks_block") or ""
                citations = list(content.get("citations") or [])
                degraded = None
            else:
                degraded = {
                    "why": content.get("why") or "kb_no_hit",
                    "zh": "未找到教材原文，本讲解由 AI 生成，仅供参考",
                }
        except Exception as e:  # fail-open（§6.3）：kb 异常 → 直接 LLM 生成 + 降级标签
            logger.info("kp_content_failed", error=str(e)[:120])
            degraded = {
                "why": "kb_service_error",
                "zh": "未找到教材原文，本讲解由 AI 生成，仅供参考",
            }
        try:
            if grounded_chunks_block:
                # grounded 生成：LLM 仅基于教材片段组织讲解（citations_used 契约）
                raw = await asyncio.wait_for(
                    self._chat(
                        ctx,
                        [
                            {
                                "role": "system",
                                "content": prompts.DETOUR_MATERIAL_GROUNDED_SYSTEM.format(
                                    chunks_block=grounded_chunks_block
                                ),
                            },
                            {
                                "role": "user",
                                "content": prompts.DETOUR_MATERIAL_GROUNDED_USER.format(
                                    kp_name=gap.gap_name or gap.gap_kp,
                                    mastery_desc=(
                                        f"{gap.gap_mastery:.0%}"
                                        if gap.gap_mastery is not None
                                        else "未学"
                                    ),
                                    origin_context=origin_context,
                                    chain_block=chain_block,
                                )
                                + retry_note,
                            },
                        ],
                        temperature=0.3,
                        max_tokens=800,
                        thinking=False,
                        scene="socratic_detour",
                    ),
                    timeout=_DETOUR_MATERIAL_TIMEOUT_S,
                )
                material = self._parse_detour_material(raw, citations_used=True)
                if material is not None:
                    used_idx = set(material.pop("citations_used", []) or [])
                    if used_idx:
                        citations = [
                            c for i, c in enumerate(citations, start=1) if i in used_idx
                        ] or citations
                    material["citations"] = citations
                    material["degraded"] = None
                    material["source"] = "kb"
                    return material
                # grounded 解析失败 → 落入普通 LLM 兜底（fail-open 不阻塞）
            raw = await asyncio.wait_for(
                self._chat(
                    ctx,
                    [
                        {"role": "system", "content": prompts.DETOUR_MATERIAL_SYSTEM},
                        {
                            "role": "user",
                            "content": prompts.DETOUR_MATERIAL_USER.format(
                                kp_name=gap.gap_name or gap.gap_kp,
                                mastery_desc=(
                                    f"{gap.gap_mastery:.0%}"
                                    if gap.gap_mastery is not None
                                    else "未学"
                                ),
                                origin_context=origin_context,
                                chain_block=chain_block,
                            )
                            + retry_note,
                        },
                    ],
                    temperature=0.3,
                    max_tokens=800,
                    thinking=False,
                    scene="socratic_detour",
                ),
                timeout=_DETOUR_MATERIAL_TIMEOUT_S,
            )
            material = self._parse_detour_material(raw)
            if material is None:
                return None
            material["citations"] = []
            material["degraded"] = degraded
            material["source"] = "llm_fallback" if degraded else "llm"
            return material
        except Exception as e:
            logger.warning("socratic.detour_material_failed", error=str(e)[:150])
            return None

    def _parse_detour_material(
        self, raw: str | None, *, citations_used: bool = False
    ) -> dict | None:
        """detour 物料 JSON 解析（grounded 契约多一个 citations_used 字段）。"""
        if not raw:
            return None
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        data = json.loads(m.group(0)) if m else None
        if not isinstance(data, dict):
            return None
        worked = str(data.get("worked_example") or "").strip()
        check_q = str(data.get("check_question") or "").strip()
        check_a = str(data.get("check_answer") or "").strip()
        if not (worked and check_q and check_a):
            return None
        out = {
            "worked_example": worked[:1200],
            "check_question": check_q[:300],
            "check_answer": check_a[:200],
        }
        if citations_used:
            used = data.get("citations_used")
            if isinstance(used, list):
                out["citations_used"] = [int(u) for u in used if isinstance(u, (int, float))]
        return out

    async def _on_detour_attempt(
        self,
        session: TutorSession,
        detour: dict,
        message: str,
        ctx: SkillContext,
        meta: dict[str, Any],
        *,
        _record: bool = True,
        pre_judged: tuple[str, dict] | None = None,
        interaction_form: str | None = None,
        interaction_payload: dict | None = None,
        spent_ms: int = 0,
        client_msg_id: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """V2（DESIGN §3.5 分流规格）：补课题作答的隔离判答——
        judge 对象 = 检验/探测/迁移合成步（不落 plan.steps）；verdict 不写原步
        recent_attempts/hypotheses/round_budget/step_stats；不调 _record_attempt_error
        （检验题答错不入错题本）；不参与收敛判定。原题进度冻结（current_step 不动）。
        V4（§7 五段状态机 / R8）：stage 分流——probing（探测）→ checking（检验，
        teach 卡随发即过）→ transferring（平行迁移）→ bridge；pre_judged（interact
        结构化判定）优先，文本作答回落 _judge（旧会话/打字回退兼容）。
        学情回流（§7.2）：检验/迁移 **失败也写**（correct_override=False,
        weight_override=0.3）；迁移失败直接 bridge（迁移是巩固不是第二道门，如实声明）。"""
        plan = session.plan
        stage = str(detour.get("stage") or "checking")
        meta["detour_active"] = True
        detour["rounds"] = int(detour.get("rounds") or 0) + 1

        def _synthetic_step() -> dict:
            return {
                "assertion": str(detour.get("check_answer") or ""),
                "reason": f"补课检验题：{str(detour.get('check_question') or '')[:80]}",
                "kp_name": detour.get("kp_name"),
                "kp_code": detour.get("kp_code"),
                "scaffold_pos": 0,
            }

        # ---- 判答：interact 结构化判定（pre_judged）优先；文本作答回落 _judge ----
        if pre_judged is not None:
            verdict, judge = pre_judged
        else:
            verdict, judge = await self._judge(session, _synthetic_step(), message, ctx)
        if verdict == "new_problem" and not self._looks_like_new_problem(message):
            verdict, judge = "partial", {"verdict": "partial", "misconception": None}
        meta["verdict"] = verdict
        meta["misconception"] = judge.get("misconception")
        if stage == "checking":
            meta["routing_reason"] = "rt_check"  # checking 段消费 T13/T15/T16
        logger.info(
            "socratic.detour_judged",
            session_id=str(session.id),
            detour_id=detour.get("detour_id"),
            stage=stage,
            verdict=verdict,
        )

        # ================= stage=probing：探测段（T11/T12） =================
        if stage == "probing":
            if verdict == "correct":
                # T11：probe 通过（根因证伪）→ 回原步继续引导（档位 +1 收窄）
                detour["probe_verdict"] = "pass"
                detour["status"] = "passed"
                detour["stage"] = "bridging"
                self._refresh_detour_blocked(plan)
                policy.set_phase(plan, policy.PHASE_GUIDING)
                cur = policy.step_state(plan, session.current_step)
                if cur:
                    raised = policy.set_scaffold(
                        plan,
                        session.current_step,
                        min(int(cur.get("scaffold_pos") or 0) + 1, policy.HINT_ACTION_MAX),
                    )
                    self._sync_hint_level(session, raised)
                await self._refresh_tier(session, ctx)
                await ctx.db.flush()
                yield {
                    "type": "token",
                    "data": {
                        "text": "看来这个前置你其实已经会了——那我们直接回原题，把卡住的那步再试一次。"
                    },
                }
                yield {
                    "type": "card",
                    "data": {
                        "card_type": "socratic_detour_result",
                        "session_id": str(session.id),
                        "detour_id": detour.get("detour_id"),
                        "status": "passed",
                        "bridge_text": "probe 通过（根因证伪），回原步继续引导",
                        "stage": "probe_pass",
                    },
                }
                return
            # T12：probe 失败（根因证实）→ teach：教材溯源讲解卡 + 强制检验
            detour["probe_verdict"] = "fail"
            detour["stage"] = "checking"
            meta["routing_reason"] = "rt_teach"
            async for ev in self._issue_teach_card(session, detour, ctx):
                yield ev
            await ctx.db.flush()
            return

        # ================= stage=transferring：平行迁移段（T17） =================
        if stage == "transferring":
            if verdict == "correct":
                if _record:
                    await self.record_step_outcome(
                        session,
                        _synthetic_step(),
                        "correct",
                        judge,
                        ctx,
                        kp_code_override=detour.get("kp_code"),
                        correct_override=True,
                        weight_override=0.3,
                        client_msg_id=client_msg_id,
                        interaction_form=interaction_form,
                    )
                meta["routing_reason"] = "rt_bridge"
            else:
                # 迁移失败 → 记 partial 证据回 BKT（weight=0.3），直接 bridge——
                # 迁移是巩固不是第二道门（防双门卡死，DESIGN §12.3 取舍如实声明）
                if _record:
                    await self.record_step_outcome(
                        session,
                        _synthetic_step(),
                        "partial",
                        judge,
                        ctx,
                        kp_code_override=detour.get("kp_code"),
                        correct_override=False,
                        weight_override=0.3,
                        client_msg_id=client_msg_id,
                        interaction_form=interaction_form,
                    )
                meta["routing_reason"] = "rt_bridge"
            async for ev in self._bridge_detour_pass(session, detour, plan, ctx, meta):
                yield ev
            return

        # ================= stage=checking：检验段（T13/T15/T16） =================
        if verdict == "new_problem":
            # V2（DESIGN §3.5 分流规格）：过闸的真新题 → detour 置 skipped + 走新题入口
            # （绕行不跨题）；regenerate 语义下不真放弃，只诚实提示
            detour["status"] = "skipped"
            self._refresh_detour_blocked(plan)  # G9：终态落定刷新 blocked 集合
            policy.set_phase(plan, policy.PHASE_GUIDING)
            await ctx.db.flush()
            if not _record:
                yield {"type": "token", "data": {"text": prompts.NEW_PROBLEM_REGEN_TEXT}}
                return
            session.status = STATUS_ABANDONED
            session.completed_at = datetime.now(UTC)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "这是一道新题目，我们先把刚才的放下，来分析这道题。"},
            }
            async for event in self._new_problem(message, ctx, meta):
                yield event
            return

        if verdict == "correct":
            # 检验通过（T13→T14）：学情回流（weight=0.3 写 gap_kp）→ 平行迁移题；
            # 迁移物料构建失败 → fail-open 直接 bridge（迁移是巩固不是闸门）
            detour["form_used_cycle"] = list(detour.get("form_used_cycle") or []) + [
                str(interaction_form or "free_text")
            ]
            if _record:
                # 评审1（DESIGN §7 regenerate 快照语义）：学情写必须 _record 守卫
                await self.record_step_outcome(
                    session,
                    _synthetic_step(),
                    "correct",
                    judge,
                    ctx,
                    kp_code_override=detour.get("kp_code"),
                    correct_override=True,
                    weight_override=0.3,
                    client_msg_id=client_msg_id,
                    interaction_form=interaction_form,
                )
            transfer_spec = None
            try:
                transfer_spec = await ix_materials.build_transfer_check_spec(
                    self._material_chat(ctx),
                    question=session.question_text or "",
                    check_question=str(detour.get("check_question") or ""),
                    check_answer=str(detour.get("check_answer") or ""),
                    plan=plan,
                    current_step=session.current_step,
                )
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.detour_transfer_build_failed", error=str(e)[:120])
            if transfer_spec is not None:
                cloze_spec = self._cloze_spec_from_qa(
                    str(transfer_spec.get("question") or ""),
                    str(transfer_spec.get("answer") or ""),
                    plan,
                )
                if cloze_spec is not None:
                    decision = FormDecision(
                        form=interactions.FORM_CLOZE,
                        move="transfer",
                        reason="T14→transfer[cloze]",
                    )
                    card = self._issue_interaction(
                        session,
                        decision=decision,
                        spec=cloze_spec,
                        prompt_lead="同款方法，换了一组数——来做这道迁移题",
                        step_no=0,
                        allow_skip=False,
                    )
                    detour["stage"] = "transferring"
                    detour["transfer_interaction_id"] = card.get("interaction_id")
                    await ctx.db.flush()
                    yield {
                        "type": "token",
                        "data": {
                            "text": "小题过了！趁热打铁——同款方法换一组数，做对这道就回原题。"
                        },
                    }
                    yield {"type": "card", "data": card}
                    return
                logger.info("socratic.detour_transfer_spec_unwrap_failed")
            # RC4/A7（迁移物料构建失败 → 显式 transfer_skipped 事件 +「迁移跳过」卡，
            # 再 bridge——不再静默 fail-open 直桥：bridge 事件前必有 transfer 段的
            # 显式声明与可点选卡；DESIGN §7.3 已声明此路径。检验已通过，迁移是巩固
            # 不是第二道门，detour 终态仍为 passed）
            meta["routing_reason"] = "rt_transfer_skipped"
            detour["transfer_skipped"] = True
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "迁移小题这会儿没生成出来——不卡你，直接回原题，把刚补的用上。"},
            }
            yield {
                "type": "card",
                "data": {
                    "card_type": "socratic_confirm",
                    "session_id": str(session.id),
                    "step_no": session.current_step,
                    "kind": "transfer_skip",
                    "buttons": deepcopy(policy.TRANSFER_SKIP_BUTTONS),
                },
            }
            async for ev in self._bridge_detour_pass(session, detour, plan, ctx, meta):
                yield ev
            return

        if verdict in {"wrong", "partial"}:
            # ---- 检验失败：V4 学情回流（§7.2：失败也写，与通过 0.3 权重对称）----
            if _record:
                await self.record_step_outcome(
                    session,
                    _synthetic_step(),
                    "wrong",
                    judge,
                    ctx,
                    kp_code_override=detour.get("kp_code"),
                    correct_override=False,
                    weight_override=0.3,
                    client_msg_id=client_msg_id,
                    interaction_form=interaction_form,
                )
            detour["check_rounds"] = int(detour.get("check_rounds") or 0) + 1
            check_rounds = int(detour["check_rounds"])
            attempt_no = int(detour.get("attempt_no") or 1)
            if attempt_no >= policy.DETOUR_MAX_DEPTH or check_rounds >= 3:
                # T16 链底（attempt_no≥2，KEEP main.py:4741 语义）或检验三轮硬顶
                # （有限阶梯终点：换形式/阶梯升级都不能无限循环——如实声明）
                detour["status"] = "failed"
                self._refresh_detour_blocked(plan)  # G9：结构性失败进 blocked 集合
                policy.set_phase(plan, policy.PHASE_GUIDING)
                step = policy.step_state(plan, session.current_step)
                forced = policy.set_scaffold(
                    plan, session.current_step, max(int(step.get("scaffold_pos") or 0), 3)
                )
                self._sync_hint_level(session, forced)
                await self._refresh_tier(session, ctx)
                bridge = prompts.DETOUR_FAILED_BRIDGE_TEXT.format(step_no=session.current_step)
                await ctx.db.flush()
                yield {"type": "token", "data": {"text": bridge}}
                yield {
                    "type": "card",
                    "data": {
                        "card_type": "socratic_detour_result",
                        "session_id": str(session.id),
                        "detour_id": detour.get("detour_id"),
                        "status": "failed",
                        "bridge_text": bridge,
                    },
                }
                # G8：placement 起源的 detour 链底失败——S0 开场还没发，桥接后补
                if detour.get("origin") in ("placement_failed", "placement_skip"):
                    policy.set_phase(plan, policy.PHASE_OPENING)
                    async for event in self._enter_planning(session, ctx, {}):
                        yield event
                return
            if check_rounds == 1:
                # T15：换形式再讲（FEEDBACK_CYCLE 轮换 + 关键段重讲，不换 kp 不放水）
                meta["routing_reason"] = "rt_check_retry"
                async for ev in self._issue_teach_card(session, detour, ctx, rotate_form=True):
                    yield ev
                await ctx.db.flush()
                return
            # T16：check_rounds≥2 → 阶梯升级（L2 概念卡再讲）+ 再检验
            meta["routing_reason"] = "rt_check_fail"
            gap_step = {
                "kp_code": detour.get("kp_code"),
                "kp_name": detour.get("kp_name"),
                "reason": str(detour.get("check_question") or "")[:80],
            }
            async for ev in self._issue_concept_card(session, gap_step, ctx):
                yield ev
            async for ev in self._issue_teach_card(session, detour, ctx, rotate_form=True):
                yield ev
            await ctx.db.flush()
            return

        if verdict == "clarification":
            async for event in self._stream_student_text(
                ctx,
                session,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            "你是耐心的高中数学老师。学生正在做你布置的补课检验小题，现在有疑问。\n\n"
                            f"【检验小题】{detour.get('check_question')}\n"
                            f"【学生的疑问】{message[:200]}\n\n"
                            "【本轮任务】先直接回应疑问（可以引用刚给的工作示例），再用一句话"
                            "请他给出检验题的答案；不泄露答案；一次只问一个问题。"
                        ),
                    }
                ],
                fallback="先看看上面的示例，再试试这道小题，把你的答案告诉我。",
                scene="socratic_guide",
            ):
                yield event
            # V4（§3.4b Z5 / T3e）：澄清文本保留，收尾追加 nudge 卡聚焦检验交互
            meta["routing_reason"] = "rt_detour_clarify_nudge"
            async for ev in self._nudge_card_events(session, lead="继续作答这道检验小题"):
                yield ev
            return

        # off_topic：现有拉回逻辑，文案带 detour 语境；off_topic_streak 照常计数
        streak = int((session.plan or {}).get("off_topic_streak") or 0) + 1
        self._set_plan_key(session, "off_topic_streak", streak)
        yield {
            "type": "token",
            "data": {"text": prompts.DETOUR_OFF_TOPIC_PREFIX + self._off_topic_variant(streak)},
        }
        # V4：off_topic 对话回合也以 nudge 卡收尾（A1 口径）
        async for ev in self._nudge_card_events(session, lead="先做完这道小题"):
            yield ev

    async def _issue_teach_card(
        self,
        session: TutorSession,
        detour: dict,
        ctx: SkillContext,
        *,
        rotate_form: bool = False,
    ) -> AsyncGenerator[dict, None]:
        """V4（T12/T15/T16）：teach 卡（讲解+检验同卡，沿 SocraticDetourCard 协议）——
        worked_example（含 citations 出处）+ check_interaction（注册过 interaction_id
        的结构化检验交互，前端经分发壳渲染全形式）；rotate_form=True 时检验形式
        按 FEEDBACK_CYCLE 轮换（T15 换形式再讲）。"""
        plan = session.plan
        check_form, check_spec = self._detour_check_interaction(detour, plan)
        if rotate_form:
            # FEEDBACK_CYCLE 轮换：cloze→binary→numline→assemble（构建失败沿链回退 cloze）
            cycle = list(detour.get("form_used_cycle") or [])
            prev_form = str(cycle[-1]) if cycle else "cloze"
            cycled = routing._feedback_next(prev_form)
            for attempt_form in (cycled, "binary", "cloze"):
                if attempt_form == "cloze":
                    check_form, check_spec = interactions.FORM_CLOZE, self._cloze_spec_from_qa(
                        str(detour.get("check_question") or ""),
                        str(detour.get("check_answer") or ""),
                        plan,
                    )
                    if check_spec is not None:
                        break
                    continue
                built = self._alt_check_spec(detour, attempt_form, plan)
                if built is not None:
                    check_form, check_spec = attempt_form, built
                    break
        if not check_form or check_spec is None:
            # 检验 spec 不可构建：不放水、不静默——诚实降级为强制档 3 兜底路径
            logger.info("socratic.teach_card_check_unavailable", detour_id=detour.get("detour_id"))
            yield {
                "type": "token",
                "data": {"text": "讲解已发出——看完后我们直接回原题继续。"},
            }
            return
        # 注册结构化检验交互（interact 防伪判定依据）
        check_card = self._issue_interaction(
            session,
            decision=FormDecision(
                form=check_form, move="check", reason=f"detour_check[{check_form}]"
            ),
            spec=check_spec,
            prompt_lead="作答这道检验题",
            step_no=0,
            allow_skip=True,
            skip_label="跳过补课，看这步怎么做",
        )
        yield {
            "type": "token",
            "data": {"text": "先把这一小块讲给你——看完马上做下面的检验小题。"},
        }
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_detour",
                "session_id": str(session.id),
                "detour_id": detour.get("detour_id"),
                "kp_code": detour.get("kp_code"),
                "kp_name": detour.get("kp_name"),
                "worked_example": detour.get("worked_example") or "",
                "check_question": detour.get("check_question"),
                "origin_step": detour.get("origin_step"),
                "reason": detour.get("reason") or "前置缺口补课",
                # V4：check_interaction 携带注册 id（前端经 SocraticInteractionCard
                # 分发壳渲染全形式；SocraticDetourCard check 协议第三轮已通）
                "check_form": check_form,
                "check_spec": ix_judge.strip_private(check_spec),
                "check_interaction": {
                    "interaction_id": check_card.get("interaction_id"),
                    "form": check_form,
                    "spec": ix_judge.strip_private(check_spec),
                },
                "citations": list(detour.get("citations") or []),
                "degraded": detour.get("degraded"),
                "stage": "checking",
            },
        }

    def _alt_check_spec(self, detour: dict, form: str, plan: dict) -> dict | None:
        """检验形式轮换的 alternate spec 构建（binary/numline/assemble）。"""
        try:
            if form == interactions.FORM_BINARY:
                return ix_materials.build_binary_spec(
                    {
                        "assertion": str(detour.get("check_answer") or ""),
                        "reason": str(detour.get("check_question") or ""),
                    },
                    plan=plan,
                )
            if form == interactions.FORM_NUMLINE:
                return ix_materials.build_numline_spec(
                    {
                        "assertion": str(detour.get("check_answer") or ""),
                        "reason": str(detour.get("check_question") or ""),
                    },
                    plan=plan,
                )
            if form == interactions.FORM_ASSEMBLE:
                return ix_materials.build_assemble_spec(
                    {"assertion": str(detour.get("check_answer") or "")},
                    None,
                    plan=plan,
                    palette_size=6,
                )
        except Exception:  # noqa: BLE001
            return None
        return None

    async def _bridge_detour_pass(
        self,
        session: TutorSession,
        detour: dict,
        plan: dict,
        ctx: SkillContext,
        meta: dict[str, Any],
    ) -> AsyncGenerator[dict, None]:
        """V4（T17）：迁移终态 → bridge 回原步断步继续（非整题重做，scaffold 保持——
        「原题进度冻结」纪律 KEEP）；detour passed + tier 刷新。"""
        detour["status"] = "passed"
        detour["stage"] = "bridging"
        detour["transfer_done"] = True
        self._refresh_detour_blocked(plan)
        policy.set_phase(plan, policy.PHASE_GUIDING)
        await self._refresh_tier(session, ctx)
        bridge = prompts.DETOUR_BRIDGE_TEXT.format(
            kp_name=detour.get("kp_name"), step_no=session.current_step
        )
        await ctx.db.flush()
        yield {"type": "token", "data": {"text": bridge}}
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_detour_result",
                "session_id": str(session.id),
                "detour_id": detour.get("detour_id"),
                "status": "passed",
                "bridge_text": bridge,
                "stage": "bridged",
            },
        }
        yield {"type": "card", "data": await self._progress_card(session, "correct", ctx)}
        # G8：placement 起源的 detour 通过后，S0 开场引导还没发——桥接后补正常开场
        if detour.get("origin") in ("placement_failed", "placement_skip"):
            policy.set_phase(plan, policy.PHASE_OPENING)
            async for event in self._enter_planning(session, ctx, {}):
                yield event

    async def _on_detour_skip(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """V2（CONTRACT §4.1 detour_skip）：跳过补课 → status=skipped →
        回原步强制工作示例档（不强迫绕行）"""
        plan = session.plan
        detour = policy.active_detour(plan)
        if detour is not None:
            detour["status"] = "skipped"
            self._refresh_detour_blocked(plan)  # G9：终态落定刷新 blocked 集合
        policy.set_phase(plan, policy.PHASE_GUIDING)
        step = policy.step_state(plan, session.current_step)
        if step:
            forced = policy.set_scaffold(
                plan, session.current_step, max(int(step.get("scaffold_pos") or 0), 3)
            )
            self._sync_hint_level(session, forced)
        await ctx.db.flush()
        meta["detour_skipped"] = True
        text = prompts.DETOUR_SKIPPED_BRIDGE_TEXT.format(step_no=session.current_step)
        yield {"type": "token", "data": {"text": text}}
        if detour is not None:
            yield {
                "type": "card",
                "data": {
                    "card_type": "socratic_detour_result",
                    "session_id": str(session.id),
                    "detour_id": detour.get("detour_id"),
                    "status": "skipped",
                    "bridge_text": text,
                },
            }

    async def _on_detour_resume(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """V2（CONTRACT §4.1 resume）：「回原题」→ detour 结束回原步（保持当前档，
        不强制示范——学生只是想回题）"""
        plan = session.plan
        detour = policy.active_detour(plan)
        if detour is not None:
            detour["status"] = "skipped"
            self._refresh_detour_blocked(plan)  # G9：终态落定刷新 blocked 集合
        policy.set_phase(plan, policy.PHASE_GUIDING)
        await ctx.db.flush()
        meta["detour_resumed"] = True
        text = f"好，回到原题第 {session.current_step} 步——说说你现在的想法？"
        yield {"type": "token", "data": {"text": text}}
        # RC2（对话回合必带卡收尾）：resume 后无在补 detour（如迁移跳过卡确认后）
        # → 结构化追问卡收尾，不再裸文本结束
        if detour is None:
            steps = plan.get("steps") or []
            step = steps[session.current_step - 1] if session.current_step <= len(steps) else {}
            for ev in await self._probe_interaction_events(session, step, ctx, move="elicit"):
                yield ev

    # ---------- 出口 / 错因卡 / 沉淀 / 结构化信封 ----------

    def _exit_offer_text(self, plan: dict, step_no: int) -> str:
        """预算耗尽出口选择的确定性文案：非最后一步 → 档 4 揭示邀请；
        最后一步 → 指引既有 answer→confirm 整题揭示（绝不自动揭示）"""
        last = policy.is_last_step(plan, step_no)
        return policy.EXIT_OFFER_LAST_STEP_TEXT if last else policy.EXIT_OFFER_STEP_TEXT

    def _exit_offer_card(self, session: TutorSession) -> dict:
        """V4（DESIGN F8/T10）：出口确认按钮卡（socratic_exit_offer）——
        按钮动作经 tutor_action 白名单透传（answer_confirm 既有 / demo_retry V4）；
        文本「好」正则路径（EXIT_CONFIRM_RE）兼容保留（旧会话/打字习惯）。"""
        return {
            "card_type": "socratic_exit_offer",
            "session_id": str(session.id),
            "step_no": session.current_step,
            "buttons": deepcopy(policy.EXIT_OFFER_BUTTONS),
            "confirm_text_hint": "回复「好」也可以",
        }

    async def _nudge_card_events(
        self, session: TutorSession, *, lead: str = ""
    ) -> AsyncGenerator[dict, None]:
        """V4（Z2/Z3/Z5）：对话回合收尾 nudge 按钮卡（socratic_nudge）——
        无对错判定不计轮次；nudge_resume 聚焦未答交互卡 / nudge_hint 提示通道。"""
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_nudge",
                "session_id": str(session.id),
                "lead": lead or "回到这一步继续作答",
                "buttons": deepcopy(policy.NUDGE_RESUME_BUTTONS),
            },
        }

    async def _misconception_recheck_events(
        self, session: TutorSession, step: dict, ctx: SkillContext, *, prompt_lead: str
    ) -> AsyncGenerator[dict, None]:
        """V4（Z1/T3b）：误解辨析结构化卡——经 _probe_interaction_events 下发
        （choose_form 重选形式：R15 errorhunt / R16 cloze / R21 认知动作映射），
        文本 probe_question 转卡的 prompt_lead；物料失败由调用方回落文本。"""
        plan = session.plan
        plan["last_verdict"] = "wrong"
        plan["last_feedback_hint"] = prompt_lead[:60]
        for ev in await self._probe_interaction_events(session, step, ctx, move="probe_cause"):
            if ev.get("type") == "card" and isinstance(ev.get("data"), dict):
                ev["data"]["prompt_lead"] = prompt_lead
            yield ev

    async def _demo_confirm_events(
        self, session: TutorSession, step: dict
    ) -> AsyncGenerator[dict, None]:
        """V4（Z4/T-DEMO）：示范确认按钮卡（socratic_confirm）——首耗尽替代
        无卡文本预告；学生确认（demo_confirm）后进示范交互链（_on_demo_confirm）；
        「我再试试」（demo_retry）→ demo_deferrals+1，允许再试 1 轮（有限拒绝）。
        demo_offer_issued 置位：确认卡已发过而学生继续打字答错 → 视同拒绝走
        T-DEMO2 强制出口（防确认卡无限循环——与 demo_retry 拒绝同一出口）。"""
        step["demo_offer_issued"] = True
        yield {"type": "token", "data": {"text": policy.DEMO_CONFIRM_LEAD}}
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_confirm",
                "session_id": str(session.id),
                "step_no": session.current_step,
                "kind": "demo",
                "buttons": deepcopy(policy.DEMO_CONFIRM_BUTTONS),
            },
        }

    async def _start_twin(
        self,
        session: TutorSession,
        step: dict,
        ctx: SkillContext,
        meta: dict[str, Any],
    ) -> AsyncGenerator[dict, None]:
        """RC4/A8（T9 rt_twin）：L4 同构不同数孪生题——对本步最近 detour 的检验题
        做确定性程序化换数（代入求值型，sympy 沙箱重算答案，零 LLM），过泄题检查后
        以 cloze 卡下发（plan.twin 记录，interaction kind=twin）；学生交互完成后
        回归原步（_on_twin_attempt）。物料不可得（无 detour 源/不可重算形态/泄题）
        → 诚实降级为文本 + nudge 卡收尾，绝不静默冒充换数。"""
        plan = session.plan
        src = None
        for d in reversed(plan.get("detours") or []):
            if (
                isinstance(d, dict)
                and d.get("origin_step") == session.current_step
                and d.get("check_question")
            ):
                src = d
                break

        async def _twin_unavailable() -> AsyncGenerator[dict, None]:
            meta["routing_reason"] = "rt_twin_unavailable"
            yield {
                "type": "token",
                "data": {"text": "换数重练这回没排出来——咱们直接回到这一步，再试一次。"},
            }
            async for ev in self._nudge_card_events(session, lead="回到这一步继续作答"):
                yield ev

        if src is None:
            async for ev in _twin_unavailable():
                yield ev
            return
        try:
            twin_spec = await ix_materials.build_twin_check_spec(
                check_question=str(src.get("check_question") or ""),
                check_answer=str(src.get("check_answer") or ""),
                plan=plan,
                current_step=session.current_step,
                seed=f"{session.id}:{session.current_step}",
            )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.twin_build_failed", error=str(e)[:120])
            twin_spec = None
        if twin_spec is None:
            async for ev in _twin_unavailable():
                yield ev
            return
        # 泄题红线（双保险：build_twin_check_spec 已过 _leak_check，此处按 detour
        # 物料同款程序检查复核，命中即弃用）
        leak = self._detour_material_leak(session, {"check_question": twin_spec["question"]})
        if leak is not None:
            logger.info("socratic.twin_leak_blocked", leak=leak)
            async for ev in _twin_unavailable():
                yield ev
            return
        cloze_spec = self._cloze_spec_from_qa(twin_spec["question"], twin_spec["answer"], plan)
        if cloze_spec is None:
            async for ev in _twin_unavailable():
                yield ev
            return
        decision = FormDecision(
            form=interactions.FORM_CLOZE, move="elicit", reason="T9→twin[rt_twin]"
        )
        card = self._issue_interaction(
            session,
            decision=decision,
            spec=cloze_spec,
            prompt_lead="同款方法换一组数——做对这道孪生题就回原步",
            step_no=session.current_step,
            allow_skip=True,
            skip_label="不练了，回这一步",
            entry_kind="twin",
        )
        plan["twin"] = {
            "interaction_id": card.get("interaction_id"),
            "question": twin_spec["question"],
            "answer": twin_spec["answer"],
            "sample_point": twin_spec.get("sample_point"),
            "source_question": str(src.get("check_question") or ""),
            "source_answer": str(src.get("check_answer") or ""),
            "kp_code": src.get("kp_code"),
            "kp_name": src.get("kp_name"),
            "origin_step": session.current_step,
            "rounds": 0,
            "status": "active",
        }
        await ctx.db.flush()
        yield {"type": "token", "data": {"text": "同一招，换一组数——这道过了就回原题。"}}
        yield {"type": "card", "data": card}

    async def _on_twin_attempt(
        self,
        session: TutorSession,
        entry: dict,
        verdict: str,
        *,
        judge: dict,
        ctx: SkillContext,
        meta: dict[str, Any],
        _record: bool = True,
        client_msg_id: str | None = None,
        interaction_form: str | None = None,
    ) -> AsyncGenerator[dict, None]:
        """RC4/A8：孪生题交互回流（隔离判答——verdict 不落原步 recent_attempts/
        轮次预算；学情按 detour 检验同口径 0.3 权重回流 gap kp，失败也写）。
        通过 → 回归原步重发交互卡；失败 → 再给一轮（≤2），仍失败 → 回原步继续
        引导（nudge 收尾，不强求——孪生是巩固不是第二道门）。"""
        plan = session.plan
        twin = plan.get("twin") if isinstance(plan.get("twin"), dict) else None
        meta["twin_active"] = True
        if twin is not None:
            twin["rounds"] = int(twin.get("rounds") or 0) + 1
        if _record and twin is not None and twin.get("kp_code"):
            await self.record_step_outcome(
                session,
                {
                    "assertion": str(twin.get("answer") or ""),
                    "reason": f"孪生题：{str(twin.get('question') or '')[:80]}",
                    "kp_name": twin.get("kp_name"),
                    "kp_code": twin.get("kp_code"),
                    "scaffold_pos": 0,
                },
                "correct" if verdict == "correct" else "wrong",
                judge,
                ctx,
                kp_code_override=twin.get("kp_code"),
                correct_override=verdict == "correct",
                weight_override=0.3,
                client_msg_id=client_msg_id,
                interaction_form=interaction_form,
            )
        if verdict == "correct":
            if twin is not None:
                twin["status"] = "passed"
            policy.set_phase(plan, policy.PHASE_GUIDING)
            await ctx.db.flush()
            yield {
                "type": "token",
                "data": {"text": "孪生题过了——回到原题这一步，用同样的路子再走一遍。"},
            }
            steps = plan.get("steps") or []
            step = steps[session.current_step - 1] if session.current_step <= len(steps) else {}
            if step:
                decision = interactions.choose_form(
                    phase=policy.get_phase(plan),
                    stage=policy.get_stage(plan),
                    move="elicit",
                    tier=policy.current_tier(plan),
                    traits=self._traits_of(session, step),
                    scaffold_pos=int(step.get("scaffold_pos") or 0),
                    last_perf=self._last_perf_of(plan, session.current_step),
                    history=plan.get("interaction_history"),
                )
                async for ev in self._issue_step_interaction(
                    session, step, session.current_step, decision, ctx
                ):
                    yield ev
            else:
                async for ev in self._nudge_card_events(session, lead="回到这一步继续作答"):
                    yield ev
            return
        # 失败：≤2 轮内换采样点重发孪生卡；超过 → 回原步 nudge 收尾
        if twin is not None and int(twin.get("rounds") or 0) < 2:
            try:
                retry_spec = await ix_materials.build_twin_check_spec(
                    check_question=str(twin.get("source_question") or ""),
                    check_answer=str(twin.get("source_answer") or ""),
                    plan=plan,
                    current_step=session.current_step,
                    seed=f"{session.id}:{session.current_step}:r{twin['rounds']}",
                )
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.twin_retry_build_failed", error=str(e)[:120])
                retry_spec = None
            cloze_spec = (
                self._cloze_spec_from_qa(retry_spec["question"], retry_spec["answer"], plan)
                if retry_spec
                else None
            )
            if cloze_spec is not None:
                decision = FormDecision(
                    form=interactions.FORM_CLOZE, move="elicit", reason="T9→twin retry[rt_twin]"
                )
                card = self._issue_interaction(
                    session,
                    decision=decision,
                    spec=cloze_spec,
                    prompt_lead="再试一组新数——方法不变",
                    step_no=session.current_step,
                    allow_skip=True,
                    skip_label="不练了，回这一步",
                    entry_kind="twin",
                )
                twin["interaction_id"] = card.get("interaction_id")
                twin["question"] = retry_spec["question"]
                twin["answer"] = retry_spec["answer"]
                twin["sample_point"] = retry_spec.get("sample_point")
                await ctx.db.flush()
                yield {"type": "token", "data": {"text": "没关系——再换一组数，方法是一样的。"}}
                yield {"type": "card", "data": card}
                return
        if twin is not None:
            twin["status"] = "exhausted"
        policy.set_phase(plan, policy.PHASE_GUIDING)
        await ctx.db.flush()
        yield {
            "type": "token",
            "data": {"text": "好，孪生题先放一放——回原题这一步，我陪你再走一遍。"},
        }
        async for ev in self._nudge_card_events(session, lead="回到这一步继续作答"):
            yield ev

    async def _on_demo_confirm(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """V4（Z4 确认后的示范交互链）：置 demo_issued + 强制档 3 → 流式示范
        （既有 HINT_BOTTOM 模板）→ L3 子交互卡（build_step_substeps：做选择而非
        写答案）→ 物料失败退 selfex 快检卡 → 全败退 nudge 卡（每路径必有卡收尾）。"""
        plan = session.plan
        steps = plan.get("steps") or []
        step = steps[session.current_step - 1] if session.current_step <= len(steps) else {}
        step["demo_issued"] = True
        meta["routing_reason"] = "rt_demo_confirm"
        new_pos = policy.set_scaffold(plan, session.current_step, 3)
        self._sync_hint_level(session, new_pos)
        policy.bump_round(plan, session.current_step)
        teaching = await self._teaching_context(session, step, ctx)
        async for event in self._stream_student_text(
            ctx,
            session,
            messages=[
                {
                    "role": "user",
                    "content": self._guide_content(
                        prompts.HINT_BOTTOM.format(
                            question=session.question_text,
                            step_no=session.current_step,
                            teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                            assertion=step.get("assertion") or "",
                            reason=step.get("reason") or "",
                            leak_rule=prompts.LEAK_RULE,
                        ),
                        session,
                        session.current_step,
                    ),
                }
            ],
            fallback="这一步我完整做一遍：结合条件把结论推出来，你看完说说为什么这么做。",
            scene="socratic_hint",
            max_tokens=600,
        ):
            yield event
        # L3 拆步子交互（做选择而非写答案）——示范后立即给低输入成本子链
        issued = False
        try:
            substeps = ix_materials.build_step_substeps(
                step, None, plan=plan, current_step=session.current_step
            )
            for sub in substeps or []:
                decision = FormDecision(
                    form=str(sub.get("form")),
                    move="demonstrate",
                    reason="L3→substeps[rt_demo_confirm]",
                )
                yield {
                    "type": "card",
                    "data": self._issue_interaction(
                        session,
                        decision=decision,
                        spec=dict(sub.get("spec") or {}),
                        prompt_lead=str(sub.get("lead") or ""),
                        step_no=session.current_step,
                        allow_skip=True,
                        skip_label="先看下一步",
                    ),
                }
                issued = True
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.demo_substeps_failed", error=str(e)[:120])
        if not issued:
            try:
                spec = await ix_materials.build_selfex_spec(
                    self._material_chat(ctx),
                    question_stem=str(step.get("assertion") or "")[:120],
                    n_options=3,
                    plan=plan,
                    current_step=session.current_step,
                )
                if spec is not None:
                    yield {
                        "type": "card",
                        "data": self._issue_interaction(
                            session,
                            decision=FormDecision(
                                form=interactions.FORM_SELFEX,
                                move="self_explain",
                                reason="L3→selfex[rt_demo_confirm]",
                            ),
                            spec=spec,
                            step_no=session.current_step,
                            allow_skip=True,
                            skip_label="我想再试试",
                        ),
                    }
                    issued = True
            except Exception as e:  # noqa: BLE001
                logger.info("socratic.demo_selfex_failed", error=str(e)[:120])
        if not issued:
            async for ev in self._nudge_card_events(session, lead="看完示范，回到这一步试试"):
                yield ev
        await ctx.db.flush()

    async def _on_demo_retry(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """V4（T-DEMO 有限拒绝）：demo_deferrals+1（限 1 次）→ 再给一轮结构化
        追问（不示范）；再耗尽走 T-DEMO2 强制出口。"""
        plan = session.plan
        steps = plan.get("steps") or []
        step = steps[session.current_step - 1] if session.current_step <= len(steps) else {}
        deferrals = routing.bump_demo_deferral(plan, session.current_step)
        meta["demo_deferrals"] = deferrals
        meta["routing_reason"] = "rt_demo_confirm"
        yield {
            "type": "token",
            "data": {"text": "好，再给你一轮——这一步从条件出发，先做一个最小的判断。"},
        }
        step_dict = step if isinstance(step, dict) else {}
        for ev in await self._probe_interaction_events(session, step_dict, ctx, move="probe_cause"):
            yield ev
        await ctx.db.flush()

    async def _on_skip_action(
        self, session: TutorSession, message: str, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """卡片「跳过」= 阶段推进，不是作答（2026-10-28 真实会话修复）。

        旧实现把 skip 标签走 attempt：solve 未写回时 `_on_attempt` 看到 steps=[]，
        误回「这道题已经走完了」。现在 reading/planning 跳过走确定性状态推进；
        guiding/detour 跳过才回落到 attempt（视为求助/降粒度）。
        """
        plan = session.plan or {}
        phase = policy.get_phase(plan)
        stage = policy.get_stage(plan)
        meta["tutor_action"] = "skip"
        if phase == policy.PHASE_OPENING and stage == policy.STAGE_READING:
            reading = plan.setdefault("reading", {})
            act = int(reading.get("act") or 1)
            if act == 1:
                if not plan.get("solve_pending") and policy.should_fast_path(
                    plan, policy.current_tier(plan)
                ):
                    plan["fast_path"] = True
                    meta["routing_reason"] = "rt_fast_path"
                    yield {
                        "type": "token",
                        "data": {"text": "条件抓到了。这题你有底子，直接上手；卡住我再拆。"},
                    }
                    async for ev in self._enter_planning(session, ctx, meta):
                        yield ev
                else:
                    policy.advance_reading_stage(plan, "complete")
                    yield {
                        "type": "token",
                        "data": {"text": "好，我们直接进入复述检查——你来当老师。"},
                    }
                    async for ev in self._emit_reading_act2(session, ctx):
                        yield ev
            else:
                reading["act"] = 3
                yield {"type": "token", "data": {"text": "好，我们直接开始拆解思路。"}}
                async for ev in self._enter_planning(session, ctx, meta):
                    yield ev
        elif phase == policy.PHASE_OPENING and stage == policy.STAGE_PLANNING:
            yield {"type": "token", "data": {"text": "好，直接开始做。"}}
            async for ev in self._enter_guiding_first_step(session, ctx):
                yield ev
        else:
            # guiding/detour：跳过是「不会/先跳过」，交回既有判定链（help/partial 语义）
            async for ev in self._on_attempt(session, message, ctx, meta, _record=True):
                yield ev
        # T05 四轮复审：skip 收尾也可能发生在 solve_pending 期间——不能整列
        # flush 旧 plan（会把后台已写回的 steps 覆盖掉）。走运行键原子合并。
        await self._commit_plan_safely(session, ctx)
        meta.update(
            {
                "current_step": session.current_step,
                "status": session.status,
                "leak_blocked": int((plan or {}).get("leak_blocked") or 0),
            }
        )

    async def _on_nudge_resume(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """V4（Z2/Z3/Z5 的 [回到这一步]）：聚焦未答交互卡——优先重发最近一张
        交互卡；detour active 时重发补课卡；都没有则发结构化追问卡。"""
        plan = session.plan
        last_card = plan.get("last_interaction_card")
        detour = policy.active_detour(plan)
        if detour is not None:
            async for ev in self._reissue_detour_card(session, detour, ctx):
                yield ev
            return
        if isinstance(last_card, dict) and last_card.get("interaction_id"):
            card = deepcopy(last_card)
            card["refocused"] = True
            yield {"type": "token", "data": {"text": "好，回到刚才这一小步——"}}
            yield {"type": "card", "data": card}
            return
        steps = plan.get("steps") or []
        step = steps[session.current_step - 1] if session.current_step <= len(steps) else {}
        for ev in await self._probe_interaction_events(session, step, ctx, move="elicit"):
            yield ev

    async def _on_nudge_hint(
        self, session: TutorSession, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """V4 nudge 的 [给我点提示]：接既有 hint 通道（脚手架+1 档），
        但 nudge 语境不计 help_count（无对错判定不计轮次预算的对称豁免）。"""
        plan = session.plan
        detour = policy.active_detour(plan)
        if detour is not None:
            async for ev in self._reissue_detour_card(session, detour, ctx):
                yield ev
            return
        async for event in self._on_hint(session, ctx, meta):
            yield event

    async def _reissue_detour_card(
        self, session: TutorSession, detour: dict, ctx: SkillContext
    ) -> AsyncGenerator[dict, None]:
        """detour active 时 nudge_resume/nudge_hint 的聚焦卡：按当前 stage 重发
        probe/检验交互（沿用 detour dict 内留存 spec，不重新生成）。"""
        check_form = str(detour.get("check_form") or "free_text")
        check_spec = detour.get("check_spec")
        if check_spec is None:
            check_form, check_spec = self._detour_check_interaction(detour, session.plan)
        yield {
            "type": "token",
            "data": {"text": "先做完这道小题——做完马上回原题。"},
        }
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_detour",
                "session_id": str(session.id),
                "detour_id": detour.get("detour_id"),
                "kp_code": detour.get("kp_code"),
                "kp_name": detour.get("kp_name"),
                "worked_example": detour.get("worked_example") or "",
                "check_question": detour.get("check_question"),
                "origin_step": detour.get("origin_step"),
                "reason": detour.get("reason") or "前置缺口补课",
                "check_form": check_form,
                "check_spec": ix_judge.strip_private(check_spec) if check_spec else None,
                "citations": detour.get("citations") or [],
                "degraded": detour.get("degraded"),
                "stage": detour.get("stage") or "checking",
            },
        }

    async def _issue_concept_card(
        self, session: TutorSession, step: dict, ctx: SkillContext
    ) -> AsyncGenerator[dict, None]:
        """V4（L2 概念卡 / B6 ⑧ 新增）：socratic_concept_card——教材溯源讲解
        （kp_content.get_kp_teaching_content，citations 带出处）；kb 不可达 →
        LLM 生成 + degraded 降级声明（绝不静默编造出处）。内容获取失败 →
        不发卡（调用方继续既有追问路径，fail-open）。"""
        kp_code = step.get("kp_code")
        kp_name = str(step.get("kp_name") or kp_code or "这一步")
        content_md = ""
        citations: list[dict] = []
        degraded: dict | None = None
        try:
            from app.services.kp_content import get_kp_teaching_content

            content = await get_kp_teaching_content(
                ctx.db,
                kp_codes=[kp_code] if kp_code else None,
                query=kp_name,
            )
            if not content.get("degraded"):
                chunks_block = content.get("chunks_block") or ""
                data = await self._chat(
                    ctx,
                    [
                        {
                            "role": "system",
                            "content": prompts.CONCEPT_CARD_SYSTEM.format(
                                chunks_block=chunks_block
                            ),
                        },
                        {
                            "role": "user",
                            "content": prompts.CONCEPT_CARD_USER.format(
                                kp_name=kp_name,
                                context_desc=f"第 {session.current_step} 步：{str(step.get('reason') or '')[:80]}",
                            ),
                        },
                    ],
                    temperature=0.3,
                    max_tokens=400,
                    thinking=False,
                    scene="socratic_concept",
                )
                if data:
                    m = re.search(r"\{.*\}", data, re.DOTALL)
                    parsed = json.loads(m.group(0)) if m else None
                    if isinstance(parsed, dict) and parsed.get("content_md"):
                        content_md = str(parsed["content_md"])[:800]
                        used = parsed.get("citations_used") or []
                        all_citations = content.get("citations") or []
                        citations = [
                            c for i, c in enumerate(all_citations, start=1) if not used or i in used
                        ]
            if not content_md:
                # 降级：kb 无内容 → LLM 直出（既有语币），degraded 显式声明
                degraded = {
                    "why": content.get("why") or "kb_no_hit",
                    "zh": "未找到教材原文，本讲解由 AI 生成，仅供参考",
                }
                data = await self._chat(
                    ctx,
                    [
                        {
                            "role": "system",
                            "content": prompts.CONCEPT_CARD_SYSTEM.format(
                                chunks_block="（本轮无教材片段：讲解仅覆盖该知识点的标准定义与一个最小例子）"
                            ),
                        },
                        {
                            "role": "user",
                            "content": prompts.CONCEPT_CARD_USER.format(
                                kp_name=kp_name,
                                context_desc=f"第 {session.current_step} 步：{str(step.get('reason') or '')[:80]}",
                            ),
                        },
                    ],
                    temperature=0.3,
                    max_tokens=400,
                    thinking=False,
                    scene="socratic_concept",
                )
                if data:
                    m = re.search(r"\{.*\}", data, re.DOTALL)
                    parsed = json.loads(m.group(0)) if m else None
                    if isinstance(parsed, dict) and parsed.get("content_md"):
                        content_md = str(parsed["content_md"])[:800]
        except Exception as e:  # noqa: BLE001 概念卡 fail-open，不阻塞追问链
            logger.info("socratic.concept_card_failed", error=str(e)[:120])
            return
        if not content_md:
            return
        yield {
            "type": "token",
            "data": {"text": f"先补一小块概念——「{kp_name}」的关键在这里："},
        }
        yield {
            "type": "card",
            "data": {
                "card_type": "socratic_concept_card",
                "session_id": str(session.id),
                "step_no": session.current_step,
                "kp_code": kp_code,
                "kp_name": kp_name,
                "content_md": content_md,
                "citations": citations,
                "degraded": degraded,
                "routing_reason": "rt_ladder_up",
            },
        }

    async def _refresh_tier(self, session: TutorSession, ctx: SkillContext) -> None:
        """V4（§5.1）：learner_snapshot 步间刷新（三个时机：步切换/detour 终态/
        检验迁移终态）——重算 tier_snapshot 并按 tier_of 显式换挡（fail-open）。"""
        plan = session.plan or {}
        try:
            from app.services.learning_profile import learner_snapshot

            kp_codes = sorted(
                {s.get("kp_code") for s in plan.get("steps") or [] if s.get("kp_code")}
            )
            snap = await learner_snapshot(ctx.db, ctx.user_id, kp_codes=kp_codes or None)
            plan["tier_snapshot"] = {
                "mastery": snap.get("mastery"),
                "bkt_p": snap.get("bkt_p"),
                "fsrs_r": snap.get("fsrs_r"),
                "weak_hit": bool(snap.get("weak_hit")),
                "prereq_gap": bool(snap.get("prereq_gap")),
                "answer_count": snap.get("answer_count"),
                "fragile_hit": bool(snap.get("fragile_hit")),
                "form_pref": snap.get("form_pref"),
            }
            # 无学情记录（mastery/answer_count 双空）→ tier_of 只剩 0.3 保守先验，
            # 是「无证据」而非「掌握度为零」——不得用它降档，否则步间刷新会把
            # band_shift 的会话内显式换挡（W5 三重断言的状态源）每步打回 T0。
            # 快照有真实学情时换挡语义不变（含 FSRS 遗忘降档 / weak / prereq_gap→T0 /
            # fragile 封顶）。
            if snap.get("mastery") is not None or int(snap.get("answer_count") or 0) > 0:
                policy.transition_tier(plan, policy.tier_of(snap), reason="snapshot_refresh")
            await self._invalidate_profile_cache(ctx)
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.tier_refresh_failed", error=str(e)[:120])

    async def _reveal_step_exit(
        self, session: TutorSession, step: dict, ctx: SkillContext, meta: dict[str, Any]
    ) -> AsyncGenerator[dict, None]:
        """预算耗尽出口的学生确认执行（DESIGN §3.4/§3.6：学生确认制，绝不自动揭示）。
        非最后一步 → 档 4 揭示该步（was_revealed=true，find_leak 仍拦截后续步骤与终答）；
        最后一步 → 指引走既有 answer→confirm 整题揭示（档 4 文本对最后一步必被拦截）。"""
        plan = session.plan
        steps = plan.get("steps") or []
        last = policy.is_last_step(plan, session.current_step)
        step["exit_offer"] = False
        if last:
            yield {
                "type": "token",
                "data": {
                    "text": "这是最后一步，它的结论就是本题答案——你点「直接看答案」并确认，"
                    "我把整道题完整讲给你。"
                },
            }
            return
        step["was_revealed"] = True
        step["demo_issued"] = True
        policy.set_scaffold(plan, session.current_step, 4)
        await ctx.db.flush()
        async for event in self._stream_student_text(
            ctx,
            session,
            messages=[
                {
                    "role": "user",
                    "content": prompts.GIVE_STEP.format(
                        question=session.question_text,
                        step_no=session.current_step,
                        assertion=step["assertion"],
                        reason=step["reason"],
                    ),
                }
            ],
            fallback="这一步我直接讲：结合条件把结论推出来，然后我们看下一步。",
            scene="socratic_guide",
            max_tokens=600,
        ):
            yield event
        # 揭示视同该步完成（掌握度不写——record_step_outcome 的 was_revealed 防御）
        session.current_step += 1
        session.attempts_on_step = 0
        session.awaiting_attempt = False
        await ctx.db.flush()
        meta["step_revealed"] = session.current_step - 1
        if session.current_step <= len(steps):
            next_step = steps[session.current_step - 1]
            teaching = await self._teaching_context(session, next_step, ctx)
            async for event in self._stream_student_text(
                ctx,
                session,
                messages=[
                    {
                        "role": "user",
                        "content": prompts.GUIDE_NEXT_STEP.format(
                            question=session.question_text,
                            done_step=session.current_step - 1,
                            step_no=session.current_step,
                            steps_count=len(steps),
                            teaching=prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching),
                            assertion=next_step["assertion"],
                            reason=next_step["reason"],
                            leak_rule=prompts.LEAK_RULE,
                        ),
                    }
                ],
                fallback=prompts.FALLBACK_GUIDE_TEXT,
                scene="socratic_guide",
            ):
                yield event
            # V4（§3.4b Z6 REPLACE main.py:4942-4971）：揭示续接段的下一步首答是
            # 判定回合——补发入场交互卡（与正常入场 main.py:1362/3254 同构：
            # choose_form 入场选型 → _issue_step_interaction）。此前只流
            # GUIDE_NEXT_STEP 文本即结束，学生只能从 ChatInput 打字作答。
            next_state = policy.step_state(plan, session.current_step)
            if not next_state.get("choice_issued"):
                next_decision = interactions.choose_form(
                    phase=policy.get_phase(plan),
                    stage=policy.get_stage(plan),
                    move="elicit",
                    tier=policy.current_tier(plan),
                    traits=self._traits_of(session, next_step),
                    scaffold_pos=int(next_state.get("scaffold_pos") or 0),
                    last_perf=self._last_perf_of(plan, session.current_step - 1),
                    history=plan.get("interaction_history"),
                )
                async for event in self._issue_step_interaction(
                    session, next_step, session.current_step, next_decision, ctx
                ):
                    yield event
        else:
            # 全部步骤走完（最后一步经 answer→confirm 揭示由 _on_reveal 处理；
            # 该分支理论不可达，防御性收尾）
            policy.set_phase(plan, policy.PHASE_CONVERGING)

    @staticmethod
    def _hypothesis_block(top: dict | None) -> str:
        """G2（DESIGN §3.3.4a）：当前 top-1 假设的显式对齐块——追问靶点注入 prompt；
        无有效假设（缺 error_move）返回空串（回落现状文案路径）。"""
        if not top or not (top.get("error_move") or "").strip():
            return ""
        return prompts.HYPOTHESIS_BLOCK.format(
            misconception_zh=prompts.MISCONCEPTION_NAMES_ZH.get(
                top.get("misconception") if top.get("misconception") != "null" else None
            )
            or "待定",
            error_move=top.get("error_move"),
            count=int(top.get("count") or 1),
        )

    def _error_analysis_card(
        self, session: TutorSession, step: dict, verdict: str, judge: dict
    ) -> dict:
        """V2 新卡（DESIGN §6.2）：错因分析卡——misconception_zh 由后端下发
        （单一映射源 prompts.MISCONCEPTION_NAMES_ZH），前端不自建映射。"""
        misconception = judge.get("misconception")
        from app.skills.socratic_solver.backtrack import quick_concept_name

        concept = quick_concept_name(session.question_text or "", step, judge)
        kp_name = concept or step.get("kp_name")
        return {
            "card_type": "socratic_error_analysis",
            "session_id": str(session.id),
            "step_no": session.current_step,
            "verdict": verdict,
            "misconception": misconception,
            "misconception_zh": prompts.MISCONCEPTION_NAMES_ZH.get(misconception),
            "error_move": judge.get("error_move"),
            "evidence_quote": judge.get("evidence_quote"),
            "kp_name": kp_name,
            "probe_question": judge.get("probe_question"),
            "backtrack_offer": (
                {
                    "kp_code": step.get("kp_code"),
                    "kp_name": kp_name or "这一步的前置",
                    "reason": judge.get("error_move") or "",
                    "estimated_minutes": 2,
                }
                if (kp_name or step.get("kp_code"))
                else None
            ),
        }

    async def _sediment_session(
        self, session: TutorSession, ctx: SkillContext, *, outcome: str
    ) -> None:
        """V2（DESIGN §5.3 会话沉淀，fail-open 全部不阻塞）：S5 五动作——
        ①错题归因已实时补全（判错即写）；②掌握度已实时落（每步 outcome）；
        ③FSRS 已由 _upsert_error_record 自动排期；④socratic_completed 事件；
        ⑤butler emit + 情景记忆（source='socratic' 语义经 payload 携带）。
        V3（§8 跨会话沉淀）第六动作：本会话被 conflict 剧本排除的误概念写回
        错题记录 error_analysis——下次同 kp 出错时薄弱块天然带上历史误概念。"""
        try:
            await self._sediment_play_resolved_misconceptions(session, ctx)
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.sediment_play_failed", error=str(e)[:120])
        try:
            # 完成卡 mastery_delta 现算缓存（_complete_card 从 plan 读取；fail-open）
            delta = await self._mastery_delta(session, ctx)
            if delta:
                plan = dict(session.plan or {})
                plan["_mastery_delta_cache"] = delta
                session.plan = plan
        except Exception as e:
            logger.warning("socratic.mastery_delta_cache_failed", error=str(e)[:150])
        plan = session.plan or {}
        detours = [
            {
                "kp_code": d.get("kp_code"),
                "kp_name": d.get("kp_name"),
                "status": d.get("status"),
                "rounds": d.get("rounds"),
            }
            for d in (plan.get("detours") or [])
            if isinstance(d, dict)
        ]
        # G13（DESIGN §10.3 步骤 12）：会话级教学观测——档位分布/轮次消耗/detour
        # 回归率进事件 payload + 结构化日志，与 meta.socratic 轮级信封共同构成观测面
        metrics = self._session_metrics(plan)
        logger.info(
            "socratic.session_metrics",
            session_id=str(session.id),
            outcome=outcome,
            **metrics,
        )
        # T05：一次会话只落一条 socratic_completed。此前「直接 add 全量事件 +
        # bus.emit 短事件」会写两条（短事件无 idempotency_key），实测同一 session
        # 产生 2 条 learning_events，存在双计掌握度/管家动作风险。统一走 bus.emit：
        # 全量 payload + 同一 idempotency_key，再由 orchestrator 消费。
        completed_payload = {
            "session_id": str(session.id),
            "outcome": outcome,
            "hint_stats": self._hint_stats(session),
            # G13：会话累计轮次（rounds_total；旧会话回落 round_budget.used）
            "rounds": int(plan.get("rounds_total") or 0)
            or (
                int(plan.get("round_budget", {}).get("used") or 0)
                if isinstance(plan.get("round_budget"), dict)
                else 0
            ),
            "detours": detours,
            "misconceptions": self._misconception_distribution(plan),
            "knowledge_trace": self._knowledge_trace(session),
            "independent": self._is_independent(session),
            "metrics": metrics,
        }
        try:
            from app.butler.event_bus import get_event_bus
            from app.butler.orchestrator import get_orchestrator

            bus = get_event_bus()
            ev = await bus.emit(
                ctx.db,
                user_id=uuid.UUID(ctx.user_id),
                event_type="socratic_completed",
                source_type="chat",
                source_id=str(session.id),
                payload=completed_payload,
                idempotency_key=f"socratic_completed:{session.id}",
            )
            if ev is not None:
                await get_orchestrator().dispatch(ctx.db, ev)
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.butler_emit_fail", error=str(e)[:150])
        # 情景记忆（best-effort）：chat 轮次末管线在本技能内由 agent_router 常规链处理，
        # 此处仅当 ctx.memory 可用时补一条 socratic 语义的提取（失败静默）
        try:
            if getattr(ctx, "memory", None) is not None:
                summary_text = (
                    f"引导解题会话 {session.id} 以 {outcome} 结束；"
                    f"题目：{(session.question_text or '')[:80]}"
                )
                await ctx.memory.extract_and_store_episodic(
                    user_id=ctx.user_id,
                    conversation_id=ctx.conversation_id,
                    user_message=summary_text,
                    assistant_message="",
                    db=ctx.db,
                    request_id=ctx.request_id or "",
                )
        except Exception as e:
            logger.info("socratic.episodic_memory_skip", error=str(e)[:150])

    async def _sediment_play_resolved_misconceptions(
        self, session: TutorSession, ctx: SkillContext
    ) -> None:
        """V3 §8 第六动作（fail-open）：把本会话被 conflict 剧本排除的误概念
        写回本会话产生的错题记录 error_analysis（既有回填通道，零新表）。"""
        plan = session.plan or {}
        resolved: list[dict] = []
        for s in plan.get("steps") or []:
            if not isinstance(s, dict):
                continue
            for h in s.get("hypotheses") or []:
                if (
                    isinstance(h, dict)
                    and h.get("play_conflict_done")
                    and not int(h.get("unresolved") or 0)
                ):
                    resolved.append(
                        {
                            "step": (plan.get("steps") or []).index(s) + 1,
                            "misconception": h.get("misconception"),
                            "error_move": h.get("error_move"),
                        }
                    )
        if not resolved:
            return
        try:
            from sqlalchemy import update

            from app.models.coursework import ErrorRecord

            texts = [
                f"第{r['step']}步「{prompts.MISCONCEPTION_NAMES_ZH.get(str(r['misconception']), '误概念')}」"
                f"（{r['error_move'] or '未定位'}）已在引导中被反例剧本排除"
                for r in resolved
                if r.get("misconception") not in (None, "null")
            ]
            if not texts:
                return
            await ctx.db.execute(
                update(ErrorRecord)
                .where(
                    ErrorRecord.user_id == uuid.UUID(ctx.user_id),
                    ErrorRecord.conversation_id == uuid.UUID(ctx.conversation_id),
                    ErrorRecord.origin == "socratic",
                    ErrorRecord.deleted_at.is_(None),
                )
                .values(error_analysis="；".join(texts)[:500])
            )
            logger.info(
                "socratic.play_resolved_sedimented",
                session_id=str(session.id),
                count=len(texts),
            )
        except Exception as e:  # noqa: BLE001
            logger.info("socratic.play_sediment_failed", error=str(e)[:120])

    def _misconception_distribution(self, plan: dict) -> dict:
        """本会话错因分布（完成卡/评测观测）"""
        dist: dict[str, int] = {}
        for step in plan.get("steps") or []:
            for h in (step.get("hypotheses") or []) if isinstance(step, dict) else []:
                key = str(h.get("misconception") or "null")
                dist[key] = dist.get(key, 0) + int(h.get("count") or 0)
        return dist

    @staticmethod
    def _session_metrics(plan: dict) -> dict:
        """G13（DESIGN §10.3 步骤 12）：会话级教学观测指标——
        - scaffold_distribution：各步「本步所需档」（max_scaffold_reached）分布——
          档位集中在 3/4 说明脚手架整体偏重，是「机械感」的结构信号；
        - rounds_used/limit：轮次消耗（对照每步 8 轮预算）；
        - detour_total/passed/pass_rate：detour 回归率 = passed/(passed+failed)——
          skipped 是学生主动放弃不计入分母；补课后回题且检验通过的比例是补课有效性信号。
        与 socratic.judged 逐轮日志、meta.socratic 轮级计数（leak/repetition/template_blocked）
        共同构成验收面：机械感是否消除以计数与分布验收，不凭手感。"""
        steps = [s for s in (plan.get("steps") or []) if isinstance(s, dict)]
        scaffold_dist: dict[str, int] = {}
        for s in steps:
            level = str(int(s.get("max_scaffold_reached") or 0))
            scaffold_dist[level] = scaffold_dist.get(level, 0) + 1
        detours = [d for d in (plan.get("detours") or []) if isinstance(d, dict)]
        finished = [d for d in detours if d.get("status") in ("passed", "failed")]
        passed = [d for d in detours if d.get("status") == "passed"]
        rb = plan.get("round_budget") if isinstance(plan.get("round_budget"), dict) else {}
        return {
            "scaffold_distribution": scaffold_dist,
            # G13：会话累计轮次（plan.rounds_total，round_budget.used 随步重置不能当会话口径；
            # 旧会话无 rounds_total 时回落当前步 used——保守不臆测）
            "rounds_used": int(plan.get("rounds_total") or 0) or int(rb.get("used") or 0),
            "rounds_limit": int(rb.get("limit") or 0),
            "detour_total": len(detours),
            "detour_passed": len(passed),
            "detour_pass_rate": (round(len(passed) / len(finished), 4) if finished else None),
            # V3（§7.3）：tier 换挡路径（tier_path 进 socratic_completed 指标——
            # 「分层可观测」的会话级验收面）+ 形式分布（W8 免打字形式真实切换）
            "tier_path": [
                {"tier": h.get("tier"), "reason": h.get("reason")}
                for h in ((plan.get("tier_state") or {}).get("history") or [])
                if isinstance(h, dict)
            ],
            "forms_used": sorted(
                {
                    str(h.get("form"))
                    for h in (plan.get("interaction_history") or [])
                    if isinstance(h, dict) and h.get("form")
                }
            ),
        }

    def _merge_meta_socratic(
        self, meta: dict[str, Any], plan: dict, *, verdict: str | None
    ) -> None:
        """V2（DESIGN §6.3）：结构化信封 meta.socratic——阶段/脚手架/判分/错因/kp/
        绕行/轮次/泄题计数，随信封落库供历史回显与评测。

        P1-8/P2-6：graded_step_no/_graded_form 只在真正判分的轮次写入（见
        _on_attempt/_on_interact）；消费后从 meta pop，内部下划线键不再随
        _result_meta → done.meta 下发。
        """
        graded_step_no = meta.pop("graded_step_no", None)
        graded_form = meta.pop("_graded_form", None)
        graded_form_reason = meta.pop("_graded_form_reason", None)
        # 优先用刚判定的步号，而不是推进后的 current_step；否则答对后
        # round_used/form 会指向下一步，前端进度与验收遥测失真。
        step_no = int(graded_step_no or meta.get("current_step") or 0)
        block = policy.build_meta_socratic(plan, verdict=verdict, step_no=step_no)
        if graded_step_no:
            block["graded_step_no"] = int(graded_step_no)
        # 本轮实际判定的交互形式（不是刚下发的新卡）；新卡可能已经写入
        # interaction_history[-1]，直接读会把 form 指到下一步。
        if graded_form:
            block["form"] = graded_form
            block["form_reason"] = graded_form_reason
            block["graded_form"] = graded_form
        if verdict:
            block["verdict"] = verdict
        block["misconception"] = meta.get("misconception")
        block["error_move"] = meta.get("error_move")
        meta["socratic"] = block

    # ========== 题库底稿（RAG best-effort） ==========

    @staticmethod
    def _pack_chunk(chunk: Any) -> dict | None:
        """把 ScoredChunk / dict 归一成知识候选切片；无真实 chunk_id 丢弃。"""

        def field(name: str, default: Any = None) -> Any:
            if isinstance(chunk, dict):
                return chunk.get(name, default)
            return getattr(chunk, name, default)

        meta = field("meta", {}) or {}
        if not isinstance(meta, dict):
            meta = {}
        chunk_id = str(field("chunk_id", "") or meta.get("chunk_id") or "").strip()
        quote = str(field("quote", "") or field("content", "") or "").strip()
        if not chunk_id or not quote:
            return None
        kp_raw = meta.get("kp_code") or field("kp_code", "") or meta.get("kp_ids") or []
        if isinstance(kp_raw, list):
            kp_raw = next((item for item in kp_raw if item), "")
        kp_code = str(kp_raw or "").strip()
        return {
            "chunk_id": chunk_id,
            "doc_title": str(field("doc_title", "") or meta.get("book_name") or "教材"),
            "kp_code": kp_code or None,
            "quote": quote[:220],
            "score": float(field("score", 0.0) or 0.0),
        }

    async def _knowledge_pack_from_result(
        self, question: str, result: Any, ctx: SkillContext
    ) -> dict | None:
        """从同一次题目级 RAG 结果构造 KB+KG 候选；不额外检索、不阻塞首答。"""
        raw_chunks = list(getattr(result, "chunks", None) or [])[:3]
        chunks = [
            item for item in (self._pack_chunk(chunk) for chunk in raw_chunks) if item is not None
        ]
        if not chunks:
            return None
        kp_codes: list[str] = []
        topic_codes: list[str] = []
        kg_path: list[dict] = []
        try:
            from sqlalchemy import select

            kp_uuids: list[uuid.UUID] = []
            chunk_uuids: list[uuid.UUID] = []
            for raw in raw_chunks:
                meta = getattr(raw, "meta", None) if not isinstance(raw, dict) else raw.get("meta")
                meta = meta if isinstance(meta, dict) else {}
                ids = (
                    getattr(raw, "kp_ids", None) if not isinstance(raw, dict) else raw.get("kp_ids")
                )
                if not ids:
                    ids = meta.get("kp_ids") or []
                for value in ids if isinstance(ids, list) else [ids]:
                    with contextlib.suppress(Exception):
                        kp_uuids.append(uuid.UUID(str(value)))
                cid = (
                    getattr(raw, "chunk_id", None)
                    if not isinstance(raw, dict)
                    else raw.get("chunk_id")
                )
                with contextlib.suppress(Exception):
                    chunk_uuids.append(uuid.UUID(str(cid)))

            if getattr(ctx, "db", None) is not None and (kp_uuids or chunk_uuids):
                from app.models.curriculum import ChunkTopicLink
                from app.models.knowledge_point import KnowledgePoint

                kp_map: dict[str, str] = {}
                async with ctx.db.begin_nested():
                    if kp_uuids:
                        rows = (
                            await ctx.db.execute(
                                select(KnowledgePoint.id, KnowledgePoint.code).where(
                                    KnowledgePoint.id.in_(kp_uuids)
                                )
                            )
                        ).all()
                        kp_map = {str(row.id): str(row.code) for row in rows}
                    if chunk_uuids:
                        rows = (
                            await ctx.db.execute(
                                select(ChunkTopicLink.topic_code).where(
                                    ChunkTopicLink.chunk_id.in_(chunk_uuids),
                                    ChunkTopicLink.status == "approved",
                                )
                            )
                        ).all()
                        topic_codes = [str(row.topic_code) for row in rows if str(row.topic_code)]
                kp_codes = [code for code in kp_map.values() if code]
                # 切片上已有的 kp_code 优先保留，避免 UUID 映射丢失旧物料。
                kp_codes = [c["kp_code"] for c in chunks if c.get("kp_code")] + kp_codes

                # topic link 可能指向无 approved 前置边的概念；按顺序找第一个真有
                # 可教学路径的候选，而不是拿第一个 topic 就放弃图谱。
                layers: list[dict] = []
                for kg_code in topic_codes[:4] + kp_codes[:2]:
                    try:
                        from app.skills.socratic_solver.backtrack import is_curriculum_topic

                        if is_curriculum_topic(kg_code):
                            from app.services.curriculum_topics import curriculum_prereq_paths

                            paths = await asyncio.wait_for(
                                curriculum_prereq_paths(ctx.db, kg_code, max_depth=2),
                                timeout=0.8,
                            )
                            chain = paths[0] if paths and isinstance(paths[0], list) else []
                            layers = [item for item in chain if isinstance(item, dict)]
                        else:
                            from app.services.kp_graph import prereq_layers

                            layers = (
                                await asyncio.wait_for(
                                    prereq_layers(ctx.db, kg_code, max_depth=2), timeout=0.8
                                )
                                or []
                            )
                        if layers:
                            break
                    except Exception:
                        layers = []
                kg_path = [
                    {
                        "kp_code": str(item.get("kp_code") or ""),
                        "kp_name": str(item.get("kp_name") or item.get("kp_code") or ""),
                        "depth": int(item.get("depth") or 0),
                        "confidence": float(item.get("confidence") or 0.0),
                    }
                    for item in layers
                    if isinstance(item, dict) and item.get("kp_code")
                ][:6]
        except Exception as exc:  # noqa: BLE001 - 候选构造失败只丢图谱，保切片
            logger.info("socratic.knowledge_pack_kg_failed", error=str(exc)[:150])
        kp_codes = list(dict.fromkeys(kp_codes))[:6]
        return {
            "query": question[:300],
            "chunks": chunks,
            "kg_path": kg_path,
            "kp_codes": kp_codes,
            "topic_codes": list(dict.fromkeys(topic_codes))[:6],
            "source": "textbook",
        }

    async def _retrieve_draft(
        self, question: str, ctx: SkillContext
    ) -> tuple[dict | None, dict | None]:
        """检索题库标准解析 + 题目级知识候选；任何失败静默降级，不影响主流程。

        返回 ``(draft, knowledge_pack)``。draft 只用于后台 solver；knowledge_pack
        是首回合模型可选的知识库/图谱候选，不自动发卡。
        P0-2 提速：整体 2.5s 超时兜底，不能拖慢首响应。
        """
        try:
            import asyncio as _asyncio

            result = await _asyncio.wait_for(
                ctx.rag.retrieve(
                    question,
                    db=ctx.db,
                    conversation_history=[],
                    conversation_id="",
                    request_id=ctx.request_id,
                    scope="student",  # 端隔离：引导底稿不得引用教师用书/超纲资料
                    content_type="textbook",  # 底稿只要教材正文解析，课标/参考无解题价值
                    # 检索主体 ACL（Task 3）：排除同 scope 其他学生的私有上传
                    viewer_id=ctx.user_id,
                ),
                timeout=2.5,
            )
        except Exception as e:
            logger.info("socratic.draft_retrieve_timeout_or_failed", error=str(e)[:150])
            return None, None
        try:
            knowledge_pack = await self._knowledge_pack_from_result(question, result, ctx)
        except Exception as exc:  # noqa: BLE001 - 知识候选失败不得阻断新题入口
            logger.info("socratic.knowledge_pack_failed", error=str(exc)[:150])
            knowledge_pack = None
        if not getattr(result, "answerable", False) or not result.chunks:
            return None, knowledge_pack
        top = result.chunks[0]
        content = (top.content or "").strip()
        # 底稿门槛：内容足够长且像一份解析（含解/答/证明/步骤字样）
        if len(content) < 50 or not _DRAFT_SOLUTION_RE.search(content):
            return None, knowledge_pack
        logger.info(
            "socratic.draft_hit",
            chunk_id=top.chunk_id,
            score=round(top.score, 3),
            source=top.doc_title,
        )
        return (
            {
                "content": content[:2500],
                "source": top.doc_title or "题库",
                "chunk_id": top.chunk_id,
                "score": top.score,
            },
            knowledge_pack,
        )

    # ========== F13 图形规划与发射 ==========

    async def _plan_figures(
        self,
        question: str,
        steps: list[dict],
        ctx: SkillContext,
        *,
        image_file_ids: list[str] | None = None,
    ) -> list[dict]:
        """调用 figure planner 生成图形计划；非法整体重试一次，仍失败返回 []（纯文字讲解）。

        v3.3：消息带原题图片时，先用多模态 MiMo 读原图得到结构化图形描述
        （顶点相对位置/虚实线/标注），注入 planner——几何体形状不再靠 OCR 文本猜。
        """
        steps_block = "\n".join(
            f"第{i}步：{s['assertion']}（{s.get('reason') or '—'}）"
            for i, s in enumerate(steps, start=1)
        )
        figure_desc_block = ""
        if image_file_ids:
            image_desc = await self._describe_original_figure(image_file_ids, ctx)
            if image_desc:
                figure_desc_block = (
                    "\n【原题图描述（视觉模型读学生上传的原题图所得，构图必须与该描述一致，"
                    "顶点相对位置/虚实线以此为准）】\n" + image_desc + "\n"
                )
        error = ""
        for attempt in range(2):
            user = (
                prompts.FIGURE_PLANNER_USER.format(question=question, steps_block=steps_block)
                if attempt == 0
                else prompts.FIGURE_PLANNER_RETRY.format(question=question, error=error)
            )
            if figure_desc_block:
                user = user.replace("【分步参考解】", f"{figure_desc_block}\n【分步参考解】")
            raw = await self._chat(
                ctx,
                [
                    {"role": "system", "content": prompts.FIGURE_PLANNER_SYSTEM},
                    {"role": "user", "content": user},
                ],
                temperature=0.2,
                max_tokens=1400,
                thinking=False,
                scene="socratic_figure_plan",
            )
            items, error = parse_figure_plan(raw or "", len(steps))
            if error is None:
                return items
            logger.info(
                "socratic.figure_plan_retry",
                attempt=attempt + 1,
                error=(error or "")[:120],
            )
        logger.warning("socratic.figure_plan_failed", error=(error or "")[:150])
        return []

    async def _original_image_sha(self, image_file_ids: list[str], ctx: SkillContext) -> str | None:
        """原题图 SHA-256（N3 图形合同：图与题绑定；属主校验，任何失败静默 None）"""
        if not image_file_ids:
            return None
        try:
            from app.models.file import File

            ids = [uuid.UUID(str(x)) for x in image_file_ids[:1]]
            row = (
                await ctx.db.execute(
                    select(File.sha256).where(
                        File.id.in_(ids),
                        File.user_id == uuid.UUID(ctx.user_id),
                        File.deleted_at.is_(None),
                    )
                )
            ).first()
            return str(row[0]) if row and row[0] else None
        except Exception as e:
            logger.info("socratic.image_sha_failed", error=str(e)[:120])
            return None

    async def _read_problem_from_image(
        self, image_file_ids: list[str], ctx: SkillContext
    ) -> str | None:
        """多模态读原题图 → 干净题干（OCR 只认出残片时的兜底）。

        与 _describe_original_figure 共用 vision_channel（当前部署为 DeepSeek
        官方通道），但任务是“逐字转写题目”，不是“描述图形”；任何失败返回 None。
        """
        if not image_file_ids:
            return None
        import httpx

        from app.config import settings as _settings
        from app.services.geogebra_figure import resolve_image_data_uri

        channel = _settings.vision_channel()
        if channel is None:
            return None
        _vision_url, _vision_key, _vision_model = channel
        data_uri = None
        for fid in image_file_ids[:1]:
            fid_uuid = _as_uuid(fid)
            user_uuid = _as_uuid(ctx.user_id)
            if fid_uuid is None or user_uuid is None:
                continue
            try:
                data_uri = await resolve_image_data_uri(ctx.db, fid_uuid, user_uuid)
            except Exception:
                data_uri = None
            if data_uri:
                break
        if not data_uri:
            return None
        prompt = (
            "这是高中数学题的原题图。请只做逐字转写，不要解题、不要推理、"
            "不要补充图中没有的内容：\n"
            "1. 完整转写题干文字（题号、已知条件、设问、选项）；\n"
            "2. 数学公式用 LaTeX 表示（如 \\frac{x^2}{a^2}-\\frac{y^2}{b^2}=1、"
            "|FA|=|FP|、\\angle FAP=30^\\circ）；\n"
            "3. 图形只转写与解题有关的字母标注和数量标注；\n"
            "4. 如果图片中没有完整题目，只输出你能看清的文字，不要编造。\n"
            "只输出题目文本。"
        )
        payload = {
            "model": _vision_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
            "temperature": 0.1,
            "max_tokens": 900,
            **({} if _settings.llm_omit_thinking_field else {"thinking": {"type": "disabled"}}),
        }
        headers = {
            "Authorization": f"Bearer {_vision_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(_vision_url, json=payload, headers=headers)
                resp.raise_for_status()
                text = ((resp.json().get("choices") or [{}])[0].get("message") or {}).get(
                    "content"
                ) or ""
            text = text.strip()
            if not text:
                return None
            logger.info("socratic.problem_vision_read", chars=len(text))
            return text[:2000]
        except Exception as e:
            logger.warning("socratic.problem_vision_failed", error=str(e)[:150])
            return None

    async def _describe_original_figure(
        self, image_file_ids: list[str], ctx: SkillContext
    ) -> str | None:
        """多模态 MiMo 读原题图 → 结构化图形描述（planner 构图依据）。

        直调小米 MiMo 全模态端点（provider 实例的 model 是 mimo-v2.5-pro 文本模型，
        视觉须用 settings.mimo_vision_model）；任何失败返回 None（配图退化为纯文字规划）。
        """
        import uuid as _uuid

        import httpx

        from app.config import settings as _settings
        from app.services.geogebra_figure import resolve_image_data_uri

        channel = _settings.vision_channel()
        if channel is None:
            return None
        _vision_url, _vision_key, _vision_model = channel
        data_uri = None
        for fid in image_file_ids[:1]:
            try:
                data_uri = await resolve_image_data_uri(
                    ctx.db, _uuid.UUID(str(fid)), _uuid.UUID(ctx.user_id)
                )
            except Exception:
                data_uri = None
            if data_uri:
                break
        if not data_uri:
            return None
        prompt = (
            "这是高中数学题的原题图。请只描述你看到的事实，不要解题、不要推理：\n"
            "1. 图形类型（多面体/棱锥/棱柱/圆/圆锥曲线/函数图像等）与全部顶点或关键点的字母标注；\n"
            "2. 各顶点/关键点的相对位置（谁在上谁在下、谁在左谁在右、谁在前谁在后）；\n"
            "3. 哪些线是实线、哪些是虚线（被遮挡的棱）；\n"
            "4. 图中标注的长度、角度、记号（如垂直记号、等长记号）。\n"
            "用简洁的中文分点输出，不超过 200 字。"
        )
        payload = {
            "model": _settings.mimo_vision_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
            "temperature": 0.1,
            "max_tokens": 500,
            # glm-5.3-flash 拒绝 thinking.type=disabled（400）→ 按全局开关省略
            **({} if _settings.llm_omit_thinking_field else {"thinking": {"type": "disabled"}}),
        }
        payload["model"] = _vision_model
        headers = {
            "Authorization": f"Bearer {_vision_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(_vision_url, json=payload, headers=headers)
                resp.raise_for_status()
                text = ((resp.json().get("choices") or [{}])[0].get("message") or {}).get(
                    "content"
                ) or ""
            text = text.strip()
            if not text:
                return None
            logger.info("socratic.figure_vision_described", chars=len(text))
            return text[:400]
        except Exception as e:
            logger.warning("socratic.figure_vision_failed", error=str(e)[:150])
            return None

    @staticmethod
    def _strip_figure_answer_metadata(payload: dict) -> dict:
        """剥离 figure 预览载荷里的答案性元数据（顶层、figure_params.params、solid 三层）。

        T05 P1：实测 future-step 入场 figure 的 `figure_params.params.points` 携带
        了 roots/extrema（x=-1、x=1）；frames 本身安全，但元数据可被前端重绘泄题。
        构帧（帧 1）刻意隐藏的答案性要素也必须从预览载荷剥离：function 的
        `asymptotes`；triangle2d/3d 的 `circumcircle`/`right_angle`；conic 的
        `show_aux`/`show_focal_radii`；sphere 的 `r`/`center`，以及 three.js 场景
        `solid.solids[].radius/center`。前端静态展示只用预先渲染的 frames
        （data URI），剥离这些键不影响本帧 SVG。
        只改拷贝，不动原始 plan/figure（copy-on-write）。
        """
        safe = dict(payload or {})
        fp = safe.get("figure_params")
        if not isinstance(fp, dict):
            return safe
        fp = dict(fp)
        for key in (
            "points",
            "roots",
            "extrema",
            "solutions",
            "answers",
            "truth",
            "final_answer",
        ):
            fp.pop(key, None)
        fig_type = str(fp.get("type") or "")
        inner = fp.get("params")
        if isinstance(inner, dict):
            inner = dict(inner)
            for key in ("points", "roots", "extrema", "solutions", "answers", "labels", "truth"):
                inner.pop(key, None)
            if fig_type == "function":
                # 帧 1 只画坐标系与曲线；渐近线是第二帧才揭示的答案性要素。
                inner.pop("asymptotes", None)
            elif fig_type in ("triangle2d", "triangle3d"):
                inner.pop("circumcircle", None)
                inner.pop("right_angle", None)
            elif fig_type == "conic":
                inner.pop("show_aux", None)
                inner.pop("show_focal_radii", None)
            elif fig_type == "sphere":
                # 球半径/球心是外接球题的答案数值；内接几何体边长是题干已知信息。
                inner.pop("r", None)
                inner.pop("center", None)
                nested = inner.get("solid")
                if isinstance(nested, dict):
                    nested = dict(nested)
                    nested_params = nested.get("params")
                    if isinstance(nested_params, dict):
                        nested_params = dict(nested_params)
                        nested_params.pop("r", None)
                        nested_params.pop("center", None)
                        nested["params"] = nested_params
                    inner["solid"] = nested
            fp["params"] = inner
        # N6 可拖动 3D 场景：球心/半径是答案性数值，预览不下发；多面体顶点保留。
        solid = safe.get("solid")
        if isinstance(solid, dict):
            solid = dict(solid)
            solids = solid.get("solids")
            if isinstance(solids, list):
                cleaned = []
                for item in solids:
                    if isinstance(item, dict):
                        item = dict(item)
                        if item.get("kind") == "sphere":
                            item.pop("radius", None)
                            item.pop("center", None)
                    cleaned.append(item)
                solid["solids"] = cleaned
            safe["solid"] = solid
        safe["figure_params"] = fp
        return safe

    async def _figure_events(
        self, session: TutorSession, step_no: int, *, frame_limit: int | None = None
    ) -> AsyncGenerator[dict, None]:
        """发射某一步的 figure 事件：无图/渲染异常/不变量 fatal → 静默跳过（只记日志）。

        frame_limit：最多取前 N 帧（1=只给构图帧防泄题；None=全帧）。
        """
        steps = (session.plan or {}).get("steps") or []
        if not 1 <= step_no <= len(steps):
            return
        fig = steps[step_no - 1].get("figure") if isinstance(steps[step_no - 1], dict) else None
        if not isinstance(fig, dict) or not fig.get("params"):
            return
        try:
            payload = render_figure_frames(
                fig["params"],
                step_no=step_no,
                caption=str(fig.get("caption") or ""),
                frame_limit=frame_limit,
            )
        except Exception as e:  # 图形失败只丢图，绝不阻断讲解流
            logger.warning("socratic.figure_render_failed", step=step_no, error=str(e)[:150])
            return
        # N3 图形合同：原题图 SHA-256 随载荷下发（前端"已核对原题图"徽标依据）
        src_sha = (session.plan or {}).get("problem_source_sha256")
        if src_sha:
            payload["problem_source_sha256"] = str(src_sha)
        # T05 P1：引导预览（frame_limit 有值）只给构图帧，剥离答案点元数据，
        # 防止 points/roots/extrema 提前泄题；全帧回放/已判定步保留完整参数。
        if frame_limit is not None:
            payload = self._strip_figure_answer_metadata(payload)
        yield {"type": "figure", "data": payload}

    def _figure_context_block(self, session: TutorSession, step_no: int) -> str:
        """本步配图时生成注入引导 prompt 的图形上下文块（无图返回空串）。"""
        steps = (session.plan or {}).get("steps") or []
        if not 1 <= step_no <= len(steps):
            return ""
        fig = steps[step_no - 1].get("figure") if isinstance(steps[step_no - 1], dict) else None
        if not isinstance(fig, dict) or not fig.get("params"):
            return ""
        try:
            frames = derive_figure_frames(fig["params"])[:1]  # 引导阶段只展示构图帧
        except Exception as e:
            logger.warning("socratic.figure_derive_failed", step=step_no, error=str(e)[:120])
            return ""
        return prompts.FIGURE_CONTEXT_BLOCK.format(
            figure_desc=str(fig.get("caption") or "数学图形"),
            frames_shown="、".join(fr["label"] for fr in frames),
        )

    def _guide_content(self, content: str, session: TutorSession, step_no: int) -> str:
        """引导 prompt 内容 + 本步图形上下文块（无图则原样返回）。"""
        block = self._figure_context_block(session, step_no)
        return content + block if block else content

    # ========== solver：self-consistency + TIR + 步骤级沙箱验证 ==========

    async def _solve_verified(
        self,
        question: str,
        draft: dict | None,
        ctx: SkillContext,
        *,
        thinking: bool = True,
        image_file_ids: list[str] | None = None,
    ) -> AsyncGenerator[dict, None]:
        """单路流式求解（M2 重构 D2：单路深度推理 + 思考过程实时下发）。

        删除旧架构的：双路并行求解 / 终答 SymPy 等价比对 / 第三次仲裁 / 整轮重试 /
        步骤级验证脚本 / 修复重验——实测（2026-08-11）easy 题 217.8s 且两轮全降级。
        新链路：题库底稿（可选）→ 单路 solver 流式求解（TIR 代码回填保留，
        SymPy 从"裁判"降级为"可选计算器"）→ 契约解析失败反馈重试 → 直接成稿。
        v1.3：正文被 length 截断时断点续写（不再整段重想）；失败原因区分
        llm_unavailable（服务错误）与 solution_incomplete（反复截断/不合契约）。
        """
        yield {
            "type": "status",
            "data": {"stage": "solving", "text": "正在分析题目并求解…"},
        }

        sol: dict | None = None
        calls = 0
        llm_failed = False
        thinking_buf: list[str] = []
        try:
            from app.config import settings as _solve_settings

            solve_thinking = bool(thinking or getattr(_solve_settings, "solver_thinking", False))
        except Exception:  # noqa: BLE001
            solve_thinking = thinking
        async for ev in self._solve_once(question, 0.3, ctx, draft=draft, thinking=solve_thinking):
            if ev["type"] == "_once":
                sol = ev["data"]["sol"]
                calls = ev["data"]["calls"]
                llm_failed = ev["data"]["llm_failed"]
            elif ev["type"] == "_thinking":
                # 迭代15 L1-4：底稿推理不再外发——solver 的推理流含输出契约协商等
                # 内部独白（实测 758 事件/轮，"我们被问到…""契约说…我需要权衡"），
                # 学生看到的是提示词拉扯而非数学思考。模型内部仍深度推理（保质量），
                # 但不流式下发、不持久化到学生可见的 thinking 面板。
                thinking_buf.append(ev["data"]["text"])
                # v3.3 思考模式开关修复：用户显式开启思考模式时，思考流实时下发
                # （前端 messageModel.case 'thinking' 面板现成，此前后端无条件吞掉导致开关形同虚设）
                if thinking and ev["data"].get("text"):
                    yield {"type": "thinking", "data": {"text": ev["data"]["text"]}}
            else:
                yield ev  # TIR 等细粒度状态透传给前端

        if sol is None:
            # v1.3 诚实区分两类失败：流错误/零输出 → 服务不可用；
            # 反复截断/不合契约 → 题目超出单次解答能力（引导用户拆问），不再混为一谈
            reason = "llm_unavailable" if llm_failed else "solution_incomplete"
            yield {
                "type": "_solve_done",
                "data": {"plan": None, "calls": calls, "reason": reason},
            }
            return

        # 难度校准（保留：以步骤数为客观锚点单向向上修正，对抗难度自报失真）
        raw_difficulty = str(sol.get("difficulty") or "medium").lower()
        steps_n = len(sol["steps"])
        calibrated_difficulty = raw_difficulty
        if steps_n >= 12 and raw_difficulty in ("easy", "medium"):
            calibrated_difficulty = "hard"
        elif steps_n >= 8 and raw_difficulty == "easy":
            calibrated_difficulty = "medium"
        if calibrated_difficulty != raw_difficulty:
            logger.info(
                "socratic.difficulty_calibrated",
                raw=raw_difficulty,
                calibrated=calibrated_difficulty,
                steps=steps_n,
            )

        official_answer = (
            str((draft or {}).get("official_answer") or "").strip()
            if isinstance(draft, dict)
            else ""
        )
        reference_consistent = None
        if official_answer:
            from app.skills.socratic_solver.parsing import normalize_for_compare

            reference_consistent = normalize_for_compare(
                str(sol.get("final_answer") or "")
            ) == normalize_for_compare(official_answer)
        plan = {
            "steps": sol["steps"],
            "final_answer": sol["final_answer"],
            "reference_answer": official_answer or None,
            "reference_status": "matched" if official_answer else "unverified",
            "reference_consistent": reference_consistent,
            "difficulty": calibrated_difficulty,
            # verified 语义变化（M2 重构）：单路成稿即采信，诚实记录为 False（未经多路交叉），
            # 供前端"本题由 AI 单路解答"提示与评测口径区分；引导质量靠教学状态机保障
            "verified": False,
            "check_ran": False,
            "draft_source": "kb" if draft else "llm",
            "solve_attempts": calls,
            "consistency": True,  # 单路无交叉比对，记 True（不再有多路不一致概念）
            "tool_calls": sol.get("tool_calls", []),
            "alt_solution": sol.get("alt_solution") or "",
            # 迭代15 L1-4：底稿独白不入学生可见 thinking（保留缓冲便于调试日志，不下发）
            "thinking": "",
            "leak_blocked": 0,
            "recent_attempts": [],
            "step_stats": {},
            "figures_planned": 0,
            # V5 P4 §8.6：超分解标记（21 步微分解不再假装正常；本轮只标记+提示）
            "oversplit": steps_n > policy.step_cap_for(calibrated_difficulty),
            "oversplit_steps": steps_n,
        }

        # F13：图形规划（主题门控）。planner 失败静默降级为纯文字讲解，
        # 绝不阻塞求解主链路；图形参数随 plan.steps 持久化。
        if should_plan_figures(question):
            figure_items = await self._plan_figures(
                question, plan["steps"], ctx, image_file_ids=image_file_ids or []
            )
            if figure_items:
                merge_figures_into_plan(plan["steps"], figure_items)
                plan["figures_planned"] = len(figure_items)
            logger.info(
                "socratic.figures_planned",
                planned=plan["figures_planned"],
                topic_hit=True,
            )
        else:
            logger.info("socratic.figures_planned", planned=0, topic_hit=False)
        yield {
            "type": "_solve_done",
            "data": {"plan": plan, "calls": calls, "reason": ""},
        }

    async def _solve_once(
        self,
        question: str,
        temperature: float,
        ctx: SkillContext,
        *,
        draft: dict | None = None,
        initial_feedback: str | None = None,
        thinking: bool = True,
    ) -> AsyncGenerator[dict, None]:
        """单路流式求解（M2 重构）：LLM 流式生成，thinking 片段实时下发（_thinking 事件），
        TIR 代码回填保留（SymPy 作"计算器"而非"裁判"）。结果经 _once 事件传出。

        v1.3 截断续写与思考闩锁：finish_reason=length 且正文非空 → 以 assistant 部分回复
        + CONTINUATION_PROMPT 续写（关思考，最多 _SOLVE_MAX_CONTINUATIONS 次）；思考吃光预算
        导致正文为空 → 闩锁关闭思考重试，本次求解内不再重开（含解析反馈重试）。

        data: {"sol": {steps, final_answer, difficulty, alt_solution, tool_calls} | None,
               "calls": int, "llm_failed": bool}
        """
        calls = 0
        tool_calls: list[dict] = []
        draft_block = ""
        if draft:
            draft_block = prompts.DRAFT_BLOCK.format(
                source=draft["source"], draft_content=draft["content"]
            )

        feedback = initial_feedback
        # v1.3 思考闩锁：一旦思考吃光预算导致正文为空，本次求解全程闩锁关闭思考——
        # 杜绝旧策略"解析失败重试又开思考→再吃光→再空转"（实测 17 分三问证明题
        # 两次 106~117s 全量重思考 + 两次 45~47s 直解截断，5 分 17 秒 4 次调用零产出）。
        thinking_on = thinking
        for _ in range(_PARSE_RETRIES + 1):
            if feedback:
                user_text = prompts.SOLVER_USER_RETRY.format(question=question, feedback=feedback)
            else:
                user_text = prompts.SOLVER_USER.format(question=question, draft_block=draft_block)
            messages = [
                {"role": "system", "content": prompts.SOLVER_SYSTEM},
                {"role": "user", "content": user_text},
            ]

            # v1.3 预算策略：思考开 6000 / 思考关 4000；正文被 length 截断时做
            # 断点续写（assistant 已写部分 + 续写指令，最多 _SOLVE_MAX_CONTINUATIONS 次，
            # 有效正文上限 ≈16k）——替代旧策略"截断即整段重想"。
            token_budget = _SOLVE_THINKING_BUDGET if thinking_on else _SOLVE_DIRECT_BUDGET
            tir_round = 0
            no_content_retry = False
            while True:
                raw_parts: list[str] = []
                stream_failed = False
                finish_reason = "stop"
                try:
                    async for event in ctx.llm.chat_stream(
                        messages,
                        temperature=temperature,
                        max_tokens=token_budget,
                        thinking=thinking_on,
                        request_id=ctx.request_id,
                        scene="socratic_solver",
                        emit_thinking=thinking_on,
                    ):
                        if "token" in event:
                            raw_parts.append(event["token"])
                        elif "thinking" in event:
                            yield {"type": "_thinking", "data": {"text": event["thinking"]}}
                        elif "_finish" in event:
                            finish_reason = event["_finish"]
                        elif "_error" in event:
                            raise RuntimeError(event["_error"].get("message", "stream error"))
                except Exception as e:
                    logger.warning("socratic.solve_stream_failed", error=str(e)[:200])
                    stream_failed = True

                calls += 1
                if stream_failed:
                    yield {
                        "type": "_once",
                        "data": {"sol": None, "calls": calls, "llm_failed": True},
                    }
                    return

                raw = "".join(raw_parts).strip()

                if not raw:
                    if thinking_on and not no_content_retry:
                        # 正文被思考吃光（finish_reason=length 截断为空）→ 闩锁关思考重试
                        no_content_retry = True
                        thinking_on = False
                        token_budget = _SOLVE_DIRECT_BUDGET
                        logger.warning(
                            "socratic.solve_no_content_retry",
                            hint="thinking 消耗全部 token 预算，关闭思考重试（本次求解不再开启）",
                        )
                        yield {
                            "type": "status",
                            "data": {
                                "stage": "solving",
                                "text": "这道题比较复杂，换个更直接的方式继续解…",
                            },
                        }
                        continue
                    # 直解也零输出 → 视为模型不可用
                    yield {
                        "type": "_once",
                        "data": {"sol": None, "calls": calls, "llm_failed": True},
                    }
                    return

                # v1.3 截断续写：正文非空但被 length 截断 → 带上已写部分续写，而非从零重想。
                # 续写一律关思考（本段思考已发生），直到 finish≠length 或续写次数用尽。
                continuations = 0
                while finish_reason == "length" and continuations < _SOLVE_MAX_CONTINUATIONS:
                    continuations += 1
                    yield {
                        "type": "status",
                        "data": {"stage": "solving", "text": "解答篇幅较长，正在续写…"},
                    }
                    cont_parts: list[str] = []
                    cont_failed = False
                    cont_messages = [
                        *messages,
                        {"role": "assistant", "content": raw},
                        {"role": "user", "content": prompts.CONTINUATION_PROMPT},
                    ]
                    try:
                        async for event in ctx.llm.chat_stream(
                            cont_messages,
                            temperature=temperature,
                            max_tokens=_SOLVE_CONTINUATION_BUDGET,
                            thinking=False,
                            request_id=ctx.request_id,
                            scene="socratic_solver",
                        ):
                            if "token" in event:
                                cont_parts.append(event["token"])
                            elif "_finish" in event:
                                finish_reason = event["_finish"]
                            elif "_error" in event:
                                raise RuntimeError(event["_error"].get("message", "stream error"))
                    except Exception as e:
                        logger.warning("socratic.solve_stream_failed", error=str(e)[:200])
                        cont_failed = True
                    calls += 1
                    if cont_failed:
                        yield {
                            "type": "_once",
                            "data": {"sol": None, "calls": calls, "llm_failed": True},
                        }
                        return
                    chunk = "".join(cont_parts).strip()
                    if not chunk:
                        break  # 续写零产出，别再空转（交给下方契约解析/反馈重试）
                    raw = f"{raw}\n{chunk}"
                    logger.info("socratic.solve_continuation", round=continuations, chars=len(raw))

                blocks = extract_code_blocks(raw)
                if blocks and tir_round < _TIR_MAX_ROUNDS:
                    # TIR：执行代码块，回填真实计算结果续解
                    tir_round += 1
                    yield {
                        "type": "status",
                        "data": {"stage": "verify_compute", "text": "正在用程序验证关键计算…"},
                    }
                    results_text: list[str] = []
                    for i, code in enumerate(blocks[:_TIR_MAX_BLOCKS], start=1):
                        r = await run_sandbox(code, timeout_ms=_TIR_BLOCK_TIMEOUT_MS)
                        tool_calls.append({"code": code[:200], "exec_status": r["exec_status"]})
                        out = (
                            r["stdout"]
                            if r["exec_status"] == "pass"
                            else (r["error"] or "执行失败")
                        )
                        results_text.append(
                            f"代码块 {i}（状态：{r['exec_status']}）：\n{out[:800]}"
                        )
                    messages = [
                        *messages,
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": prompts.TIR_FEEDBACK.format(
                                results="\n\n".join(results_text)
                            ),
                        },
                    ]
                    continue

                # 无代码块（或 TIR 轮次用尽）→ 校验输出契约
                steps, final_answer, difficulty, alt_solution, error = parse_solver_output(raw)
                if error is None:
                    if blocks:
                        logger.info("socratic.final_code_stripped", blocks=len(blocks))
                    sol = {
                        "steps": steps,
                        "final_answer": final_answer,
                        "difficulty": difficulty,
                        "alt_solution": alt_solution,
                        "tool_calls": tool_calls,
                    }
                    yield {
                        "type": "_once",
                        "data": {"sol": sol, "calls": calls, "llm_failed": False},
                    }
                    return

                logger.info("socratic.solve_parse_retry", error=error[:120])
                feedback = error
                break  # 跳出 TIR 循环，进入下一次解析重试

        yield {"type": "_once", "data": {"sol": None, "calls": calls, "llm_failed": False}}

    # _reconcile / _verify_steps / _repair_solution / _equivalent 已随 M2 重构删除
    # （D1：SymPy 从"事后裁判"降级为"可选计算器"，多路交叉验证不再作为在线链路门槛）

    @staticmethod
    def _is_textual(answer: str) -> bool:
        """含中文的终答视为文本型（证明题/论述题），判答快速通道跳过 SymPy 比对"""
        return bool(_TEXTUAL_ANSWER_RE.search(answer or ""))

    @staticmethod
    def _is_challenge(message: str) -> bool:
        """短消息质疑/追问识别（确定性 clarification 短路用）"""
        msg = (message or "").strip()
        return bool(msg) and len(msg) <= _CHALLENGE_MAX_LEN and bool(_CHALLENGE_RE.search(msg))

    @staticmethod
    def _looks_like_new_problem(message: str) -> bool:
        """new_problem 判定的硬证据门槛：显式换题意图词，或带完整题干特征且足够长。

        思路选项描述（"建立空间直角坐标系…""用几何法证明…"）两者皆不满足，会被
        _on_attempt 的 new_problem 硬闸降级为 partial 继续引导。
        """
        msg = (message or "").strip()
        if not msg:
            return False
        if re.search(r"改做|换道题|换一?道|另一道|再来一题|做这题|新题", msg):
            return True
        if len(msg) < 30:
            return False
        return bool(re.search(r"已知|如图|求证|证明：|证明:|求：|求下列|若[a-zA-Z]", msg))

    @staticmethod
    def _norm_reply(text: str) -> str:
        """回复文本归一化（去空白与标点），反重复查重用"""
        return re.sub(r"[\s，。！？；：、,.!?;:～~“”\"'（）()【】\[\]]+", "", text or "")

    @staticmethod
    def _off_topic_variant(streak: int) -> str:
        """连续跑题时的确定性轮换拉回文案（逐级更具体，绝不连续重复）"""
        variants = prompts.OFF_TOPIC_REANCHOR_VARIANTS
        return variants[(max(int(streak), 1) - 1) % len(variants)]

    def _set_plan_key(self, session: TutorSession, key: str, value: Any) -> None:
        plan = dict(session.plan or {})
        plan[key] = value
        session.plan = plan

    async def _restore_plan_runtime(
        self, session: TutorSession, ctx: SkillContext, snapshot_plan: dict
    ) -> None:
        """regenerate 收尾：只恢复运行键，保留 DB 当前 solve 键（steps 等）。

        regenerate 快照在请求开始时抓取；若后台求解在请求期间完成写回，整列
        恢复快照会把 steps 覆盖回空。这里用 JSONB 运行键合并，随后把 ORM plan
        标记为已提交，commit 只写被恢复的其它列。
        """
        from sqlalchemy.orm.attributes import set_committed_value

        payload = {k: snapshot_plan.get(k) for k in RUNTIME_PLAN_KEYS if k in snapshot_plan}
        try:
            with ctx.db.no_autoflush:
                await self._write_plan_merge(ctx.db, str(session.id), payload)
            set_committed_value(session, "plan", snapshot_plan)
            await ctx.db.commit()
            with contextlib.suppress(Exception):
                await ctx.db.refresh(session)
        except Exception as e:  # noqa: BLE001
            logger.warning("socratic.regenerate_restore_failed", error=str(e)[:150])
            with contextlib.suppress(Exception):
                await ctx.db.rollback()

    async def _commit_plan_safely(self, session: TutorSession, ctx: SkillContext) -> None:
        """提交本轮：求解未完成时只用 JSONB 原子合并运行键，绝不整列写 plan。

        - 求解期间 DB plan 的 solve 键（steps/final_answer/solve_pending/…）由
          后台 `_write_plan_merge` 拥有；本轮若整列提交旧 plan 会覆盖 steps。
        - 这里只 `plan = plan || runtime_payload`（RUNTIME_PLAN_KEYS），后台的
          solve 键原样保留；随后把 ORM plan 标记为已提交，避免 commit 再整列写。
        - 提交后 refresh，让本请求后续代码看到已合并的 steps（若有）。
        """
        plan = session.plan or {}
        if plan.get("solve_pending"):
            from sqlalchemy.orm.attributes import set_committed_value

            payload = {k: plan.get(k) for k in RUNTIME_PLAN_KEYS if k in plan}
            try:
                # no_autoflush：不能让本事务先把旧 plan flush 出去（那会覆盖 steps）
                with ctx.db.no_autoflush:
                    await self._write_plan_merge(ctx.db, str(session.id), payload)
                set_committed_value(session, "plan", plan)
                await ctx.db.commit()
            finally:
                with contextlib.suppress(Exception):
                    await ctx.db.refresh(session)
        else:
            # F5：本轮不再整列写 plan。所有顶层键走一条 JSONB 原子合并；g4_problem
            # 的同 revision 后台标注由 SQL 在执行时保留（`_merge_plan_json`），
            # 因此不会出现「Python 预读被 begin_nested 的 flush 干扰」的竞态。
            # 合并后必须把 ORM plan 标记为已提交：否则 commit 会整列回写内存里
            # tag-less 的 plan，把刚保留的标注再擦掉。
            plan = session.plan or {}
            # no_autoflush：不能让本事务先把内存 plan flush 出去（那会覆盖标注）。
            with ctx.db.no_autoflush:
                await self._merge_plan_json(ctx.db, str(session.id), plan)
            self._set_plan_committed(session, plan)
            await ctx.db.commit()
            with contextlib.suppress(Exception):
                await ctx.db.refresh(session)

    @staticmethod
    def _touch_plan(session: TutorSession) -> None:
        """触发 plan JSONB 列的变更检测（SQLAlchemy 不追踪 dict 原地修改，且浅拷贝
        与旧值 == 相等仍不算变化——必须 flag_modified 无条件标记 dirty；
        policy 层对 plan/steps 的原地写入必须经此才会持久化）"""
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(session, "plan")

    def _last_tutor_question(self, session: TutorSession) -> str:
        """老师最近一句学生可见的话（判答上下文/反重复查重用）"""
        msgs = (session.plan or {}).get("recent_tutor_msgs") or []
        return str(msgs[-1]) if msgs else ""

    def _record_tutor_msg(self, session: TutorSession, text: str) -> None:
        """记录老师学生可见发言（环形缓冲 4 条，V2 扩容：判答上下文 + 反复读闸门的
        查重窗口覆盖最近两轮完整交互），供判答上下文与反重复闸门使用"""
        t = (text or "").strip()
        if not t:
            return
        plan = dict(session.plan or {})
        msgs = list(plan.get("recent_tutor_msgs") or [])
        msgs.append(t[:180])
        plan["recent_tutor_msgs"] = msgs[-_MAX_RECENT_TUTOR_MSGS:]
        session.plan = plan

    # ========== judge ==========

    # 快速通道变量门槛的函数名白名单（C-P2-13）
    _JUDGE_FN_TOKENS = frozenset(
        {
            "sin",
            "cos",
            "tan",
            "cot",
            "sec",
            "csc",
            "log",
            "ln",
            "exp",
            "sqrt",
            "pi",
            "arcsin",
            "arccos",
            "arctan",
        }
    )

    async def _judge(
        self, session: TutorSession, step: dict, message: str, ctx: SkillContext
    ) -> tuple[str, dict]:
        """判答（V2 错因假设诊断器，DESIGN §3.3）：sympy 快速通道优先，短消息质疑
        确定性短路，否则 LLM JSON 判答（带本步历史作答 + 老师上一问 + 全题步骤链 +
        学生薄弱点上下文）；sympy/质疑/宽容判定/自洽性纪律全部保留。
        V3（B3）：sympy 快速通道抽为 mathcheck.judge_fastpath 公共函数（KEEP 语义
        函数级搬移，assemble/cloze 判定共用同一语义）。"""
        eq = await mathcheck.judge_fastpath(
            message, step.get("assertion", ""), equivalence_fn=check_equivalence
        )
        if eq is True:
            return "correct", {
                "verdict": "correct",
                "misconception": None,
                "feedback_hint": None,
                "via": "sympy",
            }

        # 确定性短路：短消息质疑/追问不走 LLM 判答（防"难道不对吗"被误判 off_topic
        # 后复读固定话术——2026-08 截图事故防复发）。带数学式的猜测已在上方快照通道处理。
        if self._is_challenge(message):
            logger.info("socratic.judge_challenge_rule", message=message[:40])
            return "clarification", {
                "verdict": "clarification",
                "misconception": None,
                "feedback_hint": None,
                "via": "rule_challenge",
            }

        tutor_block = ""
        last_tutor_msg = self._last_tutor_question(session)
        if last_tutor_msg:
            tutor_block = (
                "【老师上一句对学生说的话（学生的作答大概率是对这句话的回应）】\n"
                f"{last_tutor_msg}\n"
            )
        # V2（DESIGN §3.3.4）：判答上下文扩展——全题已完成步骤的断言链（前情提要），
        # 让「他在哪个前置概念断了」有判断依据
        chain_lines = "\n".join(
            f"- 第{i}步：{s.get('assertion', '')[:80]}"
            for i, s in enumerate((session.plan or {}).get("steps") or [], start=1)
            if i < session.current_step
        )
        chain_block = (
            prompts.STEP_CHAIN_BLOCK.format(chain_lines=chain_lines) if chain_lines else ""
        )
        teaching = await self._teaching_context(session, step, ctx)
        teaching_block = (
            prompts.TEACHING_CONTEXT_BLOCK.format(teaching=teaching) if teaching else ""
        )
        try:
            # G5（DESIGN §3.3.7）：判答硬超时——judge 调用是每轮响应的串行前缀，
            # 无超时会直接叠加 LLM 延迟；超时回落 partial（现状追问文案）
            raw = await asyncio.wait_for(
                self._chat(
                    ctx,
                    [
                        {"role": "system", "content": prompts.JUDGE_SYSTEM},
                        {
                            "role": "user",
                            "content": prompts.JUDGE_USER.format(
                                question=session.question_text,
                                assertion=step["assertion"],
                                reason=step["reason"],
                                chain_block=chain_block,
                                attempts_history=self._attempts_block(session),
                                teaching_block=teaching_block,
                                tutor_block=tutor_block,
                                interaction_block="",
                                student_answer=message,
                            ),
                        },
                    ],
                    temperature=0.1,
                    max_tokens=_JUDGE_MAX_TOKENS,
                    thinking=False,
                    scene="socratic_judge",
                ),
                timeout=_JUDGE_TIMEOUT_S,
            )
        except TimeoutError:
            logger.warning(
                "socratic.judge_timeout",
                session_id=str(session.id),
                timeout=_JUDGE_TIMEOUT_S,
            )
            return "partial", {
                "verdict": "partial",
                "misconception": None,
                "feedback_hint": None,
                "via": "judge_timeout",
            }
        return self._parse_judge(raw)

    def _parse_judge(self, raw: str | None) -> tuple[str, dict]:
        """解析 judge JSON；任何异常 → partial（同级追问澄清，安全降级）。

        V2（DESIGN §6.5.5）：error_move/evidence_quote/probe_question/uptake/
        hypothesis_kp 新字段缺失 → None → 走现状文案路径（向后兼容）。
        """
        fallback = {"verdict": "partial", "misconception": None, "feedback_hint": None}
        if not raw:
            return "partial", fallback
        data: Any = None
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if match:
                try:
                    data = json.loads(match.group(0))
                except (json.JSONDecodeError, TypeError):
                    data = None
        if not isinstance(data, dict):
            return "partial", fallback
        verdict = data.get("verdict")
        if verdict not in _VERDICTS:
            verdict = "partial"
        misconception = data.get("misconception")
        if misconception not in _MISCONCEPTIONS:
            misconception = None
        uptake = data.get("uptake")
        if uptake not in {"absorbed", "not_absorbed", "unclear"}:
            uptake = None
        return verdict, {
            "verdict": verdict,
            "misconception": misconception,
            "feedback_hint": data.get("feedback_hint"),
            # V2 新字段（缺失 → None 回落现状行为）
            "error_move": _clean_judge_str(data.get("error_move")),
            "evidence_quote": _clean_judge_str(data.get("evidence_quote")),
            "probe_question": _clean_judge_str(data.get("probe_question")),
            "uptake": uptake,
            "hypothesis_kp": _clean_judge_str(data.get("hypothesis_kp")),
        }

    # ========== 学生可见文本生成（真流式 + 逐句防泄题） ==========

    async def _stream_student_text(
        self,
        ctx: SkillContext,
        session: TutorSession,
        *,
        messages: list[dict],
        fallback: str,
        scene: str,
        temperature: float = 0.7,
        max_tokens: int = 500,
        extra_note: str = "",
    ) -> AsyncGenerator[dict, None]:
        """生成发给学生看的文本：真流式逐句下发，统一输出审查管道（G7，DESIGN §3.7）——
        确定性检查器：①滑窗泄题（find_leak）②首句复读（_norm_reply 判等 vs 环形 4 条）
        ③模板腔（TEMPLATE_OPENERS 首句词表 + 连续两轮同词开头）→ 命中即中断流 →
        严指令重生成 1 次（有界）→ 仍命中走确定性兜底（fallback 文本/已发干净句则止发）；
        三类命中同构计数（leak_blocked / repetition_blocked / template_blocked）进
        meta.socratic 遥测——「机械感是否消除」以计数验收，不凭手感。

        泄露处理：中断流 → 严指令重生成一次（非流式）→ 仍泄露 → 零泄露兜底模板
        （若此前已发出过干净句子，则不再追加兜底模板，直接止发）。
        复读闸门：首句即复读视为整段复读（整段重复时第一句必重复）。
        fail-open：部分句重复不拦（非复读形态）。
        """
        if extra_note:
            messages = [
                *messages[:-1],
                {**messages[-1], "content": messages[-1]["content"] + extra_note},
            ]

        # 复读查重窗口：最近老师话语（本轮自身尚未入窗口）
        recent_msgs = list((session.plan or {}).get("recent_tutor_msgs") or [])
        recent_norms = [self._norm_reply(m) for m in recent_msgs]

        def _duplicated(s: str) -> bool:
            n = self._norm_reply(s)
            return bool(n) and any(n == r for r in recent_norms)

        buffer = ""
        prev_sentence = ""
        collected: list[str] = []
        emitted_any = False
        leaked = False
        duplicated = False
        templated = False

        try:
            async for event in ctx.llm.chat_stream(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                thinking=False,
                request_id=ctx.request_id,
                scene=scene,
            ):
                if "token" in event:
                    buffer += event["token"]
                    collected.append(event["token"])
                    sentences, buffer = _pop_complete_sentences(buffer)
                    # 长缓冲无句读 → 强制 flush 防卡顿
                    if not sentences and len(buffer) >= _SENTENCE_FLUSH_CHARS:
                        sentences, buffer = [buffer], ""
                    for sentence in sentences:
                        if find_leak(prev_sentence + sentence, session.plan, session.current_step):
                            leaked = True
                            break
                        if not emitted_any and _duplicated(sentence):
                            # 首句即复读 → 整段大概率复读：中断走严指令重生成
                            duplicated = True
                            break
                        if not emitted_any and self._template_hit(sentence, recent_msgs):
                            # 首句模板腔/同词开头：中断走严指令重生成（G7）
                            templated = True
                            break
                        yield {"type": "token", "data": {"text": sentence}}
                        prev_sentence = sentence
                        emitted_any = True
                    if leaked or duplicated or templated:
                        break
                elif "_error" in event:
                    raise RuntimeError(event["_error"].get("message", "stream error"))
        except Exception as e:
            logger.warning("socratic.stream_failed", scene=scene, error=str(e)[:200])
            # 流异常：已发干净句子则止；未发则兜底
            if not emitted_any:
                yield {"type": "token", "data": {"text": fallback}}
            else:
                self._record_tutor_msg(session, "".join(collected))
            return

        # 收尾：残余缓冲检查后下发（复读/模板腔中断时残余缓冲丢弃）
        if not leaked and not duplicated and not templated and buffer.strip():
            if find_leak(prev_sentence + buffer, session.plan, session.current_step):
                leaked = True
            else:
                yield {"type": "token", "data": {"text": buffer}}
                emitted_any = True

        if not leaked and not duplicated and not templated:
            if emitted_any:
                # 记录本次老师发言（判答上下文 + 反重复查重的数据源）
                self._record_tutor_msg(session, "".join(collected))
            else:
                yield {"type": "token", "data": {"text": fallback}}
            return

        if leaked:
            # ===== 泄露拦截：严指令重生成一次 =====
            strict_note = prompts.REGEN_STRICT_NOTE
            logger.info("socratic.leak_blocked", session_id=str(session.id), scene=scene, retry=1)
            self._inc_leak_blocked(session)
        else:
            if duplicated:
                # ===== 复读拦截：带禁令重生成一次（DESIGN §3.6，G7 计数） =====
                strict_note = prompts.DEDUP_STRICT_NOTE
                self._inc_plan_counter(session, "repetition_blocked")
                logger.info(
                    "socratic.dedup_blocked",
                    session_id=str(session.id),
                    scene=scene,
                    retry=1,
                    total=int((session.plan or {}).get("repetition_blocked") or 0),
                )
            else:
                # ===== 模板腔拦截：严指令重生成一次（G7） =====
                strict_note = prompts.TEMPLATE_STRICT_NOTE
                self._inc_plan_counter(session, "template_blocked")
                logger.info(
                    "socratic.template_blocked",
                    session_id=str(session.id),
                    scene=scene,
                    retry=1,
                    total=int((session.plan or {}).get("template_blocked") or 0),
                )
        full_text = "".join(collected)
        regen = await self._chat(
            ctx,
            [
                *messages,
                {"role": "assistant", "content": full_text},
                {"role": "user", "content": strict_note},
            ],
            temperature=0.4,
            max_tokens=max_tokens,
            thinking=False,
            scene=scene,
        )
        # 疑似 JSON / 空文本的 regen 不可下发（off_topic 分支同款防御；
        # Mock/异常模型可能回 "{}"）；regen 需同时过泄题 + 复读 + 模板腔三闸
        regen_ok = (
            bool(regen)
            and not regen.strip().startswith("{")
            and not find_leak(regen, session.plan, session.current_step)
        )
        if regen_ok and duplicated and not emitted_any:
            # 复读重生成结果还要过复读查重
            regen_ok = not _duplicated(regen)
        if regen_ok and templated:
            # 模板腔重生成结果还要过模板腔检查（对最新窗口）
            regen_ok = self._template_hit(regen, recent_msgs) is None
        if regen_ok:
            # 重生成干净：整段已检，按句下发
            sentences, remainder = _pop_complete_sentences(regen)
            for sentence in sentences:
                yield {"type": "token", "data": {"text": sentence}}
            if remainder.strip():
                yield {"type": "token", "data": {"text": remainder}}
            self._record_tutor_msg(session, regen)
            return

        if regen and leaked:
            self._inc_leak_blocked(session)
            logger.info("socratic.leak_blocked", session_id=str(session.id), scene=scene, retry=2)
        if not emitted_any:
            # 确定性兜底（G7「仍命中走确定性轮换兜底」）：fallback 文本不经 LLM、零泄题，
            # 且不重复计数（拦截计数在首次命中时已记）
            yield {"type": "token", "data": {"text": fallback}}
        # 已发过干净句子的场景：止发即可，不追加兜底模板

    async def _stream_summary(
        self, session: TutorSession, *, outcome: str, ctx: SkillContext
    ) -> AsyncGenerator[dict, None]:
        """完成/揭示总结：真流式直接下发（学生已解出或已选择查看，无泄题风险）。
        V2：收敛轮学生的自我解释注入总结 prompt（DESIGN §3.2 S4）。"""
        plan = session.plan
        steps_text = "\n".join(
            f"第{i}步：{s['assertion']}（{s.get('reason') or '—'}）"
            for i, s in enumerate(plan.get("steps") or [], start=1)
        )
        outcome_desc = (
            "通过自己的努力"
            if outcome in ("independent", "guided")
            else "选择查看完整解答，现在对照解答"
        )
        independent_note = (
            "（他全程零提示零求答独立完成，请特别肯定这一点）" if outcome == "independent" else ""
        )
        self_explanation = str((plan or {}).get("self_explanation") or "").strip()
        student_reflection = (
            prompts.STUDENT_REFLECTION_BLOCK.format(self_explanation=self_explanation[:300])
            if self_explanation
            else ""
        )
        # §5.2 总结个性化：本会话 hint_stats + 错因分布（空会话 → 空块不注记）
        hint_stats = self._hint_stats(session)
        misconceptions = self._misconception_distribution(plan or {})
        stats_block = ""
        if hint_stats.get("total") or misconceptions:
            hint_desc = (
                "、".join(
                    f"{prompts.LEVEL_NAMES_ZH.get(k, k)}×{v}"
                    for k, v in (
                        ("point", hint_stats.get("point") or 0),
                        ("teach", hint_stats.get("teach") or 0),
                        ("bottom_out", hint_stats.get("bottom_out") or 0),
                    )
                    if v
                )
                or "无"
            )
            if hint_stats.get("answer_requests"):
                hint_desc += f"、求看答案×{hint_stats['answer_requests']}"
            misc_desc = (
                "、".join(
                    f"{prompts.MISCONCEPTION_NAMES_ZH.get(k, k)}×{v}"
                    for k, v in misconceptions.items()
                    if k != "null" and v
                )
                or "无"
            )
            stats_block = prompts.SESSION_STATS_BLOCK.format(
                hint_stats=hint_desc, misconceptions=misc_desc
            )
        messages = [
            {
                "role": "user",
                "content": prompts.COMPLETE_SUMMARY.format(
                    outcome_desc=outcome_desc,
                    question=session.question_text,
                    solution_text=steps_text or "（无步骤）",
                    final_answer=plan.get("final_answer") or "（见推导）",
                    independent_note=independent_note,
                    student_reflection=student_reflection,
                    session_stats_block=stats_block,
                ),
            }
        ]
        emitted = False
        try:
            async for event in ctx.llm.chat_stream(
                messages,
                temperature=0.6,
                max_tokens=500,
                thinking=False,
                request_id=ctx.request_id,
                scene="socratic_summary",
            ):
                if "token" in event:
                    emitted = True
                    yield {"type": "token", "data": {"text": event["token"]}}
                elif "_error" in event:
                    raise RuntimeError(event["_error"].get("message", "stream error"))
        except Exception as e:
            logger.warning("socratic.summary_failed", error=str(e)[:200])
        if not emitted:
            yield {
                "type": "token",
                "data": {
                    "text": "这道题我们就走完了。回头找一道类似的题练一练，把这个考点彻底拿下。"
                },
            }
        # F13：总结/揭示时按步骤顺序展示全部图形（完整帧——学生已拿到完整解答，无泄题约束）
        for step_no in range(1, len((session.plan or {}).get("steps") or []) + 1):
            async for event in self._figure_events(session, step_no, frame_limit=None):
                yield event

    # ========== LLM 调用封装 ==========

    async def _chat(
        self,
        ctx: SkillContext,
        messages: list[dict],
        *,
        temperature: float,
        max_tokens: int,
        thinking: bool,
        scene: str,
    ) -> str | None:
        try:
            result = await ctx.llm.chat(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                thinking=thinking,
                request_id=ctx.request_id,
                scene=scene,
            )
            return (result.get("content") or "").strip() or None
        except Exception as e:
            logger.warning("socratic.llm_failed", scene=scene, error=str(e)[:200])
            return None

    def _material_chat(self, ctx: SkillContext):
        """ix_materials 物料 chat_fn 适配器（B4 契约：chat_fn(messages, *,
        temperature, max_tokens, thinking, scene)）——直接传 self._chat 会因
        缺 ctx 位置参数 TypeError，被 _chat_json except 吞掉后所有 LLM 物料
        （portrait/干扰卡/route_commit/errorhunt 卡壳/selfex/transfer mods）
        静默降级。此适配器绑定 ctx 后按物料契约转发。"""

        async def _fn(
            messages: list[dict],
            *,
            temperature: float,
            max_tokens: int,
            thinking: bool,
            scene: str,
        ) -> str | None:
            return await self._chat(
                ctx,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                thinking=thinking,
                scene=scene,
            )

        return _fn

    # ========== 每步思路选项（对话内点选，避免学生空手打字） ==========

    # 与 smart_quiz v1.11 同源的转义腐蚀防护：\f \b \t \r 是合法 JSON 转义，
    # 但在数学 JSON 里它们几乎一定是模型单反斜杠 LaTeX（\frac \tan \nu…）漏转义，
    # strict loads 会静默产出 \x0c 等控制符（真机实锤：选项渲染成换页符+"rac{b}{2a}"）
    _STEP_ESCAPE_CORRUPT = ("\x08", "\x09", "\x0c", "\x0d")
    _STEP_ESCAPE_FIX_RE = re.compile(r"\\\\|\\(?=[a-zA-Z][a-zA-Z])|\\(?![\\/bfnrtu\"])")

    # 选项生成的确定性兜底（模型两次都不可用/不合规时）：通用思考方向、零泄题。
    # 目的：学生端"引导选项框一下有一一下没有"——选项必须永远有，宁可给通用方向。
    _FALLBACK_STEP_CHOICES = (
        "先梳理题目的已知条件和要证的结论",
        "回忆这道题涉及的核心定义或定理",
        "尝试画图或代入具体数值找规律",
    )

    @staticmethod
    def _loads_choice_json(raw: str):
        """step_choices JSON 解析：检测控制符腐蚀 → 补全单反斜杠重解析一次。"""

        def corrupt(v) -> bool:
            if isinstance(v, str):
                return any(c in v for c in SocraticSolverExecutor._STEP_ESCAPE_CORRUPT)
            if isinstance(v, dict):
                return any(corrupt(x) for x in v.values())
            if isinstance(v, list):
                return any(corrupt(x) for x in v)
            return False

        fixed = SocraticSolverExecutor._STEP_ESCAPE_FIX_RE.sub(
            lambda m: m.group(0) if len(m.group(0)) == 2 else "\\\\", raw
        )
        for candidate, is_original in ((raw, True), (fixed, False)):
            try:
                data = json.loads(candidate)
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if is_original and corrupt(data):
                continue
            return data
        return None

    @staticmethod
    def _parse_step_choices(raw: str | None) -> list[str]:
        """解析 STEP_CHOICES 的 JSON 数组；任何不合规都返回空列表。

        空列表的统一语义是「本次不下发选项」，调用方据此保持与改造前完全一致的行为。
        """
        if not raw:
            return []
        m = re.search(r"\[.*\]", raw.strip(), re.S)
        if not m:
            return []
        data = SocraticSolverExecutor._loads_choice_json(m.group(0))
        if not isinstance(data, list):
            return []
        out: list[str] = []
        for item in data:
            c = str(item or "").strip()
            # 容忍模型自行加的 "A." / "1、" 之类序号前缀
            c = re.sub(r"^\s*(?:[A-Da-d]|[0-9])[.、．)）:：]\s*", "", c).strip()
            if c and c not in out:
                out.append(c)
        return out[:4]

    async def _step_choices(self, question: str, step: dict, ctx: SkillContext) -> list[str]:
        """为当前步骤生成「下一步思路」候选。

        选项是**思路方向**而非答案，学生点选后作为普通回答进入既有判定链路，
        因此后端判定逻辑无需改动。

        best-effort：任何失败/不足 2 项都返回空列表 → 调用方不下发选项，
        行为与改造前一致，绝不因选项生成失败影响主链路。
        """
        try:
            raw = await self._chat(
                ctx,
                [
                    {
                        "role": "user",
                        "content": prompts.STEP_CHOICES.format(
                            question=(question or "")[:800],
                            assertion=(step or {}).get("assertion", ""),
                            reason=(step or {}).get("reason", ""),
                        ),
                    }
                ],
                temperature=0.4,
                max_tokens=240,
                thinking=False,
                scene="socratic_step_choices",
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("socratic.step_choices_failed", error=str(e)[:120])
            raw = None
        choices = self._parse_step_choices(raw)
        if len(choices) < 2:
            # 一次严格重试（2026-09-14 真机：模型偶发回解释性文字而非 JSON 数组，
            # 导致学生端"引导选项框一下有一一下没有"）；仍失败则走确定性兜底。
            logger.info("socratic.step_choices_retry", got=len(choices))
            try:
                raw2 = await self._chat(
                    ctx,
                    [
                        {
                            "role": "user",
                            "content": (
                                "只输出一个 JSON 数组，不要任何解释、不要 markdown 代码围栏。"
                                "数组内是 3 个「下一步怎么做」的思考方向短语（各 12~24 字，不能含最终答案）："
                                f"题目：{(question or '')[:300]}；本步要得出的结论：{(step or {}).get('assertion', '')[:120]}"
                            ),
                        }
                    ],
                    temperature=0.2,
                    max_tokens=180,
                    thinking=False,
                    scene="socratic_step_choices",
                )
                choices = self._parse_step_choices(raw2)
            except Exception as e:  # noqa: BLE001
                logger.warning("socratic.step_choices_retry_failed", error=str(e)[:120])
        if len(choices) < 2:
            # 确定性兜底：保证学生永远有选项可点（通用方向、零泄题）
            logger.info("socratic.step_choices_fallback", got=len(choices))
            choices = list(self._FALLBACK_STEP_CHOICES)
        return choices

    # ========== 状态与档案小工具 ==========

    async def _get_active_session(self, ctx: SkillContext) -> TutorSession | None:
        result = await ctx.db.execute(
            select(TutorSession)
            .where(
                TutorSession.conversation_id == ctx.conversation_id,
                TutorSession.user_id == ctx.user_id,
                TutorSession.status == STATUS_ACTIVE,
                TutorSession.deleted_at.is_(None),
            )
            .order_by(TutorSession.updated_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _get_session_by_id(self, ctx: SkillContext, session_id: Any) -> TutorSession | None:
        """按 id 取引导会话（regenerate 从原消息 envelope.meta.extra.session_id 恢复）。
        不限制状态机状态——revealed/completed 会话允许幂等重发；越权/跨会话一律 None"""
        try:
            sid = uuid.UUID(str(session_id))
        except (ValueError, AttributeError, TypeError):
            return None
        result = await ctx.db.execute(
            select(TutorSession).where(
                TutorSession.id == sid,
                TutorSession.conversation_id == ctx.conversation_id,
                TutorSession.user_id == ctx.user_id,
                TutorSession.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def _get_latest_session(
        self, ctx: SkillContext, *, include_ended: bool = False
    ) -> TutorSession | None:
        """动作消息粘连用：include_ended=True 时含 revealed/completed（最近更新优先）。
        degraded/abandoned 不算——无已验证 plan 可重发，避免空解答"""
        statuses = (
            [STATUS_ACTIVE, STATUS_REVEALED, STATUS_COMPLETED] if include_ended else [STATUS_ACTIVE]
        )
        result = await ctx.db.execute(
            select(TutorSession)
            .where(
                TutorSession.conversation_id == ctx.conversation_id,
                TutorSession.user_id == ctx.user_id,
                TutorSession.status.in_(statuses),
                TutorSession.deleted_at.is_(None),
            )
            .order_by(TutorSession.updated_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _profile_text(self, ctx: SkillContext) -> str:
        """学生画像（如可得）：年级/水平/薄弱点，失败静默为空。
        v1.2 AI 管家：优先用学情画像卡（含掌握度/错题/节奏），失败回退基础档案。"""
        try:
            # 画像卡（L1 学情聚合，AI 全局知晓）
            try:
                from app.services.learning_profile import get_learning_profile_service

                card_text = (
                    await get_learning_profile_service().build_profile_card_text(
                        ctx.db, ctx.user_id, role=ctx.user_role or "student"
                    )
                ) or ""
                if card_text:
                    return card_text + "（提问深浅可据此调整）"
            except Exception:
                pass
            # 回退：基础档案
            from app.models.user_profile import UserProfile

            result = await ctx.db.execute(
                select(UserProfile).where(UserProfile.user_id == ctx.user_id)
            )
            profile = result.scalar_one_or_none()
            if profile is None:
                return ""
            parts: list[str] = []
            if profile.grade:
                parts.append(f"年级：{profile.grade}")
            if profile.level and profile.level != "unknown":
                parts.append(f"水平：{profile.level}")
            weak = profile.weak_points or []
            if weak:
                parts.append("薄弱点：" + "、".join(str(w) for w in weak[:3]))
            if not parts:
                return ""
            return "【学生画像】" + "；".join(parts) + "（提问深浅可据此调整）"
        except Exception:
            return ""

    def _inc_leak_blocked(self, session: TutorSession) -> None:
        plan = dict(session.plan or {})
        plan["leak_blocked"] = int(plan.get("leak_blocked") or 0) + 1
        session.plan = plan

    def _inc_plan_counter(self, session: TutorSession, key: str) -> None:
        """G7：输出审查计数（repetition_blocked/template_blocked）统一入口。"""
        plan = dict(session.plan or {})
        plan[key] = int(plan.get(key) or 0) + 1
        session.plan = plan

    def _template_hit(self, text: str, recent_msgs: list[str]) -> str | None:
        """G7（DESIGN §3.7 / CONTRACT §4.4.3）：模板腔确定性检查——
        ①首句含模板腔词表词（policy.TEMPLATE_OPENERS，病灶是模板腔开场，正文中段不拦）；
        ②首二字组与上一轮老师话语相同（「连续两轮同词开头」）。
        返回命中描述或 None。"""
        body = (text or "").strip()
        if not body:
            return None
        first_sentence = _SENTENCE_END_RE.match(body)
        head = first_sentence.group(0) if first_sentence else body
        for phrase in policy.TEMPLATE_OPENERS:
            if phrase in head[:16]:
                return f"opener:{phrase}"
        last = (recent_msgs[-1] if recent_msgs else "").strip()
        if last:
            cur_norm = self._norm_reply(body)[:2]
            last_norm = self._norm_reply(last)[:2]
            if cur_norm and cur_norm == last_norm:
                return f"same_head:{cur_norm}"
        return None

    def _record_attempt(self, session: TutorSession, message: str, verdict: str) -> None:
        """记录学生作答历史（plan.recent_attempts 环形缓冲，判答/反馈 prompt 上下文用）"""
        plan = dict(session.plan or {})
        attempts = list(plan.get("recent_attempts") or [])
        attempts.append({"step": session.current_step, "text": message[:200], "verdict": verdict})
        plan["recent_attempts"] = attempts[-_MAX_RECENT_ATTEMPTS:]
        session.plan = plan

    def _attempts_block(self, session: TutorSession) -> str:
        """本步最近作答历史注入块（无则空串）"""
        attempts = [
            a
            for a in (session.plan.get("recent_attempts") or [])
            if a.get("step") == session.current_step
        ]
        if not attempts:
            return ""
        lines = "\n".join(
            f"- 第{i}次：{a['text'][:80]}（判定：{a['verdict']}）"
            for i, a in enumerate(attempts[-3:], start=1)
        )
        return prompts.ATTEMPTS_HISTORY_BLOCK.format(attempts_lines=lines)

    def _bump_step_stat(self, session: TutorSession, key: str) -> None:
        """每步作答/提示计数（plan.step_stats，完成卡"思考轨迹回放"数据源）"""
        plan = dict(session.plan or {})
        stats = dict(plan.get("step_stats") or {})
        entry = dict(stats.get(str(session.current_step)) or {"attempts": 0, "hints": 0})
        entry[key] = int(entry.get(key, 0)) + 1
        stats[str(session.current_step)] = entry
        plan["step_stats"] = stats
        session.plan = plan

    @staticmethod
    def _is_independent(session: TutorSession) -> bool:
        counts = session.hint_counts or {}
        total_hints = sum(int(v or 0) for v in counts.values())
        return total_hints == 0 and session.answer_requests == 0

    @staticmethod
    def _hint_stats(session: TutorSession) -> dict:
        counts = {"point": 0, "teach": 0, "bottom_out": 0}
        counts.update({k: int(v or 0) for k, v in (session.hint_counts or {}).items()})
        return {
            **counts,
            "total": sum(counts.values()),
            "answer_requests": session.answer_requests,
            "leak_blocked": int((session.plan or {}).get("leak_blocked") or 0),
        }

    async def _mastery_delta(self, session: TutorSession, ctx: SkillContext) -> list[dict]:
        """V2（DESIGN §6.2 完成卡扩展）：掌握度增量 [{kp_code, kp_name, before, after}]。
        before 取 plan.mastery_baseline（S0 记录——MasterySnapshot 同日覆盖使会话末
        现查只能得到 after）；after 现查 mastery_records。查询失败返回 []（fail-open）。"""
        plan = session.plan or {}
        baseline = plan.get("mastery_baseline") or {}
        codes = sorted({s.get("kp_code") for s in (plan.get("steps") or []) if s.get("kp_code")})
        if not codes:
            return []
        try:
            from app.models.coursework import MasteryRecord
            from app.models.knowledge_point import KnowledgePoint

            rs = await ctx.db.execute(
                select(KnowledgePoint.code, KnowledgePoint.id, KnowledgePoint.name).where(
                    KnowledgePoint.code.in_(codes)
                )
            )
            rows = {c: (i, n) for c, i, n in rs.all()}
            delta = []
            for code in codes:
                kp_id, kp_name = rows.get(code, (None, code))
                after = None
                if kp_id is not None:
                    mr = await ctx.db.get(MasteryRecord, (uuid.UUID(ctx.user_id), kp_id))
                    after = float(mr.mastery) if mr is not None else None
                before = baseline.get(code)
                delta.append(
                    {"kp_code": code, "kp_name": kp_name, "before": before, "after": after}
                )
            return delta
        except Exception as e:
            logger.warning("socratic.mastery_delta_failed", error=str(e)[:150])
            return []

    @staticmethod
    def _detour_summary(plan: dict) -> list[dict]:
        """V2（DESIGN §6.2 完成卡扩展）：补课摘要 [{kp_name, status, rounds}]"""
        return [
            {
                "kp_name": d.get("kp_name"),
                "status": d.get("status"),
                "rounds": d.get("rounds"),
            }
            for d in (plan.get("detours") or [])
            if isinstance(d, dict)
        ]

    def _knowledge_trace(self, session: TutorSession) -> list[dict]:
        """完成卡知识追溯：每步 kp/状态/尝试/教材出处（来自 plan.step_citations）。"""
        plan = session.plan or {}
        steps = plan.get("steps") or []
        cache = plan.get("step_citations") if isinstance(plan.get("step_citations"), dict) else {}
        out: list[dict] = []
        for i, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            wrong = int(step.get("wrong_count") or 0)
            correct = int(step.get("correct_count") or 0)
            hints = int(step.get("help_count") or 0)
            if step.get("was_revealed"):
                status = "revealed"
            elif wrong and correct:
                status = "corrected"
            elif hints:
                status = "hinted"
            elif correct:
                status = "first_try"
            else:
                status = "pending"
            out.append(
                {
                    "step_no": i,
                    "kp_code": step.get("kp_code"),
                    "kp_name": step.get("kp_name"),
                    "status": status,
                    "attempts": wrong + correct,
                    "hints": hints,
                    "citations": list(cache.get(str(i)) or [])[:1],
                }
            )
        return out

    def _complete_card(self, session: TutorSession, *, outcome: str) -> dict:
        """完成卡：思考轨迹回放数据（步骤 + 每步作答/提示统计 + 用时 + 难度 + 验证标）"""
        plan = session.plan or {}
        duration_s = None
        if session.completed_at and session.created_at:
            duration_s = max(0, int((session.completed_at - session.created_at).total_seconds()))
        steps = [dict(s) for s in (plan.get("steps") or []) if isinstance(s, dict)]
        # 学生实际做过回溯时，完成卡以回溯目标为本次学习的知识点：
        # 步骤 KC 可能被标成相邻曲线（真实案例：双曲线题标成椭圆），
        # 完成卡不能把“本次掌握度变化”记到没学过的知识点上。
        focus = (plan.get("last_backtrack") or {}).get("target") or {}
        if focus.get("kp_code"):
            for s in steps:
                s["kp_name"] = focus.get("kp_name")
                s["kp_code"] = focus.get("kp_code")
        delta = plan.get("_mastery_delta_cache") or []
        if focus.get("kp_code"):
            delta = [d for d in delta if d.get("kp_code") == focus.get("kp_code")]
        return {
            "card_type": "socratic_complete",
            "session_id": str(session.id),
            "outcome": outcome,
            "steps": steps,
            "final_answer": plan.get("final_answer"),
            "hint_stats": self._hint_stats(session),
            "difficulty": plan.get("difficulty", "medium"),
            "verified": bool(plan.get("verified")),
            "duration_s": duration_s,
            "step_stats": plan.get("step_stats") or {},
            # V2 卡片族扩展（DESIGN §6.2）：掌握度增量（before 取 mastery_baseline）+ 补课摘要
            "mastery_delta": delta,
            "focus_kp": focus or None,
            "detour_summary": self._detour_summary(plan),
            "misconceptions": self._misconception_distribution(plan),
            # V3（W7 §2.1）：第五出口「出一道考考 AI」——opt-in transfer（四出口 KEEP；
            # 不点即结束，完成路径零回退；tutor_action="transfer" 回流）
            "transfer_hook": True,
        }

    async def _progress_card(
        self, session: TutorSession, verdict: str, ctx: SkillContext | None = None
    ) -> dict:
        """V2 进度卡（DESIGN §6.2：由不渲染改为渲染为进度条）：
        phase/scaffold_level/scaffold_label/kp_name/mastery_state/rounds_used/rounds_limit。
        mastery_state 查询失败或缺 kp → 不带该字段（前端防御判空）。"""
        plan = session.plan or {}
        steps = plan.get("steps") or []
        step = steps[session.current_step - 1] if 1 <= session.current_step <= len(steps) else {}
        card: dict[str, Any] = {
            "card_type": "socratic_progress",
            "session_id": str(session.id),
            "current_step": session.current_step,
            "steps_count": len(steps),
            "hint_level": session.hint_level,
            "attempts_on_step": session.attempts_on_step,
            "verdict": verdict,
            "phase": policy.get_phase(plan),
            "scaffold_level": int(step.get("scaffold_pos") or 0),
            "scaffold_label": policy.SCAFFOLD_LABELS.get(int(step.get("scaffold_pos") or 0)),
            "kp_name": step.get("kp_name"),
            "rounds_used": policy.rounds_used(plan, session.current_step),
            "rounds_limit": policy.ROUND_BUDGET_LIMIT,
            # V5 P4 §8.6：超分解诚实提示（不把 21 步当正常体验）
            "oversplit": bool(plan.get("oversplit")),
            "oversplit_steps": int(plan.get("oversplit_steps") or 0),
            "fast_path": bool(plan.get("fast_path")),
        }
        kp_code = step.get("kp_code")
        if ctx is not None and kp_code:
            try:
                from app.services.kp_graph import load_mastery_by_code

                m = (await load_mastery_by_code(ctx.db, uuid.UUID(ctx.user_id))).get(kp_code)
                card["mastery_state"] = (
                    "unlearned"
                    if m is None
                    else ("mastered" if m >= 0.7 else ("improving" if m >= 0.4 else "weak"))
                )
            except Exception:
                pass
        return card
